"""Karnov's frames, as rules on top of tools/kit/console.py. README.md has the argument for them.

The program works in the foreground. At WAIT it stands until the interrupt handler has set a byte. During play it
also stands at SPRITE, until the picture gets to sprite zero, and an interrupt can come there first. So a frame is cut
at these two places, `rest` says what has to hold there, and `wake` and `hit` go on from them.
"""
from tools.kit import explore, sets
from tools.kit.console import PORT, SAFE, Console
from tools.kit.lift import ANY, BOTH, BYTE, YES, mark, marked, require, single

from . import calls

WAIT, SPRITE, POLL, POLLED = 0xC067, 0xDF61, 0xC0D6, 0xC11E
BLANKS = (0xC00A, 0xC00F, 0xC077)       # loops that wait for the flag in $2002
ENDINGS = (0xDF0F, 0xDF5E)              # what modes 10 and 11 run
MODE, AWAKE = 0x10, 8
SPRITES = 188                           # the Y of sprite zero
# UNPINNED: sprite zero is at most 16 lines high, so it is hit in line 204 at the latest, which is 21 + 205 lines after
# the start of the blank; and not before line 189. https://www.nesdev.org/wiki/PPU_OAM#Sprite_0_hits
LAST_HIT = (21 + 205) * 341 // 3 + 32
BEFORE_HIT = 23000
HERE = mark((WAIT, SPRITE))


class Karnov(Console):
    guard = mark((MODE,), 0x2800)
    traps = mark((calls.ADD, calls.SHOW, calls.COMMAND, calls.TICK, POLL) + BLANKS + ENDINGS)
    sound = None            # the states that the sound driver can be in, once they are kept apart
    start_allowed = False   # whether Start can be pressed
    polls = None            # a set, for the frames in which the controllers are read; None: they mustn't be

    def check_program(self):
        """The loops that the rules below stand for."""
        expect = lambda at, code: self.program.expect(self.map, at, code)
        for at in BLANKS:
            expect(at, "AD 02 20 10 FB")
        expect(WAIT, "A5 08 F0 FC")
        expect(SPRITE, "AD 02 20 29 40 D0 F9 2C 02 20 50 FB")

    def group(self):
        return super().group() + (self.sound is None, self.start_allowed)

    def key(self):
        require(self.sound is None, "the states of the sound driver are only ever joined")
        return super().key()

    def join(self, other):
        changed = super().join(other)
        if self.sound != other.sound:
            changed, self.sound = changed or not other.sound <= self.sound, self.sound | other.sound
        return changed

    def covers(self, other):
        return super().covers(other) and (self.sound is None or self.sound >= other.sound)

    def separate(self):
        """From here on the sound driver's bytes are kept in `sound`, and the game knows nothing about them."""
        require(self.sound is None, "the sound is kept apart already")
        self.sound = frozenset([calls.private(self.ram)])
        self.guard = mark((MODE,) + calls.OWNED, 0x2800)
        for c in calls.OWNED:
            self.ram[c] = ANY

    # --- memory and ports

    def store(self, addr, value):
        if addr < 0x2000 and marked(self.guard, addr & 0x7FF):
            require(addr & 0x7FF == MODE, "the game writes to the sound driver's bytes")
            require(value < 1 << 16, "the ending may begin, at $%04X" % self.at)
        super().store(addr, value)

    def sprite_dma(self, page):
        require(self.oam == 0 and single(page) == 2, "the sprites come from somewhere else")
        super().sprite_dma(page)
        require(self.hi < 2000, "the sprites are copied late")
        self.oam = single(self.ram[0x200])      # now: where sprite zero is

    def io_write(self, addr, value):
        super().io_write(addr, value)
        if addr == 0x2001:
            self.display = self.hi < 2000 and single(value) & 0x18 == 0x18

    def button(self, port, n):
        return PORT & ~sets.ODD if n == 3 and not self.start_allowed else PORT

    # --- places

    def instruction(self):
        if self.pc in ENDINGS:
            require(False, "the ending begins")
        if self.pc in BLANKS:
            return self.wait_for_blank()
        if self.pc == POLL:
            return self.poll()
        if self.sound is not None and self.pc in (calls.ADD, calls.SHOW):
            return calls.display(self)
        if self.sound is not None and self.pc in (calls.COMMAND, calls.TICK) and self.map[2] == calls.BANK:
            return calls.sound(self)
        return super().instruction()

    def poll(self):
        require(self.polls is not None, "the controllers are read before the game waits for them")
        self.polls.add(self.frames)
        self.step()
        explore.through(self, mark((POLLED,)))
        require(self.reads == (8, 8), "the controllers aren't read to the end")
        self.reads = None

    # --- frames

    def rest(self):
        """Stands at WAIT or SPRITE. Only what the next frame can see is kept."""
        require(self.nmi and self.fresh and not self.busy and self.hi < SAFE and not self.strobe and self.reads is None, "no place to wait")
        self.cut()
        self.map = (None,) + self.map[1:]       # the register that was named last is named again before it is used
        if self.pc == WAIT:
            require(self.ram[AWAKE] == BYTE[0], "the game doesn't wait")
            self.oam = self.display = None
        else:
            require(self.pc == SPRITE and self.hi < BEFORE_HIT and self.display and self.oam == SPRITES, "sprite zero may have been hit already")
        self.lo = self.hi = 0

    def interrupted(self):
        """The handler runs, and the game stands where it did."""
        out = self.blank(16)
        require(len(out) == 1 and out[0] is self, "the handler can go several ways")

    def wake(self):
        """From WAIT into the next frame."""
        require(self.pc == WAIT and self.ram[AWAKE] == BYTE[0], "the game doesn't wait")
        self.interrupted()
        require(self.ram[AWAKE] == BYTE[255], "the handler doesn't wake the game")
        require(self.step() is None and self.step() is None and self.pc == WAIT + 4, "the game waits on")

    def hit(self):
        """From SPRITE on, once the last test of the flag has seen the hit."""
        require(self.pc == SPRITE, "no wait for sprite zero")
        self.pc = SPRITE + 12
        self.forget()
        self.v = YES
        self.lo, self.hi = 0, LAST_HIT
