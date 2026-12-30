"""Locate small-player outlines in a second streaming pass over the source.

Apart from the frozen list of picture IDs this estimator sees no replay.
Measure against the cartridge's calibration poses, with a background built
from nearby source pictures registered by camera motion.
"""
from __future__ import annotations

from collections import defaultdict
import json
from math import isqrt
import tempfile

import numpy as np

from .capture import decode
from .smb_screen import Stream, rectify


def templates(poses):
    """Blur masks to tolerate ringing, softened edges and unequal X/Y scale."""
    masks = np.zeros((len(poses), 256), dtype=np.uint8)
    for mask, (_, *groups) in zip(masks, poses):
        for color, indices in enumerate(groups, 1):
            mask[indices] = color
    masks = masks.reshape(-1, 16, 16)
    atlas = np.unique(np.concatenate((masks, masks[:, :, ::-1])), axis=0)
    alpha = np.pad((atlas > 0).astype("f"), ((0, 0), (3, 3), (3, 3)))
    distance = np.subtract.outer(np.arange(22), np.arange(22))

    def blur(sigma):
        w = np.exp(-.5*(distance/sigma)**2)
        return (w/w.sum(axis=0, keepdims=True)).astype("f")

    ref = (blur(1.22) @ alpha @ blur(1.67)).reshape(len(atlas), 484)
    ref -= ref.mean(axis=1, keepdims=True)
    norm = np.linalg.norm(ref, axis=1, keepdims=True)
    if not len(ref) or not norm.all():
        raise ValueError("empty calibration silhouette")
    return ref/norm


def signal(images, backgrounds):
    """Combine a warm-colour response with change from the local background."""
    rgb = np.asarray(images, dtype="f")
    r, g, b = rgb.transpose(3, 0, 1, 2)
    delta = np.sqrt(np.mean(np.square(rgb-np.asarray(backgrounds, dtype="f")), axis=3))
    warm = (np.clip((.63*r+.37*g-b+21)/76, 0, 1)
            * np.clip((r-.70*g+10)/66, 0, 1) * np.clip((r+g)/110, 0, 1))
    change = np.clip((delta-4)/76, 0, 1)
    return warm*(.25+.75*change)+.52*change


def correlate(images, ref, radius=7):
    w = isqrt(ref.shape[1])
    start = (images.shape[1]-w)//2-radius
    area = slice(start, start+w+2*radius)
    scan = np.lib.stride_tricks.sliding_window_view(images[:, area, area], (w, w), axis=(1, 2))
    cube = scan.copy().reshape(len(images), -1, w*w)
    cube -= cube.mean(axis=2, keepdims=True)
    norm = np.sqrt(np.sum(cube*cube, axis=2, keepdims=True)+1e-3)
    return (cube @ ref.T/norm).reshape(len(images), 2*radius+1, 2*radius+1, -1)


def locate(field, coarse):
    """Pick a nearby peak and interpolate on the same template on both axes."""
    scores = field.max(axis=-1)
    n, d, _ = scores.shape
    r = d//2
    center = np.rint(coarse)
    x, y = (center-coarse).T
    axis = np.arange(-r, r+1)
    penalty = (x[:, None, None]+axis)**2+(y[:, None, None]+axis[:, None])**2
    v, u = np.divmod((scores-.0018*penalty).reshape(n, -1).argmax(axis=1), d)
    i = np.arange(n)
    pose = field[i, v, u].argmax(axis=1)
    peak = scores[i, v, u]

    def adjust(dy, dx):
        a = field[i, np.clip(v-dy, 0, d-1), np.clip(u-dx, 0, d-1), pose]
        b = field[i, np.clip(v+dy, 0, d-1), np.clip(u+dx, 0, d-1), pose]
        return np.clip(.5*(b-a)/np.maximum(.001, 2*peak-a-b), -.5, .5)

    return center+np.stack((u-r+adjust(0, 1), v-r+adjust(1, 0)), axis=1)


def blend(rooms, coarse, outlines):
    """Align the two source estimators to one another, never to the replay."""
    offset = np.zeros_like(outlines)
    offset[:, 0] = np.median(outlines[:, 0]-coarse[:, 0])
    for room in np.unique(rooms):
        take = rooms == room
        offset[take, 1] = np.median(outlines[take, 1]-coarse[take, 1])
    return coarse+(outlines-offset-coarse)*np.array([2/3, .4])


def crop(frame, x, y):
    left, right = x-12, x+28
    view = frame[y-12:y+28, max(0, left):min(256, right)]
    if left < 0 or right > 256:
        return np.pad(view, ((0, 0), (max(0, -left), max(0, right-256)), (0, 0)), mode="edge")
    return view.copy()  # Release the full frame.


def neighbours(points, index):
    p = points[index]
    x, y = round(p[2]), round(p[3])
    yield p[0], x, y
    for offset in (-6, 6, -12, 12, -18, 18):
        if 0 <= index+offset < len(points):
            q = points[index+offset]
            center = x+round(p[4]-q[4])
            if 0 <= center <= 240:
                yield q[0], center, y


class Patches:
    """Accumulate only the live neighbourhoods and one correlation batch."""

    def __init__(self, skip, scenes, pictures, poses):
        self.picture = skip
        self.ref = templates(poses)
        self.requests = defaultdict(list)
        self.info, self.raw, self.batch = {}, {}, []
        for room, scene in enumerate(scenes):
            points = scene["points"]
            for index, p in enumerate(points):
                if p[0] not in pictures:
                    continue
                if p[0] in self.info or not 7 < p[2] < 235 or not 31 <= p[3] < 200:
                    raise ValueError("duplicate or out-of-bounds outline target")
                self.info[p[0]] = room, p[2], p[3]
                wants = list(neighbours(points, index))
                slots = [None]*len(wants)
                for slot, (i, x, y) in enumerate(wants):
                    self.requests[i].append((p[0], slots, slot, x, y))
        if set(self.info) != set(pictures):
            raise ValueError("missing source positions")

    def write(self, rgb):
        frame = np.frombuffer(rgb, dtype=np.uint8).reshape(240, 256, 3)
        for key, slots, slot, x, y in self.requests.pop(self.picture, ()):
            slots[slot] = crop(frame, x, y)
            if any(a is None for a in slots):
                continue
            bg = np.median(slots[1:], axis=0).astype("u1") if len(slots) > 1 else slots[0]
            self.batch.append((key, slots[0], bg))
            if len(self.batch) == 64:
                self.flush()
        self.picture += 1

    def flush(self):
        if self.batch:
            ids, images, backgrounds = zip(*self.batch)
            field = correlate(signal(images, backgrounds), self.ref)
            coarse = np.array([self.info[i][1:] for i in ids])
            self.raw.update(zip(ids, locate(field, coarse)))
            self.batch.clear()

    def result(self):
        self.flush()
        if self.requests or set(self.raw) != set(self.info):
            raise ValueError("incomplete outline capture")
        ids = sorted(self.info)
        if not ids:
            return []
        info = np.array([self.info[i] for i in ids])
        values = blend(info[:, 0], info[:, 1:], np.array([self.raw[i] for i in ids]))
        return [[i, round(float(x), 4), round(float(y), 4)] for i, (x, y) in zip(ids, values)]


def resample(opts, folder, digest, consumer):
    sink = Stream(consumer)
    if opts.locate_screen:
        crt = json.loads((folder / "camera.json").read_bytes())["crt"]
        with tempfile.TemporaryDirectory() as temp:
            rectify(sink, opts, crt, temp)
    else:
        decode(sink, opts)
    if sink.signature.hexdigest() != digest:
        raise ValueError("recording or timestamps changed during measurement")


def measure(opts, folder, digest, scenes, pictures, poses):
    patches = Patches(opts.skip, scenes, pictures, poses)
    resample(opts, folder, digest, patches)
    return patches.result()
