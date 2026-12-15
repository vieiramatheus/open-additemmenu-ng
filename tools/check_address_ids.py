#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that every game address the DLL uses exists for game versions nobody here can run.

The DLL reaches the game through Address Library IDs: each game function or object has one ID
for SE (1.5.x, and VR, which uses SE's IDs) and another for AE (1.6 and 1.7), and each game version
ships a file mapping IDs to that version's offsets. A version whose file lacks one of our IDs makes
the DLL stop with an error; a version whose file has them all at least finds every address.

  check_address_ids.py TRACE

TRACE is the file the AIM_TRACE_ADDRESS_IDS diagnostic build writes during probe runs
(AddItemMenuSE-addresses.txt, next to AddItemMenuSE.log; see cmake/trace_address_ids.cmake).
Each line is one reference: its kind, the value for SE, AE and VR, and the offset the game that
recorded it resolved. The kinds:
  I  REL::ID: the same ID for every runtime
  R  REL::RelocationID: an ID per runtime (VR's is SE's unless the library names another)
  V  REL::VariantID: SE and AE IDs, and a fixed offset for VR
  O  REL::VariantOffset: fixed offsets for every runtime
Fixed offsets don't go through the Address Library, so they can't be checked from its files.

Exit code 0 when the trace can be read, 2 when it can't.
"""

from __future__ import annotations

import argparse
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("trace", type=Path, help="AddItemMenuSE-addresses.txt from the diagnostic build")
    args = parser.parse_args(argv)

    try:
        trace = read_trace(args.trace)
    except (InputError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    counts = {kind: sum(r.kind == kind for r in trace.references) for kind in KINDS}
    print(f"{args.trace.name}: {len(trace.references)} references ("
          + ", ".join(f"{count} {KINDS[kind]}" for kind, count in counts.items() if count)
          + "), recorded on " + ", ".join(sorted(trace.resolved)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
