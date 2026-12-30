"""Convert sparse SMB observations to one replayable search problem.

The two-warp room order comes from smb_auto. All picture numbers, timer
anchors, scores, sound peaks and projectile sightings come from the survey.
There is no per-room schedule of button presses or rewind points.
"""
from __future__ import annotations

from .smb_cadence import Clock, detect
from .smb_launchers import weak_tracks
from .smb_tempo import anchor, convert


def eligible(scenes):
    return bool(scenes and detect(scenes))


def sound(clock, seconds, first, last):
    """Interpolate audio on the continuous clock, not a dropped-video staircase.

    At a long stride the fitted continuous phase crosses the midpoint of
    the two possible video phases. Without a periodic correction use the
    measured picture rate alone. Times are expressed in nominal NTSC ticks.
    """
    picture = (seconds-first[1]) * (last[0]-first[0]) / (last[1]-first[1])
    t = picture*clock.stride + clock.offset
    jumps = clock.breaks
    if len(jumps) >= 2:
        period = (jumps[-1]-jumps[0])/(len(jumps)-1)
        t += clock.extra*(.5+(picture+clock.first-jumps[0])/period)
    # The takeoff estimator projects back to the last stationary state.
    return t+1


def goal(scene, rows, next_level):
    """Select a terminal event from the measured HUD and the next scene."""
    from .smb_auto import scene_end
    level = scene["level"]
    counts = scene["events"]
    if any(not counts[key] for key in ("coins", "score", "timer")):
        raise ValueError(f"missing HUD values in {level}, pictures {scene['span']}")
    kind = "castle" if level == 84 else "score"
    swimming = kind == "castle" and scene["sky"] > 400
    room = dict(level=level, size=len(rows), mode="swim" if swimming else kind,
                first=anchor(scene), goal="pipe", end=rows[-1][1]+5,
                coins=counts["coins"][-1][1], score=counts["score"][-1][1],
                timer=counts["timer"][-1][1])
    if not room["timer"]:
        award = scene_end(rows)
        room.update(goal="flag", end=award[1]+8, score=award[6], timer=award[7])
    elif level == 84 and next_level is None:
        room.update(goal="axe")
    elif next_level and next_level//10 != level//10:
        room.update(world=next_level//10)
    elif level == 42 and scene["sky"] <= 400:
        room.update(destination=47)  # Upper area in this ROM
    return room


def prepare(planner, scenes):
    """Materialize only observations and goals. Recompute every branch on --plan."""
    cursor = planner.cursor
    clock = Clock(cursor.lift, cursor.initial, scenes)
    first, last = scenes[0]["points"][0], scenes[-1]["points"][-1]
    groups = [(n, s) for n, s in enumerate(scenes) if s["events"]["timer"]]
    if [i for i, _ in groups] != [i for i in range(len(scenes)) if i not in (3, 6)]:
        raise ValueError("missing timer or unexpected automatic walk in sparse route")
    rooms, targets, signals, marks = [], [], [], []
    for k, (n, scene) in enumerate(groups):
        # One extra display row per scene change is the two-warp lag prior.
        # A full power-on replay separately measures actual handler boundaries.
        ticks = [clock.row(p[0])-n for p in scene["points"]]
        rows = convert(scene, ticks, 0)
        following = groups[k+1][1] if k+1 < len(groups) else None
        room = goal(scene, rows, following["level"] if following else None)
        if room["level"] == 84 and following and following["sky"] > 400:
            room.update(destination=2)  # Underwater room
        if room["level"] == 82:
            marks = weak_tracks(scene.get("shots", ()), rows)
        if room["mode"] != "swim":
            signals.extend([round(sound(clock, t, first, last)-n, 3), strength]
                           for t, strength in scene.get("cues", []))
        elif scene.get("strokes"):
            room["strokes"] = [[round(sound(clock, t, first, last)-n, 3), strength]
                               for t, strength in scene["strokes"]]
        targets.extend(rows)
        rooms.append(room)
    delays = pipe_delays(clock, groups, rooms, first, last)
    extra = {"pipe_delays": delays} if delays else {}
    if clock.stride == 2:
        extra["paired"] = True
    planner.add("track", "Sparse motion", targets, width=64, rooms=rooms,
                marks=marks, signals=signals, **extra)
    # Save all delays that passed the two-flight screen, including the
    # losers. Replay regenerates the menu choices from reset, validates the
    # screen and scores every mark. No controller sequence enters the plan.
    if clock.stride == 2 and marks:
        report = planner.cursor.reports[-1]
        early = report.get("phase", {}).get("early", {})
        # A second entrance has a different provisional path. Don't apply
        # the winner's shortlist to earlier failed prefixes on replay.
        if "delay_limit" in early and single_probe(rooms, report):
            candidates = sorted(t["boot"]["delay"] for t in early["trials"])
            planner.plan["stages"][-1]["menu_delays"] = candidates
    # Preserve absolute positions for subsequent alignment/retiming. The
    # solver always re-bases each slice against the actual room entrance.
    offset = 0
    for room, stats in zip(rooms, planner.cursor.reports[-1]["rooms"]):
        for p in targets[offset:offset+room["size"]]:
            p[4] += stats["base"]
        offset += room["size"]


def single_probe(rooms, report):
    return sum(v for r, v in zip(rooms, report["visits"]) if r["level"] == 82) == 1


def pipe_delays(clock, groups, rooms, first, last):
    """Convert a relative recording delay to the same clock as both room exits."""
    which = {n: k for k, (n, _) in enumerate(groups) if rooms[k]["goal"] == "pipe"}
    offset = sound(clock, 0., first, last)
    result = []
    for i, scene in groups:
        for j, length, strength in scene.get("pipe_delays", []):
            if i in which and j in which:
                dt = sound(clock, length, first, last)-offset-(j-i)
                result.append([which[i], which[j], round(dt, 4), strength])
    return result


def check_delays(delays, rooms):
    from .smb_route import integer, numbers
    if not isinstance(delays, list) or not 1 <= len(delays) <= 120:
        raise ValueError("invalid pipe sound intervals")
    seen = set()
    for item in delays:
        if not numbers(item, 4):
            raise ValueError("invalid pipe sound measurement")
        i, j, dt, strength = item
        if (not integer(i, 0, len(rooms)-1) or not integer(j, i+1, len(rooms)-1)
                or rooms[i]["goal"] != "pipe" or rooms[j]["goal"] != "pipe"
                or (i, j) in seen or not 0 < dt < rooms[j]["end"] or not .33 <= strength <= 1):
            raise ValueError("invalid or duplicate pipe sound interval")
        seen.add((i, j))


def check_room(room):
    from .smb_route import integer
    required = {"level", "size", "mode", "first", "goal", "end", "coins", "score", "timer"}
    if set(room) - required - {"world", "destination", "strokes"} or not required.issubset(room):
        raise ValueError("missing or unknown sparse room fields")
    if room["mode"] not in ("swim", "castle", "score") or room["goal"] not in ("pipe", "flag", "axe"):
        raise ValueError("invalid sparse room goal or movement")
    for key, low, high in (("level", 11, 84), ("size", 2, 10000), ("end", 1, 100000),
                           ("coins", 0, 99), ("score", 0, 999999), ("timer", 0, 999),
                           ("world", 1, 8), ("destination", 0, 255)):
        if key in room and not integer(room[key], low, high):
            raise ValueError(f"invalid sparse room {key}")
    if not integer(room["first"], 0, room["size"]-1):
        raise ValueError("invalid timer anchor")


def check_track(job, rows):
    from .smb_route import integer, numbers
    rooms = job["rooms"]
    if "menu_delays" in job:
        from .smb_menu import WAIT
        waits = job["menu_delays"]
        if (not job.get("paired") or not job["marks"] or not isinstance(waits, list) or not waits
                or not all(integer(x, 26, WAIT) for x in waits) or sorted(set(waits)) != waits):
            raise ValueError("invalid paired menu proposals")
    if "paired" in job and job["paired"] is not True:
        raise ValueError("invalid two-row tracking request")
    if ("through" in job or not integer(job["width"], 1, 256) or not isinstance(rooms, list)
            or not 1 <= len(rooms) <= 32):
        raise ValueError("invalid sparse search parameters")
    if any(b[0] <= a[0] or b[1] <= a[1] for a, b in zip(rows, rows[1:])):
        raise ValueError("sparse measurements must be strictly ordered")
    i, last = 0, 0
    for room in rooms:
        check_room(room)
        end = room["end"]
        stop = i+room["size"]
        if (stop > len(rows) or not 1 <= end-last <= 12000
                or not rows[i+room["first"]][1] < end <= rows[stop-1][1]+12):
            raise ValueError("invalid sparse room extent")
        if "strokes" in room:
            cues = room["strokes"]
            if (room["mode"] != "swim" or not isinstance(cues, list) or not 1 <= len(cues) <= 200
                    or not all(numbers(c, 2) and rows[i][1]-5 <= c[0] <= end and 0 < c[1] <= 1
                               for c in cues)
                    or any(b[0]-a[0] < 2 for a, b in zip(cues, cues[1:]))):
                raise ValueError("invalid swim sounds")
        i, last = stop, end
    if i != len(rows):
        raise ValueError("unassigned pictures in sparse route")
    if "pipe_delays" in job:
        check_delays(job["pipe_delays"], rooms)
    for key, count in (("marks", 4), ("signals", 2)):
        events = job[key]
        if (not isinstance(events, list) or len(events) > len(rows)
                or not all(numbers(v, count) and rows[0][1]-5 <= v[0] <= rows[-1][1]+5 for v in events)
                or any(a[0] > b[0] for a, b in zip(events, events[1:]))):
            raise ValueError(f"invalid sparse {key}")
    if job["marks"] and (len(job["marks"]) < 4 or not any(r["level"] == 82 for r in rooms)):
        raise ValueError("projectile calibration needs an 8-2 track")
    if any(not integer(v[0], 1, last) or v[1] not in (-24, 24)
           or not integer(v[2], 0, 239) or not integer(v[3], 0, 65535) for v in job["marks"]):
        raise ValueError("invalid sparse projectile")
    if any(not 0 < v[1] <= 1000 for v in job["signals"]):
        raise ValueError("invalid sparse sound strength")
