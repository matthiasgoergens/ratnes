"""Pieces of the program that the conditional route bound is made of, looked at one by one (tools/kit/local.py).

What they say holds for one call. That the calls come as the route has them, that interrupts and the rest of the game leave
the `KEPT` bytes alone, and that the routines in `assumed` return and do so too, are premises, named in README.md.
"""
from tools.kit import sets
from tools.kit.lift import BYTE, require
from tools.kit.local import RET, Local, ways

MODE = 0x10
STATE, HEAD, MASK, HP, TIME = 0x6CF, 0x6D0, 0x6D1, 0x6D2, 0x6D5
X, Y, STEPS, END = 0x6DA, 0x6DB, 0x6DE, 0x6F8
BANKS = (None, 8, 12)       # and the last two, which are always there
CAMERA = (0x9F, 0xA0, 0xC4, 0xC5)
SETUP = (0x11, 0x12, 0x5E, 0x61, 0x6CE)
KEPT = frozenset((MODE, *CAMERA, *SETUP, *range(STATE, END)))


def phases(n):
    """The values of STATE in one phase: the upper bits say whether the boss flashes."""
    return sets.setof(range(n, 256, 16))


class Block(Local):
    keep = KEPT
    assumed = {0xC81D: None, 0xC2C7: None, 0xCBAD: (0xABC5,)}

    def __init__(self, program, pc, phase=None):
        super().__init__(program, pc, BANKS, {MODE: BYTE[11]})
        if phase is not None:
            self.ram[STATE] = phases(phase)


def paths(block, stops=(RET,), writes=()):
    return ways(block, stops, writes)


def rom(program, addr):
    return program.board.byte(BANKS, addr)


def expect(fine, m, what):
    require(fine, "%s, at $%04X" % (what, m.at))
