# The tools

`ratnes` and the checkers in `crates/` are proved. What is here is not, except for the proofs that some folders name; it
is tested against them.

## Looking at a game

Start at [Analysing any NES game](../docs/toolkit.md). It says which tool answers which question.

| Folder | What it is for |
|---|---|
| `kit` | The base of all the others: opcodes, images, boards, movies, profiles, listings, the machine on sets of bytes, and the runner for the checks in [`games`](../games/README.md) |
| `clocked` | What the RAM holds in each frame of a run, exact to the cycle and fast (C) |
| `banked` | Trying very many inputs, with the program translated to C |
| `writers` | Which addresses each store in a program can reach |
| `lift`, `liftcheck` | Lower bounds that hold for all inputs, as certificates for the proved checkers: [lift.md](../docs/lift.md), [optimality.md](../docs/optimality.md) |

## Movies, videos and times

| Folder | What it is for |
|---|---|
| `movie` | Converts BizHawk movies |
| `play`, `video`, `clip.sh` | Playing in a window or a browser, and clips: [play](play/README.md), [video](../docs/video.md) |
| `speedrun` | Judging a run by the rules of a category: [speedrun.md](../docs/speedrun.md) |
| `sentar` | Finding the inputs of a run from a recording: [sentar](sentar/README.md) |
| `poster`, `docs` | The poster and the pages about `sentar` |

## Checking the emulator

| Folder | What it is for |
|---|---|
| `compare` | Against other emulators and recorded traces: [compare.md](../docs/compare.md) |
| `cpucheck`, `ppucheck`, `apucheck`, `cartcheck`, `statecheck` | Programs that drive one crate each, for the tests |
| `boards`, `pin` | Headers against the NES 2.0 database, and which timing constants a test pins: [pinning.md](../docs/pinning.md) |
| `matrix.sh`, `fetch-test-roms.sh` | The hardware test ROMs: [test-roms.md](../docs/test-roms.md) |
| `bench`, `profile` | Speed, and what the optimizer is told about it |

## Building and proving

| File | What it is for |
|---|---|
| `builder.sh`, `sandbox.sh` | Compiling and testing on the shared Linux builder |
| `prove.sh`, `trial.py`, `proof_cache.py` | The proofs: [proving.md](../docs/proving.md) |
| `lean` | The export to Lean: [lean.md](../docs/lean.md) |
| `rattle-source.sh`, `preview-toolchain.sh` | The compiler and its source |
| `status.py`, `test_parallel.py` | The figures on the status pages, and the tests side by side |
