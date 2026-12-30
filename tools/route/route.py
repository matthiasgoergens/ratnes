#!/usr/bin/env python3
"""Finds the inputs that reach a goal in a game in the fewest frames: docs/route.md.

  route.py search QUESTION [-o OUT.fm2] [--gpu] [--width N] [--frames N] ...

A question is a text file of "name = value" lines:

  rom    = game.nes
  start  = start.fm2             inputs from power-on to where the search begins
  inputs = R+B R+A+B R -         what may be pressed ("-": nothing)
  let x  = word(0x86, 0x6D)      names for later lines; word: low byte, high byte
  score  = x * 4 + s8(ram[0x57]) the larger the better
  goal   = x >= 430              reached?
  dead   = ram[0x0E] == 11       not worth going on?
  niche  = ram[0xCE] // 16       keep some of each (with quota)
  ignore = auto 0x200-0x2FF 0x7E0  memory that doesn't make two states different; auto: all that no
                                 frame reads after an earlier one wrote it, as far as tries show
  lift   = plain                 search with the program alone, without clock, picture and sound,
                                 or, with the name of a C file, with a step of your own
  reduce = safe                  leave out calls that change nothing (safe), or nothing that
                                 score, goal, dead and niche show (bold)
  width = 20000, quota, hold, frames, more, learn: numbers; see docs/route.md

Whatever the search finds is played again from power-on before it is written. The files it makes from the
game are kept in a private folder ($ROUTE_CACHE, else ~/.cache/ratnes-route), because they contain the game."""
import argparse, ast, hashlib, os, re, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lift, translate

BUTTONS = dict(A=1, B=2, SELECT=4, START=8, SEL=4, ST=8, S=4, T=8, UP=16, DOWN=32, LEFT=64, RIGHT=128, U=16, D=32, L=64, R=128)
NUMBERS = dict(width=10000, quota=0, hold=1, frames=1000, more=0, picture=0, seen=256)


class Mistake(Exception): pass


# ---- formulas: Python's grammar, C's 32-bit numbers

class Formula(ast.NodeVisitor):
    """An expression over ram[..], wram[..], word(low, high), s8(..), min, max, abs, bit(value, n), pad and names, as C."""
    OPS = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.BitAnd: '&', ast.BitOr: '|', ast.BitXor: '^', ast.LShift: '<<', ast.RShift: '>>'}
    TESTS = {ast.Eq: '==', ast.NotEq: '!=', ast.Lt: '<', ast.LtE: '<=', ast.Gt: '>', ast.GtE: '>='}

    def __init__(self, names): self.names = names

    def generic_visit(self, node): raise Mistake('a formula cannot have "%s"' % ast.unparse(node) if hasattr(ast, 'unparse') else type(node).__name__)

    def visit_Expression(self, n): return self.visit(n.body)

    def visit_Constant(self, n):
        if isinstance(n.value, bool) or not isinstance(n.value, int) or abs(n.value) > 0x7FFFFFFF: raise Mistake('only whole numbers of 32 bits')
        return '%d' % n.value

    def visit_Name(self, n):
        if n.id == 'pad': return '((i32)pad)'
        if n.id not in self.names: raise Mistake('the name "%s" is not known' % n.id)
        return 'v_%s(s, pad)' % n.id

    def visit_UnaryOp(self, n):
        op = {ast.USub: '-', ast.Not: '!', ast.Invert: '~'}.get(type(n.op))
        if not op: self.generic_visit(n)
        return '(%s%s)' % (op, self.visit(n.operand))

    def visit_BinOp(self, n):
        a, b = self.visit(n.left), self.visit(n.right)
        if isinstance(n.op, (ast.FloorDiv, ast.Div)): return 'over(%s, %s)' % (a, b)
        if isinstance(n.op, ast.Mod): return 'rest(%s, %s)' % (a, b)
        if type(n.op) not in self.OPS: self.generic_visit(n)
        return '(%s %s %s)' % (a, self.OPS[type(n.op)], b)

    def visit_BoolOp(self, n): return '(%s)' % (' && ' if isinstance(n.op, ast.And) else ' || ').join(self.visit(v) for v in n.values)

    def visit_Compare(self, n):
        out, left = [], self.visit(n.left)
        for op, r in zip(n.ops, n.comparators):
            if type(op) not in self.TESTS: self.generic_visit(n)
            right = self.visit(r)
            out.append('(%s %s %s)' % (left, self.TESTS[type(op)], right))
            left = right
        return '(%s)' % ' && '.join(out)

    def visit_IfExp(self, n): return '(%s ? %s : %s)' % (self.visit(n.test), self.visit(n.body), self.visit(n.orelse))

    def visit_Subscript(self, n):
        if not isinstance(n.value, ast.Name) or n.value.id not in ('ram', 'wram'): self.generic_visit(n)
        index = getattr(n.slice, 'value', n.slice) if type(n.slice).__name__ == 'Index' else n.slice
        return '((i32)%s((u32)(%s)))' % ('RAM_AT' if n.value.id == 'ram' else 'WRAM_AT', self.visit(index))

    def visit_Call(self, n):
        if not isinstance(n.func, ast.Name) or n.keywords: self.generic_visit(n)
        f, a = n.func.id, [self.visit(x) for x in n.args]
        if f == 'word' and len(a) == 2: return '((i32)(RAM_AT((u32)(%s)) | RAM_AT((u32)(%s)) << 8))' % tuple(a)
        if f == 's8' and len(a) == 1: return 'signed_byte(%s)' % a[0]
        if f == 'abs' and len(a) == 1: return 'far_from_0(%s)' % a[0]
        if f in ('min', 'max') and len(a) >= 2:
            out = a[0]
            for x in a[1:]: out = '%s_of(%s, %s)' % (f, out, x)
            return out
        if f == 'bit' and len(a) == 2: return '((%s) >> (%s) & 1)' % tuple(a)
        raise Mistake('no function "%s" with %d values' % (f, len(a)))


def formula(text, names):
    try: return Formula(names).visit(ast.parse(text.strip(), mode='eval'))
    except SyntaxError: raise Mistake('cannot read the formula "%s"' % text)


# ---- movies

def one_pad(text):
    v = 0
    if text != '-':
        for k in text.upper().split('+'):
            if k not in BUTTONS: raise Mistake('no button "%s"' % k)
            v |= BUTTONS[k]
    return v


def read_movie(path):
    """[(pad 1, pad 2)] from .fm2, .rnm or a text of two hex numbers a line."""
    out = []
    for line in open(path, encoding='utf-8', errors='replace'):
        line = line.strip()
        if line.startswith('|'):
            f = line.split('|')
            out.append(tuple(sum(1 << (7 - i) for i, c in enumerate(p[:8]) if c not in '. ') for p in (f[2], f[3] if len(f) > 3 else '')))
        elif re.fullmatch(r'[0-9a-fA-F]{1,2} [0-9a-fA-F]{1,2}', line): out.append(tuple(int(x, 16) for x in line.split()))
    if not out: raise Mistake('%s has no inputs' % path)
    return out


def write_pads(path, movie):
    with open(path, 'w') as f: f.write(''.join('%02x %02x\n' % m for m in movie))


def write_fm2(path, movie, rom):
    import base64
    data = open(rom, 'rb').read()
    letters = lambda p: ''.join(c if p >> (7 - i) & 1 else '.' for i, c in enumerate('RLDUTSBA'))
    with open(path, 'w') as f:
        f.write('version 3\nemuVersion 22020\nrerecordCount 0\npalFlag 0\nromFilename %s\nromChecksum base64:%s\nguid 00000000-0000-0000-0000-000000000000\nfourscore 0\nport0 1\nport1 1\nport2 0\n'
                % (os.path.splitext(os.path.basename(rom))[0], base64.b64encode(hashlib.md5(data[16:]).digest()).decode()))
        for i, (a, b) in enumerate(movie): f.write('|%d|%s|%s||\n' % (1 if i == 0 else 0, letters(a), letters(b)))


# ---- questions

class Question:
    def __init__(self, path):
        self.dir, self.lets, self.text = os.path.dirname(os.path.abspath(path)), {}, {}
        self.numbers = dict(NUMBERS)
        self.learn, self.reduce, self.lift, self.carried = [], 'no', 'no', None
        for n, line in enumerate(open(path, encoding='utf-8'), 1):
            line = line.split('#')[0].strip()
            if not line: continue
            m = re.match(r'(?:(let)\s+)?([A-Za-z_]\w*)\s*=\s*(.+)$', line)
            if not m: raise Mistake('%s, line %d: not "name = value"' % (path, n))
            let, name, value = m.groups()
            try:
                if let: self.lets[name] = formula(value, self.lets)
                elif name in NUMBERS: self.numbers[name] = int(value, 0)
                elif name in ('score', 'goal', 'dead', 'niche'): self.text[name] = formula(value, self.lets)
                elif name in ('rom', 'start', 'inputs', 'ignore'): self.text[name] = value
                elif name == 'reduce':
                    if value not in ('safe', 'bold', 'no'): raise Mistake('reduce is safe, bold or no')
                    self.reduce = value
                elif name == 'lift':
                    self.lift = value if value in ('plain', 'no') else self.file(value)
                    if value not in ('plain', 'no') and not os.path.isfile(self.lift): raise Mistake('lift is plain, no or a file, and there is no file %s' % value)
                elif name == 'learn': self.learn = [self.file(v) for v in value.split()]
                else: raise Mistake('"%s" is not something a question can say' % name)
            except (Mistake, ValueError) as e: raise Mistake('%s, line %d: %s' % (path, n, e))
        for need in ('rom', 'start', 'inputs', 'score', 'goal'):
            if need not in self.text: raise Mistake('%s doesn\'t say its %s' % (path, need))
        self.rom, self.start = self.file(self.text['rom']), read_movie(self.file(self.text['start']))
        self.pads = []
        for t in self.text['inputs'].split():
            two = t.split('/')
            p = one_pad(two[0]) | (one_pad(two[1]) << 8 if len(two) > 1 else 0)
            if p not in self.pads: self.pads.append(p)

    def file(self, name): return os.path.join(self.dir, os.path.expanduser(name))

    def mask(self, size, first):
        m = bytearray(b'\xff' * size)
        if self.carried: m = bytearray(255 if self.carried[first + i] else 0 for i in range(size))
        for t in self.text.get('ignore', '').split():
            if t == 'auto': continue
            a, _, b = t.partition('-')
            a, b = int(a, 0), int(b or a, 0)
            if not 0 <= a <= b <= 0x7FFF: raise Mistake('cannot ignore %s' % t)
            for i in range(max(a, first), min(b, first + size - 1) + 1): m[i - first] = 0
        return ', '.join('0x%016Xul' % int.from_bytes(m[i:i + 8], 'little') for i in range(0, size, 8))

    def goal_h(self, wram):
        f = ['/* made by route.py */', '#define SEEK_HOLD %d' % self.numbers['hold'], '#define SEEK_PICTURE %d' % self.numbers['picture'],
             '#define RAM_AT(a) s->ram[(a) & 0x7FFu]', '#define WRAM_AT(a) %s' % ('s->wram[(a) & (RT_WRAM - 1u)]' if wram else '0u'),
             'TABLE u64 SEEK_MASK[256] = {%s};' % self.mask(2048, 0)]
        if wram: f.append('TABLE u64 SEEK_WRAM_MASK[%d] = {%s};' % (wram // 8, self.mask(wram, 0x6000)))
        f += ['FN i32 signed_byte(i32 v) { return (v & 255) >= 128 ? (v & 255) - 256 : v & 255; }',
              'FN i32 far_from_0(i32 v) { return v < 0 ? -v : v; }',
              'FN i32 min_of(i32 a, i32 b) { return a < b ? a : b; }', 'FN i32 max_of(i32 a, i32 b) { return a > b ? a : b; }',
              '/* as Python divides: down */',
              'FN i32 over(i32 a, i32 b) { if (!b) return 0; const i32 q = a / b; return a % b && (a < 0) != (b < 0) ? q - 1 : q; }',
              'FN i32 rest(i32 a, i32 b) { return b ? a - over(a, b) * b : 0; }']
        for name, c in self.lets.items(): f.append('FN i32 v_%s(const RtState *s, u32 pad) { (void)s; (void)pad; return %s; }' % (name, c))
        for name, kind, c in (('score', 'i32', self.text['score']), ('goal', 'u32', self.text['goal']), ('dead', 'u32', self.text.get('dead', '0')), ('niche', 'u32', self.text.get('niche', '0'))):
            f.append('FN %s seek_%s(const RtState *s, u32 pad) { (void)s; (void)pad; return (%s)(%s); }' % (kind, name, kind, c))
        return '\n'.join(f) + '\n'


# ---- building

def cache():
    d = os.environ.get('ROUTE_CACHE') or os.path.expanduser('~/.cache/ratnes-route')
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def digest(*files):
    h = hashlib.sha256()
    for f in files: h.update(open(f, 'rb').read() if os.path.exists(f) else f.encode()); h.update(b'\0')
    return h.hexdigest()[:16]


def inlined(path, dirs, done=None):
    """The text of a kernel file with its includes in place."""
    done = set() if done is None else done
    out = []
    for line in open(path):
        m = re.match(r'\s*#include "([\w.]+)"', line)
        if not m: out.append(line); continue
        name = m.group(1)
        if name in done and name != 'blocks.inc': continue
        done.add(name)
        found = next((os.path.join(d, name) for d in dirs if os.path.exists(os.path.join(d, name))), None)
        if found: out.append(inlined(found, dirs, done)) # own.h is there only if the question has one
    return ''.join(out)


class Build:
    def __init__(self, q, translated=True, trained=True):
        self.q, self.game = q, lift.Game(q.rom)
        self.dir = os.path.join(cache(), self.game.sha[:16])
        os.makedirs(self.dir, exist_ok=True)
        self.cc = os.environ.get('CC') or next((c for c in ('clang', 'cc', 'gcc') if shutil.which(c)), 'cc')
        self.write('spec.h', self.game.spec())
        self.image = os.path.join(self.dir, 'rom.bin')
        with open(self.image, 'wb') as f: f.write(self.game.image())
        self.plain = self.image
        self.sources = [os.path.join(HERE, n) for n in ('machine.h', 'lifted.h', 'layer.h', 'beam.c', 'gpu.h', 'replay.c', 'reduce.c', 'plain.h', 'choose.cl')]
        self.translated, self.whole, self.lifted, self.hand = translated, None, False, None
        auto = 'auto' in q.text.get('ignore', '').split()
        self.own = q.lift if q.lift not in ('plain', 'no') else None
        if self.own and auto: self.find_carried() # what the whole machine carries
        if q.lift != 'no': self.take_plain()
        if auto and not self.own: self.find_carried()
        if q.reduce != 'no':
            if self.own: raise Mistake('reduce is for the whole game and for lift = plain')
            self.leave_out()
            if auto: self.find_carried()
        if translated: self.translate()

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        if not os.path.exists(p) or open(p).read() != text:
            with open(p, 'w') as f: f.write(text)
        return p

    def compile(self, name, source, extra, where=None):
        where = where or self.dir
        flags = ['-O3', '-march=native', '-w', '-I' + where, '-I' + self.dir, '-I' + HERE] + (['-DRT_LIFTED'] if self.translated else []) + (['-DRT_PLAIN'] + (['-DRT_OWN=1'] if self.own else []) if self.lifted else []) + extra
        key = digest(*(self.sources + [os.path.join(self.dir, 'spec.h'), os.path.join(self.dir, 'blocks.inc') if self.translated else 'none', os.path.join(where, 'goal.h'), self.cc, ' '.join(flags)]))
        exe = os.path.join(where, '%s-%s' % (name, key))
        if not os.path.exists(exe):
            r = subprocess.run([self.cc] + flags + ['-o', exe + '.new', os.path.join(HERE, source), '-lm', '-ldl', '-lpthread'], capture_output=True, text=True)
            if r.returncode: raise Mistake('%s failed:\n%s' % (self.cc, r.stderr[:3000]))
            os.replace(exe + '.new', exe)
        return exe

    def translate(self):
        """Which places the game runs, from the start of the question and from the movies to learn from."""
        self.translated = False
        cover = self.compile('cover', 'replay.c', ['-DCOVER'])
        self.translated = True
        seen, size = {}, len(self.game.prg)
        known = os.path.join(self.dir, 'seen')
        key = hashlib.sha256(repr((self.q.start, self.walks(16, 240), self.lifted)).encode() + digest(cover, self.image, *self.q.learn).encode()).hexdigest()
        if not os.path.exists(known) or open(known, 'rb').read(64) != key.encode():
            for f in self.tries(self.dir, '--cover'):
                for at, n in translate.seen_in(f, size).items(): seen[at] = seen.get(at, 0) + n
            import json
            with open(known, 'wb') as f: f.write(key.encode() + json.dumps([[p, a, n] for (p, a), n in sorted(seen.items())]).encode())
        import json
        seen = {(p, a): n for p, a, n in json.loads(open(known, 'rb').read()[64:])}
        t = translate.Translator(self.game, seen)
        t.run()
        tmp = os.path.join(self.dir, 'blocks.new')
        t.write(tmp)
        os.replace(tmp, os.path.join(self.dir, 'blocks.inc'))
        self.image = os.path.join(self.dir, 'lifted.bin')
        with open(self.image, 'wb') as f: f.write(self.game.image() + t.index())
        t = translate.Translator(self.game, seen, 200, once=True)
        t.run()
        self.hot = t.keep(float(os.environ.get('ROUTE_SHARE', '0.95')), int(os.environ.get('ROUTE_LINES', '2000')))
        print('translated for the card: %.1f %% of the instructions in %d lines, %d blocks' % (100 * self.hot[0], self.hot[1], len(t.text)), file=sys.stderr)
        self.card = os.path.join(self.dir, 'card')
        os.makedirs(self.card, exist_ok=True)
        t.write(os.path.join(self.card, 'blocks.inc'))
        with open(os.path.join(self.card, 'lifted.bin'), 'wb') as f: f.write(self.game.image() + t.index())

    def goal(self):
        text = self.q.goal_h(self.game.wram)
        where = os.path.join(self.dir, hashlib.sha256(text.encode()).hexdigest()[:16])
        os.makedirs(where, exist_ok=True)
        with open(os.path.join(where, 'goal.h'), 'w') as f: f.write(text)
        return where

    def take_plain(self):
        """The start for plain.h, and does plain.h see the same memory as the whole machine on random walks?"""
        where, fast, self.translated = self.goal(), self.translated, False
        start, self.hand = os.path.join(where, 'start.pads'), os.path.join(where, 'start.hand')
        write_pads(start, self.q.start)
        if subprocess.run([self.judge(where), self.image, start, start, '--pads', '0', '--hand', self.hand]).returncode: raise Mistake('the start cannot be played')
        size = 2048
        top = open(self.hand, 'rb').read()[2048 + self.game.wram + 5]
        skip = set(range(0x100, 0x101 + top)) # nobody has put anything there: old bytes of the stack
        exact = self.compile('replay', 'replay.c', [], where)
        self.lifted = True
        if self.own:
            # beside the question's goal.h, so that every program of this search finds it
            with open(os.path.join(self.dir, 'own.h'), 'w') as f: f.write('#include "%s"\n' % os.path.basename(self.own))
            shutil.copy(self.own, os.path.join(self.dir, os.path.basename(self.own)))
            self.sources.append(self.own)
            m = bytes.fromhex(''.join(w[2:18] for w in self.q.mask(2048, 0).split(', '))) # each word from its last byte on
            skip |= {i for i in range(size) if not m[i ^ 7]} # only what the search looks at
        plain = self.compile('plain', 'replay.c', [], where)
        ways, a, b = (os.path.join(where, n) for n in ('ways.pads', 'exact.trace', 'plain.trace'))
        frames = same = 0
        wrong, ends = {}, {}
        for w in self.walks(16, 240):
            write_pads(ways, self.q.start + w)
            subprocess.run([exact, self.image, ways, '--trace', a], capture_output=True)
            write_pads(ways, w)
            r = subprocess.run([plain, self.image, ways, '--hand', self.hand, '--trace', b], capture_output=True, text=True)
            x, y = open(a, 'rb').read()[len(self.q.start) * size:], open(b, 'rb').read()
            if 'error' in r.stdout: ends[r.stdout.split(':', 1)[1].strip()] = ends.get(r.stdout.split(':', 1)[1].strip(), 0) + 1
            for i in range(0, min(len(x), len(y)), size):
                frames += 1
                if x[i:i + size] != y[i:i + size]:
                    bad = [k for k in range(size) if x[i + k] != y[i + k] and k not in skip]
                    if bad:
                        for k in bad: wrong[k] = wrong.get(k, 0) + 1
                        break
                same += 1
        for f in (a, b): os.remove(f)
        self.translated = fast
        print('lift: %d of %d frames have the same %s as in the whole machine%s%s' % (same, frames, 'memory (as far as the question looks at it)' if self.own else 'memory',
              ', the first differences at ' + ' '.join('%04X' % k for k in sorted(wrong, key=lambda k: -wrong[k])[:12]) if wrong else '',
              '; ended with ' + ', '.join('%s (%d times)' % e for e in ends.items()) if ends else ''), file=sys.stderr)
        if same * 2 < frames and not self.own: raise Mistake('lift = plain does not fit this game from here')

    def judge(self, where):
        """beam.c on the whole machine, one instruction after another."""
        was, self.translated, self.lifted = (self.translated, self.lifted), False, False
        exe = self.compile('judge', 'beam.c', [], where)
        self.translated, self.lifted = was
        return exe

    def tries(self, folder, extra):
        """Runs replay.c with its counters on random walks and on the movies to learn from: a generator of whatever they write."""
        fast, self.translated = self.translated, False
        tool = self.compile('cover', 'replay.c', ['-DCOVER'])
        self.translated = fast
        begin, pads, out = [] if self.lifted else self.q.start, os.path.join(folder, 'tries.pads'), os.path.join(folder, 'tries.out')
        how = [self.image if self.lifted or not self.whole else self.whole, pads]
        if self.lifted: how += ['--hand', self.hand]
        else: how += ['--from', str(len(self.q.start) - 1)] + (['--then', self.image, '--at', str(len(self.q.start))] if self.whole else [])
        for m in [begin + w for w in self.walks(16, 240)] + [read_movie(m)[len(self.q.start) - len(begin):] for m in self.q.learn]:
            write_pads(pads, m)
            if subprocess.run([tool] + how + [extra, out], capture_output=True).returncode not in (0, 3): raise Mistake('cannot see what the program runs')
            yield out

    def find_carried(self):
        """The memory in which one frame leaves something for a later one. States that only differ elsewhere are the same."""
        all_ = bytearray(0x8000)
        for f in self.tries(self.dir, '--carried'):
            for i, v in enumerate(open(f, 'rb').read()): all_[i] |= v
        self.q.carried = bytes(all_)
        print('auto: %d bytes of memory carry something from frame to frame' % sum(all_[:0x800] + (all_[0x6000:0x6000 + self.game.wram])), file=sys.stderr)

    def leave_out(self):
        """A program for the search without the calls that make no difference to the question. The files of the
        search then come from it; what the search finds is played on the whole program."""
        self.translated, translated = False, self.translated
        where = self.goal()
        size = len(self.game.prg)
        pads = os.path.join(where, 'start.pads')
        write_pads(pads, self.q.start)
        seen = {}
        for f in self.tries(where, '--cover'):
            for at, n in translate.seen_in(f, size).items(): seen[at] = seen.get(at, 0) + n
        calls = {}
        for (p, pc), n in seen.items():
            if self.game.prg[p] == 0x20 and self.game.decode(p): calls[p] = calls.get(p, 0) + n
        order = sorted(calls, key=lambda p: (-calls[p], p))
        # the calls that matter most first: those from the frame's main line, each once a frame
        order.sort(key=lambda p: -self.weight(p, seen))
        tool = self.compile('reduce', 'reduce.c', [], where)
        r = subprocess.run([tool, self.image, self.hand or pads, '32', '240', '1', ','.join('%x' % p for p in self.q.pads), self.q.reduce, str(os.cpu_count() or 4)],
                           input=''.join('%d\n' % p for p in order), capture_output=True, text=True)
        if r.returncode: raise Mistake('the reduction failed: %s' % r.stderr[:300])
        print('reduced: ' + r.stderr.strip(), file=sys.stderr)
        prg = bytearray(self.game.prg)
        for line in r.stdout.split(): prg[int(line):int(line) + 3] = b'\xEA' * 3
        self.game.prg = bytes(prg)
        self.dir, image = os.path.join(where, 'reduced-%s%s' % (self.q.reduce, '-plain' if self.lifted else '')), open(self.image, 'rb').read()
        os.makedirs(self.dir, exist_ok=True)
        self.write('spec.h', self.game.spec())
        self.image = os.path.join(self.dir, 'rom.bin')
        with open(self.image, 'wb') as f: f.write(self.game.image())
        self.whole = os.path.join(self.dir, 'whole.bin') # with room for the numbers of blocks, and none
        with open(self.whole, 'wb') as f: f.write(image + bytes(4 * size))
        self.translated = translated

    def weight(self, p, seen):
        """The instructions in the straight run of code that a call leads to, times how often: a rough order."""
        t = self.game.prg[p + 1] | self.game.prg[p + 2] << 8
        return max((n for (q, pc), n in seen.items() if pc == t), default=0)

    def walks(self, n, frames):
        """Random ways to press the question's inputs, short presses and long ones: always the same."""
        import random
        r, out = random.Random(1), []
        for i in range(n):
            w = []
            while len(w) < frames:
                p = r.choice(self.q.pads)
                w += [(p & 255, p >> 8)] * r.randint(1, 6 if r.random() < 0.5 else 40)
            out.append(w[:frames])
        return out

    def beam(self):
        where = self.goal()
        kernel = os.path.join(where, 'kernel.cl')
        with open(kernel, 'w') as f: f.write(('#define RT_LIFTED\n' if self.translated else '') + ('#define RT_PLAIN 1\n' + ('#define RT_OWN 1\n' if self.own else '') if self.lifted else '') + inlined(os.path.join(HERE, 'layer.cl'), [where] + ([self.card] if self.translated else []) + [self.dir, HERE]))
        self.kernel = kernel
        return self.compile('beam', 'beam.c', [], where)


def search(a):
    q = Question(a.question)
    for k in NUMBERS:
        if getattr(a, k, None) is not None: q.numbers[k] = getattr(a, k)
    b = Build(q, not a.interpret)
    beam = b.beam()
    judge = b.judge(os.path.dirname(beam))
    work = os.path.dirname(beam)
    start, out = os.path.join(work, 'start.pads'), os.path.join(work, 'found.pads')
    write_pads(start, q.start)
    if os.path.exists(out): os.remove(out)
    cmd = [beam, b.image, start, out, '--pads', ','.join('%x' % p for p in q.pads)]
    for k in ('width', 'quota', 'frames', 'more', 'seen'): cmd += ['--' + k, str(q.numbers[k])]
    if a.threads: cmd += ['--threads', str(a.threads)]
    if a.every is not None: cmd += ['--every', str(a.every)]
    if a.gpu: cmd.append('--gpu')
    if b.whole: cmd += ['--whole', b.whole]
    if b.hand: cmd += ['--hand', b.hand]
    r = subprocess.run(cmd, env=dict(os.environ, ROUTE_KERNEL=b.kernel, **({'ROUTE_CARD_ROM': os.path.join(b.card, 'lifted.bin')} if b.translated else {})))
    if r.returncode or not os.path.exists(out): return r.returncode or 1
    # what was found counts only if the whole game, instruction by instruction, agrees
    r = subprocess.run([judge, b.plain, start, out, '--pads', '0', '--check'])
    if r.returncode: raise Mistake('the found inputs do not reach the goal in the whole game: leave out lift or reduce')
    movie = read_movie(out)
    path = a.out or os.path.splitext(a.question)[0] + '.fm2'
    write_fm2(path, movie, q.rom)
    print('%s: %d frames, checked on the whole game' % (path, len(movie)))
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='what', required=True)
    s = sub.add_parser('search')
    s.add_argument('question')
    s.add_argument('-o', '--out')
    s.add_argument('--gpu', action='store_true')
    s.add_argument('--interpret', action='store_true', help='do not translate the game first')
    s.add_argument('--threads', type=int)
    s.add_argument('--every', type=int)
    for k in NUMBERS: s.add_argument('--' + k, type=int)
    a = p.parse_args()
    try: return dict(search=search)[a.what](a)
    except (Mistake, lift.Refused) as e: print('route: %s' % e, file=sys.stderr); return 2


if __name__ == '__main__': sys.exit(main())
