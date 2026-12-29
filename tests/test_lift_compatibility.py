"""Cross-check the compact row screen against a pair-by-pair comparison."""
import csv
from dataclasses import replace
import io
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

from tests import compact_book
from tests.test_lift_book import CELL_A, CELL_X, CELL_Y, Row, exact
from tests.test_lift_joint import Contract, Joint, Side, pack_joint
from tools.liftcheck import bookstats, compatibility as screen

PC = 0x8082


def compact(entries, kinds=None, version=7):
    contracts = [Contract(r, [], exits, [r]) for r, exits in entries]
    joint = Joint([Side(contracts, set())], kinds=kinds or {}, pairs=[], relations=[],
                  terms=None if version == 5 else [], weights=[] if version == 7 else None,
                  bonds=[(0, [0], [])])
    return compact_book.compact(pack_joint(joint))


def scalar(query, defaults, target, keys):
    result = {}
    for i, key in enumerate(keys):
        row = target.rows[key]
        if row.pc is not None and row.pc != query.pc:
            continue
        missed = []
        for c, base in enumerate(defaults):
            offered = query.cells.get(c, base)
            allowed = row.cells.get(c, target.defaults[c]) & target.defaults[c]
            if offered & ~allowed:
                missed.append(c)
        result[i] = tuple(missed)
    return result


class Masks(unittest.TestCase):
    def test_sparse_index_against_scalar(self):
        rng = random.Random(426)
        for width in (1, 4, 7, 16, 63, 64, 257):
            def projection(count):
                defaults = tuple(rng.randrange(1, 16) for _ in range(width))
                rows = {}
                for i in range(count):
                    cells = {c: rng.randrange(1, 16) for c in range(width) if rng.randrange(3) == 0}
                    rows[i] = screen.Row(rng.choice([None, 0, 1, 2]), cells)
                return screen.Projection(defaults, rows)

            source = projection(19)
            target = projection(73)
            keys = [*target.rows, 0, 0]
            index = screen.Index(target, keys)
            answers = [scalar(r, source.defaults, target, keys) for r in source.rows.values()]
            for nearest in (False, True):
                for answer, hit in zip(answers, index.compare(source, source.rows, nearest)):
                    eligible = sum(1 << i for i in answer)
                    distance = min(map(len, answer.values()), default=None)
                    if not nearest and distance:
                        distance = None
                    best = [i for i in answer if len(answer[i]) == distance]
                    cells = answer[best[0]] if best else ()
                    self.assertEqual(hit, screen.Result(eligible, sum(1 << i for i in best),
                                                        distance, cells))

    def test_carries_preserve_ties_and_ineligible_columns(self):
        for count in (1, 2, 3, 7, 63, 64, 255, 256, 2048, 2051):
            failures = [0b1011] * count + [0b1000]
            self.assertEqual(screen.closest(failures, 0b1011), (count, 0b0011))
        self.assertEqual(screen.closest([], 15), (0, 15))

    def test_weighted_counts_are_unsigned(self):
        self.assertEqual(screen.distances([(0, 11), (7, 0)]), [])
        for pair in ((-1, 1), (7, -1)):
            with self.assertRaises(ValueError):
                screen.distances([pair])

    def test_carry_save_preserves_each_receiver_and_shared_sum(self):
        rng = random.Random(984)
        for width in (1, 7, 65, 257, 4151):
            full = (1 << width) - 1
            for length in (0, 1, 2, 3, 19, 51):
                initial = [rng.getrandbits(width) for _ in range(6)]
                shared = initial.copy()
                terms = [(rng.getrandbits(width), rng.randrange(2049)) for _ in range(length)]
                added = screen.distances(iter(terms), shared)
                self.assertEqual(shared, initial)
                expect = [sum(1 << i for i, plane in enumerate(initial) if plane >> j & 1)
                          + sum(n for m, n in terms if m >> j & 1) for j in range(width)]
                self.assertEqual(len(added), max(len(initial), max(expect).bit_length()))
                actual = [sum(1 << i for i, plane in enumerate(added) if plane >> j & 1)
                          for j in range(width)]
                self.assertEqual(actual, expect)
                for allowed in (0, full, rng.getrandbits(width)):
                    least = min((n for j, n in enumerate(expect) if allowed >> j & 1),
                                default=None)
                    winners = sum(1 << j for j, n in enumerate(expect) if n == least) & allowed
                    self.assertEqual(screen.minimum(added, allowed), (least, winners))

    def test_many_identical_contributions_and_sparse_high_bits(self):
        mask = (1 << 85000) | 3
        for n in (1, 2, 3, 7, 8, 127, 2047, 2048, 2051):
            total = n + 8191
            expected = [mask if total >> i & 1 else 0 for i in range(total.bit_length())]
            self.assertEqual(screen.distances([(mask, 1)] * n, [mask] * 13), expected)
        self.assertEqual(screen.distances([(0, 1 << 80)], [0, 0]), [0, 0])

    def test_partial_bits_listed_sets_and_exact_override(self):
        row = Row("outer", PC, 1, {1: exact(19), 2: (0, 1)}, a=(1, 1), y=exact(4),
                  ones=[(2, 1), (CELL_A, 2), (CELL_X, 3), (CELL_X, 4)])
        for version in (5, 6, 7):
            data = compact([(row, [])], {1: 4, 2: 2}, version)
            self.assertEqual(data[4], version)
            answer = screen.extract(data, [(0, -1)])
            self.assertEqual(answer.rows[0, -1], screen.Row(PC, {
                1: 1 << 19, 2: 5, CELL_A: 10, CELL_X: 1, CELL_Y: 16}))
            # On reception, even a known byte must fit its table.
            index = screen.Index(answer, answer.rows)
            hit, = index.compare(answer, answer.rows, True)
            self.assertEqual(hit, screen.Result(1, 1, 1, (1,)))

    def test_exit_delta_is_relative_to_previous_exit(self):
        root = Row("root", PC, 8, {45: exact(19)})
        first = replace(root, pc=0x8057, ram={46: exact(20)}, ones=[(CELL_A, 1)])
        final = replace(first, ram={46: exact(20), 47: exact(42)})
        second = replace(root, g=6)
        data = compact([(root, [first, final]), (second, [root])])
        picked = screen.extract(data, [(0, 1), (1, -1)])
        self.assertEqual(picked.rows[0, 1], screen.Row(0x8057, {
            46: 1 << 20, 47: 1 << 42, CELL_A: 15}))
        self.assertEqual(picked.rows[1, -1], screen.Row(PC, {45: 1 << 19}))

    def test_invalid_indices_and_masks(self):
        root = Row("first", PC, 8, {})
        data = compact([(root, [root])])
        for picked in ([], [(-1, 0)], [(0, -2)], [(0, 1)], [(1, 0)]):
            with self.assertRaises(ValueError):
                screen.extract(data, picked)
        for row in (replace(root, a=(4, 1)), replace(root, ones=[(CELL_X, 999)]),
                    replace(root, ones=[(2051, 0)]),
                    replace(root, ram={1: exact(8)}, ones=[(1, 4)])):
            with self.assertRaises(ValueError):
                screen.extract(compact([(row, [])]), [(0, -1)])
        reader = bookstats.Reader(data)
        reader.tables()
        altered = bytearray(data)
        struct.pack_into("<I", altered, reader.kinds_at + 48, 99)
        with self.assertRaises(ValueError):
            screen.extract(altered, [(0, -1)])

    def test_optional_flag_domains(self):
        base = Row("start", PC, 0, {})
        rows = [replace(base, pending=n) for n in (0, 1, 2)]
        keys = [(j, -1) for j in range(3)]
        for version in (5, 7):
            data = compact([(r, []) for r in rows], version=version)
            old = screen.extract(data, keys)
            self.assertEqual(len(old.defaults), 2051)
            self.assertEqual(len(set(tuple(r.cells.items()) for r in old.rows.values())), 1)
            now = screen.extract(data, keys, flags=True)
            self.assertEqual(now.defaults[2051:], (3,) * 6)
            hits = screen.Index(now, keys, [2053]).compare(now, keys, False)
            self.assertEqual([r.winners for r in hits], [5, 6, 4])
            one = screen.Index(now, keys[:1], [2053, 2053])
            nearest = list(one.compare(now, keys, True))
            self.assertEqual([r.distance for r in nearest], [0, 1, 1])
            self.assertEqual(nearest[-1].cells, (2053,))
            with self.assertRaisesRegex(ValueError, "widths"):
                list(one.compare(old, keys, False))

    def test_flag_positions_and_validation(self):
        base = Row("start", PC, 0, {})
        changed = replace(base, enabled=2, vblank=1, pending=0, inhibit=1, strobe=2)
        data = compact([(changed, [])])
        table = screen.extract(data, [(0, -1)], flags=True)
        cells = table.rows[0, -1].cells
        actual = [cells.get(c, table.defaults[c]) for c in range(2051, 2057)]
        self.assertEqual(actual, [3, 2, 1, 2, 3, 1])
        broken = compact([(replace(base, pending=3), [])])
        with self.assertRaisesRegex(ValueError, "state flag"):
            screen.extract(broken, [(0, -1)], flags=True)

    def test_priority_stops_before_building_the_remaining_set(self):
        class NoScan(dict):
            def keys(self):
                raise AssertionError("visited irrelevant cells")

        dest = screen.Projection((3, 3, 3), {0: screen.Row(PC, {2: 1})})
        src = screen.Projection((3, 3, 3), {0: screen.Row(PC, NoScan({2: 2}))})
        result, = screen.Index(dest, [0], [2]).compare(src, [0], False)
        self.assertEqual(result, screen.Result(1, 0, None, ()))

    def test_priority_preserves_all_byte_matches_and_nearest_ties(self):
        rng = random.Random(2061)
        width = 22

        def random_table():
            defaults = tuple(rng.randrange(1, 256) for _ in range(width))
            rows = {}
            for key in range(47):
                cells = {i: rng.randrange(1, 256) for i in rng.sample(range(width), 5)}
                rows[key] = screen.Row(rng.choice((None, PC, PC + 1)), cells)
            return screen.Projection(defaults, rows)

        for _ in range(3):
            src, dest = random_table(), random_table()
            original = screen.Index(dest, dest.rows)
            fast = screen.Index(dest, dest.rows, [14, 3, 14, 8, 1])
            for nearest in (True, False):
                first = list(original.compare(src, src.rows, nearest))
                second = list(fast.compare(src, src.rows, nearest))
                self.assertEqual(first, second)


class CompatibilityCommand(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.rltj"
        self.dest = self.root / "dest.rltj"
        self.queries = self.root / "queries.tsv"
        self.receivers = self.root / "receivers.tsv"
        first = Row("first", PC, 7, {})
        changed = replace(first, ram={5: exact(1)})
        other = replace(first, pc=0x8057)
        self.source.write_bytes(compact([(first, [changed, other])], {5: 3}))
        self.dest.write_bytes(compact([(first, []), (changed, [])], {5: 3, 11: 4}))
        self.queries.write_text("label\tcontract\texit\n42\t0\t0\n7\t0\t1\n")
        self.receivers.write_text("label\tcontract\n25\t0\n")

    def cli(self, *args, status=0):
        cmd = [sys.executable, "-B", screen.__file__, self.source, self.queries,
               self.receivers, *args]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertIn("error:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(result.stdout, "")
            return
        self.assertEqual(result.stderr, "")
        return list(csv.reader(io.StringIO(result.stdout), delimiter="\t"))[1:]

    def test_receiver_labels_and_pc_filter(self):
        self.receivers.write_text("label\tcontract\n4\t0\n3\t0\n")
        first, other = self.cli("--list", "--nearest")
        self.assertEqual(first, ["42", "2", "2", "4", "0", "", "4,3"])
        self.assertEqual(other, ["7", "0", "0", "", "", "", ""])

    def test_cross_book_default_and_nearest(self):
        self.receivers.write_text("label\tcontract\n25\t1\n9\t0\n")
        self.assertEqual(self.cli("--into", self.dest)[0], ["42", "2", "0", "", "", "", ""])
        first, _ = self.cli("--nearest", "--list", "--into", self.dest)
        self.assertEqual(first, ["42", "2", "0", "25", "1", "11", ""])

    def test_early_flags_including_unknown_receivers(self):
        base = Row("base", PC, 0, {})
        ready = replace(base, pending=1)
        either = replace(base, pending=2)
        self.source.write_bytes(compact([(base, [ready, either]), (either, [])]))
        self.receivers.write_text("label\tcontract\n4\t0\n3\t1\n")
        legacy = self.cli("--list")
        self.assertEqual([r[-1] for r in legacy], ["4,3", "4,3"])
        rows = self.cli("--flags", "--list", "--first", "2053", "--first", "0x22")
        self.assertEqual([r[-1] for r in rows], ["3", "3"])
        self.assertEqual(rows, self.cli("--flags", "--list"))
        self.cli("--first", "2053", status=2)
        self.cli("--flags", "--first", "2057", status=2)
        self.cli("--first", "-1", status=2)

    def test_invalid_selections(self):
        for invalid in ("label\tcontract\n", "x\ty\n1\t2\n",
                        "label\tcontract\n1\t0\n01\t0\n",
                        "label\tcontract\n1\t-1\n",
                        "label\tcontract\texit\n1\t0\t0\n"):
            self.receivers.write_text(invalid)
            self.cli(status=2)
