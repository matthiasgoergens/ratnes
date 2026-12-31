"""Local lower bound between boss initialization and the ending mode write."""

from tools.kit import sets
from tools.kit.lift import ANY, BYTE, require, single

from .block import (END, HEAD, HP, MASK, MODE, RET, STATE, STEPS, TIME, X, Y, Block,
                    expect, paths, phases, rom)

DISPATCH = 0xaa53
HANDLERS = (0xaa7b, 0xaae5, 0xab27, 0xaba7, 0xabee, 0xabf7,
            0xac5c, 0xac6a, *([0xac82] * 6), 0xac9a, 0xaca8)
SEGMENTS = tuple(range(X, END))
# Times and velocity limits below are checked against each block. These
# are game variables, independent of the NTSC cycle-to-frame reduction.
PERIOD = 32
MAX_OUT = 24
COUNTERS = tuple(range(STEPS, END, 5))


def initialized(t):
    # The duplicate STA at $DB69 really is a second write to $06D3.
    # Allow arbitrary $06D4, even a third head starting one hit from death.
    expect(t.ram[STATE:TIME + 1] == [BYTE[i] for i in (128, 0, 0, 0, 0)] +
           [ANY, BYTE[PERIOD]], t, "unexpected boss initialization")


def dispatch(p):
    for n, pc in enumerate(HANDLERS):
        for t in paths(Block(p, 0xa027, n), (0xa95d, DISPATCH), (STATE,)):
            expect(t.pc == (0xa95d if 2 <= n <= 5 else DISPATCH), t, "hit window")
            expect(t.ram[STATE] & ~phases(n) == 0, t, "pending flash changed phase")
        for t in paths(Block(p, DISPATCH, n), HANDLERS):
            expect(t.pc == pc, t, "wrong handler")


def collision(p):
    """Cut the two loops at their headers. Even all hits are allowed."""
    # Let any value survive in scratch byte $44. Repeating the contact
    # loop costs nothing here and cannot write the protected state.
    for pc, stops in ((0xa95d, (0xa975, 0xa9a6)), (0xa975, (0xa9a2, DISPATCH)),
                      (0xa9a2, (0xa975, 0xa9a6))):
        require(list(paths(Block(p, pc), stops)), "no contact exit")
    for i in range(9):
        s = Block(p, 0xa9ba)
        s.y = BYTE[i]
        for t in paths(s, (0xa9f4, 0xaa29)):
            if t.pc == 0xaa29:
                for u in paths(t, (0xa9ba, DISPATCH)):
                    expect(u.pc == DISPATCH or (i < 8 and u.y == BYTE[i + 1]), u, "shot progress")


def strike(p):
    """At most one hit per call. No other head or bit can receive it."""
    order = []
    for h in range(8):
        index = rom(p, 0xacb3 + h)
        require(index < 3, "invalid head index")
        order.append(index)
        for mask in range(7):
            s = Block(p, 0xa9a6)
            s.ram[HEAD], s.ram[MASK] = BYTE[h], BYTE[mask]
            for t in paths(s, (0xa9ba, DISPATCH)):
                live = not mask & (1 << index)
                expect(t.pc == (0xa9ba if live else DISPATCH), t, "wrong collision target")
                expect(not live or t.y == BYTE[0], t, "shot counter")
            for damage in (range(9), range(9, 255), [255]):
                score(p, h, index, mask, damage)
    for n in range(2, 6):
        for t in paths(Block(p, 0xaa39, n), (DISPATCH,), (STATE,)):
            expect(t.ram[STATE] & ~phases(n) == 0, t, "ordinary hit changed phase")
    for t in paths(Block(p, 0xaa19), writes=(STATE, TIME)):
        expect(t.ram[STATE] == BYTE[0x86] and t.ram[TIME] == BYTE[PERIOD], t, "last hit")
    return order


def score(p, h, index, mask, damage):
    s = Block(p, 0xa9f4)
    s.ram[HEAD], s.ram[MASK] = BYTE[h], BYTE[mask]
    a = HP + index
    s.ram[a] = sets.setof(damage)
    after = sets.setof((i + 1) & 255 for i in damage)
    bits = mask | (1 << index) if sets.low(after) >= 10 else mask
    for t in paths(s, (0xaa19, 0xaa39), (a, MASK)):
        expect(t.ram[MASK] == BYTE[bits] and t.ram[a] == after, t, "damage or head mask")
        expect(t.pc == (0xaa19 if bits == 7 else 0xaa39), t, "last hit condition")
        expect([(w.at, w.cell) for w in t.wrote if w.cell == a] == [(0xa9fb, a)], t,
               "wrong number of hits")


def countdown(p, phase, head):
    """All positive timer values. Stop before the first aiming call."""
    allowed = (STATE, HEAD, TIME, *SEGMENTS) if phase == 0 else (STATE, TIME)
    stops = (RET, 0xaaf2) if phase == 1 else (RET,)
    positions = set()
    for time in range(1, PERIOD + 1):
        s = Block(p, HANDLERS[phase], phase)
        s.ram[TIME], s.ram[HEAD] = BYTE[time], BYTE[head]
        for t in paths(s, stops, allowed):
            final = time == 1
            following = phase + final
            post = PERIOD if final and phase in (0, 3) else time - 1
            expect(t.ram[STATE] & ~phases(following) == 0, t, "phase timer")
            expect(t.ram[TIME] == BYTE[post], t, "phase length")
            expect(t.pc == (0xaaf2 if final and phase == 1 else RET), t, "early aim")
            if phase == 0:
                expect(t.ram[HEAD] == BYTE[(head + final) & 7], t, "head order")
                if final:
                    for a in COUNTERS:
                        expect(t.ram[a - 2:a + 1] == [BYTE[0]] * 3, t, "uncleared segment")
                    positions.add((single(t.ram[X]), single(t.ram[Y])))
    return positions


def groups(origin):
    # Cover every player coordinate. Keeping sign and leading bit together
    # makes the normalization loop's division count precise.
    by_distance = {}
    for v in range(256):
        key = (v < origin, abs(v - origin).bit_length())
        by_distance[key] = by_distance.get(key, 0) | BYTE[v]
    return by_distance.values()


def aim(p, x, y):
    """All 256 x 256 target points. Check the phase bits and the signed speeds."""
    speeds = sets.setof(i & 255 for i in range(-4, 4))
    for xs in groups(x):
        for ys in groups(y):
            s = Block(p, 0xaaf2, 2)
            s.ram[X], s.ram[Y] = BYTE[x], BYTE[y]
            s.ram[0x63], s.ram[0x64] = xs, ys
            for t in paths(s, writes=(STATE, *range(0x6d6, 0x6da))):
                expect(t.ram[STATE] & ~phases(2) == 0, t, "aim changed phase")
                for a in (0x6d6, 0x6d7):
                    expect(t.ram[a] & ~speeds == 0, t, "unbounded velocity")
    return speeds


def outward(p, x, y):
    """Earliest possible transition to phase 3 and minimum return distance."""
    speeds = aim(p, x, y)
    caps = [rom(p, 0xacc2 + i) for i in range(len(COUNTERS))]
    require(max(caps) == caps[0] == MAX_OUT, "unexpected segment cap")
    xs, ys, frac = BYTE[x], BYTE[y], BYTE[0]
    exits = set()
    for n in range(MAX_OUT + 1):
        s = Block(p, HANDLERS[2], 2)
        s.ram[0x6d6] = s.ram[0x6d7] = speeds
        s.ram[X], s.ram[Y] = xs, ys
        for a, cap in zip(COUNTERS, caps):
            s.ram[a] = BYTE[min(n, cap)]
        s.ram[X + 2] = s.ram[X + 3] = frac
        xs = ys = 0
        frac = ANY
        for t in paths(s, writes=(STATE, TIME, *SEGMENTS)):
            count = single(t.ram[STEPS])
            if not t.ram[STATE] & ~phases(3):
                expect(t.ram[TIME] == BYTE[PERIOD] and count <= MAX_OUT, t, "outbound exit")
                exits.add((n + 1, count))
            else:
                expect(t.ram[STATE] & ~phases(2) == 0, t, "unexpected outbound phase")
                for a, cap in zip(COUNTERS, caps):
                    expect(t.ram[a] == BYTE[min(n + 1, cap)], t, "outbound step")
                xs |= t.ram[X]
                ys |= t.ram[Y]
        if not xs:
            break
    require(exits and not xs, "outbound motion not closed")
    return min(steps + distance for steps, distance in exits)


def retract(p):
    """One segment alone gives a lower bound on the duration of phase 5."""
    for n in range(MAX_OUT + 1):
        s = Block(p, HANDLERS[5], 5)
        s.ram[STEPS] = BYTE[n]
        for t in paths(s, writes=(STATE, TIME, *SEGMENTS)):
            expect(t.ram[STEPS] == BYTE[max(0, n - 1)], t, "retraction rate")
            if t.ram[STATE] & ~phases(5):
                expect(not t.ram[STATE] & ~phases(0), t, "unexpected retraction phase")
                expect(n <= 1 and t.ram[TIME] == BYTE[PERIOD], t, "early return")


def death(p):
    """Start immediately after the final hit. Follow the actual indirect table."""
    state, timer = 0x86, PERIOD
    for steps in range(1, 1025):
        s = Block(p, DISPATCH)
        s.ram[STATE], s.ram[TIME] = BYTE[state], BYTE[timer]
        outcomes = list(paths(s, writes=(STATE, TIME, MODE, 0x11, 0x12)))
        require(len(outcomes) == 1, "ambiguous death sequence")
        t = outcomes[0]
        if any(w.cell == MODE for w in t.wrote):
            expect(t.ram[MODE] == BYTE[16], t, "wrong ending")
            return steps
        state, timer = single(t.ram[STATE]), single(t.ram[TIME])
        require(6 <= state & 15, "death returned to active phase")
    require(False, "no ending")


def check(p):
    dispatch(p)
    collision(p)
    order = strike(p)
    require(order[1:4] == [1, 2, 0], "different first three heads")
    retract(p)
    for phase in (1, 3, 4):
        countdown(p, phase, 0)
    minimum = 0
    for head in (0, 1, 2):
        starts = countdown(p, 0, head)
        require(starts, "no initial position")
        travel = min(outward(p, x, y) for x, y in starts)
        if head < 2:
            minimum += 4 * PERIOD + travel
        else:
            # The third head (slot zero) starts with no damage. It must
            # take ten hits, or consume the rest of this entire cycle.
            minimum += 2 * PERIOD + min(10, 2 * PERIOD + travel)
    return minimum, death(p)
