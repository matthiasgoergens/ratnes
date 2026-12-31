"""The ROM `chr`: a cartridge with character ROM, on an NROM board. The other four have character RAM.

    python3 tools/hwtests/chars.py rom chr.nes

What these tests expect needs no simulation. A ROM keeps its bytes, and the PPU does with a write what it does with any other: it
puts the byte on its bus and moves the address on. https://www.nesdev.org/wiki/CHR_ROM_vs._CHR_RAM
https://www.nesdev.org/wiki/PPU_registers#PPUDATA_-_VRAM_data_($2007_read/write)
"""
import random
import sys

import build
import font
from case import Case

GROUP, WIKI = "CHARACTER ROM", "https://www.nesdev.org/wiki/CHR_ROM_vs._CHR_RAM"
SPARE = 0x800           # the letters lie below, and the tests leave them alone, so that a wrong machine can still say so
PLAIN = "lda #0\nsta $2001\nsta $2000\n"
FOLD = """ldy #0
sty $10
sty $11
ldx #$20
bit $2007
fo1: lda $2007
eor $10
asl a
adc #0
sta $10
clc
adc $11
sta $11
iny
bne fo1
dex
bne fo1
lda $10
sta $0300
lda $11
sta $0301
"""


def characters():
    """The letters as `screen` in screen.s would write them, and fixed numbers in the rest."""
    r, letters = random.Random(3), font.letters()
    out = bytes(0x200) + b"".join(letters[i : i + 8] + bytes(8) for i in range(0, 768, 8))
    assert len(out) == SPARE
    return out + bytes(r.randrange(256) for _ in range(0x2000 - SPARE))


def fold(data):
    """What FOLD leaves."""
    turned = total = 0
    for byte in data:
        turned = (turned ^ byte) << 1
        turned = (turned & 0xFF) + (turned >> 8)
        total = total + turned & 0xFF
    return bytes([turned, total])


def at(address):
    return "lda #%d\nsta $2006\nlda #%d\nsta $2006\n" % (address >> 8, address & 0xFF)


def read(address, to, count):
    return at(address) + "bit $2007\n" + "".join("lda $2007\nsta $%04X\n" % (0x300 + to + i) for i in range(count))


def write(values):
    return "".join("lda #%d\nsta $2007\n" % v for v in values)


def fill(value):
    return at(SPARE) + "lda #%d\nldx #%d\nldy #0\nfi1: sta $2007\niny\nbne fi1\ndex\nbne fi1\n" % (value, 0x20 - (SPARE >> 8))


def tests():
    """[(name, code, bytes)]"""
    rom = characters()
    for k in range(8):
        a = 0x400 * k + 0x3E0
        yield "READ $%04X" % a, read(a, 0, 32), rom[a : a + 32]
    yield "READ ALL", at(0) + FOLD, fold(rom)
    for a in (0x0800, 0x0BFC, 0x0FFC, 0x1000, 0x13FC, 0x1554, 0x1AA8, 0x1FFC):
        old = rom[a : a + 4]
        yield "WRITE $%04X" % a, read(a, 0, 4) + at(a) + write(255 - v for v in old) + read(a, 4, 4), old + old
    for value in (0x00, 0xFF):
        yield "WRITE $%02X EVERYWHERE" % value, fill(value) + at(0) + FOLD, fold(rom)
    yield "THE ADDRESS MOVES ON BY 1", at(0x1000) + write([1, 2, 3]) + "bit $2007\nlda $2007\nsta $0300\n", rom[0x1003:0x1004]
    yield "THE ADDRESS MOVES ON BY 32", "lda #4\nsta $2000\n" + at(0x1000) + write([1, 2, 3]) + "bit $2007\nlda $2007\nsta $0300\n", rom[0x1060:0x1061]
    yield ("THE READ BUFFER STAYS", at(0x1234) + "bit $2007\n" + at(0x1800) + write([rom[0x1234] ^ 255]) +
           "lda $2007\nsta $0300\nlda $2007\nsta $0301\n", bytes([rom[0x1234], rom[0x1801]]))
    yield "THE LATCH TAKES THE BYTE", at(0x1000) + write([rom[0x1000] ^ 255]) + "lda $2005\nsta $0300\n", bytes([rom[0x1000] ^ 255])
    # Without this a machine that ignores each write to $2007 would pass.
    yield "A NAMETABLE CAN BE WRITTEN", at(0x2400) + write([0x5A, 0xA5]) + read(0x2400, 0, 2), b"\x5A\xA5"


def cases():
    return [Case(GROUP, name, PLAIN + code, len(want), timed=False, source=WIKI) for name, code, want in tests()]


def expected():
    return {GROUP + "/" + name: ("", 0, want) for name, _, want in tests()}


class Rom(build.Rom):
    """The runner of `cpu`, with the results in RAM from the start: elsewhere they wait in the character RAM."""
    MOST = 256
    CHANGES = (
        ("""        lda kept+1
        ora #$10
        sta $2006
        lda kept
        sta $2006
        lda pack
        sta $2007
""", """        ldx kept
        lda pack
        sta $0480,x
"""),
        ("""        jsr blank
        lda #0
        sta $2001
        ldx #$10
        stx $2006
        sta $2006
        tay
        sty $00
        lda #>result
        sta $01
        lda $2007
co1:    lda $2007
        sta ($00),y
        iny
        bne co1
        inc $01
        lda $01
        cmp #8
        bne co1
        rts
""", """        ldx #0
co1:    lda #0
        cpx #$40
        bcs co2
        lda $0480,x
co2:    sta result,x
        inx
        bne co1
        rts
"""))

    def source(self):
        text = super().source()
        for old, new in self.CHANGES:
            assert text.count(old) == 1, old
            text = text.replace(old, new)
        return text

    def image(self):
        """https://www.nesdev.org/wiki/NROM with 32 KiB of PRG ROM and 8 KiB of character ROM."""
        banks = self.data() + [b for _, b in self.banks()]
        assert len(banks) == 1, "more than one bank"
        fixed, _ = self.runner(1, 0)
        # NES 2.0: mapper 0, two banks of PRG ROM, one of character ROM, no RAM, a vertical arrangement for $2400.
        return b"NES\x1A" + bytes([2, 1, 0x01, 0x08, 0, 0, 0, 0, 0, 0, 0, 0]) + banks[0] + fixed + characters()


def main():
    if len(sys.argv) != 3 or sys.argv[1] != "rom":
        raise SystemExit(__doc__)
    some = cases()
    image = Rom(some, build.look_up(expected())).image()
    with open(sys.argv[2], "wb") as f:
        f.write(image)
    print("%s: %d tests, %d KiB" % (sys.argv[2], len(some), len(image) >> 10))


if __name__ == "__main__":
    main()
