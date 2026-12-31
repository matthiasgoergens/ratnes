# What was run

[README.md](README.md) says what each result covers. The programs in Rattle are built without proofs.

## The checks

Run on 2026-12-30: `prefix` and `route` on a Mac, the others on the builder. The bounds are those that this folder had first
found with a processor, sets and console rules of its own, before it was moved onto `tools/kit`. `ends` is a measurement, as
dot-offset/get-first/alignment; the table of checks expects it since then.

```text
passed   route      mode_calls=22 camera=2496 setup=14 live=376 death=544 after_load=3430 frames=3639
passed   replay     start=64 end=6262 text=6332 frames=6199 clocks=2215311840
passed   ordinary   start=64 end=4952 text=5022 frames=4889 clocks=1747162380
passed   jump       start=64 end=2918 text=2989 frames=2855 clocks=1020279936
measured phases     tried=24 ends=0/0/0 0/0/1 0/0/2 0/0/3 0/1/0 0/1/1 0/1/2 0/1/3 2/0/0 2/0/1
passed   trace      camera=2496 init=5235 setup=14 live=470 death=544 nmi=13 sprite=20315 hit=23964 wait=28376 ram=5ad16a95e99894c9
passed   openings   openings=6 starts=54
passed   prefix     frames=222 power_on=270 first_input=210 states=118027
```

The checks also have to object when the game is changed. With one byte altered so that play starts in the ending's mode, `prefix`
refused it at the two places that stage 9 comes to within 212 frames; two others lie on ways that aren't reached by then. It
refused a changed loop at each of the two waits, and `route` refused a boss that dies after 9 hits or into another mode.

`replay` on its own prints the time as `0:01:43.146`, from the first Start to the ending. The hash of the RAM in all 6,400
frames is `5ad16a95e99894c998e830d0e0c42d56248e31c2f42cc0947191e9c6ddea272f`; `trace` compares the start of it.

## Searches by trial

These are samples. The first ones, below, looked at stage 9 and found no early ending. A later one found the jump from
stage 3, so a search without a result says little.

A stress search used a local extension of `tools/clocked`. It first simulated 5,807,503 frames across nine stage openings.
The final stage-9 sample was then enlarged by 2,652,179 frames.

```text
stage=9 max_before=26781 f=1789 max_wait=29528 f=2060 late=53 unusual=0 errors=0 frames=5807503 cpu=110.71s
stage=9 max_before=24829 f=2063 max_wait=29703 f=1896 late=8 unusual=0 errors=0 frames=2652179 cpu=40.96s
```

The second search's eight late cases were in `$DF61..$DF66`, the sprite wait.
Two cases were replayed on ratnes through ten more frames. Both stayed in
ordinary gameplay mode `$0B`.

For a stage-9 state at frame 2120 whose next update returned near the
vertical blank, a search tested all 65,536 pairs of held controller
bytes on the next frame. Its final output was

```text
root 2121 pc=c069 mode=b
best=29750 pad=1d02 late=0 end=0 dispatch=0
```

This exhaustive one-frame check applies to that one reached state only.
Inputs that change during the frame and other earlier histories remain open.

## The jump from stage 3

Found and replayed on 2026-12-30 with a simulator in C that counts every cycle. It isn't in the repository; what counts is the
replay. The simulator and `ratnes` had the same RAM in every frame up to the jump, but for one byte in frame 2,917.

- The capture of the run on `ratnes` and the one on Mesen 2.1.1, started with `ratnes`'s clocks, agree from Start to the
  ending in all of RAM outside the stack page.
- Of 14 candidates from the simulator that were tried on Mesen in that way, five reached the ending and nine didn't.
- On `ratnes` the program stops in frame 3,175, after the last text in frame 2,989. The picture stays the same, checked up to
  frame 3,290. The ordinary run goes on for at least 1,500 frames after its end.
- With Mesen's own start none of them did. FCEUmm and QuickNES don't get there with this run either.

## Open

- A shorter run. A search for one that jumps about 1,000 frames earlier has found nothing that works yet.
- A jump that works at every power-on phase, or from Mesen's own start, and one after which the program doesn't stop.
- The jump without the stage select, and any test on a console.
- A bound for all inputs above 222, and a proof of any of the bounds. No proof was run for this folder, and no proved crate was
  changed.
