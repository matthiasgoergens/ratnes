"""Vote on one-update timing changes from recurring sounds in one upload.

The candidate replay groups similar events and predicts rough time windows.
All waveforms come from this recording. No reference soundtrack or external
run is involved. Votes propose trials, never unconditional input changes.
"""
from __future__ import annotations

from collections import defaultdict
from statistics import median
from subprocess import CalledProcessError

import numpy as np

from tools.video.presets import region_fps
from .smb_beam import coins
from .smb_search import A, jump
from .smb_strokes import HZ, pcm16

# Offsets and window lengths in samples at 8 kHz.
WINDOWS = ((-100, 840), (0, 920), (90, 1040), (210, 800), (355, 910))
LIMIT = 192


def events(packet, ram):
    """Use completed game updates for events and display rows for elapsed time."""
    found = {"jump": [], "stroke": [], "coin": []}
    first = -packet["t0"]
    at = packet["complete"][first]
    prev = ram[2048*at:2048*(at+1)]
    for t, row in enumerate(packet["complete"][first+1:], 1):
        c = ram[2048*row:2048*(row+1)]
        pad = packet["keys"][row]
        if c[14] == 8 and c[0x770] == 1:
            if pad & A and not packet["keys"][at] & A:
                if c[0xff] == 4:
                    found["stroke"].append((t, row))
                elif jump(prev, c, pad):
                    found["jump"].append((t, row))
            if coins(c) > coins(prev):
                found["coin"].append((t, row))
        prev, at = c, row
    return found


def pairs(pcm, centers, offset, width, radius=400):
    """Normalized cross-correlation in both directions, rejecting periodic peaks."""
    size = width+2*radius
    idx = centers[:, None]+np.arange(offset-radius, offset+width+radius)
    chips = pcm[idx]
    energy = np.cumsum(np.pad(chips*chips, ((0, 0), (1, 0))), axis=1)
    norm = np.sqrt(np.maximum(energy[:, width:]-energy[:, :-width], 1))
    nfft = 1 << (size-1).bit_length()
    spectra = np.fft.rfft(chips, n=nfft)
    probes = np.fft.rfft(chips[:, radius:radius+width], n=nfft)
    shifts = np.zeros((len(centers), len(centers)), dtype=int)
    keep = np.zeros_like(shifts, dtype=bool)
    axis = np.arange(2*radius+1)
    for i, probe in enumerate(probes):
        dots = np.fft.irfft(spectra*probe.conj(), n=nfft)[:, :len(axis)]
        scores = dots/(norm*norm[i, radius])
        best, peak = scores.argmax(axis=1), scores.max(axis=1)
        far = np.where(abs(axis-best[:, None]) > 49, scores, -2.).max(axis=1)
        shifts[i] = best-radius
        keep[i] = (peak > .32) & (peak-far > .041) & (abs(best-radius) < radius)
    for a, b in zip(*np.where(np.triu(keep & keep.T, 1))):
        if centers[b]-centers[a] >= 2400 and abs(shifts[a, b]+shifts[b, a]) <= 14:
            yield int(a), int(b), float(shifts[a, b]-shifts[b, a])*.5


def links(pcm, positions, step):
    """Require a consistent residual on at least two different windows."""
    centers = np.rint(positions).astype(int)
    offsets = defaultdict(list)
    for offset, width in WINDOWS:
        for a, b, shift in pairs(pcm, centers, offset, width):
            delta = centers[b]-centers[a]+shift-(positions[b]-positions[a])
            offsets[a, b].append(float(delta/step))
    for (a, b), samples in offsets.items():
        center = median(samples)
        aligned = [v for v in samples if abs(v-center) < .155]
        if len(aligned) >= 2 and 2*len(aligned) > len(samples):
            yield a, b, median(aligned)


def residuals(pcm, positions, step):
    """Fit a small common audio drift only with many well-separated pairs."""
    votes = list(links(pcm, positions, step))
    slopes = [dt*step/(positions[b]-positions[a]) for a, b, dt in votes
              if positions[b]-positions[a] >= 30*HZ]
    if len(slopes) >= 32:
        drift = float(median(slopes))
        if .00001 <= abs(drift) <= .0005:
            adjusted = positions+drift*(positions-positions[0])
            votes = links(pcm, adjusted, step*(1+drift))
    neighbours = defaultdict(list)
    for a, b, offset in votes:
        neighbours[a].append(-offset)
        neighbours[b].append(offset)
    return neighbours


def vote(values):
    if len(values) < 3:
        return None
    change = round(median(values))
    agree = sum(abs(v-change) < .26 for v in values)
    if abs(change) <= 1 and agree >= 3 and 2*agree > len(values):
        return change
    return None


def measure(opts, origin, packet, ram, scenes, grid):
    """Use the fixed picture clock. Missing audio simply disables these trials."""
    if opts.raw or origin is None or opts.fps is not None:
        return [], {"reason": "no source audio clock"}
    # The axe or an early split can end the replay between captured pictures.
    # Use the measured overlap. Never clamp an unmatched picture onto a row.
    covered = [p for scene in scenes for p in scene["points"] if p[0] in grid]
    if len(covered) < 2 or grid[covered[-1][0]] <= grid[covered[0][0]]:
        return [], {"reason": "incomplete time span"}
    a, b = covered[0], covered[-1]
    fps = float(region_fps("ntsc"))
    seconds = (b[1]-a[1])/fps
    step = HZ*seconds/(grid[b[0]]-grid[a[0]])
    if not 0 < seconds <= 1800 or not HZ/75 <= step <= HZ/45:
        return [], {"reason": "unsupported audio span or rate"}
    begin = origin+a[1]/fps
    start = max(0., begin-4)
    try:
        raw = pcm16(opts.video, start, seconds+begin-start+1.)
    except CalledProcessError:
        return [], {"reason": "audio unavailable"}
    pcm = np.diff(np.frombuffer(raw, "<i2").astype("f8"))
    first = (begin-start)*HZ
    shifts, report = [], {}
    for name, group in events(packet, ram).items():
        times = [(t, first+(row-grid[a[0]])*step) for t, row in group
                 if grid[a[0]] <= row <= grid[b[0]]]
        times = [(t, x) for t, x in times if 501 <= x < len(pcm)-1700]
        counted = 0
        for i in range(0, len(times), LIMIT):
            batch = times[i:i+LIMIT]
            if len(batch) < 4:
                continue
            data = residuals(pcm, np.array([x for _, x in batch]), step)
            for j, (t, _) in enumerate(batch):
                change = vote(data[j])
                counted += int(change is not None)
                if change:
                    shifts.append([t, name, change])
        report[name] = dict(events=len(group), supported=counted)
    return sorted(shifts), report
