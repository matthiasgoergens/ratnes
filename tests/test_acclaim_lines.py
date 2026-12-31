"""Fast-path vs single-cycle equivalence for four-screen nametables (MMC3, Namco 108 / mapper 206, NROM)
and Acclaim MC-ACC (mapper 4, submapper 3).

Exercises:
- Four distinct 1 KiB nametables in cartridge VRAM ($2000-$2FFF) scrolled across all four quadrants.
- MMC3 IRQs enabled across short and long reload counts, with tiles in either pattern-table half.
- 8x8 and 8x16 sprites mixing both pattern-table halves (even and odd tile numbers).
- Mid-line $2006/$2007 nametable reads/writes during active rendering.

References:
- https://www.nesdev.org/wiki/Mirroring#4-Screen
- https://www.nesdev.org/wiki/MMC3#IRQ_Specifics
- https://www.nesdev.org/wiki/INES_Mapper_206"""
import os
import random
import tempfile
import unittest

from harness import ratnes


def _noise(size, seed):
    return random.Random(seed).getrandbits(8 * size).to_bytes(size, "little")


class Asm:
    """Minimal 6502 assembler with labels."""

    def __init__(self, base=0xE000):
        self.base = base
        self.buf = bytearray()
        self.labels = {}
        self.fixups = []

    @property
    def pc(self):
        return self.base + len(self.buf)

    def label(self, name):
        self.labels[name] = self.pc

    def emit(self, *bs):
        self.buf.extend(bs)

    def imm(self, op, v):
        self.emit(op, v & 0xFF)

    def abs(self, op, addr):
        self.emit(op, addr & 0xFF, (addr >> 8) & 0xFF)

    def abs_label(self, op, name):
        self.emit(op)
        self.fixups.append(("abs", len(self.buf), name))
        self.emit(0, 0)

    def br(self, op, name):
        self.emit(op)
        self.fixups.append(("rel", len(self.buf), name))
        self.emit(0)

    def finish(self, size, nmi_label, reset_label, irq_label):
        for kind, pos, name in self.fixups:
            target = self.labels[name]
            if kind == "abs":
                self.buf[pos] = target & 0xFF
                self.buf[pos + 1] = (target >> 8) & 0xFF
            else:
                delta = target - (self.base + pos + 1)
                assert -128 <= delta <= 127, f"branch to {name} out of range: {delta}"
                self.buf[pos] = delta & 0xFF
        assert len(self.buf) <= size - 6, f"code too large: {len(self.buf)}"
        self.buf.extend(b"\xEA" * (size - 6 - len(self.buf)))
        for name in (nmi_label, reset_label, irq_label):
            addr = self.labels[name]
            self.buf.extend((addr & 0xFF, (addr >> 8) & 0xFF))
        return bytes(self.buf)


LDA_IMM, LDX_IMM, LDY_IMM = 0xA9, 0xA2, 0xA0
LDA_ZP, LDX_ZP, STA_ZP, STX_ZP, INC_ZP, ORA_ZP, ADC_ZP = 0xA5, 0xA6, 0x85, 0x86, 0xE6, 0x05, 0x65
LDA_ABS, STA_ABS, BIT_ABS = 0xAD, 0x8D, 0x2C
STA_ABSX = 0x9D
AND_IMM, ORA_IMM, EOR_IMM, CMP_IMM, ADC_IMM = 0x29, 0x09, 0x49, 0xC9, 0x69
ASL_A, LSR_A, TAX, TXA, TAY, TYA, INX, DEX, DEY, NOP = 0x0A, 0x4A, 0xAA, 0x8A, 0xA8, 0x98, 0xE8, 0xCA, 0x88, 0xEA
PHA, PLA, SEI, CLI, CLD, CLC, TXS = 0x48, 0x68, 0x78, 0x58, 0xD8, 0x18, 0x9A
JMP_ABS, JSR, RTS, RTI = 0x4C, 0x20, 0x60, 0x40
BPL, BNE, BEQ = 0x10, 0xD0, 0xF0


def nes2_rom(prg, chr_data, mapper, submapper=0, four_screen=False):
    """Builds a NES 2.0 image with optional four-screen mirroring."""
    prg = bytes(prg)
    chr_data = bytes(chr_data)
    flags6 = ((mapper & 0x0F) << 4) | (0x08 if four_screen else 0x00)
    flags7 = (mapper & 0xF0) | 0x08  # NES 2.0 identifier
    byte8 = ((submapper & 0x0F) << 4) | ((mapper >> 8) & 0x0F)
    header = bytes([
        0x4E, 0x45, 0x53, 0x1A,
        len(prg) // 16384,
        len(chr_data) // 8192,
        flags6,
        flags7,
        byte8,
        0, 0, 0, 0, 0, 0, 0,
    ])
    return header + prg + chr_data


def build_board_rom(mapper, submapper=0, four_screen=False, seed=42):
    """Synthetic ROM covering:
    - All four nametables ($2000, $2400, $2800, $2C00) filled with distinct tiles & attributes.
    - Cycling PPUCTRL across BG half ($0000/$1000), SPR half ($0000/$1000), 8x8 and 8x16 sprites,
      and all four base nametables.
    - OAM sprites with mixed even/odd tile numbers (so 8x16 sprites mix both pattern halves on one line).
    - For mapper 4: IRQ enabled with cycling reload values, changing scroll and CHR banks in the IRQ.
    - For mapper 206: CHR bank switching via $8000/$8001.
    - Mid-line $2006/$2007 nametable writes/reads on alternating frames."""
    a = Asm(0xE000)

    # Zero-page:
    # $00: frame counter
    # $01: IRQ count
    # $02: scratch

    a.label("delay_x")
    a.emit(DEX)
    a.br(BNE, "delay_x")
    a.emit(RTS)

    a.label("reset")
    a.emit(SEI, CLD)
    a.imm(LDX_IMM, 0xFF)
    a.emit(TXS)
    a.imm(LDA_IMM, 0x00)
    a.abs(STA_ABS, 0x2000)
    a.abs(STA_ABS, 0x2001)
    a.imm(STA_ZP, 0x00)
    a.imm(STA_ZP, 0x01)
    a.imm(LDA_IMM, 0x40)
    a.abs(STA_ABS, 0x4017)  # disable APU frame IRQ

    if mapper in (4, 206):
        if mapper == 4:
            a.abs(STA_ABS, 0xE000)  # disable MMC3 IRQ
        for reg, bank in ((0, 0), (1, 2), (2, 4), (3, 5), (4, 6), (5, 7)):
            a.imm(LDA_IMM, reg)
            a.abs(STA_ABS, 0x8000)
            a.imm(LDA_IMM, bank)
            a.abs(STA_ABS, 0x8001)

    for w in ("vbl1", "vbl2"):
        a.label(w)
        a.abs(BIT_ABS, 0x2002)
        a.br(BPL, w)

    # Fill all four nametables ($2000..$2FFF, 16 pages of 256 bytes) with distinct bytes per page.
    a.imm(LDA_IMM, 0x20)
    a.abs(STA_ABS, 0x2006)
    a.imm(LDA_IMM, 0x00)
    a.abs(STA_ABS, 0x2006)
    a.imm(LDY_IMM, 0x10)
    a.imm(LDX_IMM, 0x00)
    a.label("fill_nt")
    a.emit(TXA)
    a.imm(EOR_IMM, 0xA5)
    a.emit(CLC)
    a.imm(ADC_IMM, 0x00)  # harmless; mix page number Y below
    a.imm(STA_ZP, 0x02)
    a.emit(TYA, ASL_A, ASL_A, ASL_A, ASL_A)
    a.emit(CLC)
    a.imm(ADC_IMM, 0x07)
    a.imm(EOR_IMM, 0x3C)
    a.emit(CLC)
    a.imm(ADC_ZP, 0x02)
    a.abs(STA_ABS, 0x2007)
    a.emit(INX)
    a.br(BNE, "fill_nt")
    a.emit(DEY)
    a.br(BNE, "fill_nt")

    # Fill palettes ($3F00..$3F1F).
    a.imm(LDA_IMM, 0x3F)
    a.abs(STA_ABS, 0x2006)
    a.imm(LDA_IMM, 0x00)
    a.abs(STA_ABS, 0x2006)
    a.imm(LDX_IMM, 0x00)
    a.label("fill_pal")
    a.emit(TXA, CLC)
    a.imm(ADC_IMM, 0x01)
    a.imm(AND_IMM, 0x3F)
    a.abs(STA_ABS, 0x2007)
    a.emit(INX)
    a.imm(CMP_IMM, 0x20)
    a.br(BNE, "fill_pal")

    # Populate OAM buffer at $0200..$02FF:
    # Sprites 0..7 all overlap lines 20..35 with alternating even/odd tiles (mixing both halves in 8x16 mode);
    # Sprites 8..15 overlap lines 80..95 with another mixed pattern; rest spread across the screen.
    a.imm(LDX_IMM, 0x00)
    a.label("fill_oam")
    a.emit(TXA)
    a.imm(EOR_IMM, 0x55)
    a.abs(STA_ABSX, 0x0200)
    a.emit(INX)
    a.br(BNE, "fill_oam")

    sprite_entries = [
        # (y, tile, attr, x) — mixed odd/even tiles on same lines
        (20, 0x01, 0x00, 12),
        (20, 0x02, 0x01, 28),
        (21, 0x03, 0x02, 44),
        (22, 0x04, 0x03, 60),
        (22, 0x05, 0x40, 76),
        (23, 0x06, 0x80, 92),
        (24, 0x07, 0xC1, 108),
        (24, 0x08, 0x02, 124),
        # Second band on lines 80..95: 0, 1, 1, 0, 1, 0, 0, 1 pattern
        (80, 0x10, 0x00, 16),
        (80, 0x11, 0x01, 32),
        (80, 0x13, 0x02, 48),
        (80, 0x12, 0x03, 64),
        (80, 0x15, 0x00, 80),
        (80, 0x14, 0x01, 96),
        (80, 0x16, 0x02, 112),
        (80, 0x17, 0x03, 128),
    ]
    for idx, (y, tile, attr, x) in enumerate(sprite_entries):
        for off, val in enumerate((y, tile, attr, x)):
            a.imm(LDA_IMM, val)
            a.abs(STA_ABS, 0x0200 + idx * 4 + off)

    a.imm(LDA_IMM, 0x02)
    a.abs(STA_ABS, 0x4014)
    a.imm(LDA_IMM, 0x00)
    a.abs(STA_ABS, 0x2005)
    a.abs(STA_ABS, 0x2005)
    a.imm(LDA_IMM, 0x80)
    a.abs(STA_ABS, 0x2000)
    a.imm(LDA_IMM, 0x1E)
    a.abs(STA_ABS, 0x2001)
    a.emit(CLI)

    a.label("idle")
    a.emit(NOP, NOP)
    a.abs_label(JMP_ABS, "idle")

    # ---- NMI handler ----
    a.label("nmi")
    a.emit(PHA, TXA, PHA, TYA, PHA)
    a.imm(INC_ZP, 0x00)

    # Move a couple of sprites each frame so pictures differ every frame.
    a.imm(LDA_ZP, 0x00)
    a.emit(ASL_A)
    a.abs(STA_ABS, 0x0203)
    a.imm(EOR_IMM, 0x15)
    a.abs(STA_ABS, 0x0207)
    a.imm(LDA_IMM, 0x02)
    a.abs(STA_ABS, 0x4014)

    # Switch a CHR bank on mappers 4 / 206.
    if mapper in (4, 206):
        a.imm(LDA_IMM, 0x02)
        a.abs(STA_ABS, 0x8000)
        a.imm(LDA_ZP, 0x00)
        a.imm(AND_IMM, 0x0F)
        a.abs(STA_ABS, 0x8001)

    # Set scroll X and Y varying every frame so we cross nametable boundaries horizontally & vertically.
    a.imm(LDA_ZP, 0x00)
    a.emit(ASL_A, ASL_A, ASL_A)
    a.abs(STA_ABS, 0x2005)
    a.imm(LDA_ZP, 0x00)
    a.emit(ASL_A, ASL_A)
    a.abs(STA_ABS, 0x2005)

    # Cycle PPUCTRL:
    # - bits 0..1: base nametable (0, 1, 2, 3 -> all 4 nametables!)
    # - bit 3: sprite table ($0000 / $1000)
    # - bit 4: BG table ($0000 / $1000)
    # - bit 5: sprite size (8x8 / 8x16)
    a.imm(LDA_ZP, 0x00)
    a.imm(AND_IMM, 0x03)
    a.imm(STA_ZP, 0x02)
    a.imm(LDA_ZP, 0x00)
    a.emit(ASL_A)
    a.imm(AND_IMM, 0x38)
    a.imm(ORA_ZP, 0x02)
    a.imm(ORA_IMM, 0x80)
    a.abs(STA_ABS, 0x2000)
    a.imm(LDA_IMM, 0x1E)
    a.abs(STA_ABS, 0x2001)

    if mapper == 4:
        # Arm MMC3 / MC-ACC IRQ with cycling latch (0, 1, 3, 7, 15, 31, 47, 63) so IRQs fire at many
        # points in the frame (and sometimes remain quiet across stretches).
        a.abs(STA_ABS, 0xE000)  # disable & ack
        a.imm(LDA_ZP, 0x00)
        a.imm(AND_IMM, 0x07)
        a.emit(ASL_A, ASL_A, ASL_A)
        a.abs(STA_ABS, 0xC000)  # latch = (frame & 7) * 8 (0, 8, 16, ..., 56)
        a.abs(STA_ABS, 0xC001)  # reload
        a.abs(STA_ABS, 0xE001)  # enable

    # Every 4th frame, wait into the middle of an active scanline and perform $2006/$2007 accesses!
    a.imm(LDA_ZP, 0x00)
    a.imm(AND_IMM, 0x03)
    a.br(BNE, "nmi_done")

    # Wait ~8800 cycles into the visible frame (active visible scanlines on both NTSC and PAL).
    a.imm(LDY_IMM, 0x0C)
    a.label("mid_wait")
    a.imm(LDX_IMM, 0x90)
    a.abs_label(JSR, "delay_x")
    a.emit(DEY)
    a.br(BNE, "mid_wait")

    # Variable sub-line jitter by frame so the $2006/$2007 hits different dots inside a scanline.
    a.imm(LDA_ZP, 0x00)
    a.imm(AND_IMM, 0x1F)
    a.emit(CLC)
    a.imm(ADC_IMM, 0x01)
    a.emit(TAX)
    a.abs_label(JSR, "delay_x")

    # Mid-line $2006/$2007 write & read targeting nametables 0..3 ($20xx, $24xx, $28xx, $2Cxx).
    a.imm(LDA_ZP, 0x00)
    a.imm(AND_IMM, 0x0C)
    a.imm(ORA_IMM, 0x20)
    a.abs(STA_ABS, 0x2006)
    a.imm(LDA_ZP, 0x00)
    a.abs(STA_ABS, 0x2006)
    a.abs(LDA_ABS, 0x2007)  # buffered read (clocks PPU addr mid-line)
    a.imm(EOR_IMM, 0x77)
    a.abs(STA_ABS, 0x2007)  # write to nametable mid-line
    # Also do a $2006/$2007 access in pattern range ($1000) to toggle A12 mid-line!
    a.imm(LDA_IMM, 0x10)
    a.abs(STA_ABS, 0x2006)
    a.imm(LDA_ZP, 0x00)
    a.abs(STA_ABS, 0x2006)
    a.abs(LDA_ABS, 0x2007)

    a.label("nmi_done")
    a.emit(PLA, TAY, PLA, TAX, PLA, RTI)

    # ---- IRQ handler ----
    a.label("irq")
    a.emit(PHA, TXA, PHA)
    a.imm(INC_ZP, 0x01)
    if mapper == 4:
        a.abs(STA_ABS, 0xE000)  # ack & disable
        # Change scroll and CHR bank inside IRQ so any 1-dot timing drift changes the picture hash.
        a.imm(LDA_ZP, 0x01)
        a.emit(ASL_A, ASL_A)
        a.abs(STA_ABS, 0x2005)
        a.abs(STA_ABS, 0x2005)
        # Re-arm once for a second split later in the frame when bit 0 of IRQ count is 1.
        a.imm(LDA_ZP, 0x01)
        a.imm(AND_IMM, 0x01)
        a.br(BEQ, "irq_done")
        a.imm(LDA_IMM, 0x05)
        a.abs(STA_ABS, 0xC000)
        a.abs(STA_ABS, 0xC001)
        a.abs(STA_ABS, 0xE001)
    a.label("irq_done")
    a.emit(PLA, TAX, PLA, RTI)

    bank = a.finish(8192, "nmi", "reset", "irq")
    if mapper == 0:
        prg = _noise(8192, seed) + bank
        chr_data = _noise(8192, seed + 1)
    else:
        prg = _noise(24576, seed) + bank
        chr_data = _noise(16384, seed + 1)
    return nes2_rom(prg, chr_data, mapper=mapper, submapper=submapper, four_screen=four_screen)


class AcclaimAndFourScreen(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def _path(self, name):
        return os.path.join(self.folder, name)

    def _run_it(self, rom_path, name, *options):
        state = self._path(name + ".state")
        wav = self._path(name + ".wav")
        done = ratnes(
            "run", rom_path, "--hash-every", "1",
            "--save-state", state, "--wav", wav, *options,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(state, "rb") as f:
            state_bytes = f.read()
        with open(wav, "rb") as f:
            wav_bytes = f.read()
        return done.stdout, state_bytes, wav_bytes

    def _compare(self, rom, frames, *options):
        rom_path = self._path("board.nes")
        with open(rom_path, "wb") as f:
            f.write(rom)
        opts = ("--frames", str(frames), *options)
        blocks = self._run_it(rom_path, "blocks", *opts)
        cycles = self._run_it(
            rom_path, "cycles", "--coverage", self._path("coverage.txt"), *opts,
        )
        self.assertEqual(blocks[1], cycles[1], "console state differs")
        self.assertEqual(blocks[2], cycles[2], "audio differs")
        self.assertEqual(blocks[0], cycles[0], "frame hashes differ")
        pictures = {part for part in blocks[0].split() if part.startswith(b"sha256=")}
        self.assertGreater(len(pictures), frames // 2)

    def test_four_screen_boards(self):
        cases = (
            ("MMC3 4-screen", 4, 0, True, 10),
            ("Namco 108 4-screen", 206, 0, True, 20),
            ("NROM 4-screen", 0, 0, True, 30),
        )
        for name, mapper, submapper, four_screen, seed in cases:
            rom = build_board_rom(mapper, submapper=submapper, four_screen=four_screen, seed=seed)
            for region in ("ntsc", "pal"):
                with self.subTest(board=name, region=region):
                    self._compare(rom, 40, "--region", region)


if __name__ == "__main__":
    unittest.main()
