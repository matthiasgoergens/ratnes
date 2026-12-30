"""Round 8: the receipts of books, `liftcheck books` and --receipts.

A run may leave the rows of a file of books unread if it has a receipt for exactly that
file, those goals and that program, and then its answer has to say so. Looked for are a
wrong book that is taken without such a receipt, an answer that hides what it relied on
or names it wrongly, a receipt for a book that a full run refuses, and a run without
--receipts whose answer has changed.

Each attack stands beside a true twin. A receipt that somebody made up for a wrong book
is no attack: it is used here to show that a run would take the book with it, and so that
the refusal without it is due to the receipt.

ROUND8_FUZZ=SECONDS makes RandomTests go on for that long.
"""
import functools
import hashlib
import os
import random
import time
import unittest
from copy import deepcopy

from tests import test_batch as batch
from tests import test_lift_gate as gate
from tests import test_liftcheck as lift
from tests.round7_helpers import exact, launch
from tests.test_lift_book import Row
from tests.test_lift_compact import pack_compact
from tests.test_lift_joint import Contract, pack_joint
from tests.test_lift_v3 import pack_cert_v3, pot_v3
from tests.test_liftcheck import TB_ANY
from tools.liftcheck.pack import pack

GOAL = "0001&FF=01"
SPIN = 0x8100
PLACE, AT_GOAL, NO_RECEIPT = "successor without a row", "contract goal", " is no receipt"
EVERY_BYTE = 6              # the number of the set of all bytes in the books of turns_of


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def spinning(rom):
    """The same game with a jump to itself where nothing ever comes to."""
    data = bytearray(rom)
    data[16 + SPIN - 0x8000:16 + SPIN - 0x8000 + 3] = bytes([0x4C, SPIN & 0xFF, SPIN >> 8])
    return bytes(data)


def with_spin(book, done=0):
    """One more contract, which nobody uses: from SPIN on nothing happens. It is wrong for a
    program that has something else there. With 1 in done it is also wrong for GOAL."""
    book = deepcopy(book)
    book.kinds[gate.DONE] = EVERY_BYTE
    book.sides[0].cells = book.sides[0].cells - {gate.DONE}
    row = Row("spin", SPIN, 0, {gate.DONE: exact(done)}, s=0xF0, vblank=TB_ANY)
    book.sides[0].contracts.append(Contract(row, [], [], [row]))
    return book


@functools.lru_cache(None)
def opening(goals=((1, 1, 0xFF),)):
    """opening() of tests/test_lift_gate.py for any goals."""
    dag, targets = lift.build_pad0_bit_dag(start_targets=[2, 3], no_start_targets=[1, 2])
    rows = [lift.power_on_member(h=5, targets=[1, 2], started=lift.TB_FALSE),
            lift.nmi_entry_member(5, 0, [], started=lift.TB_FALSE, input_root=0, idle_pc=0x8014),
            lift.nmi_entry_member(4, 0, [], input_root=0, idle_pc=0x8014),
            lift.nmi_entry_member(3, 1, [4], idle_pc=0x8014)]
    for r in rows:
        r["ram"][2:2] = gate.CLEAR
    return lift.pack_cert(5, list(goals), [*rows, lift.all_states_member()], wait_for_start=True, all_states_idx=4,
                          require_dmc_silent=True, max_nodes=16384, input_nodes=dag, extra_targets=targets)


def table(goals=((1, 1, 0xFF),)):
    rows = [lift.all_states_member(), gate.member(1, 3), gate.goal_member()]
    return pack_cert_v3(0, list(goals), rows, [pot_v3()] * 3, all_states_idx=0, wait_for_start=True,
                        require_dmc_silent=True, max_nodes=8)


class Case(unittest.TestCase):
    ROM = spinning(batch.gated_game(n=5))
    PLAIN_ROM = batch.gated_game(n=5)

    def setUp(self):
        self.gates = [gate.Gate([gate.start(k)]) for k in (1, 2, 3)]
        self.joints = [gate.section(1, 2), gate.section(2, 3), gate.section(3)]
        for k, b in enumerate(self.joints):
            b.bonds = [(gate.name(k), [0], [gate.name(k + 1) if k < 2 else gate.END])]
        self.books = [pack_compact(b) for b in self.joints]

    def spoiled(self, k=1):
        """Book k without a row that it needs."""
        b = deepcopy(self.joints[k])
        c = b.sides[0].contracts[0]
        del c.rows[c.at(f"load {k + 1}")]
        return pack_compact(b)

    def issue(self, *books, goals=GOAL, rom=None, extra=()):
        files = {f"b{k}": b for k, b in enumerate(books)}
        return launch(["books", "rom", goals, *extra, *files], {"rom": rom or self.ROM, **files})

    def receipts(self, *books, **more):
        """The lines that `liftcheck books` prints, which has to take all of the books."""
        result = self.issue(*books, **more)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout.count("\n"), len(books))
        return result.stdout.splitlines(keepends=True)

    def typed(self, book, goals=GOAL, rom=None):
        """A receipt that somebody made up."""
        rom = rom or self.ROM
        prg = rom[16:16 + 16384 * rom[4]]
        return f"books form=1 sha256={digest(book)} goals={goals} prg_sha256={digest(prg)} right\n"

    def go(self, books, text=None, *, rom=None, extra=(), goals=((1, 1, 0xFF),), first=(), more=None,
           tail=(), front=(), at=0):
        """The run with these books between the gates. text is what the file of receipts has."""
        files = {"rom": rom or self.ROM, "cert": opening(goals), "t": table(goals), "g": gate.pack_gates(self.gates),
                 **{f"b{k}": b for k, b in enumerate(books)}, **(more or {})}
        shown = ",".join(f"{a:04X}&{m:02X}={v:02X}" for a, v, m in goals)
        args = [shown if a == GOAL else a for a in batch.CheckpointTests.args]
        args = [*front, *args, "--via-delay", 2, "--segment", "t", *first, "--remaining", 3]
        if text is not None:
            files["r"] = text if isinstance(text, bytes) else text.encode()
            args += ["--receipts", "r"]
        args += [*extra, "--gates", at, "g", *(a for k in range(len(books)) for a in ("--gate-joint", f"b{k}")), *tail]
        return launch(["rom", "cert", *args], files)

    def plain(self, result):
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertTrue(result.stdout.startswith("segment lower=5 before=5 "), result.stdout)
        self.assertNotIn("receipts", result.stdout)
        return result

    def relies(self, result, plain, lines):
        """The answer of plain, which says that it relied on these receipts, in this order."""
        want = f"if-receipts {plain.stdout[:-1]} receipts={len(lines)} receipts_sha256={digest(''.join(lines))}\n"
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, want, ""))

    def refuses(self, result, *reasons):
        self.assertEqual((result.returncode, result.stdout), (1, ""), "TOOK A WRONG BOOK: " + result.stdout)
        self.assertTrue(result.stderr.startswith("rejected: "), result.stderr)
        for r in reasons:
            self.assertIn(r, result.stderr)


class ElsewhereTests(Case):
    """Receipts that `liftcheck books` really gives, for other goals or another program. In
    the run the same book is wrong."""

    def mixed(self, book):
        return [self.books[0], book, self.books[2]]

    def test_another_program(self):
        book = pack_compact(with_spin(self.joints[1]))
        true = self.receipts(book)
        self.relies(self.go(self.mixed(book), true[0]), self.plain(self.go(self.mixed(book))), true)
        # Without the jump the book is wrong, and the receipt is for the program with it.
        self.refuses(self.issue(book, rom=self.PLAIN_ROM), PLACE, " pc=$8100 ")
        self.refuses(self.go(self.mixed(book), rom=self.PLAIN_ROM), PLACE, " pc=$8100 ")
        self.refuses(self.go(self.mixed(book), true[0], rom=self.PLAIN_ROM), PLACE, " pc=$8100 ")
        self.assertEqual(self.go(self.mixed(book), self.typed(book, rom=self.PLAIN_ROM), rom=self.PLAIN_ROM).returncode, 0)

    def test_other_goals(self):
        good, bad = (pack_compact(with_spin(self.joints[1], done)) for done in (0, 1))
        self.relies(self.go(self.mixed(good), self.receipts(good)[0]), self.plain(self.go(self.mixed(good))),
                    self.receipts(good))
        self.refuses(self.issue(bad), AT_GOAL)
        self.refuses(self.go(self.mixed(bad)), AT_GOAL)
        for goals in ("0001&FF=02", "0001&FF=00,0030&FF=01", "0001&FF=01,0030&FF=01", "0030&FF=01,0001&FF=01",
                      "0001&FE=02", "0002&FF=01"):
            with self.subTest(goals=goals):
                got = self.issue(bad, goals=goals)
                if got.returncode == 0:
                    self.refuses(self.go(self.mixed(bad), got.stdout), AT_GOAL)
                self.refuses(self.go(self.mixed(bad), self.typed(bad, goals)), AT_GOAL)
        self.assertEqual(self.issue(bad, goals="0001&FF=02").returncode, 0)
        self.assertEqual(self.go(self.mixed(bad), self.typed(bad)).returncode, 0)

    def test_goals_that_say_the_same(self):
        """The same goals in another order, twice, or written in another way. `books` writes
        them in one way only, and a run takes a receipt for its own list alone."""
        both = ((1, 1, 0xFF), (0x30, 0, 0xFF))
        there, back = "0001&FF=01,0030&FF=00", "0030&FF=00,0001&FF=01"
        plain = self.plain(self.go(self.books, goals=both))
        for goals, same in ((there, True), ("1&ff=1,30&ff=0", True), (back, False), (f"{there},{GOAL}", False),
                            (GOAL, False)):
            with self.subTest(goals=goals):
                lines = self.receipts(*self.books, goals=goals)
                got = self.go(self.books, "".join(lines), goals=both)
                self.relies(got, plain, lines) if same else self.assertEqual(self.plain(got).stdout, plain.stdout)
        bad = self.mixed(self.spoiled())
        self.assertEqual(self.go(bad, self.typed(bad[1], there), goals=both).returncode, 0)
        for goals in (back, f"{there},{GOAL}", GOAL, "1&FF=01,0030&FF=00", "0001&ff=01,0030&ff=00", there + ",", "," + there):
            self.refuses(self.go(bad, self.typed(bad[1], goals), goals=both), PLACE)

    def test_goals_that_no_certificate_has(self):
        for goals in ("0001&00=00", "0001&01=02", "0801&FF=01", "FFFF&FF=01", "0100&FF=01", "01FF&FF=01", "", ",", GOAL + ",",
                      "0001", "0001&FF", "0001=01", "10001&FF=01", "0001&1FF=01", "0001&FF=101", " " + GOAL):
            with self.subTest(goals=goals):
                self.refuses(self.issue(self.books[0], goals=goals))

    def test_the_rest_of_the_image(self):
        """Another CHR, other mirroring and another header are the same program. A second copy
        of the PRG isn't, and neither is one other byte in it."""
        rom, lines = self.ROM, self.receipts(*self.books)
        chr_data = rom[:5] + b"\1" + rom[6:16 + 16384] + bytes(range(256)) * 32
        turned = rom[:6] + bytes([rom[6] ^ 1]) + rom[7:]
        newer = rom[:7] + bytes([rom[7] & 0xF3 | 8]) + rom[8:]
        for name, image in (("chr", chr_data), ("mirroring", turned), ("nes 2.0", newer)):
            with self.subTest(name=name):
                self.relies(self.go(self.books, "".join(lines), rom=image), self.plain(self.go(self.books, rom=image)), lines)
                self.assertEqual(self.receipts(*self.books, rom=image), lines)
        other = bytearray(rom)
        other[16 + 0x3000] ^= 1
        self.assertEqual(self.plain(self.go(self.books, "".join(lines), rom=bytes(other))).stdout,
                         self.plain(self.go(self.books, rom=bytes(other))).stdout)
        twice = rom[:4] + b"\2" + rom[5:16 + 16384] + rom[16:]
        self.assertNotEqual(self.receipts(*self.books, rom=twice), lines)
        self.refuses(self.go(self.books, "".join(lines), rom=twice), "prg_len")

    def test_a_file_that_was_replaced(self):
        lines, bad = self.receipts(*self.books), self.spoiled()
        self.relies(self.go(self.books, "".join(lines)), self.plain(self.go(self.books)), lines)
        self.refuses(self.go(self.mixed(bad), "".join(lines)), PLACE, "[b1]")
        for changed in (self.books[1] + b"\0", self.books[1][:-1], self.books[0]):
            self.assertNotIn("receipts=3", self.go(self.mixed(changed), "".join(lines)).stdout)


class LineTests(Case):
    """Files of receipts that are nearly right. With the exact line a wrong book is taken."""

    def setUp(self):
        super().setUp()
        self.bad = [self.books[0], self.spoiled(), self.books[2]]
        self.line = self.typed(self.bad[1])
        self.true = self.receipts(*self.books)
        self.answer = self.plain(self.go(self.books))

    def near(self, text):
        """Nothing that is not the exact line counts. The run is refused because of the
        file of receipts, or else because of the book."""
        with self.subTest(text=text[:260]):
            got = self.go(self.bad, text)
            self.refuses(got)
            self.assertRegex(got.stderr, rf"receipts r: line \d+{NO_RECEIPT}|receipts r is cut off|receipts r is empty|{PLACE}.*\[b1\]")

    def test_the_exact_line(self):
        got = self.go(self.bad, self.line)
        self.relies(got, self.answer, [self.line])
        self.refuses(self.go(self.bad), PLACE)

    def test_one_letter(self):
        line = self.line[:-1]
        for i, c in enumerate(line):
            other = {"0": "O", "1": "l"}.get(c, c.swapcase() if c.swapcase() != c else "7" if c != "7" else "8")
            for text in (line[:i] + other + line[i + 1:], line[:i] + line[i + 1:], line[:i] + " " + line[i:],
                         line[:i] + "\0" + line[i:], line[:i] + "\0" + line[i + 1:], line[:i] + "\n" + line[i:]):
                if text != line:
                    self.near(text + "\n")
            self.near(line[:i])
            self.near(line[:i] + "\n")

    def test_lines_that_only_begin_so(self):
        line = self.line[:-1]
        for text in (line + line, line + " " + line, line + " right", f"{line} {'x' * 100} right", line.upper(),
                     line.replace(" ", "\t"), line.replace(" ", "\u00a0"), "\ufeff" + line, "# " + line, line + " # right",
                     "books form=1 sha256= right", "books form=1 sha256=right", line.replace("form=1", "form=01"),
                     line.replace("form=1", "form=10"), line.replace("right", "wrong"), line + "\r", line + "\v", line + "\f",
                     line + "\u2028", "books form=1 sha256=" + "0" * 5_000_000 + " right"):
            if text != line + "\r":         # see test_carriage_returns
                self.near(text + "\n")

    def test_carriage_returns(self):
        # Lines that end in CR LF say the same. The digest is that of the lines with LF.
        text = "".join(self.true).replace("\n", "\r\n")
        self.relies(self.go(self.books, text), self.answer, self.true)
        self.refuses(self.go(self.bad, text), PLACE)
        self.near(self.line.replace("\n", "\r"))
        self.near(self.line.replace("\n", "\r\r\n"))
        self.near(self.line.replace(" right", "\r right"))

    def test_twice_and_among_others(self):
        first, second, third = self.true
        others = [self.typed(bytes([k]) * 9) for k in range(200)]
        for text, used in (
            (first * 2, [first]), (first * 2 + second * 3, [first, second]), (third + second + first, self.true),
            ("".join(others), []), ("".join([*others, third, *others]), [third]),
            ("books form=1 sha256= right\n" + second, [second]),
        ):
            got = self.go(self.books, text)
            self.relies(got, self.answer, used) if used else self.assertEqual(got.stdout, self.answer.stdout)

    def test_what_a_failed_command_leaves(self):
        # Both outputs of `books` in one file: the last line says that a book was refused.
        got = self.issue(*self.bad)
        self.assertEqual(got.returncode, 1)
        self.refuses(self.go(self.bad, got.stdout + got.stderr), NO_RECEIPT)
        self.refuses(self.go(self.bad, got.stdout), PLACE, "[b1]")
        self.relies(self.go(self.books, got.stdout), self.answer, [self.true[0]])

    def test_no_file_of_text(self):
        for data in (b"\xff\xfe" + self.line.encode(), self.line.encode("utf-16"), self.line.encode() + b"\xff\n",
                     b"\0" * 1000, b"\n", self.bad[1]):
            self.near_bytes(data)
        for books in (self.books, self.bad):    # a run without receipts is one without --receipts
            self.refuses(self.go(books, b""), "receipts r is empty")

    def near_bytes(self, data):
        with self.subTest(data=data[:40]):
            self.refuses(self.go(self.bad, data), "receipts r")
            self.refuses(self.go(self.books, data), "receipts r")


class ManyTests(Case):
    """More than one table, and more options."""

    def two(self, books, others, text=None, **more):
        """A second table like the first one, that nothing leads to, with books of its own."""
        files = {"g2": gate.pack_gates(self.gates), **{f"c{k}": b for k, b in enumerate(others)}, **more.pop("more", {})}
        tail = ["--gates", 1, "g2", *(a for k in range(len(others)) for a in ("--gate-joint", f"c{k}"))]
        return self.go(books, text, first=["--also", "t", *more.pop("first", ())], tail=tail, more=files, **more)

    def test_one_file_twice(self):
        # One receipt, and two files that were taken by it.
        lines, books = self.receipts(*self.books), [*self.books, self.books[1]]
        self.relies(self.go(books, "".join(lines)), self.plain(self.go(books)), [*lines, lines[1]])
        bad = self.spoiled()
        for books in ([*self.books, bad], [bad, *self.books], [self.books[0], bad, self.books[1], self.books[2]]):
            self.refuses(self.go(books, "".join(lines)), PLACE)

    def test_two_tables(self):
        lines, last = self.receipts(*self.books), [b + b"\0" for b in self.books]      # the same for a reader
        plain = self.plain(self.two(self.books, last))
        self.assertIn(" tables=2 ", plain.stdout)
        self.relies(self.two(self.books, last, "".join(lines)), plain, lines)
        self.relies(self.two(last, self.books, "".join(lines)), plain, lines)
        self.relies(self.two(self.books, self.books, "".join(lines)), plain, lines * 2)
        self.relies(self.two(self.books, last, "".join(lines[1:2] + self.receipts(last[0]))), plain,
                    [lines[1], *self.receipts(last[0])])
        bad = self.spoiled()
        for books, others, where in (
                (self.books, [last[0], bad, last[2]], "table=1"), ([last[0], bad, last[2]], self.books, "table=0")):
            self.refuses(self.two(books, others, "".join(lines)), PLACE, where, "[c1]" if where == "table=1" else "[b1]")

    def test_two_tables_with_other_goals(self):
        """The same files for both tables, but the second table is for another goal. A book
        that is right for that goal only needs the receipt for it, and helps the first
        table no more."""
        def go(text, book, first=GOAL, other=((1, 2, 0xFF),)):
            books = [self.books[0], book, self.books[2]]
            tail = ["--gates", 1, "g", *(a for k in range(3) for a in ("--gate-joint", f"b{k}"))]
            return self.go(books, text, first=["--also", "u"], more={"u": table(other)}, tail=tail)

        one, two = self.receipts(*self.books), self.receipts(*self.books, goals="0001&FF=02")
        plain = self.plain(go(None, self.books[1]))
        self.assertIn(" tables=2 ", plain.stdout)
        self.relies(go("".join(one), self.books[1]), plain, one)
        self.relies(go("".join(two), self.books[1]), plain, two)
        self.relies(go("".join(two + one), self.books[1]), plain, one + two)
        self.relies(go(one[2] + two[0], self.books[1]), plain, [one[2], two[0]])
        for done, goals, where in ((1, "0001&FF=02", "table=0"), (2, GOAL, "table=1")):
            bad = pack_compact(with_spin(self.joints[1], done))
            true = self.receipts(bad, goals=goals)[0]
            for text in (None, true, true + "".join(one + two)):
                self.refuses(go(text, bad), AT_GOAL, where, "[b1]")
            both = true + self.typed(bad, GOAL if goals != GOAL else "0001&FF=02")
            self.assertEqual(go(both, bad).returncode, 0)

    def test_a_table_that_another_one_leads_to(self):
        """Only the second table has gates."""
        gates = [gate.Gate([gate.start(k)]) for k in (2, 3)]
        joints = [gate.section(2, 3), gate.section(3)]
        joints[0].bonds = [(gate.name(0), [0], [gate.name(1)])]
        joints[1].bonds = [(gate.name(1), [0], [gate.END])]
        rows = [lift.all_states_member(), gate.member(1, 3, [1, 2]),
                dict(gate.member(2, 2, []), kind=lift.KIND_UNTIL_PC, stop_pc=0)]
        first = pack_cert_v3(0, [(1, 1, 0xFF)], rows, [pot_v3()] * 3, all_states_idx=0, wait_for_start=True,
                             require_dmc_silent=True, max_nodes=16384)
        self.gates = gates
        more = dict(first=["--also", "u", "--hand", 0, 1, 1, 1], at=1,
                    more={"t": first, "u": gate.table(gate.member(2, 2), gate.goal_member())})
        books, bad = [pack_compact(b) for b in joints], deepcopy(joints[0])
        c = bad.sides[0].contracts[0]
        del c.rows[c.at("load 2")]
        bad = [pack_compact(bad), books[1]]
        lines = self.receipts(*books)
        plain = self.plain(self.go(books, **more))
        self.assertTrue(plain.stdout.endswith(" tables=2 exits=1\n"))
        self.relies(self.go(books, "".join(lines), **more), plain, lines)
        self.relies(self.go(books, lines[1], **more), plain, lines[1:])
        for text in (None, "".join(lines)):
            self.refuses(self.go(bad, text, **more), PLACE, "table=1", "[b0]")

    def test_books_that_are_not_between_gates(self):
        """The books of --segment-joint and --also-joint are looked at in every run, and
        what a receipt says about them is not used."""
        lines, own = self.receipts(*self.books), gate.section(1, 2)
        own.bonds = []
        own, bond_free = pack_compact(own), deepcopy(self.joints[1])
        bond_free.bonds = []
        c = bond_free.sides[0].contracts[0]
        del c.rows[c.at("load 2")]
        bad = pack_compact(bond_free)
        for first in (["--segment-joint", "own"], ["--also", "t", "--also-joint", "own"]):
            tail = [] if first[0] == "--segment-joint" else ["--gates", 1, "g", *(
                a for k in range(3) for a in ("--gate-joint", f"b{k}"))]
            text = "".join(lines) + self.typed(own) + self.typed(bad)
            with self.subTest(first=first):
                plain = self.plain(self.go(self.books, first=first, tail=tail, more={"own": own}))
                got = self.go(self.books, text, first=first, tail=tail, more={"own": own})
                self.relies(got, plain, lines * (2 if tail else 1))
                self.refuses(self.go(self.books, text, first=first, tail=tail, more={"own": bad}), PLACE)

    def test_files_that_are_no_books(self):
        """A receipt that somebody made up for them doesn't help."""
        plain = self.plain(self.go(self.books))
        for data in (b"", b"RLTJ", b"RLTB" + self.books[1][4:], self.books[1][:40], gate.pack_gates(self.gates), b"x" * 999):
            books = [self.books[0], data, self.books[2]]
            with self.subTest(data=data[:8]):
                self.refuses(self.issue(data))
                for text in ("".join(self.receipts(*self.books)), self.typed(data)):
                    self.refuses(self.go(books, text), "[b1]" if data[:4] == b"RLTJ" else "bad magic (expected RLTJ)")
                # Beside right books they are refused as well.
                self.refuses(self.go([*self.books, data], self.typed(data)))
        for name in ("missing", ".", "", "b0/"):
            tail = ["--gate-joint", name]
            self.refuses(self.go(self.books, "".join(self.receipts(*self.books)) + self.typed(b""), tail=tail))
        lines = self.receipts(*self.books)
        self.relies(self.go(self.books, "".join(lines), tail=["--gate-joint", "./b0"]), plain, [*lines, lines[0]])

    def test_threads_and_other_options(self):
        lines, bad = self.receipts(*self.books), [self.books[0], self.spoiled(), self.books[2]]
        plain = self.plain(self.go(self.books))
        for extra in (["--threads", 1], ["--threads", 3], ["--threads", 16], ["--contracts", 1], ["--carry-at", "8061"],
                      ["--expect-prg-len", 16384], ["--jobs", 1]):
            with self.subTest(extra=extra):
                self.assertEqual(self.plain(self.go(self.books, extra=extra)).stdout, plain.stdout)
                self.relies(self.go(self.books, "".join(lines), extra=extra), plain, lines)
                self.relies(self.go(self.books, lines[0] + lines[2], extra=extra), plain, [lines[0], lines[2]])
                self.refuses(self.go(bad, "".join(lines), extra=extra), PLACE, "[b1]")
        cert, pages = pack(opening())
        packed = dict(front=["--blocks", "pages"], more={"cert": cert, "pages": pages})
        self.relies(self.go(self.books, "".join(lines), **packed), self.plain(self.go(self.books, **packed)), lines)
        self.refuses(self.go(bad, "".join(lines), **packed), PLACE, "[b1]")
        for extra in (["--expect-prg-len", 32768], ["--expect-prg-sha256", "0" * 64], ["--joint", "b0"], ["--book", "b0"],
                      ["--jobs", 2], ["--threads", 0], ["--threads", 17]):
            with self.subTest(extra=extra):
                self.refuses(self.go(self.books, extra=extra))
                self.refuses(self.go(self.books, "".join(lines), extra=extra))

    def test_order_of_the_options(self):
        lines = self.receipts(*self.books)
        plain, more = self.plain(self.go(self.books)), {"r": "".join(lines).encode()}
        self.relies(self.go(self.books, front=["--receipts", "r"], more=more), plain, lines)
        self.relies(self.go(self.books, tail=["--receipts", "r"], more=more), plain, lines)
        for result, code in (
            (self.go(self.books, front=["--receipts", "r"], tail=["--receipts", "r"], more=more), 2),
            (self.go(self.books, tail=["--receipts"]), 1),
            (self.go(self.books, tail=["--receipts", "r", "--gate-joint", "b0"], more=more), 1),
            (self.go(self.books, tail=["--receipts", "no such file"]), 1),
            (self.go(self.books, tail=["--receipts", "."]), 1),
            (self.go(self.books, tail=["--receipts", ""]), 1),
        ):
            self.assertEqual((result.returncode, result.stdout), (code, ""), result)

    def test_a_right_book_that_serves_nothing(self):
        """It has no bonds, or one from a row that isn't there. A receipt doesn't help it."""
        idle, lost = deepcopy(self.joints[1]), deepcopy(self.joints[1])
        idle.bonds, lost.bonds = [], [(gate.name(7), [0], [gate.name(2)])]
        for joint, reason in ((idle, f"gate=1 row=0: {gate.UNSERVED} [g]"), (lost, f"gate=7 row=0: {gate.NO_ROW} [b1]")):
            books = [self.books[0], pack_compact(joint), self.books[2]]
            lines = self.receipts(*books)
            for text in (None, "".join(lines)):
                self.refuses(self.go(books, text), reason)
        books = [*self.books, pack_compact(idle)]       # it may be there beside the others
        self.relies(self.go(books, "".join(self.receipts(*books))), self.plain(self.go(books)), self.receipts(*books))

    def test_what_is_not_right_at_the_gates(self):
        lines = self.receipts(*self.books)
        for change in (lambda g: setattr(g[1], "claim", 15), lambda g: setattr(g[1], "per", 2),
                       lambda g: g.pop(), lambda g: g[1].kinds.pop(gate.P), lambda g: g[2].rows.append(gate.start(4))):
            self.setUp()
            change(self.gates)
            want = self.go(self.books)
            self.refuses(want)
            self.assertEqual(self.go(self.books, "".join(lines)).stderr, want.stderr)


class CommandTests(Case):
    """What `liftcheck books` prints, and its exit code."""

    def test_the_third_of_five(self):
        books = [self.books[0], self.books[1], self.spoiled(), self.books[2], b"nothing"]
        for extra in ((), ("--threads", "4")):
            got = self.issue(*books, extra=extra)
            self.assertEqual((got.returncode, got.stdout), (1, "".join(self.receipts(*books[:2]))))
            self.assertEqual(got.stderr.count("\n"), 1)
            self.assertIn(PLACE, got.stderr)
            self.assertTrue(got.stderr.endswith("[b2]\n"), got.stderr)
        self.assertEqual(self.issue(*self.books, self.books[0]).stdout, "".join(self.receipts(*self.books, self.books[0])))

    def test_files_that_are_none(self):
        good = self.receipts(self.books[0])[0]
        files = {"rom": self.ROM, "b": self.books[0], "empty": b"", "short": self.books[0][:4], "gates": gate.pack_gates(self.gates),
                 "table": table(), "word": b"RLTB" + self.books[0][4:]}
        for name in ("empty", "short", "gates", "table", "word", "folder", "missing", "", "rom", "--threads"):
            with self.subTest(name=name):
                got = launch(["books", "rom", GOAL, "b", name, "b"], files, folders=["folder"])
                self.assertEqual((got.returncode, got.stdout), (1, good))
                self.assertTrue(got.stderr.startswith("rejected: "), got.stderr)
        for argv in (["books"], ["books", "rom"], ["books", "rom", GOAL], ["books", "rom", GOAL, "--threads", "2"],
                     ["books", "missing", GOAL, "b"], ["books", "folder", GOAL, "b"], ["books", "b", GOAL, "b"],
                     ["books", "rom", GOAL, "--threads", "0", "b"], ["books", "rom", GOAL, "--threads", "17", "b"],
                     ["books", "rom", "b", GOAL], ["books", "rom", GOAL, "b", "--threads", "2"]):
            with self.subTest(argv=argv):
                got = launch(argv, files, folders=["folder"])
                self.assertEqual(got.returncode, 1, got)
                self.assertEqual(got.stdout, good if argv[-3:] == ["b", "--threads", "2"] else "")

    def test_old_forms(self):
        """Their receipts are true, but a run doesn't use them and says nothing about them."""
        old = [pack_joint(b) for b in self.joints]
        lines = self.receipts(*old)
        self.assertEqual(self.plain(self.go(old, "".join(lines))).stdout, self.plain(self.go(old)).stdout)
        b = deepcopy(self.joints[1])
        c = b.sides[0].contracts[0]
        del c.rows[c.at("load 2")]
        bad = pack_joint(b)
        self.refuses(self.issue(bad), PLACE)
        self.refuses(self.go([old[0], bad, old[2]], "".join(lines) + self.typed(bad)), PLACE)
        # The receipt for one form of a file is none for the other.
        self.assertEqual(self.plain(self.go(self.books, "".join(lines))).stdout, self.plain(self.go(self.books)).stdout)

    def test_output_that_cannot_be_written(self):
        """A full disk. The lines are lost, so the command must not say that all is well."""
        files = {"rom": self.ROM, **{f"b{k}": b for k, b in enumerate(self.books)}}
        with open("/dev/full", "w") as full:
            got = launch(["books", "rom", GOAL, "b0", "b1", "b2"], files, stdout=full)
        self.assertNotEqual(got.returncode, 0)


class SameAnswerTests(Case):
    """Without --receipts nothing is to change."""

    def named(self, rom, first):
        """The control run with its options in an order that starts with first, for a file of
        that name with the program."""
        parts = {"--via": [*batch.CheckpointTests.args[:2]], "--expect-before": list(batch.CheckpointTests.args[2:]),
                 "--via-delay": ["--via-delay", 2], "--segment": ["--segment", "t"], "--remaining": ["--remaining", 3],
                 "--also": ["--also", "t"], "--threads": ["--threads", 2],
                 "--gates": ["--gates", 0, "g", *(a for k in range(3) for a in ("--gate-joint", f"b{k}")),
                             "--gates", 1, "g", *(a for k in range(3) for a in ("--gate-joint", f"b{k}"))]}
        order = [first, *(k for k in parts if k != first)]
        files = {rom: self.ROM, "cert": opening(), "t": table(), "g": gate.pack_gates(self.gates),
                 **{f"b{k}": b for k, b in enumerate(self.books)}}
        return launch([rom, "cert", *(a for k in order for a in parts[k])], files)

    def test_a_program_in_a_file_called_books(self):
        # There is a command of that name. A run is told from it by its third argument,
        # which has to be an option.
        want = self.plain(self.named("rom", "--via")).stdout
        for first in ("--via", "--expect-before", "--via-delay", "--segment", "--remaining", "--threads",
                      "--also", "--gates"):
            with self.subTest(first=first):
                self.assertEqual(self.plain(self.named("rom", first)).stdout, want)
                self.assertEqual(self.plain(self.named("books", first)).stdout, want)


class RandomTests(Case):
    """Books with a few changed bytes. `books` and a full run have to agree about each, and
    a run with the receipt has to give the answer of the full run, marked."""
    SECONDS = float(os.environ.get("ROUND8_FUZZ") or 1)

    def test_changed_books(self):
        rng, end, count = random.Random(int(os.environ.get("ROUND8_SEED") or 8)), time.monotonic() + self.SECONDS, {}
        true = self.receipts(*self.books)
        while time.monotonic() < end:
            k, data = rng.randrange(3), None
            data = bytearray(self.books[k])
            rows = len(data) - 1 - int(rng.random() * 1500)
            for _ in range(rng.choice((1, 1, 2))):
                at = rng.choice((rows, rng.randrange(len(data))))
                data[at] = rng.choice((data[at] ^ 1 << rng.randrange(8), data[at] + 1 & 255, data[at] - 1 & 255, 0))
            books = [*self.books[:k], bytes(data), *self.books[k + 1:]]
            if books == self.books:
                continue
            extra = rng.choice(((), (), ("--threads", "3")))
            try:
                got = self.issue(books[k], extra=rng.choice(((), (), ("--threads", "3"))))
                full = self.go(books, extra=extra)
            except Exception as e:      # a split into very many states, as in round 7
                if type(e).__name__ != "TimeoutExpired":
                    raise
                count["slow"] = count.get("slow", 0) + 1
                continue
            what = f"book {k}: {[(i, a, b) for i, (a, b) in enumerate(zip(self.books[k], data)) if a != b]}"
            old = "".join(true)
            if got.returncode == 0:
                key = "right, and the run " + ("too" if full.returncode == 0 else "refused")
                marked = self.go(books, old + got.stdout, extra=extra)
                if full.returncode == 0:
                    lines = [got.stdout if i == k else true[i] for i in range(3)]
                    self.relies(marked, full, lines)
                else:
                    self.assertEqual((marked.returncode, marked.stdout, marked.stderr), (1, "", full.stderr), what)
            else:
                key = "wrong"
                self.assertNotEqual(full.returncode, 0, what)
                self.assertEqual(got.stdout, "", what)
                late = self.go(books, old, extra=extra)
                self.assertNotEqual(late.returncode, 0, what)
                if got.returncode == 1:
                    self.assertEqual(got.stderr.replace("[b0]", f"[b{k}]"), full.stderr, what)
            count[key] = count.get(key, 0) + 1
        if self.SECONDS > 1:
            print(count, flush=True)


del Case        # its subclasses above are the tests


if __name__ == "__main__":
    unittest.main()
