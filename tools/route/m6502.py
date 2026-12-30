"""The official opcodes of the 6502, and the word that machine.h has for each (RT_INFO).

https://www.nesdev.org/wiki/CPU_unofficial_opcodes (table) and https://www.nesdev.org/6502_cpu.txt (cycles)"""

MODES = {}
def _modes(mode, ops):
    for o in ops.split(): MODES[int(o, 16)] = mode
_modes('IMP', '08 18 28 38 48 58 68 78 88 8A 98 9A A8 AA B8 BA C8 CA D8 E8 EA F8 40 60 00')
_modes('ACC', '0A 2A 4A 6A')
_modes('IMM', '09 29 49 69 A0 A2 A9 C0 C9 E0 E9')
_modes('ZP', '05 06 24 25 26 45 46 65 66 84 85 86 A4 A5 A6 C4 C5 C6 E4 E5 E6')
_modes('ZX', '15 16 35 36 55 56 75 76 94 95 B4 B5 D5 D6 F5 F6')
_modes('ZY', '96 B6')
_modes('IX', '01 21 41 61 81 A1 C1 E1')
_modes('IY', '11 31 51 71 91 B1 D1 F1')
_modes('AB', '0D 0E 20 2C 2D 2E 4C 4D 4E 6D 6E 8C 8D 8E AC AD AE CC CD CE EC ED EE')
_modes('AX', '1D 1E 3D 3E 5D 5E 7D 7E 9D BC BD DD DE FD FE')
_modes('AY', '19 39 59 79 99 B9 BE D9 F9')
_modes('REL', '10 30 50 70 90 B0 D0 F0')
_modes('IND', '6C')
LEN = dict(IMP=1, ACC=1, IMM=2, ZP=2, ZX=2, ZY=2, IX=2, IY=2, AB=3, AX=3, AY=3, REL=2, IND=3)
CYC = [int(c) for c in (
    '76000350322004602500046024000470' '66003350422044602500046024000470' '66000350322034602500046024000470' '66000350422054602500046024000470'
    '06003330202044402600444025200500' '26203330222044402500444024204440' '26003350222044602500046024000470' '26003350222044602500046024000470')]
OPS = {}
for _names in ('ORA 09 05 15 0D 1D 19 01 11|AND 29 25 35 2D 3D 39 21 31|EOR 49 45 55 4D 5D 59 41 51|ADC 69 65 75 6D 7D 79 61 71|SBC E9 E5 F5 ED FD F9 E1 F1|'
               'CMP C9 C5 D5 CD DD D9 C1 D1|LDA A9 A5 B5 AD BD B9 A1 B1|CPX E0 E4 EC|CPY C0 C4 CC|LDX A2 A6 B6 AE BE|LDY A0 A4 B4 AC BC|BIT 24 2C|'
               'STA 85 95 8D 9D 99 81 91|STX 86 96 8E|STY 84 94 8C|ASL 0A 06 16 0E 1E|ROL 2A 26 36 2E 3E|LSR 4A 46 56 4E 5E|ROR 6A 66 76 6E 7E|'
               'INC E6 F6 EE FE|DEC C6 D6 CE DE|TAX AA|TAY A8|TXA 8A|TYA 98|TSX BA|TXS 9A|INX E8|INY C8|DEX CA|DEY 88|CLC 18|SEC 38|CLI 58|SEI 78|'
               'CLV B8|CLD D8|SED F8|NOP EA|PHA 48|PHP 08|PLA 68|PLP 28|BRANCH 10 30 50 70 90 B0 D0 F0|JMP 4C|JMPI 6C|JSR 20|RTS 60|RTI 40|BRK 00').split('|'):
    _n = _names.split()
    for _o in _n[1:]: OPS[int(_o, 16)] = _n[0]
LOADS = {'ORA', 'AND', 'EOR', 'ADC', 'SBC', 'CMP', 'CPX', 'CPY', 'BIT', 'LDA', 'LDX', 'LDY'}
STORES = {'STA', 'STX', 'STY'}
RMW = {'ASL', 'ROL', 'LSR', 'ROR', 'INC', 'DEC'}
# the order of the two enums in machine.h
_KIND = ['', 'ORA', 'AND', 'EOR', 'ADC', 'SBC', 'CMP', 'CPX', 'CPY', 'BIT', 'LDA', 'LDX', 'LDY', 'STA', 'STX', 'STY', 'ASL', 'ROL', 'LSR', 'ROR', 'INC', 'DEC',
         'TAX', 'TAY', 'TXA', 'TYA', 'TSX', 'TXS', 'INX', 'INY', 'DEX', 'DEY', 'CLC', 'SEC', 'CLI', 'SEI', 'CLV', 'CLD', 'SED', 'NOP',
         'PHA', 'PHP', 'PLA', 'PLP', 'BRANCH', 'JMP', 'JMPI', 'JSR', 'RTS', 'RTI', 'BRK']
_MODE = dict(IMP=0, ACC=0, REL=0, IND=0, IMM=1, ZP=2, ZX=3, ZY=4, AB=5, AX=6, AY=7, IX=8, IY=9)


def info(op):
    """RT_INFO's word: cycles, mode, what, reads, writes, page cycle, writes at the end, length."""
    if op not in OPS: return 0
    what, mode = OPS[op], MODES[op]
    memory = _MODE[mode] >= 2 and what not in ('JMP', 'JSR')
    reads, writes = memory and what in LOADS | RMW, memory and what in STORES | RMW
    cross = reads and not writes and mode in ('AX', 'AY', 'IY')
    tail = 2 if memory and what in RMW else 1 if writes or what in ('PHA', 'PHP') else 0
    kind = 0 if what in ('JMP', 'JSR') else _MODE[mode]
    return CYC[op] | kind << 3 | _KIND.index(what) << 7 | reads << 13 | writes << 14 | cross << 15 | tail << 16 | LEN[mode] << 18


def table():
    return 'TABLE u32 RT_INFO[256] = {\n%s};\n' % ''.join('    %s,\n' % ', '.join('0x%05X' % info(o) for o in range(r, r + 8)) for r in range(0, 256, 8))


if len(OPS) != 151 or set(OPS) != set(MODES): raise AssertionError('opcode table')
