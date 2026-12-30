# A hit block is always back in the map in time (level 1-1, columns 42 to 56)

Tags: [READ] in the game's program, [TEST] real program run from planted states, [CALCULATED] by hand or script from the numbers here, [WRITER] holds in every row of a closed book of states, [CHECKED] the proved checker accepted that book. Addresses are cells of the game's memory, in hex; all other numbers are decimal.

## The question
When Mario hits a block from below, the block leaves the map, flies up and down for a moment, lands, and only then its tile is written back into the map. The map has room for 32 columns: column c and column c + 32 use the same cells. If a block of column c were put back after column c + 32 has been drawn, a brick would hang in the air where the level has none.

That matters for three bricks, in columns 20, 22 and 24. If one of them came back late, there would be something to hit in columns 52, 54 or 56 where the level has only sky, and the proof of the first part of 1-1 would have to follow hits there that the ordinary level does not have. It was the last case that the proof of this stretch still had to allow. So the question is: can a brick come back too late?

## The answer in one sentence
A block that has landed is put back in the very next step unless something else is just being drawn; each such "something else" uses something up that exists only a few times; and the camera needs more steps than that before the new column is drawn.

## How much time there is
1. When a block of column c is hit, the left edge of the picture is at most at 16c + 7: his head is under the block, and he is never left of the picture [READ, TEST: 1,898 hits, WRITER].
2. Column c + 32 is drawn when the left edge is at 16c + 160 or further [READ].
3. The left edge moves at most 3 pixels a step [READ, WRITER]. So at least 51 steps lie between the hit and the drawing [CALCULATED].
4. The flight takes 13 steps in every test; the books allow a little more [TEST, WRITER].

That looks like plenty. But the waiting after the landing has no fixed length in the program: it ends when the picture list is free. So we have to count what can fill the list.

## What can come first, and what it uses up
Exactly one place in the game's step puts a block back, and only if nobody has written into the picture list (0301) before in that step. The list is emptied between two steps, except when the loader's own record goes first. So these four can hold a block up [READ: all places that write the list; WRITER: no other way in the closed books]:

| What comes first | What it uses up | How often |
|---|---|---|
| Points are paid for a floating number | the number: it pays once | at most 3 numbers wait at a time (two enemies, one item); a new one needs an enemy that is jumped on or knocked over, or the item, of which there is one |
| The level loader sends its own record | one of the 8 parts of a round; 5 of them send a record | a new round starts only after 32 more pixels of camera |
| The other block is hit, and later put back (there is room for two) | its flight, then its waiting | once per hit; a hit needs the left edge at 16*24 + 7 = 391 at most |
| Mario is hurt, or grows: his colours are drawn | he stands still in the next step | then the camera stands still too, so nothing is lost |

An enemy that has been jumped on or knocked over doesn't come back to life here (they are all goombas), so each enemy can cause only a few of these. In this stretch there are at most two enemies: the third one appears only at a left edge of 561, after column 56 has been drawn.

## One number per block
For each waiting block we add up:
- 17 for each pixel that the left edge has moved past 16c,
- 15 for each pixel that the loader has counted since its last round (073D),
- 96 for each record that the loader still has to send in this round (at most 5, so 480),
- 96 for everything else that can still come first: 3 for an enemy (2 after a jump on it, 1 after it was knocked over), 1 for a number that hasn't paid yet, 1 for the flight and 1 for the waiting of the other block, 1 for a record that is in the list right now.

Why these weights: a step at full speed adds at most 3 * 17 + 3 * 15 = 96. A step in which the block is held up takes at least one of the 96s away. So the number never grows while the block waits. A new loader round adds 5 * 96 = 480 and takes 32 * 15 = 480 away: the loader pays for itself.

## 2,818 against 3,200
The number can only start, or start anew, in these ways [CALCULATED; the books hold the same limits, WRITER]:

| Start | left edge past 16c | loader | the rest | sum |
|---|---|---|---|---|
| the block lands (at most 17 steps after the hit) | 17 * (7 + 51) = 986 | 555 | 12 * 96 | 2,693 |
| the second enemy appears (left edge at most 385, c = 20) | 17 * 65 = 1,105 | 555 | 12 * 96 | 2,812 |
| the other block is hit (left edge at most 391, c = 20) | 17 * 71 = 1,207 | 555 | 12 * 96 | 2,914 |

12 = 6 for two enemies, 3 numbers, 2 for the other block, 1 record in the list; they never come together in the game, but the books don't have to know that. 555 is the most that the loader's two parts can be together: 480 + 5 * 15, one step after a round has begun.

All three are measured in the middle of a step, so the number is at most 2,914 there. At the end of the step either the block has been put back or one 96 has gone: at the end of every step the number is at most **2,818**.

When column c + 32 is drawn, the camera's part alone is at least 17 * 160 = 2,720 and the loader's part 480: **3,200**. "The rest" is never below zero in the game; the books compare it place by place and lose up to 3 * 96 there, so for the camera's and the loader's part alone they say at most 2,818 + 288 = 3,106. That is still 94 too little, about one step. So no brick waits when its cell gets a new column.

In the tests with the real program the longest wait was 4 steps [TEST: 1,017,658 steps, 2,053 put-backs]; the proof has to allow every combination, even those that nobody can play.

## Two small additions
- After a column has been drawn, the camera can stand still while the loader's part falls by 480, and the number alone would forget what it knew. A second, small sum remembers it: "while a brick of column c waits, the loader hasn't passed column c + 32" (used from column 52 to 56).
- Used blocks (the question blocks in columns 21 and 23) may come back late: one can stand on them, but a hit only makes a sound and sends nothing. The last piece of the first part allows it on purpose.

## State
Of 30 December 2026.
- Columns 42 to 48, 48 to 52 and 52 to 56: closed, nothing assumed, both limits at most 2,818 in every row of the main loop [WRITER].
- The proved checker accepted all three books as parts of the [769-frame proof](../README.md). It accepted the first two alone as well, and refused them when one of these limits was lowered by one [CHECKED].
