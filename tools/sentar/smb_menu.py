"""Search additional SMB title phases in paired mode using ordinary input.

The demo can return to the title with Start. Two Select presses can keep the
menu active while restoring one-player mode. Use these sequences only to
propose phases. Recreate each finalist from power and recheck every exit.
"""
from __future__ import annotations

from .smb_beam import advance
from .smb_track import Miss

# Bounded search parameters for this cartridge, not console timing constants.
WAIT = 8192
PERIOD = 360
PAIR = bytes(210)+bytes([4])+bytes(35)+bytes([4])+bytes(113)


def wait(count):
    """Leave neutral updates between the final Select and Start."""
    periods, tail = divmod(count, PERIOD)
    return PAIR*periods+(PAIR[:tail] if tail > 272 else bytes(tail))


def title(settings):
    if set(settings) != {"restart", "delay"}:
        raise ValueError("invalid generated menu timing")
    first, start = settings["restart"], settings["delay"]
    if type(start) is not int or not 26 <= start <= WAIT:
        raise ValueError("invalid title menu delay")
    if first is None:
        return wait(start)
    if type(first) is not int or not 0 <= first < start-26:
        raise ValueError("invalid demo return")
    return bytes(first)+bytes([8])+wait(start-first-1)


def enter(lift, c):
    c = lift.step(c, 8)
    if c[0x770] != 1:
        return None
    for i in range(245):
        if c[14] == 7 and c[0x772] == 3:
            return c, i
        c = lift.step(c, 0)
    return None


def start_game(lift, settings):
    pads = title(settings)
    result = enter(lift, advance(lift, lift.reset, pads))
    if not result:
        raise ValueError("could not reproduce the generated title sequence")
    state, neutral = result
    return state, pads+bytes([8])+bytes(neutral)


def candidates(lift, limit=WAIT):
    """Retain the latest demo return in each observed countdown phase.

    A sampled counter nominates a delay. Always test the actual menu, mode
    and entry using the lift. This explores one family per delay, not every
    possible title sequence or power-on state.
    """
    c, families = lift.reset, {}
    for d in range(limit+1):
        if c[0x770] == 0 and c[0x772] == 3 and c[14] in (9, 11):
            back = lift.step(c, 8)
            if back[0x772] == 0:
                sample = advance(lift, back, bytes(26))
                phase = (sample[0x77f]-16+d+27) % 21
                families.setdefault(phase, []).append((d, back))
        c = lift.step(c, 0)
        if d < 26:
            continue
        options = families.get(d % 21, ())
        restart, seed = next((v for v in reversed(options) if v[0] < d-26), (None, lift.reset))
        if restart is None and d % 21 != 26 % 21:
            continue
        before = advance(lift, seed, wait(d if restart is None else d-restart-1))
        if before[0x77a] or before[0x77f] != 16:
            continue
        result = enter(lift, before)
        if result and result[1] == 160:
            yield dict(delay=d, restart=restart), result[0]


def errors(lift, seed, path, marks):
    from .smb_route import projectile
    c, prev, residuals = seed, 0, []
    for t, v, y, x in marks:
        if not 1 <= t <= len(path) or t < prev:
            raise Miss("unordered projectile probes or missing prefix")
        if hasattr(lift, "advance"):
            c = lift.advance(c, path[prev:t])
        else:
            c = advance(lift, c, path[prev:t])
        pos = projectile(c, v, y)
        residuals.append(None if pos is None else pos-x)
        prev = t
    return residuals


def rank(lift, path, marks, limit=WAIT, selected=None):
    """Two separated flight observations screen starts. Score all surviving marks."""
    from .smb_follow import capped_loss, matches
    if len(marks) < 4:
        raise Miss("not enough projectile observations to rank starts")
    samples = [marks[len(marks)//4], marks[3*len(marks)//4]]
    trials, tested = [], 0
    delays = set(selected) if selected is not None else None
    for settings, seed in candidates(lift, limit):
        tested += 1  # Every menu start is regenerated and must reach room entry.
        if delays is not None and settings["delay"] not in delays:
            continue
        coarse = errors(lift, seed, path, samples)
        if any(x is None or abs(x) > 4 for x in coarse):
            continue
        residuals = errors(lift, seed, path, marks)
        total = sum(abs(x) if x is not None else 1024 for x in residuals)
        row = dict(boot=settings, residuals=residuals, loss=total)
        trials.append(dict(row, matches=matches(row), cost=capped_loss(row)))
    if delays is not None and {t["boot"]["delay"] for t in trials} != delays:
        raise Miss("start proposals failed to reproduce from the title")
    trials.sort(key=lambda r: (r["cost"], r["loss"], r["boot"]["delay"]))
    if not trials or trials[0]["matches"] < max(3, len(marks)//2):
        raise Miss("no menu sequence corroborated by projectile observations")
    best = trials[0]
    plausible = [v["boot"] for v in trials if v["matches"] >= best["matches"]
                 and v["cost"] <= best["cost"]+2*len(marks)]
    evidence = dict(through=marks[-1][0], tested=tested, delay_limit=limit, samples=[m[0] for m in samples],
                    trials=trials, best_loss=min(row["loss"] for row in trials))
    return plausible[:6], evidence
