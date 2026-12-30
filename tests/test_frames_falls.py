"""A TC0690 (mapper 48) with its interrupt on, in blocks and cycle by cycle (test_frames_boards.py has the program's
parts and says how it works).

The board counts where address line 12 falls from one read of a pattern to the next, which is once in a line at
most while all sprites of a line have their patterns in one half of the pattern tables. So a block can go on up to
the line in which the counter gets to its end (crates/quick/src/rises.rt). Here the programs wait for interrupts
that come a few lines later, with either half for the tiles and the sprites, with sprites of 8 and 16 rows, and
with sprites from both halves, where no block may run. The first tile of a line can bring one more fall, if the
program has switched the tiles to the lower half after the line before had read its last pattern.
https://www.nesdev.org/wiki/INES_Mapper_048
https://www.nesdev.org/wiki/PPU_rendering#Line-by-line_timing"""
import unittest

from test_frames_boards import NUMBER, MIX, WAIT, Compared, again, board_rom, one_in, store

BANKS = [(0x8000, 3, 0xFF, 0), (0xA000, 3, 0xFF, 0), (0xE000, 0, 0xFF, 0)]
# The counter goes up from here to 255, and one further: 1 to 8, 1 to 32 or up to 256 lines.
NEAR, SOON, EVER = (0xC000, 0, 0x07, 0xF8), (0xC000, 0, 0x1F, 0xE0), (0xC000, 0, 0xFF, 0)
START, ON, OFF = (0xC001, 0, 0xFF, 0), (0xC002, 0, 0xFF, 0), (0xC003, 0, 0xFF, 0)
ENDS = [(0xC001, 0), (0xC002, 0)]
SPRITES = store(0x02, 0x4014)
# All sprites' tiles from the upper half: LDX #0; LDA $0201,X; ORA #1; STA $0201,X; INX four times; BNE.
UPPER = [0xA2, 0x00] + again(0xD0, [0xBD, 0x01, 0x02, 0x09, 0x01, 0x9D, 0x01, 0x02, 0xE8, 0xE8, 0xE8, 0xE8])


def waiting_code(loop, tables, jump, waits, tall):
    """A program that mostly waits, up to `waits` times 27 cycles at once. In between it writes one of the board's
    registers, picks other tables for the tiles and the sprites, or moves the picture. The sprites have 16 rows if
    `tall`: then they mostly are all from the upper half, and now and then one of them is from either."""
    def table(n, op):
        at = tables + 32 * n
        return [op, at & 0xFF, at >> 8]
    if tall:
        one = NUMBER + [0x29, 0xFC, 0xAA] + NUMBER + [0x9D, 0x01, 0x02]
        pages, sprites = 0x30, one_in(8, UPPER + SPRITES) + one_in(16, one + SPRITES)
    else:
        pages, sprites = 0x18, one_in(16, SPRITES)
    return (
        [0xE6, 0x16, 0xA5, 0x16] + MIX + [0xA5, 0x14, 0x45, 0x11, 0x85, 0x11]
        + NUMBER + [0x29, waits - 1, 0xAA] + WAIT
        + one_in(2, NUMBER + [0x29, 0x1F, 0xAA] + table(1, 0xBD) + [0x85, 0x01]
                 + NUMBER + table(2, 0x3D) + table(0, 0x1D) + [0x85, 0x00]
                 + NUMBER + table(3, 0x3D) + table(4, 0x1D) + [0xA0, 0x00, 0x91, 0x00])
        + one_in(4, NUMBER + [0x29, pages, 0x09, 0xA0 if tall else 0x80, 0x8D, 0x00, 0x20])
        + one_in(8, NUMBER + [0x8D, 0x05, 0x20] + NUMBER + [0x8D, 0x05, 0x20])
        + [0xA9, 0x1E] + one_in(16, NUMBER + [0x29, 0x1E]) + [0x8D, 0x01, 0x20]
        + sprites
        + [0x4C, loop & 0xFF, loop >> 8]
    )


def image(registers, waits, tall, ends=ENDS):
    return board_rom(48, 0, 256, 256, registers, ends, program=waiting_code, waits=waits, tall=tall)


def switched(stores):
    """The interrupt's program picks the upper half for the tiles, and the lower one again after so many stores of
    six cycles each. With the counter close to its end the interrupts come some lines apart, at one place in a line."""
    ends = [(0x2000, 0x98)] + ENDS + [(0x0700, 0)] * stores + [(0x2000, 0x88)]
    return image(BANKS + [NEAR] * 6 + [ON] * 3, 64, False, ends)


COUNTED = BANKS + [NEAR] * 4 + [SOON] * 5 + [START] * 3 + [ON] * 5 + [OFF]
IMAGES = {
    "8 rows, long waits": image(COUNTED, 128, False),
    "8 rows, short waits": image(COUNTED, 32, False),
    "8 rows, any count": image(COUNTED + [EVER] * 6, 128, False),
    "16 rows, long waits": image(COUNTED, 128, True),
    "16 rows, short waits": image(COUNTED, 32, True),
    "a switch between two lines": switched(3),
    "a later switch between two lines": switched(10),
}


class Falls(Compared):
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
