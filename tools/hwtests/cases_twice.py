"""Registers that are accessed in two cycles next to each other. An opcode like INC writes back what it has read and then the new
value; an indexed read into the next page reads twice; and JMP takes its address from two registers in a row.

Most descriptions of the chips have one write at a time in mind, and what is in between is easy to lose: a latch may not have let
go of the first write when the second comes. `$2007`, `$4014` and `$4016` have such tests in cases_bus.py, and `$2004` too, where a
console was seen to do what the netlist does. `$2003` has none, since consoles differ in what a write to it does to OAM.
A register that can't be read gives what was on the bus last: $40 from the sound chip's, and from the PPU's the byte
that was last on its own latch. https://www.nesdev.org/wiki/Open_bus_behavior
"""
import random

from cases_apu import BIT, COUNT, HALF, HALT, PERIOD, TIMER, TURN, many
from cases_ppu import NMI, NMI_CYCLES, OAM, PRE, STEPS, Dots, crowded, loose
from case import Case, Script

GROUP = "TWO WRITES"
SHIFTS = {"inc": lambda v: v + 1 & 0xFF, "dec": lambda v: v - 1 & 0xFF, "asl": lambda v: v << 1 & 0xFF, "lsr": lambda v: v >> 1}


def change(s, op, at):
    """An opcode that writes twice, in the last two of its six cycles."""
    s.text += "%s $%04X\n" % (op, at)
    s.t += 6
    return s


# ---- the sound chip, for `cpu` ----

def lengths():
    """Two lengths of 160 and 12 half frames written around the clock of the first half frame, and the halt flag. ASL gives $40
    and $80, LSR $40 and $20. In BLINK the counter stands still, and may run for the one cycle between the writes."""
    for name, at in TIMER.items():
        where, bit = HALT[name]
        halt = "asl" if bit == 0x80 else "lsr"
        for what, first, op, place in (("LENGTH", 0, "asl", at), ("HALT", 0, halt, where), ("BLINK", bit, halt, where)):
            if what != "LENGTH" and name in ("PULSE 2", "NOISE"):
                continue

            def make(k):
                s = Script().put(BIT[name], 0x4015).put(first, where).until(40).put(0x40, 0x4017)
                begin = s.t
                s.put(0x08 if what == "LENGTH" else 0x28, at).until(begin + HALF - 6 + k)
                change(s, op, place).until(begin + HALF + 60)
                return (s if what == "LENGTH" else s.put(0, where)).text + COUNT % BIT[name]
            yield from many(GROUP, "%s %s" % (name, what), range(-1, 7), make, 1, timed=False)


def sample_flags():
    """$4010 around the fetch of a sample's only byte: for one cycle the sample repeats ($40), and then no more, or then it asks
    for an interrupt ($80)."""
    for op in ("lsr", "asl"):
        def make(k):
            s = Script().put(0, 0x4013).put(0x0F, 0x4010).put(0x10, 0x4015).until(TURN - 6 + k)
            change(s, op, 0x4010).until(TURN + 30).look(0x4015, 0).until(TURN + PERIOD + 40).look(0x4015, 1)
            return s.until(TURN + 4000).look(0x4015, 2).put(0x10, 0x4015).look(0x4015, 3).text
        yield from many(GROUP, "SAMPLE %s $4010" % op.upper(), range(-3, 9), make, 4)


def status():
    """$4015 gives its flags to the opcode, which writes them back and then others."""
    for op in SHIFTS:
        for what in ("IDLE", "SAMPLE", "LENGTHS"):
            s = Script().put(1, 0x4013).put(0x0F, 0x4010).put(0x1F if what == "LENGTHS" else 0x10 if what == "SAMPLE" else 0, 0x4015)
            for at in TIMER.values():
                s.put(0x08, at)
            s.until(TURN + 60)
            change(s, op, 0x4015)
            for i in range(4):
                s.look(0x4015, i)
            s.until(TURN + PERIOD + 60).look(0x4015, 4)
            for at in TIMER.values():
                s.put(0x08, at)
            yield Case(GROUP, "%s $4015, %s" % (op.upper(), what), s.look(0x4015, 5).text, 6)

    # Around the fetch: ASL writes $10, which changes nothing, and $20, which stops the sample. DEC writes 0 and $FF.
    for op, begun in (("asl", 0x10), ("dec", 0)):
        def make(k):
            s = Script().put(1, 0x4013).put(0x0F, 0x4010).put(begun, 0x4015).until(TURN - 6 + k)
            change(s, op, 0x4015).until(TURN + 30).look(0x4015, 0).until(TURN + PERIOD + 40).look(0x4015, 1)
            return s.put(0x10, 0x4015).look(0x4015, 2).text
        yield from many(GROUP, "%s $4015 AT A FETCH" % op.upper(), range(-6, 8), make, 3)


def sound():
    for make in (lengths, sample_flags, status):
        yield from make()


def cases():
    return sound()


# ---- the PPU, for `bus` ----

SEEN = "lda $2007\nsta $%04X\nlda $2007\nsta $%04X\nlda $2007\nsta $%04X\n"


def seen(place):
    """The read buffer, and the two bytes at the PPU's address: they show where it is."""
    return SEEN % (place, place + 1, place + 2)


def addresses():
    """$2006 and $2005, begun with the first or with the second of their two halves."""
    for op in SHIFTS:
        for second in (0, 1):
            s = Dots((250, 0))
            if second:
                s.put(0x21, 0x2006)
            change(s.put(0x45 if second else 0x21, 0x2002), op, 0x2006)
            # And which half comes next.
            text = seen(0x300) + "lda #$23\nsta $2006\nlda #$45\nsta $2006\n" + seen(0x303) + "bit $2002\n"
            yield loose(s, text).case(GROUP, "%s $2006, HALF %d" % (op.upper(), second), 6)
            # The scroll goes into the address before the picture, in dots 257 and 280 to 304. Its fine Y is 2 here, so
            # that the address is in a nametable.
            value = {"inc": (0x21, 0x22), "dec": (0x23, 0x22), "asl": (0x21, 0x22), "lsr": (0x24, 0x22)}[op][second]
            s = Dots((PRE, 230)).put(0, 0x2000)
            if second:
                s.put(0x64, 0x2005)
            change(s.put(value, 0x2002), op, 0x2005).put_on(0x1E, 0x2001, PRE, 230).put_on(0, 0x2001, PRE, 310)
            yield loose(s, seen(0x300) + "bit $2002\n").case(GROUP, "%s $2005, HALF %d" % (op.upper(), second), 3)


def interrupts():
    """$2000 allows the blank's interrupt for one cycle, or forbids it for one."""
    def begin(first):
        s = Dots(first)
        s.text, s.t = NMI, NMI_CYCLES
        return s

    def write(s, value, op):
        return change(s.do("ldx #0\nldy #0\n").put(value, 0x2002), op, 0x2000)

    def end(s, name):
        return loose(s, STEPS + "lda #0\nsta $2000\n").case(GROUP, name, 9)

    both = (("asl", 0x80), ("lsr", 0x80), ("asl", 0x40), ("inc", 0x7F), ("dec", 0x80), ("inc", 0xFF), ("dec", 0x00))
    for op, value in both:
        name = "%s $2000 WITH %02X" % (op.upper(), value)
        yield end(write(begin((250, 0)), value, op), name)
        s = begin((250, 0))
        s.do("ldx #0\nldy #0\n").put(0x80, 0x2000).until(s.t + 60)          # the first interrupt is over
        yield end(write(s, value, op), name + " AGAIN")
    for dot in range(-5, 8):
        s = begin((241 + 262, dot)).to(241 + 262, dot, 12)
        yield end(write(s, 0x80, "asl"), "ALLOWED, START %+d" % dot)
        s = begin((241 + 262, dot)).put(0, 0x2000).do("bit $2002\n").put(0x80, 0x2000).to(241 + 262, dot, 12)
        yield end(write(s, 0x7F, "inc"), "FORBIDDEN, START %+d" % dot)
        s = begin((PRE, dot)).to(PRE, dot, 12)
        yield end(write(s, 0x80, "asl"), "ALLOWED, END %+d" % dot)


def masks():
    """$2001 switches rendering on for one cycle, or off for one, in the middle of a line."""
    for dot in (*range(8, 16), 63, 64, 65, 66, 120, 121, 200, 255, 256, 257, 258, 300, 321, 330, 339):
        for what, op, value in (("OFF", "dec", 0x20), ("ON", "inc", 0x1F)):
            s = Dots((3, dot), what == "OFF").sprites(crowded(random.Random("mask %s %d" % (what, dot))))
            s.address(0x2108)
            if what == "OFF":
                s.on()
            change(s.to(265, dot, 8).put(value, 0x2002), op, 0x2001).to(266, 100).put(0, 0x2001)
            yield loose(s, seen(0x300) + OAM % (0x0303, 0x0304)).case(GROUP, "%s FOR A CYCLE, DOT %d" % (what, dot), 5)


def looks():
    """$2002 and $2004 read twice by one opcode, LDA $20FF,X. The first read of $2002 clears the flag of the blank for the second."""
    def twice(s, x):
        s.text += "ldx #%d\nlda $20FF,x\n" % x
        s.t += 7
        return s.do("sta $0300\n")

    for line, what in ((241 + 262, "START"), (PRE, "END")):
        for dot in range(-5, 10):
            s = Dots((line, dot))
            if line != PRE:
                s.look(0x2002, 2)
            yield twice(s.to(line, dot, 3), 3).look(0x2002, 1).case(GROUP, "$2002 READ, %s %+d" % (what, dot), 3)
            if line != PRE:             # and whether the interrupt comes all the same
                s = Dots((line, dot))
                s.text, s.t = NMI, NMI_CYCLES
                s.do("bit $2002\n").put(0x80, 0x2000).to(line, dot, 7).do("ldy #0\nldx #0\n")
                twice(s, 3).do("sta $0309\n")
                yield loose(s, STEPS + "lda #0\nsta $2000\n").case(GROUP, "$2002, INTERRUPT %+d" % dot, 10)
    for dot in (3, 4, 64, 65, 66, 67, 68, 130, 131, 256, 257, 300, 301, 325, 340):
        s = Dots((3, dot), True).sprites(crowded(random.Random("look %d" % dot))).on().to(265, dot, 3)
        yield twice(s, 5).look(0x2002, 1).look(0x2004, 2).put(0, 0x2001).case(GROUP, "$2004 READ, DOT %d" % dot, 3)


def jumps():
    """JMP takes the low half of its address from one register and the high half from the next, and never leaves the page. It
    goes to a JMP in RAM, because the test itself is at another address in the ROM than on the simulated chips."""
    page = "bit $2002\nlda #$21\nsta $2006\nldx #0\nstx $2006\nldx #8\nlda #%s\nj1: sta $2007\ndex\nbne j1\nlda #$21\nsta $2006\nldx #0\nstx $2006\nbit $2007\n"
    back = "j2: " + seen(0x300)
    code = "lda #$4C\nsta $%04X\nlda #<j2\nsta $%04X\nlda #>j2\nsta $%04X\n"
    there = code % (0x020A, 0x020B, 0x020C) + "lda #$0A\nsta $2002\n"
    yield Case(GROUP, "JMP ($2006)", page % "$02" + there + ".byte $6C,$06,$20\nldy #9\nsty $0303\n" + back, 4, timed=False)
    code %= (0x0202, 0x0203, 0x0204)
    yield Case(GROUP, "JMP ($2007)", page % "$02" + code + ".byte $6C,$07,$20\nldy #9\nsty $0303\n" + back, 4, timed=False)
    code = "lda #$5A\nsta $2006\nlda #$A5\nsta $2002\ninc $2002\nlda $2000\nsta $0300\nlda $2002\nsta $0301\nlda #$21\nsta $2006\nlda #8\nsta $2006\n"
    yield Case(GROUP, "INC $2002", code + seen(0x302), 5, timed=False)


STROBE = "lda #1\nsta $4016\nlda #0\nsta $4016\n"


def frames():
    """$4017, which gives $40 to the opcode as long as the controller has no button down. So LSR and DEC start a sequence of
    four steps with its interrupt one cycle after one without, and ASL and ROR one of five steps, which clocks the
    counters at once. The reset comes two or three cycles after a write, so the second write comes before the first one's."""
    odd = "sta $4014\n" + "%s"
    for half in (0, 1):
        ready = STROBE + "lda #2\n" + odd % ("jmp *+3\n" * half)
        for op in ("lsr", "dec"):
            for k in range(4):
                s = Script()
                change(s, op, 0x4017).until(s.t + 29822 + 2 * k).do("lda $4015\nldx $4015\nldy $4015\n")
                text = ready + s.text + "sta $0300\nstx $0301\nsty $0302\nlda #$40\nsta $4017\n"
                yield Case(GROUP, "%s $4017, FLAG %d %d" % (op.upper(), 2 * k, half), text, 3, timed=False)
        for op in ("inc", "asl", "ror"):
            text = "lda #1\nsta $4015\nlda #0\nsta $4000\nlda #$28\nsta $4003\n" + ready + "sec\n%s $4017\n" % op + COUNT % 1
            yield Case(GROUP, "%s $4017, COUNT %d" % (op.upper(), half), text, 1, timed=False)


def registers():
    for make in (addresses, interrupts, masks, looks, jumps, frames):
        yield from make()
