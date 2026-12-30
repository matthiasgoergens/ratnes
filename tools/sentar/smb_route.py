"""Join observation-guided SMB searches, with no supplied inputs or state."""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from math import isfinite

from .smb_ambiguity import validate
from .smb_beam import FIELDS, POOLS, advance, beam, coins, points, start_game
from .smb_flags import flag
from .smb_jumps import refine
from .smb_opening import register
from .smb_pipes import clip, pipe, short
from .smb_retime import motion_targets, retime
from .smb_scroll import camera
from .smb_search import signed
from .smb_warp import lower, upper

OPTIONAL = {
    "track": "pipe_delays paired menu_delays",
    "beam": "offset mode pool windows expect goals coin_after coins points_after points_stop points "
            "turn dest destination facing register",
    "pole": "reach timer contact",
    "landing": "reach",
    "phase": "",
    "start": "",
    "warp": "",
    "upper": "",
    "clip": "screen_x backwards",
    "retime": "reach settle motion poses",
    "polish": "",
    "pipe": "timer",
    "short": "",
}
NEEDED = {
    "track": "rooms width observations marks signals",
    "beam": "width end observations",
    "pole": "score observations",
    "landing": "score contact observations second end",
    "phase": "delays marks",
    "start": "end scores",
    "warp": "take reverse land end crop observations",
    "upper": "reverse hidden world observations",
    "clip": "take reverse end scroll coins min_x",
    "retime": "observations",
    "polish": "observations outlines effects projectiles width timing",
    "pipe": "end scroll destination",
    "short": "take",
}


class Memo:
    """A bounded cache for repeated trajectories *inside one stage*.

    Use exact lifted states as keys. No matching on a subset of RAM here.
    """
    def __init__(self, lift):
        self.step = lru_cache(maxsize=4096)(lift.step)


def details(c):
    return dict(world=c[0x75f] + 1, room=c[0x75c] + 1, camera=camera(c),
                score=points(c), coins=coins(c), timer=list(c[0x7f8:0x7fb]),
                mode=c[14], task=c[0x770], destination=c[0x750])


def projectile(c, velocity, row):
    for j in range(1, 7):
        if c[14 + j] and c[21 + j] == 51 and c[29 + j] and c[206 + j] == row - 8:
            if signed(c[87 + j]) == velocity:
                return c[109 + j] * 256 + c[134 + j]
    return None


def phase(lift, history, job):
    """Rank distinct power-on delays by visible projectile tracks."""
    if any(not 1 <= mark[0] <= len(history) for mark in job["marks"]):
        raise ValueError("projectile observation outside searched steps")
    trials = []
    for delay in job["delays"]:
        c, _ = start_game(lift, delay)
        prior, residuals = 0, []
        for t, v, y, target in sorted(job["marks"]):
            c = advance(lift, c, history[prior:t])
            actual = projectile(c, v, y)
            residuals.append(None if actual is None else actual - target)
            prior = t
        loss = sum(abs(d) if d is not None else 1024 for d in residuals)
        trials.append(dict(boot=delay, loss=loss, residuals=residuals))
    winner = min(trials, key=lambda r: r["loss"])
    if all(x is None for x in winner["residuals"]):
        raise ValueError("no candidate produced a matching projectile")
    return winner["boot"], dict(trials=trials, best_loss=winner["loss"])


def integer(n, lo=0, hi=1000000):
    return type(n) is int and lo <= n <= hi


def numbers(row, size):
    return (isinstance(row, list) and len(row) == size
            and all(type(v) in (int, float) and abs(v) < 1e10 and isfinite(v) for v in row))


def check_beam(job):
    if "register" in job and job.get("mode") != "opening":
        raise ValueError("automatic registration applies to the opening only")
    if not integer(job["width"], 1, 4096) or not integer(job.get("offset", 0), -512, 512):
        raise ValueError("invalid beam width or offset")
    if job.get("mode", "run") not in ("run", "opening", "score", "castle", "swim"):
        raise ValueError("unknown SMB movement model")
    if job.get("pool", "BASE") not in POOLS:
        raise ValueError("unknown SMB action pool")
    for row in job.get("windows", ()):
        if len(row) != 3 or row[2] not in POOLS or not all(integer(k) for k in row[:2]):
            raise ValueError("invalid action window")
    for row in job.get("expect", ()):
        if len(row) != 5 or row[2] not in FIELDS or not numbers(row[:2] + row[3:], 4):
            raise ValueError("invalid soft state observation")
    if any(not numbers(v, 4) for v in job.get("goals", ())):
        raise ValueError("invalid mode goal")
    for condition, field in (("points_after", "points"), ("coin_after", "coins"), ("turn", "dest")):
        if condition in job and field not in job:
            raise ValueError(f"{condition} requires {field}")
    if "turn" in job:
        a, b, c = job["turn"]
        if not all(integer(x) for x in (a, b, c)) or not a <= b <= c <= job["end"]:
            raise ValueError("invalid turn window")


def check_retime(job, rows):
    if not integer(job.get("reach", 3), 1, 8) or not integer(job.get("settle", 360), 1, 2000):
        raise ValueError("invalid jump timing or rejoin limit")
    if type(job.get("motion", False)) is not bool:
        raise ValueError("motion refinement requires a boolean")
    if "poses" not in job:
        return
    if not job.get("motion") or not isinstance(job["poses"], list) or not job["poses"]:
        raise ValueError("pose labels require a motion search")
    known = {v[0] for v in rows if v[8] >= 680}
    for item in job["poses"]:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("invalid pose observation")
        picture, tag = item
        if (not integer(picture, 0, 10**9) or picture not in known
                or not isinstance(tag, str) or len(tag) != 16
                or any(c not in "0123456789abcdef" for c in tag)):
            raise ValueError("invalid, repeated or unsupported pose label")
        known.remove(picture)


def check_polish(job, rows):
    """Accept observations and time votes, never proposed controller sequences."""
    if "through" in job or not integer(job["width"], 1, 1024):
        raise ValueError("invalid position refinement prefix or width")
    value = job["timing"]
    if not isinstance(value, str) or len(value) != 64 or any(x not in "0123456789abcdef" for x in value):
        raise ValueError("invalid position refinement clock")
    if any(not isinstance(job[k], list) for k in ("outlines", "effects", "projectiles")):
        raise ValueError("expected measurement lists for position refinement")
    if (not job["outlines"] or any(p[1] < 1 for p in rows)
            or any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(rows, rows[1:]))):
        raise ValueError("expected ordered positive position observations")
    available = {p[0] for p in rows if p[8] >= 925 and 7 < p[2] < 235 and 31 <= p[3] < 200}
    for outline in job["outlines"]:
        if (not numbers(outline, 3) or not integer(outline[0], 0, 10**9)
                or outline[0] not in available or not 0 <= outline[1] < 256 or not 0 <= outline[2] < 240):
            raise ValueError("invalid, duplicate or unsupported outline")
        available.remove(outline[0])
    ticks = {p[1] for p in rows}
    for t in job["projectiles"]:
        if not integer(t, 1) or t not in ticks:
            raise ValueError("invalid projectile tick")
        ticks.remove(t)
    seen = set()
    for t, name, shift in job["effects"]:
        family = t, name == "coin"
        if (not integer(t, 1) or name not in ("jump", "stroke", "coin") or family in seen
                or type(shift) is not int or shift not in (-1, 1)):
            raise ValueError("invalid or duplicate audio timing vote")
        seen.add(family)


def check_job(job, observations):
    method = job["method"]
    if method not in NEEDED:
        raise ValueError("unknown SMB search method")
    needed = set(NEEDED[method].split())
    allowed = needed.union(OPTIONAL[method].split(), ("name", "method", "through"))
    if not needed.issubset(job) or set(job) - allowed:
        raise ValueError(f"missing or unsupported fields in {method} stage")
    if not isinstance(job.get("name"), str) or not job["name"]:
        raise ValueError("each stage needs a name")
    if "observations" in job and job["observations"] not in observations:
        raise ValueError("missing observation group")
    for key in ("end", "through", "land", "world", "destination", "score", "timer", "contact", "second"):
        if key in job and not integer(job[key]):
            raise ValueError(f"invalid {key}")
    for key in ("take", "reverse", "hidden", "crop"):
        if key in job:
            a, b = job[key]
            if not integer(a) or not integer(b) or not a <= b <= a + 10000:
                raise ValueError(f"invalid {key} interval")
    if method == "beam":
        check_beam(job)
    if method == "track":
        from .smb_sparse import check_track
        check_track(job, observations[job["observations"]])
    if method == "clip":
        if "screen_x" in job and not integer(job["screen_x"], 0, 255):
            raise ValueError("invalid clip screen position")
        if "backwards" in job and ("screen_x" not in job or type(job["backwards"]) is not bool):
            raise ValueError("backwards must be a boolean used with screen_x")
    if method == "pole" and not integer(job.get("reach", 3), 0, 10):
        raise ValueError("invalid staircase window")
    if method == "landing" and not integer(job.get("reach", 0), 0, 6):
        raise ValueError("invalid landing window")
    if method == "polish":
        check_polish(job, observations[job["observations"]])
    if method == "retime":
        check_retime(job, observations[job["observations"]])
    if method == "phase":
        if not job["delays"] or not all(integer(x, 0, 10000) for x in job["delays"]):
            raise ValueError("missing or invalid title delays")
        if not job["marks"] or not all(numbers(v, 4) and integer(v[0]) for v in job["marks"]):
            raise ValueError("missing or invalid projectiles")
    if method == "start":
        if not job["scores"] or not all(numbers(v, 2) and integer(v[0], 0, 10000)
                                        and v[1] >= 0 for v in job["scores"]):
            raise ValueError("invalid title scores")


def check(plan):
    """Reject unknown fields, including any purported movie, pads or seed."""
    try:
        if set(plan) != {"version", "boot", "stages", "observations"} or plan["version"] != 1:
            raise ValueError("expected a version 1 SMB observation plan")
        if not integer(plan["boot"], 0, 10000) or not plan["stages"]:
            raise ValueError("invalid opening or empty plan")
        for values in plan["observations"].values():
            if not values or not all(numbers(o, 10) and integer(o[0], 0, 10**9)
                                     and integer(o[1], -512) for o in values):
                raise ValueError("expected ten numbers per measured picture")
        paired = plan["stages"][0].get("paired", False)
        for index, job in enumerate(plan["stages"]):
            check_job(job, plan["observations"])
            if paired and job["method"] in ("phase", "start"):
                raise ValueError("paired tracking already determines the generated title sequence")
            if job["method"] == "polish" and (not index or index != len(plan["stages"])-1):
                raise ValueError("position refinement must finish an existing route")
    except (AttributeError, KeyError, IndexError, TypeError) as exc:
        raise ValueError("malformed SMB observation plan") from exc


def stage(lift, initial, seed, prefix, job, targets, signals=()):
    method = job["method"]
    if method == "beam":
        if job.get("register"):
            if prefix or job.get("offset") or any(a[1] > b[1] for a, b in zip(targets, targets[1:])):
                raise ValueError("opening registration requires ordered observations from the first room")
            targets = register(lift, seed, targets)
            job = dict(job, end=targets[-1][1] + 1)
        path, stats = beam(lift, seed, len(prefix) + 1, job, targets)
        if job.get("register"):
            stats["ticks"] = [o[1] for o in targets]
        return prefix + path, stats
    if method == "pole":
        return flag(lift, initial, prefix, job, targets)
    if method == "landing":
        return refine(lift, seed, prefix, job, targets)
    if method == "polish":
        from .smb_polish import polish
        return polish(lift, initial, prefix, job, targets, signals)
    if method == "retime":
        return retime(lift, initial, prefix, job, targets, signals)
    if method == "pipe":
        return pipe(lift, initial, prefix, job)
    if method in ("warp", "upper"):
        solver = lower if method == "warp" else upper
        return solver(lift, seed, prefix, job, targets)
    if method == "short":
        return short(lift, seed, prefix, job)
    return clip(lift, seed, prefix, job)


def refine_motion(lift, initial, path, track, rooms, job, measurements, stats):
    """Compare jump sequences, long approaches and strokes with the same pose loss."""
    from .smb_jump_chain import refine as chains
    from .smb_sprint import refine as sprint
    from .smb_swim import refine as swim

    targets = motion_targets(job, measurements)
    settle = job.get("settle", 360)
    gain = 0.
    if job.get("poses"):
        path, attempts = chains(lift, initial, path, track, rooms, targets, settle)
        if attempts:
            stats["jump_chains"] = attempts
            gain += sum(s["before"]-s["after"] for s in attempts if "rejoined" in s)
        path, trials = sprint(lift, initial, path, track, rooms, targets, settle)
        if trials:
            stats["sprints"] = trials
            gain += sum(s["before"]-s["after"] for s in trials if "rejoined" in s)
    path, checks = swim(lift, initial, path, track[0], rooms, targets, settle)
    if checks:
        stats["swim"] = checks
        gain += sum(s["before"]["motion"]-s["after"]["motion"] for s in checks if "after" in s)
    stats["loss"] = round(stats["loss"]-gain, 4)
    validate(path)
    return path


class Route:
    """A replayable prefix. Only search methods can extend it."""

    def __init__(self, lift, delay):
        self.lift, self.delay = lift, delay
        self.initial, self.title = start_game(lift, delay)
        self.current = self.initial
        self.history = b""
        self.reports = []
        self.track = None

    def next(self, job, targets):
        """Attempt a stage. Keep the previous route available for retries."""
        from copy import copy
        result = copy(self)
        lift, method = self.lift, job["method"]
        through = job.get("through", len(self.history))
        if through > len(self.history):
            raise ValueError(f'{job["name"]} starts beyond the previous search')
        prefix = self.history[:through]
        if method == "track":
            if self.history or self.reports:
                raise ValueError("sparse tracking must start at power-on")
            from .smb_follow import Search
            result.delay, result.history, stats = Search(lift, job, targets).solve(self.delay)
            result.initial, result.title = start_game(lift, result.delay)
            result.track = job, targets
        elif method in ("phase", "start"):
            if method == "phase":
                result.delay, stats = phase(lift, prefix, job)
            else:
                from .smb_title import choose
                result.delay, stats = choose(lift, self.delay, prefix, job)
            result.initial, result.title = start_game(lift, result.delay)
            result.history = prefix
        else:
            seed = self.current if through == len(self.history) else advance(lift, self.initial, prefix)
            memoize = method not in ("beam", "polish") and not job.get("motion")
            cache = Memo(lift) if memoize else lift
            signals = self.track[0].get("signals", ()) if self.track else ()
            result.history, stats = stage(cache, self.initial, seed, prefix, job, targets, signals)
            if memoize:
                stats["cached_steps"] = cache.step.cache_info().hits
                cache.step.cache_clear()
        validate(result.history)
        if self.track and method in ("retime", "start", "polish"):
            from .smb_follow import recheck
            if method == "retime" and job.get("motion"):
                result.history = refine_motion(lift, result.initial, result.history, self.track,
                                               self.reports[0]["rooms"], job, targets, stats)
            stats["recheck"] = recheck(lift, result.initial, result.delay, result.history,
                                       self.track, self.reports[0])
        result.current = advance(lift, result.initial, result.history)
        report = dict(name=job["name"], method=method, through=through, boot=result.delay,
                      steps=len(result.history), end=details(result.current), **stats,
                      path_sha256=sha256(result.history).hexdigest())
        result.reports = self.reports + [report]
        return result

    def export(self):
        return dict(boot=self.delay, title_steps=len(self.title), steps=len(self.history),
                    pads=list(self.history), stages=self.reports)


def search(lift, plan, progress=None):
    """Search with explicit restarts from earlier *generated* prefixes only."""
    check(plan)
    cursor = Route(lift, plan["boot"])
    for job in plan["stages"]:
        targets = plan["observations"].get(job.get("observations"), [])
        cursor = cursor.next(job, targets)
        if progress:
            progress(cursor.reports[-1])
    return cursor.export()
