# Super Mario Bros. 1-1: the lower-bound proof and what is still open

The question: how many frames after the first Start press does *Super Mario Bros.* (World, NTSC)
need at least until it shows its ending, whatever both players press in every CPU cycle?

State of 30 December 2026:

- **Checked: at least 769 frames** ([what was checked](../../docs/optimality.md#the-769-frame-check)).
  The proof follows everything the game can do from the first Start press until World 1-1 has been
  drawn up to its flagpole: play, the pipe and the bonus room, lost lives, falling, the restart half
  way, game over and the title screen.
- **Fastest known finish: 3,389 frames**, [Elián’s replay](../../docs/optimality.md#the-3389-frame-replay).
  That leaves 2,620 frames between the two.
- **Proved on their own, not yet part of the 769:** [from the flagpole to control in
  1-2](castle/pole-to-1-2.md), at least 900 frames from three starting states, and [the first two
  sections of 1-2](../smb-1-2/), at least 32 frames, for small Mario.
- **Not proved:** that the ending can't be shown in 1-1 at all, however long one plays there. In the
  first 769 frames it can't.

If you find a mistake, or want to take one of the open parts, please say so in
[issue #25](https://github.com/mikolalysenko/ratnes/issues/25) or open a pull request.

## How it goes on

| Chain | From the first Start press to | Counts | Frames | State |
| --- | --- | --- | ---: | --- |
| 1 | the flagpole’s column has been drawn | the drawing of the level | 769 | **accepted** |
| 2 | control in 1-2 | the same, the castle and the screens before 1-2 | 1,421 | calculated; joined, the checker is working on it |
| 3 | control in 1-2 | the same and the game clock | about 1,800 | calculated; most books accepted one by one |
| 4 | control in 1-2 | the same and Mario’s position in 1-1 | about 2,000 to 2,200 | calculated; the first three outdoor sections accepted, each on its own |

Only the first number is proved. The others are calculated from the books that exist or are
planned, and can still change. Behind control in 1-2 the same work starts again for 1-2.

## How the proof is put together

**The pieces.** One table that is true for the whole level would say too little about any single
moment. So the way is cut into pieces. In front stands a list of 112,347 situations: from power-on
through the title to the first moment of play, and the black screens after a lost life. Behind it
come 30 **books of contracts** with 11 million rows. A book says for every instruction that the
game can reach in its stretch which values each byte can have, whatever is pressed on the two
controllers.

| Stretch | Books | Rows |
| --- | ---: | ---: |
| loading the level, at its beginning and at the halfway point | 4 | 14,552 |
| outdoors, map columns 24 to 56 | 7 | 3,244,920 |
| outdoors, columns 56 to 66, where the pipe stands | 1 | 380,048 |
| outdoors, columns 66 to 198, where the flagpole stands | 3 | 2,985,803 |
| the pipe, the bonus room and the way back up | 10 | 1,915,461 |
| lost lives: enemies, the clock, falling, and where play begins again | 5 | 2,482,350 |

**The price.** Every book also carries a price: the number of frames that are still needed at
least. It follows from the drawing of the level. The game draws at most one column of 16 pixels in
four frames, however fast Mario is, and no frame can lower the price by more than one.

**The borders.** Where one book ends, others begin. Each of the 244,528 ways out has to fit a start
row of the next book as a whole: the values of every byte, the values that belong together, and
every limit on a sum. The next book must also promise at least as many frames as the price at the
border still counts on. The checker compares all of them and assumes nothing. A way may lead back,
after a lost life for example. That is no circle, because every frame on it counts.

**The ends.** In two places a way may end without a further promise. The first is where the level
has been drawn up to the flagpole’s column. Mario still has to walk there and touch the pole, which
isn’t counted yet. The second is a fall more than a hundred screens deep. Such a fall takes
thousands of frames, so it has no influence on the number.

**Who checks.** The programs that write the books prove nothing. Only `liftcheck` counts, whose
correctness is proved in this repository. It reads the finished files and accepts them only if no
instruction leads out of the tables and no frame pays more than the price allows. The format is
described in [docs/semantics-lift.md](../../docs/semantics-lift.md): "Several books that share a
table", "Sums" and "Gates".

**False versions.** A mistake in making the books can only lead to a refusal. But a file could still
claim something other than we think. So the checker also gets copies with one deliberate mistake
each, and has to refuse them at the place of the mistake. For the joined file these were seven: the
whole claim one frame higher, one book that promises one frame too many, one wrong byte in a start
row, a restart half way that is led to the beginning of the level, and three games with one changed
instruction. Most books had such tests of their own before they were joined, from 2 to 57.

## Where the 769 frames come from

The cheapest way that the books can’t rule out:

| Frames | Sum | Part |
| ---: | ---: | --- |
| 152 | 152 | first Start press to the start of the level |
| 2 | 154 | first pictures of the level |
| 130 | 284 | outdoors until column 56 has been drawn |
| 48 | 332 | sinking into the pipe |
| 42 | 374 | loading the bonus room |
| 217 | 591 | bonus room up to the side pipe |
| 25 | 616 | loading the part of the level behind the pipe |
| 97 | 713 | coming up out of the pipe |
| 56 | 769 | outdoors until the flagpole’s column has been drawn |

The books don’t use how far Mario really is, so this way goes "at once" into the pipe when column 56
has been drawn. Without the pipe the same books give 785 frames for a life that is lost at once and
851 for the way over the surface [calculated, not checked as claims of their own].

## The two hard places

**The drawing list.** The game keeps a list of bytes to be drawn. Scores, coins, hit blocks and the
clock add to it. If it gets too long it runs over other bytes, and the game could leave its normal
course. So the books have to know how much can wait at any moment. That is why they are cut into so
many pieces, and why they carry limits on sums.

**Blocks that are put back late.** A block that was hit is written back into the map a moment later.
The map holds only 32 columns. If a block came back after its place had been drawn anew, a brick
would hang in the air where the level has none. [This page](outdoors-1/put-back.md) shows why that
can’t happen.

## What would help most

1. **A price on Mario’s position.** The drawing allows 4 pixels a frame, Mario runs 2.5 at most. This
   is where most of the missing frames in 1-1 are.
2. **World 1-2.** The first two sections are done for small Mario, the first one for every size.
   Everything behind column 32 is open. The [page](../smb-1-2/) says what is known.
3. **A critical look at the [facts](facts/).** Statements are marked: *READ* (from the program), *RUN*
   (seen in play), *PLANTED* (tried from an altered state), *CALCULATED*, *ARGUED*, *CHECKER*
   (accepted by `liftcheck`).
4. **A faster run.** The gap closes from both sides.

## Checking

You need your own dump of the cartridge: `Super Mario Bros. (World).nes`, PRG SHA-256
`5374abb64cfb9b5d961856c60166cedc55859164cf2b8867730e144fa2bdd594`. No ROM data is in this folder
or in the release.

The [record of the 769-frame check](checkpoints/769.json) has the names, sizes and SHA-256 of all
files, the commands and the results. The files themselves are kept privately so far.

The release [`smb-1-1-wip-2026-12-25`](https://github.com/mikolalysenko/ratnes/releases/tag/smb-1-1-wip-2026-12-25)
has the books as they were on 25 December, together with the `liftcheck` that accepted them (Linux,
x86-64). The outdoor books of the 769-frame proof are newer. To check a piece from the release:

```sh
tar --zstd -xf checker.tar.zst; tar --zstd -xf checks-pieces.tar.zst
cd ratnes-1-1/way-up && ./check.sh /path/to/your.nes
```

That checks the piece, then the false versions, which have to be refused. `books.tar.zst` has all
the books by name, also the ones that prove nothing. One check looks like this:

```sh
liftcheck smb.nes p152/p152-meta.rlft --blocks p152/p152-pages.rblk --jobs 1 \
  --via '0770&FF=01,0772&FF=02,075F&FF=00,075C&FF=00' --via-delay 152 \
  --segment PIECE/opening.rlft --remaining 1 --gates 0 PIECE/gate.rlg \
  --gate-joint PIECE/book.rltj \
  --expect-shifts any --expect-clock from-start --expect-flags 3 --expect-dmc-silent 1 \
  --expect-prg-len 32768 --expect-goals '075F&FF=07,0770&FF=02' \
  --expect-prg-sha256 5374abb64cfb9b5d961856c60166cedc55859164cf2b8867730e144fa2bdd594
# the same with a claim that is one step too high (more.rlg) has to be refused
```

The goal in these checks is game mode 2 (`0770`) in world 8 (`075F` = 7), at any level. So the
bound holds for every kind of finish.

## What is in the folder

| Folder | What |
| --- | --- |
| [checkpoints](checkpoints/) | the records of the checked bounds, and a tool that compares and replays them |
| [facts](facts/) | what the game’s program does, byte by byte, as far as the pieces need it |
| [castle/pole-to-1-2.md](castle/pole-to-1-2.md) | from the flagpole to control in 1-2 |
| [notes](notes/), [outdoors-1](outdoors-1/), [outdoors-2](outdoors-2/), [bonus-room](bonus-room/), [castle](castle/), [joints](joints/) | plan, settings, writers and open questions **as they were on 25 December**. All of the pieces in them that belong to chain 1 have been closed since then |

The facts and notes are working notes, copied as they are. In them and in the scripts `$WORK`,
`$BOOKS`, `$TOOLS`, `$ROM` and `$TMP` stand for folders on our own machines. Not everything they
name is here: programs that follow the game’s own code closely, recorded RAM and other people’s
files were left out, and the folders say where that matters. The finished settings don’t need
them. Licence: as the repository.
