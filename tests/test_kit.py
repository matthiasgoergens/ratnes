"""tools/kit against the emulator: the opcode table, the image reader, the boards and the movies."""
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [p for p in (ROOT, HERE) if p not in sys.path]
from cart_helpers import BoardCase, info_cmd, nes2, parse_info  # noqa: E402
from harness import ines, need, need_c, ratnes  # noqa: E402
from test_known_games import image as known_game  # noqa: E402
from tools.kit import boards, cpu, game, image, pads  # noqa: E402


def decode_table(name):
    """A table of crates/cpu/src/decode.rt, as the names in it."""
    with open(os.path.join(ROOT, "crates/cpu/src/decode.rt")) as f:
        body = re.search(r"pub const %s: \[u8; 256\] = \[(.*?)\];" % name, f.read(), re.S).group(1)
    return re.findall(r"\w+", re.sub("//.*", "", body))


MODES = {"IMM": "imm", "REL": "rel", "JMA": "abs", "JMI": "ind", "JSR": "abs"}
AREAS = {"ZP": "zp", "ZX": "zpx", "ZY": "zpy", "AB": "abs", "AX": "abx", "AY": "aby", "IX": "izx", "IY": "izy"}


class Cpu(unittest.TestCase):
    def test_grid_is_the_emulators(self):
        modes, official, ops = (decode_table(n) for n in ("ADDR_MODE", "OFFICIAL_MODE", "OPCODE_OP"))
        self.assertEqual([len(t) for t in (modes, official, ops)], [256] * 3)
        for op, mode, known, name in zip(cpu.OPS, modes, official, ops):
            with self.subTest(op=op):
                self.assertEqual("OP_" + op.name, name)
                if mode[:2] in AREAS and len(mode) == 3:
                    self.assertEqual((op.mode, op.access), (AREAS[mode[:2]], mode[2].lower()))
                else:
                    self.assertEqual(op.mode if op.mode != "acc" else "imp", MODES.get(mode, "imp"))
                    self.assertEqual(op.access, "")
                self.assertEqual(op.official, known != "JAM")

    def test_times_are_the_chips(self):
        """The recorded bus traces of each opcode last as long as the table says."""
        for op in cpu.OPS:
            if op.name == "JAM":
                continue
            with open(need(self, "65x02", "nes6502", "v1", "%02x.json" % op.code)) as f:
                rows = json.JSONDecoder().decode(f.read())[:60]
            for row in rows:
                was, ram = row["initial"], dict(row["initial"]["ram"])
                pc = was["pc"]
                rest = bytes(ram.get(pc + i & 0xFFFF, 0) for i in range(1, op.length))
                at, more, wrote = cpu.operand(op, pc, rest), 0, 0
                if op.mode == "rel":
                    flag, want = cpu.BRANCHES[op.name]
                    if was["p"] >> "czidb-vn".index(flag) & 1 == want:
                        more = 1 + (at >> 8 != (pc + 2 & 0xFFFF) >> 8)
                elif op.cross:
                    if op.mode == "izy":
                        at = ram[at] | ram[at + 1 & 0xFF] << 8
                    more = (at & 0xFF) + was["x" if op.mode == "abx" else "y"] > 0xFF
                while row["cycles"][-1 - wrote][2] == "write":
                    wrote += 1
                self.assertEqual(len(row["cycles"]), op.cycles + more, (op, row["name"]))
                if op.name not in ("JSR", "BRK"):
                    self.assertEqual(wrote, op.tail, (op, row["name"]))

    def test_the_header_is_current(self):
        with open(os.path.join(ROOT, "tools/kit/cpu6502.h")) as f:
            self.assertEqual(f.read(), cpu.header(), "run python3 -m tools.kit header")
        with open(os.path.join(ROOT, "tools/kit/known.h")) as f:
            self.assertEqual(f.read(), image.known_header(), "run python3 -m tools.kit header")

    def test_operands(self):
        self.assertEqual(cpu.operand(cpu.OPS[0xD0], 0x8000, b"\xfd"), 0x7FFF)
        self.assertEqual(cpu.operand(cpu.OPS[0x6C], 0x8000, b"\x34\x12"), 0x1234)
        self.assertEqual(cpu.text("LDA", "izy", 0x12), "LDA ($12),Y")
        self.assertEqual(cpu.text("ASL", "acc"), "ASL A")


def old_headers():
    """Images whose old header stands for another one (src/image.rt), and some that look like it: (what, image)."""
    for crc, row in list(image.known().items())[::9]:
        yield "checksum", known_game(crc, 1 + crc % 2, crc >> 1 & 1, row[0] >> 4 | row[1] & 0xF0, crc >> 2 & 3)
        yield "other", known_game(crc ^ 1, 1, 1, row[0] >> 4 | row[1] & 0xF0, 0)
    for mapper in (70, 78, 66):
        for flags, chars, region, text in ((8, 2, 0, 0), (9, 2, 1, 0), (10, 0, 0, 0), (11, 0, 1, 0), (8, 2, 0, 1), (1, 2, 0, 0)):
            data = bytearray(ines(bytes(0x8000), bytes(chars * 0x2000), mapper, flags))
            data[9], data[13] = region, text
            yield "flag", bytes(data)
    for flags, chars in ((0, 1), (1, 0), (2, 1), (4, 1)):
        small = bytearray(ines(bytes(0x4000), bytes(chars * 0x2000), 0, flags))
        small[4] = 0
        yield "small", bytes(small[:16] + small[16 + 0x2000:])
        yield "small", bytes(small)


class Images(BoardCase):
    def test_old_headers_against_ratnes_info(self):
        seen = {}
        for what, data in old_headers():
            path = self.rom(data)
            done = info_cmd(path)
            try:
                im = image.read(path)
            except image.ImageError:
                self.assertNotEqual(done.returncode, 0)
                continue
            if done.returncode:
                continue
            said = dict(parse_info(done.stdout))
            seen[what, im.named_by] = seen.get((what, im.named_by), 0) + 1
            self.assertEqual(said.get("named_by", ""), im.named_by)
            for key, value in (("format", "nes2" if im.nes2 else "ines"), ("mapper", im.mapper), ("submapper", im.submapper),
                               ("prg_rom", len(im.prg)), ("chr_rom", len(im.chr)), ("prg_ram", im.prg_ram), ("prg_nvram", im.prg_nvram),
                               ("chr_ram", im.chr_ram), ("chr_nvram", im.chr_nvram), ("region", im.region),
                               ("mirroring", im.mirroring.replace("four", "four-screen"))):
                self.assertEqual(said[key], str(value), (key, what, said))
        for case in (("checksum", "checksum"), ("other", ""), ("flag", "flag"), ("flag", ""), ("small", "")):
            self.assertGreater(seen.get(case, 0), 2, (case, seen))

    def test_against_ratnes_info(self):
        rng, seen = random.Random(1), 0
        for _ in range(120):
            banks, chars = rng.choice((1, 2, 4)), rng.choice((0, 1, 2))
            mapper = rng.choice((0, 1, 2, 3, 4, 7, 66, 71))
            if rng.random() < 0.5:
                data = nes2(bytes(banks * 0x4000), bytes(chars * 0x2000), mapper, rng.randrange(3), rng.randrange(2),
                            rng.random() < 0.5, bytes(512) if rng.random() < 0.3 else None, rng.choice((0, 7, 8, 15)), rng.randrange(9),
                            rng.randrange(9), 0, rng.choice((0, 1, 2, 3)))
            else:
                data = bytearray(ines(bytes(banks * 0x4000), bytes(chars * 0x2000), mapper, rng.randrange(4)))
                data[8], data[9] = rng.choice((0, 0, 1, 2)), rng.choice((0, 0, 1))
                if rng.random() < 0.2:
                    data[12:16] = b"text"
            path = self.rom(bytes(data))
            done = info_cmd(path)
            try:
                im = image.read(path)
            except image.ImageError:
                self.assertNotEqual(done.returncode, 0)
                continue
            if done.returncode:     # a board that doesn't take this image
                continue
            seen += 1
            said = dict(parse_info(done.stdout))
            for key, value in (("mapper", im.mapper), ("submapper", im.submapper), ("prg_rom", len(im.prg)), ("chr_rom", len(im.chr)),
                               ("prg_ram", im.prg_ram), ("prg_nvram", im.prg_nvram), ("chr_ram", im.chr_ram), ("region", im.region)):
                self.assertEqual(said[key], str(value), (key, said))
        self.assertGreater(seen, 60)

    def test_the_c_reader_agrees(self):
        need_c()
        tool, main = os.path.join(self.dir.name, "headers"), os.path.join(self.dir.name, "headers.c")
        with open(main, "w") as f:
            f.write("""#include "ines.h"
                int main(int argc, char **argv) {
                    static uint8_t d[24]; KitImage o;
                    for (int i = 1; argc > 1 ? i < argc : fread(d, 1, 24, stdin) == 24; i++) {
                        uint64_t size; memcpy(&size, d + 16, 8);
                        const char *why;
                        if (argc > 1) free(kit_load(argv[i], &o, &why)); else why = kit_header(d, size, &o);
                        if (why) { puts("no"); continue; }
                        printf("%u %u %llu %llu %u %u %u %u %u %u %u %u\\n", o.mapper, o.submapper, (unsigned long long)o.prg_len,
                               (unsigned long long)o.chr_len, o.prg_ram, o.prg_nvram, o.chr_ram, o.chr_nvram, o.wires, o.battery, o.nes2, o.region);
                    }
                    return 0;
                }""")
        subprocess.run([os.environ.get("CC", "cc"), "-Wall", "-Wextra", "-Werror", "-I", os.path.join(ROOT, "tools/kit"), "-o", tool, main], check=True)
        rng, given, want = random.Random(5), b"", []
        for _ in range(5000):
            head = bytearray(b"NES\x1a" + bytes(rng.choice((0, 1, 2, rng.randrange(256))) for _ in range(12)))
            head[7] = head[7] & 0xF3 | rng.choice((0, 8, 8, 4))
            head[4], head[5], head[9] = rng.randrange(5), rng.randrange(5), rng.choice((0, 0, 0, 1, 15, 0xF0))
            if rng.random() < 0.5:
                head[12:16] = bytes(4)
            if rng.random() < 0.2:      # mappers 70 and 78 with bit 3, and 8 KiB of PRG ROM
                head[6], head[7] = rng.choice((0x68, 0x6A, 0xE8, 0xE9)), 0x40
            elif rng.random() < 0.2:
                head[4], head[6], head[7:16] = 0, head[6] & 0xF3, bytes(9)
            size = rng.choice((16, 40, 0x2010, 0x4010, 0x6010, 0xC210, 0x20000, 0x500000))
            given += bytes(head) + size.to_bytes(8, "little")
            want.append(self.fields(bytes(head) + bytes(size - 16)))
        got = subprocess.run([tool], input=given, stdout=subprocess.PIPE, check=True).stdout.decode().split("\n")[:-1]
        self.assertEqual(got, want)
        self.assertGreater(sum(w != "no" for w in want), 1000)
        paths, want = [], []
        for i, (_, data) in enumerate(old_headers()):
            paths.append(os.path.join(self.dir.name, "%d.nes" % i))
            with open(paths[-1], "wb") as f:
                f.write(data)
            want.append(self.fields(data))
        got = subprocess.run([tool] + paths, stdout=subprocess.PIPE, check=True).stdout.decode().split("\n")[:-1]
        self.assertEqual(got, want)

    @staticmethod
    def fields(data):
        try:
            im = image.parse(data)
        except image.ImageError:
            return "no"
        return " ".join(str(int(v)) for v in (
            im.mapper, im.submapper, len(im.prg), len(im.chr), im.prg_ram, im.prg_nvram, im.chr_ram, im.chr_nvram,
            ("horizontal", "vertical", "four").index(im.mirroring), im.battery, im.nes2, {"ntsc": 0, "pal": 1, "dendy": 3}[im.region]))

    def test_refusals(self):
        for data in (b"", b"NES\x1a" + bytes(12), b"XES\x1a\x01" + bytes(20000), ines(bytes(0x4000))[:-1]):
            self.assertRaises(image.ImageError, image.parse, data)


def cases():
    """(mapper, submapper, PRG KiB, CHR KiB) for every board in the kit, with and without its submappers."""
    yield from ((0, 0, 8, 8), (0, 0, 16, 8), (1, 0, 128, 8), (1, 0, 256, 0), (1, 0, 512, 0), (1, 5, 32, 8), (1, 8, 128, 8), (2, 1, 256, 0),
                (2, 2, 128, 0), (4, 0, 512, 128), (4, 1, 128, 128), (4, 3, 128, 128), (5, 0, 512, 128), (5, 0, 1024, 128), (7, 1, 256, 0),
                (7, 2, 128, 0), (34, 0, 128, 0), (34, 0, 64, 64))
    for mapper, row in boards.ROWS.items():
        for sub in sorted(row, key=lambda s: s or 0) if isinstance(row, dict) else (None,):
            if isinstance(row, dict) and row[sub] is None:
                continue
            fixed = (row[sub] if isinstance(row, dict) else row) is boards.FIXED
            if not fixed and mapper not in (64, 158):       # the RAMBO-1 always has bank 31 at the end
                yield mapper, sub or (2 if mapper == 34 else 0), 512, 0
            yield mapper, sub or (2 if mapper == 34 else 0), 32 if fixed else 128, 0 if mapper in (2, 7, 13, 34, 71, 94, 180, 232) else 128 if mapper in (4, 64, 119) else 32


def made(mapper, submapper, prg, chars, rng):
    data = nes2(rng.getrandbits(8192 * prg).to_bytes(prg * 1024, "little"), bytes(chars * 1024), mapper, submapper,
                chr_ram_shift=0 if chars else 7, prg_exp=(13, 0) if prg == 8 else None)
    return data, boards.board(image.parse(data))


def aimed(b, rng):
    """An address where something may answer to a write."""
    ports = [r[:2] for r in getattr(b, "rules", ())] or [(0x8001, at) for at in (0x8000, 0x8001, 0xA000, 0xC000, 0xE000)]
    mask, at = rng.choice(ports)
    addr = rng.choice((at, at | rng.randrange(0x10000) & ~mask, at ^ 1 << rng.randrange(13), rng.randrange(0x4100, 0x10000)))
    return addr if addr >= 0x4100 else 0x8000 | addr


class Boards(BoardCase):
    def test_every_board_is_tried(self):
        self.assertEqual({c[0] for c in cases()}, boards.KNOWN)

    def test_random_writes_against_the_cartridge(self):
        rng, moved = random.Random(2), set()
        for case in cases():
            data, b = made(*case, rng)
            state, cmds, want = b.start, [], []
            for step in range(400):
                for addr in (0x8000 + rng.randrange(0x2000) + 0x2000 * w for w in range(4)):
                    byte = b.byte(state, addr)
                    if byte is not None or case[0] != 5:        # the MMC5 can have RAM there, and only it
                        cmds.append("r %04X" % addr)
                        want.append("%02X" % byte)
                addr, value = aimed(b, rng), rng.choice((rng.randrange(256), rng.randrange(8), rng.randrange(16), rng.randrange(128)))
                cmds += ["w %04X %02X" % (addr, value), "clk 2"]
                new = b.write(state, addr, value)
                self.assertTrue(new == state or b.hears(addr), (case, hex(addr)))
                moved |= {case} if [b.bank(new, a) for a in (0x8000, 0xA000, 0xC000, 0xE000)] != [b.bank(state, a) for a in (0x8000, 0xA000, 0xC000, 0xE000)] else set()
                state = new
            with self.subTest(case=case):
                self.assertEqual(self.run_cmds(data, cmds), want)
        self.assertEqual({c for c in cases() if c not in moved}, {c for c in cases() if not boards.board(image.parse(made(*c, rng)[0])).start})

    def test_what_is_different_is_refused(self):
        for mapper, submapper in ((1, 7), (4, 5), (68, 1), (28, 0), (155, 0)):
            self.assertRaises(boards.Unsupported, made, mapper, submapper, 128, 32, random.Random(1))
        self.assertRaises(boards.Unsupported, made, 7, 0, 16, 0, random.Random(1))

    def test_the_power_on_states_cover_the_first(self):
        """One of `powers` agrees with `start`, and each knows its reset vector."""
        for case in cases():
            b = made(*case, random.Random(1))[1]
            powers = b.powers()
            self.assertTrue(all(b.byte(s, 0xFFFC) is not None for s in powers), case)
            self.assertTrue(any(all(x is None or x == y for x, y in zip(s, b.start)) for s in powers), (case, b.start, powers[:4]))

    def test_unknown_registers_cover_the_known_ones(self):
        """A board that knows less never names a wrong byte: it says None."""
        rng = random.Random(3)
        for case in cases():
            b = made(*case, rng)[1]
            for _ in range(60):
                known, vague = b.start, tuple(None if rng.random() < 0.5 else r for r in b.start)
                for _ in range(12):
                    addr, value = aimed(b, rng), rng.choice((rng.randrange(256), rng.randrange(8), rng.randrange(16)))
                    known = b.write(known, addr, value)
                    vague = b.write(vague, addr, None if rng.random() < 0.2 else value)
                    for at in (0x8000, 0xA000, 0xC000, 0xE000):
                        self.assertIn(b.offset(vague, at), (None, b.offset(known, at)), (case, known, vague))

    def test_names(self):
        for case in cases():
            b = made(*case, random.Random(1))[1]
            for at in range(0, b.size, 0x1FFF):
                self.assertEqual(b.parse(b.name(at)), at)
            if any(at + b.unit == 0x10000 for _, at in b.standing):
                self.assertTrue(b.name(max(n for n, _ in b.standing) * b.unit + b.unit - 1).endswith(("FFFF", "BFFF")), case)
        self.assertEqual([made(m, 0, k, 8, random.Random(1))[1].name(k * 1024 - 1) for m, k in ((0, 8), (0, 16), (0, 32), (1, 128), (2, 128), (4, 128), (7, 128), (180, 128), (97, 128))],
                         ["00:FFFF", "00:FFFF", "01:FFFF", "07:FFFF", "07:FFFF", "0F:FFFF", "03:FFFF", "07:FFFF", "07:BFFF"])


class Pads(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def path(self, name):
        return os.path.join(self.dir.name, name)

    def movie(self, seed, resets=False):
        rng = random.Random(seed)
        return pads.Movie([(rng.randrange(256), rng.randrange(256)) for _ in range(50)], {7: "r", 20: "p"} if resets else {})

    def test_every_form_gives_back_what_it_took(self):
        for form in pads.WRITE:
            movie = self.movie(1, form in (".rnm", ".fm2"))
            if form == ".raw1":
                movie = movie._replace(pads=[(a, 0) for a, _ in movie.pads])
            pads.write(self.path("a" + form), movie)
            back = pads.read(self.path("a" + form))
            self.assertEqual((back.pads, back.flags), (movie.pads, movie.flags), form)

    def test_what_a_form_cannot_say_is_refused(self):
        for form in (".pads", ".raw1", ".raw2"):
            self.assertRaises(pads.PadError, pads.write, self.path("a" + form), pads.Movie([(1, 0)], {0: "r"}))
        timed = pads.Movie([(1, 0)], {}, {}, ((100, "", 1, 0),))
        for form in (".fm2", ".pad", ".pads", ".raw1", ".raw2"):
            self.assertRaises(pads.PadError, pads.write, self.path("a" + form), timed)
        self.assertRaises(pads.PadError, pads.write, self.path("a.raw1"), [(1, 2)])
        for form, text in ((".rnm", "rnm 1\nport0 zapper\nf . - ........\n"), (".rnm", "rnm 1\nmicrophone 1\n"), (".fm2", "version 3\nport0 2\n"),
                           (".fm2", "version 3\nfourscore 1\n"), (".fm2", "version 3\nport2 3\n"),
                           (".fm2", "version 3\nsavestate 00\n"), (".fm2", "version 3\nFDS 1\n"), (".fm2", "version 3\nRAMInitOption 1\n")):
            with open(self.path("a" + form), "w") as f:
                f.write(text)
            self.assertRaises(pads.PadError, pads.read, self.path("a" + form))

    def test_ratnes_converts_the_same(self):
        movie = self.movie(2, True)
        pads.write(self.path("a.rnm"), movie)
        pads.write(self.path("a.fm2"), movie)
        for have, want in (("a.rnm", "b.fm2"), ("a.fm2", "b.rnm")):
            done = ratnes("movie", "convert", self.path(have), self.path(want))
            self.assertEqual(done.returncode, 0, done.stderr)
            back = pads.read(self.path(want))
            self.assertEqual((back.pads, back.flags), (movie.pads, movie.flags))


PROFILE = {"title": "Made up", "movie": "a.rnm", "frame": 12, "bytes": {"x": "0086+0071", "mode": "0012"},
           "goals": {"far": ["ge:x:0B40", "eq:mode:05"]}, "avoid": ["eq:mode:0B"], "same": ["mode", "x"], "buttons": "-,R"}


class Game(unittest.TestCase):
    def test_conditions(self):
        g = game.Game(PROFILE, "/there")
        ram = bytearray(0x800)
        ram[0x86], ram[0x71], ram[0x12] = 0x0B, 0x3F, 5
        self.assertEqual(g.value("x", ram), 0x0B3F)
        self.assertFalse(g.done("far", ram))
        ram[0x71] = 0x40
        self.assertTrue(g.done("far", ram))
        self.assertEqual(g.key(ram), b"\x05\x0b\x40")
        ram[0x12] = 11
        self.assertFalse(g.done("far", ram))
        self.assertEqual(g.search("far"), ["--start-movie", "/there/a.rnm", "--start-frames", "12", "--buttons", "-,R",
                                           "--goal", "ge:0086+0071:0B40", "--goal", "eq:0012:05", "--avoid", "eq:0012:0B"])

    def test_refusals(self):
        for change in ({"gaols": {}}, {"goals": {"far": ["ge:y:1"]}}, {"goals": {"far": ["eq:mode:100"]}}, {"goals": {"far": []}},
                       {"bytes": {"x": "0800"}, "goals": {}}, {"avoid": ["gt:mode:1"]}):
            self.assertRaises(game.GameError, game.Game, {**PROFILE, **change})


if __name__ == "__main__":
    unittest.main()
