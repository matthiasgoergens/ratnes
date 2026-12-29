"""Power-on SMB route search, driven by measured poses and scroll.

All times are completed, lifted NMIs. Time zero is the room entry state
selected by start_game(). The emulator subsequently determines how many
display frames each step occupied. No downloaded movie or savestate is
an input to this search.
"""
from __future__ import annotations

from .smb_scroll import camera
from .smb_search import A, B, CHANGES, LEFT, RUN, choose, group
from .smb_vision import sprite

BRAKE = LEFT | B
ACCEL = (RUN, RUN | A, 128, 129, BRAKE, BRAKE | A, B, B | A)
POOLS = {
    "BASE": (RUN, RUN | A),
    "ACCEL": ACCEL,
    "ENTER": ACCEL + (0, 32, 34, 160, 162, 98),
    "WALK": ACCEL + (LEFT, LEFT | A, 0, A),
    "IDLE": (0, B, RUN),
}
FIELDS = {"state": 0x1d, "face": 0x33, "speed": 0x57, "y": 0xce,
          "screen_x": 0x217, "destination": 0x750}


def start_game(lift, delay):
    """Reproduce a generated title sequence or try Start after a neutral interval."""
    if isinstance(delay, dict):
        from . import smb_menu
        return smb_menu.start_game(lift, delay)
    if type(delay) is not int or not 0 <= delay <= 10000:
        raise ValueError("invalid SMB title delay")
    c = lift.reset
    for _ in range(delay):
        c = lift.step(c, 0)
    c = lift.step(c, 8)
    if c[0x770] != 1:
        raise ValueError(f"Start was not accepted after {delay} ticks")
    for n in range(245):
        if c[14] == 7 and c[0x772] == 3:
            return c, bytes(delay) + b"\x08" + bytes(n)
        c = lift.step(c, 0)
    raise ValueError("could not reach the first room")


def advance(lift, state, pads):
    for pad in pads:
        state = lift.step(state, pad)
    return state


def world_x(c):
    return c[0x6d] * 256 + c[0x86]


def points(c):
    return sum(a * b for a, b in zip(c[0x7de:0x7e3], (100000, 10000, 1000, 100, 10)))


def facing(c, obs):
    """Compare the horizontal flip of the prepared sprite on clear poses."""
    if obs[8] < 875 or abs(obs[9]) < 70 or not 31 <= obs[3] <= 198:
        return 0
    return int(bool(c[0x216] & 64) != (obs[9] < 0))


def coins(c):
    return c[0x7ed] * 10 + c[0x7ee]


def error(c, obs, mode="run"):
    """Robust, clipped loss. A negative camera or strength masks that term."""
    _, _, x, y, scroll, _, _, _, strength, _ = obs
    px, py = sprite(c)
    value = 0.
    if mode == "opening":
        if strength >= 560 and y < 200:
            value += (min(20, max(0, abs(x - px) - .55)) * 1.1
                      + min(27, max(0, abs(y - py) - .52)) * 1.5)
    elif strength >= 500 and y <= 198:
        value += (min(16, max(0, abs(x - px) - .55)) * 1.12
                  + min(23, max(0, abs(y - py) - .58)) * 1.42)
    if scroll >= 0:
        delta = camera(c) - scroll
        if mode in ("castle", "swim"):
            delta = (delta + 512) % 1024 - 512
        value += min(30, max(0, abs(delta) - .31)) * (1.7 if mode == "opening" else 1.65)
    return value


def bucket(c, pad, mode):
    """Heuristic priority buckets. These are not proven equivalence classes."""
    if mode == "swim":
        # Equal screen coordinates can diverge on the next stroke. Preserve
        # fractional motion, vertical force and the remaining stroke cooldown.
        return (c[0x86], c[0x400], c[0xce], c[0x57], c[0x9f], c[0x433], c[0x416] >> 4,
                c[0x1d], c[0x709], c[0x782], c[0x70c], pad & A, c[14])
    if mode == "opening":
        return group(c, pad) + (c[0x433], c[0x70a])
    key = group(c, pad) + (c[0x433], coins(c))
    if mode in ("score", "castle"):
        return key + (points(c),)
    return key


def costs(q, c, job, j, mode, obs, p, old):
    if mode == "opening":
        q = q + .15 * CHANGES[p ^ old] + (.025 if p != RUN else 0)
    else:
        q = q + .38 * CHANGES[p ^ old] + (.016 if p != RUN else 0)
    if obs:
        q += error(c, obs, mode)
        if "facing" in job:
            q += job["facing"] * facing(c, obs)
    if mode == "swim" and p & A and not old & A:
        q += .78
    if c[14] in (6, 11) or c[0x770] == 3:
        q += 500
    if "destination" in job:
        if c[0x750] != job["destination"]:
            q += 35
        if c[14] == 3:
            q -= 20
    for start, end, goal, value in job.get("goals", ()):
        if start <= j <= end and c[14] == goal:
            q -= value
    if "coin_after" in job and j >= job["coin_after"]:
        q += abs(coins(c) - job["coins"]) * 7
    if "points_after" in job and job["points_after"] <= j <= job.get("points_stop", j):
        if points(c) != job["points"]:
            q += 180
    for start, end, key, desired, penalty in job.get("expect", ()):
        if start <= j <= end and c[FIELDS[key]] != desired:
            q += penalty
    return q


def turns(lift, state, first, job, obs):
    """Seed a reversal by varying brake onset and release independently."""
    lo, hi, release = job["turn"]
    frontier = []
    for start in range(lo, hi + 1):
        for end in range(release - 4, release + 1):
            c, price, path = state, 0., bytearray()
            for j in range(first, release + 1):
                pad = RUN if j < start else BRAKE if j <= end else B
                c = lift.step(c, pad)
                path.append(pad)
                if j in obs:
                    price += error(c, obs[j], "castle")
            if c[0x750] == job["dest"]:
                frontier.append((price, c, bytes(path)))
    if not frontier:
        raise ValueError("no braking approach reached the destination")
    return frontier, release + 1


def beam(lift, seed, first, job, targets):
    """Expand complete lifted states, restricting controls by route windows."""
    phase, mode = job.get("offset", 0), job.get("mode", "run")
    obs = {v[1] + phase: v for v in targets}
    frontier = [(0., seed, b"")]
    if "turn" in job:
        frontier, first = turns(lift, seed, first, job, obs)
    for t in range(first, job["end"] + phase + 1):
        candidates = {}
        j = t - phase
        group_name = job.get("pool", "BASE")
        for start, end, name in job.get("windows", ()):
            if start <= j <= end:
                group_name = name
        for price, state, path in frontier:
            old = path[-1] if path else 0
            active = state[14] in (7, 8) and state[0x770] == 1
            pads = POOLS[group_name] if active else (0,)
            for pad in pads:
                c = lift.step(state, pad)
                q = costs(price, c, job, j, mode, obs.get(t), pad, old)
                key = bucket(c, pad, mode)
                if key in candidates and candidates[key][0] <= q:
                    continue
                candidates[key] = q, c, path + bytes([pad])
        frontier = choose(candidates, job["width"])
    price, final, path = frontier[0]
    if not path or advance(lift, seed, path) != final:
        raise ValueError("beam result could not be reproduced")
    return path, dict(loss=round(price, 6), offset=phase, retained=len(frontier))
