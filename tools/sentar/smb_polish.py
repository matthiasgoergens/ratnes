"""Local SMB input search on one fixed picture-to-update map.

A proposal must help both source estimators, leave every previously passing
sample within tolerance, and rejoin the complete lifted state. No RAM is
copied into a trial. A final cold replay still has to verify the movie.
"""
from __future__ import annotations

from collections import defaultdict
from typing import NamedTuple

from .smb_beam import camera, coins, sprite
from .smb_retime import replace
from .smb_search import A, jump

TOLERANCE = 2
HORIZON = 3000


def distance(c, target):
    x, y = sprite(c)
    return max(abs(x-target[0]), abs(y-target[1]))


def loss(c, target):
    x, y = sprite(c)
    return (x-target[0])**2+(y-target[1])**2


def effect(before, after, pad):
    if after[0xff] == 4:
        return "stroke"
    if jump(before, after, pad):
        return "jump"
    return None


def targets(job, measurements):
    outlines = {i: (x, y) for i, x, y in job["outlines"]}
    positions = defaultdict(list)
    for i, t, x, y, *_ in measurements:
        if i in outlines:
            positions[t].append(((x, y), outlines[i]))
    return positions


class Proposal(NamedTuple):
    start: int
    segment: bytes
    join: int
    gains: tuple
    fixes: tuple
    merit: float
    kind: str


class Session:
    """All time indices are one-based completed updates after room entry."""

    def __init__(self, lift, initial, path, job, measurements):
        self.lift, self.path = lift, bytes(path)
        self.states = [initial]
        self.positions = targets(job, measurements)
        self.scroll = {p[1] for p in measurements}
        self.anchors = set(job["projectiles"])
        self.awards = {t: d for t, name, d in job["effects"] if name == "coin"}
        self.effects = [(t, name, d) for t, name, d in job["effects"] if name != "coin"]
        ticks = self.scroll | self.anchors | {v[0] for v in job["effects"]}
        if not ticks or min(ticks) < 1 or max(ticks) > len(path):
            raise ValueError("position refinement outside the searched path")
        for pad in path:
            self.states.append(lift.step(self.states[-1], pad))
        self.events = [None]+[effect(a, b, p) for a, b, p in zip(self.states, self.states[1:], path)]
        self.tested = self.rejoined = 0

    def allowed(self, t, c):
        z = self.states[t]
        if c == z:
            return True
        if t in self.scroll and camera(c) != camera(z):
            return False
        if t in self.anchors and (c[0x200:0x214] != z[0x200:0x214] or c[0x224:0x300] != z[0x224:0x300]):
            return False
        if (c[0x770], c[14], c[0x75c], c[0x75f]) != (z[0x770], z[14], z[0x75c], z[0x75f]):
            return False
        hud = c[0x7dd:0x7fc]
        if hud == z[0x7dd:0x7fc]:
            return True
        # A coin sound can support a one-update shift of the entire HUD.
        for near in (t-1, t+1):
            if 0 < near < len(self.states) and self.awards.get(max(t, near)) == t-near:
                if coins(c) != coins(z) and hud == self.states[near][0x7dd:0x7fc]:
                    return True
        return False

    def cost(self, t, c):
        return sum(loss(c, fine)+.1*loss(c, coarse)
                   for coarse, fine in self.positions.get(t, ()))

    def trial(self, start, segment, kind, fee=0., moved=None):
        """Test a full suffix up to equality, including the last edited update."""
        self.tested += 1
        stop = start+len(segment)-1
        c = self.states[start-1]
        gains, fixes = [0., 0.], [0, 0]
        for t in range(start, min(len(self.path), stop+HORIZON)+1):
            mask = segment[t-start] if t <= stop else self.path[t-1]
            before, c = c, self.lift.step(c, mask)
            z = self.states[t]
            want = self.events[t]
            if moved and t in moved:
                want = moved[t]
            if not self.allowed(t, c) or effect(before, c, mask) != want:
                return None
            for pair in self.positions.get(t, ()):
                for i, point in enumerate(pair):
                    old = distance(z, point) <= TOLERANCE
                    new = distance(c, point) <= TOLERANCE
                    if old and not new:
                        return None
                    fixes[i] += int(new)-int(old)
                    gains[i] += loss(z, point)-loss(c, point)
            if t >= stop and c == z:
                self.rejoined += 1
                if min(gains) <= 0 or min(fixes) <= 0:
                    return None
                weight = .10 if kind == "steering" else .15
                merit = gains[1]+weight*gains[0]-fee
                return Proposal(start, bytes(segment), t, tuple(gains), tuple(fixes), merit, kind)
        return None

    def onsets(self):
        for tick, name, shift in self.effects:
            new = tick+shift
            if not 1 <= new <= len(self.path) or self.events[tick] != name or self.events[new]:
                continue
            if not self.path[tick-1] & A or (tick > 1 and self.path[tick-2] & A):
                continue
            end = tick
            while end <= len(self.path) and self.path[end-1] & A:
                end += 1
            for release in range(new+1, min(end+12, new+49)+1):
                change = replace(self.path, tick, end, new, release)
                if change:
                    trial = self.trial(*change, name, moved={tick: None, new: name})
                    if trial:
                        yield trial

    def counts(self, path):
        c = self.states[0]
        result = [0, 0]
        for t, pad in enumerate(path, 1):
            c = self.lift.step(c, pad)
            for pair in self.positions.get(t, ()):
                for i, point in enumerate(pair):
                    result[i] += int(distance(c, point) <= TOLERANCE)
        if c != self.states[-1]:
            raise ValueError("combined refinements did not rejoin the final lifted state")
        return result


def combine(session, proposals):
    """Only combine proposals whose entire paths to rejoin are disjoint."""
    chosen = []
    for item in sorted(proposals, key=lambda v: -v.merit):
        if all(item.join < c.start or c.join < item.start for c in chosen):
            chosen.append(item)
    path, edits = bytearray(session.path), []
    for p in sorted(chosen, key=lambda v: v.start):
        stop = p.start+len(p.segment)-1
        path[p.start-1:stop] = p.segment
        edits.append(dict(kind=p.kind, first=p.start, last=stop, rejoined=p.join,
                          fixed=list(p.fixes), gains=[round(g, 4) for g in p.gains]))
    before = session.counts(session.path)
    after = session.counts(path)
    if any(after[i]-before[i] != sum(c.fixes[i] for c in chosen) for i in range(2)):
        raise ValueError("combined refinements changed the fixed-picture accounting")
    stats = dict(edits=edits, tested=session.tested, rejoined=session.rejoined,
                 compared=sum(map(len, session.positions.values())), tolerance=TOLERANCE,
                 changed=sum(a != b for a, b in zip(path, session.path)),
                 original=[before[0], after[0]], blended=[before[1], after[1]])
    return bytes(path), stats


def polish(lift, initial, path, job, measurements, signals=()):
    from .smb_steering import grounded, regions, search, turns

    session = Session(lift, initial, path, job, measurements)
    proposals = list(session.onsets())
    windows = list(regions(session))
    checks = []
    for lo, hi in windows[:24]:
        best, trials = search(session, lo, hi, job["width"])
        checks.append(dict(first=lo, last=hi, branches=trials))
        if best:
            proposals.append(best)
        proposals.extend(turns(session, lo, hi))
    extra = []
    for lo, hi, omit in grounded(session, signals):
        best, trials = search(session, lo, hi, min(128, job["width"]), omit)
        extra.append(dict(first=lo, last=hi, takeoff=omit[0], release=omit[1], branches=trials))
        if best:
            proposals.append(best)
        if len(extra) == 4:
            break
    result, stats = combine(session, proposals)
    if extra:
        stats["grounded_trials"] = extra
    stats.update(windows=checks, skipped=len(windows)-len(checks))
    return result, stats
