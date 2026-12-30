"""Writes the RAM that ratnes has after the test ROM, in hexadecimal, for score.py's --ram: ram.py cpu|ppu|oam|bus RATNES
[OPTIONS...]. For the two ROMs with the PPU there is a line for each of the four places of the CPU's clock."""
import os
import sys
import tempfile

import roms
import score

with tempfile.TemporaryDirectory() as folder:
    rom = os.path.join(folder, "tests.nes")
    with open(rom, "wb") as f:
        f.write(roms.rom(sys.argv[1]).image())
    for place in (None,) if sys.argv[1] == "cpu" else range(4):
        print(score.run_ratnes(sys.argv[2], rom, roms.FRAMES[sys.argv[1]], *sys.argv[3:], place=place).hex(), flush=True)
