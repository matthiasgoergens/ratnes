"""Recover a common display clock for sparsely sampled SMB footage.

Estimate periodic extra display rows from long strides seen in different
rooms. Use the same phase over fades. A qualified clock is only a proposal
for search; it never inserts or removes a controller update.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from statistics import median

from .smb_beam import RUN, camera, sprite


def paired(samples):
    """An explicit two-row clock needs regular PTS and sustained five-pixel scroll."""
    pairs = [(a, b) for rows in samples for a, b in zip(rows, rows[1:])]
    if len(pairs) < 128 or any(b[0] != a[0]+1 for a, b in pairs):
        return False
    regular = sum(abs(b[1]-a[1]-2) <= .17 for a, b in pairs)
    long = sum(b[4]-a[4] > 5 for a, b in pairs)
    running = sum(b[4]-a[4] == 5 for a, b in pairs)
    return regular >= .99*len(pairs) and running >= max(40, len(pairs)*.15) and long <= .01*len(pairs)


def detect(scenes):
    groups = [s["points"] for s in scenes]
    if any(s.get("paired") for s in scenes):
        if not all(s.get("paired") is True for s in scenes) or not paired(groups):
            raise ValueError("two-row search requires regular 30 fps pictures and sustained running")
        return 2, 0, []
    return cadence(groups)


def cadence(samples):
    """Separate a regular sampling interval from conspicuously longer strides."""
    dts = [b[1]-a[1] for rows in samples for a, b in zip(rows, rows[1:])]
    if not dts:
        return None
    stride = round(median(dts))
    if stride < 3 or stride > 5 or sum(abs(t-stride) <= .17 for t in dts) < .96*len(dts):
        return None
    events = []
    ordinary = 0
    for rows in samples:
        for a, b in zip(rows, rows[1:]):
            # SMB running speed is 40 sixteenths of a pixel per update.
            speed = (b[4]-a[4])/2.5
            extra = round(speed)-stride
            if extra == 0:
                ordinary += 1
            elif 0 < extra <= stride and abs(speed-round(speed)) < .25:
                events.append((b[0], extra))
    if ordinary < 20:
        return None
    common = Counter(e for _, e in events).most_common(1)
    extra = common[0][0] if common else 0
    hits = [i for i, e in events if e == extra]
    return stride, extra, hits


def fit(hits):
    """Regress picture number on cycle count, allowing unobserved cycles."""
    if not 5 <= len(hits) <= 128:
        return None
    gaps = [b-a for a, b in zip(hits, hits[1:])]
    candidates = []
    for guess in sorted(set(gaps)):
        if guess < 16:
            continue
        for first in hits:
            pairs = [(round((i-first)/guess), i) for i in hits
                     if abs(i-first-guess*round((i-first)/guess)) <= 1+abs(i-first)/guess]
            if len(pairs) < max(5, len(hits)*.75):
                continue
            x = sum(k for k, _ in pairs)/len(pairs)
            y = sum(i for _, i in pairs)/len(pairs)
            spread = sum((k-x)**2 for k, _ in pairs)
            if not spread:
                continue
            rate = sum((k-x)*(i-y) for k, i in pairs)/spread
            if rate < 16:
                continue
            base = y-rate*x
            residuals = [abs(rate*k+base-i) for k, i in pairs]
            if max(residuals) <= 1.25:
                candidates.append((-len(pairs), -rate, sum(residuals), base))
    if not candidates:
        return None
    _, neg, _, base = min(candidates)
    return -neg, base


def mark(first, last, hits):
    model = fit(hits)
    if not model:
        return []
    period, base = model
    n = int((first-base)/period)-1
    splits = []
    for _ in range(len(hits)*64+2):
        i = round(base + n*period)
        if i > last:
            return splits
        if i > first:
            # An actual stride is more precise than an extrapolated phase.
            splits.append(next((j for j in hits if abs(j-i) <= 1), i))
        n += 1
    # A short burst of long strides does not establish a global clock.
    return []


def origin(lift, initial, opening, stride):
    """Register the first acceleration against the lift, testing nearby phases."""
    start = opening[0][0]
    probe = [initial]
    for _ in range(86):
        probe.append(lift.step(probe[-1], RUN))
    trials = []
    for phase in range(-2*stride, 2*stride+1):
        loss = 0.
        for p in opening:
            tick = (p[0]-start)*stride + phase
            if not 0 <= tick < len(probe):
                continue
            c = probe[tick]
            loss += min(8, abs(camera(c)-p[4]))
            if p[8] >= 750:
                loss += .5*min(5, abs(sprite(c)[0]-p[2]))
        trials.append((loss, abs(phase), phase))
    return min(trials)[2]


class Display:
    """Clock fitted to recorded motion, including video frames spent in fades."""
    def __init__(self, scenes):
        groups = [s["points"] for s in scenes]
        self.first = groups[0][0][0]
        detected = detect(scenes)
        if not detected:
            raise ValueError("no regular sparse strides")
        self.stride, self.extra, hits = detected
        self.breaks = mark(self.first, groups[-1][-1][0], hits)
        self.offset = 0

    def row(self, i):
        return (i-self.first)*self.stride + self.offset + self.extra*bisect_right(self.breaks, i)


class Clock(Display):
    def __init__(self, lift, initial, scenes):
        super().__init__(scenes)
        self.offset = origin(lift, initial, scenes[0]["points"], self.stride)
