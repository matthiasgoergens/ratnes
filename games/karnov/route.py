"""Check local ROM obligations for the ordinary stage-nine route, not global reachability."""
from tools.kit import sets
from tools.kit.lift import ANY, BYTE, Program, require, single

from . import boss
from .block import CAMERA, MODE, SETUP, STATE, TIME, Block, expect, paths

X, Y, DIR, TICK = CAMERA
IDLE = sets.setof(range(128))
RIGHT = sets.setof(range(144, 256))
# Bank C in the $A000 window, and fixed banks E, F.
START = (0, 12)
GUARD = (144, 0)
LOAD = 209      # frames from Start until play first reads the controllers, less one: see prefix.py


def sites(p):
    """Raw occurrences, including data. This cannot rule out indirect or stray writes."""
    def find(hex_bytes):
        word = bytes.fromhex(hex_bytes)
        i = p.prg.find(word)
        while i >= 0:
            yield i
            i = p.prg.find(word, i + 1)

    stores = list(find("85 10"))
    require(stores == [0x1c1c7] and not list(find("4c c7 c1")), "unexpected mode setter")
    calls = list(find("20 c7 c1"))
    require(len(calls) == 22, "mode call count")
    for i in calls:
        require(i % 8192 in range(2, 8190) and p.prg[i - 2] == 0xa9, "mode without LDA #")
    high = [(i, p.prg[i - 1]) for i in calls if p.prg[i - 1] >= 16]
    require(high == [(0x18caf, 16), (0x1df3a, 17)], "unexpected high mode site")
    for mode, expected in ((11, 0xd5cf), (16, 0xdf0f), (17, 0xdf5e)):
        s = Block(p, 0xc049)
        s.ram[MODE] = BYTE[mode]
        require(list(paths(s, (expected,))), "missing mode dispatch")
    return len(calls)


def origin(p):
    # Both branches of the checkpoint test. The fractional counter is
    # separate, cleared along with $44..$E8 on the direct start.
    s = Block(p, 0xa08a)
    s.ram[0x61] = BYTE[8]
    for t in paths(s, (0xa0a1,), (X, Y)):
        expect((single(t.ram[X]), single(t.ram[Y])) == START, t, "level origin")
    for t in paths(Block(p, 0xd19b), (0xd1a6,), (*CAMERA, *SETUP)):
        expect(t.ram[TICK] == BYTE[0], t, "fractional origin")


def guard(p):
    """Check both sides of each comparison before the boss is initialized."""
    for direction in (IDLE, sets.HIGH):
        for x in (ANY ^ RIGHT, RIGHT):
            for y in (BYTE[0], ANY ^ BYTE[0]):
                s = Block(p, 0xdb34)
                s.ram[DIR], s.ram[X], s.ram[Y] = direction, x, y
                goal = x == RIGHT and y == BYTE[0]
                pc = 0xdbe8 if direction != IDLE else 0xdb53 if goal else 0xdbcb
                for t in paths(s, (0xdb53, 0xdbcb, 0xdbe8), (DIR,)):
                    expect(t.pc == pc, t, "boss entry guard")


def delta(t):
    """Net tile displacement without coordinate wrap (an explicit route premise)."""
    total = 0
    for w in t.wrote:
        if w.cell in (X, Y):
            expect(w.name in ("INC", "DEC"), t, "camera writer")
            total += (1 if w.name == "INC" else -1) * (1 if w.cell == X else -1)
    return total


def camera(p):
    origin(p)
    guard(p)
    # Split on direction and active bits. Both values of the update
    # flag at $B8EC, and every other low bit, are included in each set.
    for control in range(0, 256, 16):
        for tick in range(16):
            s = Block(p, 0xa021)
            s.ram[DIR] = sets.setof(range(control, control + 16))
            s.ram[TICK] = BYTE[tick]
            for t in paths(s, writes=CAMERA):
                post = single(t.ram[TICK])
                expect(post < 16, t, "fractional range")
                expect(16 * delta(t) + post - tick <= 1, t, "camera rate")
    return 16 * (GUARD[0] - START[0] + START[1] - GUARD[1])


def setup(p):
    """One entry and 13 redraws. Forget all scratch data between calls."""
    s = Block(p, 0xdb53)
    s.ram[0x61], s.ram[DIR] = BYTE[8], IDLE
    for t in paths(s, (0xdbe8,), (0x5e, 0x11, 0x12, 0x6ce, *range(STATE, TIME + 1))):
        expect((t.ram[0x5e], t.ram[0x12], t.ram[0x6ce]) == (BYTE[8], BYTE[0], BYTE[2]),
               t, "summon initialization")
        boss.initialized(t)
    for tick in range(13):
        s = Block(p, 0xd5f0)
        s.ram[0x61], s.ram[0x5e], s.ram[0x6ce] = BYTE[8], BYTE[8], BYTE[2]
        s.ram[DIR], s.ram[0x12] = IDLE, BYTE[tick]
        for t in paths(s, (0xda2d,), (0x12, 0x5e)):
            expect(t.ram[0x5e] == BYTE[13 if tick == 12 else 8], t, "summon duration")
            expect(t.ram[0x12] == BYTE[tick + 1], t, "summon timer")
    s = Block(p, 0xd5f0)
    s.ram[0x5e] = BYTE[13]
    require(list(paths(s, (0xdbfc,))), "boss dispatch")
    return 14


def check(im):
    p = Program(im)
    calls = sites(p)
    scroll, intro, (live, dying) = camera(p), setup(p), boss.check(p)
    total = scroll + intro + live + dying
    return {"mode_calls": calls, "camera": scroll, "setup": intro, "live": live, "death": dying,
            "after_load": total, "frames": total + LOAD}
