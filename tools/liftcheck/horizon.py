#!/usr/bin/env python3
"""Find the largest simultaneous price increases permitted by a routing index.

An owner must cover every exit. Each exit can use any one of its listed
receivers. Costs are nonnegative spare credits supplied by the caller.
This plans work. Only the checker can establish coverage and actual prices.
"""
import argparse
from array import array
from collections import defaultdict
import csv
from hashlib import sha256
from heapq import heapify, heappop, heappush
import json
from pathlib import Path
import sys

if __package__:
    from . import frontier, impact
else:
    import frontier
    import impact


LINK = ("source", "exit", "target", "spare")
CREDIT = ("label", "credit")


def natural(n):
    if type(n) is not int or n < 0:
        raise ValueError("expected a nonnegative integer")
    return n


def incoming():
    return array("Q")


class Routing:
    """Reusable reverse index. Keep one 48-bit key per incoming transfer."""

    def __init__(self, graph, prices, alternatives=()):
        self.dest = {}
        self.spare = {}
        self.members = set()
        self.back = defaultdict(incoming)
        self.menu = {}
        if not graph or graph.keys() != prices.keys():
            raise ValueError("supply margins for exactly the indexed rows")
        for u, targets in graph.items():
            if not impact.GATE <= natural(u) < 2 * impact.GATE or len(targets) > 65535:
                raise ValueError("invalid source or exit count")
            costs = tuple(prices[u])
            if len(costs) != len(targets):
                raise ValueError("exit count disagrees with margins")
            self.dest[u] = tuple(targets)
            self.spare[u] = costs
            for j, v in enumerate(targets):
                natural(costs[j])
                self._link(graph, u << 16 | j, v)
        for u, j, v, cost in alternatives:
            if natural(u) not in graph or natural(j) >= len(graph[u]):
                raise ValueError("unknown source or exit")
            key = u << 16 | j
            options = self.menu.setdefault(key, {self.dest[u][j]: self.spare[u][j]})
            self._link(graph, key, v)
            if v in options:
                raise ValueError("duplicate receiver at an exit")
            options[v] = natural(cost)

    def _link(self, graph, key, v):
        if natural(v) < impact.GATE:
            self.members.add(v)
        elif v not in graph:
            raise ValueError("receiver missing from index at label %d" % v)
        self.back[v].append(key)

    def solve(self, limit, bounds=None):
        """Greatest credits up to limit. A member has zero unless specified.

        Finalize labels in increasing order. One exit gives an upper bound
        only after *all* its options have been finalized. Nonnegative margins
        mean that no unfinished option can lower the next label popped.
        Cycles with no tighter bound keep the limit. Only traverse arrivals
        at labels below the limit, including when reusing the index.
        """
        natural(limit)
        costs = dict.fromkeys(self.members, 0)
        for v, b in (bounds or {}).items():
            if natural(v) not in self.dest and v not in self.members:
                raise ValueError("bound on an unknown label")
            costs[v] = min(limit, natural(b))
        queue = [(c, v) for v, c in costs.items() if c < limit]
        heapify(queue)
        reason = {}
        pending = {}
        while queue:
            cost, v = heappop(queue)
            if cost != costs[v]:
                continue
            for key in self.back.get(v, ()):
                u, j = key >> 16, key & 65535
                options = self.menu.get(key)
                if options is None:
                    upper = cost + self.spare[u][j]
                else:
                    left, previous = pending.get(key, (len(options), 0))
                    upper = max(previous, cost + options[v])
                    if left > 1:
                        pending[key] = left - 1, upper
                        continue
                    del pending[key]
                if upper < costs.get(u, limit):
                    costs[u] = upper
                    reason[u] = j
                    heappush(queue, (upper, u))
        return Result(self, limit, costs, reason)


class Result:
    def __init__(self, graph, limit, costs, reason):
        self.graph = graph
        self.limit = limit
        self.costs = costs
        self.reason = reason

    def credit(self, label):
        if natural(label) not in self.graph.dest and label not in self.graph.members:
            raise ValueError("unknown label")
        return self.costs.get(label, self.limit)

    def blockers(self, roots):
        """Return one limiting exit per blocked row and all its alternatives."""
        seen = {}
        todo = list(roots)
        while todo:
            u = todo.pop()
            if u in seen:
                continue
            if self.credit(u) == self.limit:
                raise ValueError("no shortfall below the limit")
            j = self.reason.get(u)
            seen[u] = j
            if j is not None:
                options = self.graph.menu.get(u << 16 | j)
                todo.extend(options or (self.graph.dest[u][j],))
        return seen

    def _validate(self, requests):
        for u, need in requests.items():
            if natural(u) not in self.graph.dest or natural(need) > self.credit(u):
                raise ValueError("unknown or infeasible request")

    def trim_members(self, requests, order=None):
        """Keep an inclusion-minimal set of member credits for feasible requests.

        Try withdrawals in the supplied order (default: increasing label).
        Other bounds stay fixed. A failed withdrawal can never become feasible
        after more credits are withdrawn, so a single pass suffices. Different
        orders may give different sizes. The original result is unchanged.
        """
        self._validate(requests)
        members = self.graph.members
        if order is None:
            order = sorted(members)
        else:
            order = [natural(v) for v in order]
            if len(order) != len(members) or set(order) != members:
                raise ValueError("supply every member exactly once")
        result = Result(self.graph, self.limit, self.costs.copy(), self.reason.copy())
        for v in order:
            if result.costs[v]:
                result._try_withdraw(v, requests)
        return result

    def _try_withdraw(self, member, requests):
        """Propagate only decreases. Discard a trial at the first unmet request."""
        graph = self.graph
        changed = {member: (0, None)}

        def credit(v):
            if v in changed:
                return changed[v][0]
            return self.costs.get(v, self.limit)

        queue = [(0, member)]
        while queue:
            cost, v = heappop(queue)
            if cost != changed[v][0]:
                continue
            for key in graph.back.get(v, ()):
                u, j = key >> 16, key & 65535
                old = credit(u)
                if cost >= old:
                    continue
                options = graph.menu.get(key)
                if options is None:
                    ceiling = cost + graph.spare[u][j]
                else:
                    # An exit needs only one viable receiver. Include decreases
                    # discovered during this trial, even on paths that rejoin.
                    ceiling = max(c + credit(t) for t, c in options.items())
                if ceiling < requests.get(u, 0):
                    return
                if ceiling < old:
                    changed[u] = ceiling, j
                    heappush(queue, (ceiling, u))
        for u, (new_credit, j) in changed.items():
            self.costs[u] = new_credit
            if j is not None:
                self.reason[u] = j

    def plan(self, requests):
        """Choose a single receiver per exit, preserving usable existing links.

        Send the undischarged credit forward. Process the largest request
        first so even a shared row or a return needs only one decision.
        """
        self._validate(requests)
        required, changed = {}, {}
        queue = []
        for u, need in requests.items():
            if need:
                required[u] = need
                queue.append((-need, u))
        heapify(queue)
        while queue:
            neg, u = heappop(queue)
            if -neg != required[u] or u in self.graph.members:
                continue
            for j, v in enumerate(self.graph.dest[u]):
                need = -neg - self.graph.spare[u][j]
                if need > self.costs.get(v, self.limit):
                    options = self.graph.menu[u << 16 | j]
                    v = min((t for t, c in options.items()
                             if self.costs.get(t, self.limit) + c >= -neg),
                            key=lambda t: (-options[t], t))
                    changed[u, j] = v
                    need = -neg - options[v]
                if need > required.get(v, 0):
                    required[v] = need
                    heappush(queue, (-need, v))
        return required, changed

def integers(path, header, pins):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular input file")
    hashed = sha256()
    with path.open("rb") as f:
        def lines():
            for raw in f:
                hashed.update(raw)
                yield raw.decode("utf-8")
        reader = csv.reader(lines(), delimiter="\t", strict=True)
        if tuple(next(reader, ())) != header:
            raise ValueError("expected columns " + ", ".join(header))
        for row in reader:
            if len(row) != len(header):
                raise ValueError("wrong field count on line %d" % reader.line_num)
            yield tuple(map(frontier.number, row))
    pins[path] = hashed.hexdigest()


def credits(path, pins):
    result = {}
    for label, value in integers(path, CREDIT, pins):
        if label in result:
            raise ValueError("duplicate credit for label %d" % label)
        result[label] = value
    return result


def prices(graph, rows):
    result = {u: [] for u in graph}
    for u, j, v, margin in rows:
        if (u not in graph or j != len(result[u]) or j >= len(graph[u])
                or graph[u][j] != v):
            raise ValueError("expected indexed targets in exit order per source")
        result[u].append(margin)
    return result


def run(args):
    graph, _ = impact.read_index(args.index, args.expect)
    pins = {}
    costs = prices(graph, integers(args.prices, LINK, pins))
    extra = integers(args.alternatives, LINK, pins) if args.alternatives else ()
    routing = Routing(graph, costs, extra)
    del costs, graph
    bounds = credits(args.bounds, pins) if args.bounds else {}
    requests = credits(args.requests, pins)
    if not requests or any(u not in routing.dest or n > args.limit for u, n in requests.items()):
        raise ValueError("request one or more indexed rows within the limit")
    sol = routing.solve(args.limit, bounds)
    blocked = [u for u, n in requests.items() if sol.credit(u) < n]
    if args.trim_members and not blocked:
        order = [v for v in bounds if v in routing.members]
        order.extend(sorted(routing.members - bounds.keys()))
        sol = sol.trim_members(requests, order)
    answer = dict(index_sha256=args.expect, limit=args.limit, blocked=len(blocked),
                  roots=[[u, n, sol.credit(u)] for u, n in sorted(requests.items())])
    answer["inputs"] = {key: pins[p] for key in ("prices", "alternatives", "requests", "bounds")
                        if (p := getattr(args, key)) is not None}
    if blocked:
        explanation = sol.blockers(blocked)
        answer["limiting"] = [[u, j, sol.credit(u)] for u, j in sorted(explanation.items())]
    else:
        needed, edits = sol.plan(requests)
        if args.trim_members:
            answer["members"] = sorted((v, sol.costs[v]) for v in routing.members if sol.costs[v])
        answer["required"] = sorted(needed.items())
        answer["edits"] = [[u, j, routing.dest[u][j], t] for (u, j), t in sorted(edits.items())]
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", required=True, type=Path, help="routing index from impact.py")
    parser.add_argument("--expect", required=True, help="expected routing index SHA-256")
    parser.add_argument("--prices", required=True, type=Path, help="source, exit, target, spare TSV")
    parser.add_argument("--alternatives", type=Path, help="extra receivers in the same format")
    parser.add_argument("--limit", required=True, type=frontier.number, help="credit cap at every row")
    parser.add_argument("--requests", required=True, type=Path, help="label, credit TSV")
    parser.add_argument("--bounds", type=Path, help="label, credit TSV giving available credit")
    parser.add_argument("--trim-members", action="store_true",
                        help="try removing member credits one at a time in bounds file order")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args), sort_keys=True))
    except (OSError, ValueError, OverflowError, csv.Error) as exc:
        print("horizon: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
