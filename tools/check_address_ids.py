#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that every game address the DLL uses exists for game versions nobody here can run.

The DLL reaches the game through Address Library IDs: each game function or object has one ID
for SE (1.5.x, and VR, which uses SE's IDs) and another for AE (1.6 and 1.7), and each game version
ships a file mapping IDs to that version's offsets. A version whose file lacks one of our IDs makes
the DLL stop with an error; a version whose file has them all at least finds every address.

  check_address_ids.py TRACE DATABASE...
  check_address_ids.py AddItemMenuSE-addresses.txt versionlib-1-6-1179-0.bin version-1-4-15-0.csv

TRACE is the file the AIM_TRACE_ADDRESS_IDS diagnostic build writes during probe runs
(AddItemMenuSE-addresses.txt, next to AddItemMenuSE.log; see cmake/trace_address_ids.cmake).
Each line is one reference: its kind, the value for SE, AE and VR, and the offset the game that
recorded it resolved. The kinds:
  I  REL::ID: the same ID for every runtime
  R  REL::RelocationID: an ID per runtime (VR's is SE's unless the library names another)
  V  REL::VariantID: SE and AE IDs, and a fixed offset for VR
  O  REL::VariantOffset: fixed offsets for every runtime
Fixed offsets don't go through the Address Library, so they can't be checked from its files;
they're counted as "fixed" in the report.

A DATABASE is an Address Library file: version-*.bin (SE, formats 1 and 2), versionlib-*.bin (AE,
format 2 or 5) or a VR Address Library's version-*.csv. Its runtime, and so which of a reference's
IDs it is checked for, comes from its game version by the library's own rule (REL::Module): minor
version 4 is VR, 5 is SE, 6 and later AE.

As a check on this script's own reading of the files: when a database is for the same game
version that recorded the trace, every offset must equal the one the game resolved.

Exit code 0 when every ID is found (and every recorded offset matches), 1 otherwise, 2 when an
input can't be read.
"""

from __future__ import annotations

import argparse
import csv
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

# The four ways CommonLibSSE-NG names a game address (REL/ID.h and REL/Offset.h), by the letter the
# diagnostic build writes for each.
KINDS = {"I": "ID", "R": "RelocationID", "V": "VariantID", "O": "VariantOffset"}


class InputError(Exception):
    pass


# ---------------------------------------------------------------------------------------
# The trace


@dataclass(frozen=True)
class Reference:
    kind: str
    se: int
    ae: int
    vr: int

    def lookup(self, runtime: str) -> int | None:
        """The ID this reference looks up on RUNTIME, or None when it uses a fixed offset there.

        VR has no IDs of its own: the VR Address Library maps SE's IDs to VR offsets, and a
        RelocationID given only SE and AE IDs uses the SE ID on VR (CommonLibSSE-NG, REL/ID.h).
        VariantID gives VR a fixed offset instead of an ID."""
        if self.kind == "O" or (self.kind == "V" and runtime == "VR"):
            return None
        return {"SE": self.se, "AE": self.ae, "VR": self.vr}[runtime]


@dataclass
class Trace:
    references: set
    resolved: dict  # game version -> {Reference: offset recorded}


def read_trace(path: Path) -> Trace:
    """The distinct references in a trace, and the offset each game version resolved for them. A
    probe run has one game session per variant and each session writes its references again, so
    most lines of a trace repeat."""
    trace = Trace(set(), {})
    version = None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "runtime" and len(fields) == 2:
            version = fields[1]
            trace.resolved.setdefault(version, {})
            continue
        try:
            values = dict(field.split("=", 1) for field in fields[1:])
            reference = Reference(fields[0], int(values["se"]), int(values["ae"]), int(values["vr"]))
            offset = int(values["offset"], 16)
        except (ValueError, KeyError) as error:
            raise InputError(f"{path}:{number}: can't read {line!r}") from error
        if reference.kind not in KINDS or version is None:
            raise InputError(f"{path}:{number}: unexpected line {line!r}")
        trace.references.add(reference)
        trace.resolved[version][reference] = offset
    if not trace.references:
        raise InputError(f"{path}: no references recorded")
    return trace


# ---------------------------------------------------------------------------------------
# Address Library files


@dataclass
class Database:
    path: Path
    version: str  # "1.6.1179.0"
    offsets: dict  # ID -> offset

    def runtime(self) -> str:
        # The library's own rule (REL::Module::load_version): Skyrim VR's executable is 1.4.15, SE
        # releases are 1.5.x, and every AE release is 1.6 or later.
        minor = int(self.version.split(".")[1])
        if minor == 4:
            return "VR"
        return "AE" if minor >= 6 else "SE"


class _Reader:
    """Reads little-endian values one after another, and refuses a file that ends early."""

    def __init__(self, data: bytes, path: Path):
        self.data, self.at, self.path = data, 0, path

    def values(self, fmt: str) -> tuple:
        size = struct.calcsize(fmt)
        if self.at + size > len(self.data):
            raise InputError(f"{self.path}: ends early")
        values = struct.unpack_from(fmt, self.data, self.at)
        self.at += size
        return values

    def value(self, fmt: str) -> int:
        return self.values(fmt)[0]


def _step(reader: _Reader, mode: int, previous: int) -> int:
    """One value of a format 1 or 2 entry. MODE 0: whole, in 8 bytes; 1: the previous value plus
    one; 2 and 3: plus and minus a 1-byte step; 4 and 5: plus and minus a 2-byte step; 6: whole, in
    2 bytes; 7: whole, in 4 bytes."""
    if mode == 0:
        return reader.value("<Q")
    if mode == 1:
        return previous + 1
    if mode == 2:
        return previous + reader.value("<B")
    if mode == 3:
        return previous - reader.value("<B")
    if mode == 4:
        return previous + reader.value("<H")
    if mode == 5:
        return previous - reader.value("<H")
    if mode == 6:
        return reader.value("<H")
    return reader.value("<I")  # 7


def _unpack_v2(reader: _Reader, count: int, pointer_size: int) -> dict:
    """Formats 1 and 2: COUNT entries, each a type byte, then the ID and the offset.

    Consecutive entries usually have close IDs and offsets, so each value is stored as briefly as
    it allows: whole, or as a small step from the previous entry's value (the modes are in _step).
    The type byte's low four bits give the ID's mode, its high four bits the offset's. When the
    high half's top bit (8) is set, the offset is counted in pointers (POINTER_SIZE bytes) rather
    than bytes, and steps from the previous offset counted in pointers too.

    This follows CommonLibSSE-NG's own reader (src/REL/IDDB.cpp), the one the DLL uses in the game,
    so this script and the DLL agree on what a file holds."""
    offsets = {}
    previous_id = previous_offset = 0
    for _ in range(count):
        kind = reader.value("<B")
        low, high = kind & 0xF, kind >> 4
        if low > 7:
            raise InputError(f"{reader.path}: unknown entry type {kind:#x}")
        id_ = _step(reader, low, previous_id)
        if high & 8:
            offset = _step(reader, high & 7, previous_offset // pointer_size) * pointer_size
        else:
            offset = _step(reader, high & 7, previous_offset)
        offsets[id_] = offset
        previous_id, previous_offset = id_, offset
    return offsets


def read_bin(path: Path) -> Database:
    reader = _Reader(path.read_bytes(), path)
    file_format = reader.value("<i")
    if file_format in (1, 2):
        # Header: the game version, the name's length and the name, the pointer size and the
        # number of entries.
        version = reader.values("<4i")
        name_length = reader.value("<i")
        reader.at += name_length  # skip the name
        pointer_size, count = reader.values("<2i")
        offsets = _unpack_v2(reader, count, pointer_size)
    elif file_format == 5:
        # 1.7.104's file uses this format. A dense table: the offset of ID n is entry n, and 0
        # means no such ID. The header, as CommonLibSSE-NG reads it (src/REL/IDDB.cpp): the game
        # version, a 64-byte name, the pointer size, the data format and the number of entries.
        version = reader.values("<4I")
        reader.at += 64  # name
        _pointer_size, _data_format, count = reader.values("<3i")
        table = reader.values(f"<{count}I")
        offsets = {id_: offset for id_, offset in enumerate(table) if offset}
    else:
        raise InputError(f"{path}: unknown Address Library format {file_format}")
    return Database(path, ".".join(str(part) for part in version), offsets)


def read_csv(path: Path) -> Database:
    """The VR Address Library (Nexus mod 58101) is a CSV file: the column names, a row with the
    entry count and the library's own version, then one row per SE ID with its VR offset in
    hexadecimal. That's the layout of 0.317.0's version-1-4-15-0.csv, and the one CommonLibSSE-NG
    reads (IDDB::load_csv). The game version comes from the file name."""
    stem = path.stem  # version-1-4-15-0
    parts = stem.split("-")[1:]
    if len(parts) != 4 or not all(part.isdigit() for part in parts):
        raise InputError(f"{path}: expected a name like version-1-4-15-0.csv")
    offsets, count = {}, None
    with path.open(newline="", encoding="utf-8") as file:
        for row in csv.reader(file):
            if len(row) < 2 or not row[0].strip().isdigit():
                continue  # column names
            if count is None:
                count = int(row[0])
                continue
            offsets[int(row[0])] = int(row[1].strip(), 16)
    if count is None or len(offsets) != count:
        # Refused as the library refuses it (IDDB::load_csv): rows that don't match the stated count
        # mean a bad download.
        raise InputError(f"{path}: expected {count} entries, found {len(offsets)}")
    return Database(path, ".".join(parts), offsets)


def read_database(path: Path) -> Database:
    if path.suffix.lower() == ".csv":
        return read_csv(path)
    return read_bin(path)


# ---------------------------------------------------------------------------------------
# The check


@dataclass
class Result:
    database: Database
    runtime: str
    found: int
    fixed: int
    missing: list  # References
    mismatched: list  # (Reference, recorded offset, file's offset)

    @property
    def ok(self) -> bool:
        return not self.missing and not self.mismatched


def check(trace: Trace, database: Database) -> Result:
    runtime = database.runtime()
    result = Result(database, runtime, 0, 0, [], [])
    # On a version that recorded the trace, the game's own offsets show whether this script read
    # the file right: a decoding mistake comes out as a difference.
    recorded = trace.resolved.get(database.version, {})
    # Sorted, so the report lists the references in the same order every time.
    for reference in sorted(trace.references, key=lambda r: (r.kind, r.se, r.ae, r.vr)):
        id_ = reference.lookup(runtime)
        if id_ is None:
            result.fixed += 1
        elif id_ not in database.offsets:
            result.missing.append(reference)
        else:
            result.found += 1
            if reference in recorded and recorded[reference] != database.offsets[id_]:
                result.mismatched.append((reference, recorded[reference], database.offsets[id_]))
    return result


def report(result: Result, trace: Trace) -> str:
    database = result.database
    lines = [f"{database.path.name}: Skyrim {database.version} ({result.runtime}), {len(database.offsets)} IDs in the file"]
    lines.append(f"  found {result.found} of {result.found + len(result.missing)} IDs the DLL uses"
                 + (f"; {result.fixed} fixed offsets not checkable" if result.fixed else ""))
    if database.version in trace.resolved:
        lines.append(f"  the trace was recorded on this version: "
                     + ("every offset matches" if not result.mismatched else f"{len(result.mismatched)} offsets differ"))
    for reference in result.missing:
        lines.append(f"  MISSING {KINDS[reference.kind]} se={reference.se} ae={reference.ae} vr={reference.vr}")
    for reference, recorded, found in result.mismatched:
        lines.append(f"  OFFSET DIFFERS {KINDS[reference.kind]} se={reference.se} ae={reference.ae}: "
                     f"the game resolved {recorded:#x}, the file says {found:#x}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("trace", type=Path, help="AddItemMenuSE-addresses.txt from the diagnostic build")
    parser.add_argument("databases", type=Path, nargs="+", help="Address Library files to check")
    args = parser.parse_args(argv)

    try:
        trace = read_trace(args.trace)
        databases = [read_database(path) for path in args.databases]
    except (InputError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    counts = {kind: sum(r.kind == kind for r in trace.references) for kind in KINDS}
    print(f"{args.trace.name}: {len(trace.references)} references ("
          + ", ".join(f"{count} {KINDS[kind]}" for kind, count in counts.items() if count)
          + "), recorded on " + ", ".join(sorted(trace.resolved)))
    ok = True
    for database in databases:
        result = check(trace, database)
        print(report(result, trace))
        ok &= result.ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
