# Super Mario Bros. 1-2: the first section underground

Work in progress, 30 December 2026. This folder is about the lower bound for the part after
[1-1](../smb-1-1/). One section is checked so far, for small Mario only. It is not part of the
bound for the whole game yet.

## In short

From the first moment at which the player controls Mario underground in 1-2, it takes **at least
16 frames** until the game begins to draw column 28 of the level, whatever is pressed on both
controllers. Until then nothing can happen but ordinary play or Mario's death. The proved
`liftcheck` of hosted run
[`51712393736`](https://github.com/mikolalysenko/ratnes/actions/runs/51712393736) accepted this.

A frame is one update of the game here, about 60 a second. Columns are 16 pixels wide and are drawn
ahead of the picture. Column 28 begins when the picture has moved 96 to 98 pixels to the right.

16 frames are few because the section is short. It is the first of about twelve that are planned
for the way underground, and their numbers add up.

## Where it starts

- 1-2, underground: Mario at x 40, y 48, falling. The picture stands at the left end, the clock
  shows 400, the level is drawn up to column 23, two goombas wait at x 247 and 263.
- This is the last situation of the section before, which leads from the request for 1-2 to this
  moment. That one is accepted too: see
  [from the flagpole to control in 1-2](../smb-1-1/castle/pole-to-1-2.md).
- Memory that isn't known at this moment stays open: 504 of the 2,048 bytes may hold any value,
  the random numbers among them.

Two conditions are assumed here and not proved:

1. **Mario is small at the start.** The section before also allows big Mario and Mario with fire.
   Those two cases are still to be done.
2. The bytes of the scores hold 0 to 15 in each digit. In the game it is always 0 to 9, but the
   section before doesn't say so yet. The next version does without this condition.

## What is proved

1. At least 16 frames pass between the start and column 28.
2. There are only two kinds of way out: Mario is alive when column 28 begins (14 groups of
   situations), or he is dying (74 groups). So no level ends inside this section, no other level
   begins, and Mario doesn't get out through the floor, the ceiling or the walls.

## How it was checked

- A program that nobody has to trust wrote a list of all situations that can come up: 434,906
  groups. Every combination of buttons is allowed in every frame, pausing too.
- The checker went through the list. For each group it confirmed that the next instruction
  of the game leads into another group of the list or to one of the ways out. That took 169 seconds.
- As a test, 46 altered versions with one false statement each were sent as well: the claim one
  higher, three small changes to the game's program, wrong starting situations, and limits set
  one too tight. All 46 were refused. A 47th version was accepted: it had been copied from the
  work on 1-1, and here it only added a starting situation that the list covers anyway.

## What is not proved yet

- Big Mario and Mario with fire.
- Anything after column 28. The next section, up to column 32, is being worked on.
- What follows after a death.
