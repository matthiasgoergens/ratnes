"""Who agrees with whom: runs single tests in several emulators and compares what they leave behind.

    disagree.py run cpu|ppu|oam|bus ANSWERS.txt [--mesen PATH] [--core NAME=PATH]... [--jobs N] [--only PART]...
    disagree.py show cpu|ppu|oam|bus ANSWERS.txt [--all]

`run` adds the tests that ANSWERS.txt doesn't have yet. `show` sorts them by who gives the same bytes. A test that everybody fails in
the same way deserves the closest look: either all of them copied one mistake, or the expected value is wrong.
What decides is where the expected value comes from (README.md), and never how many emulators agree.
"""
import argparse
import collections
import concurrent.futures
import os
import tempfile

import roms
import score

FRAMES = 400                    # more than any single test takes
MARKS = ("not run", "right", "wrong", "time")


def ask(which, case, runs):
    """`NAME=verdict:bytes` for each emulator, or `NAME=hung`."""
    with tempfile.TemporaryDirectory() as folder:
        rom, found = os.path.join(folder, "one.nes"), []
        with open(rom, "wb") as f:
            f.write(roms.rom(which, [case]).image())
        for name, path in runs:
            try:
                ram = score.run_mesen(path, rom, FRAMES) if name == "Mesen" else score.run_core(path, rom, FRAMES)
            except SystemExit:              # an emulator that fell over is an answer too
                found.append("%s=crashed" % name)
                continue
            state, marks = score.verdicts(ram)
            verdict = MARKS[marks[0]] if state == 2 and marks else "hung"
            found.append("%s=%s:%s" % (name, verdict, ram[0x300 : 0x300 + case.count].hex().upper()))
    return case.key, found


def read(path):
    """{key: (checksum, {name: (verdict, bytes)})}"""
    table = {}
    if os.path.exists(path):
        for line in open(path):
            key, check, *rest = line.rstrip("\n").split("|")
            table[key] = check, {a.split("=")[0]: tuple(a.split("=")[1].split(":")) for a in rest}
    return table


def run(args):
    runs = ([("Mesen", args.mesen)] if args.mesen else []) + [tuple(c.split("=", 1)) for c in args.core]
    want, have = roms.expected(args.which), read(args.answers)
    todo = [c for c in roms.cases(args.which) if c.key in want and have.get(c.key, ("",))[0] != want[c.key][0]
            and (not args.only or any(part in c.key for part in args.only))]
    print("%d tests to run" % len(todo), flush=True)
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool, open(args.answers, "a") as out:
        for key, found in pool.map(lambda c: ask(args.which, c, runs), todo):
            out.write("|".join([key, want[key][0], *found]) + "\n")
            out.flush()


def show(args):
    want, table = roms.expected(args.which), read(args.answers)
    kinds = collections.defaultdict(list)
    for key, (check, found) in table.items():
        if key not in want or check != want[key][0]:
            continue
        wrong = collections.defaultdict(list)
        for name, (verdict, *data) in found.items():
            if verdict != "right":
                wrong[tuple(data) if verdict in ("wrong", "time") else (verdict,)].append(name)
        kinds[" and ".join(sorted("=".join(names) for names in wrong.values())) or "nobody"].append(key)
    for kind, keys in sorted(kinds.items(), key=lambda k: (-max(len(p.split("=")) for p in k[0].split(" and ")), -len(k[1]))):
        print("%5d wrong: %s" % (len(keys), kind))
        groups = collections.Counter(k.split("/")[0] for k in keys)
        print("        " + ", ".join("%s %d" % g for g in groups.most_common()))
        if args.all and kind != "nobody":
            for key in keys:
                print("          %s wants %s, gets %s" % (key, want[key][2].hex().upper()[:80],
                      " ".join("%s:%s" % (n, "/".join(v)[:60]) for n, v in table[key][1].items() if v[0] != "right")))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("run", "show"))
    parser.add_argument("which", choices=roms.NAMES)
    parser.add_argument("answers")
    parser.add_argument("--mesen")
    parser.add_argument("--core", action="append", default=[])
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--all", action="store_true", help="name each test, with the bytes")
    args = parser.parse_args()
    (run if args.what == "run" else show)(args)


if __name__ == "__main__":
    main()
