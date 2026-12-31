"""Tests of the CPU and the PPU together: reads and writes that nobody asked for, a DMA in the middle of an access, reads
where nothing answers, controllers, and programs that run in the PPU's registers.

A test begins as in cases_ppu.py, but none of these waits for a dot. Most of them count how far $2007 has moved.
https://www.nesdev.org/wiki/CPU_addressing_modes https://www.nesdev.org/wiki/Open_bus_behavior https://www.nesdev.org/wiki/DMA
"""
import random

import asm
import cases_twice
from case import Case, pause
from cases_cpu import FLAGS, TWINS, UNSTEADY

READERS = "ora and eor adc lda cmp sbc ldx ldy cpx cpy bit lax nop lae".split()
WRITERS = "sta stx sty sax shx shy sha shs".split()
STORES = "sta stx sty sax sha shx shy shs".split()
VRAM = "bit $2002\nlda #$21\nsta $2006\nlda #$00\nsta $2006\n"
MOVED = "lda $2007\nsta $%04X\nlda $2007\nsta $%04X\n"
FIND = "bit $2007\nldy #0\nq@: iny\ncpy #9\nbeq r@\nlda $2007\ncmp #$9D\nbne q@\nr@:\n"


def opcodes():
    names = {op: (name, mode) for name, modes in asm.table().items() for mode, op in modes.items()}
    names.update(TWINS)
    return [(op, *names[op]) for op in sorted(names)]


def bytes_of(op, name, mode, operand):
    made, _ = asm.assemble("%s %s" % (name, operand), 0x8000)
    return ".byte %s\n" % ",".join("$%02X" % b for b in bytes([op]) + made[1:])


def in_half(half):
    """A sprite DMA ends in the same half of the APU's cycle however it began. It also takes longer than a sample of one
    byte, so the next one can start."""
    return "lda #2\nsta $4014\n" + "jmp *+3\n" * half


SAMPLE = "lda #1\nsta $4012\nlda #0\nsta $4013\nsta $4010\n"


def ready(n):
    """After SAMPLE: waits until the sample channel's buffer has just become empty and nothing takes from it for 3,000 cycles. It
    takes a byte every 3,424 cycles, whether there is one or not. If that happens right behind the fetch of a sample's only
    byte, the chip begins one more fetch and gives it up, which reads a register once more: that is tested in
    cases_apu.py, and a test here must not hang on it. https://www.nesdev.org/wiki/DMA#Bugs"""
    code = "lda #$10\nsta $4015\n%s: lda $4015\nand #$10\nbne %s\n"
    return code % (("rd%da" % n,) * 2) + code % (("rd%db" % n,) * 2) + pause(3650)


# ---- accesses that nobody asked for ----

def dummies():
    """Every opcode that takes an address of 16 bits, on $2007. With an index it goes there first without the carry, and an
    opcode that changes memory writes twice. Where $2007 is accessed in cycles next to each other, consoles differ from the
    simulated chips in what the second read gives and in where the first write goes (`twice`), so those bytes aren't
    looked at here, only how far the address has moved. Each access has 32 bytes of the nametable for itself."""
    ways = {"abs": [(0x2007, 0)], "inx": [(0x2007, 0)]}
    ways["abx"] = ways["aby"] = ways["iny"] = [(0x2007, 0), (0x2008, 0xFF), (0x1F08, 0xFF)]
    for op, name, mode in opcodes():
        if mode not in ways or name in ("jmp", "jsr"):
            continue
        code, place = "", 0x300
        for n, (base, index) in enumerate(ways[mode]):
            vram = VRAM.replace("#$00", "#$%02X" % (32 * n))
            changes = name not in READERS + WRITERS
            twice = name not in WRITERS and (base == 0x2008 or changes and base == 0x2007 and mode in ("abx", "aby", "iny"))
            code += vram + "bit $2007\n"
            x, y, text = 0x21, 0x21, "a:$%04X" % base
            if mode in ("inx", "iny"):
                code += "lda #$%02X\nsta $40\nlda #$%02X\nsta $41\n" % (base & 0xFF, base >> 8)
            if mode == "abx":
                x, text = index, text + ",x"
            elif mode == "aby":
                y, text = index, text + ",y"
            elif mode == "iny":
                y, text = index, "($40),y"
            elif mode == "inx":
                x, text = 5, "($3B,x)"
            code += "ldx #$%02X\nldy #$%02X\nlda #$21\nclc\n" % (x, y) + bytes_of(op, name, mode, text)
            if not twice:
                code += "sta $%04X\n" % place
                place += 1
            code += "ldx #$FF\ntxs\n"
            if changes:                 # the first write may land on any byte of this page, so a mark shows the address
                code += "lda #$9D\nsta $2007\n" + vram + FIND.replace("@", str(n)) + "sty $%04X\n" % place
                place += 1
            else:
                code += MOVED % (place, place + 1)
                place += 2
            if name in WRITERS:
                code += vram + "bit $2007\n" + "".join("lda $2007\nsta $%04X\n" % (place + i) for i in range(4))
                place += 4
        yield "DUMMY ACCESSES", "%02X %s %s" % (op, name.upper(), mode.upper()), code, place - 0x300


INC_2007 = "https://github.com/100thCoin/NES-INC2007Alignment"
READ_2007 = "https://github.com/christopherpow/nes-test-roms/tree/master/dmc_dma_during_read4"


def twice():
    """$2007 in cycles next to each other, with rendering off. The netlists have no delays, and what happens here hangs on
    them, so these answers are from consoles, in the setting that they were taken in: for two reads, the lines that
    double_2007_read.nes prints, and for INC the readme of NES-INC2007Alignment, from an RP2A03G with an RP2C02G. There
    every byte was $00 before, $55 was in the read buffer and $2110 the address; its phases 1, 2, 3 and 0 are our places
    0 to 3."""
    def at(address):
        return "lda #$%02X\nsta $2006\nlda #$%02X\nsta $2006\n" % (address >> 8, address & 0xFF)
    code = at(0x2000) + "".join("lda #$%02X\nsta $2007\n" % (17 * i) for i in range(1, 9)) + at(0x2000)
    code += "bit $2007\nbit $2007\nldx #8\nlda $20FF,x\nsta $0300\n" + "".join("lda $2007\nsta $%04X\n" % (0x301 + i) for i in range(4))
    yield "TWICE IN A ROW", "LDA $20FF,X", code, 5, ["2244556677", "0244556677", "3244556677", "2233445566"], READ_2007
    ready = at(0x2100) + "lda #0\nldx #$60\nl1: sta $2007\ndex\nbne l1\n" + at(0x2200) + "lda #$55\nsta $2007\n" + at(0x2200) + "bit $2007\n" + at(0x2110)
    back = "".join(at(place) + "bit $2007\nlda $2007\nsta $%04X\n" % (0x300 + n)
                   for n, place in enumerate((0x2101, 0x2110, 0x2111, 0x2112, 0x2113, 0x2114, 0x2156)))
    for name, answers in (("inc $2007\n", ["00001156000056"] * 3 + ["00001100000056"]),
                          ("ldx #8\ninc $20FF,x\n", ["00000012560056", "00001112110000", "01000012010000", "00001100000056"])):
        yield "TWICE IN A ROW", name.strip().split("\n")[-1].upper(), ready + name + back, 7, answers, INC_2007


CHANGED = {"asl": 0x4A, "slo": 0x4A, "rol": 0x4A, "rla": 0x4A, "lsr": 0x12, "sre": 0x12, "ror": 0x12, "rra": 0x12, "dec": 0x24, "dcp": 0x24,
           "inc": 0x26, "isc": 0x26}


def stored():
    """The opcodes with two writes, on $2004. The PPU stores the first byte late, and by then the second write has begun, so the
    new value comes into the place where the old one was meant to go. Joel Yliluoma's cpu_dummy_writes_oam.nes expects the old
    one there, and on a console all 42 of its opcodes failed while its reads of OAM passed (infiniteneslives,
    https://forums.nesdev.org/viewtopic.php?t=8738&start=30). Here OAM is $25, 254 times $40, and $41, and a walk from the
    place that $2004 has reached looks for the new value and the byte before it. Whether the second write stores a
    byte as well hangs on a delay, so the answer is the same in both cases: docs/semantics-ppu.md."""
    for op, name, mode in opcodes():
        if name not in CHANGED or mode not in ("abs", "abx", "aby", "inx", "iny"):
            continue
        text = {"abs": "a:$2004", "abx": "a:$2004,x", "aby": "a:$2004,y", "inx": "($40,x)", "iny": "($40),y"}[mode]
        code = "lda #$04\nsta $40\nlda #$20\nsta $41\nlda #$25\nsta $2004\nlda #$40\nldx #254\nf1: sta $2004\ndex\nbne f1\nlda #$41\nsta $2004\n"
        code += "ldy #0\nclc\n" + bytes_of(op, name, mode, text) + "cld\nldx #0\nldy #0\n"
        code += "g1: lda $2004\nsta $2004\ncmp #$%02X\nbeq g2\ntay\ndex\nbne g1\ng2: sty $0300\nsta $0301\n" % CHANGED[name]
        yield "TWICE IN A ROW", "%02X %s %s, $2004" % (op, name.upper(), mode.upper()), code, 2


def wraps():
    """From $FFFF on to $0000, by an index, by a pointer, by the program itself, and by a branch. The last two run the high
    byte of the interrupt vector, which ppu.s keeps at $F0, a BEQ whose operand is at $0000."""
    cell = "lda #$5A\nsta $20\nldx #$30\nldy #$30\nlda #$F0\nsta $42\nlda #$FF\nsta $43\nlda #$33\nclc\n"
    for op, name, mode in opcodes():
        if mode in ("abx", "aby", "iny") and name in ("lda", "sta", "inc", "lax", "isc", "cmp", "shx", "shy", "sha"):
            text = {"abx": "a:$FFF0,x", "aby": "a:$FFF0,y", "iny": "($42),y"}[mode]
            code = cell + bytes_of(op, name, mode, text) + "php\nsta $0300\npla\nsta $0301\nlda $20\nsta $0302\n"
            yield "DUMMY ACCESSES", "WRAP %s %s" % (mode.upper(), name.upper()), code, 3
    far = "lda #$10\nsta $%02X\nlda #$03\nsta $%02X\nlda #$A7\nsta $0310\nlda #$B6\nsta $0315\nldx #$%02X\nldy #5\nlda ($%02X%s\nsta $0300\n"
    for name, x, zp, end in (("INX", 0, 0xFF, ",x)"), ("INX TOO", 0x80, 0x7F, ",x)"), ("INX ON", 0x81, 0x90, ",x)"), ("INY", 0, 0xFF, "),y")):
        at = zp + x & 0xFF
        yield "DUMMY ACCESSES", "WRAP " + name, far % (at, at + 1 & 0xFF, x, zp, end), 1
    for name, off, out in (("OVER $FFFF", 2, "stx $0300\nsty $0301\n"), ("BRANCH OVER $FFFF", 0xF7, "stx $0300\nsty $0301\n")):
        code = "".join("lda #$%02X\nsta $%02X\n" % (v, at) for at, v in ((0, off), (1, 0xE8), (2, 0x60), (3, 0xC8), (4, 0x60), (0xF8, 0xC8), (0xF9, 0x60)))
        yield "CODE IN REGISTERS", name, code + "ldx #0\nldy #0\nlda #1\njsr $FFFF\nlda #0\njsr $FFFF\n" + out, 2


# ---- DMA ----

def loads():
    """The sample channel's first fetch around a read or write of a register. The CPU repeats the access that it was
    held in, so a register that changes when it is read shows how often. https://www.nesdev.org/wiki/DMA#Register_conflicts"""
    abs_, ind = [("lda $%04X", k) for k in (0, 2, 3, 4, 5)], [("lda ($42),y", 0), ("lda ($3D,x)", 0)]
    for what, at, setup in (("$2007 READ", 0x2007, VRAM + "bit $2007\n"), ("$2007 WRITE", 0x2007, VRAM), ("NOBODY", 0x5432, ""),
                            ("$2002", 0x2002, "lda #$5A\nsta $2003\n"), ("$4015", 0x4015, "")):
        for half in (0, 1):
            code, place = SAMPLE + "lda #$%02X\nsta $42\nlda #$%02X\nsta $43\n" % (at & 0xFF, at >> 8), 0x300
            for text, k in abs_ + ind:
                if "WRITE" in what:
                    text = text.replace("lda", "sta")
                code += ready(place) + setup + "ldx #5\nldy #0\n" + in_half(half) + "lda #$10\nsta $4015\n" + pause(k)
                code += (text % at if "%" in text else text) + "\nsta $%04X\n" % place
                place += 1
                if at == 0x2007:
                    code += "lda $2007\nsta $%04X\n" % place
                    place += 1
                if "WRITE" in what:
                    code += VRAM + "bit $2007\nlda $2007\nsta $%04X\n" % place
                    place += 1
            yield "DMA AND REGISTERS", "LOAD, %s, HALF %d" % (what, half), code, place - 0x300


def sprites():
    """$4014 with pages that aren't RAM, with an address in $2003, and written twice by one opcode.
    https://www.nesdev.org/wiki/DMA#OAM_DMA"""
    end = "sty $0300\nsta $0301\n" + MOVED % (0x302, 0x303)
    for half in (0, 1):
        top = VRAM + "bit $2007\nlda #0\nsta $2003\n" + "jmp *+3\n" * half
        for page in (0x00, 0x0A, 0x13, 0x20, 0x33, 0x3F, 0x40, 0x41, 0x50, 0x5F, 0xC0):
            code = top + "lda #$%02X\nsta $4014\njsr oam_sum\n" % page + end
            yield "DMA AND REGISTERS", "SPRITES FROM %02X, HALF %d" % (page, half), code, 4
        for name in ("inc", "dec", "lsr", "sre", "isc", "rra", "dcp"):     # not to page $80, where the tests are
            yield "DMA AND REGISTERS", "%s $4014, HALF %d" % (name.upper(), half), top + "lda #0\nclc\n%s $4014\njsr oam_sum\n" % name + end, 4
        for at in (0x01, 0x02, 0x7F, 0xFC, 0xFF):
            code = top + "lda #$%02X\nsta $2003\nlda #2\nsta $4014\njsr oam_sum\n" % at + end
            yield "DMA AND REGISTERS", "SPRITES TO %02X, HALF %d" % (at, half), code, 4
    for old, new in ((0x00, 0x08), (0x08, 0x00), (0x00, 0x40), (0x41, 0x86), (0x80, 0x07), (0x25, 0xFF), (0xF8, 0x20), (0x33, 0x33)):
        # On some chips a write to $2003 copies eight bytes, in some of the places. The whole of OAM after one write.
        code = VRAM + "bit $2007\nlda #$%02X\nsta $2003\nlda #$C0\nsta $4014\nlda #$%02X\nsta $2003\njsr oam_sum\n" % (old, new) + end
        yield "DMA AND REGISTERS", "ADDRESS %02X TO %02X" % (old, new), code, 4


# ---- where nothing answers ----

def nobody():
    """A read that nobody answers gets the byte that was on the bus last. $4015 doesn't go over that bus.
    https://www.nesdev.org/wiki/Open_bus_behavior"""
    for first in range(0x4000, 0x4020, 8):
        code = "".join("lda $%04X\nsta $%04X\n" % (first + i, 0x300 + i) for i in range(8) if first + i not in (0x4016, 0x4017))
        yield "OPEN BUS", "READ $%04X TO $%04X" % (first, first + 7), code, 6 if first == 0x4010 else 8
    top = "lda #$FF\nsta $2002\n"
    for op, name, mode in opcodes():
        if name not in ("lda", "lax", "adc", "isc", "rra", "slo", "sre", "dcp") or mode not in ("abs", "abx", "aby", "inx", "iny"):
            continue
        code = ""
        # In place; a page further, over the PPU's bits, over RAM and over nobody; and $4015, whose bit 5 nobody drives.
        ways = [(0x5000, 0), (0x5EA1, 0), (0x4015, 0)]
        if mode in ("abx", "aby", "iny"):
            ways += [(0x3FF2, 0x30), (0x3F95, 0x80), (0x41F0, 0x31), (0x50F0, 0x40), (0x5FF0, 0x0F)]
        for i, (base, index) in enumerate(ways):
            code += top + "ldx #$%02X\nldy #$%02X\n" % (index, index)
            text = {"abs": "a:$%04X", "abx": "a:$%04X,x", "aby": "a:$%04X,y"}.get(mode, "")
            if text:
                text = text % base
            else:
                code += "lda #$%02X\nsta $40\nlda #$%02X\nsta $41\n" % (base & 0xFF, base >> 8)
                text = "($40),y" if mode == "iny" else "($%02X,x)" % (0x40 - index)
            code += "lda #$3C\nclc\n" + bytes_of(op, name, mode, text) + "sta $%04X\nphp\npla\nsta $%04X\n" % (0x300 + 2 * i, 0x301 + 2 * i)
        yield "OPEN BUS", "%02X %s %s" % (op, name.upper(), mode.upper()), code, 2 * len(ways)


def mirrors():
    """The PPU's registers from $2000 to $3FFF, and RAM from $0000 to $1FFF. ROM stays as it is; the board takes the write
    for the number of a bank, so it gets the one that is there."""
    yield "OPEN BUS", "ROM IS NOT WRITTEN", "ldx $C123\nlda bank\nsta $C123\ntxa\neor $C123\nsta $0300\n", 1
    for base in (0x2008, 0x2AA8, 0x3FF8):
        code = "bit $%04X\nlda #$21\nsta $%04X\nlda #$05\nsta $%04X\nbit $%04X\n" % (base + 2, base + 6, base + 6, base + 7) + MOVED % (0x300, 0x301)
        code += "lda #$11\nsta $%04X\nlda #$C3\nsta $%04X\nlda #$11\nsta $2003\nlda $2004\nsta $0302\n" % (base + 3, base + 4)
        code += "lda #$04\nsta $%04X\nlda $2007\nlda $%04X\nsta $0303\nlda #0\nsta $2000\n" % (base, base + 7)
        code += "".join("lda $%04X\nsta $%04X\n" % (base + i, 0x304 + i) for i in (0, 1, 2, 3, 5, 6))
        yield "OPEN BUS", "REGISTERS AT $%04X" % base, code, 11
    code = "".join("lda #$%02X\nsta $%04X\nlda $%04X\nsta $%04X\n" % (0x91 + i, 0x0280 + 0x800 * i, 0x0280 + 0x800 * (3 - i), 0x300 + i)
                   for i in range(4))
    yield "OPEN BUS", "RAM", code, 4


# ---- controllers ----

STROBE = "lda #1\nsta $4016\nlda #0\nsta $4016\n"
LEFT = "ldy #0\n%s: iny\ncpy #20\nbeq %s\nlda $%04X\nlsr a\nbcc %s\n%s: sty $%04X\n"


def left(port, i):
    return LEFT % ("l%d" % i, "m%d" % i, port, "l%d" % i, "m%d" % i, 0x300 + i)


def pads():
    """A controller moves on with each read, but two reads in cycles next to each other are one to it. With no button
    held, eight zeros come and then ones, so each of these counts how many reads are left. They need a controller of the usual
    kind in both ports. https://www.nesdev.org/wiki/Standard_controller https://www.nesdev.org/wiki/Controller_reading"""
    for port in (0x4016, 0x4017):
        for what, code in (("LDA ABS", "lda $%04X\n" % port), ("LDA ABX, PAGE", "ldx #$FF\nlda $%04X,x\n" % (port + 1)),
                           ("LDA ABX, OTHER PAGE", "ldx #$FF\nlda $%04X,x\n" % (port - 0xFF)), ("LDA ABX", "ldx #0\nlda $%04X,x\n" % port),
                           ("STA ABX", "ldx #0\nlda #0\nsta $%04X,x\n" % port), ("SLO", "slo $%04X\n" % port),
                           ("SLO ABX, PAGE", "ldx #$FF\nslo $%04X,x\n" % (port + 1)), ("LDA MIRROR", "lda $%04X\n" % (port + 0x20))):
            yield "CONTROLLERS", "$%04X %s" % (port, what), STROBE + code + "sta $0302\n" + left(port, 0) + left(port ^ 1, 1), 3
        for half in (0, 1):
            code = SAMPLE
            for i, k in enumerate((0, 2, 3, 4, 5, 6, 7, 8)):
                code += ready(i) + STROBE + in_half(half) + "lda #$10\nsta $4015\n" + pause(k) + "lda $%04X\n" % port + left(port, i)
            yield "CONTROLLERS", "$%04X IN A LOAD, HALF %d" % (port, half), code, 8
    # Ten reads, and the port gives a 1. An opcode that changes memory writes that back for one cycle, and then another
    # value. OUT0 only follows the port in every other cycle, so in one half that starts the controller again.
    for half in (0, 1):
        for name in ("inc", "dec", "asl", "lsr", "slo", "isc", "dcp"):
            code = STROBE + "lda $4016\nlda $4017\n" * 10 + in_half(half) + "%s $4016\nlda #0\nsta $4016\n" % name
            yield "CONTROLLERS", "%s $4016, HALF %d" % (name.upper(), half), code + left(0x4016, 0) + left(0x4017, 1), 2
        for k in (0, 2, 3, 4):      # a read right after the strobe
            code = STROBE + "lda $4016\n" * 3 + "ldy #1\nldx #0\n" + in_half(half) + "sty $4016\n" + pause(k) + "lda $4016\nsta $0302\n"
            yield "CONTROLLERS", "STROBE, READ +%d, HALF %d" % (k, half), code + "stx $4016\n" + left(0x4016, 0) + left(0x4017, 1), 3


def activated():
    """A sprite DMA while the CPU waits to read $4000: then the sound chip's own registers hear the DMA's addresses too, and the
    controllers move on. The STA is run from $3FFE, so that the next opcode is at $4000: nobody drives it, and it is the
    last byte that the DMA moved, an RTS. https://www.nesdev.org/wiki/DMA#Register_conflicts"""
    for half in (0, 1):
        for at, name in ((0x3FFE, "AT $4000"), (0x3FDE, "AT $3FE0")):
            code = "bit $2002\nldx #$21\nstx $2006\nldx #0\nstx $2006\nldx #$44\n" + "stx $2007\n" * 4 + "lda #$14\nsta $44\nlda #$40\nsta $45\n"
            code += "lda #$60\nsta $02FF\nldx #$21\nstx $2006\nldx #0\nstx $2006\nbit $2007\n" + STROBE + "ldx #$91\nldy #0\nlda #2\n" + "jmp *+3\n" * half + "stx $2002\njsr $%04X\n" % at
            yield "CODE IN REGISTERS", "DMA %s, HALF %d" % (name, half), code + left(0x4016, 0) + left(0x4017, 1), 2
    # The sprites get what $4015 says, while a pulse sounds. Its bit 5 is that of the byte before: 0 for $15 and $35, 1 for $55
    # and $75, whatever is in RAM there. The way to those bytes in OAM is by writing them back, since $2003 may copy a row.
    code = "lda #1\nsta $4015\nlda #8\nsta $4003\n"
    for i in range(4):
        code += "".join("lda #$%02X\nsta $%04X\n" % (value, 0x214 + 32 * i + j)
                        for j, value in enumerate((0x20 * (i // 2), 0xD8 + 0x20 * (i % 2), 0xEA, 0xAD)))
    code += "lda #$60\nsta $02FF\nbit $2002\nldx #$21\nstx $2006\nldx #0\nstx $2006\nldx #$44\n" + "stx $2007\n" * 4
    code += "lda #$14\nsta $44\nlda #$40\nsta $45\nldx #$21\nstx $2006\nldx #0\nstx $2006\nbit $2007\nldx #$91\nldy #0\nlda #2\n"
    code += "stx $2002\njsr $3FFE\nldy #0\n"
    for i in range(4):
        code += "ldx #%d\nw%d: lda $2004\nsta $2004\ndex\nbne w%d\n" % (31 if i else 21, i, i)
        code += "lda $2004\nsta $%04X\nsta $2004\n" % (0x300 + i)
    yield "CODE IN REGISTERS", "DMA OVER $4015", code, 4


# ---- programs in the registers ----

FAR = "bit $2002\nldx #$21\nstx $2006\nldx #$5F\nstx $2006\nldy #12\nldx #$60\np1: stx $2007\ndey\nbne p1\nldx #1\np2: stx $2007\ninx\ncpx #9\nbne p2\n"
AGAIN = "ldx #$21\nstx $2006\nldx #$5F\nstx $2006\nbit $2007\n"
COUNT = "ldy #0\nc1: iny\ncpy #40\nbeq c2\nlda $2007\ncmp #$60\nbeq c1\nsta $0305\nc2: sty $0304\n"


def programs():
    """Every opcode that can, run in the PPU's registers. It is fetched from a register that can't be read, which gives what
    was last on the PPU's own latch, and what follows comes from $2007, one byte of the PPU's memory with each fetch. That
    byte is $60, an RTS. An opcode of one byte reads the next one for nothing, and that moves $2007 too. Then two reads
    of $2007 follow each other, and what the second gives is partly the low half of its address on a console (`twice`): that
    is $60 as well."""
    out = {"pha", "php", "pla", "plp", "sha", "shx", "shy", "shs", "lae", "rts", "rti", "brk", "txs"} | UNSTEADY
    for op, name, mode in opcodes():
        if name in out or mode == "ind":
            continue
        at = 0x2008 - asm.SIZE[mode] if mode != "imp" else 0x2006
        for value in ((0,) if name not in FLAGS else (0x00, 0xFF)):
            code = FAR + AGAIN + "lda #$80\nsta $60\nlda #$02\nsta $61\n"
            code += "lda #$%02X\nsta $2002\nldx #0\nldy #0\nlda #$%02X\npha\nlda #$5A\nplp\njsr $%04X\n" % (op, value | 0x04, at)
            code += "php\nsta $0300\nstx $0301\nsty $0302\npla\nsta $0303\ncld\n" + COUNT
            yield "CODE IN REGISTERS", "%02X %s %s%s" % (op, name.upper(), mode.upper(), "" if name not in FLAGS else " %02X" % value), code, 6
    ends = "e1: php\nsta $0300\nstx $0301\nsty $0302\npla\nsta $0303\n"
    push = "lda #>(e1%s)\npha\nlda #<(e1%s)\npha\n"
    go = "ldy #$%02X\nsty $2002\njmp $2006\n"
    yield "CODE IN REGISTERS", "60 RTS", FAR + AGAIN + push % ("-1", "-1") + "lda #$5A\n" + go % 0x60 + ends + COUNT, 6
    yield "CODE IN REGISTERS", "40 RTI", FAR + AGAIN + push % ("", "") + "lda #$C5\npha\n" + go % 0x40 + ends + COUNT, 6
    yield "CODE IN REGISTERS", "68 PLA", FAR + AGAIN + push % ("-1", "-1") + "lda #$9C\npha\n" + go % 0x68 + ends + COUNT, 6
    yield "CODE IN REGISTERS", "28 PLP", FAR + AGAIN + push % ("-1", "-1") + "lda #$C5\npha\n" + go % 0x28 + ends + COUNT, 6
    known = ends.replace("php\n", "php\neor #<(e1-1)\n")       # A is an address here, and a test must not depend on where it lies
    yield "CODE IN REGISTERS", "48 PHA", FAR + AGAIN + "lda #>(e1-1)\npha\nlda #<(e1-1)\n" + go % 0x48 + known + COUNT, 6
    brk = "lda #<e1\nsta irq_to\nlda #>e1\nsta irq_to+1\nlda #$5A\n"
    yield "CODE IN REGISTERS", "00 BRK", FAR + AGAIN + brk + go % 0x00 + ends + "pla\npla\nsta $0306\npla\nsta $0307\n" + COUNT, 8
    # From open bus: the last byte of the jump is the opcode.
    for page, name in ((0x40, "RTI"), (0x60, "RTS")):
        code = push % (("", "") if page == 0x40 else ("-1", "-1")) + "lda #$C5\n" + "pha\n" * (page == 0x40) + "ldx #1\nldy #2\njmp $%02X7E\n" % page
        yield "CODE IN REGISTERS", "JMP TO NOBODY, %s" % name, code + ends, 4
    # A JSR reads the high byte of its target after it has pushed the return address, here perhaps over that byte. So
    # from $0100 it goes to $01F0 or to $02F0, and both lead back.
    for sp in (0x01, 0x02, 0x03):
        code = "".join("lda #%s\nsta $%04X\n" % (v, at) for v, at in (
            ("$20", 0x100), ("$F0", 0x101), ("$01", 0x102), ("$4C", 0x1F0), ("<j1", 0x1F1), (">j1", 0x1F2), ("$4C", 0x2F0), ("<j2", 0x2F1),
            (">j2", 0x2F2)))
        code += "ldy #0\nldx #$%02X\ntxs\njmp $0100\nj2: iny\nj1: sty $0300\ntsx\nstx $0301\n" % sp
        code += "".join("lda $%04X\nsta $%04X\n" % (0x100 + i, 0x302 + i) for i in range(4))
        yield "CODE IN REGISTERS", "JSR OVER ITSELF, S %02X" % sp, code, 6


def cases():
    for make in (dummies, loads, sprites, nobody, mirrors, pads, programs, wraps, activated):
        for group, name, code, count in make():
            yield Case(group, name, code, count, timed=False)
    yield from cases_twice.registers()
    for group, name, code, count in stored():
        yield Case(group, name, code, count, timed=False, source="https://forums.nesdev.org/viewtopic.php?t=8738&start=30")
    for group, name, code, count, answers, source in twice():
        yield Case(group, name, code, count, timed=False, source=source, answers=answers)
