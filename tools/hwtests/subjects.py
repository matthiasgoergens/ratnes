"""Where each of AccuracyCoin's subjects is tested here: a pattern for the names of our tests, in order of its menu.

AccuracyCoin (https://github.com/100thCoin/AccuracyCoin) is by 100thCoin, and its names are used only to say what is meant. The
tests here are our own and look at more places. tests/test_hwtests.py checks that each pattern finds a test, and that no
subject of tests/expected/accuracycoin.txt is missing.
"""
import re

# These have no test here, for the reason given.
LEFT_OUT = {
    "PPU Behavior / CHR ROM is not writable": "the ROMs have character RAM, so that the tests can choose the patterns",
}

SUBJECTS = {
    "CPU Behavior / ROM is not writable": "bus:OPEN BUS/ROM IS NOT WRITTEN",
    "CPU Behavior / RAM Mirroring": "bus:OPEN BUS/RAM",
    "CPU Behavior / PC Wraparound": "bus:CODE IN REGISTERS/OVER $FFFF",
    "CPU Behavior / The Decimal Flag": "cpu:CPU OPCODES/69 ADC",
    "CPU Behavior / The B Flag": "bus:CODE IN REGISTERS/00 BRK",
    "CPU Behavior / Dummy read cycles": "bus:DUMMY ACCESSES/BD LDA",
    "CPU Behavior / Dummy write cycles": "bus:DUMMY ACCESSES/EE INC",
    "CPU Behavior / Open Bus": "bus:OPEN BUS/READ",
    "CPU Behavior / All NOP instructions": "cpu:CPU OPCODES/.. NOP",
    "Addressing mode wraparound / Absolute Indexed": "bus:DUMMY ACCESSES/WRAP ABX",
    "Addressing mode wraparound / Zero Page Indexed": "cpu:CPU OPCODES/B5 LDA",
    "Addressing mode wraparound / Indirect": "cpu:CPU OPCODES/6C JMP",
    "Addressing mode wraparound / Indirect, X": "bus:DUMMY ACCESSES/WRAP INX",
    "Addressing mode wraparound / Indirect, Y": "bus:DUMMY ACCESSES/WRAP INY",
    "Addressing mode wraparound / Relative": "bus:CODE IN REGISTERS/BRANCH OVER $FFFF",
    "CPU Interrupts / Interrupt flag latency": "cpu:INTERRUPTS/",
    "CPU Interrupts / NMI Overlap BRK": "ppu:BLANK INTERRUPT/NEAR A BRK",
    "CPU Interrupts / NMI Overlap IRQ": "ppu:BLANK INTERRUPT/NEAR AN IRQ",
    "APU Registers and DMA tests / DMA + Open Bus": "bus:DMA AND REGISTERS/LOAD, NOBODY",
    "APU Registers and DMA tests / DMA + $2002 Read": "bus:DMA AND REGISTERS/LOAD, .2002",
    "APU Registers and DMA tests / DMA + $2007 Read": "bus:DMA AND REGISTERS/LOAD, .2007 READ",
    "APU Registers and DMA tests / DMA + $2007 Write": "bus:DMA AND REGISTERS/LOAD, .2007 WRITE",
    "APU Registers and DMA tests / DMA + $4015 Read": "bus:DMA AND REGISTERS/LOAD, .4015",
    "APU Registers and DMA tests / DMA + $4016 Read": "bus:CONTROLLERS/.4016 IN A LOAD",
    "APU Registers and DMA tests / DMC DMA Bus Conflicts": "cpu:DMC DMA, REFILLS/CONFLICT",
    "APU Registers and DMA tests / DMC DMA + OAM DMA": "cpu:SPRITE DMA/REFILL",
    "APU Registers and DMA tests / Explicit DMA Abort": "cpu:DMC/STOP",
    "APU Registers and DMA tests / Implicit DMA Abort": "cpu:DMC DMA, LOADS/",
    "APU Tests / Length Counter": "cpu:LENGTH COUNTERS/",
    "APU Tests / Length Table": "cpu:LENGTH COUNTERS/",
    "APU Tests / Frame Counter IRQ": "cpu:FRAME COUNTER/",
    "APU Tests / Frame Counter 4-step": "cpu:MODE CHANGES/00 TO 00",
    "APU Tests / Frame Counter 5-step": "cpu:MODE CHANGES/80 TO 80",
    "APU Tests / Delta Modulation Channel": "cpu:DMC/",
    "APU Tests / APU Register Activation": "bus:CODE IN REGISTERS/DMA AT $4000",
    "APU Tests / Controller Strobing": "bus:CONTROLLERS/INC .4016",
    "APU Tests / Controller Clocking": "bus:CONTROLLERS/.4016 LDA",
    "CPU Behavior 2 / Instruction Timing": "cpu:CPU OPCODES/",
    "CPU Behavior 2 / Implied Dummy Reads": "bus:CODE IN REGISTERS/E8 INX",
    "CPU Behavior 2 / Branch Dummy Reads": "bus:CODE IN REGISTERS/10 BPL",
    "CPU Behavior 2 / JSR Edge Cases": "bus:CODE IN REGISTERS/JSR OVER ITSELF",
    "CPU Behavior 2 / Internal Data Bus": "bus:OPEN BUS/AD LDA",
    "CPU Behavior 2 / DMA Landing on Write": "cpu:DMC DMA, REFILLS/",
    "CPU Behavior 2 / DMC Playback Rate": "cpu:DMC/RATE",
    "CPU Behavior 2 / DMC Reload Timing": "cpu:DMC DMA, REFILLS/",
    "PPU Behavior / PPU Register Mirroring": "bus:OPEN BUS/REGISTERS AT",
    "PPU Behavior / PPU Register Open Bus": "ppu:FLAGS/OPEN BITS",
    "PPU Behavior / PPU Read Buffer": "ppu:PALETTES/OVER THE EDGE",
    "PPU Behavior / Palette RAM Quirks": "ppu:PALETTES/WRITE",
    "PPU VBlank Timing / VBlank beginning": "ppu:FLAGS/START OF BLANK",
    "PPU VBlank Timing / VBlank end": "ppu:FLAGS/END OF BLANK",
    "PPU VBlank Timing / NMI Control": "ppu:BLANK INTERRUPT/OFF AND ON",
    "PPU VBlank Timing / NMI Timing": "ppu:BLANK INTERRUPT/ON AT THE START",
    "PPU VBlank Timing / NMI Suppression": "ppu:BLANK INTERRUPT/LOOK AT THE START",
    "PPU VBlank Timing / NMI at VBlank end": "ppu:BLANK INTERRUPT/ALLOWED AT THE END",
    "PPU VBlank Timing / NMI disabled at VBlank": "ppu:BLANK INTERRUPT/OFF AT THE START",
    "Sprite Evaluation / Sprite 0 Hit behavior": "ppu:SPRITE 0/X",
    "Sprite Evaluation / $2002 flag timing": "ppu:SPRITE OVERFLOW/",
    "Sprite Evaluation / Suddenly Resize Sprite": "ppu:PICTURE/",
    "Sprite Evaluation / Arbitrary Sprite zero": "oam:OAM WRITES/ADDRESS",
    "Sprite Evaluation / Sprite overflow behavior": "ppu:SPRITE OVERFLOW/",
    "Sprite Evaluation / Misaligned OAM behavior": "oam:OAM WRITES/ADDRESS",
    "Sprite Evaluation / Misaligned OAM DMA": "bus:DMA AND REGISTERS/SPRITES TO",
    "Sprite Evaluation / OAM Corruption": "oam:OAM WRITES/OFF",
    "Advanced Sprite Evaluation / Sprites On Scanline 0": "ppu:SPRITE 0/TILE",
    "Advanced Sprite Evaluation / Stale Sprite Shift Regs": "ppu:PICTURE/",
    "Advanced Sprite Evaluation / Misaligned OAM2 Address": "oam:OAM WRITES/OFF",
    "Advanced Sprite Evaluation / Frozen OAM2 Increment": "oam:OAM WRITES/OFF",
    "Advanced Background Evaluation / Attributes As Tiles": "ppu:PICTURE/",
    "Advanced Background Evaluation / Stale BG Shift Registers": "ppu:PICTURE/",
    "Advanced Background Evaluation / BG Serial In": "ppu:PICTURE/",
    "Advanced Background Evaluation / ALE + Read": "ppu:PICTURE/",
    "Advanced Background Evaluation / Hybrid Addresses": "ppu:PICTURE/",
    "PPU Misc. / $2004 Stress Test": "oam:OAM READS/",
    "PPU Misc. / $2007 Stress Test": "ppu:RANDOM DATA/",
    "PPU Misc. / $2007 read w/ rendering": "ppu:RANDOM DATA/",
    "PPU Misc. / Address $2004 behavior": "oam:OAM READS/",
    "PPU Misc. / INC $4014": "bus:DMA AND REGISTERS/INC .4014",
    "PPU Misc. / Rendering Flag Behavior": "ppu:ODD FRAMES/",
    "PPU Misc. / t Register Quirks": "ppu:SCROLLING/",
}


def tests_of(subject, names):
    """The tests for a subject. `names` has those of each ROM. An unofficial opcode is found by its number."""
    opcode = re.search(r"^Unofficial.* / \$(..) ", subject)
    which, pattern = ("cpu:CPU OPCODES/%s " % opcode[1] if opcode else SUBJECTS.get(subject, "cpu:(?!)")).split(":", 1)
    return [n for n in names[which] if re.match(pattern.replace("$", "."), n)]
