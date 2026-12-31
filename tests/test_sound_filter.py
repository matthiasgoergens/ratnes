"""What `run --wav` does with the sound after the converters: the consoles' own filters
(https://www.nesdev.org/wiki/APU_Mixer), and the one that keeps tones above 24 kHz out of 48,000 samples a second."""
import math
import os
import tempfile
import unittest

import audio_checks
from audio_checks import NTSC_CPU_HZ, SAMPLE_RATE
from harness import ines, ratnes
from test_board_sound import CHR, nes2

SOUNDS = ("nes", "famicom", "none")
TRIANGLE = [(0x4015, 4), (0x4008, 0xFF)]


def program(writes):
    """A program at $E000 that makes these writes, in this order, and then waits."""
    code = b"".join(bytes([0xA9, byte, 0x8D, address & 255, address >> 8]) for address, byte in writes)
    end = 0xE000 + 2 + len(code)
    return bytes([0x78, 0xD8]) + code + bytes([0x4C, end & 255, end >> 8])


def triangle(period):
    return TRIANGLE + [(0x400A, period & 255), (0x400B, period >> 8)]


def pulse(period):
    return [(0x4015, 1), (0x4000, 0xBF), (0x4001, 0x08), (0x4002, period & 255), (0x4003, period >> 8)]


def strength(samples, hertz):
    turn = 2 * math.pi * hertz / SAMPLE_RATE
    window = [1 - math.cos(2 * math.pi * i / len(samples)) for i in range(len(samples))]
    return math.hypot(sum(s * w * math.cos(turn * i) for i, (s, w) in enumerate(zip(samples, window))),
                      sum(s * w * math.sin(turn * i) for i, (s, w) in enumerate(zip(samples, window))))


class SoundFilterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def image(self, writes, mapper=0):
        code = program(writes)
        path = os.path.join(self.folder, "sound.nes")
        with open(path, "wb") as f:
            if mapper == 0:
                prg = bytearray(b"\xEA" * 0x4000)
                prg[0x2000:0x2000 + len(code)] = code
                prg[0x3FFA:0x4000] = bytes([0x00, 0xE0] * 3)
                f.write(ines(bytes(prg), bytes(8192)))
            else:
                prg = bytearray(b"\xEA" * 0x8000)
                prg[0x6000:0x6000 + len(code)] = code
                prg[0x7FFA:0x8000] = bytes([0x00, 0xE0] * 3)
                f.write(nes2(bytes(prg), CHR, mapper=mapper))
        return path

    def heard(self, writes, sound, frames=40, mapper=0):
        got, error = audio_checks.render_wav(self.image(writes, mapper), frames=frames, sound=sound)
        self.assertIsNone(error)
        return got[1]

    def settled(self, writes, sound, mapper=0):
        """The last quarter of a second."""
        return self.heard(writes, sound, mapper=mapper)[-SAMPLE_RATE // 4:]

    def test_silence_is_zero(self):
        """The triangle rests at its highest step, which is a constant level: "none" has it, a console doesn't."""
        nes, famicom, mix = (self.heard([], sound) for sound in SOUNDS)
        self.assertEqual((set(nes), set(famicom)), ({0}, {0}))
        self.assertEqual(set(mix), {8_074})
        self.assertEqual((len(nes), len(famicom)), (len(mix), len(mix)))

    def test_a_level_of_the_dmc_fades(self):
        for sound, hertz in (("nes", 90), ("famicom", 37)):
            samples = self.heard([(0x4011, 0x7F)], sound)
            top = max(samples)
            self.assertGreater(top, 10_000)
            # After one time constant 1/e of it is left.
            at = samples.index(top)
            later = samples[at + round(SAMPLE_RATE / (2 * math.pi * hertz))]
            self.assertAlmostEqual(later / top, math.exp(-1), delta=0.02)
            self.assertEqual(set(samples[-SAMPLE_RATE // 4:]), {0})

    def test_the_consoles_filters(self):
        tones = [(triangle(p), NTSC_CPU_HZ / 32 / (p + 1)) for p in (2047, 1510, 621)]
        tones += [(pulse(p), NTSC_CPU_HZ / 16 / (p + 1)) for p in (253, 15, 8)]
        for writes, hertz in tones:
            # An average over a sample's length has lost this much of the tone itself.
            x = math.pi * hertz / SAMPLE_RATE
            plain = strength(self.settled(writes, "none"), hertz) / (math.sin(x) / x)
            for sound, high, low in (("nes", 90, 14_000), ("famicom", 37, math.inf)):
                with self.subTest(sound=sound, hertz=round(hertz)):
                    want = 1 / math.hypot(1, high / hertz) / math.hypot(1, hertz / low)
                    self.assertAlmostEqual(strength(self.settled(writes, sound), hertz) / plain, want, delta=0.015)

    def test_a_tone_that_nobody_hears_stays_away(self):
        """Games silence the triangle with the periods 0 and 1, which are 55.9 and 28 kHz.
        What is left of the first lies at 23.8 kHz: its third overtone, against the averages' 192 kHz.
        https://www.nesdev.org/wiki/APU_Triangle"""
        for period in (0, 1):
            self.assertGreater(audio_span(self.settled(triangle(period), "none")), 1_000)
            for sound in ("nes", "famicom"):
                with self.subTest(sound=sound, period=period):
                    self.assertLessEqual(audio_span(self.settled(triangle(period), sound)), 24)

    def test_there_is_room_for_a_loud_cartridge(self):
        """The three channels of a 5B at their loudest. https://www.nesdev.org/wiki/Sunsoft_5B_audio"""
        writes = []
        for register, byte in ((0, 0xFE), (1, 0), (2, 0xFE), (3, 0), (4, 0xFE), (5, 0), (7, 0x38), (8, 15), (9, 15), (10, 15)):
            writes += [(0xC000, register), (0xE000, byte)]
        self.assertEqual(max(self.settled(writes, "none", mapper=69)), 32_767)
        for sound in ("nes", "famicom"):
            samples = self.settled(writes, sound, mapper=69)
            self.assertGreater(audio_span(samples), 15_000)
            self.assertLess(max(samples), 25_000)
            self.assertGreater(min(samples), -25_000)

    def test_the_console_decides_and_the_option_overrules_it(self):
        rom = self.image(pulse(253))

        def file(*options):
            path = os.path.join(self.folder, "out.wav")
            done = ratnes("run", rom, "--frames", 10, "--wav", path, *options)
            self.assertEqual(done.returncode, 0, done.stderr)
            with open(path, "rb") as f:
                return f.read()

        nes, famicom, mix = (file("--sound-filter", sound) for sound in SOUNDS)
        self.assertEqual(len({nes, famicom, mix}), 3)
        for console, want in ((None, nes), ("nes-001", nes), ("nes-101", nes), ("famicom", famicom), ("av-famicom", famicom)):
            with self.subTest(console=console):
                self.assertEqual(file(*(("--console", console) if console else ())), want)
        self.assertEqual(file("--console", "famicom", "--sound-filter", "nes"), nes)
        done = ratnes("run", rom, "--frames", 1, "--sound-filter", "radio")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(b"--sound-filter", done.stderr)


def audio_span(samples):
    return max(samples) - min(samples)


if __name__ == "__main__":
    unittest.main()
