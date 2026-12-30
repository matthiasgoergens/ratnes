"""Steer through disagreements without moving the fixed camera anchors."""
from __future__ import annotations

from .smb_beam import sprite, world_x
from .smb_polish import TOLERANCE, distance, effect, loss
from .smb_search import A, B, CHANGES, DOWN, LEFT, RIGHT, RUN, signed


def regions(q):
    """Bound each beam to a short interval, away from camera-locked motion."""
    clusters = []
    for t, pairs in sorted(q.positions.items()):
        c = q.states[t]
        if c[14] != 8 or c[0x217] == 112:
            continue
        if not any(distance(c, fine) > TOLERANCE for _, fine in pairs):
            continue
        if not clusters or t-clusters[-1][1] > 65 or t-clusters[-1][0] > 110:
            clusters.append([t, t])
        else:
            clusters[-1][1] = t
    for a, b in clusters:
        lo, hi = a, b
        while lo > max(1, a-50) and q.states[lo-1][14] == 8:
            lo -= 1
        while hi < min(len(q.path), b+40) and q.states[hi+1][14] == 8:
            hi += 1
        yield lo, hi


def key(c, pad):
    """Approximate dominance key for ranking only. Never used for rejoin."""
    return (c[0x6d], c[0x86], c[0x400], c[0x57], c[0x705], c[0x700], c[0x33], c[0x45],
            c[0x1d], c[0xce], c[0x433], c[0x9f], c[0x70a], c[0x416], c[0x71c],
            c[0x71a], c[0x7ed], c[0x7ee], pad)


def choices(original, z):
    if z[14] not in (7, 8) or original & DOWN:
        return (original,)
    base = original & ~(LEFT | RIGHT)
    return [base ^ b | d for b in (0, B) for d in (0, LEFT, RIGHT)]


def supported_floor(q, tick, landing):
    """Both trackers must see a level path while the replay is well above it."""
    height = sprite(q.states[tick-1])[1]
    hits = []
    for t in range(tick, landing+1):
        if height-sprite(q.states[t])[1] < 8 or not q.positions.get(t):
            continue
        if any(abs(p[1]-height) >= 4 for pair in q.positions[t] for p in pair):
            return False
        hits.append(t)
    return len(hits) >= 5 and hits[-1]-hits[0] >= 8


def grounded(q, signals):
    """A spurious short jump can hide a walk off a ledge.

    Require an audio clock supported by another nearby jump, no takeoff
    cue for this one, and multiple strong positions across the flight.
    """
    from .smb_track import pulses
    audio = pulses(signals)
    if not audio:
        return
    matched = [i for i in audio if 0 < i < len(q.events) and q.events[i] == "jump"]
    for t, event in enumerate(q.events):
        if event != "jump" or t < 2 or q.path[t-2] & A or q.states[t-1][0x1d] != 0:
            continue
        if not any(abs(i-t) <= 120 for i in matched):
            continue
        if any(i in audio for i in range(t-2, t+3)) or any(i == t for i, _, _ in q.effects):
            continue
        stop = min(t+46, len(q.path)+1)
        land = next((i for i in range(t+1, stop) if q.states[i][0x1d] == 0), None)
        if land is None or not supported_floor(q, t, land):
            continue
        release = next((i for i in range(t+1, land+1) if not q.path[i-1] & A), None)
        if release is None or any(c[14] != 8 for c in q.states[t-1:land+1]):
            continue
        lo, hi = t, land
        while lo > max(1, t-14) and q.states[lo-1][14] == 8:
            lo -= 1
        while hi < min(len(q.path), land+40) and q.states[hi+1][14] == 8:
            hi += 1
        yield lo, hi, (t, release)


def expand(q, frontier, t, omit=None):
    layer = {}
    z, original = q.states[t], q.path[t-1]
    mask = original & ~A if omit and omit[0] <= t < omit[1] else original
    masks = choices(mask, z)
    want = None if omit and t == omit[0] else q.events[t]
    for cost, c, path in frontier:
        for m in masks:
            s = q.lift.step(c, m)
            if not q.allowed(t, s) or effect(c, s, m) != want:
                continue
            if abs(world_x(s)-world_x(z)) > 7:
                continue
            if omit:
                if any(distance(z, p) <= TOLERANCE < distance(s, p)
                       for pair in q.positions.get(t, ()) for p in pair):
                    continue
            elif abs(s[0xce]-z[0xce]) > 7:
                continue
            fee = cost+.45*CHANGES[m ^ path[-1]]+.052*CHANGES[original ^ m]+q.cost(t, s)
            tag = key(s, m)
            if tag not in layer or layer[tag][0] > fee:
                layer[tag] = fee, s, path+bytes([m])
    return layer.values(), len(frontier)*len(masks)


def search(q, lo, hi, width, omit=None):
    """Keep the A edges fixed except for one proposed grounded alternative."""
    first = bytes([q.path[lo-2] if lo > 1 else 0])
    frontier = [(0., q.states[lo-1], first)]
    baseline, trials = 0., 0
    for t in range(lo, hi+1):
        layer, count = expand(q, frontier, t, omit)
        trials += count
        z = q.states[t]
        velocity = signed(z[0x57])
        frontier = sorted(layer, key=lambda v: v[0]+.0009*(signed(v[1][0x57])-velocity)**2)[:width]
        previous = q.path[t-2] if t > 1 else 0
        baseline += q.cost(t, z)+.45*CHANGES[q.path[t-1] ^ previous]
        if (not omit or t < omit[0]) and not any(c == z for _, c, _ in frontier):
            frontier.append((baseline, z, first+q.path[lo-1:t]))
        if not frontier:
            return None, trials
    best = None
    original = q.path[lo-1:hi]
    for _, _, seq in frontier:
        if seq[1:] == original:
            continue
        changes = sum(CHANGES[a ^ b] for a, b in zip(seq, seq[1:]))
        moved = sum(CHANGES[a ^ b] for a, b in zip(original, seq[1:]))
        option = q.trial(lo, seq[1:], "grounded" if omit else "steering",
                         .37*changes+.04*moved, moved={omit[0]: None} if omit else None)
        if option and option.gains[1] > 1.75 and (not best or option.merit > best.merit):
            best = option
    return best, trials


def reversals(q, lo, hi):
    """A running reversal over a ledge can be invisible for much of a beam."""
    for t in range(lo+2, hi):
        c = q.states[t]
        if signed(q.states[t-1][0x57]) <= 0 or signed(c[0x57]) > 0 or c[0x1d] != 2:
            continue
        run = next((i for i in range(t-1, max(1, t-92), -1) if q.path[i-1] == RUN), None)
        leap = next((i for i in range(t+1, min(t+56, len(q.path)+1)) if q.events[i] == "jump"), None)
        if not run or not leap or run < 8 or leap+23 > len(q.path):
            continue
        back = next((i for i in range(run+1, leap) if q.path[i-1] & LEFT), None)
        if back and run+1 < leap-17 and back <= leap-17:
            yield run+1, back, leap


def profiles(start, back, cut):
    """Vary run release, brake, and an optional short tap before the turn."""
    for release in range(start-8, start+9):
        for switch in range(max(release, back-6), back+7):
            for stop in range(release-4, switch+2):
                for gap, tap in ((0, 0), (0, 1), (1, 1), (2, 1), (1, 2), (2, 2), (1, 3), (0, 3), (0, 2)):
                    if switch-gap-tap < release:
                        continue
                    yield bytes(RIGHT*int(t < release or switch-gap-tap <= t < switch-gap)
                                + B*int(t < stop)+LEFT*int(t >= switch) for t in range(start-8, cut))


def predict(q, before, segment, lo, cost, bound):
    c = before
    for t, mask in enumerate(segment, lo):
        s = q.lift.step(c, mask)
        if not q.allowed(t, s) or effect(c, s, mask) != q.events[t]:
            return None
        if abs(world_x(s)-world_x(q.states[t])) > 7:
            return None
        cost += sum(loss(s, fine) for _, fine in q.positions.get(t, ()))
        if cost > bound:
            return None
        c = s
    return c, cost


def rank(q, start, back, leap):
    lo, cut, end = start-8, leap-17, leap+23
    if any(p & ~(LEFT | RIGHT | A | B) for p in q.path[lo-1:end]):
        return
    seen = set()
    for pre in profiles(start, back, cut):
        result = predict(q, q.states[lo-1], pre, lo, 0., 48.)
        if not result:
            continue
        c, cost = result
        tag = c[0x86], c[0x57], c[0x400], c[0x705], c[0x700], c[0x70a], c[0xce]
        if tag in seen:
            continue
        seen.add(tag)
        for restore in range(leap-15, leap+5):
            suffix = bytes(LEFT+B*int(t >= restore)+(q.path[t-1] & A) for t in range(cut, end+1))
            last = predict(q, c, suffix, cut, cost, 74.)
            if last and abs(world_x(last[0])-world_x(q.states[end])) <= 1:
                yield last[1], pre+suffix


def turns(q, lo, hi):
    from heapq import nsmallest
    for start, back, leap in reversals(q, lo, hi):
        best = None
        for _, segment in nsmallest(512, rank(q, start, back, leap)):
            spans = 1+sum(a != b for a, b in zip(segment, segment[1:]))
            option = q.trial(start-8, segment, "reversal", .45*spans)
            if option and (not best or option.merit > best.merit):
                best = option
        if best:
            yield best
