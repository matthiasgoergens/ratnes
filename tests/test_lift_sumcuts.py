from itertools import product
import random
import unittest

from tools.liftcheck.sumcuts import FULL, IncrementCuts


def mask(values):
    return sum(1 << n for n in set(values))


class TestIncrementCuts(unittest.TestCase):
    def test_exact_and_one_too_low(self):
        tables = [range(256), [7 if i % 8 == 0 else 0 for i in range(256)]]
        plan = IncrementCuts(9, [[(3, 0), (9, 1)]], tables)
        before = {3: mask([1, 6]), 9: mask([7, 8])}
        saved = before.copy()
        self.assertEqual(plan.unresolved(before, [(0, 13)]), ())
        self.assertEqual(plan.unresolved(before, [(0, 12)]), (0,))
        self.assertEqual(before, saved)

    def test_wrap_and_every_singleton(self):
        plan = IncrementCuts(9, [[(9, 0)]], [range(256)])
        for n in range(256):
            after = (n + 1) % 256
            self.assertFalse(plan.unresolved({9: 1 << n}, [(0, after)]))
            if after:
                self.assertTrue(plan.unresolved({9: 1 << n}, [(0, after - 1)]))
        self.assertFalse(plan.unresolved({9: 1 << 255}, [(0, 0)]))

    def test_unknowns_and_unaffected_limits(self):
        sums = [[(8, 0)], [(9, 0), (8, 0)], [(9, 0)]]
        plan = IncrementCuts(9, sums, [range(256)])
        self.assertEqual(plan.unresolved({}, [(0, 0), (1, 509), (2, 255)]), (1,))
        self.assertEqual(plan.unresolved({9: FULL}, [(1, 510), (2, 254)]), (2,))

    def test_caps_do_not_exchange_credit(self):
        sums = [[(7, 0), (9, 0)], [(9, 1)]]
        plan = IncrementCuts(9, sums, [range(256), reversed(range(256))])
        self.assertEqual(plan.unresolved({7: 1, 9: 1}, [(0, 200), (1, 253)]), (1,))

    def test_cache_is_private_to_weights(self):
        a = IncrementCuts(9, [[(9, 0)]], [[0] * 256])
        b = IncrementCuts(9, [[(9, 0)]], [[1] * 256])
        self.assertFalse(a.unresolved({}, [(0, 0)]))
        self.assertTrue(b.unresolved({}, [(0, 0)]))
        self.assertFalse(a.unresolved({}, [(0, 0)]))

    def test_enumerate_independent_domains(self):
        rng = random.Random(42)
        tables = [[rng.randrange(1024) for _ in range(256)] for _ in range(3)]
        plan = IncrementCuts(1, [[(0, 0), (1, 1), (2, 2)]], tables)
        for _ in range(100):
            domains = [rng.sample(range(256), rng.randint(1, 7)) for _ in range(3)]
            bound = max(tables[0][a] + tables[1][(b + 1) % 256] + tables[2][c]
                        for a, b, c in product(*domains))
            masks = {c: mask(d) for c, d in enumerate(domains)}
            self.assertFalse(plan.unresolved(masks, [(0, bound)]))
            self.assertEqual(plan.unresolved(masks, [(0, bound - 1)]), (0,))

    def test_bad_input(self):
        for table in ([0] * 255, [0] * 255 + [-1]):
            with self.assertRaises(ValueError):
                IncrementCuts(9, [[(9, 0)]], [table])
        with self.assertRaises(ValueError):
            IncrementCuts(9, [[(9, 1)]], [range(256)])
        plan = IncrementCuts(9, [[(9, 0)]], [range(256)])
        for bad in (0, -1, True, FULL + 1):
            with self.assertRaises(ValueError):
                plan.unresolved({9: bad}, [(0, 256)])
        for limits in ([(-1, 1)], [(1, 1)], [(0, -1)]):
            with self.assertRaises(ValueError):
                plan.unresolved({}, limits)
