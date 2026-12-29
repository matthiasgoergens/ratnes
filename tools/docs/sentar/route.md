# Search an SMB route from power-on

`sentar route` can [search a two-warp attempt](#search-a-two-warp-attempt-automatically),
measure a short opening, read a [guide](#measure-a-guided-tv-recording)
or use an existing measurement plan. Every search starts at reset, looks for inputs, records
an RNM and plays that RNM in a second instance of Ratnes. It never takes
a reference movie, a savestate or RAM edits.

Use the standalone cartridge identified by the SHA-256 in
[`lifts/smb.json`](../../sentar/lifts/smb.json). The Linux machine that runs
Ratnes also needs Python 3 and a C compiler for the existing
[SMB lift](../../lift/exact/lift.h). FFmpeg and FFprobe are used on the video
side. Use a new output directory for each experiment.

## Search a two-warp attempt automatically

For a complete attempt clip, try this first.

```sh
python3 tools/sentar route game.nes --auto --video attempt.mkv \
  --pictures --states --probe 2 --lift-probe 6 -o attempt
```

Start the clip at the first 400 of 1-1 and end at the axe. With a longer
file use `--skip N --frames COUNT` to select those pictures. The default
uses presentation timestamps. Add `--fps 30` only for a known constant
30 fps capture. Use `--builder` with a path to the game in the project
sandbox to do the searches there. The video host needs Node.js and FFmpeg.
No npm packages or additional runs are needed.

For a full fixed-camera upload that includes a title and an ending, let
Sentar estimate the interval with an extra pass.

```sh
python3 tools/sentar route game.nes --auto --find-attempt \
  --video upload.mkv --pictures --lift-probe 6 -o attempt
```

This option looks at up to 1,800 pictures for the first likely opening,
tries at most eight screen fits and requires repeated readings of 1-1
with 400. It surveys up to eight minutes or 30,000 pictures from there.
It requires the expected two-warp sequence, a stopped timer in 8-4, a
held pose and subsequent camera movement. This estimates the last
picture to include. The emulator still has to reach the axe.

Use `--measure-only` to inspect `selection` in `source.json` without
searching. Check the first and last picture indices, both inclusive.
For a long stream, a failed attempt before the relevant run, a cropped
view or a clip that stops at the axe, select the interval explicitly
with `--skip` and `--frames` and omit `--find-attempt`.

The command locates a fixed TV in the opening picture. If a clip starts
on a fade and the first camera fit fails, `--auto` can try up to seven
more pictures inside the clip. A later fit needs repeated 1-1 readings
with 400. See `calibration` in `camera.json` for the picture used.
The full selected clip, including the fade, still enters the search.
An explicit crop, corners or raw RGB input bypasses the fit.
Inspect the fit and the room
sequence quickly with `--measure-only` in place of the replay options.
For a full attempt, the expected sequence in `scenes.json` is

```text
1-1  basement  exit   1-2  underground   4-1   4-2  underground  upper warp
8-1  8-2  8-3   8-4  wall  turn  swim  bridge
```

These are scenes between fades. The two automatic walks into underground
areas still run in the emulator. For shorter checks you can end just after
a complete 1-1, 1-2 warp, 4-1, 4-2 warp, 8-1, 8-2 or 8-3 scene. A prefix
ends at its last searched action, which may precede a fade or time bonus.

### What is automatic

* Sentar measures the status bar, player candidates and background motion.
  It tracks the player through short occlusions and resolves ambiguous
  floor motion against a repeating tile. See `features.jsonl.gz` for
  the detections and `scenes.json` for frame indices, relative scroll,
  counter changes and projectile tracks.
* The planner starts the cartridge from reset. It uses the measured room
  order and the simulated entrance to estimate a clock for each room.
  Slowdowns, changes in facing, ledges and counter transitions set the
  windows for the local searches. Later stages can go back and replace
  an earlier part of the proposed movie.
* In 8-2, the planner tracks launcher shots using graphics extracted
  from the cartridge. It takes one position from each sufficiently long
  early track and tests 23 title waits spaced 21 ticks apart. Each trial
  replays the searched prefix. The residuals and all trials are in
  `report.json`. This ranks a limited family of starts. Earlier splits
  use a provisional wait of 26 ticks.
* After recording the first solution, Sentar aligns the original pictures
  with the actual Ratnes display. It uses this clock to reconsider the
  press and release of each jump within five ticks. A replacement has
  to rejoin the **entire** previous lifted state within 1,550 ticks.
  With projectile evidence, Sentar also compares nearby title waits
  against the animation in the first room.
* The second search starts from reset. It receives the revised observations
  and stage descriptions. It has to reproduce the original stage results
  before it can refine them. The replay and picture comparison then run
  again. Allow time for two full searches.
* The generated `measurements.json` describes every accepted search stage.
  To repeat the search from that plan, replace `--video attempt.mkv --auto`
  with `--plan attempt/measurements.json` and choose a new output directory.
  Automatic mode refuses a guide, plan, movie or saved state as input.
* A complete result has to enter the ending with the observed score,
  coin count, timer and final scroll within four pixels. Ratnes then
  records and replays the proposed RNM and checks 2 KiB of RAM against
  the lift at each completed update. Inspect `rows.csv` for the selected
  controls and local alternatives, and play back the alternate movies
  to see whole sequences producing identical emulator pictures and sound.

### Recordings with two display frames per picture

Use `--paired` when a regular capture at about 30 fps shows a game
advancing two display frames between source pictures. It is opt-in. Start
with a measurement pass, especially if the ordinary planner loses a
stationary basement exit or cannot explain 8-2.

```sh
python3 tools/sentar route game.nes --auto --paired --find-attempt \
  --video upload.mkv --measure-only -o survey
python3 tools/sentar route game.nes --auto --paired --find-attempt \
  --video upload.mkv --refine-positions --pictures -o attempt
```

This mode needs NumPy 1.20 or later on the video host. It checks for close
to two nominal NTSC updates between consecutive pictures and sustained
five-pixel background strides. It uses one clock across fades. Check
`source.json` in a survey or `report.json` → `source.paired` after a search
for the foreground counts, floor corrections and recovered swim positions.
A dropped picture or a speed change can invalidate the clock partway
through the recording. Inspect the full alignment before trusting it.

* A second streaming pass looks for warm foreground that moves against
  the registered background. A trajectory can bridge missed detections.
  In water, the direction and curvature of that trajectory help distinguish
  the swimmer from a moving obstacle. A suspect eight-pixel floor jump
  needs support from both image strips before it is removed.
* A stationary basement gets several nearby measurement phases. The real
  update sequence remains continuous across the exit. The search also
  considers climbing the vine into the upper 4-2 warp.
* In 8-2, two flight observations screen starts through a bounded search
  of up to 8,192 title updates. Each proposal uses ordinary Start and
  Select presses from reset. The lift tests the remaining sightings and
  rechecks all earlier room gates. Another plausible start can survive.
  The generated startup reaches compatible game conditions. The actual
  inputs before the recorded attempt remain unknown.
* A generated `boot` object reports the delay before the final Start and
  an optional earlier Start to leave the demo. The saved measurement
  plan can retain candidate delay numbers under `menu_delays`. A rerun
  regenerates the corresponding title sequences and scores the flights
  again. No RAM, starting movie or controller stream goes in the plan.
  The first search can take much longer than the later passes.

In a test on a 30 fps transfer, the initial search screened 7,326 generated
menu starts and scored 12 survivors on all 19 projectile observations. Two
starts tied on these sightings. Replaying the earlier rooms and looking
ahead into 8-3 helped separate them. Searching again from the saved plan
reproduced the initial 18,380 post-entry inputs through the axe. A local
Mesen replay agreed with the lift on all 2,048 bytes of CPU RAM at 22,963
completed states including reset. This checks replay consistency. It
cannot identify the player's original startup or every button press.

### Refine controls on a fixed picture grid

For an attempt the automatic solver can already finish, add one more pass.

```sh
python3 tools/sentar route game.nes --auto --find-attempt --video upload.mkv \
  --refine-positions --pictures -o improved
```

This option needs NumPy 1.20 or later on the video host. The builder and
`--plan` replay need no NumPy. Allow time for another video decode, a third
search from reset, and two independent console passes over the final RNM.
The normal two searches and their measurements remain available without
the option. Use a seekable file because Sentar checks every picture and
timestamp against the first decode.

1. Freeze the earlier audit's **fixed** display rows. At display row *j*,
   use the sprite prepared on row *j − 1*. Only score a strong, on-screen
   detection in active play at a completed update. Preserve the camera at
   observed updates, including ones without a clear pose. Partial updates
   cannot introduce an extra movement or a second opportunity to score.
2. Take a 40 × 40 source patch around each original detection. Estimate its
   background from nearby pictures in the same room, offset by measured
   scroll. Locate a blurred cartridge silhouette and align the two source
   estimates by their median displacement. Blend two thirds of the change
   in X and two fifths in Y. The replay supplies no target coordinates.
3. Where recorded audio has a usable clock, compare repeated jumps, swim
   strokes and coins in that recording. The first and last source pictures
   with fixed replay rows anchor the sound clock. A picture beyond the axe
   stays unpaired. Trial events must lie between the anchors.
   Multiple windows must agree in both directions. At least three other
   events and a strict majority must support a one-update timing proposal.
   Silence, undecodable audio, raw RGB and an override of the source frame
   rate leave only the visual search.
4. Reconsider left, right, neutral and run near disagreements, including
   a longer release and reversal over a ledge. The beam explores up to
   24 windows, keeping up to 832 candidates plus the original prefix.
   Audio can also propose a new A edge and hold duration.
   A second beam can try walking instead of a short jump. This needs at
   least five observations over eight or more updates. Both trackers must
   stay near the original ground height while the replay is at least eight
   pixels above it. An audible takeoff rules out the trial, and another
   nearby jump must agree with the sound clock. Sentar tries at most four
   such windows at width 128 or less. See `grounded_trials` for the
   proposals and `edits` for the ones that passed. All searches are bounded
   and can miss a better path.
5. Require fewer misses and lower squared error on **both** estimates.
   Keep every previously passing position within two pixels on each axis.
   Preserve the room, mode, observed camera and projectile constraints.
   A matching coin vote permits a one-update shift of its HUD transition.
   Continue with the unchanged suffix for up to 3,000 updates. Combine
   only disjoint changes that recover every byte of the old lifted state.
   Replaying the RNM must preserve the completed-update map including lag.

Inspect `positions.csv` for each source picture, display row, completed
tick, both position estimates, both replay positions and four maximum-axis
errors in pixels. `report.json` → `source.positions` gives the before/after
counts under `original` and `blended`, the remaining source picture IDs and
audio support. The final stage lists accepted intervals, exact rejoin
ticks, skipped windows and the number of changed update masks.
`before-refinement.csv` and `alignment.csv` retain the full picture audits.
The plan stores the estimates, votes and a digest of the clock. It carries
no starting movie, cartridge data or saved state.

**Read the two comparisons separately.** In a local test on a 30 fps
recording, scoring the same first candidate against the two estimates
changed the count from 4,177 to 4,264 of 4,302 pictures. Changing 63
controller masks then brought those counts to 4,195 and 4,285 respectively.
The latter still leaves 17 misses. The test started from an earlier
experimental search and exercised the refinement stage. It says nothing
about whether an arbitrary recording will reach that stage. These are
in-sample position fits. They cannot measure the fraction of original
buttons recovered, establish unique controls or authenticate a recording.

### Sparse recordings

The same command has a second solver for a common problem with older
uploads. At about 20 pictures per second the game usually updates three
times between pictures. A fast player moves seven or eight pixels in
that interval. A repeating eight-pixel floor can look stationary.

Sentar selects this solver from the picture timestamps and measured
motion. It needs regular sampling at roughly three to five NTSC display
frames per picture and a sustained run. It uses the two-warp scene
order above. This is a search for a plausible movie for that specific
cartridge and route. Irregular handheld footage, warpless runs and
other releases may need a different model.

1. Two horizontal image strips and the motion on either side can resolve
   an apparent stop. If the eight-pixel floor repeats just before a
   slowdown, the playfield must clearly favor eight pixels of movement
   over zero. If the next picture is stationary too, the previous
   strides must be seven, eight and seven, and the playfield error
   must be less than half the error for zero movement.
   Repeated long strides can establish a common
   sampling period through fades. The search estimates the first phase
   by simulating the opening acceleration. It assumes one lag row per
   scene change initially. The replay measures actual completed updates.

   At three display rows per picture, a longer gap can hide two
   movements in a row. For example, 10 and 8 pixels can look like 2
   and 0. When at least five longer strides support a regular clock,
   Sentar checks a nine-interval window around each predicted gap.
   Three ordinary sprint intervals on each side must agree on the
   half-pixel phase. A change needs a second plausible match eight
   pixels away in the floor strip, no strong contrary playfield
   evidence and a distinct picture. Sentar tracks the player again
   and discards the changes if the fitted clock moves. Affected
   scenes record `stride_repairs` as triples of picture number,
   original displacement and revised displacement. These entries
   change estimated distances only. The source frames and the
   controller clock stay intact. This use of motion on both sides
   is related to [multi-frame optical flow](https://arxiv.org/abs/2303.08340).
   Sentar directly tests the two sprint phases with the strip costs.
2. The detector links weak poses across short gaps and discounts
   stationary scenery. It looks for swimming poses separately. In 8-2
   it looks for multiple weak sightings on a plausible projectile path
   and rejects stationary hits. This follows the idea of accumulating
   evidence along a track in
   [track-before-detect](https://arxiv.org/abs/2108.00501).
3. On a recording with sound, visible takeoffs provide examples of a
   recurring sound. A contrast and consistency check decides whether
   to use it. Peaks change the cost of jump timings. The search can
   ignore a peak or jump without one. Raw RGB and silent recordings
   use the visual search. See `sound_cues` in the source metadata.
   For swimming, Sentar can also learn a repeated sound from earlier
   landings in this recording. See [Swim timing](#swim-timing).
4. Each branch is a sequence of legal controller updates simulated by
   the lift. A short motion forecast helps retain approaches to a turn.
   If the fit breaks down, Sentar can revisit a generated frontier with
   a wider beam and reserve places for different motions. It retains up
   to 24 sets of alternatives per room, keeping recent ones dense and
   spacing the older ones farther apart. On a failed path it looks for
   the first sustained disagreement in scroll, position, score or coins
   and backs up before it. A missed pickup can become fatal much later.
   The player can run into a wall without releasing Right. If carrying
   momentum through the entire room fails, Sentar can also try it from
   a frontier before the conflict. This preserves an earlier braking
   maneuver. Each trial records its starting update and strategy.
   A room exit also has to explain the start of the next room. Sentar
   can rank up to eight generated pipe exits by running a narrow beam
   up to 72 updates beyond the next room's first timer reading. This
   [rollout](https://www.mit.edu/~dimitrib/rollout.pdf) replaces a
   rough scroll forecast with the cost of the trial continuation.
   A failed preview leaves the branch available for the full search.
   The solver discards all preview inputs. If the
   next room needs a recovery or has usable swim audio, the solver can
   try a competing entrance and rank both pairs of rooms by their combined
   loss. If the cheaper pair exits at a different time and has a worse
   forecast for the third room, Sentar compares two more short rollouts.
   They end at the same observation time and replace both forecasts with
   simulated motion costs. A change of order requires two successful
   previews and an advantage of at least eight cost units. This can
   expose a missed entrance before the error affects a later countdown.
   Both paths remain available.

   A Down press can work on the update that lands on a pipe.
   The search tests those presses while still in the air, retaining
   them only if the simulated game actually enters the pipe.
   After entry the sprite can disappear while the background keeps
   moving. Two entries on the same update at identical coordinates
   can move the camera at different speeds. Sentar tests the next
   two neutral inputs before grouping entries. This is a short
   [prediction of future observations](https://proceedings.neurips.cc/paper_files/paper/2001/hash/1e4d36177d71bbb3558e43af9577d70e-Abstract.html).
   It can distinguish some hidden states, with no guarantee that a
   pair of equal predictions will stay equal. For up to 16 candidates
   per update, Sentar simulates up to 64 more updates and scores the observed
   scroll. The cost belongs to the outgoing room. It survives replacement
   of the next room's forecast. This lets a later camera movement
   distinguish equally playable exits even when Mario is hidden.
   A one-pixel discrepancy can matter if it persists throughout a
   descent. With at least six scored pictures and an average penalty
   of at least 80% of the largest nonzero penalty, the wider search
   can revisit the approach even without an earlier conflict.
   After a failure, the search can backtrack two rooms. If a competing
   entrance already has a completed next room, the solver can reuse it
   one room further back. A narrow preview alone earns no extra room.
   The limit remains six full expansions at each depth.
   These heuristics draw on [limited discrepancy beam search](https://ijcai.org/proceedings/2005/50),
   [beam search with backtracking](https://cdn.aaai.org/ICAPS/2005/ICAPS05-010.pdf)
   and [diverse beam search](https://arxiv.org/abs/1610.02424).
   The search is bounded and can miss a valid path.
   Sentar can reconsider inconsistent sprite detections when ordinary
   search fails, or when the recovered path still fits poorly and
   shows signs of background clutter. See [Occluded jumps](#occluded-jumps).
5. When launcher tracks are available, the search tests the title
   waits on up to eight early sightings. Up to four waits can survive
   within one pixel per sighting of the lowest total loss. Each must
   explain at least three sightings within four pixels. If even the
   best wait misses sightings, Sentar can fill any remaining places with
   candidates from a second comparison. This uses the truncated squared
   error from [MSAC](https://www.robots.ox.ac.uk/~vgg/publications/2000/Torr00/torr00.pdf).
   An unrelated projectile very far away and a missing projectile both
   cost 25. A wait must be within one unit per sighting of the best
   capped sum. Every sighting stays in the report. Sentar replays
   each candidate from reset, rechecks every earlier exit and searches
   the whole launcher room. A wait still has to tie or beat every
   competitor on the full set of sightings for its generated path.
   Check `phase.contenders` and `phase.selected` when several survived
   the first comparison. Exceptions to winning on raw loss appear in
   `phase.full.fallback`. A replacement must win the capped comparison
   among remaining plausible waits and pass the full agreement check.
   If any raw winner has yet to fail a room search, the replacement
   must also match a strict majority. Every remaining wait with a lower
   raw loss must have too few matches to pass confirmation. These waits
   appear in `uncorroborated`. A distant false detection can otherwise
   win over a missing object even when it matches no measured positions.
   Search exhaustion cannot establish that a different wait was impossible.
   With no track, the start remains provisional.

   A blurry missile can look like its mirror image. To infer direction
   from motion, Sentar adapts [Hough track initiation](https://pubmed.ncbi.nlm.nih.gov/20539606/).
   It adds the camera position to each sighting and tests both velocities.
   For each velocity, sightings vote for a shared starting position in
   half-pixel bins with one pixel of tolerance. Each picture gets at
   most one vote per bin. A flight without clear facing evidence needs
   at least six different pictures with gaps of at most eight updates.
   A nearby track with consistent facing takes precedence. A shorter
   track supported by facing still needs at least four observations,
   including three in sequence with gaps of at most twelve updates.
   This rejects two isolated pairs that happen to lie on one line.
   Several sightings can describe a single projectile. Treat the
   counts as position checks, not independent estimates of the wait.

   The default wait can also cause a collision before the first useful
   launcher. If a common path cannot propose a wait or all its proposals
   fail the room or confirmation, Sentar generates separate paths for the
   remaining waits once. It uses a nominal beam width of 12 or less
   (the turn heuristic can temporarily keep four times as many). It checks
   earlier gates and uses the same pose cleanup as occlusion recovery.
   This proposal step allows eight pixels of error and requires support
   from at least three sightings and half the prefix (rounded down).
   Up to four waits go to the full search. All provisional inputs are
   discarded. The final path must still pass the four-pixel check.
   `phase.early.scout` lists the cause, width and failed probes.
   Each early trial records its residuals and any hidden poses. If the
   shared path proposed only losing waits, `phase.early.common` retains
   that first ranking.
6. A stationary background offers little timing information while the
   game converts the remaining time to points. For every readable pair
   with the expected coin count and 50 points per unit of time, subtract
   the number of conversions since the first from the observed update.
   At least six distinct updates and 80% of qualifying observations must
   agree on the first conversion and scroll. A plausible flag can make
   the next room appear a whole frame rule late. Before searching that
   room, Sentar compares its predicted entrance to the first visible
   timer. If they differ by more than six updates, Sentar can try an
   alternate approach. It must reach the recorded flag score, hit the
   measured bonus on time and bring the next entrance within six
   updates. The original branch stays available. The preview uses no
   inputs from the next room.

   After the entire search, if the replay is within five
   updates, Sentar can try nearby jump presses, releases and directions
   on the approach to the pole. If necessary it can revisit the preceding
   slowdown and keep different subpixel positions, even after a long
   sprint. The search stops at the room entrance or the last projectile
   observation, whichever is later. If a short jump led
   to an extra hop, it can test a single longer jump. A detected sound
   near the last takeoff prevents removing it. A correction must hit
   the measured bonus, preserve earlier launcher evidence and rejoin
   every byte of the original lifted state before the next room starts.
   It changes controller inputs and leaves the picture clock alone.

In `report.json` inspect the `track` stage for the chosen exits, number
of expanded transitions, local trials, rejected branches and title
phase residuals. `rollouts` gives exit times, the common comparison
horizon, trial costs and the preferred index. A null cost means the
narrow beam failed. Each entry in `comparisons` lists the two exit times,
combined costs and preferred index before further backtracking.
When a third room resolves a conflict, `continuation` records the
original choice in `previous`, second exit times in `exits`, the common
horizon in `through` and the revised costs in `losses`. An unchanged
choice means the alternative failed to win by the required margin.
The `pipe_scroll` record for each pipe gives the number of subsequent
pictures scored, the largest horizontal error in pixels and their
combined cost in that search. The first picture scored is strictly
after entry. The provisional animation steps are discarded.
For flags, `flag_preview` records the predicted entrances `before` and
`after`, the measured `expected` entrance, the bonus `target` and the
number of approaches tested. For flags with timing evidence, `countdown` includes the predicted
`target`, original `before`, and `votes` out of `samples`. Different
times with no `rejoined` entry mean the mismatch remains. A successful
correction records the first tested input of the winning window, both
takeoff times, the prior award time and the rejoin update. If the
solution removes a hop, `removed_takeoff` gives its old update. Motion and
title refinement recheck the first conversion on matched countdowns.
The corresponding plan contains grouped observations
and room goals. Replaying it repeats the search, including backtracking.
The audit can shift the display clock by one **constant** offset when
scrolling pictures agree. The report records this as `display_offset`.
Local disagreements remain in `alignment.csv`.

Input ambiguity is substantial at this rate. A successful replay tests
the consequences of the generated sequence. It cannot establish which
pad the runner held between pictures, rule out edits, or determine
whether a human played the run. A failed search can also reflect a
bad detection, a timing assumption or a pruned branch.

### Occluded jumps

When a jump takes Mario above the screen, a detector can follow nearby
scenery until he returns. Each picture may look convincing in isolation.
After a failed search, Sentar tries linking detections across gaps
using dynamic programming. This
adapts the path formulation of [tracking by detection](https://vision.ics.uci.edu/papers/PirsiavashRF_CVPR_2011/PirsiavashRF_CVPR_2011.pdf)
to one player. It accounts for camera motion and caps the weight of an
individual detection. Any two compatible detections can be linked across
missing pictures. The speed bounds guide this fallback and do not change
the game simulation.

Before building the chain, Sentar checks for a sudden jump from a
coherent approach to at least eight sightings stuck to one background
location. This keeps a long false track from outvoting a shorter real
one when the player disappears into a pipe. A reachable stop, a gap
long enough to travel the distance or one isolated outlier before a
stop does not qualify. Even when a pipe is reachable, a sustained
mismatch plus this pattern triggers the same comparison. The original
result wins unless the alternative has lower loss after restoring all
the observations.

At a room entrance there may be no earlier reliable pose. Sentar tests
the height of the first detection against the simulated entrance. If it
is too far away and at least six detections stay on that piece of scenery,
the solver can try a second path without those poses. The sprint
check may already have filtered the first few matches as too far away
horizontally. By the time a match survives that check, the detected
height can look plausible. Sentar can use the earlier detections to
identify the stationary track. Only surviving matches are masked on
the second path and charged again at the end. A persistent
mismatch can trigger this comparison even for a playable flag approach.
If that trial fails, the search also looks for later breaks in the track.

The recovery search keeps the original room entry, soundtrack, counters
and scrolling. Only the pose terms outside the best chain are temporarily
ignored. If the first pass fails, a wider beam can also search the new
track. This covers a second mistake, such as a pickup between pictures,
after an early false detection. A candidate must reach the same room
goal. The solver adds back the cost of every ignored pose it passed
before comparing candidates. Look for `occlusion` in `trials` and the
source indices in `masked_pictures`. The final audit always uses the
original recording.

### When a jump outruns the entrance estimate

At a new room, a short simulation holding Right and B screens out
distant sprite matches during the first 80 updates. The simulated player
can stop at an obstacle while a jumping player continues past it. The
initial beam can then find a playable exit despite missing a visible arc.

Sentar keeps groups of at least four strong detections that this filter
rejected between two retained detections. Each consecutive pair must
pass the ordinary motion checks and span at most ten updates. The search
takes a second look only if a completed candidate passes within four
pixels horizontally and one pixel of the scroll at **every** rejected
position, with at least four vertical errors over four pixels on the
same side. A partial preview cannot trigger the check.

The `reacquire` trial scores those poses again from the same entrance.
For a non-pipe goal the solver can also compare a forward-motion trial
when the two motion estimates differ. A replacement must reach the
goal, cover the recovered positions, improve their pose cost and do at
least as well on the original score. A lower loss elsewhere cannot
excuse a worse track. The original exit remains available. Look for
`reacquired` in a room report. It lists picture numbers, the old and
new pose costs and the previous room loss. `proposal_loss` includes the
extra measurements. `loss` uses the original observations for comparison
between entrances.

### Persistent errors in the sprite position

Even a smooth track can be biased. A turn, blur or a different walk
animation can shift the best matching position by a few pixels. After
the other room searches fail, the `soft` trial uses one quarter of the
usual weight for position and facing. It keeps the full costs for
scroll, counters, control changes and sound. The game still has to reach
the required exit. Sentar adds back the omitted part of every pose cost
before ranking surviving candidates. `proposal_loss` is the temporary
cost, `pose_weight` records the search weight and `loss` gives the full
cost. A path discarded during the search can still be missed.

This use of a broader search score followed by full scoring is inspired
by [annealed particle filtering](https://www.robots.ox.ac.uk/~lav/Papers/deutscher_etal_cvpr2000/deutscher_etal_cvpr2000.pdf).
Sentar uses a deterministic beam. A silent recording can still be
searched. Look for the reason in `metadata.json` under `sound_cues`
when the optional decoder finds no usable audio.

### A short release inside a sprint

At full speed, three updates can show either seven or eight pixels
of scrolling. Each stride looks fast in isolation. If two consecutive
strides of three updates both show seven pixels, their total falls one
pixel short of the expected fifteen. This can happen during a brief
coast, or because of measurement error. It does not identify a button.

When all ordinary room trials fail on land, the `coast` trial looks for
pairs like this. Each interval must average 2.1 to 2.9 pixels per update.
Across four to twelve updates together, the scroll must fall short of
the rounded-down distance at 2.5 pixels per update. Only near those
pairs may the search release a forced sprint. It includes one observation
interval on either side and leaves other movement windows intact.

This trial doubles the beam width and temporarily gives horizontal
position one quarter weight. Height, facing, camera, HUD and sound
retain their full weight. A wider beam can discard useful paths
([Lemons et al., 2022](https://arxiv.org/abs/2204.02929)), so this
is a fallback for a failed search. It cannot displace an existing
solution. `coasting` lists the reopened updates. `horizontal_weight`
records the proposal weight. The solver restores every omitted cost
before ranking the surviving exits. It never edits the video track.

### Relative pipe timing

The soundtrack can help distinguish two otherwise similar entries. A
single sound has unknown delay relative to the picture. The interval
between repetitions cancels a constant delay. Sentar uses a separate
version of [noisy signal alignment](https://www.nist.gov/publications/alignment-noisy-signals)
when the sparse survey has usable audio.

Sentar looks near fades with time left on the HUD. It compares the
first differences of 8 kHz samples in five overlapping windows, in both
directions. It searches up to 160 ms either way, rejects competing
peaks and requires at least two consistent windows. This produces
relative offsets in `pipe_delays`. Overlapping windows are correlated.
They count as one measurement per pair of scenes. No reference audio
or controller file is needed.

Once there is a playable route, the other exits predict an entry time
for the pipe under test. At least four other exits and 70% of the
available offsets must agree within 0.32 updates of the median. A
prediction close to an integer one or two steps away can trigger a
search when the background is still misaligned. Sentar tries up to
three disjoint pairs of pipe rooms. It varies braking and acceleration
over the approach, preserves jump sounds, tests the descent and plays
through the next exit. A changed entry can require a new search of the
following room. Sentar can also improve the approach at the original
entry time if the proposed timing fails.

A candidate must match at least five descent observations without
scroll error. It must improve the outgoing scroll, preserve or improve
the next room's scroll and stay within a small pose tolerance. The
next pipe must still start on its original update. Before the next
room beyond that, every byte of the lift must agree again. Windows
with tracked projectiles are excluded. The `pipe_sound` field records
the prediction, number of supporting pairs, attempts, original and
selected times and any state rejoin. Room ranking costs describe the
earlier beam search. Inspect the two-room measurements in `attempts`
for the decision. A recurring music pattern, speed changes or an error
shared by several exits can still mislead this test.

### Swim timing

A stroke can occur while the player is rising. Looking only for a change
of vertical direction will miss these strokes. The game also uses the
stroke sound for some bounces on land. Sentar looks for falls followed
by a quick reversal, excluding ordinary jumps with an audible takeoff.
It uses up to 32 such moments **before** the water scene to estimate a
100 ms waveform from the same upload. No reference soundtrack is needed.

This adapts the iterative template alignment described in
[Alignment of Noisy Signals](https://www.nist.gov/publications/alignment-noisy-signals).
Sentar compares changes in consecutive mono samples at 8 kHz. It tests
shifts of up to 40 ms in each direction, selects a representative
snippet, then realigns and averages the matching snippets four times.
Each retained match is checked against an average of its peers. The
waveform has to recur near at least four clear underwater reversals
and cover at least 65% of those turns. If it falls short, the search
uses motion alone in the water.

Inspect `swim_sound` in the source metadata for proposal counts, support,
the sample offset `lag` and the number of visual turns with a nearby
peak. The swim room's `strokes` lists [update, correlation] observations.
Each peak gets a short timing window. One sound request can satisfy at
most one peak. Ignoring a peak or generating an inaudible stroke costs
points but remains possible. A collision can mask a sound and the music
can resemble it. A correlation is not a probability.

### Refinement on sparse recordings

After a first replay, Sentar decodes the same source again and verifies
a hash over rectified pixels and timestamps. It groups small patches
from the recording by the pose and background proposed by the replay.
It learns the median appearance of each pose on alternating blocks of
24 pictures and locates it on the other blocks. The comparison tolerates
a change in brightness. Too few usable patches disables this extra search.

An early or late jump can put the wrong pose at the center of that
search. Following the idea of separate tracking and detection in
[Tracking-Learning-Detection](https://pubmed.ncbi.nlm.nih.gov/22156098/)
and the use of competing appearances in
[i-Siam](https://openaccess.thecvf.com/content_ICCVW_2019/papers/VISDrone/Tan_i-Siam_Improving_Siamese_Tracker_with_Distractors_Suppression_and_Long-Term_Strategies_ICCVW_2019_paper.pdf),
Sentar also searches within three pixels of a strong detection from the
original video survey. It compares all available poses for this background
from the opposite blocks. A new position needs correlation of at least
0.85 and either a weak original match or an improvement over 0.10.
Only a clear winner among at least two classes, within one pixel of the
chosen location, contributes a pose penalty.

`initial-patches.json` maps each measured picture to
`[x, y, best_correlation, correlation_at_proposed_position]`. A replacement
or confident classification appends `[pose_or_null, margin, replaced]`.
The margin is between the best two classes when both are available.
The label describes the four sprite tiles and attributes. It is inferred
from appearance. An incorrect label incurs a small fixed cost and cannot
make an otherwise legal path impossible.

The refinement uses the nominal timing on regular captures with at least
128 pictures, a constant spacing of three to five rows and agreement with
the first alignment on at least 80% of pictures. This avoids fitting a delay
in the first replay. Other recordings keep the local clock, including
repeats and changes in cadence. See `patches.clock` in `initial-fit.json`.
The final alignment audit still compares the recording independently.

The `Local motion` stage first reconsiders jumps and then groups sustained
position errors into short intervals. It tries directions, running and
nearby press edges inside each interval, keeping the number of A presses
fixed during these local repairs. It scores later consequences with the
remaining inputs unchanged. This adapts an idea from
[large neighborhood search](https://ijcai.org/proceedings/2021/568) to
a single sequence. A proposed repair must preserve the transitions,
avoid changing scroll during an automatic pipe descent by more than a
pixel, keep the scroll exact on a flag and rejoin the complete prior
lift before the search limit. Look
for `motion.edits` in the stage report. It lists the changed windows
and exact rejoin points. The solver checks the earlier exits and
projectile agreement again after refining motion or the opening wait.

With at least 24 classified poses, the automatic search also revisits up
to eight intervals with repeated vertical errors of four pixels or more.
An extra beam tracks how many A button changes have been used in order,
an idea adapted from [constrained decoding](https://aclanthology.org/P17-1141/).
It can move both presses and releases by up to eight updates. It requires
exact scroll at measured points inside the window and rejects proposals
that make the local jump sound score worse. A bad scroll reading can
eliminate this extra proposal. The earlier path remains available.
`motion.arc_trials`, `motion.sound_vetoes` and the `ordered_edges` field
of an accepted edit describe this search.

### Several jumps can share one error

Braking just before takeoff can change the direction of a whole jump.
Two paths may reach the same height on landing while retaining different
fractional positions or different walk animations. A short repair can
fail because the complete state will only agree after several more jumps.

Sentar can reopen up to three dry pipe approaches with at least three
jumps and a cluster of at least five strong pose conflicts. It searches
up to 540 updates before entry. This is another use of
[large neighborhood search](https://proceedings.neurips.cc/paper_files/paper/2020/hash/e769e03a9d329b2e864b4bf4ff54ff39-Abstract.html).
The start and exit times, A press onsets and sound requests stay fixed.
The search varies horizontal motion and can move releases by up to six
updates. It reserves one fifth of a 192-state beam for paths close to
the original motion. That keeps a way back to a playable continuation
when a locally better pose leads into a wall.

Sometimes the trouble started with a much earlier brake. A failed
window can reopen once at the preceding Left press, with 44 updates of
lead-in and the same 540-update cap. This time only the reserved fifth
of the beam favors motion near the first solution. The rest can follow
the observations without a distance penalty to the old path. The
projectile exclusions, rejoin budget and final acceptance test still
apply. The retry stores the first attempt in `previous`. A successful
initial repair is left alone.

The proximity score only changes which states survive. A replacement
must improve the original motion cost by at least 12, reach the same
exit on time and never increase any measured scroll residual. The
unchanged continuation must rejoin every byte of the old lift within
200 updates and before the next active room. Windows containing
projectile measurements are excluded. The `jump_chains` entries
record the attempted interval, last allowed rejoin, number of paths
arriving or the update where search ran out of paths. Accepted trials
also include the costs and the exact rejoin time.

A lower motion cost can identify the direction of a jump more reliably
than the preceding taps. It does not guarantee more correct button masks.

### A sprint can hide an earlier mistake

Two paths at full speed can have the same screen coordinates for
hundreds of updates. If their positions differ by a fraction of a pixel,
they may reach the flag differently. Moving just the last jump can fix
its height but spoil the measured countdown.

With pose labels and a jump sound, Sentar checks for a final jump where
the takeoff differs from the sound by at least 0.65 updates and two or
more strong sightings miss the expected height by at least three pixels.
It can revisit the last slowdown, trying different directions while
keeping the A schedule there. It saves the best approach in each
fractional position and speed group. This uses ideas from
[MAP-Elites](https://arxiv.org/abs/1504.04909) and
[ancestor sampling](https://arxiv.org/abs/1401.0604) in a deterministic
search. The grouping only selects paths to try. It cannot prove that a
discarded path has the same future.

For up to 32 approaches the search keeps the intervening sprint inputs
unchanged. On that stretch, the simulated sprite list, HUD fields,
camera, mode and sound request must match the prior replay on every
update, even between recorded pictures. Each measured projectile
position is checked again. Sightings in a window where controls would
change exclude the proposal. The new jump must reach the same flag
award on the same update, hit the measured bonus and scroll, lower
the motion cost and rejoin the entire lift before the next room. See
`sprints` in the refinement report for the number of distinct arrivals,
the costs and any accepted change. The rest of the replay still needs
verification from power-on.

### Underwater refinement

Sentar first tries both states of A throughout the swim, with other
buttons fixed. This can add or remove a press. A press and a game
sound request are separate events. They can disagree even when the
replay matches the recording well.

If the first search finds no improvement, a second search can use the
order of the existing presses. It runs only when the replay has stroke
sounds and each one corresponds to an A press. Each press gets one
slot. A strong sound allows a small timing shift within its slot.
Silent presses and those with weak cues keep their original times.
This follows ideas from [aligning an ordered list of actions to
video](https://arxiv.org/abs/1610.02237) and [constrained beam
search](https://aclanthology.org/P17-1141.pdf). The order comes from the
first replay and may itself be wrong.

Near a stroke the second search can change horizontal direction or
coast while holding B. It keeps the original path available and
reserves some candidates for similar speed and fractional position.
These preferences guide pruning. They do not count as image evidence.
A final check tries removing a new isolated reversal or replacing it
with a brief release of Right while preserving the sound requests.

Both passes need enough image patches. A change must lower the combined
cost, make neither motion nor sound worse and rejoin the complete
lifted state before the next room. In the `swim` report, `exhausted`
marks where the first search ran out of paths. If present, `ordered`
says whether the second search accepted a change. Each `coasts` entry
gives the original reversal update, first coast update and length
(zero for no coast). Compare presses, requests, costs and `rejoined`
against a fresh replay.

The first replay guides the primary patch search within ±10 horizontal
and ±14 vertical pixels. Its alignment and pose labels can be wrong. Correlation
is a measure of fit to this video. A high value does not identify a
unique input or provide a probability of accuracy.

### Check the fit to the recording

Open `alignment.csv` alongside `rows.csv`. The former has **one line per
selected recording picture**, including holds and unmatched tails. The
latter has **one line per emulated display frame**, including frames
between observations. Both indices start at zero. For example, given
`--skip 500`, look for picture 500 in the first file and follow its
`row` to the second. The buttons are a candidate for that emulator row.
The picture can reflect earlier input.

| Column | How to read it |
| --- | --- |
| `picture`, `nominal`, `offset` | Input index, expected replay row on the recording clock and selected row minus that prediction. The first displayed 400 in 1-1 anchors the clock. |
| `row`, `rgb_row`, `local_best` | Two monotone fits and a local check. The first uses colour, HUD and pose. The second omits HUD and pose. The third picks the cheapest colour match without regard to neighbouring times. |
| `fixed_row`, `fixed_pose_error` | Rounded recording clock after the global fit. No local search. A missing row stays blank outside the movie. |
| `error`, `repeat` | Mean colour difference per channel at the selected row, capped at 320 per RGB triplet. A repeat means the entire rectified RGB picture was identical to the previous one. |
| `candidates`, `gap` | Replay rows within 0.6 cost units of the best complete path if forced at this picture. The gap gives the extra cost of the cheapest path that changes this pairing. Blank if no such path exists. |
| `x`, `y`, `replay_x`, `replay_y` | Screen coordinates in NES pixels. The replay uses sprite memory prepared in the preceding frame. |
| `dx`, `dy`, `pose_error`, `rgb_pose_error` | Signed replay minus observed position, then the larger absolute error on each alignment. Only strong detections during normal play count. Blank means unscored. |
| `source_*`, `replay_*`, `hud_diff`, `rgb_hud_diff` | World and level (`w`), coins (`c`), score (`s`) and timer (`t`). The replay reads the displayed tiles. −1 means unreadable. Differences include a legible source value with an unreadable replay. |
| `rgb_replay_*`, `fixed_replay_*`, `fixed_hud_diff` | The same replay readings with colour-only alignment and with no local alignment. |
| `flags` | Position error above four pixels, disagreement on facing or counters, a clock offset of at least six frames, or a picture outside the replay. |

The comparison samples 4,440 playfield pixels per picture, fitting a
colour table and a small fixed translation per scene. The timing search
stays within ten frames of the rounded clock. It can hold or skip replay
rows with a cadence penalty. The costs are heuristic. Near ties are
timing alternatives, distinct from interchangeable buttons. Neither
the registration nor the four-pixel count is an independent test of
accuracy. Both the route and the clock use evidence from this clip.

An alignment that rewards matching counters can hide an early or late
event. Compare all three entries in `hud_checks` under each alignment
report. `aligned` uses all cues, `colour` omits explicit counters and
poses when selecting nearby rows, and `fixed` makes no local timing
adjustments. Each reports `different` out of `both_readable` fields,
including a breakdown by field. An unreadable replay given a readable
source counts under `replay_unreadable`. `outside` counts pictures
without a corresponding row. These are fit diagnostics on the same
evidence that guided the search. None estimates the fraction of button
presses recovered.

Compare `initial-alignment.csv` with the final CSV. In `report.json`,
`source.initial` and `source.alignment` give the corresponding coverage,
position errors and counter disagreements. `source.initial.opening` ranks
waits within 20 ticks of the winning phase that have the same title
duration and rejoin the full lift early. Each trial uses the best sampled
colour match within four rows for each opening picture. Tied screen hashes
mean the rendered opening cannot distinguish those starts. Inspect both
passes and the original frames before interpreting any discrepancy.

### Check timing separately

Use the same trimmed clip with the saved pictures and the camera calibration.

```sh
python3 tools/sentar continuity attempt.mkv --route attempt -o timing
```

This check uses no controller inputs or fitted frame pairings. It compares
playfield contrast against every replay row within 120 frames of the
nominal clock, then compares soundtrack peaks on a separate clock.
`pictures.csv` preserves timestamps, decoded YUV420p hashes and local
matches. `contrast.u16.gz` contains 241 little-endian 16-bit scores per
picture, scaled by 10,000 in increasing row order. The center is the
nearest nominal row. Scores of at least 0.45 with a margin of 0.02 over
rows six or more frames away qualify unless at the search boundary.

`windows.json` compares the two and five seconds on either side of
each tested boundary. `continuity.json` records coverage and observations
for review. A missing signal can mean an ambiguous or silent window.
The clocks share the same proposed replay. They cannot certify authenticity.
Omit `--route` to inspect a video alone. Add `--region hand=X,Y,W,H`
to measure movement in an inset. `--first-picture N` labels a trimmed
clip with original picture numbers. It does not seek.

### Limits of this search

This is an experimental, hand-designed search for one fast small-Mario
route. It was developed on a fixed-camera TV capture at 30 fps. The
planner expects the 1-1 coin room, both warp zones, a slide in 8-1, a
stop before the 8-2 flag and the castle wall jump and reversal. The
movement models and timing windows encode those assumptions. There are
no embedded controller sequences, frame numbers from a specific video,
reference movies or checkpoint states. Other strategies, dropped fields,
illegible digits, PAL timing, a camera move or a different game revision
can defeat the search. Use a guided search when the assumptions fail.

The recording constrains a possible input history. The RAM in the
bundle belongs to that simulation. The hidden state of the original
console generally cannot be determined uniquely from video. Neither a
failed search nor a candidate with unusual inputs establishes cheating.

## Try the automatic opening

Start with the first picture showing 400 in 1-1. For a 30 fps recording whose
first such frame is 920, this selects about five seconds.

```sh
python3 tools/sentar route game.nes --video run.mp4 --skip 920 --frames 156 \
  --crop 0,0,768,720 --pictures --states --probe 2 -o opening
```

The crop is an example. Replace it with the gameplay rectangle in your file.
For a fixed camera, replace the crop with `--locate-screen` to find and
straighten the TV using just the opening picture and the cartridge.
Use `--corners` for a perspective view, or `--raw --fps 30` with already
rectified 256×240 RGB24 pictures. With compressed video the default uses
presentation timestamps. Raw input defaults to one picture per emulated
frame. An emulator capture with exact frame cadence can use `--fps native`.
Check the resulting pictures even if all RAM checks pass.

### Find the TV in a stream

For an already trimmed recording, try this on the first 156 pictures.
Node.js is required on the video host. No npm packages are needed.

```sh
python3 tools/sentar route game.nes --video stream.mkv --locate-screen \
  --frames 156 --pictures -o opening-tv
```

Use `--measure-only` to skip search and save detections for a longer clip.
You can also pass `--locate-screen` with a guide that omits `crt`. The
first selected picture must show the opening of 1-1 with the HUD and
terrain visible. A crop, perspective correction or manual CRT calibration
replaces the automatic camera fit.

Sentar finds the sky, renders the opening on the supplied cartridge and
matches the HUD, hills and cloud. It refines a smooth cubic map using
local correlations. `camera.json` records the fitted `crt`, the initial sky
rectangle and the number of retained matches per quadrant (top left, top
right, bottom left, bottom right). Patches overlap. Counts describe the fit
and do not measure independent accuracy. Inspect the rectified `opening.ppm`
especially near the middle, where blank sky leaves little texture for
calibration. A moving camera, overlays, a different opening or a large
blue background outside the game can defeat the fit.

### Opening search limits

The opening detector looks for small Mario and ground scroll in 1-1. A
contrast detector helps with dark TV pictures. A short sprint on the same
cartridge estimates the movement of the camera, with at most four ticks of
correction to the recording clock. A repeated picture can map to the same
tick. The search assumes forward running, broadens the possible controls
near the first pipe, and renders an extra row so the final measured sprite
can be displayed. The opening-only path is limited to the first 501 nominal
NTSC pictures. Waiting, a different route, a different character size or a
poor camera fit can require different measurements.

For the repository builder, put `--builder` on the command and use a ROM path
already inside its sandbox. The host transfers the measurement plan. To
select a particular build use `--ratnes /work/build/ratnes-fast` if available.

## Measure a guided TV recording

`--guide` adds a detector for longer clips and recordings of a curved screen.
It requires Node.js on the video host. No npm packages are needed. The
builder still runs only the Python helper, Ratnes and the lift. A separate
calibration from the same cartridge learns small-player poses with a few
constant controls in the first room. The detector extracts the font from
that cartridge too. The route starts over at power-on.

### First look at a clip

For a clip with at least 150 pictures, save this as `camera.json`.

```json
{"version": 1, "frames": 150}
```

```sh
python3 tools/sentar route game.nes --video run.mp4 --skip 920 \
  --guide camera.json --measure-only -o detected
```

Use a crop or corners as needed. The detector will otherwise see the whole
picture. `origin` labels the first selected picture in the guide and defaults
to zero. For a cut from a longer recording, `origin` can be 920 even when
`--skip` is zero. Only `--skip` discards decoded frames.

Inspect `features.jsonl.gz`, which contains one JSON record per source
picture, including pictures discarded by the search. `i` is the label.
`seconds` is relative to the first picture, or null for native rate.
`source.json` records the first timestamp and digests for the rectified
pictures, timing and templates. Save a separate digest of the source
file for provenance.

* `pose` ranks up to five [x, y, template, strength, facing] candidates.
  Template numbers refer to calibration order. Facing is the right-facing
  score minus the left-facing score. Strength is a correlation score,
  without a probabilistic interpretation.
* `main` and `bottom` give motion costs at shifts from −2 through +16 pixels.
  The lowest cost suggests a scroll increment. Static floors can be
  uninformative. A single bad shift can offset all later positions until
  the next landmark.
* `hud` contains ten template scores per digit for score (`s`), coins
  (`c`), world and level (`w`) and time (`t`). The selected numbers in the
  plan require each digit to reach 630 with a margin of 33. Keep the
  raw scores to check fades, bloom and confusing shapes.

### Add a search

The following guide illustrates an opening at 30 fps. The clock assumes
two completed updates between pictures. Check it against the source,
particularly at stalls and transitions. It is just an example.

```json
{
  "version": 1, "origin": 920, "frames": 150, "stride": 2,
  "groups": {
    "opening": {
      "span": [920, 1069], "ticks": [[920, 1]], "scroll": [[920, 0]],
      "offsets": [[920, 0.5, 0.5]], "floor": 650
    }
  },
  "stages": [
    {"name": "first room", "method": "beam", "mode": "opening",
     "observations": "opening", "width": 64, "end": 300}
  ]
}
```

```sh
python3 tools/sentar route game.nes --video run.mp4 --skip 920 \
  --guide opening.json --states --pictures --probe 2 -o search
```

The guided search saves the guide, detections, measured plan and replay.
With `--measure-only`, a complete guide also writes `measurements.json`.
A guide chooses the clock, eligible detections and search windows. It can
be sensitive to the recording, decoder and route. Keep the guide with the
result and disclose any adjustments made after watching the replay.

The optional `boot` and `stages` have the same meaning as in a plan below.
Each group provides a span of source pictures, inclusive at both ends.
Its sparse annotations are ordered by source picture.

| Setting | Effect |
| --- | --- |
| `ticks` | [picture, tick] resets the clock. By default tick 1 is at `origin`. Each picture adds `stride` ticks (default 2). For a repeated picture the new tick can equal the previous one. Source PTS are recorded separately. |
| `scroll` | [picture, pixels] sets an absolute landmark. Following pictures add the measured shift in `track` (`bottom` or `main`). −1 masks scroll until a new landmark. Scroll starts masked. |
| `offsets` | [picture, dx, dy] subtracts a residual calibration offset of at most four pixels per axis from this and later poses. |
| `floor`, `hide` | Mask poses weaker than the threshold, or in any listed [first, last] span. |
| `select` | [picture, window, rank] uses a specific detection. Rank starts at 0. The default is the first in `full`. A missing explicit alternative fails the search. |

For small or partly obscured sprites, an optional top-level `windows`
list enables a second pass within a box. For example,
`[["ledge", 950, 961, 48, 24, 84, 89]]` adds `boxes.ledge` at pictures
950 to 961. The box limits the scan for the top-left of the sprite in
rectified NES coordinates, starting at (48, 24) with x < 84 and y ≤ 89.
The local refinement can move the match up to three more pixels.

### Curved screens

If the corners line up but the middle bows out, replace the crop options
with a top-level `crt` object. This example is an undistorted 768×720
rectangle at (100, 0). Supply your own calibration for a curved TV.

```json
{
  "box": [100, 0, 868, 720],
  "model": [[484,384,0,0,0,0,0,0,0,0], [360,0,360,0,0,0,0,0,0,0]]
}
```

`box` is [left, top, right, bottom] in the camera picture, excluding the
last two bounds. The two coefficient rows predict source x and y from
rectified coordinates. Normalize each screen point to u = (x − 128)/128
and v = (y − 120)/120, then take the dot product of each row with
[1, u, v, uv, u², v², u³, u²v, uv², v³]. Fit the rows to visible screen
landmarks distributed across the image. A plane needs only the first
three terms. The decoder uses a fixed camera, BT.601 conversion, 3×
oversampling and an area reduction to 256×240. Recalibrate after a camera
move. This operation does not remove scanline artifacts or restore lost
pictures.

## Search longer sections

The opening command writes `measurements.json`. Use the same file to repeat
the search, examine the timing choices or add more stages.

```sh
python3 tools/sentar route game.nes --plan opening/measurements.json \
  --states --pictures --lift-probe 6 --probe 2 -o audited
```

The plan is JSON. It consists of `version` (1), `boot` (neutral ticks before
Start), `observations` (named arrays of measurements), and `stages` (an
ordered list). This minimal example illustrates the units and field order.

```json
{
  "version": 1,
  "boot": 26,
  "observations": {
    "start": [
      [920, 1, 40, 193, 0, 0, 0, 400, 1000, 0],
      [921, 3, 40, 193, 0, 0, 0, 400, 1000, 0]
    ]
  },
  "stages": [
    {"name": "first room", "method": "beam", "mode": "opening",
     "observations": "start", "width": 64, "end": 4}
  ]
}
```

Each observation holds the following numbers in order.

| Field | Meaning |
| --- | --- |
| Source picture | Zero-based index in the nominated video |
| Tick | Estimated completed game update, with tick 0 at entry to the first room |
| X, Y | Top left of the prepared player sprite in NES pixels |
| Scroll | Horizontal camera position, negative if missing |
| Coins, score, timer | Readings from the HUD, each negative if missing |
| Strength | Pose confidence in detector units, negative to mask the pose |
| Facing | Right minus left template score, zero for no preference |

These observations can come from a detector or an analyst. Record the
crop, clock anchors, any corrections, unreadable intervals and the source
digest with the plan. A guided run depends on those choices. Keeping a
separate set of observations out of the search helps test the result.

Every stage has a descriptive `name` and a `method`. By default it follows
the previous stage. An optional `through` keeps a prefix of the path already
found, counted in ticks after room entry. This permits a local retry before
a collision or a doorway. The path up to the retry always comes from this
search. A score in the table below is the displayed points value.

| Method | Search and required fields |
| --- | --- |
| `beam` | Branch one tick at a time with `observations`, `width` and inclusive `end`. |
| `pole` | Revisit a staircase jump and branch at the flag base. Use `observations`, `score`, and optionally `timer`, `contact` or `reach`. |
| `warp` | Search the lower warp room from a prefix before takeoff. Set `observations`, `take`, `reverse`, expected landing tick `land`, latest entry tick `end` and source picture range `crop`. |
| `upper` | Search upper warp platforms with `observations`, `reverse`, hidden tick range `hidden` and one-based target `world`. |
| `clip` | Search a low ceiling using `take`, `reverse`, `end`, target `scroll`, maximum `coins` and minimum world coordinate `min_x`. Optional `screen_x` searches releases after braking to line up the player as well as the camera. With `screen_x`, set `backwards` to `true` for a jump facing left. |
| `pipe` | Revisit the last jump to preserve `destination` through a pipe. Supply `end` (target entry tick) and `scroll` just before entry. |
| `short` | Search a short jump in `take` and a descending pipe entry. |
| `phase` | Test title delays in `delays` using projectile `marks` of the form [tick, signed velocity, screen Y, world X]. Replay the generated prefix at the selected delay. |
| `start` | Rank compatible waits from `scores` pairs [delay, opening colour error]. Require the same title duration and exact lifted-state convergence at tick `end`. |
| `landing` | Begin just before a jump from rest. Search a second launch near tick `second` and require mode 5 at `contact` and `score` at `end`. Use `observations` to rank the surviving paths. |
| `retime` | Reconsider each A press that caused a jump in the generated route. Use `observations`, optionally `reach`, `settle` and `motion`. A motion search may include `poses` as unique [picture, 16 lowercase hex digits] pairs for supported measurements. |

The optional `retime` pass works well after registering a first replay
against the recording. Each start and release can move by up to `reach`
ticks (default 3, maximum 8). The initial pass keeps nearby presses separate
and leaves every other button unchanged. Setting `motion` to `true` then
adds the joint repairs described above. New paths compete on pose,
scroll, score and coins with a small penalty for changing timing. Each
one must rejoin the original lifted state within `settle` ticks of the
original launch (default 360, maximum 2000). Some improving candidates
can be pruned for cost. `edits` in the stage report lists the old press
and release, the replacement press and release, number of simulated
ticks through rejoin, and the old and new costs in that window.
Releases are exclusive. A complete lift rejoin can still leave a
different APU or PPU state. Compare the new uninterrupted playback
with the source before adopting it.

Timing ranges are inclusive pairs. The stages implement particular route
hypotheses for this cartridge. A failed search can mean the window or
hypothesis is wrong. It does not establish impossibility.

Beam modes are `opening`, `run` (default), `score`, `castle` and `swim`.
The latter two handle wrapping castle scroll. The swim search keeps
fractional movement and stroke timing when choosing which states to retain.
`offset` shifts the observation ticks and end. Within the stage, `windows`
contains [first, last, pool] entries in the unshifted clock. The pools are
`BASE` (run and jump), `ACCEL` (also brake and release), `WALK`,
`ENTER` (also try Down) and `IDLE`. All exclude simultaneous opposites.
Optional `facing` specifies a penalty for a clear sprite flip mismatch.

Additional soft constraints are available for guided retries.

* `goals` rewards engine modes with [first, last, mode, reward].
* `expect` uses [first, last, field, value, penalty]. The read-only fields
  are `state`, `face`, `speed`, `y`, `screen_x` and `destination`.
* `coin_after` with `coins`, or `points_after` with `points` and optional
  `points_stop`, biases the search toward a HUD reading. HUD observations
  are retained for review. The beam does not enforce every digit by default.
* `destination` favors a pipe destination. `turn` gives earliest brake,
  latest brake and release tick with `dest` as the room target.
* `register` requests the automatic opening clock fit on the first stage.

## What was verified

An SMB lift step is a completed interrupt handler. A Ratnes display row
can land in the middle of one. Sentar holds the same input across such
rows, compares **all 2,048 RAM bytes** at completion, then checks the
completed states again while playing the saved RNM from power-on.
Those comparisons establish internal consistency of this candidate.
The camera never measured all those bytes.

| Output | How to read it |
| --- | --- |
| `replay.rnm` | Recovered movie including synthetic startup, P1 only. |
| `report.json` | Search stages, clock and digests. In direct-video mode it includes per-picture RGB errors after cropping and registration. |
| `rows.csv` | One row per displayed frame, zero-based. Blank tick cells mark reset lead-in or partial updates. Button order is `RLDUTSBA`. |
| `ram.bin` | 2,048 bytes after each row at byte offset 2048 × row. Treat the RAM on partial updates as transient. |
| `replay.wav` | Ratnes output, mono signed 16-bit 48 kHz. CSV sample limits are half-open. |
| `states.bin` | With `--states`, complete serialized Ratnes states. Extract one using the offset and length from the CSV and use the same build. A restored pipe starts a fresh output resampler. |
| `screens.idx.gz` and `palette.rgb` | With `--pictures`, sequential 256×240 indexed pictures and the RGB lookup table. |
| `lift.json.gz` | With `--lift-probe N`, per-tick substitutions, alternative hold lengths and whole press removals, starting at tick 1. |
| `alternate-*.rnm` | Only combined variants that passed a separate power-on picture and audio comparison on every row. |

The lift probe tests 144 masks per step including the original. Each
substitution keeps subsequent inputs fixed. It must reproduce the sprite
table, camera, HUD memory and engine mode at intermediate ticks and rejoin
the entire lifted state within N ticks. The lift omits the PPU and APU.

The full-console `--probe N` tests individual button flips from the same
saved machine. It requires equal pictures, audio and final serialized
state over up to N rows, truncated at the movie end. `interchangeable_bits`
shows those local flips. A blank means untested. Dots mean no passing flip
under this test. Combining arbitrary flips can fail. Sentar also tries
disjoint edits and a sequence with fewer short pulses, then checks each
complete alternate against the original replay from reset, including audio.

### How long was a button held?

A movie with many extra taps can establish ambiguity, but what if all
the presses and releases were already known in order? Sentar takes the
ordered list of button combinations from its own candidate and varies
only the boundary times. This separates action order from timing as in
[video alignment from action transcripts](https://arxiv.org/abs/1610.02237).
It uses direct simulation and weighted interval scheduling.

```sh
python3 tools/sentar route game.nes --plan measurements.json --lift-probe 24 --probe 2 -o comparison
```

With `--lift-probe N`, each boundary in active play can move up to N
completed updates into an adjacent hold. Only the two neighboring
combinations are allowed. Shortening a single hold leaves at least two
updates. A shifted boundary may fall in an automatic movement or room
transition. The lift must preserve the screen fields and sound request
and rejoin byte for byte within N further updates. The results go into `lift.json.gz`.

* `holds.bounds` lists triples of the original one-based update of a
  change, its signed displacement and the update at full rejoin.
* `holds.selected` lists pairs of update and displacement. These moves
  maximize changed masks among tested windows with disjoint rejoin
  intervals and at least one unchanged input separating them.
  `holds.changed` counts modified gameplay updates.

The lift cannot see sub-frame sound timing. When both probe options
are set, Sentar maps the proposals onto display rows, including lag.
It compares the pictures, audio and ending state of each window after
restoring the same starting state for both paths. It schedules passing
moves again and tries the resulting RNM from power-on. Only a complete
match is saved. Local sound equality alone is insufficient because
restoring a state resets the audio resampler.

`report.json` includes `probes.holds` when there were proposals. Its
`selected` pairs use zero-based display rows and signed row shifts. A
`movie_sha256` identifies the certified alternative among
`alternatives`. If that digest is absent, the local tests have supplied
no independently verified movie with shifted holds.

### Can a whole button press be removed?

In the same command, `--lift-probe N` also tests each continuous press
of a single button across the gameplay sequence, including transitions.
For example, clearing B from Right+B, Right+B+A, B leaves Right,
Right+A, neutral. A change to one button never clears a neighboring
press. The lift checks the screen fields and sound request throughout
the edit. Its complete state must rejoin by N updates after the last
changed mask. A press that leaves no trace in the first update may
still matter later.

* In `lift.json.gz`, `erasures.tested` counts whole presses tried.
  `erasures.proposals` lists the first and last changed updates, the
  rejoin update and the button bit. Updates are one-based and inclusive.
* With both probe options, Sentar attempts all passing deletions together
  in a separate RNM. Proposals can overlap. If a picture or PCM sample
  changes, the next attempt excludes proposals whose edit or rejoin
  interval covers that row. This is a search heuristic. A discrepancy
  can originate earlier. The search stops after four trials, on an
  unexplained mismatch, or when no edits remain.
* `report.json` records these attempts in `probes.erasures` when there
  are proposals. The intervals in `conflicts[].overlapping` and
  `selected` use zero-based display rows including lag. The first row
  is inclusive. The ends of the edit and rejoin are exclusive. The
  fourth field is the same button bit. Only a full power-on replay with
  identical pictures and PCM can set `movie_sha256` and `selected`.

The primary replay is unchanged. Even a completely removable press
could have been held on the physical controller.

**No missing alternative proves a unique press.** A valid movie can
contain one-frame taps that were unnecessary. A movie reaching the same
finish can also diverge from the recording in the middle. Inspect the
video, score, timer, movement and sound separately before drawing any
conclusion about a run.
