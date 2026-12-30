"""Synthetic v7 timer cases. These tests use no image or checker executable."""
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from tools.liftcheck import fold, splitinc


def row(pc, carry=0, byte=254, cap=None):
    state = bytearray(fold.START.state)
    state[8:10] = bytes([carry or 0, int(carry is not None)])
    state[10:13] = struct.pack("<HB", pc, 1)
    limits = () if cap is None else ((0, cap),)
    return fold.START._replace(state=bytes(state), limits=limits, ram={9: (byte, 255)})


def book(lines, entry=0x8057):
    header = b"RLTJ" + struct.pack("<IHII", 7, 0, 640, 1)
    header += b"\xff" * 32 + struct.pack("<I", 0) + bytes(8192)
    header += struct.pack("<HI", 0, 1) + struct.pack("<256I", *range(256))
    header += struct.pack("<IHHI", 1, 1, 9, 0)
    header += struct.pack("<H", 1) + bytes(256) + struct.pack("<I", 1)
    previous = row(entry)
    header += fold.encode(fold.START, previous) + bytes(3) + struct.pack("<I", 0)
    listing = bytearray()
    for item, call, cuts in lines:
        listing += fold.encode(previous, item) + fold.number(call) + fold.number(len(cuts))
        for cell in cuts:
            listing += fold.number(cell)
        previous = item
    return header + struct.pack("<II", len(lines), len(listing)) + listing


def run(data, entry=()):
    out = io.BytesIO()
    result = splitinc.rewrite(data, out, 0x8119, 0x811B, 9, entry)
    return result, out.getvalue()


class SplitIncTest(unittest.TestCase):
    def test_preserves_existing_splits_calls_and_other_carry(self):
        lines = [(row(0x8119), 0, ()), (row(0x8119, 1), 0, ()),
                 (row(0x8119), 0, (2051,)), (row(0x8119), 1, ()),
                 (row(0x811B, cap=254), 0, ()), (row(0x811B, 1, cap=255), 0, ())]
        result, data = run(book(lines))
        self.assertEqual(result, dict(candidates=2, existing=1, splits=1, unchanged=1))
        lines[0] = (row(0x8119), 0, (9,))
        self.assertEqual(data, book(lines))
        self.assertEqual(run(data)[1], data)

    def test_wraps_and_respects_filter(self):
        items = [(row(0x8119, byte=255), 0, ()), (row(0x811B, cap=0), 0, ())]
        self.assertEqual(run(book(items))[0]["unchanged"], 1)
        items[0] = (row(0x8119), 0, ())
        data = book(items)
        self.assertEqual(run(data, (0x810E,))[1], data)
        self.assertEqual(run(data, (0x810E, 0x8057))[0]["splits"], 1)

    def test_ambiguous_landing_and_no_landing_split(self):
        lines = [(row(0x8119, None), 0, ())]
        self.assertEqual(run(book(lines))[0]["splits"], 1)
        lines += [(row(0x811B, c, cap=255), 0, ()) for c in range(2)]
        self.assertEqual(run(book(lines))[0]["splits"], 1)

    def test_rejects_malformed_listing(self):
        data = book([(row(0x8119), 0, ())])
        for bad in (data[:-1], data + b"\0", b"bad!" + data[4:]):
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                run(bad)

    def test_cli_pins_input_and_does_not_overwrite(self):
        script = Path(splitinc.__file__).resolve()
        data = book([(row(0x8119), 0, ())])
        expected = book([(row(0x8119), 0, (9,))])
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "old", Path(tmp) / "new"
            src.write_bytes(data)
            cmd = [sys.executable, "-B", str(script), str(src), str(dst),
                   "--cell", "9", "--pc", "0x8119", "--next-pc", "0x811b", "--expect"]
            failed = subprocess.run(cmd + ["0" * 64], capture_output=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn(b"unexpected input digest", failed.stderr)
            self.assertFalse(dst.exists())
            cmd.append(hashlib.sha256(data).hexdigest())
            result = json.loads(subprocess.check_output(cmd))
            self.assertTrue(result["requires_replay"])
            self.assertEqual(result["candidate_sha256"], hashlib.sha256(expected).hexdigest())
            self.assertEqual(dst.read_bytes(), expected)
            dst.write_bytes(b"keep")
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual(dst.read_bytes(), b"keep")
            self.assertEqual(src.read_bytes(), data)
            self.assertEqual(set(Path(tmp).iterdir()), {src, dst})
