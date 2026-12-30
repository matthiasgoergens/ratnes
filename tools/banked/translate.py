#!/usr/bin/env python3
"""translate.py: turns the parts of a program that a run has used into C, for a much faster banked.c.

  translate.py ROM --cover FILE [--cover FILE ..] [--wram STATE] --out FILE.inc

FILE is what `banked run --cover` writes: the places of the instructions that were run. From them the
translation follows every branch, jump and call whose target is known. STATE is a state saved by the
tools, for games that run code from cartridge RAM: its copy of that code is translated, and trans.inc
uses the translation only for as long as cartridge RAM holds the same code. Build with

  cc -O2 -DBK_TRANSLATED='"FILE.inc"' .. banked.c

Each block of instructions becomes a C function that ends by going on to the next one. Nothing depends
on the lists being complete or right: at a place that has no translation the interpreter goes on, and
a block does what the interpreter does, to the cycle. tests/test_banked.py compares the two. The output
is made from the program, so it must be treated like the ROM image: keep it out of the repository."""
import argparse, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.kit import cpu  # noqa: E402

_SHORT = dict(imp='IMP', acc='ACC', imm='IMM', zp='ZP', zpx='ZX', zpy='ZY', izx='IX', izy='IY', abs='AB', abx='AX', aby='AY', rel='REL', ind='IND')
_OFFICIAL = [o for o in cpu.OPS if o.official]
MODES = {o.code: _SHORT[o.mode] for o in _OFFICIAL if o.name != 'BRK'}
LEN = {_SHORT[mode]: n for mode, n in cpu.LENGTH.items()}
CYC = [o.cycles if o.official else 0 for o in cpu.OPS]
STORES = {o.code: o.name[-1].lower() for o in _OFFICIAL if o.access == 'w'}
LOADS = {o.code: o.name for o in _OFFICIAL if o.access == 'r' or o.mode == 'imm'}
RMW = {o.code: o.name for o in _OFFICIAL if o.access == 'm'}
IMPLIED = {0xAA: 'x = a; NZ(x);', 0xA8: 'y = a; NZ(y);', 0x8A: 'a = x; NZ(a);', 0x98: 'a = y; NZ(a);', 0xBA: 'x = c->sp; NZ(x);', 0x9A: 'c->sp = (uint8_t)x; LOWEST;',
           0xE8: 'x = (x + 1u) & 0xFFu; NZ(x);', 0xC8: 'y = (y + 1u) & 0xFFu; NZ(y);', 0xCA: 'x = (x - 1u) & 0xFFu; NZ(x);', 0x88: 'y = (y - 1u) & 0xFFu; NZ(y);',
           0x18: 'cf = 0;', 0x38: 'cf = 1;', 0x58: 'c->pid &= (uint8_t)~I;', 0x78: 'c->pid |= I;', 0xB8: 'c->vf = 0;', 0xD8: 'c->pid &= (uint8_t)~D;', 0xF8: 'c->pid |= D;', 0xEA: '',
           0x48: 'PUSH_(a);', 0x08: 'PUSH_(FLAGS_ | B | U);', 0x68: 'a = PULL_; NZ(a);', 0x28: '{ uint8_t f_ = PULL_; SETFLAGS_(f_); }',
           0x0A: 'cf = a >> 7; a = a << 1 & 0xFFu; NZ(a);', 0x4A: 'cf = a & 1u; a >>= 1; NZ(a);',
           0x2A: '{ uint32_t in_ = cf; cf = a >> 7; a = (a << 1 | in_) & 0xFFu; NZ(a); }', 0x6A: '{ uint32_t in_ = cf; cf = a & 1u; a = a >> 1 | in_ << 7; NZ(a); }'}
CONDS = {0x10: '!(nz & 0x180u)', 0x30: 'nz & 0x180u', 0x50: '!c->vf', 0x70: 'c->vf', 0x90: '!cf', 0xB0: 'cf', 0xD0: 'nz & 0xFFu', 0xF0: '!(nz & 0xFFu)'}
ENDS = {0x4C, 0x6C, 0x20, 0x60, 0x40}


class Program:
    """Places are numbers: an offset into PRG ROM, or the size of PRG ROM + an offset into cartridge RAM."""

    def __init__(self, rom, wram):
        self.mapper = rom[6] >> 4 | rom[7] & 0xF0
        if self.mapper not in (0, 1): raise SystemExit('mapper %d is not supported' % self.mapper)
        start, self.size = 16 + (512 if rom[6] & 4 else 0), rom[4] * 0x4000
        self.prg = rom[start:start + self.size]
        self.wram = wram
        self.fixed = self.size - 0x4000          # MMC1: the last bank is always at C000

    def cpu(self, p):
        if p >= self.size: return 0x6000 + p - self.size
        if self.mapper == 0: return 0x8000 + p if self.size > 0x4000 else 0xC000 + p
        return 0xC000 + p - self.fixed if p >= self.fixed else 0x8000 + p % 0x4000

    def place(self, addr, here):
        """The place of a CPU address as seen from code at `here`; None if the code can't know it."""
        if addr >= 0xC000 and self.mapper: return self.fixed + addr - 0xC000
        if addr >= 0x8000 and not self.mapper: return (addr - 0x8000) % self.size
        if addr >= 0x8000: return here - here % 0x4000 + addr - 0x8000 if here < self.fixed else None
        if addr >= 0x6000 and self.wram: return self.size + addr - 0x6000
        return None

    def byte(self, p): return self.prg[p] if p < self.size else self.wram[p - self.size]

    def room(self, p):
        """Bytes from this place to the end of its bank."""
        return self.size + 0x2000 - p if p >= self.size else 0x4000 - p % 0x4000

    def decode(self, p):
        """(opcode, mode, operand), or None at something that is no instruction here."""
        if p >= self.size + (0x2000 if self.wram else 0) or self.room(p) < 4: return None
        op = self.byte(p)
        mode = MODES.get(op)
        if not mode: return None
        n = LEN[mode]
        return op, mode, 0 if n == 1 else self.byte(p + 1) if n == 2 else self.byte(p + 1) | self.byte(p + 2) << 8


def find(prog, seen):
    """All instructions to translate and the places where a block has to begin."""
    code, heads, todo = {}, set(), []
    # A routine whose calls never come back reads what follows the call as data, a list of targets say.
    calls, back = {}, {}
    for p in seen:
        d = prog.decode(p)
        if d and d[0] == 0x20:
            t = prog.place(d[2], p)
            calls[t] = calls.get(t, 0) + 1
            back[t] = back.get(t, 0) + (p + 3 in seen)
    odd = {t for t in calls if t is not None and not back[t]}
    todo = sorted(seen)
    after = set()
    while todo:
        p = todo.pop()
        if p in code: continue
        d = prog.decode(p)
        if not d: continue
        op, mode, arg = d
        code[p] = d
        to = []
        if mode == 'REL':
            t = prog.place((prog.cpu(p) + 2 + (arg ^ 0x80) - 0x80) & 0xFFFF, p)
            if t is not None: to.append(t); heads.add(t)
            heads.add(p + 2)
        elif op in (0x4C, 0x20):
            t = prog.place(arg, p)
            if t is not None: to.append(t); heads.add(t)
            if op == 0x20:
                heads.add(p + 3)
                if t is None or t not in odd: to.append(p + 3)
        if op not in ENDS: to.append(p + LEN[mode]); after.add(p + LEN[mode])
        todo += to
    heads |= {p for p in code if p not in after}   # reached only by a jump that the code computes
    return code, heads & set(code)


class Writer:
    def __init__(self, prog, code, heads):
        self.g, self.code, self.heads, self.out = prog, code, heads, []
        self.names = {p: i + 1 for i, p in enumerate(sorted(heads))}

    def go(self, addr, here):
        """Text that goes on at a CPU address."""
        p = self.g.place(addr, here)
        if p is None: return 'GO(0x%04Xu);' % addr
        if p in self.names: return 'TAIL b%d(PASS);' % self.names[p]
        return 'c->pc = 0x%04Xu; TAIL leave(PASS);' % addr

    def data(self, base, reg, here):
        """An expression for the byte at base + reg if where it lies is known, else None."""
        last = base + (255 if reg else 0)
        idx = ' + %s' % reg if reg else ''
        if last < 0x800: return 'ram[0x%03Xu%s]' % (base, idx)
        if last < 0x2000: return 'ram[(0x%04Xu%s) & 0x7FFu]' % (base, idx)
        if self.g.mapper and base >= 0x6000 and last < 0x8000: return 'ram[BK_RAM + 0x%04Xu%s]' % (base - 0x6000, idx)
        if base >= 0x8000 and last < 0x10000 and (base >= 0xC000 or last < 0xC000 or not self.g.mapper):
            p = self.g.place(base, here)
            if p is None: return 'c->low[0x%04Xu%s]' % (base - 0x8000, idx)
            if not reg: return '0x%02Xu' % self.g.byte(p)
            if self.g.mapper or p + 255 < self.g.size: return 'c->prg[0x%05Xu%s]' % (p, idx)
        return None

    def address(self, mode, arg, reads):
        """Statements that set ad, for the modes that need it; reads that cross a page take a cycle more."""
        reg = 'x' if mode in ('AX',) else 'y'
        if mode == 'IX': return 'ad = ZPW_((0x%02Xu + x) & 0xFFu);' % arg
        base = 'ZPW_(0x%02Xu)' % arg if mode == 'IY' else '0x%04Xu' % arg
        if mode == 'AB': return 'ad = %s;' % base
        s = 'by = %s; ad = (by + %s) & 0xFFFFu;' % (base, reg)
        return s + (' over = ((by ^ ad) & 0xFF00u) != 0; t += over;' if reads else '')

    def block(self, head):
        g, out, acc = self.g, [], [0, 0]
        def flush():
            if acc[0]: out.append('TIME(%du, %du);' % tuple(acc)); acc[:] = [0, 0]
        p = head
        while True:
            op, mode, arg = self.code[p]
            pc, n = g.cpu(p), LEN[mode]
            acc[0] += 1; acc[1] += CYC[op]
            nxt = (pc + n) & 0xFFFF
            if mode == 'REL':
                to = (nxt + (arg ^ 0x80) - 0x80) & 0xFFFF
                flush()
                out.append('if (%s) { TIME(0u, %du); %s%s }' % (CONDS[op], 1 + ((to ^ nxt) >> 8 != 0), 'LIMIT(0x%04Xu); ' % to if to <= pc else '', self.go(to, p)))
                out.append(self.go(nxt, p))
                break
            if op == 0x4C: flush(); out.append(('LIMIT(0x%04Xu); ' % arg if arg <= pc else '') + self.go(arg, p)); break
            if op == 0x20:
                flush()
                out.append('CALL(0x%02Xu, 0x%02Xu); %s%s' % ((pc + 2) >> 8 & 255, (pc + 2) & 255, 'LIMIT(0x%04Xu); ' % arg if arg <= pc else '', self.go(arg, p)))
                break
            if op == 0x60: flush(); out.append('BACK;'); break
            if op == 0x40: flush(); out.append('RETURN;'); break
            if op == 0x6C:
                d0, d1 = self.data(arg, None, p), self.data(arg & 0xFF00 | (arg + 1) & 0xFF, None, p)
                if not (d0 and d1): acc[0] -= 1; acc[1] -= CYC[op]      # the interpreter does it
                flush()
                out.append('ad = %s | (uint32_t)%s << 8; LIMIT(ad); GO(ad);' % (d0, d1) if d0 and d1 else 'c->pc = 0x%04Xu; TAIL leave(PASS);' % pc)
                break
            if op in IMPLIED: out.append(IMPLIED[op])
            elif op in LOADS or op in RMW:
                if mode == 'IMM': src = '0x%02Xu' % arg
                elif mode == 'ZP': src = 'ram[0x%02Xu]' % arg
                elif mode in ('ZX', 'ZY'): src = 'ram[(0x%02Xu + %s) & 0xFFu]' % (arg, mode[1].lower())
                elif mode in ('AB', 'AX', 'AY'): src = self.data(arg, None if mode == 'AB' else mode[1].lower(), p)
                else: src = None
                if src is None:             # a register, or a pointer
                    flush()
                    if op in RMW: out.append(self.address(mode, arg, False) + ' m = READ(ad, %du); %s NZ(m); WRITE(ad, m, %du, 0x%04Xu);' % (CYC[op], RMW_C(RMW[op]), CYC[op], nxt))
                    else: out.append('over = 0; ' + self.address(mode, arg, True) + ' m = READ(ad, %du + over); %s' % (CYC[op], 'DO_%s_;' % LOADS[op]))
                else:
                    if op in LOADS and mode in ('AX', 'AY') and arg & 0xFF: out.append('t += (0x%02Xu + %s) >> 8;' % (arg & 0xFF, mode[1].lower()))
                    if op in LOADS: out.append('m = %s; DO_%s_;' % (src, LOADS[op]))
                    elif arg >= 0x8000 or (0x6000 <= arg + 255 and mode != 'ZP' and mode != 'ZX' and arg + 255 >= 0x6000):
                        flush()
                        out.append(self.address(mode, arg, False) + ' m = %s; %s NZ(m); WRITE(ad, m, %du, 0x%04Xu);' % (src, RMW_C(RMW[op]), CYC[op], nxt))
                    else: out.append('m = %s; %s NZ(m); %s = (uint8_t)m;' % (src, RMW_C(RMW[op]), src))
            elif op in STORES:
                v = STORES[op]
                if mode == 'ZP': out.append('ram[0x%02Xu] = (uint8_t)%s;' % (arg, v))
                elif mode in ('ZX', 'ZY'): out.append('ram[(0x%02Xu + %s) & 0xFFu] = (uint8_t)%s;' % (arg, mode[1].lower(), v))
                elif mode in ('AB', 'AX', 'AY') and arg + (0 if mode == 'AB' else 255) < 0x2000:
                    out.append('%s = (uint8_t)%s;' % (self.data(arg, None if mode == 'AB' else mode[1].lower(), p), v))
                else:
                    flush()
                    out.append(self.address(mode, arg, False) + ' WRITE(ad, %s, %du, 0x%04Xu);' % (v, CYC[op], nxt))
            else: raise SystemExit('no text for opcode %02X' % op)
            p += n
            if p in self.heads or p not in self.code:
                flush()
                out.append(self.go(nxt, head))
                break
        return out

    def write(self, path):
        g, heads = self.g, sorted(self.heads)
        ram_code = sorted(p - g.size for p in self.code if p >= g.size)
        lo, hi = (ram_code[0], max(p + LEN[self.code[p + g.size][1]] for p in ram_code)) if ram_code else (0, 0)
        # the stretches of cartridge RAM that the translation relies on
        spans = []
        for p in ram_code:
            n = p + LEN[self.code[p + g.size][1]]
            if spans and p <= spans[-1][1]: spans[-1][1] = max(n, spans[-1][1])
            else: spans.append([p, n])
        with open(path, 'w') as f:
            f.write('/* made by translate.py from a ROM image: not for the repository */\n#define T_PRG 0x%Xu\n#define T_LO 0x%Xu\n#define T_HI 0x%Xu\n' % (g.size, lo, hi))
            f.write('#define T_BLOCKS %du\n#define T_SUM 0x%016Xull\n#define T_MAPPER %d\n' % (len(heads) + 1, checksum(g.prg), g.mapper))
            f.write('static const uint16_t t_spans[][2] = {%s{0, 0}};\n' % ''.join('{%d, %d}, ' % (a, b - a) for a, b in spans))
            f.write('static const uint8_t t_wram[T_HI + 1] = {%s};\n' % ', '.join('[%d] = %d' % (i, g.wram[i]) for a, b in spans for i in range(a, b)) if spans else 'static const uint8_t t_wram[1];\n')
            f.write('static Block *const t_blocks[T_BLOCKS];\n')
            f.write(''.join('static int b%d(ARGS);\n' % self.names[p] for p in heads))
            for p in heads:
                f.write('static int b%d(ARGS) { /* %X:%04X */\n    USES;\n    %s\n}\n' % (self.names[p], p // 0x4000, g.cpu(p), '\n    '.join(self.block(p))))
            f.write('static Block *const t_blocks[T_BLOCKS] = {leave, %s};\n' % ', '.join('b%d' % self.names[p] for p in heads))
            f.write('static const uint16_t t_index[T_PRG + 0x2000u] = {%s};\n' % ', '.join('[%d] = %d' % (p, self.names[p]) for p in heads))
        print('%d instructions in %d blocks, %d of them from cartridge RAM' % (len(self.code), len(heads), len(ram_code)))


def checksum(b):
    h = 1469598103934665603
    for i in range(0, len(b), 8): h = (h ^ int.from_bytes(b[i:i + 8], 'little')) * 1099511628211 & 0xFFFFFFFFFFFFFFFF; h ^= h >> 29
    return h


def RMW_C(name):
    return {'ASL': 'cf = m >> 7; m = m << 1 & 0xFFu;', 'LSR': 'cf = m & 1u; m >>= 1;', 'INC': 'm = (m + 1u) & 0xFFu;', 'DEC': 'm = (m - 1u) & 0xFFu;',
            'ROL': '{ uint32_t in_ = cf; cf = m >> 7; m = (m << 1 | in_) & 0xFFu; }', 'ROR': '{ uint32_t in_ = cf; cf = m & 1u; m = m >> 1 | in_ << 7; }'}[name]


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('rom'); a.add_argument('--cover', action='append', required=True); a.add_argument('--wram'); a.add_argument('--out', required=True)
    a = a.parse_args()
    wram = open(a.wram, 'rb').read()[2048:2048 + 8192] if a.wram else None
    prog = Program(open(a.rom, 'rb').read(), wram)
    seen = set()
    for name in a.cover:
        for line in open(name):
            m = re.match(r'(\w+):([0-9A-F]{4})', line)
            if not m: continue
            bank, addr = m.group(1), int(m.group(2), 16)
            if bank == 'wram':
                if wram: seen.add(prog.size + addr - 0x6000)
            elif bank != 'ram': seen.add(int(bank, 16) * 0x4000 + addr % 0x4000)
    code, heads = find(prog, seen)
    Writer(prog, code, heads).write(a.out)


if __name__ == '__main__': main()
