from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from tools.liftcheck import horizon, impact


A, B, C, D, E, F = range(impact.GATE, impact.GATE + 6)


def greatest(graph, prices, extra, bounds, limit):
    """Enumerate all price assignments, keeping each component's best value."""
    menu = {(u, j): [(v, prices[u][j])] for u in graph for j, v in enumerate(graph[u])}
    for u, j, v, c in extra:
        menu[u, j].append((v, c))
    best = dict.fromkeys(graph, 0)
    for values in product(*(range(min(bounds.get(u, limit), limit) + 1) for u in graph)):
        assignment = dict(zip(graph, values))
        assignment.update({u: min(limit, bounds.get(u, 0)) for u in (2, 4)})
        if all(any(assignment[u] <= assignment[t] + c for t, c in options)
               for (u, _), options in menu.items()):
            for u in graph:
                best[u] = max(best[u], assignment[u])
    return best, menu


class HorizonTests(unittest.TestCase):
    def test_accumulate_on_a_path_and_share_the_tightest_demand(self):
        graph = {A: (B, C), B: (D,), C: (D,), D: (4,)}
        prices = {A: (4, 0), B: (1,), C: (2,), D: (6,)}
        model = horizon.Routing(graph, prices)
        sol = model.solve(13)
        self.assertEqual(sol.credit(A), 8)
        self.assertEqual(sol.blockers([A]), {A: 1, C: 0, D: 0, 4: None})
        self.assertEqual(sol.plan({A: 8}), ({A: 8, C: 8, D: 6, B: 4}, {}))
        self.assertEqual(sol.plan({A: 7, B: 7})[0][D], 6)
        self.assertEqual(model.solve(13, {4: 5}).credit(A), 13)
        self.assertEqual(model.solve(13, {D: 1}).credit(A), 3)
        self.assertEqual(sol.credit(A), 8)
        with self.assertRaises(ValueError):
            sol.plan({A: 9})

    def test_one_choice_covers_an_exit_but_all_exits_must_work(self):
        graph = {A: (B, B), B: (4,), C: (4,), D: (4,)}
        costs = {A: (1, 0), B: (1,), C: (4,), D: (6,)}
        choices = [(A, 0, C, 3), (A, 1, D, 0), (A, 0, D, 0)]
        sol = horizon.Routing(graph, costs, choices).solve(20)
        self.assertEqual(sol.credit(A), 6)
        self.assertEqual(sol.plan({A: 6}), ({A: 6, C: 3, D: 6}, {(A, 0): C, (A, 1): D}))
        self.assertEqual(sol.plan({A: 2}), ({A: 2, B: 1, D: 2}, {(A, 1): D}))
        self.assertEqual(sol.blockers([A]), {A: 1, B: 0, D: 0, 4: None})

    def test_cycles_and_exits_without_successors(self):
        graph = {A: (B,), B: (A, 4), C: (C,), D: (), E: (4,)}
        margins = {A: (0,), B: (0, 3), C: (0,), D: (), E: (0,)}
        sol = horizon.Routing(graph, margins, [(E, 0, C, 0)]).solve(10)
        self.assertEqual([sol.credit(u) for u in graph], [3, 3, 10, 10, 10])
        self.assertEqual(sol.blockers([A]), {A: 0, B: 1, 4: None})
        self.assertEqual(sol.plan({E: 10}), ({E: 10, C: 10}, {(E, 0): C}))
        with self.assertRaises(ValueError):
            sol.blockers([E])

    def test_many_rows_without_recursion_and_wide_credit(self):
        n = 10003
        graph = {u: (u + 1,) for u in range(A, A + n)}
        graph[A + n] = (4,)
        value = 1 << 70
        prices = {u: (value,) for u in graph}
        sol = horizon.Routing(graph, prices).solve((n + 2) * value)
        self.assertEqual(sol.credit(A), (n + 1) * value)
        self.assertEqual(len(sol.blockers([A])), n + 2)
        self.assertEqual(len(sol.plan({A: (n + 1) * value})[0]), n + 1)

    def test_wide_labels_and_last_exit(self):
        top = 2 * impact.GATE - 1
        grid = {top: (4,) * 65535}
        cost = {top: (1000,) * 65534 + (0,)}
        res = horizon.Routing(grid, cost, [(top, 65534, 2, 1)]).solve(20)
        self.assertEqual(res.credit(top), 1)
        self.assertEqual(res.plan({top: 1})[1], {(top, 65534): 2})
        self.assertEqual(res.blockers([top]), {top: 65534, 2: None, 4: None})

    def test_brute_force_simultaneous_assignments_and_plans(self):
        rng = random.Random(27373)
        for _ in range(200):
            labels = list(range(A, A + rng.randint(1, 4)))
            targets = labels + [2, 4]
            limit = rng.randrange(5)
            graph, margins, extra = {}, {}, []
            for u in labels:
                graph[u] = rng.choices(targets, k=rng.randrange(4))
                margins[u] = [rng.randrange(4) for t in graph[u]]
                for j, v in enumerate(graph[u]):
                    for t in targets:
                        if v != t and rng.random() < 0.24:
                            extra.append((u, j, t, rng.randrange(4)))
            model = horizon.Routing(graph, margins, extra)
            bounds = {u: rng.randrange(6) for u in labels + sorted(model.members) if rng.random() < 0.5}
            sol = model.solve(limit, bounds)
            best, menu = greatest(graph, margins, extra, bounds, limit)
            self.assertEqual({u: sol.credit(u) for u in labels}, best)
            needs, edits = sol.plan(best)
            for u, value in best.items():
                self.assertEqual(needs.get(u, 0), value)
            for u, j in menu:
                v = edits.get((u, j), graph[u][j])
                m = dict(menu[u, j])[v]
                self.assertLessEqual(best[u], needs.get(v, 0) + m)
            for v in model.members:
                self.assertLessEqual(needs.get(v, 0), bounds.get(v, 0))
            self.check_limited(sol, menu, best, bounds, limit)

    def check_limited(self, sol, menu, best, bounds, limit):
        restricted = [u for u in best if best[u] < limit]
        reason = sol.blockers(restricted)
        # The limiting exits should prove every upper bound starting only
        # from input ceilings. A circular argument can never remove a row.
        todo = dict(reason)
        while todo:
            before = len(todo)
            for u, j in list(todo.items()):
                if j is None:
                    self.assertEqual(sol.credit(u), bounds.get(u, 0))
                elif any(t in todo for t, _ in menu[u, j]):
                    continue
                else:
                    self.assertTrue(all(t in reason for t, _ in menu[u, j]))
                    self.assertEqual(sol.credit(u), max(sol.credit(t) + c for t, c in menu[u, j]))
                del todo[u]
            self.assertLess(len(todo), before)

    def test_trimming_keeps_the_original_and_obeys_withdrawal_order(self):
        graph = {A: (B, C), B: (1,), C: (2,), D: (3,)}
        routing = horizon.Routing(graph, {u: (0,) * len(t) for u, t in graph.items()},
                                  [(A, 0, D, 0), (A, 1, D, 0)])
        original = routing.solve(10, {1: 9, 2: 9, 3: 7})
        shared = original.trim_members({A: 6})
        separate = original.trim_members({A: 6}, [3, 2, 1])
        self.assertEqual([original.credit(i) for i in [A, 1, 2, 3]], [9, 9, 9, 7])
        self.assertEqual([shared.credit(i) for i in [A, 1, 2, 3]], [7, 0, 0, 7])
        self.assertEqual([separate.credit(i) for i in [A, 1, 2, 3]], [9, 9, 9, 0])
        self.assertEqual(shared.plan({A: 6}), ({A: 6, D: 6, 3: 6}, {(A, 0): D, (A, 1): D}))
        for order in ([1, 2], [2, 1, 1], [True, 2, 3], [1, 2, A]):
            with self.assertRaises(ValueError):
                original.trim_members({A: 6}, order)
        for request in ({A: 10}, {E: 0}, {2: 1}, {A: -1}):
            with self.assertRaises(ValueError):
                original.trim_members(request)

    def test_trimming_through_a_cycle_and_repeated_receivers(self):
        routing = horizon.Routing({A: (B, B), B: (A, 2), C: (4,)},
                                  {A: (0, 2), B: (0, 3), C: (0,)},
                                  [(B, 1, C, 1), (A, 1, C, 0)])
        initial = routing.solve(10, {2: 5, 4: 8, C: 6})
        trimmed = initial.trim_members({A: 7, C: 5})
        self.assertEqual([trimmed.credit(x) for x in (A, B, C, 2, 4)], [7, 7, 6, 0, 8])
        self.assertEqual(trimmed.plan({A: 7})[1], {(B, 1): C})
        self.assertEqual(trimmed.trim_members({}).credit(A), 3)

    def test_trimming_matches_exhaustive_price_assignments(self):
        rng = random.Random(17413)
        for _ in range(160):
            graph, costs, extra = {}, {}, []
            for u in (A, B, C):
                graph[u] = rng.choices([A, B, C, 2, 4], k=rng.randrange(4))
                costs[u] = [rng.randrange(3) for v in graph[u]]
                for j, v in enumerate(graph[u]):
                    for t in (A, B, C, 2, 4):
                        if v != t and rng.random() < 0.25:
                            extra.append((u, j, t, rng.randrange(3)))
            model = horizon.Routing(graph, costs, extra)
            order = sorted(model.members, reverse=bool(rng.randrange(2)))
            limit = rng.randrange(5)
            bounds = {u: rng.randrange(6) for u in [C] + order}
            sol = model.solve(limit, bounds)
            want = {u: rng.randrange(1 + sol.credit(u)) for u in (A, B)}
            trimmed = sol.trim_members(want, iter(order))
            for v in order:
                proposed = dict(bounds)
                proposed[v] = 0
                best, _ = greatest(graph, costs, extra, proposed, limit)
                if all(best[k] >= n for k, n in want.items()):
                    bounds = proposed
            best, menu = greatest(graph, costs, extra, bounds, limit)
            self.assertEqual({u: trimmed.credit(u) for u in graph}, best)
            for v in order:
                self.assertEqual(trimmed.credit(v), min(limit, bounds[v]))
            self.check_limited(trimmed, menu, best, bounds, limit)

    def test_bad_input(self):
        graph, costs = {A: (4,)}, {A: (2,)}
        for bad in ({}, {A: ()}, {A: (-1,)}, {A: (1.5,)}, {A: (True,)}):
            with self.assertRaises(ValueError):
                horizon.Routing(graph, bad)
        for bad in ((B, 0, 4, 1), (A, 1, 4, 0), (A, 0, B, 2), (A, 0, 4, 1),
                    (A, 0, 2, -1), (A, 0, -1, 0), (A, -1, 4, 0)):
            with self.assertRaises(ValueError):
                horizon.Routing(graph, costs, [bad])
        with self.assertRaises(ValueError):
            horizon.Routing({A: (B,)}, costs)
        model = horizon.Routing(graph, costs)
        for cap, extra in ((-1, {}), (1, {B: 0}), (1, {A: -10})):
            with self.assertRaises(ValueError):
                model.solve(cap, extra)

    def test_cli_and_pins(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = [dict(path="book", sha256="0" * 64, gate_rows=2)]
            index = root / "graph.json"
            pin = impact.save_index(index, {A: (B,), B: (4,)}, files)
            prices, asks, alts, bounds = [root / name for name in ("prices", "asks", "alts", "bounds")]
            link = "source\texit\ttarget\tspare\n"
            prices.write_text(link + f"{A}\t0\t{B}\t0\n{B}\t0\t4\t3\n")
            asks.write_text(f"label\tcredit\n{A}\t5\n")
            alts.write_text(link + f"{A}\t0\t4\t4\n")
            bounds.write_text("label\tcredit\n4\t1\n")
            cmd = [sys.executable, "-B", horizon.__file__, "--index", index, "--expect", pin,
                   "--prices", prices, "--requests", asks, "--limit", "5"]
            output = json.loads(subprocess.check_output(cmd))
            self.assertEqual(output["inputs"]["prices"], sha256(prices.read_bytes()).hexdigest())
            self.assertEqual(output["limiting"], [[4, None, 0], [A, 0, 3], [B, 0, 3]])
            cmd += ["--alternatives", alts, "--bounds", bounds]
            output = json.loads(subprocess.check_output(cmd))
            self.assertEqual(output["edits"], [[A, 0, B, 4]])
            self.assertEqual(output["required"], [[4, 1], [A, 5]])
            self.assertEqual(output["blocked"], 0)
            self.assertNotIn("members", output)
            alts.write_text(link + f"{A}\t0\t4\t4\n{A}\t0\t2\t2\n")
            bounds.write_text("label\tcredit\n4\t1\n2\t4\n")
            trimmed = json.loads(subprocess.check_output(cmd + ["--trim-members"]))
            self.assertEqual(trimmed["members"], [[2, 4]])
            self.assertEqual(trimmed["edits"], [[A, 0, B, 2]])
            self.assertEqual(trimmed["required"], [[2, 3], [A, 5]])
            prices.write_text(link + f"{A}\t0\t4\t0\n{B}\t0\t4\t3\n")
            got = subprocess.run(cmd, capture_output=True)
            self.assertEqual(got.returncode, 2)
            self.assertIn(b"exit order", got.stderr)

    def test_reject_incomplete_or_duplicate_tables(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.tsv"
            for bad in ("bad\tcredit\n", "label\tcredit\n0\t1\n0\t3\n",
                        "label\tcredit\n0\t1\t2\n", "label\tcredit\n0\t-1\n"):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    horizon.credits(path, {})
        graph = {A: (4,)}
        for rows in ([], [(A, 0, 4, 1)] * 2, [(B, 0, 4, 1)]):
            with self.assertRaises(ValueError):
                horizon.Routing(graph, horizon.prices(graph, rows))
