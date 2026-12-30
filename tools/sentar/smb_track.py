"""Observation-driven SMB search across a room, without input windows.

Every node carries the entire lifted state. A motion forecast affects
selection within a beam, never the accumulated cost or legal transitions.
"""
from __future__ import annotations

from bisect import bisect_left
from heapq import nsmallest
from math import ceil, floor

from .smb_beam import BRAKE, advance, bucket, camera, coins, error, facing, points, sprite, world_x
from .smb_search import A, CHANGES, DOWN, ENTER, LAND, RUN, choose, jump, signed
from .smb_tempo import transition

SCOUT_STEPS = 80
DESCENT = tuple(p for p in ENTER if p & DOWN)
SOFT_POSE = .25  # Search prior only. Final scoring always restores the full cost.


class Miss(ValueError):
    """An exhausted branch, as distinct from a malformed observation plan."""


def timer(c):
    return 100*c[0x7f8]+10*c[0x7f9]+c[0x7fa]


def vine(c, job):
    """The upper 4-2 route can exit by climbing instead of entering a pipe."""
    return (job.get("paired") and job.get("goal") == "pipe" and job.get("destination") == 47
            and c[0x1d] == 3 and 0x2f in c[0x16:0x1c])


def valid(c, job):
    if job["goal"] == "axe":
        if c[0x770] != 2:
            return False
    elif c[14] not in {"pipe": (2, 3), "flag": (5,)}[job["goal"]] and not (c[14] == 1 and vine(c, job)):
        return False
    if (points(c), coins(c), timer(c)) != (job["score"], job["coins"], job["timer"]):
        return False
    if "world" in job and c[0x75f]+1 != job["world"]:
        return False
    if "destination" in job and c[0x750] != job["destination"]:
        return False
    return True


def moving(a):
    return a[8] >= 550 and 7 <= a[3] <= 198


def scored_pose(row):
    """Use the sparse pose threshold in smb_beam.error even for weak hits."""
    return row[8] >= 500 and row[3] <= 198


def speed_at(rows, i):
    """Estimate horizontal speed and approaching reversals from the recording."""
    a, b = rows[i], rows[min(i+1, len(rows)-1)]
    if b[1] == a[1]:
        return 0.
    dx = b[4]-a[4]
    if moving(a) and moving(b) and (not dx or abs(b[2]-a[2]) > 3):
        dx += b[2]-a[2]
    return dx/(b[1]-a[1])


def motion(rows, start, stop):
    """Mark spans of likely full-speed, forward motion on the picture clock."""
    ticks = [v[1] for v in rows]
    speeds = [speed_at(rows, i) for i in range(len(rows))]
    result = {}
    for t in range(start, stop+1):
        i = bisect_left(ticks, t)
        lo = max(0, i-2)
        hi = bisect_left(ticks, t+14)
        near = rows[lo:hi]
        fast = len(near) >= 3 and all(2.1 <= v <= 2.9 for v in speeds[lo:hi])
        if not fast and t-start < 45:
            fast = rows[-1][4] > rows[0][4]+50
        back = len(near) >= 3 and all(v < -1.7 for v in speeds[lo:hi])
        result[t] = (fast, back)
    return result


def coasting(rows, travel):
    """Find shortfalls relative to the full-speed camera forecast.

    A single rounded stride can be short by half a pixel. Two consecutive
    seven-pixel strides in six updates are a full pixel short. Keep the
    measured camera intact and allow releasing the direction around such
    intervals. Return the newly opened ticks in chronological order.
    """
    opened = set()
    for a, b, c in zip(rows, rows[1:], rows[2:]):
        dt = c[1]-a[1]
        if a[4] < 0 or not 4 <= dt <= 12 or c[4]-a[4] >= 5*dt//2:
            continue
        if not all(0 < y[1]-x[1] and 2.1*(y[1]-x[1]) <= y[4]-x[4] <= 2.9*(y[1]-x[1])
                   for x, y in ((a, b), (b, c))):
            continue
        margin = max(b[1]-a[1], c[1]-b[1])
        for t in range(a[1]-margin, c[1]+margin+1):
            if travel.get(t) == (True, False):
                opened.add(t)
    return sorted(opened)


def controls(c, travel, entering):
    if c[0x770] != 1 or c[14] not in (7, 8):
        return (0,)
    if entering and c[0x1d] == 0:
        return ENTER
    # The game may land and accept Down in the same update. Probe
    # these presses as exits without crowding out normal airborne moves.
    extra = DESCENT if entering else ()
    if travel[0]:
        return (RUN, RUN | A) + extra
    if travel[1]:
        return (BRAKE, BRAKE | A) + extra
    return LAND + extra


def scroll_error(c, obs):
    # A reliably tracked floor moves an exact integer number of pixels.
    return abs((camera(c)-obs[4]+512)%1024-512)


def scroll_loss(delta):
    return 4.5 * min(4, delta)


def score(c, obs, mode, later):
    cost = error(c, obs, mode) + 3*facing(c, obs)
    cost += scroll_loss(scroll_error(c, obs))
    for key, value, penalty in ((5, coins(c), 13), (6, points(c), 16), (7, timer(c), 3)):
        # The HUD can trail a change by more than a single update.
        if obs[key] >= 0 and obs[key] != value and later[key] != value:
            cost += penalty
    return cost


def make_key(c, pad, mode):
    return bucket(c, pad, mode) + (c[0x750], c[0x75f], c[0x770])


def ahead(rows, t):
    # Use the next reliable pose about one action away. No game input inferred.
    pick = [p for p in rows if 4 <= p[1]-t <= 12 and moving(p)]
    if not pick:
        return None
    p = min(pick, key=lambda v: abs(v[1]-t-8))
    return p[1]-t, p[4]+p[2]


def estimate(c, guide):
    if not guide or c[14] != 8:
        return 0.
    horizon, x = guide
    v = signed(c[0x57])
    dx = (world_x(c)-x+512)%1024-512 + horizon*v/16
    # Score excess horizontal travel outside plausible acceleration.
    h = max(0, abs(dx)-.045*horizon**2-.75)
    return min(h, 12)*.7


def landing(lift, state, t, job):
    if job["goal"] == "flag":
        return 30.*max(0, abs(job["end"]-8-t)-3)
    if "future" not in job:
        return 0.
    level, future = job["future"]
    try:
        enter, c = transition(lift, state, t, level)
    except ValueError:
        return None
    # Score when and where the next room would appear.
    first = future[0][0]
    phase = enter-first
    if not -7 <= phase <= 4:
        return None
    lost = max(phase, -phase-2, 0)*20.
    return lost + min(approach(lift, c, enter, future, pad) for pad in (RUN, RUN | A))


def approach(lift, c, enter, future, pad):
    base = camera(c)
    lost = 0.
    s = enter
    for tick, expected in future:
        while s < tick:
            c = lift.step(c, pad)
            s += 1
        lost += min(5, abs(camera(c)-base-expected))*1.5
    return lost


def return_path(rows, t):
    observed = [v for v in rows if t+3 <= v[1] <= t+53 and moving(v)]
    if len(observed) < 3:
        return None
    best = max(v[4]+v[2] for v in observed)
    if observed[-1][4]+observed[-1][2] > best-15:
        return None
    return [(v[1]-t, v[4]+v[2]) for v in observed[::3]]


def braking(c, guide):
    x = world_x(c)
    v = signed(c[0x57])
    penalty = 0.
    for h, target in guide:
        excess = (x-target+512)%1024-512 + (v*h-.80*h*h)/16
        penalty = max(penalty, excess-1.5)
    return min(60., 2.5*penalty)


def observations(lift, active, origin, end, targets):
    """Ignore early background matches beyond a sprint from the entrance."""
    positions = [world_x(active)]
    scout = active
    for _ in range(SCOUT_STEPS):
        scout = lift.step(scout, RUN)
        positions.append(world_x(scout))
    rows = [v[:] for v in targets if origin-5 <= v[1] <= end]
    if not rows:
        raise Miss("no measured pictures during play")
    for p in rows:
        dx = abs((p[4]+p[2]-positions[0]+512)%1024-512)
        t = max(p[1]-origin, 0)
        if dx > 2.5*t+10 or (t < len(positions) and dx > positions[t]-positions[0]+9):
            p[8] = -1
    return rows


def linked(q, p):
    """Velocity gates for proposing a track, never for legal inputs."""
    dt = p[1]-q[1]
    dx = (p[4]+p[2]-q[4]-q[2]+512) % 1024-512
    return abs(dx) <= 2.7*dt+4 and abs(p[3]-q[3]) <= 5.5*dt+5


def filtered_tracks(targets, rows, origin):
    """Strong, continuous tracks interrupted only by the sprint gate.

    Running without jumping can put the scout against a wall. Keep the
    rejected pictures between two surviving hits for a later check. The
    two anchors and every intermediate observation must link in order.
    """
    start = [p for p in rows if origin <= p[1] <= origin+SCOUT_STEPS+10]
    raw = {p[0]: p for p in targets if origin <= p[1] <= origin+SCOUT_STEPS}
    groups, first = [], None
    for i, p in enumerate(start):
        if p[8] < 0 and p[0] in raw and moving(raw[p[0]]):
            if first is None:
                first = i
            continue
        if first is not None and first > 0 and i-first >= 4 and moving(p) and moving(start[first-1]):
            hidden = [raw[q[0]] for q in start[first:i]]
            chain = [start[first-1], *hidden, p]
            if all(0 < b[1]-a[1] <= 10 and linked(a, b) for a, b in zip(chain, chain[1:])):
                groups.append(hidden)
        first = None
    return groups


def supported_track(states, group):
    """The completed path must demonstrate that horizontal travel was possible."""
    above = below = 0
    for p in group:
        state = states.get(p[1])
        if state is None or state[14] != 8 or scroll_error(state, p) > 1:
            return False
        x, y = sprite(state)
        if abs(x-p[2]) > 4:
            return False
        above += p[3]-y > 4
        below += y-p[3] > 4
    return max(above, below) >= 4


def entrance_clutter(rows, origin, height):
    """Find a stationary false track already present at the first detection.

    There is no earlier video pose to link against. Use the simulated
    entrance height for the first velocity test. Return picture numbers
    for a second proposal only. A real, reachable stop remains usable.
    """
    if not 7 <= height <= 198:
        return []
    hits = [v for v in rows if v[1] >= origin and scored_pose(v)]
    if not hits or abs(hits[0][3]-height) <= 5.5*(hits[0][1]-origin)+5:
        return []
    first = previous = hits[0]
    result = [first[0]]
    for p in hits[1:]:
        dx = (p[2]+p[4]-first[2]-first[4]+512) % 1024-512
        if p[1]-previous[1] > 10 or abs(dx) > 5 or abs(p[3]-first[3]) > 5:
            break
        result.append(p[0])
        previous = p
    return result if len(result) >= 6 else []


def entrance_proposal(targets, rows, origin, end, height):
    """Detect persistent clutter before reachability hides its onset.

    The horizontal sprint check in observations can reject the start
    of a stationary false match. By the first surviving hit, that
    height may be reachable. Use the original run to establish that
    the track started out of reach. Mask only still-scored detections.
    """
    masked = entrance_clutter(rows, origin, height)
    if masked:
        return masked
    raw = [p for p in targets if origin <= p[1] <= end]
    suspect = set(entrance_clutter(raw, origin, height))
    return [p[0] for p in rows if p[0] in suspect and scored_pose(p)]


def stationary_clutter(rows):
    """A fixed background response can outlast the disappearing player.

    Require a coherent approach followed by an impossible jump to a
    persistent patch in world space. Otherwise a genuine stop, or a
    single bad reading just before it, could erase a long track.
    """
    hits = [v for v in rows if scored_pose(v)]
    masked = []
    i = 3
    while i < len(hits):
        a, b, c, p = hits[i-3:i+1]
        if linked(c, p) or not (linked(a, b) and linked(b, c)):
            i += 1
            continue
        j = i+1
        while j < len(hits):
            q = hits[j]
            dx = (q[4]+q[2]-p[4]-p[2]+512) % 1024-512
            if q[1]-hits[j-1][1] > 10 or abs(dx) > 3 or abs(p[3]-q[3]) > 3:
                break
            j += 1
        if j-i >= 8:
            for q in hits[i:j]:
                q[8] = -1
                masked.append(q[0])
        i = j
    return masked


def consistent_poses(rows):
    """Keep a maximum-weight subsequence consistent across missed pictures.

    An occluded detector can jump to a row of bricks for several pictures.
    Compare world positions, not screen positions. Search across any gap,
    using the best prefix score to stop when no earlier link can win.
    """
    # Use the same threshold as the pose cost in smb_beam.error.
    # A weak match below moving()'s threshold can still affect pruning.
    hits = [v for v in rows if scored_pose(v)]
    previous, scores, best = [], [], [0]
    for i, p in enumerate(hits):
        # Cap one confident but wrong match. These velocity gates only
        # guide a rescue attempt, never decide which inputs are legal.
        weight = min(1200, p[8])
        prior, parent = 0, -1
        for k in range(i-1, -1, -1):
            if best[k+1] <= prior:
                break
            if scores[k] <= prior:
                continue
            q = hits[k]
            if linked(q, p):
                prior, parent = scores[k], k
        scores.append(prior+weight)
        previous.append(parent)
        best.append(max(best[-1], scores[-1]))
    j = max(range(len(scores)), key=scores.__getitem__, default=-1)
    discarded = []
    for i in range(len(hits)-1, -1, -1):
        if j == i:
            j = previous[j]
        else:
            hits[i][8] = -1
            discarded.append(hits[i][0])
    return discarded[::-1]


def clean_track(rows):
    """Hide suspect poses on a copy, never on the scoring observations."""
    trial = [v[:] for v in rows]
    masked = sorted(stationary_clutter(trial)+consistent_poses(trial))
    return trial, masked


def continue_run(travel, rows, end):
    """An abrupt stop can be forced by the terrain, without braking."""
    for a, b in zip(rows, rows[1:]):
        if abs(b[4]-a[4]-2.5*(b[1]-a[1])) < 1:
            for t in range(a[1]+1, b[1]+1):
                travel[t] = True, False
    stop = next(p[1] for p in rows if p[4] >= rows[-1][4]-2)
    poses = [p[2] for p in rows if p[1] >= stop and moving(p)]
    if poses and min(poses) > 100:
        for t in range(stop, end+1):
            travel[t] = True, False


def pulses(signals):
    # Use finite penalties even for a high-contrast peak. A takeoff can be
    # inaudible or a different effect can match the learned kernel.
    result = {}
    for t, strength in signals:
        first, last = ceil(t-2.65), floor(t+2.65)
        for i in range(first, last+1):
            result[i] = first, last, min(1, strength), t
    return result


def sound_loss(t, cue, launched, recent):
    """Accrue lateness incrementally so a beam need not guess a future award."""
    if launched:
        if not cue:
            return 22.
        return 4*cue[2]*max(0., cue[3]-t)**2
    if not cue or recent >= cue[0]:
        return 0.
    if t == cue[1]:
        return 20*cue[2]
    delta = t-cue[3]
    return 4*cue[2]*(max(0., delta+1)**2-max(0., delta)**2)


def strokes(peaks):
    """Disjoint small windows, including adjacent strokes in rapid succession."""
    nearest = {}
    for t, strength in peaks:
        # A correlation barely above threshold is particularly easy to
        # confuse with the music. Weigh those detections less.
        center = round(t)
        weight = max(.08, min(1., (strength-.28)*6))
        for i in range(center-1, center+2):
            if i not in nearest or abs(i-t) < abs(i-nearest[i][0]):
                nearest[i] = t, weight
    windows = {}
    for i, (t, weight) in nearest.items():
        center = round(t)
        lo = center - int(nearest.get(center-1) == (t, weight))
        hi = center + int(nearest.get(center+1) == (t, weight))
        windows[i] = weight, lo, hi, t
    return windows


def stroke_loss(cue, t, triggered, recent):
    """Charge a missed sound only once, after the last plausible trigger."""
    if not cue or recent >= cue[1]:
        return 8. if triggered else 0.
    weight, _, end, observed = cue
    if triggered:
        return min(8., 6*(t-observed)**2)
    return 18*weight if t == end else 0.


def score_sound(lift, state, start, path, audio, water=None):
    """Price a visual proposal on the same terms as other branches."""
    loss, recent = 0., -100
    for t, pad in enumerate(path, start):
        after = lift.step(state, pad)
        if water:
            launched = after[0xff] == 4
            loss += stroke_loss(water.get(t), t, launched, recent)
        else:
            launched = jump(state, after, pad)
            loss += sound_loss(t, audio.get(t), launched, recent)
        if launched:
            recent = t
        state = after
    return loss


def masked_pose(c, obs, horizontal):
    copy = obs[:]
    if horizontal:
        copy[2] = sprite(c)[0]
    else:
        copy[8] = -1
    return copy


def picture_cost(c, obs, mode, later, soft, horizontal=False):
    """Relax the horizontal coordinate alone or the full pose for this trial."""
    full = score(c, obs, mode, later)
    if not (soft or horizontal) or obs[8] < 500:
        return full
    hidden = masked_pose(c, obs, horizontal)
    return SOFT_POSE*full + (1-SOFT_POSE)*score(c, hidden, mode, later)


def expand(lift, front, job, t, travel, picture, audio, active, wide, water=None, soft=False,
           horizontal=False):
    """One completed handler. Score observations only once at their assigned tick."""
    mode = job["mode"]
    cue = water.get(t) if water else audio.get(t)
    window = cue[1 if water else 0] if cue else None
    entering = mode != "swim" and job["goal"] == "pipe" and job["end"]-t < 75
    exits, candidates, work = {}, {}, 0
    for price, state, path, recent in front:
        old = path[-1] if path else 0
        climbing = state[14] == 8 and vine(state, job)
        for pad in ((16, 16 | 64, 16 | 128, 0) if climbing else controls(state, travel, entering)):
            c = lift.step(state, pad)
            work += 1
            if pad & DOWN and state[0x1d] != 0 and c[14] != 3:
                continue
            if c[14] in (6, 11) or c[0x770] == 3:
                continue
            loss = price + .25*CHANGES[pad ^ old] + .02*(pad != RUN)
            last = recent
            if water:
                triggered = c[0xff] == 4
                loss += stroke_loss(cue, t, triggered, recent)
                if triggered:
                    last = t
            elif audio:
                launched = jump(state, c, pad)
                loss += sound_loss(t, cue, launched, recent)
                if launched:
                    last = t
            if mode == "swim" and pad & A and not old & A:
                loss += .65
            if picture and active:
                loss += picture_cost(c, picture[0], mode, picture[1], soft, horizontal)
            climbed = c[14] == 1 and vine(c, job) and t > job["end"]-160
            if climbed or (active and (c[14] in (2, 3, 5) or c[0x770] == 2)):
                if valid(c, job) and (climbed or "destination" not in job or
                                      advance(lift, c, bytes(51))[0x750] == job["destination"]):
                    key = exit_key(lift, c, job["goal"])
                    if key not in exits or loss < exits[key][0]:
                        exits[key] = loss, c, path+bytes([pad])
                continue
            key = make_key(c, pad, mode) + (window is not None and last >= window,)
            if wide:
                key += (c[0x400], c[0x705], c[0x707], c[0x416], pad)
            if key not in candidates or loss < candidates[key][0]:
                candidates[key] = loss, c, path+bytes([pad]), last
    return candidates, exits, work


def exit_key(lift, c, goal):
    """Avoid merging equal positions with unequal future camera motion.

    Probe the next two neutral steps in the pipe. These are cheap tests
    of hidden motion, not a proof that other futures are identical.
    """
    key = camera(c), world_x(c), c[0x750], c[14]
    if goal == "pipe":
        after = lift.step(c, 0)
        key += (camera(after), camera(lift.step(after, 0)))
    return key


def diverse(ranked, width):
    """Reserve seats for different motion cells alongside the lowest costs."""
    ordered = nsmallest(4*width, ranked.values(), key=lambda v: v[0])
    if len(ordered) <= width:
        return ordered
    kept, extra, seen = [], [], set()
    for v in ordered:
        c = v[1]
        cell = (c[0x86], c[0x71c], signed(c[0x57])//4, c[0x33],
                c[0xce]//2, c[0x9f], c[0x1d], c[0x45])
        if len(kept) < width//2 or cell not in seen:
            kept.append(v)
            seen.add(cell)
            if len(kept) == width:
                return kept
        else:
            extra.append(v)
    return kept+extra[:width-len(kept)]


def prune(candidates, width, guide, turning, wide, visual):
    keep = diverse if wide else choose
    if not guide and not turning:
        return keep(candidates, width)
    ranked = {}
    for k, (loss, c, path, jump_at) in candidates.items():
        rank = loss+estimate(c, guide)
        if turning:
            rank += braking(c, turning)
        ranked[k] = rank, c, path, loss, jump_at
    return [(q, c, h, t) for _, c, h, q, t in keep(ranked, (3 if visual else 4)*width)]


def pipe_scroll(lift, state, t, end, pictures):
    """The player disappears but the background can keep moving.

    Score only the remainder of the outgoing scene. In the pipe the
    control policy is neutral. Discard these trial steps, just as for
    the forecast of the next room.
    """
    changes = []
    for i in range(t+1, min(end, t+64)+1):
        state = lift.step(state, 0)
        if state[14] not in (2, 3) or state[0x770] != 1:
            break
        if i in pictures:
            changes.append(scroll_error(state, pictures[i][0]))
    return dict(pictures=len(changes), worst=max(changes, default=0),
                loss=sum(scroll_loss(dx) for dx in changes))


def collect(lift, ends, variants, job, t, pictures):
    # Check the tail before merging exits with the same time and phase.
    # They may have different scroll speeds even if both enter the pipe.
    count = 16 if job["goal"] == "pipe" else 5
    for loss, c, path in nsmallest(count, ends.values(), key=lambda v: v[0]):
        look = landing(lift, c, t, job)
        if look is None:
            continue
        extra = {}
        if job["goal"] == "pipe":
            tail = pipe_scroll(lift, c, t, job["end"], pictures)
            loss += tail["loss"]
            extra["pipe_scroll"] = tail
        key = t, c[9]
        if key not in variants or variants[key][0] > loss+look:
            variants[key] = loss+look, path, t, look if "future" in job else 0., extra


def displaced_tail(report):
    """Detect persistent drift even when each frame is only one pixel off.

    A single bad read cannot qualify. Each cost is bounded by the
    worst cost in this tail, so at least 80% must be nonzero.
    """
    tail = report.get("pipe_scroll")
    if not tail or tail["pictures"] < 6 or not tail["worst"]:
        return False
    return tail["loss"] >= .8*tail["pictures"]*scroll_loss(tail["worst"])


def stopped(front, job, t):
    price, c, _, _ = front[0]
    raise Miss(f"no {job['goal']} by {t}, best had mode {c[14]}, scroll {camera(c)}, "
               f"score {points(c)}, coins {coins(c)}, timer {timer(c)}, loss {price:.1f}")


class Beam:
    """A bounded collection of full-state frontiers on a single room path."""
    def __init__(self, lift, seed, start, job, targets):
        self.lift, self.job, self.start = lift, job, start
        self.origin, active = transition(lift, seed, start-1, job["level"])
        self.first = (start, [(0., seed, b"", -100)])
        self.end = job["end"]
        self.rows = rows = observations(lift, active, self.origin, self.end, targets)
        self.filtered = filtered_tracks(targets, rows, self.origin)
        self.clutter = entrance_proposal(targets, rows, self.origin, self.end, sprite(active)[1])
        self.travel = motion(rows, self.origin, self.end)
        self.width = job["width"]
        if job["mode"] == "swim":
            self.width *= 5
            self.travel = {i: (True, False) for i in self.travel}
        self.pictures = {a[1]: (a, b) for a, b in zip(rows, rows[1:]+rows[-1:])}
        self.water = strokes(job.get("strokes", []))
        self.audio = {} if self.water else pulses(job["signals"])
        self.work, self.saved, self.trials = 0, [], []

    def flag_loss(self, keys):
        """Reprice a proposed flag path with the original pictures and sound."""
        state, price, last = self.first[1][0][1], 0., 0
        if self.audio:
            price = score_sound(self.lift, state, self.start, keys, self.audio)
        for t, pad in enumerate(keys, self.start):
            state = self.lift.step(state, pad)
            price += .25*CHANGES[pad ^ last] + .02*(pad != RUN)
            if t >= self.origin and t in self.pictures:
                picture, later = self.pictures[t]
                price += score(state, picture, self.job["mode"], later)
            last = pad
        if not valid(state, self.job):
            raise Miss("revised approach missed the flag")
        return round(price+landing(self.lift, state, t, self.job), 5)

    def remember(self, t, front):
        """Keep the entrance and recent frontiers. Thin older ones by spacing.

        A wrong turn can be fatal hundreds of updates after the first
        mismatch. Discarding the oldest frontier on every save would then
        leave only continuations that have already taken the wrong turn.
        """
        saved = self.saved
        saved.append((t, front))
        if len(saved) > 24:
            # Remove the interior sample that leaves the shortest gap.
            drop = min(range(1, len(saved)-16), key=lambda i: saved[i+1][0]-saved[i-1][0])
            saved.pop(drop)

    def run(self, entry, strategy, until=None, opened=(), pictures=None):
        if pictures is None:
            pictures = self.pictures
        start, front = entry
        self.trials.append([start, strategy])
        width = self.width
        visual = strategy == "visual"
        audio = {} if visual else self.audio
        travel = self.travel
        wide = strategy == "diverse"
        if wide:
            width *= 2
        # Without an audible takeoff near the entrance, try delayed motion
        # too. A sparse recording may not capture the first acceleration.
        if wide and start == self.origin and not self.audio and self.job["mode"] != "swim":
            travel = dict(travel)
            for t in range(self.origin, min(self.origin+45, self.end+1)):
                travel[t] = False, False
        if opened:
            width *= 2
            travel = dict(travel)
            for t in opened:
                travel[t] = False, False
        if strategy == "momentum":
            travel = dict(travel)
            continue_run(travel, self.rows, self.end)
        variants, first = {}, None
        for t in range(start, self.end+1):
            if strategy == "observe" and t >= self.origin and (t-self.origin) % 24 == 0:
                self.remember(t, front)
            direction = travel.get(t, (True, False))
            candidates, ends, work = expand(self.lift, front, self.job, t, direction,
                                            pictures.get(t), audio, t >= self.origin, wide,
                                            None if visual else self.water, strategy == "soft", bool(opened))
            self.work += work
            if ends:
                collect(self.lift, ends, variants, self.job, t, pictures)
                if variants and first is None:
                    first = t
            if (first is not None and t >= first+6) or not candidates:
                break
            guide, turning = None, None
            if t >= self.origin and not direction[0]:
                guide, turning = ahead(self.rows, t), return_path(self.rows, t)
            front = prune(candidates, width, guide, turning, wide, visual)
            if t == until:
                self.prefix_loss = min(v[0] for v in front)
                return front[0][2]
        self.end_front, self.finish = front, t
        if until is not None:
            stopped(front, self.job, t)
        return [(path, dict(loss=round(q, 5), forecast=round(look, 5),
                            origin=self.origin, accepted=t, strategy=strategy, **extra))
                for q, path, t, look, extra in sorted(variants.values(), key=lambda v: v[0])]

    def conflict(self, path, counters=False):
        """Locate a sustained discrepancy, ignoring isolated outliers."""
        state = self.first[1][0][1]
        recent = []
        for t, pad in enumerate(path, self.start):
            state = self.lift.step(state, pad)
            if t < self.origin or t not in self.pictures or state[14] != 8:
                continue
            p = self.pictures[t][0]
            x, y = sprite(state)
            delta = scroll_error(state, p)
            poor = moving(p) and max(abs(x-p[2]), abs(y-p[3])) > 4
            wrong = counters and ((p[5] >= 0 and p[5] != coins(state)) or
                                  (p[6] >= 0 and p[6] != points(state)))
            # An isolated late digit should not reinforce an unrelated
            # error in a pose. Require persistence in one channel.
            recent = recent[-4:]+[(t, delta >= 2 or poor, wrong)]
            if len(recent) == 5 and any(sum(v[k] for v in recent) >= 4 for k in (1, 2)):
                return recent[0][0]
        return None

    def recover(self, event):
        """Bounded backtracking. Keep the generated prefix and relax the beam
        leading into a discrepancy, while retaining alternative subpixel states.
        """
        cut = (event or self.finish)-96
        return next((pair for pair in reversed(self.saved) if pair[0] <= cut),
                    self.saved[0] if self.saved else self.first)

    def occluded(self):
        """Retry a broken pose track while keeping all scroll and HUD evidence."""
        if self.clutter:
            masked = self.clutter
            rows = [v[:] for v in self.rows]
            ignored = set(masked)
            for row in rows:
                if row[0] in ignored:
                    row[8] = -1
            result = self.occlusion_trial(rows, masked)
            if result:
                return result
            # The entrance and a later false track can both need repair.
            combined, extra = clean_track(rows)
            if extra:
                return self.occlusion_trial(combined, sorted(masked+extra))
            return []
        return self.occlusion_trial(*clean_track(self.rows))

    def occlusion_trial(self, rows, masked):
        if not masked:
            return []
        other = Beam(self.lift, self.first[1][0][1], self.start, self.job, rows)
        result = other.run(other.first, "occlusion")
        if not result:
            # After a false track near the entrance, even the oldest
            # saved alternatives can share a later error. Explore a
            # wider set of subpixel states along the cleaned track.
            result = other.run(other.first, "diverse")
        self.work += other.work
        self.trials.extend(other.trials)
        for path, stats in result:
            stats["masked_pictures"] = masked
            # Rank against other entrances on the original measurements.
            # Otherwise hiding a few poses can make a weak branch win.
            penalty = self.restore_poses(path, set(masked))
            stats["loss"] = round(stats["loss"]+penalty, 5)
        return sorted(result, key=lambda pair: pair[1]["loss"])

    def soft_search(self, opened=()):
        """A coherent but biased sprite track can also prune the right branch.

        Reduce the influence of that one channel during proposal, then
        compare the surviving paths using all the original observations.
        """
        if opened:
            result = self.run(self.first, "coast", opened=opened)
        else:
            result = self.run(self.first, "soft")
        for path, stats in result:
            if opened:
                stats["horizontal_weight"] = SOFT_POSE
                stats["coasting"] = opened
            else:
                stats["pose_weight"] = SOFT_POSE
            stats["proposal_loss"] = stats["loss"]
            discount = (1-SOFT_POSE)*self.restore_poses(path, horizontal=bool(opened))
            stats["loss"] = round(stats["proposal_loss"]+discount, 5)
        return sorted(result, key=lambda pair: pair[1]["loss"])

    def restore_poses(self, path, masked=None, horizontal=False, pictures=None):
        if pictures is None:
            pictures = self.pictures
        state = self.first[1][0][1]
        omitted = 0.
        for tick, pad in enumerate(path, self.start):
            state = self.lift.step(state, pad)
            if tick >= self.origin and tick in pictures:
                obs, later = pictures[tick]
                if masked is None or obs[0] in masked:
                    hidden = masked_pose(state, obs, horizontal)
                    omitted += score(state, obs, self.job["mode"], later)
                    omitted -= score(state, hidden, self.job["mode"], later)
        return omitted

    def reconsider(self, result):
        """Use a playable path to challenge the entrance filter once.

        A stopped scout can suppress a whole jump. Require the completed
        path to agree with the withheld horizontal track and disagree in
        height at several samples. Retain the old path as a fallback.
        """
        if not self.filtered:
            return result
        last = self.filtered[-1][-1][1]
        state, states = self.first[1][0][1], {}
        for t, pad in enumerate(result[0][0], self.start):
            if t > last:
                break
            state = self.lift.step(state, pad)
            if t >= self.origin:
                states[t] = state
        hidden = [p for group in self.filtered if supported_track(states, group) for p in group]
        if not hidden:
            return result
        pictures = dict(self.pictures)
        for p in hidden:
            pictures[p[1]] = p, pictures[p[1]][1]
        trials = self.run(self.first, "reacquire", pictures=pictures)
        if self.job["goal"] != "pipe":
            travel = dict(self.travel)
            continue_run(travel, self.rows, self.end)
            if travel != self.travel:
                trials += self.run(self.first, "momentum", pictures=pictures)
        return self.compare_tracks(result, trials, hidden, pictures)

    def compare_tracks(self, result, trials, hidden, pictures):
        """Improve the withheld track without trading away the original fit."""
        original, summary = result[0]
        seen = {p[0] for p in hidden}
        before = self.restore_poses(original, seen, pictures=pictures)
        for path, report in sorted(trials, key=lambda pair: pair[1]["loss"]):
            if report["accepted"] < hidden[-1][1]:
                continue
            after = self.restore_poses(path, seen, pictures=pictures)
            # Preserve the public loss scale across different entrances.
            price = round(report["loss"]-after, 5)
            if after >= before or price > summary["loss"]:
                continue
            checks = dict(pictures=sorted(seen), before=round(before, 5),
                          after=round(after, 5), original=summary["loss"])
            winner = dict(report, reacquired=checks, proposal_loss=report["loss"], loss=price)
            return [(path, winner)] + [(k, v) for k, v in result if k != path]
        return result

    def solve(self, until):
        result = self.run(self.first, "observe", until)
        if until is not None:
            return result
        failed = not result
        path = result[0][0] if result else self.end_front[0][2]
        # The wrong final score on a failed branch says nothing about
        # alternatives discarded *before* a missed collision or pickup.
        diverged = self.conflict(path, counters=failed)
        if diverged is None and result and displaced_tail(result[0][1]):
            diverged = result[0][1]["accepted"]
        if diverged is not None or (failed and self.job["goal"] == "pipe"):
            more = self.run(self.recover(diverged), "diverse")
            if more and (not result or more[0][1]["loss"] < result[0][1]["loss"]):
                result = more
        if not result and self.job["goal"] != "pipe":
            # The camera and the player can stop for different reasons.
            result = self.run(self.first, "momentum")
            if not result and diverged is not None:
                # An earlier obstacle may require braking even if the
                # last one does not. Retain the observed approach up to
                # the conflict and try forward motion just on the suffix.
                entry = self.recover(diverged)
                if entry[0] > self.origin:
                    result = self.run(entry, "momentum")
        if not result and self.job["goal"] == "pipe":
            # The appearance of an enemy can make the current state
            # unusable. First test a different allocation of the local
            # beam in case misleading sound or a missed start caused it.
            result = self.run(self.first, "visual")
            if self.audio or self.water:
                seed = self.first[1][0][1]
                for keys, stats in result:
                    cost = score_sound(self.lift, seed, self.start, keys, self.audio, self.water)
                    stats["loss"] = round(stats["loss"]+cost, 5)
                result.sort(key=lambda pair: pair[1]["loss"])
        # A recovered entrance can still run several updates late if a
        # patch of scenery wins the pose track. Compare a second proposal
        # on the original observations before moving to the next room.
        if not result or self.contested(result):
            more = self.occluded()
            if more and (not result or more[0][1]["loss"] < result[0][1]["loss"]):
                result = more
        if not result and any(scored_pose(p) for p in self.rows):
            result = self.soft_search()
        if not result and self.job["mode"] != "swim":
            # A narrow speed prior can exclude a short brake entirely.
            # Keep jump height, sound and scroll at their original weight.
            opened = coasting(self.rows, self.travel)
            if opened:
                result = self.soft_search(opened)
        if not result:
            stopped(self.end_front, self.job, self.finish)
        result = self.reconsider(result)
        return [(keys, dict(stats, expanded=self.work, trials=self.trials, recovered=failed))
                for keys, stats in result]

    def contested(self, result):
        if not self.clutter and self.job["goal"] != "pipe":
            return False
        if self.conflict(result[0][0], counters=True) is None:
            return False
        return bool(self.clutter or stationary_clutter([v[:] for v in self.rows]))


def stationary_exits(lift, seed, start, job, targets):
    """A stationary camera supplies no scroll clock for the basement exit.

    Compare neighbouring phases of the position measurements. Keep the HUD
    and actual deadline fixed, then carry the best exits into the next room.
    """
    results = []
    last = next((p[1] for p in targets if p[5] == job["coins"] and p[6] == job["score"]), job["end"])
    for delta in (0, -1, 1, -2, 2):
        shifted = [[p[0], p[1]+delta, *p[2:]] for p in targets]
        beam = Beam(lift, seed, start, dict(job, width=min(job["width"], 22)), shifted)
        beam.end = min(beam.end, last+72)
        for keys, stats in beam.run(beam.first, "observe"):
            results.append((keys, dict(stats, expanded=beam.work, trials=beam.trials,
                                       search_shift=delta, recovered=bool(delta))))
    return sorted(results, key=lambda pair: pair[1]["loss"])[:7]


def track(lift, seed, start, job, targets, until=None):
    if (until is None and job.get("paired") and job["goal"] == "pipe" and targets
            and all(p[4] == targets[0][4] for p in targets)):
        result = stationary_exits(lift, seed, start, job, targets)
        if result:
            return result
    return Beam(lift, seed, start, job, targets).solve(until)
