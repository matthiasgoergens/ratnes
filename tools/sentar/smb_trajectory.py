"""Track foreground candidates across gaps on a regular two-update clock."""
from __future__ import annotations

from collections import Counter


def proposals(points, index, movers, bright, water):
    p = points[index]
    a, b = points[max(index-4, 0)], points[min(index+4, len(points)-1)]
    speed = (b[4]-a[4])/max(1, b[0]-a[0])
    for x, y, strength in movers[p[0]]:
        if not 8 < x < 226 or y <= 10 or (bright and not water and strength < 224):
            continue
        dx = abs(x-112)
        if bright and ((speed > 2 and dx > 32) or (speed > .3 and dx > 52)):
            continue
        # During a sprint the camera normally keeps the player near X=112.
        center = min(1, speed/2)*max(-3., 1.3-.35*max(0, dx-3))
        score = min(strength/(335 if water else 580), 1.28)*3.3-2.27+center
        if speed > 0 and dx < 5:
            score += .5
        if abs(x-p[2]) <= 3 and abs(y-p[3]) <= 4 and p[8] > 760:
            score += .42
        if not water and x > 205:
            score -= .65
        if not bright and p[8] > 850 and abs(x-p[2]) > 5:
            score -= 1.3
        if water and not speed and x > 205:
            score -= 1.05
        yield x, y, strength, score-.46*(y < 32)


def transition(dt, scroll, dx, dy):
    """Gaps can preserve a motion path. Teleports must start another path."""
    if abs(dx) > 5.4*dt+3 or abs(dy) > 10.4*dt+4:
        return None
    loss = .86*(dt-1)+.36*max(0, abs(dx)-5*dt-1)+.42*max(0, abs(dy)-10*dt)
    if scroll >= 4*dt:
        loss += .14*abs(dx-5*dt)
    elif scroll <= dt and abs(dx) < 1 and abs(dy) < 1:
        loss += .18
    return loss


def path(points, layers, stride=None):
    """Dynamic programming over sparse positions. A gap can extend ten pictures."""
    best, states = (0., -1, -1), []
    for i, options in enumerate(layers):
        layer = []
        for x, y, _, reward in options:
            base = best[0]-(4. if stride is None else 9.), best[1], best[2]
            for j in range(i-1, max(i-11, -1), -1):
                scroll = points[i][4]-points[j][4]
                for k, (prior, past, label) in enumerate(states[j]):
                    u, v = layers[j][k][:2]
                    dx, dy = x-u+scroll, y-v
                    if stride is None:
                        loss = transition(i-j, scroll, dx, dy)
                    else:
                        slope = None
                        if past >= 0 and j-past <= 6:
                            slope = (v-layers[past][label][1])/(j-past)
                        loss = swimming(i-j, stride, dx, dy, slope)
                    if loss is not None and prior-loss > base[0]:
                        base = prior-loss, j, k
            layer.append((base[0]+reward, base[1], base[2]))
        states.append(layer)
        best = max([best]+[(a[0], i, k) for k, a in enumerate(layer)])
    _, i, k = best
    selected = {}
    while i >= 0:
        selected[i] = layers[i][k][:3]
        _, i, k = states[i][k]
    return selected


def swimming(dt, stride, dx, dy, slope):
    """Disambiguate fire bars by the continuity of the swimmer's rise and fall."""
    if abs(dx-stride*dt) > 3.4*dt+3 or abs(dy) > 6*dt+3:
        return None
    loss = .85*(dt-1)+.4*max(0, abs(dx-dt*stride)-1.2)+.24*max(0, abs(dy)-3.5*dt)
    if slope is not None:
        loss += .32*max(0, abs(slope-dy/dt)-1.8)
    return loss


def swim_track(points, movers):
    widths = Counter(b[4]-a[4] for a, b in zip(points, points[1:]) if b[4] > a[4])
    if not widths:
        return 0
    layers = []
    for p in points:
        candidates = []
        for x, y, signal in movers[p[0]]:
            value = min(2.7, signal*.008)-1.04
            if p[8] > 700 and abs(p[2]-x) < 3 and abs(p[3]-y) < 4:
                value += .35
            if y < 32 or y > 202 or x < 7:
                value -= 2
            candidates.append((x, y, signal, value))
        layers.append(candidates)
    selected = path(points, layers, widths.most_common(1)[0][0])
    changes = 0
    for i, (x, y, signal) in selected.items():
        p = points[i]
        if p[8] >= 0 and abs(p[2]-x) <= 5 and abs(p[3]-y) <= 5:
            continue
        if sum(j in selected for j in range(i-5, i+6)) >= 6:
            p[2], p[3] = round(x-.42, 2), round(y-.7, 2)
            p[8], p[9] = min(1120, 500+int(signal*1.23)), 0
            changes += 1
    return changes


def combine(scene, movers):
    points = scene["points"]
    bright = scene["sky"] > 400
    water = bright and scene["level"] == 84
    layers = [list(proposals(points, i, movers, bright, water)) for i in range(len(points))]
    selected = path(points, layers)
    if not selected:
        return 0
    for i, p in enumerate(points):
        if i not in selected:
            if bright or p[3] > 198 or p[8] < 790:
                p[8] = -1
            continue
        x, y, strength = selected[i]
        if not bright and p[8] >= 810 and abs(p[2]-x) <= 4 and abs(p[3]-y) <= 5:
            p[3] = round(.65*p[3]+.35*(y-.4), 2)
            continue
        if abs(x-p[2]) >= 4 or abs(y-p[3]) >= 5:
            p[9] = 0
        # Empirical offsets from the warm foreground centroid to the sprite.
        x -= .42
        y -= .7 if water else 1.64 if bright else .4
        if abs(x-112) < 1.6 and p[4] > points[max(0, i-2)][4]:
            x = 112
        p[2:4] = [round(x, 2), round(y, 2)]
        p[8] = min(1150, 500+int(strength*(1.23 if water else .75)))
    return len(selected)


def repair_scroll(scene, rows, first):
    """An eight-pixel stride in a single normal pair needs both strip checks."""
    points = scene["points"]
    changes = []
    extra = 0
    for a, b in zip(points, points[1:]):
        if b[0] == a[0]+1 and b[4]-extra-a[4] == 8 and abs(b[1]-a[1]-2) < .17:
            row = rows[b[0]-first]
            if all(v[2] == min(v) and v[2]*1.25 < v[10] for v in (row["bottom"], row["main"])):
                changes.append(b[0])
                extra += 8
        b[4] -= extra
    return changes


def track(scenes, rows, movers):
    counts, fixed, swim = [], [], 0
    for scene in scenes:
        counts.append(combine(scene, movers))
        fixed.extend(repair_scroll(scene, rows, rows[0]["i"]))
        if scene["sky"] > 400 and scene["level"] == 84:
            swim += swim_track(scene["points"], movers)
    return dict(foreground=counts, floor_corrections=fixed, swim_corrections=swim)
