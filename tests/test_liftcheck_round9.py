"""Round 9: the quick comparisons at a gate (crates/lift/src/typed_gate.rt).

Each part of a chain, a gate or a file of books, describes the states between two frames
in its own way: sets, pairs, limits on sums, and a price. The checker compares the
descriptions. It has short cuts for descriptions that are spelled alike, and looked for
here are a wrong comparison that a short cut lets pass, and an answer that is not the one
of the checker without them.

The game is gated_game(5) of tests/test_batch.py, whose goal is met in the fifth frame and
not before (TrueAnswerTests of round 7). It never touches the bytes P and Q, so a book
may say anything about them that holds at its start, and is right. Everything then depends
on the comparisons. The answer 5 is true and 6 is false.

LIFTCHECK_OLD=FILE names a second checker. RandomTests then compares the two in every
case. ROUND9_FUZZ=SECONDS makes them go on for that long, ROUND9_SEED=N has other cases.
"""
import collections
import itertools
import os
import random
import struct
import subprocess
import tempfile
import time
import unittest
from copy import deepcopy
from dataclasses import dataclass, field, replace

from tests import test_lift_gate as gate
from tests import test_liftcheck as lift
from tests import test_liftcheck_round7 as round7
from tests.round7_helpers import exact
from tests.test_lift_book import UNKNOWN, pack_flags, pack_row
from tests.test_lift_gate import BITS, CLAIM, DONE, END, LIMIT, MOST, P, PAIR, PRICE, Q, ROW_PAIR, SET, TABLE, itself, name
from tests.test_lift_joint import CELL_Y, Joint, pack_joint, pack_parts, turns_of

BIG = 0xFFFF_FFFF
NO_CELL = 3000          # past RAM and the registers. Readers take it for Y.
TERM = [(DONE, itself())]


def every_row(book):
    rows = {id(r): r for k in book.sides[0].contracts for r in (k.entry, *k.exits, *k.rows)}
    return rows.values()


def but(f, **changes):
    """The list of numbers f with others at some places, v5=7 for 7 at place 5."""
    f = list(f)
    for k, n in changes.items():
        f[int(k[1:])] = n
    return f


class ChainCase(round7.SegmentCase):
    """The three gates and the three books of ThreeBooks."""

    def setUp(self):
        self.gates = [gate.Gate([gate.start(k)]) for k in (1, 2, 3)]
        self.books = [gate.section(1, 2), gate.section(2, 3), gate.section(3)]
        for k, b in enumerate(self.books):
            b.bonds = [(name(k), [0], [name(k + 1) if k < 2 else END])]

    def go(self, more=0):
        """more=1 has the claim that is one frame too high."""
        files = {"t": gate.table(gate.member(1, 3 + more), gate.goal_member()), "g": gate.pack_gates(self.gates)}
        args = ["--segment", "t", "--gates", "0", "g"]
        for k, b in enumerate(self.books):
            files[f"b{k}"] = pack_joint(b)
            args += ["--gate-joint", f"b{k}"]
        return self.segment(args, files, more)

    def rejects(self, result, message):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", f"rejected: {message}\n"))


class PriceTests(ChainCase):
    """The first gate and the first book ask for one more than the truth, and so does the
    second gate. If one comparison of two prices were wrong by 1 in the right place, the
    answer would be 6. P is 0 at every place, and all rows know that."""

    def setUp(self):
        super().setUp()
        for r in [r for g in self.gates for r in g.rows] + [r for b in self.books for r in every_row(b)]:
            r.ram[P] = exact(0)

    def prices(self, *terms):
        """The prices of gate 0, book 0, gate 1 and so on."""
        for k, ys in enumerate(terms):
            part = (self.gates, self.books)[k % 2][k // 2]
            part.terms = [*TERM, *ys]

    def both(self, terms, place, more=0):
        """The parts from place on have other terms than those before. The false claim is one
        frame higher and needs a gain of 1 there."""
        self.setUp()
        old, new = terms
        self.prices(*([old] * place + [new] * (6 - place)))
        base = sum(f[0] for _, f in old), sum(f[0] for _, f in new)
        for k, g in enumerate(self.gates):
            g.claim = CLAIM + more * (2 * k < place) + base[2 * k >= place]
        return self.go(more)

    def test_control(self):
        self.accepted(self.both(([], []), 6))
        self.rejects(self.both(([], []), 6, more=1), f"gate=2 row=0 exit=0: {PRICE} [b2]")

    def test_almost_the_same_terms(self):
        one, high = [1] * 256, [BIG] * 256
        pairs = [
            ([(P, one)], [(P, but(one, v0=0))]),                        # the first number
            ([(P, high)], [(P, but(high, v0=BIG - 1))]),
            ([(P, one), (P, one)], [(P, one)]),                         # one of them twice
            ([(P, one)], [(P, [0] * 256)]),
            ([(P, one)], []),
            ([(P, one), (Q, one)], [(Q, one), (P, but(one, v0=0))]),    # in another order
            ([(P, high)] * 6 + [(P, one)], [(P, high)] * 6),
            ([(P, high)] * 7, [(P, high)] * 6 + [(P, but(high, v0=BIG - 1))]),
            ([(P, itself()), (P, one)], [(P, one), (P, but(itself(), v0=0)), (P, but([0] * 256, v1=1))]),
        ]
        for (old, new), place in itertools.product(pairs[:-1], range(1, 6)):
            with self.subTest(place=place, old=[(a, f[:2]) for a, f in old], new=[(a, f[:2]) for a, f in new]):
                self.accepted(self.both((old, new), place))
                self.accepted(self.both((new, old), place))
                self.refused(self.both((old, new), place, more=1), PRICE)
                self.refused(self.both((new, old), place, more=1), PRICE)

    def test_other_spellings_of_the_same_sum(self):
        """None of these is spelled alike, and the longer way finds that they are equal."""
        two, one, zero = [2 * v for v in range(256)], itself(), [0] * 256
        for old, new in (([(P, two)], [(P, one), (P, one)]), ([(P, one), (Q, two)], [(Q, two), (P, one)]),
                         ([(P, one)], [(P, one), (Q, zero)]), ([(P, zero)], []), ([(P, one)] * 7, [(P, one)] * 5 + [(P, two)]),
                         ([(P, but(one, v9=0))], [(P, one)])):          # P is never 9
            for place in range(1, 6):
                with self.subTest(place=place):
                    self.accepted(self.both((old, new), place))
                    self.refused(self.both((old, new), place, more=1), PRICE)

    def test_the_same_terms_of_other_rows(self):
        """Alike terms, and the parts of the rows themselves differ."""
        for ys in ([], [(P, itself())], [(P, [BIG] * 256)] * 7):
            for k in range(3):
                for g in (1, -1):
                    self.both((ys, ys), 6)
                    self.gates[k].rows[0].g += g
                    self.refused(self.go(), PRICE)
                    self.gates[k].claim += g
                    self.accepted(self.go())

    def test_the_same_terms_of_another_byte(self):
        """P is 0 and Q is anything up to 7, so the terms count the same only for P."""
        self.accepted(self.both(([(P, itself())], [(P, itself())]), 3))
        self.refused(self.both(([(P, itself())], [(Q, itself())]), 3), PRICE)
        self.accepted(self.both(([(Q, itself())], [(P, itself())]), 3))     # which claims less before


class FactTests(ChainCase):
    """Facts that do not follow, beside the same ones that do."""

    def crossing(self, change, *reasons):
        """change has the second gate say something else. With reasons it is more than the
        first book shows."""
        self.setUp()
        change(self.gates[1], self.gates[1].rows[0])
        result = self.go()
        if not reasons:
            return self.accepted(result)
        self.refused(result, "gate=0 row=0 exit=0")
        for r in reasons:
            self.assertIn(r, result.stderr)

    def passes(self, change, reason):
        """The first book shows what change has the second gate say. For the second book that
        is too little."""
        self.setUp()
        change(self.gates[1], self.gates[1].rows[0])
        self.refused(self.go(), "gate=1 row=0")
        self.assertIn(reason, self.go().stderr)

    def test_a_limit_at_another_place(self):
        def limits(*caps, sums=()):
            def change(g, r):
                g.sums += sums
                r.caps = list(caps)
            return change

        p, q = [(P, 1)], [(Q, 1)]
        both = [(Q, 1), (P, 1)]
        self.crossing(limits((0, MOST)))
        self.crossing(limits((0, MOST), (0, MOST), (0, MOST + 1)))
        self.crossing(limits((0, MOST), (0, MOST - 1)), " limit=1", LIMIT)
        self.crossing(limits((0, MOST), (1, MOST), (2, MOST), sums=[p, q]))
        self.crossing(limits((0, MOST), (1, MOST), (2, MOST - 1), sums=[p, q]), " limit=2", LIMIT)
        self.crossing(limits((0, MOST), (1, 7), (1, 6), sums=[both + p]), LIMIT)
        self.crossing(limits((0, MOST), (1, MOST + 7), sums=[both + p]))
        self.crossing(limits((0, MOST), (1, MOST), sums=[both + [(P, 0)]]))
        self.crossing(limits((0, MOST), (1, 0), sums=[[]]))
        self.crossing(limits((0, MOST), (1, 0)), " limit=1", LIMIT)
        self.crossing(limits((0, MOST), (BIG, BIG)), " limit=1", LIMIT)

    def test_a_limit_with_almost_the_same_numbers(self):
        """The book has the sum P + Q, spelled in this order."""
        def weights(w, most, order=((P, 1), (Q, 1))):
            def change(g, r):
                g.weights[1], g.sums[0] = w, list(order)
                r.caps = [(0, most)]
            return change

        self.crossing(weights(itself(), MOST))
        self.crossing(weights(itself(), MOST, ((Q, 1), (P, 1))))
        self.crossing(weights(but(itself(), v8=BIG, v255=0), MOST))     # neither is 8
        for v in range(8):
            with self.subTest(v=v):
                self.crossing(weights(but(itself(), **{f"v{v}": v + 1}), MOST), LIMIT)
                self.passes(weights(but(itself(), **{f"v{v}": v + 1}), MOST + 2), LIMIT)
        self.crossing(weights([BIG] * 256, BIG), LIMIT)
        self.passes(weights([BIG // 2] * 256, BIG - 1), LIMIT)
        self.crossing(weights([BIG // 2] * 256, BIG - 2), LIMIT)

    def test_a_pair_with_a_hole(self):
        """The book has P <= Q in its table. The gate says it as Q >= P, or in both ways."""
        full = {(v, w) for v in range(256) for w in range(v, 256)}

        def pairs(rel, twos=(), way=(P, Q, 1), known=None):
            def change(g, r):
                g.relations.append(rel)
                (r.twos if twos else g.pairs).append(way)
                r.ram.update(known or {})
            return change

        for listed in (False, True):
            why = ROW_PAIR if listed else PAIR
            self.crossing(pairs(full, listed))
            self.crossing(pairs({x for x in full if max(x) < 8}, listed))
            self.crossing(pairs(set(), listed), why)
            self.crossing(pairs({(w, v) for v, w in full}, listed), why)
            self.crossing(pairs({(w, v) for v, w in full}, listed, (Q, P, 1)))
            self.crossing(pairs(full - {(3, 2), (7, 0), (0, 8), (200, 201)}, listed))
            self.crossing(pairs(full, listed, (P, P, 1)), why)          # no 5 beside 3
            self.crossing(pairs(full, listed, (P, Q, 2)), why)          # there is no such relation
            for hole in ((0, 0), (0, 7), (7, 7), (3, 5)):
                self.crossing(pairs(full - {hole}, listed), why)
        # The sum of both is at most 5, but a pair is compared without that.
        self.crossing(pairs({(v, w) for v, w in full if v + w <= MOST}), PAIR)

    def test_a_pair_that_only_the_known_bytes_excuse(self):
        def known(change, *reasons):
            """The gate and the first book's exit know that P and Q are 0."""
            self.setUp()
            for r in [*every_row(self.books[0]), self.gates[0].rows[0]]:
                r.ram.update({P: exact(0), Q: exact(0)})
            g, r = self.gates[1], self.gates[1].rows[0]
            change(g, r)
            result = self.go()
            if not reasons:
                return self.accepted(result)
            self.refused(result, reasons[0])

        def add(rel, listed, *cells):
            def change(g, r):
                g.relations.append(rel)
                (r.twos if listed else g.pairs).append((P, Q, 1))
                r.ram.update({c: exact(0) for c in cells})
            return change

        known(add({(0, 0)}, False))
        known(add({(0, 0)}, True))
        known(add(set(), False), PAIR)
        known(add(set(), True), ROW_PAIR)
        known(add(set(), True, P), ROW_PAIR)
        known(add(set(), True, P, Q))           # the row of the gate says all of it by itself
        known(add(set(), False, P, Q), PAIR)

    def test_bits_and_sets(self):
        def bits(b):
            return lambda g, r: r.ram.update({P: b})

        def sets(*which):
            def change(g, r):
                g.sets += which
                r.ones = [(c, 3 + k) for k, c in enumerate((P, Q)[:len(which)])]
            return change

        self.crossing(bits((0, 0xF8)))
        self.crossing(bits((0, 0xFC)), BITS)
        self.crossing(bits((8, 0xF8)), BITS)
        self.crossing(bits((1, 0)), BITS)       # a value outside of its mask: no byte is like that
        self.crossing(bits((4, 0xF8)), BITS)
        self.crossing(sets(set(range(8))))
        self.crossing(sets(set(range(8)), set(range(8)) | {255}))
        for v in range(8):
            self.crossing(sets(set(range(256)) - {v}), SET)
            self.crossing(sets(set(range(256)), set(range(256)) - {v}), SET)
        for v in (8, 31, 32, 255):
            self.crossing(sets(set(range(256)) - {v}))

        def kind(which):
            def change(g, r):
                g.sets.append(which)
                g.kinds[P] = 3
            return change

        self.crossing(lambda g, r: g.kinds.update({P: 3}) or g.sets.append(set(range(8))))
        self.crossing(kind(set(range(256)) - {7}), TABLE)
        self.passes(kind(set(range(256)) - {8}), TABLE)
        self.crossing(lambda g, r: g.kinds.update({P: 9}), TABLE)       # there is no such set


class OtherAnswerTests(ChainCase):
    """A fourth gate with a book of its own, which nothing comes to. All rows there know that
    Y is 5. These are the cases in which the short cut for equal sums changes the answer."""

    def extra(self, terms, claim, sets=(), ones=(), ram=None, other=None):
        """The price of both counts these terms besides DONE, or that of the gate the other ones."""
        self.setUp()
        book = turns_of(3)
        gate.dress(book)
        for r in every_row(book):
            r.y, r.caps = exact(5), []
        book.terms = [*TERM, *terms]
        book.bonds = [(name(3), [0], [END])]
        g = gate.Gate([gate.start(3, y=exact(5), ones=list(ones), caps=[])], claim=claim,
                      terms=[*TERM, *(terms if other is None else other)])
        g.sets += sets
        g.rows[0].ram.update(ram or {})
        self.gates.append(g)
        self.books.append(book)
        return self.go()

    WRONG = f"gate=3 row=0: {PRICE} [b3]"
    LATE = f"gate=3 row=0 exit=0: {PRICE} [b3]"

    def test_control(self):
        y = [(CELL_Y, itself())]
        self.accepted(self.extra(y, CLAIM + 5))
        self.rejects(self.extra(y, CLAIM + 6), self.LATE)
        self.accepted(self.extra([(P, itself())], CLAIM))
        self.rejects(self.extra([(P, itself())], CLAIM + 1), self.LATE)

    def test_a_row_without_a_state(self):
        """The known difference: no value of P is in the row. Without the short cut the
        distance of the prices has no number that is small enough, and the answer is WRONG, as
        it still is if the two are not spelled alike."""
        none = [(P, itself()), (P, [0] * 256)]
        for more in (dict(ram={P: (1, 0)}), dict(sets=[set()], ones=[(P, 3)]),
                     dict(ram={P: exact(9)}, sets=[{8}], ones=[(P, 3)])):
            self.accepted(self.extra([(P, itself())], CLAIM, **more))
            self.rejects(self.extra([(P, itself())], CLAIM + 1, **more), self.LATE)
            self.rejects(self.extra([(P, itself())], CLAIM, other=none, **more), self.WRONG)
        self.accepted(self.extra([(P, itself())], CLAIM, other=none))

    # A row that has no value of Y, which is the last cell, describes no state, so that any
    # claim about it would be right. Without the short cut the checker takes them all. With the
    # short cut the claim has to fit as for any other row.
    def test_a_row_without_a_state_because_of_y(self):
        self.rejects(self.extra([(CELL_Y, itself())], CLAIM + 6, sets=[set()], ones=[(CELL_Y, 3)]), self.LATE)

    def test_a_row_without_a_state_because_of_y_with_a_claim_that_fits(self):
        self.accepted(self.extra([(CELL_Y, itself())], CLAIM + 5, sets=[set()], ones=[(CELL_Y, 3)]))

    # A price or a sum about a cell that there is not. Without the short cut the checker
    # refuses each comparison of it. With the short cut it passes if both are spelled alike:
    # two sums with the same terms are equal in every state, whatever the cells are.
    def test_a_price_of_a_cell_that_there_is_not(self):
        self.accepted(self.extra([(NO_CELL, itself())], CLAIM + 5))

    def test_a_false_claim_with_a_cell_that_there_is_not(self):
        for a in (CELL_Y + 1, NO_CELL, 0xFFFF):
            self.refused(self.extra([(a, itself())], CLAIM + 6), PRICE)

    def limits(self, most, other=None):
        """All parts have one more limit: on the byte NO_CELL, which can be up to 255."""
        self.setUp()
        for part in (*self.gates, *self.books):
            rows = part.rows if part in self.gates else every_row(part)
            part.sums.append([(NO_CELL, len(part.weights))])
            part.weights.append(itself())
            for r in rows:
                r.caps = [*r.caps, (1, most)]
        if other is not None:
            self.gates[1].rows[0].caps[1] = (1, other)
        return self.go()

    def test_a_limit_on_a_cell_that_there_is_not(self):
        self.assertEqual(self.limits(255).returncode, 0)

    def test_a_wrong_limit_on_a_cell_that_there_is_not(self):
        self.refused(self.limits(255, other=254), LIMIT)


# What follows makes up descriptions of P and Q at random.

FULL = frozenset(range(256))
TRIED = frozenset((*range(20), 31, 32, 33, 127, 128, 200, 201, 254, 255))


def relation_pool():
    n = range(256)
    some = [
        {(v, w) for v in n for w in n}, {(v, w) for v in n for w in range(v, 256)}, {(v, v) for v in n},
        {(v, w) for v in n for w in n if (v ^ w) & 1 == 0}, {(v, w) for v in range(9) for w in range(9)},
        {(v, w) for v in n for w in n if v + w <= 9}, {(v, w) for v in n for w in n if v == 0 or w == 0},
    ]
    some.append(some[1] - {(2, 3)})
    some.append(some[0] - {(1, 1), (0, 255), (31, 32)})
    some += [{(w, v) for v, w in r} for r in (some[1], some[7])]
    return [(frozenset(r), pack_flags([v * 256 + w for v, w in r], 65536)) for r in some]


@dataclass
class Facts:
    sets: list
    kinds: dict             # P and Q to the number of a set
    rels: list              # places in the pool
    pairs: list
    weights: list
    sums: list
    terms: list
    known: dict = field(default_factory=dict)
    ones: list = field(default_factory=list)
    twos: list = field(default_factory=list)
    caps: list = field(default_factory=list)
    g: int = 0

    def views(self, whole=True):
        """The values of P and Q that the sets and the known bits leave. The checker does not
        look at the set of the table (whole=False) if all bits are known."""
        out = {}
        for c in (P, Q):
            val, mask = self.known.get(c, UNKNOWN)
            ok = {v for v in range(256) if v & mask == val}
            if whole or mask != 0xFF:
                ok &= self.member(self.kinds[c])
            for d, k in self.ones:
                if c == d:
                    ok &= self.member(k)
            out[c] = ok
        return out

    def member(self, k):
        return self.sets[k] if k < len(self.sets) else frozenset()

    def tied(self, pool, f, s):
        c, d, r = f
        return r < len(self.rels) and (s[c], s[d]) in pool[self.rels[r]][0]

    def exact(self, f):
        return all(self.known.get(c, UNKNOWN)[1] == 0xFF for c in f[:2])

    def total(self, ys, s):
        return sum(self.weights[f][s[a]] if f < len(self.weights) else 0 for a, f in ys)

    def holds(self, pool, s, views):
        return (all(s[c] in views[c] for c in (P, Q)) and all(self.tied(pool, f, s) for f in self.pairs)
                and all(self.exact(f) or self.tied(pool, f, s) for f in self.twos)
                and all(q < len(self.sums) and self.total(self.sums[q], s) <= most for q, most in self.caps))

    def cost(self, s):
        return self.g + sum(f[s[a]] for a, f in self.terms)


NUMBERS = [
    itself(), [0] * 256, [BIG] * 256, [3 * v for v in range(256)], [int(v > 6) for v in range(256)],
    [BIG - 255 + v for v in range(256)], [v & 1 for v in range(256)], [min(v, 9) << 28 for v in range(256)],
    but([0] * 256, v3=1, v4=2), but(itself(), v2=1),
]
SETS = [FULL, frozenset(range(8)), frozenset({0}), frozenset({0, 1, 2, 3}), frozenset({0, 3, 7, 32, 255}),
        frozenset(range(0, 256, 2)), FULL - {5}, frozenset(range(33))]


def theme(rng, pool):
    """Facts that hold when P and Q are 0."""
    cells = lambda: rng.sample((P, Q), 2) if rng.random() < 0.95 else [P, P]
    f = Facts([rng.choice(SETS) for _ in range(rng.randrange(2, 5))], {}, [rng.randrange(len(pool)) for _ in range(3)], [],
              [rng.choice(NUMBERS) for _ in range(3)], [], [])
    f.kinds = {c: rng.randrange(len(f.sets)) for c in (P, Q)}
    f.pairs = [(*cells(), rng.randrange(3)) for _ in range(rng.choice((0, 1, 1, 2)))]
    f.twos = [(*cells(), rng.randrange(3)) for _ in range(rng.choice((0, 0, 1, 2)))]
    f.ones = [(c, rng.randrange(len(f.sets))) for c in (P, Q) if rng.random() < 0.3]
    f.known = {c: rng.choice((exact(0), (0, 0xF8), (0, 1), (0, 0x80))) for c in (P, Q) if rng.random() < 0.25}
    f.sums = [[(rng.choice((P, Q)), rng.randrange(3)) for _ in range(rng.choice((1, 2, 2, 3)))]
              for _ in range(rng.choice((1, 1, 2)))]
    zero = {P: 0, Q: 0}
    f.caps = [(q, min(BIG, f.total(ys, zero) + rng.choice((0, 5, 9, 14, 1 << 30)))) for q, ys in enumerate(f.sums)
              if rng.random() < 0.7 and f.total(ys, zero) <= BIG]
    f.terms = [(rng.choice((P, Q)), rng.choice(NUMBERS)) for _ in range(rng.choice((0, 1, 1, 2, 3)))]
    return f


def respell(rng, pool, f):
    """The same facts in another way."""
    f = deepcopy(f)
    if rng.random() < 0.5:
        order = rng.sample(range(len(f.sets)), len(f.sets))         # new number k was number order[k]
        f.sets = [f.sets[k] for k in order]
        f.kinds = {c: order.index(k) for c, k in f.kinds.items()}
        f.ones = [(c, order.index(k)) for c, k in f.ones]
    if rng.random() < 0.3:
        order = rng.sample(range(3), 3)
        f.weights = [f.weights[k] for k in order]
        f.sums = [[(a, order.index(w)) for a, w in ys] for ys in f.sums]
    if rng.random() < 0.3:
        for ys in (*f.sums, f.terms):
            rng.shuffle(ys)
    if rng.random() < 0.3 and len(f.sums) == 2:
        f.sums.reverse()
        f.caps = [(1 - q, most) for q, most in f.caps]
    if rng.random() < 0.3:
        rng.shuffle(f.caps)
    if rng.random() < 0.2 and f.twos:
        f.pairs.append(f.twos.pop())
    elif rng.random() < 0.2 and f.pairs:
        f.twos.append(f.pairs.pop())
    if rng.random() < 0.2:                                          # P <= Q as Q >= P
        turned = {1: 9, 9: 1, 7: 10, 10: 7}                         # the others say the same turned
        if f.rels[0] != 8:
            f.rels.append(turned.get(f.rels[0], f.rels[0]))
            f.pairs = [(d, c, len(f.rels) - 1) if r == 0 else (c, d, r) for c, d, r in f.pairs]
    return f


def spoil(rng, f):
    """One small change, which may make f say more, less, or the same."""
    how = rng.randrange(14)
    cell = rng.choice((P, Q))
    near = lambda n: min(BIG, max(0, n + rng.choice((-1, 1, 1, 7, -7, BIG))))
    if how == 0:
        k = rng.randrange(len(f.sets))
        f.sets[k] = f.sets[k] ^ {rng.choice((1, 2, 3, 5, 7, 8, 31, 32, 255))}
    elif how == 1:
        f.rels[rng.randrange(len(f.rels))] = rng.randrange(11)
    elif how == 2 and f.pairs:
        f.pairs.pop(rng.randrange(len(f.pairs)))
    elif how == 3:
        rng.choice((f.pairs, f.twos)).append((cell, rng.choice((P, Q)), rng.randrange(4)))
    elif how == 4 and f.twos:
        f.twos.pop()
    elif how == 5 and f.caps:
        k = rng.randrange(len(f.caps))
        f.caps[k] = (f.caps[k][0], near(f.caps[k][1]))
    elif how == 6 and f.caps:
        f.caps.pop(rng.randrange(len(f.caps)))
    elif how == 7:
        k = rng.randrange(3)
        v = rng.randrange(9)
        f.weights[k] = but(f.weights[k], **{f"v{v}": near(f.weights[k][v])})
    elif how == 8 and f.terms:
        k, v = rng.randrange(len(f.terms)), rng.randrange(9)
        f.terms[k] = (f.terms[k][0], but(f.terms[k][1], **{f"v{v}": near(f.terms[k][1][v])}))
    elif how == 9:
        f.known[cell] = rng.choice((exact(0), (0, 0xF8), (0, 0xFC), (0, 1), (1, 1), UNKNOWN, (0, 0xF0), (1, 0)))
    elif how == 10:
        f.ones.insert(rng.randrange(len(f.ones) + 1), (cell, rng.randrange(len(f.sets) + 1)))
    elif how == 11:
        f.terms = [(P + Q - a if rng.random() < 0.5 else a, y) for a, y in f.terms]
    elif how == 12:
        f.g += rng.choice((1, 1, 2, -1))
    elif f.sums:
        ys = rng.choice(f.sums)
        ys[rng.randrange(len(ys))] = (cell, rng.randrange(4))


def splice(joint, f, pool):
    """The parts of a file with the relations of f, which are packed already."""
    parts = pack_parts(joint)
    parts["relations"] = struct.pack("<I", len(f.rels)) + b"".join(pool[k][1] for k in f.rels)
    return parts


def book_of(k, f, pool, to):
    b = turns_of(k, k + 1 if k < 3 else None)
    base = len(b.sets)
    b.sets = b.sets + [set(s) for s in f.sets]
    b.kinds = b.kinds | {c: base + n for c, n in f.kinds.items()}
    b.relations, b.pairs, b.weights, b.sums = [], f.pairs, f.weights, f.sums
    side = b.sides[0]
    side.cells, side.ties = side.cells | {P, Q}, set(range(len(f.pairs)))
    b.terms = [*TERM, *f.terms]
    for r in every_row(b):
        r.ram.update(f.known)
        r.ones = sorted([*r.ones, *((c, base + n) for c, n in f.ones)], key=lambda u: u[0])
        r.twos, r.caps, r.g = f.twos, f.caps, r.g + f.g
    b.bonds = [(name(k - 1), [0], [to])]
    return b"".join(splice(b, f, pool).values())


def gate_of(k, f, pool, claim):
    # The set after those of f is empty, as if there were none, and the one for all other bytes is full.
    j = Joint([], [*map(set, f.sets), set(), set(FULL)], [], {c: len(f.sets) + 1 for c in range(2048)} | f.kinds, f.pairs,
              terms=[], weights=f.weights, sums=f.sums)
    parts = splice(j, f, pool)
    terms = [*TERM, *f.terms]
    r = gate.start(k)
    r.ram.update(f.known)
    r = replace(r, ones=f.ones, twos=f.twos, caps=f.caps, g=r.g + f.g)
    return b"".join([struct.pack("<H", len(terms)), *(struct.pack("<H256I", a, *y) for a, y in terms), struct.pack("<IQ", 1, claim),
                     *(parts[p] for p in ("sets", "relations", "kinds", "pairs", "weights", "sums")),
                     struct.pack("<I", 1), pack_row(r, {}, True)])


class RandomTests(unittest.TestCase):
    """Chains whose six parts say about the same of P and Q, with a few changes. If the chain
    is accepted, each step has to be right for all values of the two bytes in TRIED."""
    SECONDS = float(os.environ.get("ROUND9_FUZZ") or 1)
    OLD = os.environ.get("LIFTCHECK_OLD")

    def wrong_step(self, pool, parts, claims):
        """What is wrong with the chain, by trying values of both bytes. The parts are the
        gates and books in turn."""
        views = [f.views() for f in parts]
        zero = {P: 0, Q: 0}
        if not parts[0].holds(pool, zero, views[0]):
            return "the start is not in the first gate"
        if 3 + 10 + parts[0].cost(zero) >= claims[0]:
            return "the first claim is too low"
        for k in range(6):
            for p, q in itertools.product(views[k][P] & TRIED, views[k][Q] & TRIED):
                s = {P: p, Q: q}
                if not parts[k].holds(pool, s, views[k]):
                    continue
                if k < 5 and not parts[k + 1].holds(pool, s, views[k + 1]):
                    return f"part {k + 1} does not hold for {p} and {q}"
                if k % 2 == 0:          # from gate k through its book to the next gate or to the goal
                    here = claims[k // 2] - parts[k].cost(s)
                    there = claims[k // 2 + 1] - parts[k + 2].cost(s) if k < 4 else CLAIM
                    if here > there:
                        return f"the price of gate {k // 2} is wrong for {p} and {q}"
        return None

    def run_both(self, files):
        args = [*round7.batch.CheckpointTests.args, "--via-delay", "2", "--segment", "t", "--remaining", "3", "--gates", "0", "g",
                "--gate-joint", "b0", "--gate-joint", "b1", "--gate-joint", "b2"]
        with tempfile.TemporaryDirectory() as folder:
            for key, data in files.items():
                with open(os.path.join(folder, key), "wb") as f:
                    f.write(data)
            return [subprocess.run([os.path.abspath(exe), "rom", "cert", *args], cwd=folder, capture_output=True, text=True, timeout=60)
                    for exe in (lift.LIFTCHECK, self.OLD) if exe]

    def test_chains(self):
        seed = int(os.environ.get("ROUND9_SEED") or 9)
        rng, pool = random.Random(seed), relation_pool()
        fixed = {"rom": round7.batch.gated_game(n=5), "cert": gate.opening(),
                 "t": gate.table(gate.member(1, 3), gate.goal_member())}
        count, end, turn = collections.Counter(), time.monotonic() + self.SECONDS, 0
        while time.monotonic() < end:
            turn += 1
            f = theme(rng, pool)
            parts = [respell(rng, pool, f) if rng.random() < 0.7 else deepcopy(f) for _ in range(6)]
            for _ in range(rng.choice((0, 1, 1, 2, 3))):
                spoil(rng, rng.choice(parts))
            zero = {P: 0, Q: 0}
            claims = [CLAIM + parts[k].cost(zero) for k in (0, 2, 4)]
            if rng.random() < 0.1:
                k = rng.randrange(3)
                claims[k] = max(0, claims[k] + rng.choice((-1, 1)))
            files = {**fixed, "g": struct.pack("<4sII", b"RLTG", 1, 3) + b"".join(
                gate_of(k + 1, parts[2 * k], pool, claims[k]) for k in range(3)) + struct.pack("<III", 1, 1, name(0))}
            for k in range(3):
                files[f"b{k}"] = book_of(k + 1, parts[2 * k + 1], pool, name(k + 1) if k < 2 else END)
            got = self.run_both(files)
            new = got[0]
            what = f"seed {seed} turn {turn}: {new.stdout}{new.stderr}{parts} {claims}"
            self.assertIn(new.returncode, (0, 1), what)
            key = "accepted" if new.returncode == 0 else new.stderr.split(": ", 2)[-1].split(" [")[0].strip()
            count[key] += 1
            if new.returncode == 0:
                wrong = self.wrong_step(pool, parts, claims)
                self.assertIsNone(wrong, "ACCEPTED A FALSE STEP: " + what)
            if len(got) > 1 and (new.returncode, new.stdout, new.stderr) != (got[1].returncode, got[1].stdout, got[1].stderr):
                empty = any(not v for part in parts for v in part.views(whole=False).values())
                count[f"OTHER ANSWER {new.returncode} for {got[1].returncode}, "
                      + ("a row without a state" if empty else "all rows have states")] += 1
                if not empty:
                    print("OTHER ANSWER", what, "| OLD:", got[1].stdout, got[1].stderr, flush=True)
        self.assertGreater(count["accepted"], 0)
        self.assertGreater(len(count), 2, count)
        if self.SECONDS > 1:
            print(turn, dict(count), flush=True)


del ChainCase       # its subclasses above are the tests


if __name__ == "__main__":
    unittest.main()
