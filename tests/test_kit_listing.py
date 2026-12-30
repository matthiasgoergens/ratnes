"""tools/kit/listing.py on made-up programs of which every instruction is known, and the command line of the kit."""
import contextlib
import gzip
import io
import json
import os
import random
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [p for p in (ROOT, HERE) if p not in sys.path]
from harness import ines  # noqa: E402
from tools.kit import cpu, image, listing, pads  # noqa: E402
from tools.kit.__main__ import main  # noqa: E402

PLAIN = ["A5 10", "85 11", "E6 12", "BD 00 03", "99 00 04", "29 0F", "0A", "18", "AD 02 20", "91 20", "CA", "C9 07"]
# Routines that go on through the words behind the call: with JMP (), with RTS, and one that has a branch in it.
TAKERS = {"take-jump": "0A A8 68 85 02 68 85 03 C8 B1 02 85 04 C8 B1 02 85 05 6C 04 00",
          "take-rts": "0A A8 68 85 02 68 85 03 B1 02 48 88 B1 02 48 60",
          "take-branch": "0A A8 68 85 02 68 85 03 90 02 E6 03 C8 B1 02 85 04 C8 B1 02 85 05 6C 04 00"}
NONE, ONE = ("RTS", "sure"), ("JMP", "JSR", "branch")
MANY = ("JSR", "push", "push-words", "jump", "jump-words") + tuple(TAKERS)


def word(a):
    return bytes((a & 255, a >> 8 & 255))


class Made:
    """A random tree of routines, each reached from an earlier one in one of the ways that games use."""

    def __init__(self, rng, base, n=30):
        self.base, self.to, self.at = base, [[] for _ in range(n)], [base] * n
        for i in range(1, n):
            self.to[rng.randrange(max(0, i - 4), i)].append(i)
        self.kind = [rng.choice((NONE, ONE, MANY)[min(len(t), 2)]) for t in self.to]
        for i, kind in enumerate(self.kind):    # that one is only followed if a table's first routine is next to it
            if kind == "take-branch" and i + 1 not in self.to[i]:
                self.kind[i] = "take-jump"
        self.fill = [[rng.choice(PLAIN) for _ in range(rng.randrange(1, 5))] for _ in self.to]
        # What stands between the routines can't be an address in ROM, so it ends a table; without it, code that
        # nothing has led to yet could be read as more entries.
        self.junk = [bytes(rng.randrange(0x70) for _ in range(rng.randrange(2, 12))) for _ in self.to]
        self.build()
        self.build()        # now with the right addresses

    def put(self, text):
        """Instructions, as text; they are what the listing has to find."""
        data = bytes.fromhex(text)
        while data:
            n = cpu.OPS[data[0]].length
            self.code.add(self.base + len(self.data))
            self.data, data = self.data + data[:n], data[n:]

    def build(self):
        self.code, self.data, self.words, taker = set(), b"", 0, {}
        for name, text in TAKERS.items():
            if name in self.kind:
                taker[name] = word(self.base + len(self.data)).hex()
                self.put(text)
        for i, kind in enumerate(self.kind):
            self.at[i] = self.base + len(self.data)
            for text in self.fill[i]:
                self.put(text)
            to = [self.at[k] for k in self.to[i]]
            if kind in taker:
                self.put("20" + taker[kind])
                self.table([t - (kind == "take-rts") for t in to], True)
            elif kind[:4] in ("push", "jump"):
                self.jump(to, kind[:4] == "push", kind.endswith("words"))
            elif kind == "sure":                    # LDA #0; BEQ over what looks like a call
                self.put("A9 00 F0 03")
                self.data += b"\x20\x00\x10"
                self.put("60")
            elif kind == "branch":                  # BNE over a jump
                self.put("D0 03 4C" + word(to[0]).hex() + "60")
            elif kind == "JMP":
                self.put("4C" + word(to[0]).hex())
            else:
                self.put("".join("20" + word(t).hex() for t in to) + "60")
            if kind != "take-branch":
                self.data += self.junk[i]

    def jump(self, to, push, words):
        """A table read with an index: as words, or as all low bytes and then all high bytes."""
        here = self.base + len(self.data) + (9 if push else 14 if words else 13)
        low, high = word(here).hex(), word(here + (1 if words else len(to))).hex()
        if push:
            self.put("B9" + high + "48 B9" + low + "48 60")
        elif words:
            self.put("B9" + low + "85 06 C8 B9" + low + "85 07 6C 06 00")
        else:
            self.put("B9" + low + "85 06 B9" + high + "85 07 6C 06 00")
        self.table([t - push for t in to], words)

    def table(self, to, words):
        rows = [word(t & 0xFFFF) for t in to]
        self.data += b"".join(rows) if words else bytes(r[0] for r in rows) + bytes(r[1] for r in rows)
        self.words += 2 * len(to)

    def image(self, mapper=0, banks=2):
        prg = bytearray(0x4000 * banks)
        at = len(prg) - 0x10000 + self.base
        prg[at:at + len(self.data)] = self.data
        prg[-6:] = word(self.at[0]) * 2 + b"\0\0"
        return ines(bytes(prg), b"", mapper)


class Listed(unittest.TestCase):
    def test_all_of_the_code_and_nothing_else(self):
        kinds = set()
        for seed in range(300):
            made = Made(random.Random(seed), 0xC000 if seed & 1 else 0x9000)
            it = listing.Listing(image.parse(made.image(*((2, 8) if seed & 1 else (0, 2)))))
            got = {line.addr for line in it.code.values()}
            wrong = {hex(a) for a in got ^ made.code}
            self.assertEqual(wrong, set(), (seed, made.kind))
            # The routine with a branch in it is only known by what stands behind its calls.
            self.assertEqual(len(it.open), "take-branch" in made.kind, (seed, it.open))
            self.assertEqual(len(it.words), made.words, seed)
            kinds |= set(made.kind)
        self.assertEqual(kinds, set(NONE + ONE + MANY))

    def test_every_byte_is_printed_once(self):
        for seed in range(20):
            data = Made(random.Random(seed), 0xC000).image(2, 4)
            it, at, out = listing.Listing(image.parse(data)), 0, b""
            for row in it.lines():
                body = row.split(";")[0]
                if not body.strip():
                    continue
                self.assertEqual(it.board.parse(body[:7]), at, row)
                part = body[8:].split()
                if part[1:2] == ["times"]:
                    out += bytes.fromhex(part[2]) * int(part[0])
                else:
                    out += bytes.fromhex("".join(part[1:]) if part[0] == ".byte" else body[9:18])
                at = len(out)
            self.assertEqual(out, it.prg)

    def test_places_that_are_left_open(self):
        def listed(code, **more):
            prg = bytearray(0x10000)
            prg[0xC000:0xC000 + len(code)] = code
            prg[-6:] = word(0xC000) * 3
            return listing.Listing(image.parse(ines(bytes(prg), b"", 2)), **more)
        call = bytes.fromhex("20 00 80 60")
        self.assertRegex(str(listed(call).open), "bank that isn't known")
        self.assertRegex(str(listed(bytes.fromhex("6C 00 03")).open), r"through \$0300")
        self.assertRegex(str(listed(b"\x04\x00\x60").open), "unofficial opcode 04")
        self.assertEqual(listed(b"\x04\x00\x60", unofficial=True).open, {})
        self.assertEqual(len(listed(call, entries=[(0x4000, 0x8000)]).code), 3)

    def test_vectors_into_a_switched_bank(self):
        """At reset the banks are those of the power-on; at an NMI they can be any, and the listing says so."""
        prg = bytearray(b"\x60" * 0x10000)
        prg[5:7], prg[-6:] = b"\xE8\x60", word(0x9000) + word(0x8005) + word(0x0200)
        it = listing.Listing(image.parse(ines(bytes(prg), b"", 2)))
        self.assertEqual(sorted(it.code), [5, 6])
        self.assertEqual(it.open, {0xFFFA: "NMI to $9000, in a bank that isn't known here"})

    def test_who_names_a_byte(self):
        prg = bytearray(0x8000)
        code = bytes.fromhex("A5 10 8D 10 08 F6 08 BD 00 02 9D C0 07 B1 0F 91 20 EE 06 20 6C 10 00")
        prg[:len(code)] = code
        prg[-6:] = word(0x8000) * 3
        it = listing.Listing(image.parse(ines(bytes(prg))))
        refs = lambda a: [(r.place, r.access, r.how) for r in it.refs(a)]
        self.assertEqual(refs(0x10), [(0, "r", ""), (2, "w", ""), (13, "r", "pointer"), (20, "r", "pointer"), (5, "m", "index"), (10, "w", "index")])
        self.assertEqual(refs(0x2FF), [(7, "r", "index")])
        self.assertEqual(refs(0x2006), refs(0x3FFE))
        self.assertEqual(refs(0x2006), [(17, "m", "")])
        self.assertEqual(refs(0xB0)[-1], (10, "w", "index"))       # over the end of the RAM and into its mirror
        self.assertEqual(refs(0x300), [])


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        made = Made(random.Random(8), 0x9000)
        self.data, self.start = made.image(), "00:%04X" % made.at[0]
        self.rom = self.path("made.nes", self.data)

    def path(self, name, data=None):
        path = os.path.join(self.dir.name, name)
        if data is not None:
            with open(path, "wb") as f:
                f.write(data if isinstance(data, bytes) else data.encode())
        return path

    def go(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(main(list(args)), code, err.getvalue())
        return out.getvalue() + err.getvalue()

    def test_commands(self):
        self.assertIn("mapper     0", self.go("info", self.rom))
        profile = self.path("p.json", json.dumps({"title": "Made up", "sha256": image.parse(self.data).sha256, "bytes": {"count": "12", "where": "0301+0300"},
                                                  "goals": {"end": ["ge:where:0B40"]}, "places": {self.start: "where it begins"}}))
        self.assertIn("goal  end          ratnes search IMAGE --goal ge:0301+0300:0B40", self.go("game", profile, self.rom))
        self.assertIn("; where it begins <- NMI", self.go("list", self.rom, "--profile", profile))
        rows = [bytearray(0x800) for _ in range(5)]
        for i, ram in enumerate(rows):
            ram[0x301], ram[0x300], ram[0x12] = 0x0B, 0x3E + i, i // 2
        for name, pack in (("t.ram", bytes), ("t.ram.gz", gzip.compress)):
            text = self.go("when", profile, self.path(name, pack(b"".join(rows))), "--show", "count")
            self.assertIn("goal end          first holds in frame 2", text)
            self.assertIn("frame 2       count=01\nframe 4       count=02", text)
        self.assertIn("isn't a trace", self.go("when", profile, self.rom, code=2))
        out = self.path("out.txt")
        self.assertIn("1 places not followed", self.go("list", self.rom, "--out", out))
        self.assertIn("INC $12        changes", self.go("refs", self.rom, "0012", "--profile", profile))
        stores = self.path("s.json", json.dumps({"stores": [{"place": "00:9000", "instruction": "STA ($20),Y", "how": "pointer", "addresses": [["0010", "0018"]]}]}))
        text = self.go("refs", self.rom, "0012", "--stores", stores)
        self.assertIn("STA ($20),Y    writes, pointer", text)
        self.assertNotIn("INC", text)
        cover = self.path("cover.txt", "00:8000 5\nram:0200 7\n")
        self.assertIn("places not followed", self.go("list", self.rom, "--cover", cover))
        self.assertIn("kit: ", self.go("info", self.path("nothing.nes"), code=2))
        self.assertIn("kit: ", self.go("info", profile, code=2))

    def test_pads(self):
        movie = pads.Movie([(1, 0), (0, 0x80), (0, 0)], head={**pads.START, "power-on.dot-offset": "1"})
        a, b, c = self.path("a.rnm"), self.path("b.fm2"), self.path("c.pads")
        pads.write(a, movie)
        self.assertIn("last input in frame 1", self.go("pads", a, "--runs"))
        self.go("pads", a, b)
        back = pads.read(b)
        self.assertEqual((back.pads, back.head["power-on.dot-offset"], back.notes), (movie.pads, "1", ()))
        self.assertIn("doesn't say power-on.dot-offset 1", self.go("pads", b, c))
        self.assertEqual(pads.read(c).pads, movie.pads)


if __name__ == "__main__":
    unittest.main()
