"""python3 games/example/make.py game.nes; python3 -m tools.kit check games/example game.nes"""
from tools.kit.checks import Check

from . import bound, speed

CHECKS = [
    Check("speed", speed.check, {"farthest": 5}, "most pixels that the player moves in one frame"),
    Check("bound", bound.check, {"frames": 44, "states": 1057}, "no input gets the player to 200 in fewer frames"),
    Check("run", bound.run, {"frames": 44}, "the frame in which a run gets there on ratnes, counted from 0"),
]
