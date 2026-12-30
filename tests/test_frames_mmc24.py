"""An MMC2 and an MMC4 in blocks and cycle by cycle (test_frames_boards.py has the program and says how it works).

Their pattern banks change by themselves when the picture chip has fetched tile $FD or $FE. So no map says at a
line's start where its patterns are, and whole lines are drawn from the chip's reads in their order
(crates/quick/src/reads.rt). The nametables are noise here, so such a tile is in every fourth row of a screen or so,
and among the sprites.
https://www.nesdev.org/wiki/MMC2
https://www.nesdev.org/wiki/MMC4"""
import unittest

from test_frames_boards import Compared, anywhere, board_rom, noise
from test_frames_mmc5 import watching_code

REGISTERS = anywhere(0xA0, 0xF0)
# The four pattern banks, so that the two of a half stay different for a while.
PAIRS = anywhere(0xB0, 0xE0)


def watched(mapper, waits, rare):
    """Whole lines between two accesses, with few opaque pixels, or sprite 0 would hit in its first line whatever is
    under it. The program is the one that watches an MMC5; what it reads at $5204 is nothing here."""
    rom = board_rom(mapper, 0, 128, 128, PAIRS, program=watching_code, waits=waits, rare=rare)
    tiles = len(rom) - 128 * 1024
    few = rom[tiles:]
    for seed in (1, 2):
        few = bytes(a & b for a, b in zip(few, noise(len(few), seed)))
    return rom[:tiles] + few


IMAGES = {
    "MMC2": board_rom(9, 0, 128, 128, REGISTERS),
    "MMC4": board_rom(10, 0, 128, 128, REGISTERS),
    "MMC2, long waits": watched(9, 64, 4),
    "MMC4, long waits": watched(10, 64, 4),
    "MMC2, short waits": watched(9, 16, 16),
}


class Mmc24(Compared):
    def all(self, *options):
        for name, rom in IMAGES.items():
            with self.subTest(name):
                self.both(rom, *options)

    def test_blocks(self):
        self.all()

    def test_blocks_on_pal(self):
        self.all("--region", "pal")


if __name__ == "__main__":
    unittest.main()
