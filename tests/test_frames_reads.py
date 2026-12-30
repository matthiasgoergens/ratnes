"""Boards whose memories no table knows, in blocks and cycle by cycle (test_frames_boards.py has the program and says
how it works).

A line of the picture is drawn from a table where the board's memories lie the same way for all of it
(crates/quick/src/look.rt has the boards). On the others it is drawn from the board's own answers to the line's 170
reads, in their order (crates/quick/src/reads.rt). That can be any board on which the picture chip and the
processor's cycles do nothing to each other. Here is one of each kind that comes there: one that has the nametables
in pattern RAM, one that takes tiles from the nametables, one that can switch its patterns off, one with pattern RAM
without banks, and cartridges with RAM for four screens. (test_frames_mmc24.py has the two whose banks change with
what is read.) The boards that wire the nametables their own way are here too: they have a table, but its nametables
have no name.
https://www.nesdev.org/wiki/PPU_rendering#Line-by-line_timing"""
import unittest

from test_frames_boards import Compared, TAITO_KEYS, anywhere, board_rom, noise
from test_frames_mmc5 import watching_code


def watched(mapper, submapper, prg, chr_, registers, four_screens=False):
    """Whole lines between two accesses, with few opaque pixels, or sprite 0 would hit in its first line whatever is
    under it. What the program reads at $5204 is nothing on most of these."""
    rom = bytearray(board_rom(mapper, submapper, prg, chr_, registers, program=watching_code, waits=64, rare=4))
    if four_screens:
        rom[6] |= 0x08
    if chr_:
        few = rom[-chr_ * 1024:]
        for seed in (1, 2):
            few = bytes(a & b for a, b in zip(few, noise(len(few), seed)))
        rom[-chr_ * 1024:] = few
    return bytes(rom)


SACHEN = [(0x4100, 1, 0xFF, 0)]
BOARDS = {
    # https://www.nesdev.org/wiki/INES_Mapper_077
    "mapper 77": (77, 0, 128, 32, anywhere()),
    # https://www.nesdev.org/wiki/INES_Mapper_095
    "mapper 95": (95, 0, 128, 64, anywhere(free=1)),
    # https://www.nesdev.org/wiki/INES_Mapper_207
    "mapper 207": (207, 0, 256, 128, [(0x7EF0, 0x0F, 0xFF, 0)] * 4 + TAITO_KEYS),
    # https://www.nesdev.org/wiki/Sachen_8259
    "mapper 137": (137, 0, 256, 32, SACHEN),
    "mapper 138": (138, 0, 256, 128, SACHEN),
    "mapper 139": (139, 0, 256, 128, SACHEN),
    "mapper 141": (141, 0, 256, 128, SACHEN),
    # https://www.nesdev.org/wiki/INES_Mapper_150
    "mapper 150": (150, 0, 128, 128, SACHEN),
    "mapper 243": (243, 0, 64, 128, SACHEN),
    # https://www.nesdev.org/wiki/INES_Mapper_185
    "mapper 185": (185, 0, 32, 8, anywhere()),
    # https://www.nesdev.org/wiki/INES_Mapper_019
    "mapper 19, tiles in the nametables' RAM": (
        19, 0, 256, 256, [(page, 0xFF, 0x1F, 0xE0) for page in range(0x8000, 0xC000, 0x800)]
        + [(page, 0xFF, 0xFF, 0) for page in range(0x8000, 0xE000, 0x800)] + [(0xE800, 0, 0x3F, 0)] * 4),
    # https://www.nesdev.org/wiki/INES_Mapper_206
    "mapper 206, four screens": (206, 0, 128, 64, anywhere(free=1), True),
}


class Reads(Compared):
    def test_blocks(self):
        for name, board in BOARDS.items():
            with self.subTest(name):
                # With its sound on, the board of mapper 19 goes cycle by cycle.
                self.both(watched(*board), listens=board[0] != 19)


if __name__ == "__main__":
    unittest.main()
