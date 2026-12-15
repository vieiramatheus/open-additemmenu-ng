# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for check_address_ids.py, with small made-up traces and Address Library files."""

import contextlib
import io
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_address_ids as cai  # noqa: E402

TRACE = """runtime 1.5.97.0
R se=100 ae=200 vr=100 offset=0x1000
R se=101 ae=201 vr=101 offset=0x1008
V se=102 ae=202 vr=77777 offset=0x2000
"""


def v2_file(version, entries):
    """A format 2 file from (type byte, id bytes, offset bytes) entries."""
    data = struct.pack("<i4ii", 2, *version, 4) + b"test" + struct.pack("<2i", 8, len(entries))
    for kind, id_bytes, offset_bytes in entries:
        data += bytes([kind]) + id_bytes + offset_bytes
    return data


class CheckAddressIdsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="address-ids-test-"))
        self.trace_path = self.tmp / "AddItemMenuSE-addresses.txt"
        self.trace_path.write_text(TRACE, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # The trace

    def test_reads_each_reference_once_with_the_offset_per_version(self):
        second_session = TRACE.replace("1.5.97.0", "1.7.104.0").replace("0x1008", "0x3008")
        self.trace_path.write_text(TRACE + second_session, encoding="utf-8")
        trace = cai.read_trace(self.trace_path)
        self.assertEqual(len(trace.references), 3)
        reference = cai.Reference("R", 101, 201, 101)
        self.assertEqual({version: offsets[reference] for version, offsets in trace.resolved.items()},
                         {"1.5.97.0": 0x1008, "1.7.104.0": 0x3008})

    def test_lookup_gives_the_runtime_s_id_or_none_for_a_fixed_offset(self):
        runtimes = ("SE", "AE", "VR")
        self.assertEqual([cai.Reference("R", 100, 200, 100).lookup(r) for r in runtimes], [100, 200, 100])
        self.assertEqual([cai.Reference("V", 102, 202, 77777).lookup(r) for r in runtimes], [102, 202, None])
        self.assertEqual([cai.Reference("O", 1, 2, 3).lookup(r) for r in runtimes], [None, None, None])

    def test_a_reference_before_any_runtime_line_is_refused(self):
        self.trace_path.write_text("R se=1 ae=2 vr=1 offset=0x10\n", encoding="utf-8")
        with self.assertRaises(cai.InputError):
            cai.read_trace(self.trace_path)

    # The check

    def test_runtime_follows_the_minor_version(self):
        # The library's rule (REL::Module): 4 is VR, 5 is SE, 6 and later AE; 1.7 is AE too.
        runtimes = {version: cai.Database(Path("x"), version, {}).runtime()
                    for version in ("1.4.15.0", "1.5.97.0", "1.6.1179.0", "1.7.104.0")}
        self.assertEqual(runtimes, {"1.4.15.0": "VR", "1.5.97.0": "SE", "1.6.1179.0": "AE", "1.7.104.0": "AE"})

    def test_check_looks_up_the_ids_of_the_file_s_runtime(self):
        trace = cai.read_trace(self.trace_path)
        ae = cai.check(trace, cai.Database(Path("ae.bin"), "1.6.1179.0", {200: 0x500, 202: 0x700}))
        self.assertEqual((ae.found, ae.fixed, [r.ae for r in ae.missing]), (2, 0, [201]))
        self.assertFalse(ae.ok)
        self.assertIn("MISSING RelocationID se=101 ae=201 vr=101", cai.report(ae, trace))

        vr = cai.check(trace, cai.Database(Path("vr.csv"), "1.4.15.0", {100: 0x10A0, 101: 0x10B0}))
        self.assertEqual((vr.found, vr.fixed, vr.missing), (2, 1, []))
        self.assertTrue(vr.ok)

    # Address Library files

    def write(self, name, data):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def se_file(self):
        # 100 -> 0x1000 stored whole; 101 = previous + 1, offset in pointers: 0x1000 / 8 + 1 = 0x201
        # pointers = 0x1008; 102 = previous + 1 (byte step), offset 0x2000 as a 32-bit value.
        return self.write("version-1-5-97-0.bin", v2_file((1, 5, 97, 0), [
            (0x00, struct.pack("<Q", 100), struct.pack("<Q", 0x1000)),
            (0x91, b"", b""),
            (0x72, struct.pack("<B", 1), struct.pack("<I", 0x2000)),
        ]))

    def test_reads_format_2_steps(self):
        database = cai.read_bin(self.se_file())
        self.assertEqual((database.version, database.runtime()), ("1.5.97.0", "SE"))
        self.assertEqual(database.offsets, {100: 0x1000, 101: 0x1008, 102: 0x2000})

    def test_reads_format_5(self):
        table = [0] * 203
        table[200], table[202] = 0x500, 0x700
        data = struct.pack("<i4I", 5, 1, 7, 104, 0) + b"\0" * 64 + struct.pack("<3i", 8, 0, len(table))
        data += struct.pack(f"<{len(table)}I", *table)
        database = cai.read_bin(self.write("versionlib-1-7-104-0.bin", data))
        self.assertEqual((database.version, database.runtime()), ("1.7.104.0", "AE"))
        self.assertEqual(database.offsets, {200: 0x500, 202: 0x700})

    def test_reads_the_vr_csv(self):
        path = self.tmp / "version-1-4-15-0.csv"
        path.write_text("id,offset\n2,0.0.6.2\n100,0x10A0\n101,10B0\n", encoding="utf-8")
        database = cai.read_database(path)
        self.assertEqual((database.version, database.runtime()), ("1.4.15.0", "VR"))
        self.assertEqual(database.offsets, {100: 0x10A0, 101: 0x10B0})

    def test_csv_with_wrong_count_is_refused(self):
        path = self.tmp / "version-1-4-15-0.csv"
        path.write_text("id,offset\n3,0.0.6.2\n100,10A0\n", encoding="utf-8")
        with self.assertRaises(cai.InputError):
            cai.read_database(path)

    def test_offsets_are_compared_on_the_recorded_version(self):
        trace = cai.read_trace(self.trace_path)
        self.assertTrue(cai.check(trace, cai.read_bin(self.se_file())).ok)

        self.trace_path.write_text(TRACE.replace("offset=0x1008", "offset=0x1010"), encoding="utf-8")
        trace = cai.read_trace(self.trace_path)
        result = cai.check(trace, cai.read_bin(self.se_file()))
        self.assertEqual([(r.se, recorded, found) for r, recorded, found in result.mismatched], [(101, 0x1010, 0x1008)])
        self.assertFalse(result.ok)
        self.assertIn("1 offsets differ", cai.report(result, trace))

    # The command line

    def test_main_exit_codes(self):
        se = str(self.se_file())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cai.main([str(self.trace_path), se]), 0)
            self.trace_path.write_text(TRACE + "R se=103 ae=203 vr=103 offset=0x3000\n", encoding="utf-8")
            self.assertEqual(cai.main([str(self.trace_path), se]), 1)  # 103 isn't in the file
            self.trace_path.write_text("R se=1 ae=2 vr=1 offset=0x10\n", encoding="utf-8")  # no runtime line
            self.assertEqual(cai.main([str(self.trace_path), se]), 2)


if __name__ == "__main__":
    unittest.main()
