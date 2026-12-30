"""An MMC5 with its registers at odd moments, in blocks and cycle by cycle (test_frames_boards.py has the
program and says how it works).

The maps of crates/quick/src/pages.rt are about an MMC5 while its interrupt is off, its split screen is off and
its converter doesn't listen to what the program reads. So there are images where all that holds, for whole
frames in blocks, and others where it comes and goes. The program's own RAM can be at $8000 to $DFFF too, and what
the board shows the program from $5000 to $5FFF is among what it reads.
https://www.nesdev.org/wiki/MMC5
https://www.nesdev.org/wiki/MMC5_audio"""
import unittest

from test_frames_boards import MIX, NUMBER, WAIT, Compared, board_rom, noise, one_in, store


def read(address):
    return [0xAD, address & 0xFF, address >> 8] + MIX


# The four windows of 8 KiB, most of them in ROM, the pages of the patterns, the nametables, and the bytes and the
# mode of the board's own RAM.
MODES = [(0x5100, 0, 0x03, 0), (0x5100, 0, 0, 0x03), (0x5101, 0, 0x03, 0), (0x5104, 0, 0x03, 0)]
BANKS = [(0x5114, 3, 0x7F, 0x80), (0x5114, 3, 0xFF, 0), (0x5113, 0, 0xFF, 0)]
LOCKS = [(0x5102, 0, 0x03, 0), (0x5102, 0, 0, 0x02), (0x5103, 0, 0x03, 0), (0x5103, 0, 0, 0x01)]
PATTERNS = [(0x5120, 7, 0xFF, 0), (0x5120, 7, 0xFF, 0), (0x5128, 3, 0xFF, 0), (0x5130, 0, 0x03, 0)]
NAMES = [(0x5105, 0, 0xFF, 0), (0x5106, 1, 0xFF, 0), (0x5C00, 0xFF, 0xFF, 0), (0x5D00, 0xFF, 0xFF, 0),
         (0x5E00, 0xFF, 0xFF, 0), (0x5F00, 0xFF, 0xFF, 0)]
# The line of the interrupt, which $5204 tells of with the interrupt off too.
LINE = [(0x5203, 0, 0xFF, 0)]
SOUND = [(0x5000, 0x07, 0xFF, 0), (0x5010, 0, 0xFE, 0), (0x5011, 0, 0xFF, 0), (0x5015, 0, 0xFF, 0)]
QUIET = MODES + BANKS + LOCKS + PATTERNS + NAMES + SOUND + LINE
WINDOWS = [(0x8000, 0xFF, 0xFF, 0), (0xA000, 0xFF, 0xFF, 0), (0xC000, 0xFF, 0xFF, 0)]
LINES = LINE + [(0x5204, 0, 0x7F, 0x80), (0x5204, 0, 0xFF, 0)]
SPLIT = [(0x5200, 0, 0xFF, 0), (0x5200, 0, 0x7F, 0), (0x5201, 0, 0xFF, 0), (0x5202, 0, 0xFF, 0)]

# Both locks open, and an RTS in each bank of RAM where the program runs code of the bank that is there.
FIRST = (store(0x02, 0x5102) + store(0x01, 0x5103)
         + [0xA9, 0x60, 0xA2, 0x0F, 0x8E, 0x13, 0x51, 0x8D, 0xF0, 0x7B, 0xCA, 0x10, 0xF7])
MORE = (one_in(2, read(0x5204))
        # LDX #$14; LDA $52F0,X: before the byte at $5304 the processor reads $5204, which takes the flag back.
        + one_in(4, [0xA2, 0x14, 0xBD, 0xF0, 0x52] + MIX)
        + one_in(4, NUMBER + [0x8D, 0x05, 0x52] + NUMBER + [0x8D, 0x06, 0x52] + read(0x5205) + read(0x5206))
        + one_in(2, NUMBER + [0x85, 0x02] + NUMBER + [0x29, 0x03, 0x09, 0x5C, 0x85, 0x03, 0xA0, 0x00, 0xB1, 0x02] + MIX)
        # The address of the NMI's program, which makes the board leave the frame, and the one beside it.
        + one_in(4, read(0xFFFA)) + one_in(4, read(0xFFFC)))
ENDS = [(0x5204, None), (0x5010, None)]


def image(registers, ends=ENDS, ram=10, **other):
    return board_rom(5, 0, 256, 256, registers, ends, ram, first=FIRST, more=MORE, **other)


# Where a bank of RAM isn't there, the program must not run it.
FIXED = {"calls": (0x00, 0xE0)}
IMAGES = {
    "no interrupt": image(QUIET),
    "a program that stays": image(PATTERNS + NAMES + SOUND + BANKS[2:] + LOCKS + LINE),
    "RAM in the windows": image(BANKS * 3 + BANKS[1:2] * 4 + MODES + LOCKS[1:2] + LOCKS[3:] + WINDOWS),
    "8 KiB of RAM": image(QUIET + WINDOWS, ram=7, **FIXED),
    "32 KiB of RAM": image(QUIET + WINDOWS, ram=9, **FIXED),
    "no RAM": image(QUIET + WINDOWS, ram=0, **FIXED),
    "interrupts": image(QUIET + LINES + LINES[:1]),
    "a converter that listens": image(QUIET + [(0x5010, 0, 0xFF, 0x01), (0x5010, 0, 0xFE, 0)]),
    "a split screen": image(QUIET + SPLIT),
}



def watching_code(loop, tables, jump, waits, rare):
    """A program that mostly waits, up to `waits` times 27 cycles, so that whole lines of the picture lie between
    two of its accesses (crates/quick/src/reads.rt). It looks whether sprite 0 has met the background, at the
    line's flag and at whether the MMC5 is in its frame. That ends three cycles after the last read, which the
    program sees to the cycle when it has just switched the picture off. Once in `rare` rounds it writes one of
    the board's registers, moves the picture or sprite 0, or picks other tables."""
    def table(n, op):
        at = tables + 32 * n
        return [op, at & 0xFF, at >> 8]
    return (
        [0xE6, 0x16, 0xA5, 0x16] + MIX + [0xA5, 0x14, 0x45, 0x11, 0x85, 0x11]
        + NUMBER + [0x29, waits - 1, 0xAA] + WAIT
        + read(0x2002) + read(0x5204)
        + NUMBER + [0x29, waits - 1, 0xAA] + WAIT
        # The write is in the last cycle of STA $2001, and the read four later.
        + store(0x00, 0x2001) + read(0x5204) + store(0x1E, 0x2001)
        + one_in(rare, NUMBER + [0x29, 0x1F, 0xAA] + table(1, 0xBD) + [0x85, 0x01]
                 + NUMBER + table(2, 0x3D) + table(0, 0x1D) + [0x85, 0x00]
                 + NUMBER + table(3, 0x3D) + table(4, 0x1D) + [0xA0, 0x00, 0x91, 0x00])
        + one_in(rare, NUMBER + [0x29, 0x3B, 0x09, 0x80, 0x8D, 0x00, 0x20])
        + one_in(rare, NUMBER + [0x8D, 0x05, 0x20] + NUMBER + [0x8D, 0x05, 0x20])
        # Every other time sprite 0 is before the two tiles that the line before has fetched.
        + one_in(rare, NUMBER + [0x8D, 0x00, 0x02] + one_in(2, NUMBER + [0x29, 0x0F, 0x8D, 0x03, 0x02])
                 + store(0x02, 0x4014))
        + one_in(rare, NUMBER + [0x8D, 0x03, 0x02])
        + [0x4C, loop & 0xFF, loop >> 8]
    )


def watched(registers, waits, rare):
    """The patterns have few opaque pixels, or sprite 0 would hit in its first line whichever tile it is over."""
    rom = board_rom(5, 0, 256, 256, registers, ENDS, 10, first=FIRST, program=watching_code, waits=waits, rare=rare)
    tiles = len(rom) - 256 * 1024
    few = rom[tiles:]
    for seed in (1, 2, 3):
        few = bytes(a & b for a, b in zip(few, noise(len(few), seed)))
    return rom[:tiles] + few


SEEN = PATTERNS + NAMES + LINE + [(0x5104, 0, 0x03, 0), (0x5104, 0, 0, 0x01)]
WATCHED = {
    "long waits": watched(SEEN, 64, 4),
    "short waits": watched(SEEN, 16, 16),
    "waits beside a split screen": watched(SEEN + SPLIT, 32, 8),
}


def asking_code(loop, tables, jump, waits):
    """A program that waits for the interrupt of a line, up to `waits` times 27 cycles at once, so that blocks can
    begin while it is on (crates/quick/src/rises.rt). It names lines at the top of the picture more often than the
    others. The board counts a line with each read after three from one address, which is once in a line nearly
    everywhere. Where the third tile of a line is the last one of the last row, its name and its attributes have the
    same address, and it counts two. So the picture often starts there.
    https://www.nesdev.org/wiki/MMC5#Scanline_Detection_and_Scanline_IRQ
    https://www.nesdev.org/wiki/PPU_scrolling#Tile_and_attribute_fetching"""
    def table(n, op):
        at = tables + 32 * n
        return [op, at & 0xFF, at >> 8]
    return (
        [0xE6, 0x16, 0xA5, 0x16] + MIX + [0xA5, 0x14, 0x45, 0x11, 0x85, 0x11]
        + NUMBER + [0x29, waits - 1, 0xAA] + WAIT
        + one_in(2, NUMBER + [0x29, 0x1F, 0xAA] + table(1, 0xBD) + [0x85, 0x01]
                 + NUMBER + table(2, 0x3D) + table(0, 0x1D) + [0x85, 0x00]
                 + NUMBER + table(3, 0x3D) + table(4, 0x1D) + [0xA0, 0x00, 0x91, 0x00])
        + one_in(4, NUMBER + [0x29, 0x1F, 0x8D, 0x03, 0x52])
        + one_in(8, read(0x5204))
        # A new start of the picture, by $2005, half the time with X from 232 and Y from 248 on.
        + one_in(8, NUMBER + [0x8D, 0x05, 0x20] + NUMBER + [0x8D, 0x05, 0x20])
        + one_in(8, NUMBER + [0x29, 0x07, 0x09, 0xE8, 0x8D, 0x05, 0x20] + NUMBER + [0x09, 0xF8, 0x8D, 0x05, 0x20])
        + one_in(8, NUMBER + [0x29, 0x38, 0x09, 0x80, 0x8D, 0x00, 0x20])
        + [0xA9, 0x1E] + one_in(16, NUMBER + [0x29, 0x1E]) + [0x8D, 0x01, 0x20]
        + one_in(16, store(0x02, 0x4014))
        + [0x4C, loop & 0xFF, loop >> 8]
    )


def asked(registers, waits):
    return board_rom(5, 0, 256, 256, registers, ENDS, 10, first=FIRST, program=asking_code, waits=waits)


ON = [(0x5204, 0, 0x7F, 0x80)]
ASKED = {
    "long waits for a line": asked(PATTERNS + NAMES + LINE + ON * 4 + [(0x5204, 0, 0xFF, 0)], 128),
    "short waits for a line": asked(PATTERNS + NAMES + LINE + ON * 4 + [(0x5204, 0, 0xFF, 0)], 32),
    "waits for a line beside a split screen": asked(PATTERNS + LINE + ON * 6 + SPLIT, 64),
}


class Mmc5(Compared):
    def all(self, *options):
        for name, rom in (IMAGES | WATCHED | ASKED).items():
            with self.subTest(name):
                self.both(rom, *options, listens=False)

    def test_blocks(self):
        self.all()

    def test_blocks_on_pal(self):
        self.all("--region", "pal")


if __name__ == "__main__":
    unittest.main()
