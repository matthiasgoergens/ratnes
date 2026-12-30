"""The lift of tools/kit: its Python reference against recorded bus traces of the chip, the C engine against the
reference on random programs, and both against single runs that their sets must cover."""
import json
import os
import random
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [p for p in (ROOT, HERE) if p not in sys.path]
from harness import ines, need, need_c  # noqa: E402
from tools.kit import cpu, explore, image, lift, sets  # noqa: E402
from tools.kit.lift import ANY, BOTH, BYTE, NO, YES, Machine, Program, Rejected, Unknown, mark  # noqa: E402

OFFICIAL = [o for o in cpu.OPS if o.official]


class Open(Machine):
    """A machine whose ports take everything and give back anything."""
    noted = ()
    mute = lift.mute_ports((0x2001, 0x2006), (0x2003, 0x2006))

    def io_read(self, addr):
        if 0x2000 <= addr < 0x4000 and addr & 7 in (1, 6):
            return ANY
        self.noted += (("r", addr, self.at, self.lo, self.hi),)
        return ANY

    def io_write(self, addr, value):
        if 0x2000 <= addr < 0x4000 and addr & 7 in (3, 6):
            return
        self.noted += (("w", addr, value, self.at, self.lo, self.hi),)

    def unmasked(self):
        pass


class Flat(Open):
    """One where all 64 KiB are RAM, as in the traces."""

    def cell(self, addr):
        return addr

    def read(self, addr):
        return self.bytes.get(addr, BYTE[0])

    def store(self, addr, value):
        self.bytes[addr] = value

    def push(self, value):
        self.bytes[0x100 + self.sp] = value
        self.sp = self.sp - 1 & 0xFF

    def pull(self):
        self.sp = self.sp + 1 & 0xFF
        return self.bytes[0x100 + self.sp]

    def kept(self, at, value):
        return False

    @staticmethod
    def harmless(addr):
        return True


def program(code, at=0x8000, **more):
    """An NROM program that starts at the given bytes."""
    prg = bytearray(b"\xEA" * 0x8000)
    prg[at - 0x8000:at - 0x8000 + len(code)] = code
    prg[0x7FFA:] = bytes((at & 255, at >> 8)) * 3
    return Program(image.parse(ines(bytes(prg), bytes(0x2000), 0)))


def anyset(rng):
    k = rng.random()
    if k < 0.45:
        return BYTE[rng.randrange(256)]
    if k < 0.55:
        return ANY
    return sets.setof(rng.randrange(256) for _ in range(rng.choice((2, 2, 3, 5, 20))))


def randomcode(rng, n):
    """Instructions that mostly stay in RAM, with branches forward."""
    out = bytearray()
    while len(out) < n:
        if rng.random() < 0.15:
            out += idioms(rng)
            continue
        o = rng.choice(OFFICIAL)
        if o.name in ("BRK", "RTI", "JMP", "JSR", "RTS", "TXS") and rng.random() < 0.9:
            continue
        out.append(o.code)
        if o.mode == "rel":
            out.append(rng.randrange(0, 12))
        elif o.length == 2:
            out.append(rng.randrange(256) if o.mode == "imm" else rng.randrange(0x20))
        elif o.length == 3:
            addr = rng.choice((rng.randrange(0x800), rng.randrange(0x20), rng.randrange(0x8000, 0x10000), 0x2000 + rng.randrange(8), 0x2000 + rng.randrange(8),
                               0x7F0 + rng.randrange(16)))
            out += bytes((addr & 255, addr >> 8))
    return bytes(out)


def idioms(rng):
    """A few of the ways in which programs look at a byte and branch."""
    zp, k = rng.randrange(0x20), rng.randrange(256)
    look = rng.choice(([0xA5, zp], [0xA6, zp], [0xA4, zp], [0xC6, zp], [0xE6, zp], [0xA5, zp, 0xAA], [0x86, zp], [0x85, zp], [0x46, zp], []))
    test = rng.choice(([0xC9, k], [0xE0, k], [0xC0, k], [], [0xC5, rng.randrange(0x20)], [0x18], [0x85, rng.randrange(0x20)], [0x48]))
    out = look + test
    for _ in range(rng.choice((1, 1, 2))):
        out += [rng.choice([o.code for o in OFFICIAL if o.mode == "rel"]), rng.randrange(0, 8)]
    return bytes(out)


def randomstate(rng, prog, cls=Open):
    m = cls(prog)
    for i in range(0x20):
        m.ram[i] = anyset(rng) if i % 2 == 0 else BYTE[rng.choice((0, 1, 7, 0x80, 0x90))]
        if rng.random() < 0.7:
            m.ram[i] = BYTE[rng.randrange(8)]
    for _ in range(40):
        m.ram[rng.randrange(0x100, 0x800)] = anyset(rng)
    m.a, m.x, m.y = anyset(rng), anyset(rng), anyset(rng)
    m.n, m.z, m.c, m.v = (rng.choice((NO, YES, BOTH)) for _ in range(4))
    m.d, m.sp = NO, 0xF0
    return m


def member(rng, m):
    """One of the machines that a state stands for."""
    t = m.copy()
    for r in "axy":
        setattr(t, r, 1 << rng.choice(sets.bits(getattr(m, r))))
    for f in "nzcvid":
        k = getattr(m, f)
        setattr(t, f, rng.choice((NO, YES)) if k == BOTH else k)
    for i, k in enumerate(m.ram.ids):
        if k > 255:
            t.ram[i] = 1 << rng.choice(sets.bits(m.ram[i]))
    return t


class Reference(unittest.TestCase):
    def test_against_recorded_traces(self):
        prog = program(b"")
        for o in OFFICIAL:
            if o.name == "BRK":
                continue
            with open(need(self, "65x02", "nes6502", "v1", "%02x.json" % o.code)) as f:
                rows = json.load(f)[:200]
            for row in rows:
                was, then = row["initial"], row["final"]
                m = Flat(prog)
                m.bytes = {a: BYTE[v] for a, v in was["ram"]}
                m.pc, m.sp, m.a, m.x, m.y = was["pc"], was["s"], BYTE[was["a"]], BYTE[was["x"]], BYTE[was["y"]]
                m.set_status(BYTE[was["p"]])
                if m.pc + o.length > 0x10000:
                    continue
                prog.decoded.clear()
                self.assertIsNone(m.step())
                self.assertEqual((m.pc, m.sp, m.a, m.x, m.y), (then["pc"], then["s"], BYTE[then["a"]], BYTE[then["x"]], BYTE[then["y"]]), row["name"])
                self.assertIn(m.status(YES), (BYTE[then["p"] | 0x30],), row["name"])
                self.assertEqual((m.lo, m.hi), (len(row["cycles"]),) * 2, row["name"])
                for a, v in then["ram"]:
                    self.assertEqual(m.bytes.get(a, BYTE[0]), BYTE[v], row["name"])


class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        need_c()
        assert lift.ENGINE is not None

    def outcome(self, m, stops):
        """What happens to a state up to the first fork, stop or refusal."""
        try:
            other = m.run(stops, 60)
        except Rejected as e:
            return str(e), None
        return None, other

    def test_against_the_reference(self):
        rng, ends = random.Random(1), {"fork": 0, "stop": 0, "refused": 0}
        for case in range(3000):
            if case % 50 == 0:
                lift.restart()
            prog = program(randomcode(rng, 60))
            m = randomstate(rng, prog)
            if rng.random() < 0.3:
                m.ceiling = rng.randrange(5, 80)
            stops = mark(rng.randrange(0x8000, 0x8040) for _ in range(3))
            slow = m.copy()
            slow.quick = False
            for turn in range(6):
                (why, one), (said, two) = self.outcome(m, stops), self.outcome(slow, stops)
                self.assertEqual(why, said, case)
                if why:
                    ends["refused"] += 1
                    break
                m.count = 0
                self.assertEqual((m.key(), m.lo, m.hi, m.noted), (slow.key(), slow.lo, slow.hi, slow.noted), case)
                self.assertEqual(one is None, two is None)
                if one is not None:
                    self.assertEqual((one.key(), one.lo, one.hi), (two.key(), two.lo, two.hi))
                ends["stop" if one is None else "fork"] += 1
        self.assertGreater(min(ends.values()), 400, ends)

    def test_the_sets_cover_every_run(self):
        rng, seen = random.Random(2), 0
        for case in range(400):
            if case % 10 == 0:
                lift.restart()
            prog = program(randomcode(rng, 40) + b"\x4C\x40\x80")
            stops = mark(range(0x8028, 0x8060))
            m = randomstate(rng, prog)
            singles = [member(rng, m) for _ in range(8)]
            try:
                ends = list(explore.paths([m.copy()], stops, splits=16, most=2000))
                met = explore.sweep([m], stops, joins=(0x8010, 0x8018, 0x8020), splits=16, most=2000)
            except Rejected:
                continue
            for t in singles:
                t.io_read = lambda addr: BYTE[rng.randrange(256)]
                t.mute, t.harmless = lift.mute_ports((), ()), m.harmless
                try:
                    self.assertIsNone(t.run(stops))
                except Rejected:
                    self.fail("one run stops where the sets went on")
                seen += 1
                self.assertTrue(any(e.covers(t) for e in ends), case)
                self.assertTrue(any(e.covers(t) for e in met), case)
        self.assertGreater(seen, 400)

    def test_guards_and_traps(self):
        class Watch(Open):
            guard = mark((0x12,), 0x2800)
            traps = mark((0x8006,))
            seen = ()

            def store(self, addr, value):
                if addr == 0x12:
                    self.seen += ((self.at, value),)
                super().store(addr, value)

            def instruction(self):
                if self.pc == 0x8006:
                    self.seen += ("here",)
                return super().instruction()
        m = Watch(program(bytes.fromhex("A90385128513E612EAEA")))    # LDA #3, STA $12, STA $13, INC $12
        m.run(mark((0x8009,)))
        self.assertEqual(m.seen, ((0x8002, BYTE[3]), "here", (0x8006, BYTE[4])))
        self.assertEqual((m.lo, m.hi), (15, 15))

    def test_a_register_below_the_rom(self):
        """STA $4100 switches the bank on mapper 79, although that port is mute, and what runs next is in the other one."""
        prg = bytearray(b"\xEA" * 0x10000)
        prg[:9] = bytes.fromhex("A9088D0041A207EAEA")
        prg[0x8000:0x8009] = bytes.fromhex("A9088D0041A209EAEA")
        prg[0x7FFC:0x7FFE] = prg[0xFFFC:0xFFFE] = b"\x00\x80"
        prog = Program(image.parse(ines(bytes(prg), bytes(0x2000), 79)))
        for quick in (True, False):
            m = Machine(prog, (0,))
            m.quick, m.mute = quick, lift.mute_ports((), (0x4020,))
            self.assertIsNone(m.run(mark((0x8007,))))
            self.assertEqual((m.x, m.map), (BYTE[9], (1,)))
            m = Machine(prog, (0,))
            m.quick, m.mute, m.pc = quick, lift.mute_ports((), (0x4020,)), 0x8002
            m.a = ANY
            self.assertRaisesRegex(Rejected, "a bank switch by one of", m.run, mark((0x8007,)))
        saved = Program(image.parse(ines(bytes(prg), bytes(0x2000), 140)))
        self.assertRaisesRegex(Rejected, "registers among", Machine, saved, (0,), True)

    def test_join_and_covers(self):
        rng = random.Random(3)
        prog = program(b"")
        for _ in range(50):
            m = randomstate(rng, prog)
            t = randomstate(rng, prog)
            both = m.copy()
            self.assertEqual(both.join(t), not m.covers(t))
            self.assertTrue(both.covers(m) and both.covers(t))
            self.assertFalse(both.join(t))
            for i in range(0, 0x800, 7):
                self.assertEqual(both.ram[i], m.ram[i] | t.ram[i])


class Explore(unittest.TestCase):
    def setUp(self):
        lift.restart()

    def test_a_jump_through_a_table_is_split(self):
        # LDX $10, LDA $8020,X, STA $00, LDA $8024,X, STA $01, JMP ($0000)
        code = bytearray(bytes.fromhex("A610BD20808500BD248085016C0000").ljust(0x28, b"\xEA"))
        code[0x20:0x28] = bytes((0x30, 0x40, 0x50, 0x60, 0x80, 0x80, 0x80, 0x80))
        m = Open(program(bytes(code)))
        m.ram[0x10] = sets.setof((0, 1, 3))
        stops = mark((0x8030, 0x8040, 0x8050, 0x8060))
        self.assertRaises(Unknown, list, explore.paths([m.copy()], stops))
        self.assertEqual({e.pc for e in explore.paths([m.copy()], stops, splits=4)}, {0x8030, 0x8040, 0x8060})
        self.assertRaises(Unknown, list, explore.paths([m.copy()], stops, splits=2))

    def test_loops(self):
        # LDX #0; then INX, STX $10, CPX #5, BNE back, NOP: five turns
        prog = program(bytes.fromhex("A200E88610E005D0F9EA"))
        head, out = 0x8002, 0x8009
        start = Open(prog)
        start.run(mark((head,)))
        def turn(m):
            for t in explore.paths([m], mark((head, out))):
                yield 1, t
        known, cost = explore.cheapest([(0, start.copy())], turn, 100, lambda m: m.pc == out)
        self.assertEqual(cost, 5)
        self.assertIsNone(explore.cheapest([(0, start.copy())], turn, 5, lambda m: m.pc == out)[1])
        rows = explore.settle([self.fresh(start)], lambda m: [] if m.pc == out else [self.fresh(t) for _, t in turn(m)])
        self.assertEqual({m.pc: m.x for m in rows}, {head: sets.setof(range(5)), out: BYTE[5]})
        self.assertEqual({m.pc: m.ram[0x10] for m in rows}, {head: sets.setof(range(5)), out: BYTE[5]})

    @staticmethod
    def fresh(m):
        m.lo = m.hi = 0
        return m


if __name__ == "__main__":
    unittest.main()
