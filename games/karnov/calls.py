"""Two routines that run in every frame, each looked at alone: what they do is computed once and then applied.

The display queue has eight places, and its two operations are summed up over everything that can stand in it: the
addresses they may write, and their time. The sound driver keeps its own bytes, 00F0-00FF and 0300-03FF. Its states
are kept apart, one by one, while the rest of the game sees nothing of them; a call is followed for each of them.
"""
from functools import lru_cache

from tools.kit import sets
from tools.kit.lift import ANY, BYTE, mute_ports, mark, require, single
from tools.kit.local import Local, ways

# --- the display queue: add a command, or (in the interrupt) carry one out

ADD, SHOW, DONE = 0xC2C7, 0xE061, 0xE093
LENGTH, TAIL, HEAD, DATA = 0x70F, 0x710, 0x711, 0x712
INDEX = sets.setof(range(8))
DOMAIN = {LENGTH: INDEX | BYTE[8], **{c: INDEX for c in range(TAIL, DATA + 8)}}
QUEUED = {0x58, 0x59, *range(0x564, 0x624), *DOMAIN}
CONTROL = 9             # what goes to $2000


def inside(ram):
    return all(not ram[c] & ~values for c, values in DOMAIN.items())


class Display(Local):
    keep = range(0x800)

    def io_write(self, addr, value):
        # NMI stays on, and neither the mask nor the sprites are touched. https://www.nesdev.org/wiki/PPU_registers
        require(addr == 0x2000 and not value & ~sets.HIGH or addr in (0x2005, 0x2006, 0x2007), "the display queue changes another port")


def entries(pc):
    """All that the queue can hold when it is called, in cases that are followed one by one."""
    for slot in range(8):
        if pc == ADD:
            for n in (INDEX, BYTE[8]):
                yield {LENGTH: n, TAIL: BYTE[slot]}
        else:
            for command in range(8):
                yield {LENGTH: DOMAIN[LENGTH] & ~BYTE[0], HEAD: BYTE[slot], DATA + slot: BYTE[command]}
    if pc == SHOW:
        yield {LENGTH: BYTE[0]}


@lru_cache(maxsize=128)
def queue(program, state, pc, sp):
    """(cells it may write, least and most cycles)"""
    written, low, high = set(), 30000, 0
    for known in entries(pc):
        s = Display(program, pc, state, {CONTROL: sets.HIGH, **DOMAIN, **known}, sp)
        if pc == ADD:
            s.a = INDEX
        for t in ways(s, (DONE,) if pc == SHOW else (0x4FFF,), QUEUED):
            require(inside(t.ram) and t.hi < 3000, "the display queue leaves its bounds")
            written.update(w.cell for w in t.wrote)
            low, high = min(low, t.lo), max(high, t.hi)
    return tuple(sorted(written)), low, high


def display(m):
    require(m.nmi and m.busy == (m.pc == SHOW), "the display queue is used at another time")
    require(not m.ram[CONTROL] & ~sets.HIGH and inside(m.ram), "the display queue holds something else")
    require(m.pc != ADD or not m.a & ~INDEX, "no command for the display queue")
    m.at = m.pc
    written, low, high = queue(m.program, m.map, m.pc, m.sp)
    for c in written:
        m.ram[c] = DOMAIN.get(c, ANY)
    m.cut()
    m.spend(low, high)
    if m.at == ADD:
        m.implied("RTS")
    else:
        m.pc = DONE


# --- the sound driver: take a command, or play on

COMMAND, TICK, BANK = 0xA003, 0xA006, 13
OWNED = (*range(0xF0, 0x100), *range(0x300, 0x400))
ORDER = (0x300, 0x301)          # what a command changes
# The driver's state is all of its bytes that it reads before it writes them. The other ones are unknown at each call,
# so if this list were too short, the driver couldn't be followed.
LIVE = (*ORDER, 0xF5, 0xF6, *(c for c in range(0x302, 0x400) if c not in (0x307, 0x30B, 0x30D)))


class Driver(Local):
    # https://www.nesdev.org/wiki/APU, and nothing is connected from $4020 on with mapper 206
    # https://www.nesdev.org/wiki/INES_Mapper_206
    keep = [c for c in range(0x800) if c not in set(OWNED)]
    mute = mute_ports([0x2000, 0x2001, 0x2003, 0x2005, 0x2006, 0x4020], [*range(0x4000, 0x4014), 0x4020])
    ceiling = 30000

    def io_write(self, addr, value):
        require(0x4000 <= addr < 0x4014 or 0x4020 <= addr < 0x6000 or addr == 0x4015 and not any(v & 16 for v in sets.bits(value)),
                "the sound driver writes to $%04X" % addr)

    def io_read(self, addr):
        require(0x2000 <= addr < 0x4000 and addr & 7 in (0, 1, 3, 5, 6) or 0x4020 <= addr < 0x6000, "the sound driver reads $%04X" % addr)
        return ANY


class Order(Driver):
    keep = [c for c in range(0x800) if c not in set(OWNED) - set(LIVE[2:])]


def driver(program, state, pc, sp, a, z, private):
    """One call from one state of the driver: its state after it, and the cycles."""
    cells = ORDER if pc == COMMAND else LIVE
    s = (Order if pc == COMMAND else Driver)(program, pc, state, {c: BYTE[v] for c, v in zip(cells, private)}, sp)
    s.a, s.z = a, z
    require(s.run(NOWHERE) is None and not s.wrote, "the sound driver writes to the game's bytes, or isn't certain of its way")
    return bytes(single(s.ram[c], c) for c in cells), s.lo, s.hi


NOWHERE = mark(())
command = lru_cache(maxsize=4096)(driver)
tick = lru_cache(maxsize=131072)(driver)


@lru_cache(maxsize=256)
def played(program, state, pc, sp, a, z, sounds):
    after, low, high = set(), 30000, 0
    for private in sounds:
        if pc == COMMAND:
            got, lo, hi = command(program, state, pc, sp, a, z, private[:2])
            got += private[2:]
        else:
            got, lo, hi = tick(program, state, pc, sp, a, z, private)
        after.add(got)
        low, high = min(low, lo), max(high, hi)
    return frozenset(after), low, high


def sound(m):
    m.at = m.pc
    m.sound, low, high = played(m.program, m.map, m.pc, m.sp, m.a, m.z, m.sound)
    m.cut()
    m.implied("RTS")
    m.spend(low, high)


def private(ram):
    """The driver's state, which has to be known to the bit."""
    return bytes(single(ram[c], c) for c in LIVE)
