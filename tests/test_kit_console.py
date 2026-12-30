"""The rules of tools/kit/console.py on made-up games: what they say a byte can be after so many vertical blanks must
hold in every run of `ratnes`, whatever is pressed, and what they can't vouch for must be refused."""
import contextlib
import io
import os
import random
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [p for p in (ROOT, HERE) if p not in sys.path]
from harness import RATNES, ines  # noqa: E402
from test_clocked import asm, h  # noqa: E402
from tools.kit import console, explore, image, sets  # noqa: E402
from tools.kit.console import Console  # noqa: E402
from tools.kit.lift import BYTE, Program, Rejected, mark  # noqa: E402

TURNS = 60
PAD = [h("A2 01 8E 16 40 CA 8E 16 40 A0 08"), ("pad",), h("AD 16 40 4A 26 10 88"), (0xD0, "pad")]


def pieces(rnd):
    """What a handler does with the buttons in $10 (A in bit 7, Right in bit 0), in some order. $20 to $23 and $30 on
    are its state."""
    n = lambda: bytes([rnd.randrange(1, 256)])
    return [
        [h("A5 10 29 80"), (0xF0, "a"), h("E6 20"), ("a",)],                            # A counts up
        [h("A5 10 29 40"), (0xF0, "b"), h("C6 20"), ("b",)],                            # B counts down
        [h("A5 20 29 07 AA BD 00 E0 85 30 AA F6 40")],                                  # a table, then an index from it
        [h("A5 10 29 01"), (0xF0, "c"), h("A5 21 18 69") + n() + h("85 21"), ("c",)],    # Right adds
        [h("A5 21 C9") + n(), (0x90, "d"), h("A9 00 85 21 E6 22"), ("d",)],              # over a limit: back to 0
        [h("A5 22 4A"), (0x90, "e"), h("A5 20 49") + n() + h("85 23"), ("e",)],          # every other time
        [h("A5 20 85 50 A9 00 85 51 A9 E0 85 52 A4 30 B1 51 85 53")],                    # through a pointer
    ]


def game(rnd=None, body=(), blanks=2, before=b""):
    """Waits for the picture, switches NMI on and spins at a jump to itself; all else is in the handler."""
    if rnd:
        parts = pieces(rnd)
        rnd.shuffle(parts)
        body = [x for part in parts for x in part]
    wait = lambda i: [("w%d" % i,), h("2C 02 20"), (0x10, "w%d" % i)]
    reset = asm(0xC000, [h("78 D8 A2 FF 9A A9 00 8D 00 20 8D 01 20 A9 40 8D 17 40")] + [x for i in range(blanks) for x in wait(i)]
                + [before, h("A9 80 8D 00 20"), ("idle",), (0x4C, "idle")])
    nmi = asm(0xD000, [h("48 8A 48 98 48 AD 02 20 A9 00 8D 03 20 A9 02 8D 14 40 E6 1A")] + PAD + list(body) + [h("68 A8 68 AA 68 40")])
    prg = bytearray(0x8000)
    table = bytes((rnd or random).randrange(16) for _ in range(16))
    for at, code in ((0xC000, reset), (0xD000, nmi), (0xE000, table), (0xFFFA, h("00 D0 00 C0 00 C0"))):
        prg[at - 0x8000:at - 0x8000 + len(code)] = code
    return ines(bytes(prg), bytes(0x2000))


def start(data, kind=Console):
    """The state at the jump to itself, and the places where the program waits."""
    program = Program(image.parse(data))
    waits = console.loops(program)
    m = kind(program)
    while True:
        if m.pc not in waits:       # two waits can stand one behind the other
            assert m.run(mark(waits)) is None
        if waits[m.pc] == "idle":
            return m
        m.wait_for_blank()


def blank(m):
    out = list(m.blank())
    for t in out:
        t.cut()
    for t in out[1:]:
        out[0].join(t)
    return out[0]


class ConsoleRules(unittest.TestCase):
    def runs(self, data, pads):
        """RAM after each frame, from `ratnes pipe`."""
        with tempfile.TemporaryDirectory() as d:
            rom = os.path.join(d, "g.nes")
            with open(rom, "wb") as f:
                f.write(data)
            cmds = "".join("step_n 1 %02x 00\npeek 0000 2048\n" % p for p in pads) + "quit\n"
            res = subprocess.run([RATNES, "pipe", rom], input=cmds.encode(), stdout=subprocess.PIPE, timeout=120)
        rows = [bytes.fromhex(line.split()[3]) for line in res.stdout.decode().splitlines() if line.startswith("ok peek")]
        self.assertEqual(len(rows), len(pads))
        return rows

    def test_every_run_stays_within_the_sets(self):
        narrow = 0
        for seed in range(6):
            rnd = random.Random(seed)
            data = game(rnd)
            after = [start(data)]
            for _ in range(TURNS):
                after.append(blank(after[-1].copy()))
            narrow += sum(sets.count(after[9].ram[a]) < 200 for a in (0x20, 0x21, 0x22, 0x30, 0x53))
            for style in range(3):
                held = [rnd.randrange(256) for _ in range(TURNS)]
                pads = [held[i // (1, 4, 16)[style] % TURNS] for i in range(TURNS)]
                for i, ram in enumerate(self.runs(data, pads)):
                    n = ram[0x1A]       # how many blanks the handler has seen
                    if n:
                        wrong = ["%04X=%02X" % (a, ram[a]) for a in range(0x800) if not after[n].ram[a] >> ram[a] & 1]
                        self.assertEqual(wrong, [], "seed %d, frame %d" % (seed, i))
                        # a bound that is never above what happens, nor far below it
                        self.assertIn(i + 1 - after[n].frames, range(3), "seed %d, frame %d" % (seed, i))
                self.assertGreater(n, TURNS - 5)
        self.assertGreater(narrow, 15)

    def test_an_invariant(self):
        """What holds after any number of blanks covers what holds after a few."""
        m = start(game(random.Random(3)))
        m.ram[0x1A] = (1 << 256) - 1
        rows = explore.settle([m], lambda s: [blank(s)])
        self.assertLess(len(rows), 3)       # before the first blank the flag has been read
        for _ in range(20):
            m = blank(m)
            self.assertTrue(any(r.covers(m) for r in rows))
        self.assertLess(sets.count(rows[-1].ram[0x30]), 9)

    def test_buttons_can_be_ruled_out(self):
        class Halt(Console):
            """Right is never pressed."""
            def button(self, port, n):
                return super().button(port, n) & (sets.setof(range(0, 256, 2)) if n == 7 else sets.ANY)
        a, b = start(game(random.Random(1))), start(game(random.Random(1)), Halt)
        for _ in range(5):
            a, b = blank(a), blank(b)
        self.assertGreater(sets.count(a.ram[0x21]), 1)
        self.assertEqual(b.ram[0x21], BYTE[0])

    def test_the_example_of_the_guide(self):
        """docs/toolkit.md, as it stands there: holding Right speeds up to 5 a frame, and 200 is the goal."""
        run = [h("A5 10 29 01"), (0xD0, "right"), h("A9 00 85 21"), (0x4C, "go"), ("right",),
               h("A5 21 C9 05"), (0xB0, "go"), h("E6 21"), ("go",), h("A5 20 18 65 21"), (0x90, "in"), h("A9 FF"), ("in",), h("85 20")]
        data = game(body=run)
        with open(os.path.join(ROOT, "docs", "toolkit.md")) as f:
            code = f.read().split("```python\n")[1].split("```")[0]
        with tempfile.TemporaryDirectory() as d:
            rom = os.path.join(d, "game.nes")
            with open(rom, "wb") as f:
                f.write(data)
            names, out = {}, io.StringIO()
            with contextlib.redirect_stdout(out):
                exec(compile(code.replace('"game.nes"', repr(rom)), "docs/toolkit.md", "exec"), names)
        bound = names["bound"]
        self.assertEqual(out.getvalue(), "%d frames at least\n" % bound)
        self.assertGreater(len(names["known"]), 200)
        real = next(i for i, ram in enumerate(self.runs(data, [0x80] * 60)) if ram[0x20] >= 200) + 1
        self.assertIn(real - bound, range(3))
        m = names["m"]
        below, none = explore.cheapest([(m.frames, m)], names["step"], bound, lambda m: m.ram[0x20] >> 200)
        self.assertEqual((len(below) > 200, none), (True, None))

    def refuse(self, why, **more):
        with self.assertRaisesRegex(Rejected, why):
            m = start(game(**more))
            for _ in range(3):
                m = blank(m)

    def test_refusals(self):
        blank(start(game()))
        slow = [h("A2 00 A0 18"), ("l",), h("CA"), (0xD0, "l"), h("88"), (0xD0, "l")]
        self.refuse("cycles|lasts", body=slow)
        self.refuse("sample playback", body=[h("A9 10 8D 15 40")])
        self.refuse("leaves something|stack", body=[h("48")])
        self.refuse("leaves NMI off", body=[h("A9 00 8D 00 20")])
        self.refuse("official|\\$", body=[h("02")])
        self.refuse("flag may be up", blanks=0)
        self.refuse("IRQ|lets|unmask", before=h("58"))


if __name__ == "__main__":
    unittest.main()
