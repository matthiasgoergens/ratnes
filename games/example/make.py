"""Writes the game that this folder is about: python3 games/example/make.py game.nes

A made-up one, so that the folder can be tried without anybody's cartridge. All the work is done in the NMI handler. Held
Right makes the player faster, by 1 pixel a frame each frame and up to 5; letting go stops at once.
"""
import sys

CODE = {
    0xC000: """
        78 D8 A2 FF 9A          SEI, CLD, LDX #$FF, TXS
        A9 00 8D 00 20          LDA #0, STA $2000: no NMI yet
        8D 01 20                STA $2001: no picture
        A9 40 8D 17 40          LDA #$40, STA $4017: no IRQ from the sound chip
        2C 02 20 10 FB          C012: BIT $2002, BPL C012: the first vertical blank
        2C 02 20 10 FB          C017: the second one
        A9 80 8D 00 20          LDA #$80, STA $2000: NMI on
        4C 21 C0                C021: JMP C021""",
    0xD000: """
        48 8A 48 98 48          the NMI handler saves A, X and Y
        AD 02 20                LDA $2002
        A2 01 8E 16 40          LDX #1, STX $4016
        CA 8E 16 40             DEX, STX $4016: the pad holds its buttons
        A0 08                   LDY #8
        AD 16 40 4A 26 10       D013: LDA $4016, LSR A, ROL $10
        88 D0 F7                DEY, BNE D013
        20 00 D1                JSR D100
        68 A8 68 AA 68 40       and gives them back: RTI""",
    0xD100: """
        A5 10 29 01 D0 05       LDA $10, AND #1, BNE D10B: is Right held?
        A9 00 85 21 60          no: LDA #0, STA $21, RTS
        A5 21 C9 05 B0 02       D10B: LDA $21, CMP #5, BCS D113
        E6 21                   INC $21: faster
        A5 20 18 65 21          D113: LDA $20, CLC, ADC $21
        90 02 A9 FF             BCC D11C, LDA #$FF: the end of the level
        85 20 60                D11C: STA $20, RTS""",
    0xFFFA: "00 D0 00 C0 00 C0  NMI, reset, IRQ",
}


def code(text):
    """The bytes at the start of each line; what doesn't look like one begins the comment."""
    out = bytearray()
    for line in text.splitlines():
        for word in line.split():
            if len(word) != 2 or not set(word) <= set("0123456789ABCDEF"):
                break
            out.append(int(word, 16))
    return bytes(out)


def image():
    prg = bytearray(0x8000)
    for at, text in CODE.items():
        data = code(text)
        prg[at - 0x8000:at - 0x8000 + len(data)] = data
    return b"NES\x1a\x02\x01" + bytes(10) + bytes(prg) + bytes(0x2000)      # mapper 0, 32 KiB and 8 KiB


if __name__ == "__main__":
    with open(sys.argv[1], "wb") as f:
        f.write(image())
