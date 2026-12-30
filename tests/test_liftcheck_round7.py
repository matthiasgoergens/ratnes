"""Round 7: attempts to make liftcheck accept a bound that is false, on what came after
round 6: books that share a table, tables in circles, gates, threads, compact files, and
prices of several bytes.

Each attack stands beside a control: the same files with a true claim, which has to be
accepted, so that a refusal says something. What is changed for the attack is small,
and the refusal has to name the rule that it breaks. The true answers come from the
programs, which are a few instructions long, and TruthTests runs them on the emulator.

ROUND7_FUZZ=SECONDS makes FuzzTests go on for that long.
"""
import functools
import itertools
import os
import random
import resource
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from dataclasses import replace
from unittest import mock

from tests import compact_book
from tests import test_batch as batch
from tests import test_lift_gate as gate
from tests import test_lift_ring as ring
from tests import test_liftcheck as lift
from tests.round7_helpers import (
    CELL_X, DONE, EVER, LEVEL, MISS, SLOT, TERM, Frame, check, exact, frame_of_goal, goal_cert, once_handler, rom_of,
)
from tests.test_liftcheck import TB_FALSE, TB_TRUE
from tests.test_lift_compact import pack_compact
from tests.test_lift_joint import pack_joint, run_files

PLACE, WRITES, OWN = "successor without a row", "contract write set", "fact that the book owns"
INTERRUPT, TICK, GOAL = "contract interrupt", "contract tick closure", "contract goal"
CALL, OWNER, DOOR = "contract call or return stack", "fact without an owner", "entry of a book"
FIRST = "contract entry against its first row"
OUTSIDE, LINK, EMPTY = "entry outside the table", "link to a book", "contract entry or return PC/SP"


class Case(unittest.TestCase):
    def accepts(self, result, bound):
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertTrue(result.stdout.startswith(f"accepted {bound} clock=from-power-on "), result.stdout)

    def refuses(self, result, reason):
        self.assertEqual((result.returncode, result.stdout), (1, ""), "ACCEPTED A FALSE BOUND: " + result.stdout)
        self.assertTrue(result.stderr.startswith("rejected: "), result.stderr)
        self.assertIn(reason, result.stderr)

    def both(self, rom, cert, joint, *args):
        """The answer for the file and for its compact form, which has to be the same."""
        plain = check(rom, cert, joint, *args)
        small = check(rom, cert, joint, *args, pack=pack_compact)
        self.assertEqual((plain.returncode, plain.stdout, plain.stderr), (small.returncode, small.stdout, small.stderr))
        return plain


# Ways to store 1: name, the instructions before the store, the store with the operand
# that hits the goal, its operand's place, and what the rows before it say of X and Y.
LOAD_1, LDX_30, LDY_30 = b"\xA9\x01", b"\xA2\x30", b"\xA0\x30"
STORES = [
    ("STA zp", LOAD_1, bytes([0x85, DONE]), None),
    ("STA abs", LOAD_1, bytes([0x8D, DONE, 0x00]), None),
    ("STA mirror 1", LOAD_1, bytes([0x8D, DONE, 0x08]), None),
    ("STA mirror 2", LOAD_1, bytes([0x8D, DONE, 0x10]), None),
    ("STA mirror 3", LOAD_1, bytes([0x8D, DONE, 0x18]), None),
    ("STA zp,X round the page", LOAD_1 + LDX_30, bytes([0x95, 0xF0]), "x"),
    ("STA abs,X into a mirror", LOAD_1 + LDX_30, bytes([0x9D, 0xF0, 0x07]), "x"),
    ("STA abs,X round the memory", LOAD_1 + LDX_30, bytes([0x9D, 0xF0, 0xFF]), "x"),
    ("STA abs,Y into a mirror", LOAD_1 + LDY_30, bytes([0x99, 0xF0, 0x0F]), "y"),
    ("INC zp", LOAD_1, bytes([0xE6, DONE]), None),
    ("INC mirror", LOAD_1, bytes([0xEE, DONE, 0x18]), None),
    ("INC zp,X round the page", LOAD_1 + LDX_30, bytes([0xF6, 0xF0]), "x"),
    ("INC abs,X into a mirror", LOAD_1 + LDX_30, bytes([0xFE, 0xF0, 0x07]), "x"),
    ("SEC ROL mirror", LOAD_1 + b"\x38", bytes([0x2E, DONE, 0x08]), None),
]


class HiddenStoreTests(Case):
    """A file that says that the goal is never met. The program stores 1 beside the goal
    byte, or in it by a way that the rows say nothing about."""

    def files(self, before, store, index, marked):
        """The program, and the book for the same program with the byte beside."""
        f = Frame()
        rows, pc, know = [f.inner("begin", 0x8040)], 0x8042, {"a": exact(1)}
        at = 2
        if len(before) > 2:
            rows.append(f.inner("next", pc, **know))
            pc += len(before) - at
            if index == "x":
                know |= {"ones": [(CELL_X, 2)], "cuts": [CELL_X]}
            elif index == "y":
                know["y"] = exact(0x30)
            else:
                know["p"] = (0x05, 0x05)
        rows += [f.inner("store", pc, **know), f.inner("back", pc + len(store))]
        joint = f.forever(rows, [MISS, *([DONE] if marked else [])], [{0x30}])
        return rom_of(before + store + b"\x40"), joint

    def test_stores(self):
        cert = goal_cert(EVER)
        for name, before, store, index in STORES:
            beside = bytes([store[0], store[1] + 1, *store[2:]])
            for marked in (True, False):
                with self.subTest(name=name, marked=marked):
                    rom, joint = self.files(before, beside, index, marked)
                    self.accepts(self.both(rom, cert, joint), EVER)
                    rom, _ = self.files(before, store, index, marked)
                    self.refuses(self.both(rom, cert, joint), PLACE if marked else WRITES)

    def test_true_answers(self):
        for name, before, store, _ in STORES:
            with self.subTest(name=name):
                self.assertEqual(frame_of_goal(rom_of(before + store + b"\x40"), DONE, 10), FIRST_FRAME)
                beside = bytes([store[0], store[1] + 1, *store[2:]])
                self.assertIsNone(frame_of_goal(rom_of(before + beside + b"\x40"), DONE, 10))


FIRST_FRAME = 1


def steps(old, new, up=1):
    """A table in which only the change from old to new makes the price higher."""
    return [up if v == new else 0 for v in range(256)]


class HiddenPriceTests(Case):
    """One frame, and the goal. An instruction before it raises a byte of the price. The
    honest file takes that from the rows after it, and the false one forgets to."""

    def once(self, code, term, new, rise, *, old=0, level=None, up=1, stack=None, at=None, marks=(), twice=False,
             rows=None, **more):
        """The program and its file. With rise the rows after the instruction have a
        price that is higher by so much, and nobody has paid for it."""
        terms = [(term, steps(old, new, up))] * (2 if twice else 1)
        f = Frame({term: exact(old)}, terms, stack)
        after = {term: exact(new)}
        first = rows(f) if rows else [f.inner("step", 0x8040)]
        jump = 0x8040 + len(code)
        less = {} if at is None else {"s": at}
        first.append(f.inner("jump", jump, 1 + rise, after, **less))
        joint = f.once(first, [term, *marks], 1 + rise, ram=after, **less, **more)
        return rom_of(once_handler(code), stack=stack), joint

    def attack(self, code, term, new, name="step", **more):
        cert = [goal_cert(n, [term]) for n in (1, 2)]
        rom, honest = self.once(code, term, new, 0, **more)
        self.accepts(self.both(rom, cert[0], honest), 1)
        self.refuses(self.both(rom, cert[1], honest), LINK)
        rom, false = self.once(code, term, new, 1, **more)
        for c in cert:
            self.refuses(self.both(rom, c, false), PLACE)
        self.assertEqual(frame_of_goal(rom, DONE, 10), FIRST_FRAME)

    def test_a_byte_of_the_price_rises(self):
        for name, code, new in (
            ("INC zp", [0xE6, TERM], 1),
            ("INC mirror", [0xEE, TERM, 0x18], 1),
            ("DEC below 0", [0xC6, TERM], 255),
            ("DEC mirror below 0", [0xCE, TERM, 0x08], 255),
        ):
            with self.subTest(name=name):
                self.attack(bytes(code), TERM, new)

    def test_the_same_byte_in_two_terms(self):
        # It rises by 2. A file that counts it once has one frame too many.
        code = bytes([0xE6, TERM])
        rom, honest = self.once(code, TERM, 1, 0, twice=True)
        self.accepts(self.both(rom, goal_cert(1, [TERM]), honest), 1)
        rom, false = self.once(code, TERM, 1, 1, twice=True)
        self.refuses(self.both(rom, goal_cert(2, [TERM]), false), PLACE)


    def test_a_term_on_the_stack(self):
        # A call pushes the low byte of the address of its last byte, $42.
        rom, honest = self.once(bytes([0x20, 0x43, 0x80]), 0x1F9, 0x42, 0, at=0xF8, marks=[0x1FA])
        self.accepts(self.both(rom, goal_cert(1, [0x1F9]), honest), 1)
        rom, false = self.once(bytes([0x20, 0x43, 0x80]), 0x1F9, 0x42, 1, at=0xF8, marks=[0x1FA])
        self.refuses(self.both(rom, goal_cert(2, [0x1F9]), false), PLACE)

    def test_a_term_where_the_stack_wraps(self):
        """Three pushes in the handler, and the last one raises the price. With S at 7 before
        the interrupt it is at $0102. With S at 4 it is at $01FF, and the checker takes no
        file at all in which a push comes with less than 2 in S."""
        def files(stack, rise):
            def rows(f):
                low, one = stack - 3, dict(a=exact(1))
                return [f.inner("load", 0x8040), f.inner("push 1", 0x8042, **one),
                        f.inner("push 2", 0x8043, s=low - 1 & 255, **one), f.inner("push 3", 0x8044, s=low - 2 & 255, **one)]

            low = stack - 3
            term = 0x100 + (low - 2 & 255)
            rom, joint = self.once(bytes([0xA9, 1, 0x48, 0x48, 0x48]), term, 1, rise, stack=stack, at=low - 3 & 255,
                                   marks=[0x100 + low, 0x100 + low - 1], rows=rows, sets=[{stack}])
            self.assertEqual(frame_of_goal(rom, DONE, 10), FIRST_FRAME)
            return rom, goal_cert(1 + rise, [term]), joint

        self.accepts(self.both(*files(7, 0)), 1)
        self.refuses(self.both(*files(7, 1)), PLACE)
        for stack in (4, 5):
            for rise in (0, 1):
                self.refuses(self.both(*files(stack, rise)), WRITES)

    def test_a_term_that_is_a_register(self):
        # Addresses from 2048 on are the registers, and what is no register counts as Y. So
        # a term at $0810 is not the mirror of a byte of RAM, and it is no way to hide one.
        for term in (0x802, 0x810, 0xFFFF):
            with self.subTest(term=hex(term)):
                self.register(term)

    def register(self, term):
        f = Frame(terms=[(term, steps(0, 1))])
        flat = {"y": exact(0)}

        def files(rise, y):
            main = f.main()
            for r in main:
                r.y = exact(0)
            rows = [f.inner("step", 0x8040, **flat), f.inner("jump", 0x8042, 1 + rise, y=exact(y))]
            joint = f.once(rows, [], 1 + rise, y=exact(y))
            k = joint.sides[0].contracts[0]
            for r in (k.entry, *k.rows[:len(main)]):
                r.y = exact(0)
            for r in (*k.rows[-3:], *k.exits):
                r.g -= y
            return rom_of(once_handler(bytes([0xA0, y]))), joint

        rom, joint = files(0, 1)
        self.accepts(self.both(rom, goal_cert(1), joint), 1)
        self.refuses(self.both(rom, goal_cert(2), joint), LINK)
        rom, joint = files(1, 1)
        self.refuses(self.both(rom, goal_cert(2), joint), PLACE)

    def test_sums_past_32_bits(self):
        # Eight terms that rise by 2^32 - 1 each, which is 8 less than nothing if a sum
        # were kept in 32 bits.
        code, f = bytes([0xE6, TERM]), Frame({TERM: exact(0)}, [(TERM, steps(0, 1, 0xFFFFFFFF))] * 8)
        rom, after = rom_of(once_handler(code)), {TERM: exact(1)}
        for g in (0, 1, 8, 9, 50, 58, 59, 60, 0xFFFFFFFF):
            with self.subTest(g=g):
                joint = f.once([f.inner("step", 0x8040), f.inner("jump", 0x8042, 1, after)], [TERM], 1, ram=after)
                k = joint.sides[0].contracts[0]
                for r in (*k.rows[-3:], *k.exits):
                    r.g = g
                for bound in (1, 2):
                    self.refuses(self.both(rom, goal_cert(bound, [TERM]), joint), PLACE)

    def test_a_frame_that_pays_more_than_the_format_can_say(self):
        # The step d has 32 bits in the file, and a bond multiplies it by a bound.
        rom = rom_of(once_handler(b""))
        for per, right in ((1, True), (65535, True), (65536, False), (0xFFFFFFFF - LEVEL, False)):
            with self.subTest(per=per):
                f = Frame(per=per)
                joint = f.once([f.inner("begin", 0x8040)], [], per)
                result = self.both(rom, goal_cert(1), joint)
                self.accepts(result, 1) if right else self.refuses(result, LINK)
                for bound in (2, 65537, 1 << 24, 0xFFFFFFFF):
                    self.refuses(self.both(rom, goal_cert(bound), joint), LINK)


UP_TO_3, UP_TO_4, UP_TO_7 = 2, 3, 4
PICK = 0x12


def slot_rom(mask):
    """Each frame SLOT goes up, and the mask keeps it small. Then 1 is stored that far
    behind $1B. With a mask of 3 this never gets to $20. With 7 it does, when SLOT is 5."""
    return rom_of([0xE6, SLOT, 0xA5, SLOT, 0x29, mask, 0x85, SLOT, 0xA6, SLOT, 0xA9, 0x01, 0x95, 0x1B, 0x40])


class OwnerTests(Case):
    """The facts of the table. In the control SLOT stays within 0 to 4, as the table says,
    and the goal is never met. With another mask it is met in the fifth frame, and the
    table is wrong. Somebody has to notice."""

    SETS = [set(range(4)), set(range(5)), set(range(8))]
    ZEROS = (SLOT, PICK)

    def rows(self, f, loose=False, blind=False):
        """The handler. A loose book lets SLOT and A be more, and leaves it to the table
        to say no. A blind one knows only what the table says."""
        low, high = (UP_TO_4, UP_TO_7) if loose else (UP_TO_3, UP_TO_3)

        def say(p, *more):
            return [] if blind else [(SLOT, p), *more]

        cut = [] if blind else [SLOT]
        a = [] if blind else [(0x800, high)]
        return [
            f.inner("bump", 0x8040, ones=say(low), cuts=cut),
            f.inner("fetch", 0x8042, ones=say(UP_TO_4)),
            f.inner("mask", 0x8044, ones=say(UP_TO_4)),
            f.inner("keep", 0x8046, ones=say(UP_TO_4) + a, cuts=[] if blind else [0x800]),
            f.inner("index", 0x8048, ones=say(low)),
            f.inner("one", 0x804A, ones=say(low, (CELL_X, UP_TO_4)) if not blind else [(CELL_X, UP_TO_4)]),
            f.inner("fill", 0x804C, ones=say(low, (CELL_X, UP_TO_4)) if not blind else [(CELL_X, UP_TO_4)],
                    cuts=[CELL_X], a=exact(1)),
            f.inner("back", 0x804E, ones=say(low)),
        ]

    def side(self, cells=(), ties=(), **how):
        from tests.test_lift_joint import Side

        low = UP_TO_4 if how.get("loose") else UP_TO_3
        f = Frame({PICK: exact(0)}, facts=() if how.get("blind") else [(SLOT, low)])
        rows = self.rows(Frame({PICK: exact(0)}), **how)
        k = f.contract(rows, [SLOT, *range(0x1B, 0x20)])
        return Side([k], set(cells), set(ties))

    def table(self, sides, **more):
        joint = Frame().forever([], [], self.SETS, **{"kinds": {SLOT: UP_TO_4}, **more})
        joint.sides, joint.bonds = sides, [(0, [0] * len(sides), [])]
        return joint

    def run_both(self, joint, reason, *, cert=None):
        """True for the mask 3, and refused for that reason with 7."""
        cert = cert or goal_cert(EVER, self.ZEROS)
        self.accepts(self.both(slot_rom(3), cert, joint), EVER)
        self.refuses(self.both(slot_rom(7), cert, joint), reason)

    def test_true_answers(self):
        self.assertIsNone(frame_of_goal(slot_rom(3), DONE, 60))
        self.assertEqual(frame_of_goal(slot_rom(7), DONE, 60), 5)

    def test_one_book(self):
        self.run_both(self.table([self.side([SLOT])]), PLACE)

    def test_two_books(self):
        self.run_both(self.table([self.side(blind=True), self.side([SLOT])]), PLACE)

    def test_nobody_owns_it(self):
        for sides in ([self.side(blind=True)], [self.side()], [self.side(blind=True), self.side()],
                      [self.side(blind=True), self.side(blind=True), self.side([PICK])]):
            for mask in (3, 7):
                self.refuses(self.both(slot_rom(mask), goal_cert(EVER, self.ZEROS), self.table(sides)), OWNER)

    def test_the_owner_looks_away(self):
        # It has the fact for its own, and rows for what the table allows only.
        cert = goal_cert(EVER, self.ZEROS)
        for sides in ([self.side([SLOT], loose=True)], [self.side(blind=True), self.side([SLOT], loose=True)],
                      [self.side(loose=True), self.side([SLOT], loose=True)]):
            self.refuses(self.both(slot_rom(7), cert, self.table(sides)), OWN)

    def test_an_owner_without_contracts(self):
        from tests.test_lift_joint import Side

        cert = goal_cert(EVER, self.ZEROS)
        joint = self.table([self.side(blind=True), Side([], {SLOT})])
        for root in (0, 1, 0xFFFFFFFF):
            joint.bonds = [(0, [0, root], [])]
            self.refuses(self.both(slot_rom(7), cert, joint), DOOR)

    def test_an_owner_that_follows_another_place(self):
        # Its one contract is right: a jump to itself, somewhere else.
        from tests.test_lift_joint import Contract, Side

        rom = bytearray(slot_rom(7))
        rom[16 + 0xF0:16 + 0xF3] = bytes([0x4C, 0xF0, 0x80])
        f = Frame({SLOT: exact(0)})
        spin = f.row("spin", 0x80F0)
        side = Side([Contract(spin, [], [], [spin])], {SLOT})
        joint = self.table([self.side(blind=True), side])
        self.refuses(self.both(bytes(rom), goal_cert(EVER, self.ZEROS), joint), DOOR)

    def test_an_owner_that_stops(self):
        # It follows the run until the handler starts, and then it has an exit, or it goes
        # on through a contract for another place that doesn't come back.
        from tests.test_lift_joint import Contract

        cert, side = goal_cert(EVER, self.ZEROS), self.side([SLOT])
        k = side.contracts[0]
        at = k.at("keep")
        k.exits = [k.rows[at]]
        k.rows = k.rows[:at]
        joint = self.table([self.side(blind=True), side])
        self.refuses(self.both(slot_rom(3), cert, joint), DOOR)
        side = self.side([SLOT])
        k = side.contracts[0]
        spin = Frame({SLOT: exact(0)}).row("spin", 0x80F0)
        at = k.at("fetch")
        k.rows = k.rows[:at + 1]
        k.rows[at].call = 2
        side.contracts.append(Contract(spin, [], [], [spin]))
        rom = bytearray(slot_rom(7))
        rom[16 + 0xF0:16 + 0xF3] = bytes([0x4C, 0xF0, 0x80])
        self.refuses(self.both(bytes(rom), cert, self.table([self.side(blind=True), side])), CALL)

    def test_two_facts_about_one_store(self):
        """SLOT has a set, and a pair with a byte that is 0. The same store breaks both, and
        each owner could say that the other one's fact rules it out."""
        pair = dict(relations=[{(v, w) for v in range(5) for w in range(256)}], pairs=[(SLOT, PICK, 0)])
        cert = goal_cert(EVER, self.ZEROS)

        def split(count, one, two, **how):
            sides = [self.side([SLOT] if i == one else [], [0] if i == two else [], **how) for i in range(count)]
            return self.table(sides, **pair)

        for count, one, two in ((1, 0, 0), (2, 0, 1), (2, 1, 0), (2, 1, 1), (3, 1, 2), (3, 2, 1), (3, 0, 2)):
            with self.subTest(books=count, set=one, pair=two):
                self.accepts(self.both(slot_rom(3), cert, split(count, one, two)), EVER)
                self.refuses(self.both(slot_rom(7), cert, split(count, one, two)), PLACE)
                self.refuses(self.both(slot_rom(7), cert, split(count, one, two, loose=True)), OWN)

    def test_two_facts_about_one_call(self):
        """A call pushes two bytes at once. The table says that both stay 0, and each of
        two books owns one of the wrong facts and could blame the other."""
        rom = {hit: rom_of([0x20, 0x43, 0x80, 0xAE, 0xF9, 0x01, 0xA9, 0x01, 0x95, 0xDE + (not hit),
                            0x68, 0x68, 0x40]) for hit in (True, False)}
        self.assertEqual(frame_of_goal(rom[True], DONE, 10), FIRST_FRAME)
        self.assertIsNone(frame_of_goal(rom[False], DONE, 10))
        stack, cert = [0x1F9, 0x1FA], goal_cert(EVER, [0x1F9, 0x1FA])

        def book(x, own, sets):
            from tests.test_lift_joint import Side

            f = Frame()
            deep = {"s": 0xF8}
            rows = [f.inner("jump", 0x8040), f.inner("index", 0x8043, **deep),
                    f.inner("one", 0x8046, ones=[(CELL_X, x)], **deep),
                    f.inner("fill", 0x8048, ones=[(CELL_X, x)], cuts=[CELL_X], a=exact(1), **deep),
                    f.inner("pull", 0x804A, **deep), f.inner("pull 2", 0x804B, s=0xF9), f.inner("back", 0x804C)]
            return Side([f.contract(rows, [*stack, MISS, 0xDF, 0xDE])], set(own))

        def files(x, sets, *owners):
            joint = Frame().forever([], [], [{0, 0x42}, {0, 0x80}], kinds=dict(zip(stack, sets)))
            joint.sides = [book(x, own, sets) for own in owners]
            joint.bonds = [(0, [0] * len(owners), [])]
            return joint

        for owners in (([0x1F9, 0x1FA],), ([0x1F9], [0x1FA]), ([0x1FA], [0x1F9]), ([], [0x1F9], [0x1FA])):
            with self.subTest(owners=owners):
                self.accepts(self.both(rom[False], cert, files(2, (2, 3), *owners)), EVER)
                self.refuses(self.both(rom[True], cert, files(2, (2, 3), *owners)), WRITES)
                self.refuses(self.both(rom[True], cert, files(1, (1, 1), *owners)), OWN)

    def test_a_set_that_is_not_there(self):
        # No state obeys a table with an empty set, or one with a number that no set has, so
        # every row would be right.
        cert = goal_cert(EVER, self.ZEROS)
        good = self.table([self.side([SLOT, PICK])], kinds={SLOT: UP_TO_4, PICK: 0})
        self.run_both(good, PLACE)
        for number in (5, 6, 9, 0x00FFFFFF, 0x01000000, 0x02000000, 0xFFFFFFFF):
            for how in ({}, {"loose": True}, {"blind": True}):
                for owned in (True, False):
                    with self.subTest(number=number, owned=owned, **how):
                        joint = self.table([self.side([SLOT, PICK] if owned else [SLOT], **how)],
                                           kinds={SLOT: UP_TO_4, PICK: number})
                        joint.sets.append(set())
                        self.refuses(self.both(slot_rom(7), cert, joint), (OWN if how else PLACE) if owned else OWNER)

    def test_the_start_obeys_the_table(self):
        for zeros in ((), (PICK,)):
            joint = self.table([self.side([SLOT])])
            self.refuses(self.both(slot_rom(3), goal_cert(EVER, zeros), joint), OUTSIDE)


class SumTests(Case):
    """A limit on a sum that is too large for the numbers it is kept in."""

    def files(self, terms, weight, most, x, base):
        f = Frame()
        weights = [[(weight * v) & 0xFFFFFFFF if v < 2 else 0xFFFFFFFF for v in range(256)]]
        cap = {"caps": [(0, most)]}
        rows = [f.inner("one", 0x8040), f.inner("keep", 0x8042, a=exact(1)),
                f.inner("index", 0x8044, a=exact(1), cuts=[SLOT], **cap),
                f.inner("fill", 0x8046, a=exact(1), ones=[(CELL_X, x)], cuts=[CELL_X]), f.inner("back", 0x8048)]
        joint = f.forever(rows, [SLOT, base, base + 1], [{0, 1}], terms=[], weights=weights,
                          sums=[[(SLOT, 0)] * terms])
        return rom_of([0xA9, 1, 0x85, SLOT, 0xA6, SLOT, 0x95, base, 0x40]), joint

    def test_a_sum_that_would_wrap(self):
        cert = goal_cert(EVER, [SLOT])
        rom, joint = self.files(1, 5, 5, 2, 0x1D)
        self.accepts(self.both(rom, cert, joint), EVER)
        rom, _ = self.files(1, 5, 5, 2, 0x1F)
        self.assertEqual(frame_of_goal(rom, DONE, 10), FIRST_FRAME)
        for terms, weight in ((2, 1 << 31), (4, 1 << 30), (16, 1 << 28), (2, (1 << 32) - 1), (16, (1 << 32) - 1)):
            with self.subTest(terms=terms, weight=weight):
                rom, joint = self.files(terms, weight, terms * weight & 0xFFFFFFFF, 1, 0x1F)
                self.refuses(self.both(rom, cert, joint), PLACE)
                # The greatest limit there is. For one term it says nothing, and for more
                # of them too little for a store of 1.
                rom, joint = self.files(terms, weight, 0xFFFFFFFF, 1, 0x1F)
                self.refuses(self.both(rom, cert, joint), PLACE)


class ContractTests(Case):
    """A handler that calls a routine at $8080, with a contract for it. The goal is met
    only if the routine does what its contract keeps to itself."""

    def attack(self, good, bad, joint, reason, zeros=()):
        """joint for each program: the control has to be right, and the other one is
        refused for each of the reasons."""
        cert = goal_cert(EVER, zeros)
        self.accepts(self.both(good, cert, joint), EVER)
        self.assertIsNone(frame_of_goal(good, DONE, 10))
        self.assertEqual(frame_of_goal(bad, DONE, 10), FIRST_FRAME)
        self.refuses(self.both(bad, cert, joint), reason)

    def called(self, f):
        return {0x1F9: exact(0x42), 0x1FA: exact(0x80)}

    def test_a_store_that_is_not_marked(self):
        from tests.test_lift_joint import Contract

        def files(marks=(), puts=()):
            # The caller knows the byte, or with puts only that it is in the set of 0.
            f = Frame(facts=[(SLOT, 1)]) if puts else Frame({SLOT: exact(0)})
            call = self.called(f)
            rows = [f.inner("call", 0x8040), f.inner("in", 0x8080, ram=call, s=0xF8, call=2)]
            f.clock = iter(range(17000, 0, -100))
            rows += [f.inner("out", 0x8043), f.inner("one", 0x8045, ones=[(CELL_X, 1)]),
                    f.inner("fill", 0x8047, ones=[(CELL_X, 1)], cuts=[CELL_X], a=exact(1)), f.inner("back", 0x8049)]
            g = Frame()
            g.clock = iter((19000, 18900, 18000))
            inside = dict(ram=call, s=0xF8)
            sub = [g.inner("entry", 0x8080, **inside), g.inner("return", 0x8082, **inside)]
            k = Contract(sub[0], list(marks), [g.inner("exit", 0x8043)], sub, puts=list(puts))
            return f.forever(rows, [SLOT, 0x1F, 0x1F9, 0x1FA], others=[k])

        def rom(code):
            return rom_of([0x20, 0x80, 0x80, 0xA6, SLOT, 0xA9, 1, 0x95, 0x1F, 0x40], [code, SLOT, 0x60])

        good, bad = rom(0xA5), rom(0xE6)            # LDA SLOT or INC SLOT
        self.attack(good, bad, files(), WRITES, [SLOT])
        # Listed with a wrong set, or marked so that the caller knows nothing any more.
        self.attack(good, bad, files(puts=[(SLOT, 1)]), WRITES, [SLOT])
        self.refuses(self.both(bad, goal_cert(EVER, [SLOT]), files([SLOT])), CALL)

    def test_another_stack_pointer(self):
        from tests.test_lift_joint import Contract

        def files(inside_s):
            f = Frame()
            call = self.called(f)
            x = [(CELL_X, 2)]
            rows = [f.inner("call", 0x8040), f.inner("in", 0x8080, ram=call, s=0xF8, call=2)]
            f.clock = iter(range(17000, 0, -100))
            rows += [f.inner("out", 0x8043), f.inner("one", 0x8044, ones=[(CELL_X, 3)]),
                    f.inner("fill", 0x8046, ones=[(CELL_X, 3)], cuts=[CELL_X], a=exact(1)), f.inner("back", 0x8048)]
            g = Frame()
            g.clock = iter((19000, 18900, 18800, 18000))
            sub = [g.inner("entry", 0x8080, s=0xF8), g.inner("move", 0x8082, s=0xF8, ones=x, cuts=[CELL_X]),
                   g.inner("jump", 0x8083, s=inside_s)]
            k = Contract(sub[0], [], [g.inner("exit", 0x8043)], sub)
            return f.forever(rows, [0x2A, 0x1F9, 0x1FA], [{0xFA, 0xF0}, {0xFA}], others=[k])

        def rom(s):                 # LDX #s, TXS, JMP $8043 and there TSX, LDA #1, STA $30,X
            return rom_of([0x20, 0x80, 0x80, 0xBA, 0xA9, 1, 0x95, 0x30, 0x40], [0xA2, s, 0x9A, 0x4C, 0x43, 0x80])

        # The rows of the routine may tell the truth about it or not.
        cert, joint = goal_cert(EVER), files(0xFA)
        joint.sets[2] = {0xFA}
        self.accepts(self.both(rom(0xFA), cert, joint), EVER)
        self.assertEqual(frame_of_goal(rom(0xF0), DONE, 10), FIRST_FRAME)
        for s in (0xFA, 0xF0):
            joint = files(s)
            joint.sets[2] = {0xF0}
            self.refuses(self.both(rom(0xF0), cert, joint), PLACE)

    def test_a_routine_that_is_said_not_to_return(self):
        from tests.test_lift_joint import Contract

        def rom(low):               # interrupts off, and then a jump to itself, or back
            return rom_of([0x20, 0x80, 0x80, 0xA9, 1, 0x85, DONE, 0x40], [0xA9, 0, 0x8D, 0, 0x20, 0x4C, low, 0x80])

        f = Frame()
        call = self.called(f)
        rows = [f.inner("call", 0x8040), f.inner("in", 0x8080, ram=call, s=0xF8, call=2)]
        g = Frame()
        g.clock = iter((19000, 18900, 0, 18000))
        inside = dict(ram=call, s=0xF8)
        sub = [g.inner("entry", 0x8080, **inside), g.inner("off", 0x8082, a=exact(0), **inside),
               g.inner("spin", 0x8085, **inside, enabled=TB_FALSE)]
        joint = f.forever(rows, [0x1F9, 0x1FA], others=[Contract(sub[0], [], [], sub)])
        self.attack(rom(0x85), rom(0x43), joint, PLACE)

    def counting_down(self, goal, change=lambda main, sub: None):
        """The handler turns the interrupt off for good and calls a routine, which counts
        SLOT down to 0. A turn of its loop is a call of the same contract. Then 1 is stored."""
        from tests.test_lift_book import NOT_ZERO, ZERO
        from tests.test_lift_joint import Contract

        rom = rom_of([0xA9, 0, 0x8D, 0, 0x20, 0x20, 0x80, 0x80, 0xA9, 1, 0x85, goal, 0x4C, 0x4C, 0x80],
                     [0xC6, SLOT, 0xD0, 0xFC, 0x60])
        f = Frame()
        call, quiet = {0x1F9: exact(0x47), 0x1FA: exact(0x80)}, dict(wait=0, enabled=TB_FALSE)
        inside = dict(ram=call, s=0xF8, **quiet)
        rows = [f.inner("off", 0x8040), f.inner("store", 0x8042, a=exact(0)), f.inner("call", 0x8045, **quiet),
                f.inner("in", 0x8080, call=2, **inside), f.inner("out", 0x8048, **quiet),
                f.inner("fill", 0x804A, a=exact(1), **quiet), f.inner("spin", 0x804C, **quiet)]
        sub = [f.inner("entry", 0x8080, cuts=[SLOT], **inside), f.inner("more", 0x8082, p=NOT_ZERO, **inside),
               f.inner("enough", 0x8082, p=ZERO, **inside), f.inner("again", 0x8080, call=2, **inside),
               f.inner("return", 0x8084, **inside)]
        k = Contract(sub[0], [SLOT], [f.inner("exit", 0x8048, **quiet)], sub)
        change(rows, k)
        return rom, f.forever(rows, [SLOT, 0x1F9, 0x1FA, MISS], others=[k])

    def test_a_contract_that_calls_itself(self):
        cert = goal_cert(EVER)
        rom, joint = self.counting_down(MISS)
        self.accepts(self.both(rom, cert, joint), EVER)
        self.assertIsNone(frame_of_goal(rom, DONE, 10))
        self.assertEqual(frame_of_goal(self.counting_down(DONE)[0], DONE, 10), FIRST_FRAME)
        rom, joint = self.counting_down(DONE)
        self.refuses(self.both(rom, cert, joint), WRITES)

        # Now the routine is said not to return, and nobody looks at what comes after it.
        def gone(*names):
            def change(rows, k):
                k.exits, k.rows = [], [r for r in k.rows if r.name not in names]
                del rows[4:]
            return change

        for names in ((), ("return",), ("enough", "return"), ("more", "enough", "return"),
                      ("more", "enough", "again", "return")):
            with self.subTest(gone=names):
                rom, joint = self.counting_down(DONE, gone(*names))
                self.refuses(self.both(rom, cert, joint), PLACE)

    def test_a_contract_that_is_its_own_proof(self):
        """Its first row goes on through a contract from the same state, which is itself, or
        another one that does the same. No step is ever taken."""
        from tests.test_lift_joint import Contract

        cert = goal_cert(EVER)
        for count in (1, 2, 3):
            for exits in (0, 1):
                def change(rows, k):
                    first = k.entry         # with an exit it comes back at once, as it was
                    k.rows, k.exits = [replace(first, call=2 + (count > 1))], [replace(first)] if exits else []
                    others.extend(Contract(first, list(k.writes), k.exits, [replace(first, call=2 + (n + 1) % count)])
                                  for n in range(1, count))
                    del rows[4:]

                others = []
                rom, joint = self.counting_down(DONE, change)
                joint.sides[0].contracts += others
                with self.subTest(count=count, exits=exits):
                    self.refuses(self.both(rom, cert, joint), FIRST)

    def test_the_main_contract_as_its_own_proof(self):
        cert = goal_cert(EVER)
        for keep in (1, 2, 3, 99):
            rom, joint = self.counting_down(DONE)
            k = joint.sides[0].contracts[0]
            k.rows = k.rows[:keep]
            k.rows[0].call = 1
            self.refuses(self.both(rom, cert, joint), {1: FIRST, 2: PLACE, 3: TICK, 99: WRITES}[keep])

    def test_the_goal_only_in_the_middle(self):
        # INC and DEC of the goal byte. It is 1 between two instructions only, which
        # counts for the checker, whatever a console shows at the end of a frame.
        def files(byte, middle):
            f = Frame({MISS: exact(0)})
            rows = [f.inner("up", 0x8040), f.inner("down", 0x8042, ram={byte: middle}), f.inner("back", 0x8044)]
            return rom_of([0xE6, byte, 0xC6, byte, 0x40]), f.forever(rows, [byte])

        cert = goal_cert(EVER, [MISS])
        rom, joint = files(MISS, exact(1))
        self.accepts(self.both(rom, cert, joint), EVER)
        for middle, reason in ((exact(1), GOAL), ((0, 0), GOAL), ((0, 0xFE), GOAL), (exact(0), PLACE)):
            with self.subTest(middle=middle):
                rom, joint = files(DONE, middle)
                self.refuses(self.both(rom, cert, joint), reason)


class TimeTests(Case):
    """Files that say that the interrupt doesn't come, for a handler that meets the goal."""

    def files(self, goal=DONE):
        f = Frame()
        rows = [f.inner("begin", 0x8040), f.inner("store", 0x8042, a=exact(1)), f.inner("back", 0x8044)]
        return rom_of([0xA9, 1, 0x85, goal, 0x40]), f.forever(rows, [MISS, DONE])

    def test_no_interrupt(self):
        cert = goal_cert(EVER)
        rom, joint = self.files(MISS)
        self.accepts(self.both(rom, cert, joint), EVER)
        self.assertEqual(frame_of_goal(self.files()[0], DONE, 10), FIRST_FRAME)

        def gone(*names):
            def change(k):
                k.rows = [r for r in k.rows if r.name not in names]
            return change

        def put(name, **more):
            def change(k):
                for field, value in more.items():
                    setattr(k.row(name), field, value)
            return change

        for what, change, reason in (
            ("nothing", lambda k: None, PLACE),
            ("no handler", gone("begin", "store", "back"), INTERRUPT),
            ("no interrupt", gone("due", "begin"), PLACE),
            ("no late frame", gone("late"), TICK),
            ("frame far away", put("wait", wait=1000), PLACE),
            ("frame a cycle away", put("wait", wait=1), PLACE),
            ("frame as far as can be", put("wait", wait=0xFFFFFFFF), PLACE),
            ("interrupt off", put("wait", enabled=TB_FALSE), PLACE),
            ("not pending", put("due", pending=TB_FALSE), PLACE),
            ("always inhibited", put("due", inhibit=TB_TRUE), TICK),
            ("other stack", put("begin", s=0xFB), INTERRUPT),
            ("other place", put("begin", pc=0x8050), INTERRUPT),
            ("interrupts allowed", put("wait", p=(0, 0)), GOAL),     # the same reason is given for the flag
            ("goal is 0 after the store", put("back", g=LEVEL), PLACE),
        ):
            with self.subTest(what=what):
                rom, joint = self.files()
                change(joint.sides[0].contracts[0])
                self.refuses(self.both(rom, cert, joint), reason)

    def test_a_stack_that_wraps(self):
        """The interrupt pushes three bytes. With 2 in S they are at $0102 to $0100, and
        with 1 the last one is at $01FF, of which the file says that it stays 0."""
        def files(stack):
            f = Frame({0x1FF: exact(0)}, stack=stack)
            here = {"ram": {0x1FF: exact(0)}}
            rows = [f.inner("index", 0x8040, **here), f.inner("one", 0x8043, ones=[(CELL_X, 1)], **here),
                    f.inner("fill", 0x8045, ones=[(CELL_X, 1)], cuts=[CELL_X], a=exact(1), **here),
                    f.inner("back", 0x8047, **here)]
            joint = f.forever(rows, [0xFA, DONE], [{stack}])
            # LDX $01FF, LDA #1, STA $FA,X: with the flags in X, which are $26, it hits.
            return rom_of([0xAE, 0xFF, 0x01, 0xA9, 1, 0x95, 0xFA, 0x40], stack=stack), joint

        cert = goal_cert(EVER, [0x1FF])
        rom, joint = files(2)
        self.accepts(self.both(rom, cert, joint), EVER)
        self.assertIsNone(frame_of_goal(rom, DONE, 10))
        rom, joint = files(1)
        self.assertEqual(frame_of_goal(rom, DONE, 10), FIRST_FRAME)
        self.refuses(self.both(rom, cert, joint), INTERRUPT)

    def test_a_call_that_wraps(self):
        # The same for the second byte of a call: after the interrupt S is 2, or 0.
        def files(stack):
            f = Frame({0x1FF: exact(0)}, stack=stack)
            deep = {"s": (stack - 5) % 256, "ram": {0x1FF: exact(0)}}
            rows = [f.inner("call", 0x8040), f.inner("index", 0x8043, **deep),
                    f.inner("one", 0x8046, ones=[(CELL_X, 1)], **deep),
                    f.inner("fill", 0x8048, ones=[(CELL_X, 1)], cuts=[CELL_X], a=exact(1), **deep),
                    f.inner("pull", 0x804A, **deep), f.inner("pull 2", 0x804B, **{**deep, "s": (stack - 4) % 256}),
                    f.inner("back", 0x804C)]
            joint = f.forever(rows, [0xDE, DONE, 0x101, 0x102, 0x100], [{stack}])
            return rom_of([0x20, 0x43, 0x80, 0xAE, 0xFF, 0x01, 0xA9, 1, 0x95, 0xDE, 0x68, 0x68, 0x40], stack=stack), joint

        cert = goal_cert(EVER, [0x1FF])
        rom, joint = files(5)
        self.accepts(self.both(rom, cert, joint), EVER)
        self.assertIsNone(frame_of_goal(rom, DONE, 10))
        rom, joint = files(3)
        self.assertEqual(frame_of_goal(rom, DONE, 10), FIRST_FRAME)
        self.refuses(self.both(rom, cert, joint), WRITES)


# Name, code, the cycles that it takes at most, and what is known before it. The times are
# from https://www.nesdev.org/6502_cpu.txt (which counts the next fetch in for a branch),
# and for $4014 there are 513 or 514 more: https://www.nesdev.org/wiki/DMA
X_30, Y_30 = {"ones": [(CELL_X, 2)]}, {"y": exact(0x30)}
CLEAR_Z, SET_Z = {"p": (0x04, 0x06)}, {"p": (0x06, 0x06)}
TIMES = [
    ("NOP", "ea", 2, {}), ("LDA #", "a901", 2, {}), ("LDA zp", "a521", 3, {}), ("LDA zp,X", "b5f0", 4, X_30),
    ("LDA abs", "ad2100", 4, {}), ("LDA abs,X", "bd0002", 4, X_30), ("LDA abs,X over a page", "bdf002", 5, X_30),
    ("LDA abs,Y over a page", "b9f002", 5, Y_30), ("STA zp", "8521", 3, {}), ("STA abs", "8d2100", 4, {}),
    ("STA abs,X", "9d0002", 5, X_30), ("STA abs,X over a page", "9df002", 5, X_30), ("STA abs,Y", "990002", 5, Y_30),
    ("INC zp", "e621", 5, {}), ("INC zp,X", "f6f1", 6, X_30), ("INC abs", "ee2100", 6, {}), ("INC abs,X", "fe0002", 7, X_30),
    ("BNE not taken", "d000", 2, SET_Z), ("BNE taken", "d000", 3, CLEAR_Z), ("JMP", "4c4380", 3, {}),
    ("STA $4014", "8d1440", 4 + 514, {}), ("STA $0014 mirror", "8d1408", 4, {}), ("BIT $2002", "2c0220", 4, {}),
]


class ClockTests(Case):
    """How long an instruction takes. A row says how many cycles there are at least until
    the next frame, so a file with a time that is too short hides an interrupt."""
    # At least so many cycles in a frame: https://www.nesdev.org/wiki/Cycle_reference_chart
    # An interrupt takes 7 of them.
    FRAME = 29780

    def test_each_instruction(self):
        cert = goal_cert(EVER)
        for name, code, cycles, know in TIMES:
            code = bytes.fromhex(code)
            for less in (0, 1):
                with self.subTest(name=name, less=less):
                    f = Frame()
                    deep = {k: v for k, v in know.items() if k != "p"}
                    rows = [f.inner("step", 0x8040, wait=10000, **know),
                            f.inner("back", 0x8040 + len(code), wait=10000 - cycles + less, **deep)]
                    joint = f.forever(rows, [MISS, 0x14, *range(0x200, 0x330)], [{0x30}])
                    # The first row takes what the interrupt leaves, and the control sets it up.
                    before = {"ones": b"\xA2\x30", "y": b"\xA0\x30"}.get(next(iter(deep), None), b"")
                    if before or "p" in know:
                        rows = self.led_in(f, before, know, code, cycles - less)
                        joint = f.forever(rows, [MISS, 0x14, *range(0x200, 0x330)], [{0x30}])
                        before = before or (b"\xA9\x00" if know is SET_Z else b"\xA9\x01")
                        code = code if name != "JMP" else code
                    result = self.both(rom_of(before + code + b"\x40"), cert, joint)
                    self.refuses(result, PLACE) if less else self.accepts(result, EVER)

    def led_in(self, f, before, know, code, cycles):
        at = 0x8042
        hold = {k: v for k, v in know.items() if k != "p"}
        cut = {"cuts": [CELL_X]} if "ones" in know else {}
        return [f.inner("lead", 0x8040, wait=11000), f.inner("step", at, wait=10000, **know, **cut),
                f.inner("back", at + len(code), wait=10000 - cycles, **hold)]

    def long_handler(self, copies, nops):
        """It counts how deep it is, and stores 1 that far behind $1E. If the next interrupt
        comes before it is done the depth is 2, and that is the goal."""
        from tests.test_liftcheck import make_rom
        from tests.round7_helpers import main_code

        body = bytes([0xE6, SLOT, 0xA6, SLOT, 0xA9, 1, 0x95, 0x1E]) + bytes([0x8D, 0x14, 0x40]) * copies
        return make_rom(main_code(), body + b"\xEA" * nops + bytes([0xC6, SLOT, 0x40]))

    def long_file(self, copies, nops, first):
        f, left, pc = Frame({SLOT: exact(0)}), first, 0x8040
        rows, one = [], {SLOT: exact(1)}
        f.clock = itertools.repeat(0)       # every row has its own time here

        def add(name, size, time, ram=(), **more):
            nonlocal left, pc
            rows.append(f.inner(name, pc, ram=ram, wait=max(0, left), **more))
            pc, left = pc + size, left - time

        add("deeper", 2, 5)
        add("depth", 2, 3, one)
        add("one", 2, 2, one, ones=[(CELL_X, 2)])
        add("mark", 2, 4, one, ones=[(CELL_X, 2)], cuts=[CELL_X], a=exact(1))
        for k in range(copies):
            add(f"copy {k}", 3, 518, one, a=exact(1))
        for k in range(nops):
            add(f"nop {k}", 1, 2, one, a=exact(1))
        add("done", 2, 5, one)
        add("back", 1, 6)
        return f.forever(rows, [SLOT, 0x1F], [{1}])

    def longest(self, good, low, high):
        """The greatest number for which good is true: it is for low and not for high."""
        while high - low > 1:
            middle = (low + high) // 2
            low, high = (middle, high) if good(middle) else (low, middle)
        return low

    def test_a_handler_as_long_as_a_frame(self):
        cert = goal_cert(EVER, [SLOT])

        def right(copies, nops, first):
            return check(self.long_handler(copies, nops), cert, self.long_file(copies, nops, first)).returncode == 0

        self.assertTrue(right(0, 0, 20000))
        first = self.longest(lambda n: right(0, 0, n), 20000, 40000)
        self.assertLessEqual(first, self.FRAME - 7)
        copies = (first - 100) // 518
        nops = self.longest(lambda n: right(copies, n, first), 0, 400)
        print(f"wait={first} copies={copies} nops={nops}", flush=True) if FuzzTests.SECONDS > 1 else None
        # The checker says that the next interrupt never comes in time, and it only counts on
        # 20,000 cycles for a frame. A handler of 29,900 is too long for the console too.
        for offset in (0, 1, 2, 255):
            with self.subTest(offset=offset):
                args = ("--power-on-dot-offset", offset)
                self.assertIsNone(frame_of_goal(self.long_handler(copies, nops), DONE, 120, *args))
                self.assertIsNotNone(frame_of_goal(self.long_handler(57, 190), DONE, 120, *args))
        for wait in (first, 29000, 29999, 40000):
            self.assertFalse(right(57, 190, wait))


class EdgeTests(Case):
    """Bytes at the edges of the blocks that a state keeps its memory in."""
    PLACES = (0, 1, 7, 8, 15, 16, 31, 32 + 3, 63, 64, 127, 128, 255, 256, 257, 0x1DF, 0x1E0, 0x1FE, 0x1FF, 0x200, 0x3FF,
              0x400, 0x5FF, 0x600, 0x7DF, 0x7E0, 0x7FE, 0x7FF)

    def files(self, c, known, mirror=0):
        """LDX c, and a store of 1 that far behind $21. With 255 in the byte it hits $20."""
        f = Frame({c: exact(0)})
        rows = [f.inner("index", 0x8040), f.inner("one", 0x8043, ones=[(CELL_X, 1)]),
                f.inner("fill", 0x8045, ones=[(CELL_X, 1)], cuts=[CELL_X], a=exact(1)), f.inner("back", 0x8047)]
        joint = f.forever(rows, [MISS])
        k = joint.sides[0].contracts[0]
        if not known:
            for r in (k.entry, k.rows[0]):
                r.ram.pop(c, None)
        return rom_of([0xAE, c & 255, c >> 8 | mirror << 3, 0xA9, 1, 0x95, MISS, 0x40]), joint

    def test_a_byte_that_nobody_knows(self):
        for c in self.PLACES:
            for mirror in (0, 3):
                with self.subTest(byte=hex(c), mirror=mirror):
                    rom, joint = self.files(c, True, mirror)
                    self.accepts(self.both(rom, goal_cert(EVER, [c]), joint), EVER)
                    self.refuses(self.both(rom, goal_cert(EVER), joint), DOOR)
                    rom, joint = self.files(c, False, mirror)
                    self.refuses(self.both(rom, goal_cert(EVER, [c]), joint), PLACE)
                    self.refuses(self.both(rom, goal_cert(EVER), joint), PLACE)

    def test_a_store_that_can_go_far(self):
        """STA $07F0,X with any X gets round to the start of the memory, and to $20."""
        def files(x):
            f = Frame()
            ones = [(CELL_X, x)] if x else []
            rows = [f.inner("index", 0x8040), f.inner("one", 0x8042, ones=ones),
                    f.inner("fill", 0x8044, ones=ones, cuts=[CELL_X] if x else [], a=exact(1)), f.inner("back", 0x8047)]
            return f.forever(rows, [MISS, *range(0x7F0, 0x800)], [set(range(16)), {0x30}, set(range(0x30))])

        def rom(x):
            return rom_of([0xA2, x, 0xA9, 1, 0x9D, 0xF0, 0x07, 0x40])

        cert = goal_cert(EVER)
        self.accepts(self.both(rom(0x0F), cert, files(2)), EVER)
        self.assertEqual(frame_of_goal(rom(0x30), DONE, 10), FIRST_FRAME)
        self.refuses(self.both(rom(0x30), cert, files(2)), PLACE)
        for x in (None, 0, 3, 4):
            with self.subTest(x=x):
                self.refuses(self.both(rom(0x30), cert, files(x)), PLACE if x == 4 else WRITES)


class StepTests(Case):
    """A price of nothing for a frame. Then every bound would fit the same files."""

    def test_a_frame_for_nothing(self):
        rom = rom_of(once_handler(b""))
        for per, right in ((1, True), (0, False)):
            f = Frame(per=per)
            joint = f.once([f.inner("begin", 0x8040)], [], per)
            for bound in (1, 2, 1000):
                with self.subTest(per=per, bound=bound):
                    result = self.both(rom, goal_cert(bound), joint)
                    if right and bound == 1:
                        self.accepts(result, 1)
                    else:
                        self.refuses(result, LINK)


@functools.lru_cache(None)
def false_opening():
    """opening() of tests/test_lift_gate.py with one frame more for each row. As the start
    of a segment it is right: nobody has said yet what comes after the first count."""
    dag, targets = lift.build_pad0_bit_dag(start_targets=[2, 3], no_start_targets=[1, 2])
    rows = [lift.power_on_member(h=6, targets=[1, 2], started=lift.TB_FALSE),
            lift.nmi_entry_member(6, 0, [], started=lift.TB_FALSE, input_root=0, idle_pc=0x8014),
            lift.nmi_entry_member(5, 0, [], input_root=0, idle_pc=0x8014),
            lift.nmi_entry_member(4, 1, [4], idle_pc=0x8014)]
    for r in rows:
        r["ram"][2:2] = gate.CLEAR
    return lift.pack_cert(6, [(gate.DONE, 1, 0xFF)], [*rows, lift.all_states_member()], wait_for_start=True,
                          all_states_idx=4, require_dmc_silent=True, max_nodes=16384, input_nodes=dag,
                          extra_targets=targets)


class SegmentCase(unittest.TestCase):
    """gated_game(5): the goal is met in the fifth frame with Start, and not before. The
    control says 5, and the false claim 6, with one frame more left from a count of 1."""

    def segment(self, args, files, more=1, rom=None):
        """more is by how many frames the claim is too high."""
        rest = [a if a != "5" else str(5 + more) for a in batch.CheckpointTests.args]
        rest += ["--via-delay", "2", "--remaining", str(3 + more), *args]
        return run_files(rom or batch.gated_game(n=5), false_opening() if more else gate.opening(), rest, **files)

    def refused(self, result, reason=""):
        self.assertEqual((result.returncode, result.stdout), (1, ""), "ACCEPTED A FALSE BOUND: " + result.stdout)
        self.assertTrue(result.stderr.startswith("rejected: "), result.stderr)
        self.assertIn(reason, result.stderr)

    def accepted(self, result, bound=5):
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertTrue(result.stdout.startswith(f"segment lower={bound} before={bound} "), result.stdout)


class TrueAnswerTests(SegmentCase):
    def test_the_game(self):
        import re

        pads = bytes(10) + bytes((8, 0)) * 8
        for rom in (batch.gated_game(n=5), ring.relapse_game(n=5)):
            with tempfile.TemporaryDirectory() as folder:
                for name, data in (("rom", rom), ("pads", pads)):
                    with open(os.path.join(folder, name), "wb") as f:
                        f.write(data)
                p = subprocess.run([lift.LIFTCHECK, "reach", os.path.join(folder, "rom"), os.path.join(folder, "pads"),
                                    "0001&FF=01"], text=True, capture_output=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(re.search(r" billed=(\d+)", p.stdout).group(1), "5", p.stdout)

    def test_the_opening_alone(self):
        # It is accepted as the start of a segment for 6 frames, and by itself not at all.
        rom = batch.gated_game(n=5)
        self.refused(run_files(rom, false_opening(), []))
        args = [a if a != "5" else "6" for a in batch.CheckpointTests.args] + ["--via-delay", "2"]
        got = run_files(rom, false_opening(), args)
        self.assertEqual((got.returncode, got.stderr), (0, ""))
        self.assertTrue(got.stdout.startswith("via before=6 "), got.stdout)


class GateTests(SegmentCase):
    def setUp(self):
        self.gates = [gate.Gate([gate.start(k)]) for k in (1, 2, 3)]
        self.books = [gate.section(1, 2), gate.section(2, 3), gate.section(3)]
        for k, b in enumerate(self.books):
            b.bonds = [(gate.name(k), [0], [gate.name(k + 1) if k < 2 else gate.END])]
        self.enters = ((gate.START, gate.name(0)),)
        self.rows = (gate.member(1, 4), gate.goal_member())
        self.rom = None

    def go(self, more=1, extra=()):
        """extra are options that come first."""
        files = {"t": gate.table(*(self.rows if more else (gate.member(1, 3), gate.goal_member()))),
                 "g": gate.pack_gates(self.gates, self.enters)}
        args = ["--segment", "t", *extra, "--gates", "0", "g"]
        for i, b in enumerate(self.books):
            files[f"b{i}"] = pack_joint(b)
            args += ["--gate-joint", f"b{i}"]
        return self.segment(args, files, more, self.rom)

    def claims(self, *more):
        for g, m in zip(self.gates, more):
            g.claim = gate.CLAIM + m

    def test_the_claims(self):
        many = ("--threads", "3")
        self.accepted(self.go(0))
        self.accepted(self.go(0, many))
        self.refused(self.go(), f"gate=0 row=0: {gate.PRICE}")
        for more, where in (((1, 0, 0), "gate=0 row=0"), ((1, 1, 0), "gate=1 row=0"), ((1, 1, 1), "gate=2 row=0"),
                            ((1, 2, 3), "gate=2 row=0"), ((3, 2, 1), "gate=0 row=0")):
            with self.subTest(more=more):
                self.claims(*more)
                self.refused(self.go(), f"{where} exit=0: {gate.PRICE}")
                self.refused(self.go(1, many), f"{where} exit=0: {gate.PRICE}")

    def test_a_gate_that_is_left_out(self):
        # The last claim is too high, and whoever would have to show it isn't asked.
        self.claims(1, 1, 1)
        last = self.books.pop()
        self.refused(self.go(), f"gate=2 row=0: {gate.UNSERVED}")
        last.bonds = []
        self.books.append(last)
        self.refused(self.go(), f"gate=2 row=0: {gate.UNSERVED}")
        self.gates.pop()
        self.books.pop()
        self.refused(self.go(), f"gate=1 row=0 exit=0: {gate.NO_ROW}")

    def test_numbers_at_the_edges(self):
        self.claims(1, 1, 1)
        self.books.pop()
        self.gates.pop()
        for to in (gate.name(1, 1), gate.name(1, 65535), gate.name(2), gate.name(0, 65535), gate.name(2) - 1,
                   gate.name(32767, 65535), 0xFFFFFFFF, 0xFFFF0000):
            with self.subTest(to=hex(to)):
                self.books[1].bonds = [(gate.name(1), [0], [to])]
                self.refused(self.go(), f"gate=1 row=0 exit=0: {gate.NO_ROW}")
        for to in (0x7FFFFFFF, 3, 65536):
            with self.subTest(to=hex(to)):
                self.books[1].bonds = [(gate.name(1), [0], [to])]
                self.refused(self.go(), f"gate=1 row=0 exit=0: {gate.MEMBER}")
        # The row for every state, which may also be one before Start, and costs nothing.
        self.books[1].bonds = [(gate.name(1), [0], [0])]
        self.refused(self.go(), f"gate=1 row=0 exit=0: {gate.MEMBER}")

    def test_numbers_of_gates_without_gates(self):
        # The same numbers in the book of a table that has no gates.
        for to in (gate.name(0), gate.name(1), gate.name(0, 65535), 0xFFFFFFFF, 0x7FFFFFFF):
            book = gate.section(1, 2)
            book.bonds = [(gate.START, [0], [to])]
            files = {"t": gate.table(*self.rows), "own": pack_joint(book)}
            with self.subTest(to=hex(to)):
                self.refused(self.segment(["--segment", "t", "--segment-joint", "own"], files), LINK)

    def test_a_contract_that_takes_no_step(self):
        # Its exit is its entry, and it goes to the row of the gate that it serves, or two
        # of them go round. If that were a proof, any claim would be right.
        for keep in (0, 1, 99):
            for round_trip in (False, True):
                with self.subTest(keep=keep, round_trip=round_trip):
                    self.setUp()
                    self.gates = [gate.Gate([gate.start(1)], claim=gate.CLAIM + 50) for _ in range(1 + round_trip)]
                    self.books = []
                    for k in range(1 + round_trip):
                        b = gate.section(1, 2)
                        c = b.sides[0].contracts[0]
                        c.exits, c.rows = [replace(c.entry)], c.rows[:keep]
                        b.bonds = [(gate.name(k), [0], [gate.name(k ^ round_trip)])]
                        self.books.append(b)
                    self.refused(self.go(), {0: EMPTY, 1: PLACE, 99: INTERRUPT}[keep])

    def test_a_circle_whose_claims_grow(self):
        """Two gates that lead to each other, on the game that falls back. Each may ask for
        a frame more than the one before it, but not all the way round."""
        from tests.test_lift_gate import CircleTests

        circle = CircleTests("test_accepted")
        circle.setUp()
        self.gates, self.books, self.rom = circle.gates, circle.books, ring.relapse_game(n=5)
        self.accepted(self.go(0))
        for more in ((1, 1), (1, 2), (2, 1), (0, 1), (50, 50)):
            with self.subTest(more=more):
                self.claims(*more)
                self.refused(self.go(), f": {gate.PRICE}")
        # A frame more at every turn is the same as a row whose price is one less.
        self.claims(1, 1)
        for g in self.gates:
            for r in g.rows:
                r.g -= 1
        self.refused(self.go(), f": {gate.PRICE}")

    def test_a_gate_that_nobody_can_be_in(self):
        """With an empty set in its table a gate has no states, and any claim is right
        there. So nobody may come in."""
        self.gates[2].sets.append(set())
        self.gates[2].kinds = {**self.gates[2].kinds, gate.P: 3}
        self.claims(1, 1, 1)
        self.refused(self.go(), f"gate=1 row=0 exit=0 byte=$0030: {gate.TABLE}")
        for number in (9, 0x00FFFFFF, 0xFFFFFFFF):
            self.gates[2].kinds[gate.P] = number
            self.refused(self.go(), f"gate=1 row=0 exit=0 byte=$0030: {gate.TABLE}")
        for number in (3, 9):
            self.setUp()
            self.claims(100, 0, 0)
            self.gates[0].sets.append(set())
            self.gates[0].kinds = {**self.gates[0].kinds, gate.P: number}
            self.refused(self.go(), "gate=0 row=0")

    def test_the_step_in_the_files(self):
        for g in self.gates:
            g.claim += 1
        for pers in itertools.product((0, 1, 2), repeat=2):
            for g in self.gates:
                g.per = pers[0]
            for b in self.books:
                b.per = pers[1]
            with self.subTest(gates=pers[0], books=pers[1]):
                self.refused(self.go(), TICK if pers[1] == 0 else gate.PRICE if pers[0] == pers[1] else gate.STEP)
        # Nothing for a frame in all of the files, and a claim that fits the way in.
        for g in self.gates:
            g.per, g.claim = 0, 11
        for b in self.books:
            b.per = 0
            for k in b.sides[0].contracts:
                for r in {id(r): r for r in (k.entry, *k.exits, *k.rows)}.values():
                    r.g = 10
        for g in self.gates:
            g.rows[0].g = 10
        self.refused(self.go(), f"gate=2 row=0 exit=0: {gate.PRICE}")

    def test_two_ways_in_for_one_member(self):
        self.claims(1, 1, 0)
        for enters in (((1, gate.name(0)), (1, gate.name(2))), ((1, gate.name(2)), (1, gate.name(0)))):
            self.enters = enters
            self.refused(self.go(), f"gate=1 row=0 exit=0: {gate.PRICE}")

    def test_the_wrong_book_beside_the_right_one(self):
        # The last row is served twice, once by a book that has a false price.
        self.claims(1, 1, 1)
        wrong = gate.section(3)
        for r in wrong.sides[0].contracts[0].exits:
            r.g += 1
        wrong.bonds = self.books[2].bonds
        self.books.append(wrong)
        self.refused(self.go(), f"gate=2 row=0 exit=0: {gate.PRICE}")
        self.books = [*self.books[:2], wrong, self.books[2]]
        self.refused(self.go(), PLACE)
        self.books.pop()
        self.refused(self.go(), PLACE)

    def test_a_table_for_another_goal(self):
        from tests.test_lift_v3 import pack_cert_v3, pot_v3

        def files(goals, silent=True, wait=True, prg_len=16384):
            rows = [lift.all_states_member(), *self.rows]
            t = pack_cert_v3(0, goals, rows, [pot_v3()] * 3, all_states_idx=0, wait_for_start=wait,
                             require_dmc_silent=silent, max_nodes=8, prg_len=prg_len)
            return {"t": t, "own": pack_joint(book)}

        book = gate.section(1)
        book.bonds = [(gate.START, [0], [gate.END])]
        args = ["--segment", "t", "--segment-joint", "own"]
        # Here the exit is the goal, so the book itself can't be right for a frame more.
        self.refused(self.segment(args, files([(1, 1, 0xFF)])), LINK)
        for goals in ([(1, 2, 0xFF)], [(1, 1, 0xFF), (0x30, 1, 0xFF)], [(1, 1, 0xFE)], [(1, 0, 0)], [(0x801, 1, 0xFF)]):
            with self.subTest(goals=goals):
                self.refused(self.segment(args, files(goals)))
        for more in ({"silent": False}, {"wait": False}, {"prg_len": 32768}):
            with self.subTest(more=more):
                self.refused(self.segment(args, files([(1, 1, 0xFF)], **more)))


class HandTests(SegmentCase):
    """Tables that hand over to each other, with one frame more than there is."""

    def go(self, tables, hands, more=1, front=(), rom=None, books=None):
        files, args = {f"t{k}": t for k, t in enumerate(tables)}, [*front]
        for k in range(len(tables)):
            args += ["--segment" if k == 0 else "--also", f"t{k}"]
            if books and books.get(k) is not None:
                files[f"j{k}"] = books[k]
                args += ["--segment-joint" if k == 0 else "--also-joint", f"j{k}"]
        for h in hands:
            args += ["--hand", *h.split()]
        return self.segment(args, files, more, rom or ring.relapse_game(n=5))

    def test_a_hand_that_leads_elsewhere(self):
        self.accepted(self.go([ring.early(), ring.late()], ("0 1 1 1", "1 1 0 1"), 0))
        # The first table asks for a frame more, and so does its exit.
        tables = [ring.early(4, 2), ring.late(1, 4)]
        for hands in (
            ("0 1 1 1", "1 1 0 1"),
            ("0 1 0 3", "1 1 0 1"),                     # to itself
            ("0 1 1 3", "1 1 0 3"),                     # from exit to exit
            ("0 1 1 0", "1 1 0 1"),                     # to the row that takes everything
            ("0 1 1 4", "1 1 0 1"),                     # past the end
            ("0 1 1 4294967295", "1 1 0 1"),
            ("0 1 2 1", "1 1 0 1"),                     # no such table
            ("0 1 0 1", "1 1 1 1"),
            ("0 2 1 1",), ("0 1 1 1", "0 1 1 1"),       # more than there are exits
            ("1 1 0 1",), ("0 1 1 1",), (),             # and fewer
            ("0 0 1 1", "1 1 0 1"),
            ("0 4 1 0", "1 4 0 0"),                     # every row an exit
            ("0 3 1 1", "1 1 0 1"),
            ("0 4294967295 1 1",), ("0 4294967296 1 1",), ("0 18446744073709551615 1 1",),
        ):
            with self.subTest(hands=hands):
                self.refused(self.go(tables, hands), "hand" if "967296" not in str(hands) and "551615" not in str(hands)
                             else "integer out of range")

    def test_one_file_twice(self):
        for t in (ring.early(4, 2), ring.early(4, 4), ring.early(4, 3)):
            for hands in (("0 1 1 1", "1 1 0 1"), ("0 1 1 3", "1 1 0 3"), ("0 1 1 2", "1 1 0 2"), ("0 1 0 3", "1 1 1 3")):
                with self.subTest(hands=hands):
                    self.refused(self.go([t, t], hands), "[handoff ")

    def test_options_in_another_order(self):
        # The hands first, and then the tables they are about.
        true, false = [ring.early(), ring.late()], [ring.early(4, 2), ring.late(2, 4)]
        front = ("--hand", "0", "1", "1", "1", "--hand", "1", "1", "0", "1")
        first = self.go(true, (), 0, front)
        self.assertIn(first.returncode, (0, 1))
        self.refused(self.go(false, (), 1, front))
        self.refused(self.go(false, ("0 1 1 1", "1 1 0 1"), 1, front))

    def test_books_for_two_tables(self):
        """Counts 1 and 2 in one table, and 3 on in the other, both by books. The frame too
        many can be in either of them, or in the exit between."""
        from tests.test_lift_joint import turns_of

        def files(one, out, two):
            def book(first, last):
                b = turns_of(first, last)
                b.bonds = [(1, [0], [2])]
                return pack_joint(b)

            def table(count, h, last=None, out=0):
                end = gate.goal_member() if last is None else dict(
                    lift.nmi_entry_member(out, last, [], idle_pc=0x8014), kind=lift.KIND_UNTIL_PC, stop_pc=0)
                return gate.table(lift.nmi_entry_member(h, count, [0], idle_pc=0x8014), end)

            return [table(1, one, 3, out), table(3, two)], {0: book(1, 3), 1: book(3, None)}

        rom = batch.gated_game(n=5)
        for numbers, why in (((3, 1, 1), None), ((4, 1, 1), LINK), ((4, 2, 1), "[handoff "), ((4, 2, 2), LINK),
                             ((4, 3, 1), "[handoff "), ((3, 1, 1), "[prefix coverage ")):
            more = int(why is not None)
            with self.subTest(numbers=numbers, more=more):
                tables, books = files(*numbers)
                got = self.go(tables, ("0 1 1 1",), more, rom=rom, books=books)
                self.refused(got, why) if more else self.accepted(got)
        # The books of the two tables changed over.
        tables, books = files(3, 1, 1)
        self.refused(self.go(tables, ("0 1 1 1",), 0, rom=rom, books={0: books[1], 1: books[0]}), DOOR)

    def test_a_first_table_for_another_goal(self):
        """The table is right as it stands: 2 is never in the goal byte. But it is asked
        about 1."""
        def table(top, goal):
            rows = [ring.node(max(0, top - k), 1 + k, [1 + k, 2 + k]) for k in range(4)]
            return ring.table(*rows, gate.goal_member(), goals=((1, goal, 255),))

        rom = batch.gated_game(n=5)
        self.accepted(self.go([table(3, 1)], (), 0, rom=rom))
        self.refused(self.go([table(4, 1)], (), rom=rom), "[step table=0 row=4 ")
        self.refused(self.go([table(4, 2)], (), rom=rom), "checkpoint or target mismatch")


# What the random changes start from: a program, a certificate that asks for too much, and
# a file that is right for a bound that is one lower, or wrong in one place.
def false_starts():
    from tests.test_lift_joint import FRAMES, make_cert, make_joint, program
    from tests.test_lift_terms import FAR_FRAMES, TermCase, walk_joint, walk_program

    yield "turns", program(), make_cert(FRAMES + 1), make_joint()
    yield "walk", walk_program(), make_cert(FAR_FRAMES + 1, TermCase.ZEROS), walk_joint()
    case = HiddenPriceTests("test_a_byte_of_the_price_rises")
    rom, joint = case.once(bytes([0xE6, TERM]), TERM, 1, 1)
    yield "price", rom, goal_cert(2, [TERM]), joint
    owner = OwnerTests("test_one_book")
    yield "owner", slot_rom(7), goal_cert(EVER, owner.ZEROS), owner.table([owner.side(blind=True), owner.side([SLOT])])


def rows_of(joint):
    return list({id(r): r for h in joint.sides for k in h.contracts for r in (k.entry, *k.exits, *k.rows)}.values())


def change_one(joint, rng):
    """One change that somebody who wants a false file could try."""
    r, others = rng.choice(rows_of(joint)), rows_of(joint)
    k = rng.choice([k for h in joint.sides for k in h.contracts])
    n = rng.randrange(18)
    if n == 0:
        r.g = max(0, r.g + rng.choice((-2, -1, 1, 2)))
    elif n == 1 and r.ram:
        r.ram = {a: v for a, v in r.ram.items() if a != rng.choice(list(r.ram))}
    elif n == 2:
        r.ram = {**r.ram, rng.choice((*r.ram, DONE, SLOT, TERM)): exact(rng.choice((0, 1, 2, 3, 255)))}
    elif n == 3 and r.ones:
        r.ones = [u for u in r.ones if rng.random() < 0.5]
    elif n == 4:
        r.ones = [*r.ones, (rng.choice((TERM, SLOT, DONE, 0x800, 0x801, 0x802)), rng.randrange(len(joint.sets)))]
    elif n == 5:
        r.cuts = [] if r.cuts else [rng.choice((TERM, SLOT, 0x800, 0x801))]
    elif n == 6:
        r.wait = rng.choice((0, 1, 1000, 29000, 0xFFFFFFFF))
    elif n == 7:
        name = rng.choice(("enabled", "vblank", "pending", "inhibit"))
        setattr(r, name, rng.randrange(3))
    elif n == 8:
        r.p = rng.choice(((0, 0), (4, 4), (0, 1), (1, 1), (0, 2), (2, 2)))
    elif n == 9:
        r.s = (r.s + rng.choice((-3, -2, -1, 1, 2, 3))) % 256
    elif n == 10:
        o = rng.choice(others)
        r.g, r.ram, r.ones, r.twos = o.g, dict(o.ram), list(o.ones), list(o.twos)
    elif n == 11 and k.rows:
        k.rows.pop(rng.randrange(len(k.rows)))
    elif n == 12 and k.rows:
        k.rows.insert(rng.randrange(len(k.rows) + 1), deepcopy(rng.choice(k.rows)))
    elif n == 13 and k.rows:
        rng.choice(k.rows).call = rng.randrange(4)
    elif n == 14 and k.writes:
        k.writes.pop(rng.randrange(len(k.writes)))
    elif n == 15:
        k.exits.append(deepcopy(rng.choice(others))) if rng.random() < 0.5 else k.exits.clear()
    elif n == 16:
        joint.kinds = {**joint.kinds, rng.choice((TERM, SLOT, DONE, 0x12)): rng.randrange(len(joint.sets))}
    elif n == 17:
        h = rng.choice(joint.sides)
        h.cells = h.cells ^ {rng.choice((*joint.kinds, SLOT))}


class CompactTests(Case):
    """Compact files that are cut, longer than they should be, or have wrong counts, sizes
    and orders. The claim is false from the start, and none of them may make it true."""

    def ask(self, rom, cert, data, threads=(None,)):
        for n in threads:
            args = () if n is None else ("--threads", str(n))
            result = check(rom, cert, data, *args)
            self.refuses(result, "")

    def test_every_cut(self):
        for name, rom, cert, joint in false_starts():
            for form in (pack_joint, pack_compact):
                whole = form(joint)
                with self.subTest(name=name, form=form.__name__):
                    step = 1 if name == "price" and form is pack_compact else 13
                    for n in {0, 4, 8, 9, 12, *range(max(0, len(whole) - 2000), len(whole), step)}:
                        self.ask(rom, cert, whole[:n])
                    for more in (b"\0", b"\1", bytes(8), b"\xff" * 9, whole[-40:], whole):
                        self.ask(rom, cert, whole + more, (None, 2))

    def test_a_true_file_that_is_cut(self):
        """The same with a true claim, which the certificate doesn't show by itself. What is
        missing reads as 0, so a file may lack zeros at the end of an old listing, which says
        the same. Any other cut is refused, and of a compact file every one, since a listing
        says how long it is. (Bytes after the end are not looked at in either form.)"""
        f = Frame(terms=[(TERM, steps(0, 1))], known={TERM: exact(0)})
        joint = f.once([f.inner("begin", 0x8040)], [], 1)
        rom, cert = rom_of(once_handler(b"")), goal_cert(1, [TERM], nodes=4)
        for form in (pack_joint, pack_compact):
            whole = form(joint)
            self.accepts(check(rom, cert, whole), 1)
            for n in range(len(whole) - 700, len(whole)):
                same = form is pack_joint and not any(whole[n:])
                self.assertEqual(check(rom, cert, whole[:n]).returncode == 0, same, (form.__name__, n))

    def test_counts_and_sizes_of_listings(self):
        """Each listing says how many rows and how many bytes it has. By the sizes the
        threads find their parts."""
        for name, rom, cert, joint in false_starts():
            parts = compact_book.compact_parts(pack_joint(joint))
            front, rows = b"".join(v for k, v in parts.items() if k != "rows"), parts["rows"]
            places, at = [], 0
            while at < len(rows):
                places.append(at)
                at += 8 + struct.unpack_from("<I", rows, at + 4)[0]
            sizes = [struct.unpack_from("<II", rows, at) for at in places]
            for k, at in enumerate(places):
                count, size = sizes[k]
                rest = len(rows) - at - 8
                for c, z in ((0, 0), (0, size), (count - 1, size), (count + 1, size), (0xFFFFFFFF, size), (count, 0),
                             (count, size - 1), (count, size + 1), (count, rest), (count, rest + 1), (count, 0xFFFFFFFF),
                             (count, 0xFFFFFFF8), (count, -at - 8 & 0xFFFFFFFF), (1, size), (1, 0), sizes[k - 1]):
                    with self.subTest(name=name, listing=k, count=c, size=z):
                        data = front + rows[:at] + struct.pack("<II", c & 0xFFFFFFFF, z & 0xFFFFFFFF) + rows[at + 8:]
                        if (c, z) != (count, size):
                            self.ask(rom, cert, data, (None, 1, 2, 3, 16))

    def test_changes_out_of_order(self):
        """Lists of changes backwards, twice, or for a place that is not there."""
        old = compact_book.changes

        def backwards(was, new):
            return old(was, list(reversed(new)))

        def doubled(was, new):
            return old(was, [u for u in new for _ in range(2)])

        def far(was, new):
            count, out = old(was, new)
            return count + 1, out + compact_book.number(4 * 1000 + 1)

        def none(was, new):
            count, out = old(was, new)
            return (count, out[:-1] + bytes([out[-1] ^ 1])) if out else (0, b"")

        for way in (backwards, doubled, far, none):
            for name, rom, cert, joint in false_starts():
                with self.subTest(way=way.__name__, name=name), mock.patch.object(compact_book, "changes", way):
                    data = compact_book.compact(pack_joint(joint))
                    self.ask(rom, cert, data, (None, 2))

    def test_a_split_into_many_states(self):
        """What the random changes ran into: a row that splits on bytes that nobody knows. It
        costs memory and time, and it is no way to get anything accepted."""
        f = Frame()
        rom = rom_of(b"\xA5\x40\x40")
        for cuts in ([], [0x40], [0x40, 0x40]):
            with self.subTest(cuts=cuts):
                joint = f.forever([f.inner("begin", 0x8040, cuts=cuts), f.inner("back", 0x8042)], [])
                self.accepts(self.both(rom, goal_cert(EVER), joint), EVER)


class FuzzTests(Case):
    """Random changes to files with a false claim. None of them may be accepted. A plain
    run of the suite tries a few for each kind."""
    SECONDS = float(os.environ.get("ROUND7_FUZZ") or 0.3)
    SEED = int(os.environ.get("ROUND7_SEED") or 7)

    def setUp(self):
        # A damaged file can ask for a split into very many states. The programs that this
        # process starts get a limit, so that one of them can't use up the machine.
        self.odd = {}
        old = resource.getrlimit(resource.RLIMIT_AS)
        if sys.platform == "linux":
            resource.setrlimit(resource.RLIMIT_AS, (700 << 20, old[1]))
        self.addCleanup(resource.setrlimit, resource.RLIMIT_AS, old)

    def tries(self, name):
        rng, end, n = random.Random(f"{self.SEED} {name}"), time.monotonic() + self.SECONDS, 0
        while time.monotonic() < end:
            yield rng
            n += 1
        if self.SECONDS > 1:
            print(f"{name}: {n} tries, ended in another way: {self.odd}", flush=True)
        self.odd = {}

    def ask(self, *args, seconds=5):
        """check, but a run that takes too long is a result as well."""
        with mock.patch.object(subprocess, "run", functools.partial(self.hurried, subprocess.run, seconds)):
            return check(*args)

    @staticmethod
    def hurried(run, seconds, args, **more):
        try:
            return run(args, **{**more, "timeout": seconds})
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, "slow", "", "")

    def refuse_any(self, result, what):
        """Nothing is accepted. A run that is stopped, by a check of its own or by the limit,
        says nothing about a bound either, and is only counted."""
        if result.returncode == 0 or result.stdout:
            self.fail(f"ACCEPTED A FALSE BOUND: {what()}: {result.returncode} {result.stdout} {result.stderr}")
        if result.returncode != 1 or not result.stderr.startswith("rejected: "):
            key = (result.returncode, result.stderr[:60])
            self.odd[key] = self.odd.get(key, 0) + 1
            if self.odd[key] == 1 and self.SECONDS > 1:
                print(f"another end: {key} {what()}"[:6000], flush=True)

    @staticmethod
    def told(whole, data):
        """The changed bytes, or all of a file whose length has changed."""
        if len(whole) != len(data):
            return f"{len(whole)} bytes are now {len(data)}: {bytes(data).hex()[-4000:]}"
        return [(at, a, b) for at, (a, b) in enumerate(zip(whole, data)) if a != b]

    def test_changed_rows(self):
        for name, rom, cert, joint in false_starts():
            with self.subTest(name=name):
                for rng in self.tries(f"rows {name}"):
                    j = deepcopy(joint)
                    for _ in range(rng.choice((1, 1, 2, 3))):
                        change_one(j, rng)
                    form = pack_compact if rng.random() < 0.5 else pack_joint
                    try:
                        data = form(j)
                    except (struct.error, AssertionError, KeyError, IndexError):
                        continue
                    self.refuse_any(self.ask(rom, cert, data), lambda: f"{name} {j}")

    def test_changed_bytes(self):
        for name, rom, cert, joint in false_starts():
            for form in (pack_joint, pack_compact):
                whole = form(joint)
                # The sets and relations are most of an old file, and the rows are at its end.
                with self.subTest(name=name, form=form.__name__):
                    for rng in self.tries(f"bytes {name} {form.__name__}"):
                        data = bytearray(whole)
                        for _ in range(rng.choice((1, 1, 1, 2, 4))):
                            at = rng.randrange(len(data)) if rng.random() < 0.3 else len(data) - 1 - int(
                                rng.random() * min(len(data), 3000))
                            data[at] = rng.choice((0, 1, 2, 127, 128, 254, 255, data[at] ^ 1 << rng.randrange(8),
                                                   data[at] + 1 & 255, data[at] - 1 & 255))
                        if rng.random() < 0.2:
                            del data[rng.randrange(len(data)):]
                        elif rng.random() < 0.1:
                            at = rng.randrange(len(data))
                            data[at:at] = data[at:at + rng.randrange(1, 40)]
                        self.refuse_any(self.ask(rom, cert, bytes(data)), lambda: f"{name} {self.told(whole, data)}")

    def test_changed_gates(self):
        """The three books and gates of GateTests with every claim one frame too high, and a
        few changes to prices, claims, places to go to and rows."""
        case = GateTests("test_the_claims")
        for rng in self.tries("gates"):
            case.setUp()
            case.claims(1, 1, 1)
            for _ in range(rng.choice((1, 2, 3))):
                n, g, b = rng.randrange(7), rng.choice(case.gates), rng.choice(case.books)
                if n == 0:
                    g.claim += rng.choice((-2, -1, 1))
                elif n == 1:
                    g.rows[0].g = max(0, g.rows[0].g + rng.choice((-1, 1)))
                elif n == 2:
                    m, roots, to = b.bonds[0]
                    near = [gate.name(k) for k in range(4)] + [0, 1, 2, 3]
                    b.bonds = [(rng.choice(near[:4]), roots, [rng.choice(near)])]
                elif n == 3:
                    g.rows.append(gate.start(rng.randrange(1, 5)))
                elif n == 4:
                    case.enters = ((rng.randrange(4), gate.name(rng.randrange(3), rng.randrange(2))), *case.enters)
                elif n == 5:
                    g.rows[0] = gate.start(rng.randrange(1, 5))
                else:
                    change_one(b, rng)
            try:
                got = case.go()
            except (struct.error, KeyError, IndexError):
                continue
            self.refuse_any(got, lambda: f"{case.gates} {case.books} {case.enters}")

    def test_any_prices_and_hands(self):
        """The two tables that lead to each other, with prices and hands taken at random."""
        case = HandTests("test_one_file_twice")
        for rng in self.tries("hands"):
            near = lambda: rng.choice((0, 1, 2, 2, 3, 3, 4, 4, 5))
            tables = [ring.table(ring.node(near() if rng.random() < .3 else 4, 1, [1, 2]), ring.node(near(), 2, [2, 3]),
                                 ring.leave(near(), 3)),
                      ring.table(ring.node(near(), 3, [2, 3]), ring.node(0, 4, [0], kind=lift.KIND_ZERO, default_targets=[],
                                                                       aux0=0, aux1=0), ring.leave(near(), 1))]
            hands = ["0 1 1 1", "1 1 0 1"]
            if rng.random() < .5:
                hands = [f"{rng.randrange(2)} {rng.choice((0, 1, 1, 1, 2))} {rng.randrange(2)} {rng.randrange(5)}"
                         for _ in range(rng.choice((1, 2, 2, 3)))]
            self.refuse_any(case.go(tables, hands), lambda: str(hands))

    def test_one_frame_more_from_any_row_on(self):
        """In a contract the price is made one higher from row j on, in every exit too. Only
        the steps that come to these rows are wrong then, wherever j is."""
        from tests.test_lift_joint import FRAMES, make_cert, make_joint, program

        rom, cert, count = program(), make_cert(FRAMES + 1), len(make_joint().sides[0].contracts[0].rows)
        for j in range(count):
            joint = make_joint()
            k = joint.sides[0].contracts[0]
            for r in {id(r): r for r in (*k.rows[j:], *k.exits)}.values():
                if r is not k.entry:
                    r.g += 1
            args = () if j % 3 == 0 else ("--threads", str((1, 2, 3, 16)[j % 4]))
            with self.subTest(row=j, args=args):
                self.refuses(check(rom, cert, joint, *args, pack=pack_compact if args else pack_joint), "")

    def test_changed_programs(self):
        """The file stays and the program changes. What is accepted then has to be true, so
        the emulator must not meet the goal."""
        owner = OwnerTests("test_one_book")
        hidden = HiddenStoreTests("test_stores")
        bases = [("owner", slot_rom(3), goal_cert(EVER, owner.ZEROS), owner.table([owner.side([SLOT])]), range(0x40, 0x4F))]
        for name, before, store, index in STORES[::3]:
            beside = bytes([store[0], store[1] + 1, *store[2:]])
            rom, joint = hidden.files(before, beside, index, True)
            bases.append((name, rom, goal_cert(EVER), joint, range(0x40, 0x41 + len(before + store))))
        for name, rom, cert, joint, places in bases:
            data, right = pack_joint(joint), 0
            with self.subTest(name=name):
                for rng in self.tries(f"programs {name}"):
                    other = bytearray(rom)
                    for _ in range(rng.choice((1, 1, 2))):
                        other[16 + rng.choice(places)] = rng.randrange(256)
                    if check(bytes(other), cert, data).returncode == 0:
                        right += 1
                        if frame_of_goal(bytes(other), DONE, 30) is not None:
                            self.fail("ACCEPTED A FALSE BOUND: " + bytes(other[16:16 + 0x60]).hex())
                if self.SECONDS > 1:
                    print(f"programs {name}: {right} accepted", flush=True)


if __name__ == "__main__":
    unittest.main()
