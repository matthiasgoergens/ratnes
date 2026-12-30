"""Tests for receipts: `liftcheck books`, `--issue-members` and `--receipts`.

A receipt says that the books in one file are right for some goals in one program.
A run that has it doesn't look at the rows of that file again, and says so in its
answer. Everything else is checked as without it. The same goes for the members of a
table with gates, except those that go on through a gate.
"""
import hashlib
import os
import subprocess
import tempfile
import unittest

from tests import test_lift_gate as gate
from tests import test_lift_gate_threads as gate_threads
from tests.test_lift_compact import pack_compact
from tests.test_lift_gate import END, PRICE, START, UNSERVED, Gate, member, name, start
from tests.test_lift_joint import PLACE, UNCOVERED, pack_joint, run_files
from tests.test_lift_threads import THREADS, answer, threads
from tests.test_liftcheck import LIFTCHECK

GOAL_TEXT = "0001&FF=01"


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ReceiptCase(gate.ThreeBooks):
    def packed(self):
        return [pack_compact(b) for b in self.books]

    def issue(self, books, goals=GOAL_TEXT, extra=()):
        """The answer of `liftcheck books` for these files."""
        with tempfile.TemporaryDirectory() as root:
            names = [f"b{k}" for k in range(len(books))]
            for name, data in zip(["rom", *names], [self.ROM(), *books]):
                with open(os.path.join(root, name), "wb") as out:
                    out.write(data)
            return subprocess.run([os.path.abspath(LIFTCHECK), "books", "rom", goals, *extra, *names], cwd=root,
                                  capture_output=True, text=True, timeout=60)

    def receipts(self, books, **more):
        result = self.issue(books, **more)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def with_receipts(self, books, text, extra=()):
        return self.run_gates(self.gates, books, extra=("--receipts", "r", *extra), r=text.encode())

    def spoil(self, k):
        """Book k without one of its rows, so that a step of it leads nowhere."""
        c = self.books[k].sides[0].contracts[0]
        del c.rows[c.at(f"load {k + 1}")]
        return pack_compact(self.books[k])

    def conditional(self, result, plain, lines):
        """The answer is the plain one, marked with these receipts."""
        want = f"if-receipts {plain.stdout[:-1]} receipts={len(lines)} receipts_sha256={digest(''.join(lines).encode())}\n"
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, want, ""))


class IssueTests(ReceiptCase):
    def test_lines(self):
        books = self.packed()
        lines = self.receipts(books).splitlines()
        self.assertEqual(len(lines), 3)
        for data, line in zip(books, lines):
            self.assertRegex(line, rf"^books form=1 sha256={digest(data)} goals={GOAL_TEXT} prg_sha256=[0-9a-f]{{64}} right$")
        for n in (1, 2, 16):
            self.assertEqual(self.receipts(books, extra=threads(n)).splitlines(), lines)

    def test_wrong_book(self):
        books = self.packed()
        books[1] = self.spoil(1)
        result = self.issue(books)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(result.stdout.splitlines()), 1)        # the one before it
        self.assertIn(UNCOVERED, result.stderr)
        self.assertTrue(result.stderr.endswith("[b1]\n"), result.stderr)

    def test_no_book(self):
        for data in (b"", b"RLTB", b"RLTJ"):
            with self.subTest(data=data):
                result = self.issue([data])
                self.assertEqual((result.returncode, result.stdout), (1, ""))


class UseTests(ReceiptCase):
    def test_answer(self):
        books = self.packed()
        plain = self.run_gates(self.gates, books)
        self.accepts(plain)
        lines = self.receipts(books).splitlines(keepends=True)
        self.conditional(self.with_receipts(books, "".join(lines)), plain, lines)
        self.conditional(self.with_receipts(books, "".join(lines), threads(4)), plain, lines)
        # Only those that it used count, in the order of the books.
        self.conditional(self.with_receipts(books, "".join(reversed(lines))), plain, lines)
        self.conditional(self.with_receipts(books, lines[2] + lines[0]), plain, [lines[0], lines[2]])

    def test_none_that_fits(self):
        # Without a receipt that it can use, a run looks at everything and answers as usual.
        books = self.packed()
        plain = self.run_gates(self.gates, books)
        other = self.receipts([pack_compact(gate.section(1, 3))])
        self.assertEqual(answer(self.with_receipts(books, other)), answer(plain))

    def test_no_receipts_file(self):
        books = self.packed()
        text = self.receipts(books)
        self.rejects(self.with_receipts(books, ""), "receipts r is empty; leave --receipts out for the full check")
        self.rejects(self.with_receipts(books, text[:-1]), "the last line of the receipts r is cut off")
        self.rejects(self.with_receipts(books, text[:-9] + "\n"), "receipts r: line 3 is no receipt")
        self.rejects(self.with_receipts(books, "\n" + text), "receipts r: line 1 is no receipt")
        self.rejects(self.with_receipts(books, "books right\n"), "receipts r: line 1 is no receipt")
        self.rejects(self.with_receipts(books, text.replace("form=1", "form=2")), "receipts r: line 1 is no receipt")

    def test_rows_stay_unread(self):
        # The receipt of a wrong book: no run gives one, so this is a made up line. It shows
        # that the rows are not looked at, and why the answer has to name what it relies on.
        books = self.packed()
        line = self.receipts(books).splitlines(keepends=True)[1]
        good = digest(books[1])
        books[1] = self.spoil(1)
        self.assertIn(UNCOVERED, self.with_receipts(books, line).stderr)
        false = line.replace(good, digest(books[1]))
        result = self.with_receipts(books, false)
        self.assertEqual(result.returncode, 0)
        self.assertTrue(result.stdout.startswith("if-receipts "))
        self.assertIn(f" receipts=1 receipts_sha256={digest(false.encode())}\n", result.stdout)

    def test_only_for_the_same(self):
        books = self.packed()
        books[1] = self.spoil(1)
        line = self.receipts([books[0]])
        sha, goals, prg = digest(books[0]), f"goals={GOAL_TEXT}", line.split("prg_sha256=")[1].split()[0]
        line = line.replace(sha, digest(books[1]))
        self.assertEqual(self.with_receipts(books, line).returncode, 0)
        for other in (
                line.replace(goals, goals + ",0001&FF=01"), line.replace(prg, "0" * 64), line.replace(digest(books[1]), sha),
                line.replace(" right", "  right"), line.replace("goals=", "goals= "), line.replace(" right", " wrong right")):
            with self.subTest(line=other):
                self.assertIn(f"{UNCOVERED} [{PLACE} table=0 book=0 ", self.with_receipts(books, other).stderr)

    def test_the_gates_still_count(self):
        # The gates may change: the receipts stay valid, and what a book does at its gates is
        # looked at in every run.
        books = self.packed()
        text = self.receipts(books)
        self.gates[2].claim += 1
        self.rejects(self.with_receipts(books, text), f"gate=2 row=0 exit=0: {PRICE} [b2]")
        self.gates[2].claim -= 2
        self.rejects(self.with_receipts(books, text), f"gate=1 row=0 exit=0: {PRICE} [b1]")
        for g in self.gates:
            g.claim = gate.CLAIM - 1
        self.rejects(self.with_receipts(books, text), f"gate=0 row=0: {PRICE} [g]")
        for g in self.gates:
            g.claim = gate.CLAIM
        self.rejects(self.with_receipts(books[:2], text), f"gate=2 row=0: {UNSERVED} [g]")

    def test_old_form(self):
        # A file in one of the old forms is read in full: only its rows say where they end.
        books = [pack_joint(b) for b in self.books]
        plain = self.run_gates(self.gates, books)
        self.assertEqual(answer(self.with_receipts(books, self.receipts(books))), answer(plain))

    def test_cut_short(self):
        # What stands before the rows is read, also for a book with a receipt.
        books = self.packed()
        line = self.receipts([books[1]])
        for end in (4, 8, 40):
            short = books[1][:end]
            result = self.with_receipts([books[0], short, books[2]], line.replace(digest(books[1]), digest(short)))
            self.assertEqual((result.returncode, result.stdout), (1, ""), end)

    def test_options(self):
        books = self.packed()
        text = self.receipts(books)
        result = self.with_receipts(books, text, ("--receipts", "r"))
        self.assertEqual((result.returncode, result.stderr), (2, "rejected: duplicate option: --receipts\n"))
        result = self.run_gates(self.gates, books, extra=("--receipts", "missing"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot read receipts", result.stderr)
        result = run_files(self.ROM(), gate.opening(), ("--expect-bound", "5", "--receipts", "r"), r=text.encode())
        self.rejects(result, "--receipts needs --gates: it is for the files of --gate-joint")


class MemberCase(ReceiptCase):
    """A table of many members. The first one goes on through a gate."""

    FIRST, COUNT = gate_threads.MemberTests.FIRST, gate_threads.MemberTests.COUNT
    many = gate_threads.MemberTests.many
    ISSUE = ("--issue-members", "1")

    def issued(self, rows, extra=(), **more):
        """The receipt that a run prints before its answer."""
        plain = self.go(rows=rows, extra=extra, **more)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        result = self.go(rows=rows, extra=(*self.ISSUE, *extra), **more)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        line, rest = result.stdout.split("\n", 1)
        self.assertEqual(rest, plain.stdout)
        return line + "\n"

    def use(self, rows, text, extra=(), **more):
        return self.go(rows=rows, extra=("--receipts", "r", *extra), r=text.encode(), **more)

    def false(self, line, rows, wrong):
        """The same line for a table that is wrong. No run gives such a line."""
        return line.replace(digest(rows), digest(wrong))


class IssueMembersTests(MemberCase):
    def test_line(self):
        rows = self.many()
        self.books = self.packed()
        line = self.issued(rows)
        count = self.FIRST + self.COUNT
        self.assertRegex(line, rf"^members form=1 sha256={digest(rows)} to={count} but={START} prg_sha256=[0-9a-f]{{64}} right\n$")
        for n in THREADS:
            with self.subTest(threads=n):
                self.assertEqual(self.issued(rows, threads(n)), line)

    def test_every_guest_is_named(self):
        self.assertIn(" but=1,1 ", self.issued(self.many(), enters=((START, name(0)), (START, name(0)))))

    def test_refused(self):
        """A run that refuses anything gives no receipt."""
        self.books = self.packed()
        for rows in (self.many({40}), self.many(first=member(1, 4))):
            for extra in (self.ISSUE, (*self.ISSUE, *threads(4))):
                result = self.go(rows=rows, extra=extra)
                self.assertEqual((result.returncode, result.stdout), (1, ""))

    def test_with_receipts_for_the_books(self):
        """The members don't depend on the books between the gates, so their receipt is the same."""
        rows, books = self.many(), self.packed()
        lines = self.receipts(books)
        self.books = books
        result = self.use(rows, lines, self.ISSUE)
        self.assertEqual(result.stdout, self.issued(rows) + self.use(rows, lines).stdout)

    def test_options(self):
        rows = self.many()
        result = self.go(rows=rows, extra=(*self.ISSUE, *self.ISSUE))
        self.assertEqual((result.returncode, result.stderr), (2, "rejected: duplicate option: --issue-members\n"))
        self.rejects(self.go(rows=rows, extra=("--issue-members", "2")), "expected --issue-members 1")
        result = run_files(self.ROM(), gate.opening(), ("--expect-bound", "5", *self.ISSUE))
        self.rejects(result, "--issue-members needs --gates: it is for the tables with gates")


class UseMembersTests(MemberCase):
    def setUp(self):
        super().setUp()
        self.rows, self.books = self.many(), self.packed()
        self.line = self.issued(self.rows)

    def test_answer(self):
        plain = self.go(rows=self.rows)
        self.accepts(plain)
        for extra in ((), threads(4)):
            self.conditional(self.use(self.rows, self.line, extra), plain, [self.line])
        # The books come first, whatever the order of the file is.
        lines = self.receipts(self.books).splitlines(keepends=True)
        self.conditional(self.use(self.rows, self.line + "".join(lines)), plain, [*lines, self.line])

    def test_not_issued_twice(self):
        both = self.use(self.rows, self.line, self.ISSUE)
        self.assertEqual(answer(both), answer(self.use(self.rows, self.line)))

    def test_members_stay_unread(self):
        # As with books, a made up line shows that the members are not looked at.
        wrong = self.many({40})
        for extra in ((), threads(4)):
            plain = self.go(rows=wrong, extra=extra)
            self.assertIn(" table=0 row=40 ", plain.stderr)
            self.assertEqual(answer(self.use(wrong, self.line, extra)), answer(plain))
            false = self.false(self.line, self.rows, wrong)
            result = self.use(wrong, false, extra)
            self.assertEqual(result.returncode, 0)
            self.assertTrue(result.stdout.startswith("if-receipts "))
            self.assertIn(f" receipts=1 receipts_sha256={digest(false.encode())}\n", result.stdout)

    def test_only_for_the_same(self):
        wrong = self.many({40})
        false = self.false(self.line, self.rows, wrong)
        self.assertEqual(self.use(wrong, false).returncode, 0)
        count, prg = self.FIRST + self.COUNT, false.split("prg_sha256=")[1].split()[0]
        for old, new in (
                (f"to={count}", f"to={count - 1}"), (f"to={count}", f"to={count + 1}"), ("but=1", "but=none"),
                ("but=1", "but=1,40"), ("but=1", "but=40"), (prg, "0" * 64), (digest(wrong), digest(self.rows)),
                (" right", "  right"), (" right", " wrong right")):
            with self.subTest(old=old, new=new):
                self.assertEqual(false.count(old), 1)
                result = self.use(wrong, false.replace(old, new))
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(" table=0 row=40 ", result.stderr)

    def test_no_receipt(self):
        self.rejects(self.use(self.rows, self.line.replace("form=1", "form=2")), "receipts r: line 1 is no receipt")
        self.rejects(self.use(self.rows, self.line[:-1]), "the last line of the receipts r is cut off")

    def test_the_guest_still_counts(self):
        """The receipt says nothing about the member that goes on through a gate."""
        for first, message in ((member(1, 4), PRICE), (member(1, 3, clear=False), gate.MEMBER)):
            wrong = self.many(first=first)
            false = self.false(self.line, self.rows, wrong)
            for extra in ((), threads(4)):
                self.rejects(self.use(wrong, false, extra), f"gate=0 row=0: {message} [g]")

    def test_the_head_still_counts(self):
        """So does what the table says besides its members."""
        cut = self.rows[:-1]
        plain = self.go(rows=cut)
        self.assertEqual(plain.returncode, 1)
        self.assertEqual(answer(self.use(cut, self.false(self.line, self.rows, cut))), answer(plain))

    def test_other_gates(self):
        """The gates and the books between them may change, and are looked at."""
        self.gates[2].claim += 1
        self.rejects(self.use(self.rows, self.line), f"gate=2 row=0 exit=0: {PRICE} [b2]")
        self.gates = [Gate([start(1), start(2), start(3)])]
        books = [gate.section(1, 2), gate.section(2, 3), gate.section(3)]
        for k, b in enumerate(books):
            b.bonds = [(name(0, k), [0], [name(0, k + 1) if k < 2 else END])]
        self.books = [pack_compact(b) for b in books]
        self.conditional(self.use(self.rows, self.line), self.go(rows=self.rows), [self.line])
        self.books.pop()
        self.rejects(self.use(self.rows, self.line), f"gate=0 row=2: {UNSERVED} [g]")

    def test_other_guests(self):
        """With another list of guests the run looks at all members."""
        enters = ((START, name(0)), (START, name(0)))
        plain = self.go(rows=self.rows, enters=enters)
        self.accepts(plain)
        self.assertEqual(answer(self.use(self.rows, self.line, enters=enters)), answer(plain))


del ReceiptCase, MemberCase        # their subclasses above are the tests


if __name__ == "__main__":
    unittest.main()
