"""What one call of the routine that moves the player can do, whatever is in the RAM: a check of one piece."""
from tools.kit import sets
from tools.kit.lift import ANY, BYTE, Program, require
from tools.kit.local import Local, ways

X, SPEED, MOVE = 0x20, 0x21, 0xD100


class Move(Local):
    keep = {X, SPEED}


def check(im):
    p = Program(im)
    farthest = 0
    for speed in range(6):
        for x in range(256):
            for t in ways(Move(p, MOVE, p.board.start, {X: BYTE[x], SPEED: BYTE[speed]}), may={X, SPEED}):
                require(sets.bits(t.ram[SPEED])[-1] <= min(speed + 1, 5), "the speed grows by more than 1")
                farthest = max(farthest, sets.bits(t.ram[X])[-1] - x)
    (t, *more) = ways(Move(p, MOVE, p.board.start), may={X, SPEED})
    require(ANY in (t.ram[X], *(m.ram[X] for m in more)), "some place can't be reached at all")
    return {"farthest": farthest}
