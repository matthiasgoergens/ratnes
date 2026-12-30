"""Where a cartridge's program stands in the processor's memory: the boards, as plain data.

A board's state is a tuple of small numbers, its registers, so it can be part of a key. A register that
isn't known is None, and so is every place that depends on it. Only what the processor can see of the
program is here: no CHR banks, no nametables, no interrupts of the board (`irq` says that it has some).

    b = board(image)                 # Unsupported if the board isn't listed
    s = b.start                      # the registers at power-on, as `ratnes` has them; b.powers(): all cases
    s = b.write(s, 0x8000, 3)        # after a write; the byte in ROM counts where there are bus conflicts
    b.offset(s, 0xC000)              # the place in PRG ROM, or None: RAM, nothing, or not known
    b.name(offset)                   # "BB:AAAA", as tools/banked and tools/writers write places

The rules are those of crates/cart/src/board; tests/test_kit.py plays random writes on both.
https://www.nesdev.org/wiki/Mapper
"""
from typing import NamedTuple


class Unsupported(ValueError):
    """No such board here. crates/cart may still have it."""


class Latch(NamedTuple):
    """A board with one register that every write from `low` on sets."""
    size: int            # of the window that it switches
    window: int          # the first address of that window; the rest of the program is fixed
    shift: int
    mask: int
    fixed: str           # what the rest shows: "last" or "first" bank, or "" if there is no rest
    conflicts: object    # submapper -> whether the byte in ROM is ANDed to the one written
    low: int = 0x8000


# https://www.nesdev.org/wiki/UxROM, CNROM, AxROM, Color_Dreams, GxROM, BNROM,
# INES_Mapper_034, INES_Mapper_071, INES_Mapper_180
LATCHES = {
    2: Latch(0x4000, 0x8000, 0, 255, "last", lambda sub: sub != 1),
    7: Latch(0x8000, 0x8000, 0, 7, "", lambda sub: sub == 2),
    11: Latch(0x8000, 0x8000, 0, 3, "", lambda sub: sub == 2),
    34: Latch(0x8000, 0x8000, 0, 255, "", lambda sub: True),
    66: Latch(0x8000, 0x8000, 4, 3, "", lambda sub: True),
    71: Latch(0x4000, 0x8000, 0, 15, "last", lambda sub: False, 0xC000),
    180: Latch(0x4000, 0xC000, 0, 7, "first", lambda sub: True),
}


class Board:
    """What the boards have in common. A subclass says what a write does and which bank a window shows."""
    irq = False
    unit = 0x4000        # the bank size that places are named by
    fixed = 1            # how many banks at the end of the program always stand at the end of memory
    start = ()

    def __init__(self, image):
        self.mapper, self.submapper, self.prg = image.mapper, image.submapper, image.prg
        self.size = len(image.prg)

    def powers(self):
        """States that together cover everything the board can hold at power-on, each with a known reset vector."""
        unknown = tuple(None for _ in self.start)
        return [unknown] if self.byte(unknown, 0xFFFC) is not None else [(n,) for n in range(self.size // self.unit)]

    def write(self, state, addr, value):
        return state

    def bank(self, state, addr):
        """(number of the bank, its size) that the window with this address shows; the number may be None."""
        return 0, 0x8000

    def offset(self, state, addr):
        if addr < 0x8000:
            return None
        n, size = self.bank(state, addr)
        return None if n is None else (n * size + (addr & size - 1)) % self.size

    def byte(self, state, addr):
        at = self.offset(state, addr)
        return None if at is None else self.prg[at]

    def conflict(self, state, addr, value):
        """The value that the register sees while the ROM drives the bus too."""
        rom = self.byte(state, addr)
        return None if rom is None or value is None else value & rom

    def home(self, n):
        """The address at which bank n of `unit` bytes is usually seen."""
        behind = (self.size // self.unit - n) * self.unit
        return 0x10000 - behind if behind <= self.fixed * self.unit else 0x8000

    def name(self, at):
        """BB:AAAA for a place in PRG ROM."""
        return "%02X:%04X" % (at // self.unit, self.home(at // self.unit) + at % self.unit)

    def parse(self, text):
        """The place that BB:AAAA names."""
        n, a = text.split(":")
        return (int(n, 16) * self.unit + (int(a, 16) & self.unit - 1)) % self.size


class Nrom(Board):
    """Nothing to switch. CNROM and mapper 13 switch only CHR, so to the processor they are the same, and so is an
    MMC1 whose PRG lines aren't connected (submapper 5): https://www.nesdev.org/wiki/NES_2.0_submappers"""
    def __init__(self, image):
        super().__init__(image)
        self.unit = min(self.unit, self.size)


class LatchBoard(Board):
    start = (0,)

    def __init__(self, image):
        super().__init__(image)
        self.rule = LATCHES[self.mapper]
        self.unit = self.rule.size
        self.conflicts = self.rule.conflicts(self.submapper)

    def write(self, state, addr, value):
        r = self.rule
        if addr < r.low:
            return state
        if self.conflicts:
            value = self.conflict(state, addr, value)
        return (None if value is None else (value >> r.shift & r.mask) % (self.size // r.size),)

    def home(self, n):
        return 0xC000 if self.rule.fixed == "first" and n else super().home(n)

    def bank(self, state, addr):
        r = self.rule
        if r.size == 0x8000 or addr & r.size == r.window & r.size:
            return state[0], r.size
        return (self.size // r.size - 1 if r.fixed == "last" else 0), r.size


class Bnrom(LatchBoard):
    """Mapper 34 is one of two boards: https://www.nesdev.org/wiki/INES_Mapper_034"""
    def __init__(self, image):
        if image.submapper == 1 or image.submapper != 2 and len(image.chr) > 0x2000:
            raise Unsupported("mapper 34 as NINA-001")
        super().__init__(image)


class Mmc1(Board):
    """https://www.nesdev.org/wiki/MMC1: registers (writes so far, their bits, PRG mode, PRG bank).

    A second write in the cycle after another is ignored by the chip; that is for the caller to know."""
    start = (0, 0, 3, 0)

    def __init__(self, image):
        super().__init__(image)
        if self.size > 0x40000 or self.submapper == 7:
            raise Unsupported("an MMC1 with more than 256 KiB of PRG ROM, or wired as submapper 7")

    def powers(self):
        # In mode 3 the last bank has the vectors, in the others any bank can have them.
        return [(None, None, 3, None)] + [(None, None, m, b) for m in (0, 2) for b in range(self.size // 0x4000)]

    def write(self, state, addr, value):
        n, bits, mode, prg = state
        if addr < 0x8000:
            return state
        if value is None:
            return None, None, None, None
        if value & 0x80:
            return 0, 0, 3, prg
        reg = addr >> 13 & 3
        if n is None:       # it may be the fifth
            return None, None, None if reg == 0 else mode, None if reg == 3 else prg
        if bits is not None:
            bits |= (value & 1) << n
        if n < 4:
            return n + 1, bits, mode, prg
        if reg == 0:
            return 0, 0, None if bits is None else bits >> 2 & 3, prg
        return 0, 0, mode, bits if reg == 3 else prg

    def bank(self, state, addr):
        mode, prg = state[2:]
        high = addr >= 0xC000
        if mode == 2 and not high:
            return 0, 0x4000
        if mode == 3 and high:
            return self.size // 0x4000 - 1, 0x4000
        if mode is None or prg is None:
            return None, 0x4000
        return (prg & 15 if mode > 1 else prg & 14 | high), 0x4000


class Mmc3(Board):
    """https://www.nesdev.org/wiki/MMC3: registers (bank select, R6, R7). Its interrupt isn't here."""
    def __init__(self, image):
        super().__init__(image)
        if self.mapper == 4 and self.submapper == 5:
            raise Unsupported("mapper 4 as T9552")

    irq = True
    unit = 0x2000
    fixed = 2
    start = (0, 0, 0)
    swaps = True

    def write(self, state, addr, value):
        select, r6, r7 = state
        if not 0x8000 <= addr < 0xA000:
            return state
        if not addr & 1:
            return None if value is None else value & 0x47, r6, r7
        if value is not None:
            value = (value & 0x3F) % (self.size // 0x2000)
        if select is None:
            return None, None, None
        if select & 7 == 6:
            return select, value, r7
        if select & 7 == 7:
            return select, r6, value
        return state

    def bank(self, state, addr):
        select, r6, r7 = state
        slot, last = addr >> 13 & 3, self.size // 0x2000 - 1
        if slot == 3:
            return last, 0x2000
        if slot == 1:
            return r7, 0x2000
        if not self.swaps:
            return (last - 1 if slot == 2 else r6), 0x2000
        if select is None:
            return None, 0x2000
        swapped = select >> 6 & 1
        return (last - 1 if (slot == 2) != bool(swapped) else r6), 0x2000


class Namco108(Mmc3):
    """https://www.nesdev.org/wiki/INES_Mapper_206: an MMC3 without its interrupt and without the swap."""
    irq = False
    swaps = False

    def bank(self, state, addr):
        # Submapper 1 has 32 KiB wired straight to the processor.
        return (0, 0x8000) if self.submapper == 1 else super().bank(state, addr)


KINDS = {0: Nrom, 1: Mmc1, 3: Nrom, 4: Mmc3, 13: Nrom, 34: Bnrom, 206: Namco108,
         **{n: LatchBoard for n in LATCHES}}


def board(image):
    """The board of an image."""
    kind = KINDS.get(image.mapper)
    if kind is None:
        raise Unsupported("mapper %d isn't in tools/kit/boards.py" % image.mapper)
    b = (Nrom if (image.mapper, image.submapper) == (1, 5) else kind)(image)
    if not b.size or b.size % b.unit:
        raise Unsupported("mapper %d with %d bytes of PRG ROM" % (image.mapper, b.size))
    return b
