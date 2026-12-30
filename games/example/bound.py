"""The least number of frames from power-on until the player is at 200, whatever is pressed, and a run to compare."""
import os
import re

from tools.kit import checks, console, explore, pads, sets
from tools.kit.lift import Program, mark

from .speed import X

GOAL = 200


def check(im):
    program = Program(im)
    waits = console.loops(program)
    m = console.Console(program)
    while waits.get(m.pc) != "idle":        # two waits for the blank, then a jump to itself
        if m.pc in waits:
            m.wait_for_blank()
        if m.pc not in waits:
            assert m.run(mark(waits)) is None

    def step(m):
        before = m.frames
        for t in m.blank():                 # every way through the handler, with any buttons
            t.cut()
            t.ram[0x10] = sets.ANY          # the buttons are read anew in each frame
            yield t.frames - before, t

    states, frames = explore.cheapest([(m.frames, m)], step, 1000, lambda m: m.ram[X] >> GOAL)
    return {"frames": frames, "states": len(states)}


def run(im):
    """With Right held from the start, on ratnes."""
    with checks.files(im) as (folder, rom):
        movie = os.path.join(folder, "right.rnm")
        pads.write(movie, pads.Movie([(0x80, 0)] * 100), im)
        out = checks.ratnes("run", rom, "--movie", movie, "--frames", "100", "--split", "goal=ram:ge:0020:C8")
    return {"frames": int(re.search(r"^split goal .*frame=(\d+) ", out, re.M)[1])}
