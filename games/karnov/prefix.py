"""How many frames at least from Start to the ending, as far as the start of the game shows: python3 -m
games.karnov.prefix IMAGE [BOUND]

All inputs are covered, on every stage that the title screen can select. Only the first BOUND frames are looked at: no
way leads to the ending within them.
"""
import sys
from collections import defaultdict

from tools.kit import explore, image
from tools.kit.lift import ANY, BYTE, Program, Rejected, binary, mark, require, single

from .rules import HERE, MODE, POLL, SPRITE, WAIT, Karnov

STAGE = 0x43
# Bytes that the title screen's next frame doesn't depend on: buttons, counters and random numbers.
LOOSE = (0, 1, 4, 5, 0x0F, *range(0x1B, 0x23))
TITLE, STARTED, PLAY = 4, 5, 11     # modes


def boot(program):
    """From power-on to the title screen."""
    m = Karnov(program)
    m.check_program()
    while m.frames < 100:
        require(m.run(HERE) is None and m.pc == WAIT, "the start isn't one way")
        m.rest()
        if single(m.ram[MODE]) == TITLE:
            return m
        m.wake()
    raise Rejected("no title screen")


def loosen(m):
    for c in LOOSE:
        m.ram[c] = ANY
    return m


def title(root):
    """Waiting at the title screen is free, so this is an invariant: with any buttons it stays among nine states, one for
    each stage, and only Start leads out. Gives back the nine states after Start."""
    require(root.ram[STAGE] == BYTE[0], "another stage is selected at first")
    screens, exits = [], {}
    for stage in range(9):
        m = loosen(root.copy())
        m.ram[STAGE] = BYTE[stage]
        screens.append(m)
    for screen in screens:
        for allowed in (False, True):
            m = screen.copy()
            m.frames, m.start_allowed, m.polls = 0, allowed, set()
            m.wake()
            for t in explore.paths([m], mark((WAIT,))):
                t.rest()
                require(t.polls == {1} and t.frames == 1, "the title screen doesn't read the controllers once a frame")
                mode, stage = single(t.ram[MODE]), single(t.ram[STAGE])
                loosen(t)
                if mode == TITLE:
                    require(stage < 9 and t.ram.key() == screens[stage].ram.key(), "the title screen has more states")
                else:
                    require(allowed and mode == STARTED, "the title screen ends without Start")
                    t.polls = None
                    exits[t.key()] = t
    require(len(exits) == 9, "not one way out for each stage")
    return list(exits.values())


# --- play

# Places that every way through a frame comes to in this order: there, states are joined.
JOINS = (0xD5D2, 0xD62D, 0xD638, 0xD63B, 0xD63E, 0xD641, 0xD644, 0xD647, 0xD64A, 0xD652, 0xD655, 0xD658, 0xD688, 0xD68B,
         0xD693, 0xD696, 0xD699, 0xD6A2, 0xD6B0, 0xD6B3, 0xD6B6, 0xD6CB, 0xD6D6, 0xD6DE, 0xD6E1, 0xD6E4, 0xD6E7)


def alike(m):
    """Which states are joined: a guess, that only decides how exact the result is."""
    r = m.ram
    return (m.frames, binary("and", r[0x62], BYTE[31])[0], bytes(r.ids[m.sp + 0x101:0x200]),
            tuple(r.ids[c] for c in (MODE, 0x5E, 0x5F, 0x60, 0xC4, 0xC5, 0x9F, 0xA0)))


def put(rows, m):
    key = m.group(), alike(m)
    if key in rows:
        rows[key].join(m)
    else:
        rows[key] = m


def foreground(states):
    return explore.sweep(states, HERE, JOINS, alike, tidy=Karnov.rest)


def play(entries, bound, polls):
    """Frame by frame. `entries`: {frame: states at WAIT when play begins}. Gives back how many states there were."""
    waiting, before_hit, count = {}, [], 0
    for frame in range(min(entries, default=bound) + 1, bound):
        for m in entries.pop(frame - 1, []):
            m.polls = polls
            put(waiting, m)
        awake, waiting, sprites = list(waiting.values()), {}, {}
        for m in awake:
            m.wake()
        for m in before_hit:                    # the interrupt came before the hit
            m.interrupted()
            m.rest()
            put(sprites, m)
        for m in foreground(awake):
            put(sprites if m.pc == SPRITE else waiting, m)
        before_hit = list(sprites.values())
        hits = [m.copy() for m in before_hit]
        for m in hits:
            m.hit()
        for m in foreground(hits):
            require(m.pc == WAIT, "a second wait for sprite zero in one frame")
            put(waiting, m)
        count += len(waiting) + len(before_hit)
    return count


def stage(m, bound):
    """From Start on one stage: (states, the first frame in which play reads the controllers)."""
    entries, polls = defaultdict(list), set()

    def step(m):
        before = m.frames
        if m.pc == WAIT:
            if before + 1 >= bound:
                return
            if m.ram[MODE] == BYTE[PLAY]:
                m.separate()
                entries[before].append(m)
                return
            m.wake()
        else:
            if before + 1 < bound:
                late = m.copy()
                late.interrupted()
                late.rest()
                yield late.frames - before, late
            m.hit()
        require(m.run(HERE) is None, "a way that depends on something unknown, at $%04X" % m.at)
        m.rest()
        yield m.frames - before, m

    known, _ = explore.cheapest([(m.frames, m)], step, bound)
    return len(known) + play(entries, bound, polls), min(polls, default=None)


def check(im, bound=222):
    root = boot(Program(im))
    found = explore.apart(lambda m: stage(m, bound), title(root))
    return {"frames": bound, "power_on": root.frames + 1 + bound, "first_input": min((p for _, p in found if p), default=None),
            "states": sum(n for n, _ in found)}


if __name__ == "__main__":
    print(check(image.read(sys.argv[1]), *map(int, sys.argv[2:3])))
