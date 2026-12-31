"""What the sample channel gets when its fetch hits one of the 2A03's own registers.

While a DMA unit reads, the registers at $4000-$401F still look at the 6502's address for its upper bits, and at
the unit's for the lower five. So a fetch from $C015 while the processor waits at $4000 reads $4015 as well, and
one from $C016 or $C017 shifts a controller, which drives its bits onto the bus.
https://www.nesdev.org/wiki/DMA#Register_conflicts

The bytes for $C015 are from the Visual 2A03, transistor by transistor: the program of `image`, run on it for one round
of the sample, with the eight nodes of the sample buffer (pcm_buf0 to pcm_buf7) read after each fetch. The byte on the
pins was $FF, and the buffer got $11: a pulse plays, a sample plays, and bit 5 is that of the byte before, $40. Where
bit 5 was 1 in the buffer and 0 on the undriven line, the simulator gives 1, because it knows no charges; ratnes keeps
the line's. UNPINNED."""
import os
import tempfile
import unittest

from harness import ines, ratnes

# What the program does before it starts the sample: by it the loads of $4000 fall elsewhere against the fetches.
PADS = ([], [0xEA], [0xA5, 0x00], [0xEA, 0xEA])
# For each of them, whether the processor waited at $4000 when the byte at $C015, $C016 and $C017 came, on the chip.
WAITED = ((False, True, False), (True, False, True), (False, False, False), (False, True, False))
DMC = 86        # where the sample channel begins in the state's part `APU` (docs/savestate-format.md)


def image(pad, at_c015):
    """A looped sample of 33 bytes at $C000 at the fastest rate, a pulse, and nothing but loads of $4000."""
    code = [0xA9, 0x01, 0x8D, 0x15, 0x40, 0xA9, 0x08, 0x8D, 0x03, 0x40]
    code += [0xA9, 0x4F, 0x8D, 0x10, 0x40, 0xA9, 0, 0x8D, 0x12, 0x40, 0xA9, 2, 0x8D, 0x13, 0x40]
    code += PADS[pad] + [0xA9, 0x11, 0x8D, 0x15, 0x40]
    loop = 0x8000 + len(code)
    code += [0xAD, 0x00, 0x40] * 7 + [0x4C, loop & 0xFF, loop >> 8]
    prg = bytearray(0x8000)
    prg[:len(code)] = bytes(code)
    prg[0x4014:0x4018] = bytes([0x00, at_c015, 0xFF, 0x5A])
    prg[0x7FFA:] = b"\0\x80\0\x80\0\x80"
    return ines(prg)


class SampleFromRegisters(unittest.TestCase):
    def channel(self, rom, folder, first, cycles):
        """The address of the next fetch, and the byte in the buffer."""
        state = os.path.join(folder, "state")
        res = ratnes("run", rom, "--power-on-get-first", first, "--cycles", cycles, "--save-state", state)
        self.assertEqual(res.returncode, 0, res.stderr)
        with open(state, "rb") as f:
            data = f.read()
        dmc = data[data.index(b"APU\0") + 4 + DMC:]
        return int.from_bytes(dmc[12:14], "little"), dmc[17] if dmc[16] else None

    def fetched(self, rom, folder, first, address):
        """The byte that the buffer gets from the first fetch at `address`."""
        low, high = 60, 12000
        while low < high:
            middle = (low + high) // 2
            if self.channel(rom, folder, first, middle)[0] > address:
                high = middle
            else:
                low = middle + 1
        return self.channel(rom, folder, first, low)[1]

    def test_the_buffer_gets_what_the_registers_say(self):
        wrong = {}
        with tempfile.TemporaryDirectory() as folder:
            for first in (0, 1):
                wrong[first] = []
                for pad, waited in enumerate(WAITED):
                    memory = (0xFF if pad & 1 else 0x20, 0xFF, 0x5A)
                    rom = os.path.join(folder, "%d.nes" % pad)
                    with open(rom, "wb") as f:
                        f.write(image(pad, memory[0]))
                    got = [self.fetched(rom, folder, first, 0xC015 + i) for i in range(3)]
                    # A controller answers with its last bit in bit 0.
                    answers = ((0x11,), (0xE0, 0xE1), (0x40, 0x41))
                    for i in range(3):
                        want = answers[i] if waited[i] else (memory[i],)
                        if got[i] not in want:
                            wrong[first].append((pad, "$%04X" % (0xC015 + i), "$%02X" % (got[i] or 0), want))
        # The chip's halves of a cycle stood in one of the two ways after its reset.
        self.assertTrue(not wrong[0] or not wrong[1], wrong)


if __name__ == "__main__":
    unittest.main()
