# Judging Speedruns

`tools/speedrun` replays input movies with the `ratnes` executable and says whether a run does
what its category asks, how long it took, and what is pressed in it. It also compares movies,
searches for faster timings and checks whether button presses can be shortened.

```sh
python3 tools/speedrun verify ROM MOVIE --category FILE [--claim TIME] [--tolerance FRAMES]
                              [--receipt FILE | --check-receipt FILE]
python3 tools/speedrun phases ROM MOVIE --category FILE [--jobs N] [--all]
python3 tools/speedrun compare ROM MOVIE MOVIE... --category FILE [--breakdown] [--jobs N]
                               [--state-at SPLIT ...]
python3 tools/speedrun inputs MOVIE [--category FILE] [--presses]
python3 tools/speedrun lag ROM MOVIE [--save-pads FILE.pad]
python3 tools/speedrun align ROM TEMPLATE --pads FILE.pad --save-movie FILE.rnm [--max-lag N]
python3 tools/speedrun shift ROM MOVIE --category FILE --button A (--frame N | --window FIRST LAST)
                             [--pad 1] [--edge hold]
                             [--radius N] [--jobs N] [--tie-break SPLIT] [--save-best FILE.rnm]
python3 tools/speedrun retime ROM MOVIE --category FILE --window FIRST LAST (--remove N | --repeat N)
                              [--balance-at FRAME] [--jobs N] [--tie-break SPLIT] [--save-best FILE.rnm]
python3 tools/speedrun splice ROM MOVIE DONOR --category FILE --window FIRST LAST
                              [--offset N ...] [--jobs N] [--tie-break SPLIT] [--save-best FILE.rnm]
python3 tools/speedrun trim ROM MOVIE --category FILE --button A --window FIRST LAST
                            [--pad 1] [--edge both] [--radius N] [--save-best FILE.rnm]
```

It needs Python 3.9 or later and nothing outside the standard library. The executable comes from
`--ratnes PATH` or from the environment variable `RATNES`. Each command takes `--json`, and
`--timeout SECONDS`, after which a single replay is given up (3600 by default). Movies are `.rnm`
or `.fm2` files; `tools/movie/bk2_to_rnm.py` converts `.bk2` ([movie-format.md](movie-format.md)).

## Category files

A category is a JSON file. This one is for a game that does not exist:

```json
{
  "name": "Example Quest, any%",
  "region": "ntsc",
  "rom-sha256": ["e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"],
  "splits": {
    "start": "press-any:T",
    "castle": "ram:eq:0123:04",
    "end": "ram:eq:0123:08,ge:0124:01"
  },
  "interval": "start..end",
  "input-rules": {
    "opposite-directions": false,
    "controller-2": false,
    "reset": false,
    "input-inside-frame": false,
    "max-presses-per-second": {"A": 15, "B": 15}
  }
}
```

| Key | Meaning |
|---|---|
| `name` | Any text |
| `region` | `ntsc`, `pal` or `dendy`. A movie for a console of another region is rejected |
| `rom-sha256` | Optional. The SHA-256 of each ROM file that is accepted, header included. Without it any ROM is, and the verdict has a note that says so |
| `splits` | Names, each with an event as in [timing.md](timing.md#events) |
| `interval` | The two splits between which the run is timed. [timing.md](timing.md#definition-of-an-interval) defines the instants |
| `input-rules` | Optional, and so is each rule in it. A rule that is left out is not checked |

An unknown key is an error, and so is a key that is there twice.

An event counts the first time it happens, also if that is before the run starts, for instance in
a title screen's demo. Write `@2` for the second time, or ask for more in the condition.

The input rules are about the whole movie, also before the start and after the end of the interval:

- `opposite-directions`: `false` forbids Left with Right, and Up with Down, on one controller.
- `controller-2`: `false` forbids any button on controller 2.
- `reset`: `false` forbids resets and power cycles. A power cycle on frame 0 is the power-on itself.
- `input-inside-frame`: `false` forbids a change of input after a frame has begun, which only `e`
  lines can make. One that restates the input is not a change.
- `max-presses-per-second`: for each button (letters as in the movie format, `T` is Start and `S`
  Select), how often it may go down within one second on one controller. A second is 60 consecutive
  frames, or 50 on PAL and Dendy: the most that fit in one.

## `verify`

`verify` replays the movie and prints `VERIFIED`, `REJECTED` or `INCONCLUSIVE`, and every reason.
The exit code is 0, 1 or 2. These are the checks:

| Check | Passes if |
|---|---|
| `rom` | The category accepts the ROM |
| `region` | The movie is for the category's region |
| `movie` | `ratnes` finds that the movie belongs to the ROM: the hashes in the movie, if it has any, are the ROM's, and the ROM's header does not state another region. `--force` is never used |
| `events` | Both ends of the interval happen |
| `order` | The end comes after the start. The same instant is not after |
| `claim` | The claimed time is within the tolerance, if there is a claim |
| `input-rules` | No input rule is broken, if there are any |

`REJECTED` means that a check failed. `INCONCLUSIVE` means that none failed and that at least one
could not be made: the movie uses something that `ratnes` does not replay, the cartridge board is
not supported, the executable crashed, ran out of time, or printed something that this tool does
not know or that does not add up. If one check fails and another can't be made, the run is
`REJECTED`, and both are listed. A bad argument or category file gives exit code 2 and no verdict.

A claim is `m:ss.mmm` (or `h:mm:ss.mmm`), seconds, or a number of frames as in `1234f`. The
tolerance is in frames and is 1 unless `--tolerance` says otherwise. Times are compared to the
millisecond, since a written time is cut or rounded there: a claim passes if it is off by less than
the tolerance plus a millisecond. A claim with fewer digits gets no more room, so write all three.

A split that is not an end of the interval and does not happen is a note, not a failure.

### Receipts

`--receipt FILE` writes what was judged and what came out as JSON, whatever the verdict. `--json`
prints the same. It has:

- the SHA-256 of the ROM, the movie, the category file and the executable, and the version that
  the executable prints
- the region and the whole power-on state of the movie
- the claim and the tolerance
- for each split its frame and its master clocks, and for the interval its frames, lag frames and
  master clocks; exact seconds are a numerator and a denominator
- the length of the whole replay, and the SHA-256 of the machine's state at its end
  ([savestate-format.md](savestate-format.md))
- the verdict, the reasons, the notes, the result of each check and each broken input rule

It has no file names, dates or names of people or machines. The name of the category is in it as
the category file gives it.

`--check-receipt FILE` takes the claim and the tolerance from a receipt, judges the run again and
compares every value. The exit code is 1 if anything differs. If all is the same it is that of the
verdict, so 0 still means `VERIFIED`. If the new replay is `INCONCLUSIVE` it is 2.
Another build of `ratnes` has another hash, and so doesn't match; the output says so if that is
the only difference. Read the claim and the tolerance in a receipt that somebody gives you: a
receipt for a tolerance of 1000 frames is a true receipt.

## `phases`

Two consoles do not power on in the same state ([nondeterminism.md](nondeterminism.md)), and a
movie names one. `phases` replays it in others and says in which of them the goal is still reached,
and in what time. It tries

- each clock phase, with the RAM that the movie names: every value of `power-on.alignment`,
  `power-on.dot-offset` and `power-on.get-first` that differs, which makes 24 on NTSC, 40 on PAL
  and 30 on Dendy
- the RAM fills `fill:00`, `fill:ff` and `stripes`, in the movie's own clock phase, or in each of
  them with `--all`

`--jobs N` runs N replays at a time. The exit code is 0 if the goal is reached in every state, 1 if
not, and 2 if any replay could not be judged.

This is an estimate of whether a run would work on a console, not a proof. RAM can hold anything at
power-on, and three fills are three examples. The other parameters in nondeterminism.md keep the
movie's values. How likely each state is on a real console is not known here, so
"20 of 26" is not a probability. The movie gives its input by frames or, in `e` lines, by CPU
cycles, and keeps to them in every state; a device that plays input back to a console each time the
game reads the controllers does something else.

Like `compare`, `phases` does not apply the category's list of ROMs or its input rules.

## `compare`

`compare` prints when each split happened in each movie, counted from the start of the interval,
and the difference to the first movie. Then it names the first frame whose input differs from the
first movie's. The exit code is 2 if a movie could not be replayed, and 0 otherwise. It does not
apply the category's list of ROMs or its input rules.

Use `--breakdown` to see which parts of a route gained or lost time. Each pair of consecutive
splits in **category file order** forms a segment. The first boundary is included and the last
excluded. A split at the end of frame 40 gives boundary 41. For example, an early castle split
can save two frames and a long transition can lose both again. The segment differences in
frames and master clocks show both changes even if the total time ties.

Inputs are compared at equal offsets from each segment's own start. Each changed stretch lists
both absolute frame numbers and the first input on each side, including either controller,
reset, power and the cycle offset of any changes within a frame. A longer segment can also have
an unmatched tail. In JSON this is a range with a null frame number on the shorter side.
Missing or reversed splits have a `problem`. For an unavailable reference or different regions,
the segment difference and input ranges are null. An empty list means the inputs matched.
`--jobs N` replays up to N movies at a time in separate processes and keeps the report in
command-line order. The default is one.

To see which differences survive a transition, compare the console at named splits.

```sh
python3 tools/speedrun compare game.nes run.fm2 alt.fm2 --category race.json \
    --breakdown --state-at castle --state-at next --jobs 2 --json
```

Each `--state-at` adds a comparison at that split's own boundary in each movie. The tool
replays up to the boundary, checks the frame count and master clock against the split,
and reads a temporary [save](savestate-format.md). Splits at the start of a
frame use the state before that frame. An end split includes that frame. Splits at the
same boundary share a replay. The temporary saves are discarded.

In JSON, `states` gives the boundary and the SHA-256 of each complete save. For movies
after the first, `different-sections` lists changes to the console, CPU, PPU, APU and
cartridge sections. `ram-differences` gives each differing address in the console's
2 KiB of RAM and its values in movie 1 and this movie. Text output shows up to 12
addresses. An empty list means a match. RAM can match while a chip still differs.
The full state includes counters, so arriving at different times also affects it.

A missing split gives a null state. A missing reference or different region gives null
differences. If the state cannot be captured, including at boundary zero before the
first frame, the movie retains its split timings and reports a `state-problem`. The
command exits 2 in that case.

## `inputs`

`inputs` lists how often each button goes down and the most presses within one second, opposite
directions, use of controller 2, resets, changes inside a frame, and the last frame on which the
input changes. With a category it also lists what breaks its input rules, and then the exit code is
1 if anything does. The movie is not replayed. If it has `e` lines, only a replay would show in
which frame each falls: their frames are estimates here, and the output says so. `verify` has them
exactly.

Use `--presses` to list the zero-based frames where each button goes down. In JSON, look under
`buttons` for keys such as `1A` and their `press-frames` lists. These indices follow ratnes's
timeline. The [FM2 conversion](movie-format.md) drops the initial blank frame, so FM2 frame
197 becomes frame 196 in these tools.

## `lag` and `align`

A frame in a movie may pass without either controller being read. Some search tools store
one input pair for each frame **with** a read. A single extra frame without one can put
the rest of such a recording out of step. Use these commands to go between the two clocks.

```sh
python3 tools/speedrun lag game.nes run.rnm --save-pads reads.pad --json
python3 tools/speedrun align game.nes run.rnm --pads reads.pad --save-movie replay.rnm
python3 tools/speedrun verify game.nes replay.rnm --category race.json
```

`lag` reports the zero-based [lag frames](timing.md#lag-frames) in the movie.
`--save-pads` writes the other frames in order. Each ASCII line has two eight-character
fields joined by `|`. For example, `R.....BA|........` holds Right, B and A on the
first controller. Both fields use the [RLDUTSBA order](movie-format.md). An unplugged
port must have eight dots. Multiple reads in one frame still take one record.
Files that already have one row per video frame follow a different convention.

`align` takes the canonical header from the template, including its power-on settings.
It replaces the frame lines with the new pad records, inserting neutral input on
frames where neither port is read. Both commands require ordinary frame input on
standard controller ports. They refuse cycle events, resets, power commands and
extra command bits. Output files must be new.

The tool reads `ratnes run --lag-frames --time` and checks the list against the
total. After an edit, the read schedule may change. Alignment replays the new input
until the inserted frames exactly match the lag list. If an older executable lacks
`--lag-frames`, the tool uses prefix totals to bisect spans containing both kinds of
frames, checking each insertion and measuring the remaining input again.
Alignment needs at least one record. It stops when it consumes the last record, or fails if it would
insert more than `--max-lag` frames (default 240). JSON includes `frames`, `records`,
`lag`, `lag-frames`, `replays` and the SHA-256 hashes of the canonical movie and pad
text with LF line endings.

When aligning related runs, save the first JSON report. Pass it as `--lag-hint`
to try the same gaps in the next run. A matching schedule takes one replay.
The tool measures the new movie even when the hint looks perfect. It corrects
stale guesses and ignores the hint on executables that only report totals.

```sh
python3 tools/speedrun align game.nes run.rnm --pads one.pad --save-movie one.rnm --json > one.json
python3 tools/speedrun align game.nes run.rnm --pads two.pad --save-movie two.rnm --lag-hint one.json
```

Only the read-frame inputs survive a round trip. Blank input may change the time
of a button press, and trailing lag frames disappear. A partial run can align
successfully. Always use `verify` to check a claimed finish.

## `shift`

Try a small timing change and keep the best run allowed by a category. To move a jump by up to
three frames, first find its frame with `inputs`, then try the offsets and verify the saved file.

```sh
python3 tools/speedrun inputs run.fm2 --presses
python3 tools/speedrun shift game.nes run.fm2 --category race.json --button A --frame 196 \
    --radius 3 --jobs 2 --tie-break castle --save-best best.rnm
python3 tools/speedrun verify game.nes best.rnm --category race.json --receipt best.json
```

Pick any frame in a hold on controller 1 or on the controller selected by `--pad 2`.
Use the letters `RLDUTSBA`, with T for Start and S for Select. By default `--edge hold`
moves the whole hold with its duration fixed. Use `--edge release` to vary how long a jump
is held while keeping its start, or `--edge press` to move just the start. At least one
held frame remains. All other buttons, console commands and movie length stay fixed.
The trial range includes offset zero and stops at the movie boundaries and one released frame
before another hold of the same button. The defaults are three frames either way and one replay
at a time. Cycle-stamped events and raw device frames are unsupported.

To try all jumps in a stretch, replace `--frame 196` with `--window 180 650`. This selects
all presses beginning on frames 180 through 650 inclusive. A trial changes **one** press.
Its new edges may fall outside the window. For example, use `--edge release --radius 1`
to try releasing each jump one frame earlier or later. The search replays the unchanged
movie only once. Each trial's `begin` and exclusive `stop` identify the original hold.

Each trial uses the same ROM, timing, and input checks as `verify`. Among verified runs the
shortest interval in master clocks wins. To break an exact tie, `--tie-break castle` prefers an
earlier castle split measured from the start of the interval. A split outside the interval or
missing loses to one inside. Remaining ties favor the smallest change, then the earlier offset.
The unchanged movie can win. The JSON report lists every trial and the winner's movie digest.
Gains are relative to the verified original and are null if the original failed.

Exit 0 means there is a verified winner in this local search. Exit 1 means all trials were
rejected. An inconclusive trial makes the search inconclusive (exit 2). Only a successful
search writes `--save-best`, as a new canonical `.rnm` file. An existing file is never replaced.

## `retime`

Move the rest of a movie earlier or later on both controllers. For example, try saving
one frame between a landing and the next jump, keeping subsequent inputs together.

```sh
python3 tools/speedrun retime game.nes run.fm2 --category race.json --window 180 220 \
    --remove 1 --jobs 2 --tie-break castle --save-best earlier.rnm
python3 tools/speedrun verify game.nes earlier.rnm --category race.json
```

With `--remove N`, each edit deletes N consecutive input frames wholly inside the
inclusive window. At least one frame must remain in the movie. With `--repeat N`, each
edit inserts N extra copies of one frame in the window. Both include the original as
a separate trial. Neither edits a row with reset, power or other console commands.
The rows after the edit move in time, including any later console commands. As for
`shift`, the movie needs ordinary controller frames without cycle-stamped events.

To keep later inputs on their original frames, add `--balance-at FRAME` after
selecting a window. Use an original frame number **after** that window. With
`--remove 2 --balance-at 240` the tool inserts two copies of original frame 240
to compensate for the earlier cut. With `--repeat 2 --balance-at 240` it cuts
original frames 240 and 241. The balancing edit must also fit and be free of
console commands. The unchanged trial has neither edit.

Deleting any one of ten identical frames makes the same input. The tool tries each
distinct edit once, keeping the earliest position. The JSON field `eligible` counts
positions before this reduction. Each trial gives the original span `[begin, stop)`
and the signed size of the first edit in `offset`. When `balance-at` is set,
the second edit cancels this change in movie length. The unchanged trial has null
endpoints and offset zero. The ranking, file creation and exit codes follow `shift`.
Use `saved-frames` and `saved-master` to measure the verified change in the category
interval. A shorter movie can still take the same time to reach the goal.

## `splice`

Try the opening of one movie with the later inputs from another. This can combine
two partial routes even if neither reaches the finish on its own. Use `compare`
to find a common landmark. If the first movie reaches it at frame 180 and the
donor at 182, try offset +2 and its neighbours.

```sh
python3 tools/speedrun splice game.nes opening.rnm finish.fm2 --category race.json \
    --window 175 185 --offset 1 --offset 2 --offset 3 --jobs 2 --save-best joined.rnm
python3 tools/speedrun verify game.nes joined.rnm --category race.json
```

For a join at frame 180 with offset +2, the result uses frames 0 through 179
from the first movie, then donor frames 182 through the end. Both controllers
switch together. The output uses the first movie's header and power-on settings.
The donor supplies only frame inputs. Each trial is replayed from power-on.

The window is inclusive. The boundary after the last input is also a valid
join, so a 500-frame opening can use `--window 500 500` to keep all its inputs.
Each offset shifts the entire window in the donor
and must fit there. Negative offsets start earlier in the donor. The default
is zero. Repeat `--offset` to try several alignments. Both movies must use the
same region and controllers and have ordinary frames without cycle events.
Conflicting ROM hashes and reset, power or other commands at or after the first
possible cut in either movie are errors.

JSON gives the join in `begin`, the first donor frame in `stop` and their
difference in `offset`. The unchanged first movie has null frame numbers.
The search tries that movie once and skips duplicate joins, retaining the
earliest equivalent one for each offset. As in `shift`, the fastest verified
time wins, followed by the optional intermediate split and the smallest
absolute offset. The unchanged movie wins any remaining tie at offset zero.

### Finding joins with matching RAM

To look for the same position in two runs with unknown relative timing, pick
the RAM addresses that describe the position and specify a window for each
movie. For example, this checks 21 possible openings against 31 possible
places to continue in the donor.

```sh
python3 tools/speedrun splice game.nes opening.rnm finish.fm2 --category race.json \
    --window 180 200 --donor-window 190 220 --match-ram 0010+0011+0020 \
    --save-best joined.rnm
```

Both ranges are inclusive. At boundary 180, the first 180 frames have run
and input 180 is next. Boundary zero is power-on. The donor must have input
left at every selected boundary. Use distinct hexadecimal addresses in
`0000..07FF`. Both movies must use ordinary inputs throughout.

The tool reads the chosen bytes before each boundary's next input. It
indexes the donor by these bytes, then tries every matching pair in opening
order and donor order within each opening. It keeps the first cut producing
each distinct movie. JSON gives the number of possible `pairs`, the number
matching in `eligible`, and the `offsets` that contributed distinct edits.
The original is always included. You can also use `--screen-at` below.

Add addresses such as velocity or camera position to narrow the search.
Matching a few bytes cannot guarantee the same later movement, and a
workable join may have different values at the boundary. Use `--offset`
instead to try known offsets without filtering by RAM.

## Screening edits at a checkpoint

If a useful route should reach a known RAM state by a particular frame, add
`--screen-at FRAME SPLIT` to `shift`, `retime` or `splice`. For example,
if a castle flag normally appears at frame 201 and stays set, look for edits
that have it set at the end of frame 200.

```sh
python3 tools/speedrun retime game.nes run.rnm --category race.json \
    --window 175 200 --remove 1 --screen-at 200 castle --save-best early.rnm
python3 tools/speedrun verify game.nes early.rnm --category race.json
```

The frame is zero-based in each edited movie. The split must be a named
`ram:` condition without an occurrence number. The screen tests the bytes
on that frame only. It can miss a faster route if the flag clears before
the sample, or if a later arrival leads to a faster finish. Omit the option
to rank every edit. The screen requires ordinary inputs with no console
commands or cycle events anywhere in the movie.

Each batch replays its common opening once in `ratnes pipe`, then restores
that checkpoint to try different inputs. The first edit runs again after a
restore. Its CPU cycle count and all 2,048 bytes of RAM must agree. The
original movie and the matching edits enter the usual replay and ranking
process. The original can still win and be saved even if no edits match.

JSON reports `screen.edits`, `matched`, `too-short`, `batches` and
`replayed-frames` for this worker. Short movies that end before the sample
are skipped. Only ranked movies appear in `trials`. When using `--shard`,
each worker screens its own edits. With `--trial-dir`, only completed
judgments are cached. A skipped edit can still be tried on a later search.

## Resuming a search or sharing it across machines

For `shift`, `retime` and `splice`, add `--trial-dir DIR` to save a record as
each replay finishes. After an interruption, run the same command again. It
reuses completed trials and retries missing or inconclusive ones. Every search
replays the original. A winner selected from saved results must reproduce its
receipt in a fresh replay from power-on before it can be reported or saved.

To share a longer search, use the same inputs and a trusted shared directory
on two workers. Run the first command on one worker and the second on the
other. Run the third without `--shard` to complete any gaps and rank the whole
search, then verify the result.

```sh
python3 tools/speedrun retime game.nes run.rnm --category race.json --window 180 650 \
    --remove 1 --trial-dir /shared/trials --shard 1 2
python3 tools/speedrun retime game.nes run.rnm --category race.json --window 180 650 \
    --remove 1 --trial-dir /shared/trials --shard 2 2
python3 tools/speedrun retime game.nes run.rnm --category race.json --window 180 650 \
    --remove 1 --trial-dir /shared/trials --save-best best.rnm
python3 tools/speedrun verify game.nes best.rnm --category race.json
```

`--shard I N` assigns distinct edits round-robin to parts 1 through N. Every
part includes the unchanged movie. A part's verdict and winner cover just
that part. The JSON field `shard.total-edits` excludes the original and counts
edits across all parts. With `--trial-dir`, `reused` counts hits including any
winner that needed a final replay. Changing the tie-break split can reuse
records because every timed run includes all the category splits.

If an edit misses the start or finish, the emulator reports the missing
events and the replay totals. The search can reject the edit after that
single run. Its `ratnes-speedrun-missed-endpoint 1` record lists the missing
events and omits other splits and the final state. A missing optional split
alone still requires a timed replay. Use `verify` to obtain a full receipt,
including the final state, even for a rejected movie.

Keep this directory private. Use a filesystem that supports hard links and
only share it with workers you trust. The tool checks receipt integrity and
matches the movie bytes, ROM, category, emulator and judging code by digest.
These checks detect accidental mix-ups. A worker with write access could
still hide a better result. A damaged record or conflicting replay stops
the search with exit 2. Move the reported record aside and rerun to recreate
it. The directory contains digests and timing data, without the ROM or movie.

## `trim`

Shorten complete button holds within an inclusive range of frames while preserving the
run's timing and final console state. This can help isolate which inputs matter in a route.

```sh
python3 tools/speedrun trim game.nes run.fm2 --category race.json \
    --button A --window 180 650 --radius 3 --save-best shorter-holds.rnm
```

The tool first verifies the unchanged canonical movie. It tries releasing the button up
to three frames earlier, then pressing it up to three frames later. Use `--edge release`
or `--edge press` for just one pass. Each hold keeps at least one frame. Movie length,
other controls, holds crossing the window boundary and console commands stay fixed.
The same input formats as `shift` are supported.

Each trial replays all edits accepted so far together with a new group of cuts.
The complete `verify` receipt must match apart from the movie digest. This includes
**every split**, total elapsed clocks, lag and the SHA-256 of the final save. If a group
fails, the tool tries smaller groups, down to individual edges and shorter cuts. Order
can affect the result. This greedy search can miss other combinations. Matching receipts
still allow different play between splits.

Exit 0 means a verified result, possibly unchanged. JSON lists the released frame
indices in `removed`, the number of trial replays and the selected receipt in `best`.
The tool only creates a new output file on success. A rejected original gives exit 1.
An inconclusive replay stops the search with exit 2.

## What a verdict means

`VERIFIED` is a statement about a computation: this executable, given this ROM, this movie and the
power-on state that the movie names, reaches the category's events in this time and with input
that keeps its rules. Anyone with the same files can repeat it.

It does not say any of these:

- **That a person played the run.** A movie is a list of buttons. One recorded from a controller,
  one made frame by frame with an editor, and one found by a search look the same. The input rules
  can catch input that a standard controller hardly allows, and nothing more.
- **That the run works on a console.** `ratnes` is an emulator. Its known differences and the
  behaviour that no test checks are marked `UNPINNED` in the source and in
  [nondeterminism.md](nondeterminism.md), and a run may depend on one of them. A console also powers
  on in a state of its own; `phases` looks at some of those.
- **That the category is right.** The tool checks the events in the file. If the end condition also
  holds somewhere else in the game, a run that gets there is verified.
- **That the ROM is a good copy**, or which game it is, beyond its hash.
- **That the executable is a good one.** The tool believes what the executable prints, after
  checking that it adds up. The hash in the receipt says which one it was. Build it yourself if that
  matters, and see [proving.md](proving.md) for what the proofs of a checked build cover.

The verdict is for the console of [nondeterminism.md](nondeterminism.md#modeled-console-revision)
and the movie's header. The options of `ratnes run` that change the rest can't be given: the board
revision, the PPU's warm-up, the reset wiring, save RAM, the Arkanoid controller, a disk system's
BIOS and a Vs. System's panel. A run from a saved game is therefore replayed without the save, and
most likely rejected. A run of a disk game is `INCONCLUSIVE`.
