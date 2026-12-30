"""An MMC5 with its registers at odd moments, in blocks and cycle by cycle (test_frames_boards.py has the
program and says how it works).

The maps of crates/quick/src/pages.rt are about an MMC5 while its interrupt is off, its split screen is off and
its converter doesn't listen to what the program reads. So there are images where all that holds, for whole
frames in blocks, and others where it comes and goes. The program's own RAM can be at $8000 to $DFFF too, and what
the board shows the program from $5000 to $5FFF is among what it reads.
https://www.nesdev.org/wiki/MMC5
https://www.nesdev.org/wiki/MMC5_audio"""
import unittest

from test_frames_boards import MIX, NUMBER, Compared, board_rom, one_in, store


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


class Mmc5(Compared):
    def all(self, *options):
        for name, rom in IMAGES.items():
            with self.subTest(name):
                self.both(rom, *options, listens=False)

    def test_blocks(self):
        self.all()

    def test_blocks_on_pal(self):
        self.all("--region", "pal")


if __name__ == "__main__":
    unittest.main()
