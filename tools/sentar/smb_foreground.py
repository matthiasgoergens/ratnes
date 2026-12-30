"""Additional measurements for SMB recorded at two display rows per picture.

Detect warm-coloured foreground moving independently of the background.
Register neighbours using the source floor track. Never consult a replay.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from .smb_outline import resample


def shifted(image, dx):
    """Register on scenery, leaving a narrow border out of the comparison."""
    left, right = max(2, dx), min(255, 256+dx)
    result = np.zeros_like(image)
    if right > left:
        result[:, left-dx:right-dx] = image[:, left:right]
    return result


def response(rgb):
    r, g, b = np.frombuffer(rgb, dtype="u1").reshape(240, 256, 3)[:220].transpose(2, 0, 1).astype("d")
    return np.clip(2*(r-g)+.78*(g-b)+.12*r-17, 0, 255).astype("i2")


def detect(current, earlier, later, far):
    delta = np.maximum(0, current-.44*earlier-.44*later-.24*far)
    weight = np.minimum(146, .84*delta+.08*np.minimum(current, 130))
    weight[current <= 10] = 0
    sums = np.pad(np.cumsum(weight, axis=1).cumsum(axis=0, dtype="f"), ((1, 0), (1, 0)))

    def box(dx, dy, w, h):
        col, row = 6+dx, 9+dy
        a, b = slice(col, col+228), slice(col+w, col+w+228)
        c, d = slice(row, row+192), slice(row+h, row+h+192)
        return sums[c, a]-sums[c, b]-sums[d, a]+sums[d, b]

    core, mid, wide = box(3, 2, 10, 12), box(1, 1, 14, 14), box(-2, -2, 20, 20)
    scores = (core*.46+.54*mid-.55*(wide-mid))/13
    y, x = np.nonzero((core >= 1400) & (scores > 180))
    strength = np.floor(scores[y, x]+.5).astype(int)
    candidates = []
    for i in np.argsort(-strength, kind="stable"):
        u, v = int(x[i])+6, int(y[i])+9
        if not any(abs(u-a) <= 6 and abs(v-b) <= 7 for a, b, _ in candidates):
            candidates.append((u, v, int(strength[i])))
            if len(candidates) == 7:
                break
    return candidates


class Motion:
    """Only retain the source pictures needed for the next few observations."""

    def __init__(self, skip, scenes):
        self.picture = skip
        self.requests, self.movers = defaultdict(list), {}
        for scene in scenes:
            points = scene["points"]
            for i, p in enumerate(points):
                if len(points) < 22:
                    self.movers[p[0]] = []
                    continue
                times = (i, i-5 if i >= 5 else i+8, i+5 if i+5 < len(points) else i-8,
                         i-11 if i >= 11 else i+11)
                slots = [None]*len(times)
                for j, index in enumerate(times):
                    row = points[index]
                    self.requests[row[0]].append((p[0], slots, j, p[4]-row[4]))

    def write(self, rgb):
        requests = self.requests.pop(self.picture, ())
        self.picture += 1
        if not requests:
            return
        pixels = response(rgb)
        for target, slots, i, shift in requests:
            slots[i] = shifted(pixels, shift) if i else pixels
            if all(x is not None for x in slots):
                self.movers[target] = detect(*slots)


def measure(opts, folder, digest, scenes):
    motion = Motion(opts.skip, scenes)
    resample(opts, folder, digest, motion)
    if motion.requests:
        raise ValueError("incomplete moving foreground capture")
    return motion.movers
