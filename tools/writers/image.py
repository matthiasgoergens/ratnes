"""The image as the store analysis sees it: the board, and copies of code in cartridge RAM.

A place is an offset: into PRG ROM, or WRAM + offset for code that runs from cartridge RAM. It is
written BB:AAAA, as tools/kit/boards.py names it, or wram:AAAA; tools/banked writes places the same way.

https://www.nesdev.org/wiki/MMC1
"""
from tools.kit import boards, cpu, image
from tools.kit.cpu import FORMAT, MODIFY, STORES  # noqa: F401  (engine.py and others take them from here)

WRAM = 512 * 1024
BANK = 0x4000

# opcode -> (name, mode, length), the 151 official ones.
OPS = {o.code: (o.name, o.mode, o.length) for o in cpu.OPS if o.official}


class Image:
    """A mapping, which is part of every key of the analysis, is (mode, bank, ram) for an MMC1: the PRG mode
    0, 2 or 3, the PRG register's bank, and whether the cartridge RAM answers. For every other board it is
    (registers, None, ram) with the registers of tools/kit/boards.py. None means that it isn't known."""

    def __init__(self, data, copies=()):
        rom = image.parse(data)
        self.board = boards.board(rom)
        self.mapper, self.prg = rom.mapper, rom.prg
        if len(self.prg) & len(self.prg) - 1:
            raise ValueError("%d bytes of PRG ROM: not a power of two" % len(self.prg))
        self.banks = max(1, len(self.prg) // BANK)
        self.serial = self.mapper == 1
        self.switches = not self.serial and self.board.start != ()
        self.copies = []
        for bank, frm, to, length in copies:
            base = bank * self.board.unit + (frm & self.board.unit - 1)
            if not (base + length <= len(self.prg) and 0x6000 <= to and to + length <= 0x8000):
                raise ValueError("a copy lies outside PRG ROM or cartridge RAM")
            self.copies.append((to, to + length, base))

    def maps(self, fixed=False):
        """Every mapping that the board can have at power-on; `fixed`: only what `ratnes` starts with."""
        if self.serial:
            return [(mode, bank, None) for mode in ((3,) if fixed else (3, 2, 0)) for bank in range(self.banks)]
        if fixed or not self.switches:
            return [(self.board.start, None, False)]
        unknown = (tuple(None for _ in self.board.start), None, False)
        if self.board.byte(unknown[0], 0xFFFC) is not None:
            return [unknown]
        return [((n,), None, False) for n in range(len(self.prg) // self.board.unit)]

    def rom(self, m, addr):
        """The PRG offset that a CPU address from $8000 on names, or None."""
        if not self.serial:
            return self.board.offset(m[0], addr)
        mode, bank, _ = m
        high = addr >= 0xC000
        if mode == 3:
            b = self.banks - 1 if high else bank
        elif mode == 2:
            b = bank if high else 0
        elif mode == 0 and bank is not None:
            b = bank & 0xE | high
        else:
            b = None
        return None if b is None else (b % self.banks) * BANK + (addr & 0x3FFF)

    def copy(self, addr):
        for lo, hi, base in self.copies:
            if lo <= addr < hi:
                return base + addr - lo
        return None

    def byte(self, m, addr):
        """The byte at a CPU address if it is in PRG ROM or in a stated copy, else None."""
        if addr >= 0x8000:
            p = self.rom(m, addr)
        else:
            p = self.copy(addr) if addr >= 0x6000 else None
        return None if p is None else self.prg[p]

    def place(self, m, addr):
        """The place of an instruction at a CPU address, or None if no known code is there."""
        if addr >= 0x8000:
            return self.rom(m, addr)
        return WRAM + addr - 0x6000 if addr >= 0x6000 and self.copy(addr) is not None else None

    def name(self, p):
        return "wram:%04X" % (p - WRAM + 0x6000) if p >= WRAM else self.board.name(p)

    def parse(self, text):
        """The place that BB:AAAA or wram:AAAA names."""
        return WRAM + int(text[5:], 16) - 0x6000 if text.startswith("wram:") else self.board.parse(text)

    def decode(self, m, addr):
        """(name, mode, operand, length, op) at a CPU address, or None. A branch's operand is its target."""
        op = self.byte(m, addr)
        if op is None or op not in OPS:
            return None
        name, mode, n = OPS[op]
        rest = [self.byte(m, addr + i & 0xFFFF) for i in range(1, n)]
        if None in rest:
            return None
        x = rest[0] if n == 2 else rest[0] | rest[1] << 8 if n == 3 else None
        if mode == "rel":
            x = addr + 2 + (x - 256 if x > 127 else x) & 0xFFFF
        return name, mode, x, n, op


def text(ins):
    """An instruction as an assembler writes it."""
    return cpu.text(*ins[:3])
