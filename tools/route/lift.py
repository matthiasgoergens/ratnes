"""From a ROM image to what machine.h is compiled with: spec.h (the board and the opcode table), rom.bin
(program, characters and marks at waiting loops) and, from the places that a run has used, lifted.h.

All three are made from the game, so they stay out of the repository."""
import hashlib, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m6502
from m6502 import CYC, LEN, LOADS, MODES, OPS, RMW, STORES

# mapper: (bus conflicts by submapper, as ratnes has them; bytes that the program can switch at once)
BOARDS = {0: (lambda s: False, 0x8000), 1: (lambda s: False, 0x4000), 2: (lambda s: s != 1, 0x4000), 3: (lambda s: s != 1, 0x8000), 7: (lambda s: s == 2, 0x8000),
          11: (lambda s: s == 2, 0x8000), 34: (lambda s: True, 0x8000), 66: (lambda s: True, 0x8000)}
LOOK, POLL, STIR = 1, 2, 255   # the marks at waiting loops, as in machine.h


class Refused(Exception): pass


class Game:
    def __init__(self, path, ram_code=False):
        with open(path, 'rb') as f: d = f.read()
        if len(d) < 16 or d[:4] != b'NES\x1a': raise Refused('not an iNES image')
        two = d[7] & 12 == 8
        self.mapper = d[6] >> 4 | d[7] & 0xF0 | ((d[8] & 15) << 8 if two else 0)
        self.sub = d[8] >> 4 if two else 0
        prg, chars = d[4] | ((d[9] & 15) << 8 if two else 0), d[5] | ((d[9] >> 4) << 8 if two else 0)
        at = 16 + (512 if d[6] & 4 else 0)
        self.prg, self.chr = d[at:at + prg * 0x4000], d[at + prg * 0x4000:at + prg * 0x4000 + chars * 0x2000]
        self.vertical, self.sha, self.ram_code = d[6] & 1, hashlib.sha256(d).hexdigest(), ram_code
        if self.mapper not in BOARDS: raise Refused('mapper %d is not supported yet' % self.mapper)
        if d[6] & 8: raise Refused('four-screen boards are not supported')
        if len(self.prg) != prg * 0x4000 or len(self.chr) != chars * 0x2000: raise Refused('the image is shorter than its header says')
        if not prg or prg & (prg - 1) or chars & (chars - 1): raise Refused('the size of the program is not a power of two')
        conflicts, self.window = BOARDS[self.mapper]
        self.conflicts = int(conflicts(self.sub))
        self.wram = 0
        if self.mapper == 1:
            sizes = [64 << (n & 15) if n & 15 else 0 for n in (d[10], d[10] >> 4)] if two else [8192]
            self.wram = sum(sizes)
            if self.wram not in (0, 8192) or prg > 32: raise Refused('MMC1 boards with more than 8 KiB of RAM or 512 KiB of program are not supported')

    # -- places: offsets into the program. A place can answer at more than one address if banks move.

    def slots(self, p):
        """The CPU addresses at which the program can see this place."""
        size = len(self.prg)
        if self.mapper in (0, 3): return [0x8000 + a for a in range(p, 0x8000, size)]
        if self.window == 0x8000: return [0x8000 + p % 0x8000]
        if self.mapper == 2: return [0x8000 + p % 0x4000] + ([0xC000 + p % 0x4000] if p >= size - 0x4000 else [])
        return [0x8000 + p % 0x4000, 0xC000 + p % 0x4000]

    def decode(self, p):
        """(opcode, mode, operand), or None where no whole instruction stands in this 8 KiB."""
        op = self.prg[p] if p < len(self.prg) else 0x02
        if op not in OPS or p % 0x2000 + LEN[MODES[op]] > 0x2000: return None
        n = LEN[MODES[op]]
        return op, MODES[op], 0 if n == 1 else self.prg[p + 1] if n == 2 else self.prg[p + 1] | self.prg[p + 2] << 8

    def waits(self):
        """Marks for loops that only look at memory until an interrupt changes it, at the jump that closes the
        loop. They say where machine.h should look for a loop, no more: it checks what it finds."""
        out, prg = bytearray(len(self.prg)), self.prg
        for p in range(len(prg)):
            d = self.decode(p)
            if not d: continue
            op, mode, arg = d
            if op == 0x4C and arg >= 0x8000: t = p - p % 0x2000 + arg % 0x2000
            elif mode == 'REL': t = p + 2 + (arg ^ 0x80) - 0x80
            else: continue
            if not 0 <= p - t <= 24 or t // 0x2000 != p // 0x2000: continue
            if op == 0x4C and p - t == 6 and prg[t] == 0xA5 and prg[t + 2] == 0x65 and prg[t + 4] == 0x85 and prg[t + 3] == prg[t + 5] != prg[t + 1]:
                out[p] = STIR
                continue
            out[p] = self.looks(t, p)
        return bytes(out)

    def looks(self, t, end):
        """LOOK or POLL if the loop from t to the jump at `end` only looks at memory (or at $2002) and settles after a turn, else 0."""
        q, wrote, needs, mark = t, set(), set(), LOOK
        while q <= end:
            d = self.decode(q)
            if not d: return 0
            op, mode, arg = d
            what = OPS[op]
            if what not in EFFECT or (q != end and what == 'JMP'): return 0
            if what in LOADS and mode == 'AB' and arg & 0xE007 == 0x2002: mark = POLL
            elif what in LOADS and mode not in ('IMM', 'ZP') and not (mode == 'AB' and (arg < 0x2000 or arg >= 0x8000)): return 0
            reads, writes = EFFECT[what] if what != 'BRANCH' else (FLAG_OF[op >> 6], '')
            needs |= set(reads) - wrote
            wrote |= set(writes)
            if q == end: return 0 if needs & wrote else mark
            q += LEN[mode]
        return 0

    def spec(self):
        return ('#define RT_MAPPER %d\n#define RT_PRG 0x%X\n#define RT_CHR 0x%X\n#define RT_MIRROR %d\n#define RT_WRAM %d\n#define RT_CONFLICTS %d\n#define RT_RAM_CODE %d\n'
                % (self.mapper, len(self.prg), len(self.chr), self.vertical, self.wram, self.conflicts, self.ram_code)) + m6502.table()

    def image(self): return self.prg + (self.chr or bytes(16)) + self.waits()


# what an instruction reads and writes among the registers and flags, for those that a waiting loop may hold
FLAG_OF = {0: 'n', 1: 'v', 2: 'c', 3: 'z'}
EFFECT = dict(LDA=('', 'anz'), LDX=('', 'xnz'), LDY=('', 'ynz'), CMP=('a', 'cnz'), CPX=('x', 'cnz'), CPY=('y', 'cnz'), BIT=('a', 'nzv'), AND=('a', 'anz'), ORA=('a', 'anz'),
              EOR=('a', 'anz'), TAX=('a', 'xnz'), TAY=('a', 'ynz'), TXA=('x', 'anz'), TYA=('y', 'anz'), CLC=('', 'c'), SEC=('', 'c'), CLV=('', 'v'), NOP=('', ''), BRANCH=('', ''), JMP=('', ''))
