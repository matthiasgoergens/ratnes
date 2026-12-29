"""Freeze source pictures and their display rows before refining SMB inputs."""
from __future__ import annotations

from bisect import bisect_right
import csv
from hashlib import sha256
import json

from .smb_audit import pose
from .smb_beam import sprite
from .smb_polish import TOLERANCE, distance
from .smb_trace import decode


def timing(packet):
    data = [packet["t0"], packet["rows"], packet["complete"]]
    return sha256(json.dumps(data, separators=(",", ":")).encode("ascii")).hexdigest()


def samples(scenes, grid, packet, ram):
    """Use the prepared sprite at row j-1. A partial update is no new pose."""
    complete = packet["complete"]
    observations, pictures, anchors = [], set(), set()
    for scene in scenes:
        shots = {mark[0] for mark in scene.get("shots", ())}
        for p in scene["points"]:
            j = grid.get(p[0])
            if not j or j >= packet["rows"]:
                continue
            at = bisect_right(complete, j-1)-1
            t = at+packet["t0"]
            if t < 1:
                continue
            observations.append([p[0], t, *p[2:]])
            if p[0] in shots:
                anchors.add(t)
            if complete[at] == j-1 and pose(p, ram[(j-1)*2048:j*2048]) is not None:
                pictures.add(p[0])
    return observations, pictures, sorted(anchors)


def prepare(opts, folder, metadata, scenes, grid, packet, poses):
    from .smb_effects import measure as sounds
    from .smb_outline import measure as outlines

    ram = decode(packet["trace"]["ram"])
    if len(ram) != packet["rows"]*2048:
        raise ValueError("missing baseline RAM for position refinement")
    points, pictures, anchors = samples(scenes, grid, packet, ram)
    if not pictures:
        raise ValueError("no strong player positions on completed updates")
    estimates = outlines(opts, folder, metadata["capture_sha256"], scenes, pictures, poses)
    shifts, evidence = sounds(opts, metadata["first_picture_time"], packet, ram, scenes, grid)
    name = "Fixed-picture refinement"
    job = dict(name=name, method="polish", observations=name, width=832, effects=shifts,
               outlines=estimates, projectiles=anchors, timing=timing(packet))
    return job, points, evidence


def compare(folder, job, observations, packet, refined, stats):
    """Recount all four combinations using the two independently replayed traces."""
    if timing(packet) != job["timing"] or timing(refined) != job["timing"]:
        raise ValueError("position refinement changed the display clock")
    raw = [decode(r["trace"]["ram"]) for r in (packet, refined)]
    pairs = {i: (x, y) for i, x, y in job["outlines"]}
    counts = [[0, 0], [0, 0]]
    misses = []
    with (folder / "positions.csv").open("w", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(("picture", "row", "tick", "original_x", "original_y", "blended_x",
                      "blended_y", "before_x", "before_y", "after_x", "after_y",
                      "original_before", "original_after", "blended_before", "blended_after"))
        for i, t, x, y, *_ in observations:
            if i not in pairs:
                continue
            j = packet["complete"][t-packet["t0"]]
            states = [r[j*2048:(j+1)*2048] for r in raw]
            errors = []
            for k, estimate in enumerate(((x, y), pairs[i])):
                distances = [distance(c, estimate) for c in states]
                if distances[0] <= TOLERANCE < distances[1]:
                    raise ValueError("position refinement lost a passing picture")
                for s, d in enumerate(distances):
                    counts[k][s] += int(d <= TOLERANCE)
                    errors.append(round(d, 4))
            if distances[1] > TOLERANCE:
                misses.append(i)
            out.writerow((i, j+1, t, x, y, *pairs[i], *sprite(states[0]), *sprite(states[1]), *errors))
    if counts != [stats["original"], stats["blended"]] or len(pairs) != stats["compared"]:
        raise ValueError("replay and lift disagree on position counts")
    return dict(compared=len(pairs), original=counts[0], blended=counts[1],
                tolerance=TOLERANCE, remaining=misses, changed=stats["changed"])
