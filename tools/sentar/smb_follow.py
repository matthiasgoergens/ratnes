"""Bounded search over room exits and title phase on a continuous SMB path.

Keep several possible transition times until observations on the far side
separate them. A failed continuation can discard a branch. A phase change
requires replay from power-on, including checking every earlier exit.
"""
from __future__ import annotations

from collections import Counter
from typing import NamedTuple

from . import smb_countdown
from .smb_beam import advance, camera, start_game
from .smb_tempo import transition
from .smb_track import Beam, Miss, clean_track, track, valid

DELAYS = list(range(26, 490, 21))  # Same title-phase family as smb_launchers


def split(job, targets):
    """Slice by scene. Scroll in the plan can be relative or re-registered."""
    parts = []
    i = 0
    for room in job["rooms"]:
        end = i+room["size"]
        rows = [p[:] for p in targets[i:end]]
        base = rows[0][4]
        for p in rows:
            p[4] -= base
        signals = [v for v in job["signals"] if rows[0][1]-1 <= v[0] <= rows[-1][1]+1]
        settings = dict(room, width=job["width"], signals=signals)
        if job.get("paired"):
            settings["paired"] = True
        if room["level"] == 82 and "menu_delays" in job:
            settings["menu_delays"] = job["menu_delays"]
        parts.append((settings, rows))
        i = end
    for (a, _), (b, pic) in zip(parts, parts[1:]):
        if a["goal"] == "pipe":
            entry = b["first"]
            a["future"] = b["level"], [[p[1], p[4]] for p in pic[entry:entry+24]]
    return parts


def replay(lift, seed, path, parts, reports):
    """Changing the start delay must not invalidate any previous milestone."""
    state, prev = seed, 0
    for (room, targets), report in zip(parts, reports):
        at = report["accepted"]
        state = advance(lift, state, path[prev:at])
        if not valid(state, room):
            raise Miss(f"changed title phase missed {room['level']} exit at {at}")
        if room["goal"] == "axe" and abs(camera(state)-report["base"]-targets[-1][4]) > 4:
            raise Miss("ending scroll differs from the recording")
        hint = report.get("countdown")
        if hint and ("rejoined" in hint or hint["before"] == hint["target"]):
            counted = advance(lift, state, path[at:hint["target"]])
            if not smb_countdown.bonus(counted, room):
                raise Miss(f"lost time bonus in {room['level']} at {hint['target']}")
            if "rejoined" in hint and camera(counted) != hint["scroll"]:
                raise Miss(f"changed scroll during time bonus in {room['level']}")
        prev = at
    if prev != len(path):
        raise Miss("incomplete power-on path")
    return state


def register(lift, seed, start, job, targets):
    try:
        origin, state = transition(lift, seed, start-1, job["level"])
    except ValueError as exc:
        raise Miss(str(exc)) from exc
    if not start <= origin < job["end"]:
        raise Miss("entry outside the measured interval")
    base = camera(state)
    rows = [p[:4]+[base+p[4]]+p[5:] for p in targets]
    return rows, base


def phase_probe(lift, state, history, room, rows, marks):
    """Use a short prefix to rank title phases. Later check every sighting."""
    from .smb_route import phase
    if len(marks) < 4:
        return None
    if room.get("paired"):
        from .smb_menu import rank
        stop = marks[-1][0]
        if not len(history) < marks[0][0] <= stop < room["end"]:
            raise Miss("projectile observations outside paired room")
        proposal = track(lift, state, len(history)+1, dict(room, width=24), rows, until=stop)
        return rank(lift, history+proposal, marks, selected=room.get("menu_delays"))
    prefix = marks[:8]
    stop = prefix[-1][0]
    if not len(history) < prefix[0][0] <= stop < room["end"]:
        raise Miss("launcher track outside the room")
    portion = track(lift, state, len(history)+1, room, rows, until=stop)
    try:
        _, trial = phase(lift, history+portion, dict(marks=prefix, delays=DELAYS))
    except ValueError as exc:
        raise Miss(str(exc)) from exc
    delays = contenders(trial)
    if not delays:
        raise Miss("insufficient projectile agreement for title phase")
    return delays, dict(through=stop, **trial)


def matches(trial, radius=4):
    return sum(d is not None and abs(d) <= radius for d in trial["residuals"])


def capped_loss(trial, radius=4):
    """Truncated squared residuals, as in MSAC.

    An unrelated object hundreds of pixels away is no better than
    seeing nothing. Keep the original loss and every residual for audit.
    https://www.robots.ox.ac.uk/~vgg/publications/2000/Torr00/torr00.pdf
    """
    cap = (radius+1)**2
    return sum(min(d*d, cap) if d is not None else cap for d in trial["residuals"])


def close_trials(trial):
    ranked = sorted(trial["trials"], key=capped_loss)
    limit = capped_loss(ranked[0])+len(ranked[0]["residuals"])
    return [q for q in ranked if capped_loss(q) <= limit and matches(q) >= 3]


def contenders(trial):
    """A short projectile track need not identify a unique title phase.

    Preserve up to four plausible delays within one pixel per sighting
    of the leading cost. All must still win on the full set of marks.
    """
    ranked = sorted(trial["trials"], key=lambda q: q["loss"])
    limit = ranked[0]["loss"] + len(ranked[0]["residuals"])
    waits = [q["boot"] for q in ranked if q["loss"] <= limit and matches(q) >= 3]
    if matches(ranked[0]) < len(ranked[0]["residuals"]):
        waits.extend(q["boot"] for q in close_trials(trial) if q["boot"] not in waits)
    return waits[:4]


def fallback(trial, chosen, exhausted):
    """Check both residual size and support before overruling raw loss.

    With the raw missing-object cost, an arbitrarily distant lookalike
    can beat a wait explaining most of the observations. Never give a
    delay with too few matches to pass confirmation an unconditional veto.
    """
    available = [q for q in trial["trials"] if q["boot"] not in exhausted]
    plausible = [q for q in close_trials(trial) if q["boot"] not in exhausted]
    blocked = "later projectile sightings favor a competing start phase"
    if chosen not in plausible or capped_loss(chosen) != capped_loss(plausible[0]):
        raise Miss(blocked)
    result = dict(exhausted=list(exhausted), loss=chosen["loss"],
                  capped=capped_loss(chosen), boot=chosen["boot"])
    if any(q["loss"] == trial["best_loss"] for q in available):
        # An untried raw winner is a stronger challenge than a failed
        # entrance. Require a majority, plus the lowest raw cost among
        # all supported waits, including those outside the shortlist.
        count = len(chosen["residuals"])
        better = [q for q in available if q["loss"] < chosen["loss"]]
        if 2*matches(chosen) <= count or any(matches(q) >= max(3, count//2) for q in better):
            raise Miss(blocked)
        result["uncorroborated"] = [q["boot"] for q in better]
    return result


def confirm(lift, delay, path, marks, exhausted=(), peers=None):
    """Rank with the entire generated path, including late launcher tracks."""
    from .smb_route import phase
    try:
        _, trial = phase(lift, path, dict(marks=marks, delays=peers or DELAYS))
    except ValueError as exc:
        raise Miss(str(exc)) from exc
    chosen = next((q for q in trial["trials"] if q["boot"] == delay), None)
    if chosen is None or matches(chosen) < max(3, len(marks)//2):
        raise Miss("later projectile sightings do not corroborate the start phase")
    if chosen["loss"] != trial["best_loss"]:
        trial["fallback"] = fallback(trial, chosen, exhausted)
    return dict(matched=matches(chosen), total=len(marks), **trial)


def recheck(lift, initial, delay, path, track, report):
    """Check earlier gates and projectile evidence after changing the movie."""
    from .smb_route import phase
    job, targets = track
    replay(lift, initial, path, split(job, targets), report["rooms"])
    result = dict(exits=len(report["rooms"]))
    if job["marks"]:
        _, trial = phase(lift, path, dict(marks=job["marks"], delays=[delay]))
        residuals = trial["trials"][0]["residuals"]
        matched = sum(d is not None and abs(d) <= 4 for d in residuals)
        if matched < report["phase"]["full"]["matched"]:
            raise Miss("motion refinement lost projectile evidence")
        result.update(matched=matched, residuals=residuals)
    return result


class Branch(NamedTuple):
    state: bytes
    delay: int | dict
    path: bytes
    reports: list[dict]
    phase: dict


def exit_cost(report):
    """Replace the cheap forecast when the actual next room is available."""
    return report["loss"] - report.get("forecast", 0.)


def preview(lift, child, room, targets, until):
    """Score a short continuation. Never splice its presses into a full path."""
    start = len(child.path)+1
    rows, _ = register(lift, child.state, start, room, targets)
    beam = Beam(lift, child.state, start, dict(room, width=min(12, room["width"])), rows)
    beam.run(beam.first, "observe", until)
    return round(exit_cost(child.reports[-1])+beam.prefix_loss, 5)


class Search:
    """A bounded tree of generated prefixes, never a user supplied checkpoint."""
    def __init__(self, lift, job, targets):
        self.lift = lift
        self.parts = split(job, targets)
        self.marks = job["marks"]
        self.delays = job.get("pipe_delays", [])
        self.visits = Counter()
        self.rejected = []
        self.comparisons = []
        self.rollouts = []

    def solve(self, delay):
        seed, _ = start_game(self.lift, delay)
        result = self.walk(seed, delay, b"", [], {})
        if not result:
            last = max(self.rejected, key=lambda r: r["room"])
            raise ValueError(f"no sparse route in {last['level']} at pictures {last['pictures']}: "
                             f"{last['reason']}")
        delay, path, reports, phase = result
        seed, _ = start_game(self.lift, delay)
        final = replay(self.lift, seed, path, self.parts, reports)
        if self.delays:
            from .smb_pipe_timing import refine as pipe_time
            path = pipe_time(self.lift, seed, path, self.parts, reports, self.marks, self.delays)
        path = smb_countdown.refine(self.lift, seed, path, self.parts, reports, self.marks)
        if replay(self.lift, seed, path, self.parts, reports) != final:
            raise Miss("flag refinement changed the terminal state")
        stats = dict(rooms=reports, rejected=self.rejected, phase=phase, comparisons=self.comparisons,
                     rollouts=self.rollouts,
                     visits=[self.visits[i] for i in range(len(self.parts))])
        return delay, path, stats

    def expand(self, state, delay, path, reports, phase):
        depth = len(reports)
        if self.visits[depth] >= 6:
            return []
        self.visits[depth] += 1
        room, targets = self.parts[depth]
        start = len(path)+1
        try:
            rows, base = register(self.lift, state, start, room, targets)
            if room["level"] == 82 and self.marks:
                try:
                    trial = phase_probe(self.lift, state, path, room, rows, self.marks)
                except Miss as exc:
                    if room.get("menu_delays"):
                        raise
                    trial = self.scout(path, reports, str(exc))
                if trial:
                    return self.launchers(path, reports, *trial)
            exits = track(self.lift, state, start, room, rows)
            if room["goal"] == "flag":
                exits = self.flag_exits(state, start, depth, rows, exits[0])
        except Miss as exc:
            self.rejected.append(dict(room=depth, level=room["level"], after=len(path),
                                      pictures=[targets[0][0], targets[-1][0]], reason=str(exc)))
            return []
        children = []
        for keys, summary in exits:
            current = advance(self.lift, state, keys)
            report = dict(summary, base=base, goal=room["goal"], level=room["level"],
                          exits=len(exits))
            children.append(Branch(current, delay, path+keys, reports+[report], phase))
        return children

    def flag_exits(self, state, start, depth, rows, first):
        """Retain the original exit if the countdown preview misleads us."""
        if depth+1 == len(self.parts):
            return [first]
        room = self.parts[depth][0]
        alternate = smb_countdown.forecast(self.lift, state, start, first, room, rows,
                                           self.parts[depth+1], self.marks)
        if not alternate:
            return [first]
        keys, stats = alternate
        stats["loss"] = Beam(self.lift, state, start, room, rows).flag_loss(keys)
        return [alternate, first]

    def scout(self, path, reports, reason, tried=()):
        """The provisional phase can die before the first useful launcher.

        Search a separate narrow path under each phase. A coarse residual
        is only a proposal. Discard every path and test the leading phases
        at full width with the usual four-pixel confirmation.
        """
        from .smb_route import phase
        room, targets = self.parts[len(reports)]
        marks = self.marks[:8]
        stop = marks[-1][0]
        if not all(len(path) < t <= stop < room["end"] for t, *_ in marks):
            raise Miss("launcher track outside the room")
        width = min(12, room["width"])
        trials, failed = [], []
        for delay in DELAYS:
            if delay in tried:
                continue
            seed, _ = start_game(self.lift, delay)
            try:
                state = replay(self.lift, seed, path, self.parts, reports)
                rows, _ = register(self.lift, state, len(path)+1, room, targets)
                rows, masked = clean_track(rows)
                keys = track(self.lift, state, len(path)+1, dict(room, width=width), rows, until=stop)
            except Miss as exc:
                failed.append(dict(boot=delay, reason=str(exc)))
                continue
            try:
                _, result = phase(self.lift, path+keys, dict(marks=marks, delays=[delay]))
            except ValueError as exc:
                failed.append(dict(boot=delay, reason=str(exc)))
                continue
            trial = result["trials"][0]
            trials.append(dict(trial, cost=capped_loss(trial, 8), masked_pictures=masked))
        viable = sorted((q for q in trials if matches(q, 8) >= max(3, len(marks)//2)),
                        key=lambda q: q["cost"])
        if not viable:
            raise Miss(f"{reason}. No independent phase proposal through {stop}")
        info = dict(reason=reason, width=width, radius=8, failed=failed)
        return [q["boot"] for q in viable[:4]], dict(through=stop, trials=trials, scout=info)

    def launchers(self, path, reports, delays, early):
        """Recreate each hidden state from power-on and test the entire room."""
        depth, start = len(reports), len(path)+1
        room, targets = self.parts[depth]
        children, viable = [], []
        exhausted = list(early.get("scout", {}).get("exhausted", []))
        for delay in delays:
            seed, _ = start_game(self.lift, delay)
            try:
                state = replay(self.lift, seed, path, self.parts, reports)
                rows, base = register(self.lift, state, start, room, targets)
                first = track(self.lift, state, start, room, rows)[0]
                exits = self.flag_exits(state, start, depth, rows, first)
                viable.append((delay, state, exits, base))
            except Miss as exc:
                exhausted.append(delay)
                self.rejected.append(dict(room=depth, level=room["level"], after=len(path), delay=delay,
                                          pictures=[targets[0][0], targets[-1][0]], reason=str(exc)))
        for delay, state, exits, base in viable:
            keys = exits[0][0]
            try:
                peers = delays+DELAYS if isinstance(delay, dict) else None
                full = confirm(self.lift, delay, path+keys, self.marks, exhausted, peers)
            except Miss as exc:
                self.rejected.append(dict(room=depth, level=room["level"], after=len(path), delay=delay,
                                          pictures=[targets[0][0], targets[-1][0]], reason=str(exc)))
                continue
            phase = dict(early=early, full=full)
            if len(delays) > 1:
                phase.update(contenders=delays, selected=delay)
            for keys, stats in exits:
                after = advance(self.lift, state, keys)
                report = dict(stats, base=base, goal=room["goal"], level=room["level"], exits=len(exits))
                children.append(Branch(after, delay, path+keys, reports+[report], phase))
        if not children and self.marks and "scout" not in early:
            # A provisional prefix may have proposed only losing waits.
            # Probe the remaining phases once. Only full room failures
            # count as exhausted for the robust confirmation rule.
            extra, probe = self.scout(path, reports, "common proposals rejected", delays)
            probe["common"] = dict(early, contenders=delays)
            probe["scout"]["exhausted"] = exhausted
            return self.launchers(path, reports, extra, probe)
        return sorted(children, key=lambda child: ("flag_preview" not in child.reports[-1],
                                                    child.reports[-1]["loss"]))

    def preview_window(self, depth):
        if depth >= len(self.parts) or "future" not in self.parts[depth-1][0]:
            return None
        room, rows = self.parts[depth]
        start = rows[room["first"]][1]
        stop = min(start+72, room["end"]-16)
        if stop-start >= 36:
            return room, rows, stop

    def rank(self, children, depth):
        """A narrow search can identify a promising exit far down the list."""
        window = self.preview_window(depth)
        if not window:
            return children
        room, rows, stop = window
        costs = []
        for child in children[:8]:
            try:
                costs.append(preview(self.lift, child, room, rows, stop))
            except Miss:
                # A narrow search can fail even on a good entrance.
                costs.append(None)
        completed = [(v, i) for i, v in enumerate(costs) if v is not None]
        chosen = min(completed)[1] if completed else 0
        if costs[0] is not None and costs[0]-costs[chosen] < 8.:
            chosen = 0
        self.rollouts.append(dict(room=depth-1, through=stop, preferred=chosen, losses=costs,
                                  exits=[len(c.path) for c in children[:len(costs)]]))
        return [children[chosen], *children[:chosen], *children[chosen+1:]]

    def compare_future(self, depth, branches, report):
        """Resolve a conflict between past fit and the next entrance.

        Both continuations already have a complete second room. When
        the cheaper pair has the worse forecast, look past both exits.
        Replace the forecasts with comparable short simulations. The
        prefix inputs are discarded, even on the winning side.
        """
        best = report["preferred"]
        left, right = branches[best], branches[1-best]
        if len(left.path) == len(right.path):
            return
        if left.reports[-1].get("forecast", 0.) <= right.reports[-1].get("forecast", 0.):
            return
        window = self.preview_window(depth+1)
        if not window:
            return
        costs = []
        for child in branches:
            try:
                price = preview(self.lift, child, *window)
            except Miss:
                # A narrow preview cannot rule out an entrance.
                return
            costs.append(round(exit_cost(child.reports[-2])+price, 5))
        report["continuation"] = dict(through=window[2], exits=[len(b.path) for b in branches],
                                      losses=costs, previous=best)
        if costs[best]-costs[1-best] >= 8.:
            report["preferred"] = 1-best

    def choices(self, children):
        """After a difficult recovery, check a competing entrance too.

        The cheaper exit can make the next room much harder to explain.
        Compare both rooms together before committing to the first path
        that reaches the next gate. Reuse the generated continuations.
        """
        if len(children) < 2 or len(children[0].reports) == len(self.parts):
            return [(child, None) for child in children]
        depth = len(children[0].reports)
        children = self.rank(children, depth)
        choices = [(child, None) for child in children]
        first = self.expand(*children[0])
        choices[0] = children[0], first
        # A legal entrance can put the first possible stroke a tick too
        # late. Use the whole measured swim to separate near-tied exits.
        if not first or not (first[0].reports[-1]["recovered"] or self.parts[depth][0].get("strokes")):
            return choices
        second = self.expand(*children[1])
        choices[1] = children[1], second
        if second:
            costs = [round(exit_cost(branch[0].reports[-2])+branch[0].reports[-1]["loss"], 5)
                     for branch in (first, second)]
            comparison = dict(room=depth-1, exits=[len(c.path) for c in children[:2]],
                              losses=costs, preferred=int(costs[1] < costs[0]))
            self.compare_future(depth, (first[0], second[0]), comparison)
            self.comparisons.append(comparison)
            if comparison["preferred"]:
                choices[0], choices[1] = choices[1], choices[0]
        return choices

    def walk(self, state, delay, path, reports, phase, prepared=None):
        depth = len(reports)
        if depth == len(self.parts):
            return delay, path, reports, phase
        children = self.expand(state, delay, path, reports, phase) if prepared is None else prepared
        for i, (node, following) in enumerate(self.choices(children)):
            if i and not self.within_budget(depth, following):
                break
            result = self.walk(*node, prepared=following)
            if result:
                return result
        return None

    def within_budget(self, depth, following):
        """Charge only the rooms a sibling still has to search.

        A comparison may already have completed the next room from
        two different entrances. Keep both of those continuations
        available, even if a flag exposes the mistake one room later.
        A short preview or a failed expansion earns no credit.
        """
        deepest = max(self.visits, default=depth)
        if deepest > depth+1 and self.visits[deepest] >= 6:
            return False
        return deepest <= depth+2+int(bool(following))
