"""What tools/kit/local.py says about one routine of a made-up program, tried against every run of it; the ways to follow a
short loop and to share out work (explore.py); and the runner for the checks of a game (checks.py)."""
import contextlib
import io
import itertools
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [p for p in (ROOT, HERE) if p not in sys.path]
from harness import ines  # noqa: E402
from tools.kit import checks, explore, image, sets  # noqa: E402
from tools.kit.__main__ import main  # noqa: E402
from tools.kit.lift import ANY, BYTE, Program, Rejected, mark  # noqa: E402
from tools.kit.local import RET, UNKNOWN, Local, ways  # noqa: E402

OTHER = 0x9000


def program(code, mapper=0, other="60"):
    """A routine at $8000, and one that it can call at $9000."""
    prg = bytearray(b"\xEA" * 0x8000)
    for at, text in ((0, code), (OTHER - 0x8000, other)):
        prg[at:at + len(bytes.fromhex(text))] = bytes.fromhex(text)
    prg[0x7FFA:] = b"\x00\x80" * 3
    return Program(image.parse(ines(bytes(prg), bytes(0x2000), mapper)))


class Piece(Local):
    keep = {0x10, 0x11, 0x20}


class Trusting(Piece):
    assumed = {OTHER: None}


class Pieces(unittest.TestCase):
    # LDA $10, CMP #$05, BCS +2, INC $10, LDX $11, STA $20, RTS: counts to five
    COUNT = "A510 C905 B002 E610 A611 8520 60"

    def test_a_routine_against_every_run(self):
        p = program(self.COUNT)
        for start in range(0, 256, 5):
            (t,) = ways(Piece(p, 0x8000, p.board.start, {0x10: BYTE[start]}), may={0x10, 0x20})
            self.assertEqual((t.pc, t.sp), (RET, 0xFD))
            self.assertEqual((t.ram[0x10], t.ram[0x20]), (BYTE[start + (start < 5)], BYTE[start]))
            self.assertEqual([(w.at, w.cell, w.name) for w in t.wrote],
                             [(0x8006, 0x10, "INC")] * (start < 5) + [(0x800A, 0x20, "STA")])
            self.assertEqual((t.lo, t.hi), (t.lo, t.lo))
        out = list(ways(Piece(p, 0x8000, p.board.start), may={0x10, 0x20}))
        self.assertEqual(sorted(sets.count(t.ram[0x10]) for t in out), [5, 251])
        self.assertEqual(max(sets.bits(out[0].ram[0x10] | out[1].ram[0x10])), 255)

    def test_what_is_refused(self):
        def refuse(why, code, kind=Piece, stops=(RET,), **more):
            p = program(code)
            with self.assertRaisesRegex(Rejected, why):
                list(ways(kind(p, 0x8000, p.board.start), stops, **more))
        refuse(r"write to \$0010 that wasn't expected, at \$8006", self.COUNT, may={0x20})
        refuse("returns before", self.COUNT, stops=(0x8100,), may=Piece.keep)
        refuse("left on the stack", "48 EA EA", stops=(0x8002,))
        refuse("isn't its own", "68 60")
        refuse("moves the stack", "A2FF 9A 60")
        refuse("no rule for a write", "8D0020 60")
        refuse("too many ways", "A510 1000 3000 1000 A511 1000 60", most=2)
        refuse("must be known", "6C1000")

    def test_banks_have_to_be_put_back(self):
        prg = bytearray(b"\xEA" * 0x20000)
        for bank in range(0, 0x20000, 0x8000):      # the same code in all, as it switches the bank that it stands in
            prg[bank:bank + 11] = bytes.fromhex("A910 8D0180 A900 8D0180 60")      # the ROM has to hold $10 there too
            prg[bank + 0x7FFC:bank + 0x7FFE] = b"\x00\x80"
        p = Program(image.parse(ines(bytes(prg), bytes(0x2000), 66)))
        start = p.board.write(p.board.powers()[0], 0x8000, 0)
        self.assertEqual(len(list(ways(Piece(p, 0x8000, start)))), 1)
        with self.assertRaisesRegex(Rejected, "banks aren't"):
            list(ways(Piece(p, 0x8000, start), (0x8005,)))

    def test_a_routine_that_is_taken_for_granted(self):
        # LDA #$07, STA $10, STA $30, JSR $9000, LDX $10, LDY $30, RTS. The one at $9000 never comes back.
        p = program("A907 8510 8530 200090 A610 A430 60", other="4C0090")
        (t,) = ways(Trusting(p, 0x8000, p.board.start), may={0x10})
        self.assertEqual((t.x, t.y, t.a, t.hi), (BYTE[7], ANY, ANY, t.hi))
        self.assertGreaterEqual(t.hi, UNKNOWN)
        self.assertLess(t.lo, 60)

        class Here(Piece):
            assumed = {OTHER: (0x8000,)}
        p = program("200090 A610 200090 60", other="E610 60")
        (t,) = ways(Here(p, 0x8000, p.board.start, {0x10: BYTE[1]}), may={0x10})
        self.assertEqual((t.x, t.ram[0x10], [w.at for w in t.wrote]), (BYTE[1], BYTE[2], [0x9000]))


class Loops(unittest.TestCase):
    # LDX #$08; loop: LDA $4016, LSR, BCC +1, INY, DEX, BNE loop; RTS
    LOOP = "A208 AD1640 4A 9001 C8 CA D0F6 60"

    class Pad(Local):
        def io_read(self, addr):
            return ANY

    def test_through(self):
        p = program(self.LOOP)
        m = self.Pad(p, 0x8000, p.board.start)
        m.y = BYTE[0]
        explore.through(m, mark((0x800C,)))
        self.assertEqual((m.pc, m.x, m.y), (0x800C, BYTE[0], sets.setof(range(9))))
        # LDX #8 is 2; eight turns of 4+2, 3 or 2+2, 2, and 3 or 2 at the end
        self.assertEqual((m.lo, m.hi), (2 + 8 * 14 - 1, 2 + 8 * 15 - 1))
        p = program(self.LOOP.replace("9001 C8", "9002 C8 C8"))
        with self.assertRaisesRegex(Rejected, "does more than skip"):
            explore.through(self.Pad(p, 0x8000, p.board.start), mark((0x800D,)))

    def test_apart(self):
        def work(n):
            if n == 7:
                raise Rejected("seven")
            return n * n, os.getpid()
        for jobs in (1, 3):
            out = explore.apart(work, range(6), jobs)
            self.assertEqual([n for n, _ in out], [n * n for n in range(6)])
            self.assertEqual(os.getpid() in {pid for _, pid in out}, jobs == 1)
            with self.assertRaisesRegex(Rejected, "seven"):
                explore.apart(work, range(9), jobs)

    def test_tidy(self):
        """Two states that differ only in what `tidy` forgets are one at the stop."""
        p = program("A510 1002 E611 A900 EA")
        for tidy, n in ((None, 2), (lambda m: m.ram.fill(0x11, 0x12, ANY), 1)):
            m = Local(p, 0x8000, p.board.start, {0x11: BYTE[3]})
            out = explore.sweep([m], mark((0x8008,)), group=lambda m: m.ram.ids[0x11], tidy=tidy)
            self.assertEqual(len(out), n)


CHECKS = '''
from tools.kit.checks import Check, Skip
from tools.kit.lift import require
from . import more

def missing(image):
    raise Skip("no such tool")

def wrong(image):
    require(False, "it doesn't hold")

CHECKS = [Check("size", more.size, {"kib": 32}, "how large the program is"),
          Check("missing", missing, {}, "needs something"),
          Check("late", more.size, {"kib": 32}, "is slow", slow=True)]
FAILS = [Check("other", more.size, {"kib": 31}, "expects something else"), Check("wrong", wrong, {}, "is refused")]
'''


class Runner(unittest.TestCase):
    count = itertools.count()

    def folder(self, extra=""):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        data = ines(b"\xEA" * 0x7FFC + b"\x00\x80\x00\x80", bytes(0x2000))
        profile = {"title": "Made up", "sha256": image.parse(data).sha256, "bytes": {}}
        for name, text in (("profile.json", json.dumps(profile)), ("checks.py", CHECKS + extra),
                           ("more.py", "def size(image):\n    return {'kib': len(image.prg) // 1024}\n")):
            with open(os.path.join(d.name, name), "w") as f:
                f.write(text)
        self.rom = os.path.join(d.name, "g.nes")
        with open(self.rom, "wb") as f:
            f.write(data)
        return d.name

    def go(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["check", *args])
        return code, out.getvalue()

    def test_what_passes(self):
        f = self.folder()
        self.assertEqual(self.go(f)[0], 0)
        code, text = self.go(f, self.rom)
        self.assertEqual(code, 0, text)
        self.assertRegex(text, r"passed   size +kib=32 .*\nskipped  missing +no such tool\nskipped  late +it is slow")
        self.assertRegex(self.go(f, self.rom, "--all")[1], "passed   late")
        self.assertRegex(self.go(f, self.rom, "late")[1], "^passed   late")
        self.assertEqual(self.go(f, self.rom, "missing")[0], 2)         # nothing was checked
        self.assertRegex(self.go(f, self.rom, "none")[1], "no check none; there are size, missing, late")

    def test_what_fails(self):
        code, text = self.go(self.folder("CHECKS += FAILS\n"), self.rom)
        self.assertEqual(code, 1)
        self.assertRegex(text, "failed   other +kib=32 .*expected kib=31\nfailed   wrong +rejected: it doesn't hold")
        self.assertRegex(self.go(self.folder("CHECKS += CHECKS\n"), self.rom)[1], "one name")
        f = self.folder()
        with open(self.rom, "ab") as g:
            g.write(b"\0")
        code, text = self.go(f, self.rom)
        self.assertEqual(code, 2, text)


if __name__ == "__main__":
    unittest.main()
