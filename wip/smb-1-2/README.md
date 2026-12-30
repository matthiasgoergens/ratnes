# Super Mario Bros. 1-2: the first two sections underground

Work in progress, 30 December 2026. This folder is about the lower bound for the part after
[1-1](../smb-1-1/). Two sections are checked so far, for small Mario only. They are not part of the
bound for the whole game yet: that one, 1,421 frames, ends at the moment at which these begin.

## In short

From the first moment at which the player controls Mario underground in 1-2, it takes **at least
32 frames** until the game begins to draw column 32 of the level, whatever is pressed on both
controllers. Until then nothing can happen but ordinary play or Mario's death. This is shown in two
sections, and the proved `liftcheck` of hosted run
[`51712393736`](https://github.com/mikolalysenko/ratnes/actions/runs/51712393736) accepted both.

| Section | From | To | Frames, at least | The picture has moved by then |
| --- | --- | --- | ---: | ---: |
| 1 | first control underground | column 28 | 16 | 96 to 98 pixels |
| 2 | column 28 | column 32 | 16 | 160 to 162 pixels |

A frame is one update of the game here, about 60 a second. Columns are 16 pixels wide and are drawn
ahead of the picture.

The numbers are small because the sections are short. They are the first two of about twelve that
are planned for the way underground, and the numbers add up.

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
   For these the first section is checked by now as well (471,737 groups, 174 seconds, 48 altered
   versions refused). The second is not: its version for every size starts from situations that are
   a little narrower than those in which the first one ends.
2. The bytes of the scores hold 0 to 15 in each digit. In the game it is always 0 to 9, but the
   section before doesn't say so yet. The next version of that section has to add it.

## What is proved

1. At least 16 frames pass between the start and column 28, and at least 16 more until column 32.
2. There are only two kinds of way out of each section: Mario is alive when the new column begins,
   or he is dying. So no level ends inside these sections, no other level begins, and Mario doesn't
   get out through the floor, the ceiling or the walls.

New in the second section are a brick with several coins, a third goomba, and the first pillars.

## How it was checked

- A program that nobody has to trust wrote a list of all situations that can come up: 434,906
  groups for the first section, 422,060 for the second. Every combination of buttons is allowed in
  every frame, pausing too.
- The checker went through both lists. For each group it confirmed that the next instruction
  of the game leads into another group of the list or to one of the ways out. That took 169 and 320
  seconds.
- As a test, 46 altered versions of each section with one false statement each were sent as well:
  the claim one higher, three small changes to the game's program, wrong starting situations, and
  limits set one too tight. All were refused. For the first section a 47th version was accepted: it
  had been copied from the work on 1-1, and here it only added a starting situation that the list
  covers anyway.
- The two sections fit together: each of the 128 ways out of the first one that leave Mario alive is
  covered by a starting situation of the second. A separate program compared them by the checker's rules.
  The checker itself hasn't gone through both in one run yet.

## What is not proved yet

- Big Mario and Mario with fire after column 28.
- Anything after column 32.
- What follows after a death.
