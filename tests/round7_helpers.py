"""Small programs and files for tests/test_liftcheck_round7.py.

Two shapes of a false claim are used again and again:

- `Frame.forever`: a file that says that the goal is never met, for a program whose
  interrupt handler has one instruction under test. Where that instruction misses the
  goal byte the claim is true, for any bound. With another operand it stores 1 there,
  so the goal is met after one frame, and the same file claims far too much.
- `Frame.once`: a handler that does something to a byte of the price and then meets
  the goal, so one frame is the whole truth. The file is honest if what the
  instruction adds to the price is taken from the rows after it. If it is not, the
  price is one frame higher for nothing, and the file claims two frames.

The rows are told by their whole price (`level`), and `g` is what is left of it after
the bytes of the price.
"""
import os
import re
import subprocess
import tempfile

from tests import harness
from tests import test_liftcheck as lift
from tests.test_lift_book import CELL_X, IRQ_OFF, UNKNOWN, Row, exact
from tests.test_lift_joint import GOALS, Contract, Joint, Side, make_cert, pack_joint, run_files
from tests.test_lift_v3 import pack_cert_v3, pot_v3, power_on_member
from tests.test_liftcheck import TB_ANY, TB_FALSE, TB_TRUE, make_rom

DONE = 0x20             # the goal: this byte is 1
MISS = 0x21             # its neighbour, which nobody asks about
SLOT = 0x11
TERM = 0x10
EVER = 1000             # a bound that only a program that never meets the goal has
LEVEL = 50              # the price at the start of every file
WAIT = 0x8008           # where the main program waits for the interrupt

WHOLE, ZERO_ONLY = 0, 1     # the first two sets of every file


def main_code(stack=None):
    """Turns the interrupt on and waits. With stack it moves the stack pointer first."""
    first = b"" if stack is None else bytes([0xA2, stack, 0x9A])
    at = len(first)
    return first + bytes([
        0xA9, 0x80,                 # 8000 LDA #$80
        0x2C, 0x02, 0x20,           # 8002 BIT $2002
        0x8D, 0x00, 0x20,           # 8005 STA $2000
        0x4C, 0x08 + at, 0x80,      # 8008 JMP $8008
    ])


def rom_of(handler, sub=b"", stack=None):
    """handler at $8040, sub at $8080."""
    return make_rom(main_code(stack), bytes(handler).ljust(0x40, b"\xEA") + bytes(sub))


class Frame:
    """The rows of main_code and of a handler, with a price of the terms given."""

    def __init__(self, known=(), terms=(), stack=None, facts=(), per=1):
        self.known, self.terms, self.per = dict(known), list(terms), per
        self.at = 0 if stack is None else 3
        self.s = 0xFD if stack is None else stack
        self.stack, self.facts = stack, list(facts)
        self.clock = iter(range(20000, 0, -100))

    def pushed(self):
        """What the interrupt leaves on the stack."""
        low = WAIT + self.at & 0xFF
        return {0x100 + self.s: exact(0x80), 0x100 + (self.s - 1) % 256: exact(low),
                0x100 + (self.s - 2) % 256: IRQ_OFF}

    def row(self, name, pc, level=0, ram=(), **more):
        known = {DONE: exact(0), **self.known, **dict(ram)}
        worth = sum(f[known[a][0]] for a, f in self.terms if a < 2048)
        ones = [*self.facts, *more.pop("ones", [])]
        return Row(name, pc, LEVEL + level - worth, known, ones=sorted(ones), **{"s": self.s, **more})

    def main(self):
        at, paid, on = self.at, self.per, {"enabled": TB_TRUE}
        first = [] if self.stack is None else [
            self.row("stack", 0x8000, s=0xFD),
            self.row("move", 0x8002, s=0xFD, ones=[(CELL_X, 2)], cuts=[CELL_X])]
        return first + [
            self.row("on", 0x8000 + at),
            self.row("clear", 0x8002 + at, a=exact(0x80)),
            self.row("early", 0x8005 + at, a=exact(0x80), vblank=TB_FALSE),
            self.row("late", 0x8005 + at, paid, a=exact(0x80), vblank=TB_TRUE),
            self.row("wait", WAIT + at, inhibit=TB_ANY, **on),
            self.row("due", WAIT + at, paid, inhibit=TB_ANY, pending=TB_TRUE, **on),
        ]

    def inner(self, name, pc, level=None, ram=(), **more):
        """A row of the handler, by which the frame is paid."""
        level = self.per if level is None else level
        s = (self.s - 3) % 256
        return self.row(name, pc, level, {**self.pushed(), **dict(ram)},
                        **{"s": s, "enabled": TB_TRUE, "wait": next(self.clock), **more})

    def contract(self, rows, writes, exits=()):
        main = self.main()
        entry = Row(**{**vars(main[0]), "name": "entry"})
        return Contract(entry, sorted({*writes, *self.pushed()}), list(exits), [*main, *rows])

    def forever(self, rows, writes, sets=(), others=(), **more):
        """One book, which never leaves. others are more contracts, from number 1 on."""
        return Joint([Side([self.contract(rows, writes), *others], more.pop("cells", set()), more.pop("ties", set()))],
                     sets=[set(range(256)), {0}, *sets],
                     **{"relations": [], "kinds": {}, "pairs": [], "per": self.per, "cell": DONE,
                        "terms": self.terms, "bonds": [(0, [0], [])], **more})

    def once(self, rows, writes, level, sets=(), ram=(), **more):
        """rows, and then the store that meets the goal, at $8060 and $8062."""
        less = {k: more.pop(k) for k in ("s", "y") if k in more}
        rows = [*rows, self.inner("one", 0x8060, level, ram, **less),
                self.inner("goal", 0x8062, level, ram, a=exact(1), **less)]
        end = self.inner("exit", 0x8064, level, {**dict(ram), DONE: exact(1)}, **less)
        joint = self.forever(rows, [*writes, DONE], sets, **more)
        joint.sides[0].contracts[0].exits = [end]
        joint.bonds = [(0, [0], [1])]
        return joint


def once_handler(code):
    """code at $8040, then a jump to the store that meets the goal."""
    code = bytes(code)
    assert len(code) <= 0x1D
    return (code + bytes([0x4C, 0x60, 0x80])).ljust(0x20, b"\xEA") + bytes([0xA9, 1, 0x85, DONE, 0x40])


def goal_cert(bound, zeros=(), nodes=None):
    """Power-on, and what an exit goes to. With nodes the checker may follow a row for that
    many instructions only, so that the file proves nothing without its books."""
    zeros = sorted({DONE, *zeros})
    if nodes is None:
        return make_cert(bound, zeros)
    members = [power_on_member(bound, zeros, [1]),
               lift.member_rec(h=0, kind=lift.KIND_ZERO, started=TB_TRUE, aux0=0, aux1=0), lift.all_states_member()]
    return pack_cert_v3(bound, GOALS, members, [pot_v3()] * 3, max_nodes=nodes)


def check(rom, cert, joint, *args, pack=pack_joint):
    """liftcheck ROM CERT --joint FILE."""
    data = joint if isinstance(joint, bytes) else pack(joint)
    return run_files(rom, cert, ("--joint", "joint", *args), joint=data)


def frame_of_goal(rom, goal, frames, *args, movie=None):
    """The number of the first frame at whose end the emulator has 1 in the goal byte, or
    None. movie writes a film to the path it is given. The interrupt is turned on right
    after power-on here, which only a console without the PPU's warm-up time obeys, so
    that is switched off."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "rom.nes")
        with open(path, "wb") as f:
            f.write(rom)
        if movie is not None:
            movie(os.path.join(folder, "film.rnm"))
            args = (*args, "--movie", os.path.join(folder, "film.rnm"))
        result = harness.ratnes("run", path, "--frames", frames, "--ppu-warmup", "off",
                                "--split", f"goal=ram:eq:{goal:04X}:01", *args)
    out, errors = (b.decode("utf-8", "replace") for b in (result.stdout, result.stderr))
    if "split 'goal' did not occur during the run" in errors:
        return None
    if result.returncode != 0:
        raise AssertionError(errors + out)
    hits = re.findall(r"^split goal at=end frame=(\d+) ", out, re.M)
    return int(hits[0]) if hits else None


def launch(argv, files, folders=(), **more):
    """liftcheck with these arguments, in a folder with these files, whose names may be
    anything. more goes to subprocess.run, in place of what is caught otherwise."""
    with tempfile.TemporaryDirectory() as folder:
        for name in folders:
            os.mkdir(os.path.join(folder, name))
        for name, data in files.items():
            with open(os.path.join(folder, name), "wb") as f:
                f.write(data)
        return subprocess.run([os.path.abspath(lift.LIFTCHECK), *map(str, argv)], cwd=folder, text=True, timeout=60,
                              **{"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, **more})


__all__ = ["CELL_X", "DONE", "EVER", "Frame", "LEVEL", "MISS", "SLOT", "TERM", "UNKNOWN", "WAIT", "WHOLE", "ZERO_ONLY",
           "check", "exact", "frame_of_goal", "goal_cert", "launch", "main_code", "once_handler", "rom_of"]
