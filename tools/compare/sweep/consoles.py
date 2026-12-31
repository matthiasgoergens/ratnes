#!/usr/bin/env python3
"""Which games of the library need a Famicom, whose PPU takes the program's first writes.

An NES-001 starts its CPU and its PPU together, and the PPU ignores $2000, $2001, $2005 and $2006 for
about the first frame. In a Famicom the PPU starts about a frame before the CPU
(https://www.nesdev.org/wiki/PPU_power_up_state), and some programs written for it count on that.

    consoles.py play OUT [--only TEXT]     every game twice, on the builder; one JSON line a game; resumes
    consoles.py list OUT                   what each game came to, those that need a Famicom first
    consoles.py rows DB OUT                the lines of tools/boards/famicom.txt
    consoles.py table                      that file as the rows of FAMICOM in src/known.rt

Two states saved after a few frames that differ in nothing but the setting itself have the same future, so
only the other games are played on, with the buttons of library.py. A game is

    alike     the same state, or the same picture in every sample
    stuck     it shows no more than two colours on an NES and more on a Famicom
    apart     the pictures differ in some other way, such as a game that is some frames later

The games that need a Famicom are the stuck ones, and those apart that were never sold for an NES.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
import tempfile

SWEEP = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [SWEEP, os.path.dirname(SWEEP), os.path.join(os.path.dirname(os.path.dirname(SWEEP)), "boards")]

import builder_pictures  # noqa: E402

FRAMES = 6
NEEDS = os.path.join(os.path.dirname(os.path.dirname(SWEEP)), "boards", "famicom.txt")
# What the library's file names say of a game that was sold for the NES.
SOLD = ("USA", "Europe", "World", "Australia", "Spain", "Germany", "France", "Italy", "Sweden", "Brazil")
CONSOLES = {"nes": ["--ppu-warmup", "on"], "famicom": ["--ppu-warmup", "off"]}


# On the builder.

def state(ratnes, rom, options, folder, name):
    path = os.path.join(folder, name)
    subprocess.run([ratnes, "run", rom, "--frames", str(FRAMES), "--save-state", path] + options,
                   check=True, capture_output=True, timeout=120)
    with open(path, "rb") as kept:
        return kept.read()


def seen(job, ratnes, options):
    """(digest, colours) of each wanted picture."""
    raw = builder_pictures.zlib.decompress(builder_pictures.pictures(dict(job, options=options), ratnes))
    size = builder_pictures.PICTURE
    pictures = [raw[at:at + size] for at in range(0, len(raw), size)]
    return [(hashlib.sha256(p).hexdigest()[:12], len(set(memoryview(p).cast("H")))) for p in pictures]


def one(job, ratnes):
    try:
        with tempfile.TemporaryDirectory() as folder:
            rom = builder_pictures.rom_file(job["rom"], folder)
            a, b = (state(ratnes, rom, options, folder, name) for name, options in CONSOLES.items())
        # What the sound and the picture have gathered can make one state longer.
        apart = sum(x != y for x, y in zip(a, b)) + abs(len(a) - len(b))
        out = {"id": job["id"], "bytes": apart}
        if apart > 1:
            out.update({name: seen(job, ratnes, options) for name, options in CONSOLES.items()})
        return out
    except Exception as error:  # reported per game: one bad ROM must not end the survey
        return {"id": job["id"], "error": str(error)[:200]}


def here(args):
    with open(args.jobs, encoding="utf-8") as source:
        jobs = json.load(source)
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for found in pool.map(lambda job: one(job, args.bin), jobs):
            print(json.dumps(found), flush=True)


# On this side.

def play(args):
    import library as L
    done = set()
    if os.path.exists(args.out):
        with open(args.out, encoding="utf-8") as kept:
            done = {json.loads(line)["id"] for line in kept}
    todo = [g for g in L.library(args) if g["id"] not in done]
    print("%d games to play" % len(todo), flush=True)
    shared = os.path.join(L.ROOT, ".compare_batch_tmp", "consoles")
    os.makedirs(shared, exist_ok=True)
    for at in range(0, len(todo), args.chunk):
        jobs = [{"id": g["id"], "rom": g["builder_rom"], "frames": L.SAMPLES, "pads": L.PADS} for g in todo[at:at + args.chunk]]
        with open(os.path.join(shared, "jobs.json"), "w", encoding="utf-8") as out:
            json.dump(jobs, out)
        ran = subprocess.run([os.path.join(L.ROOT, "tools", "builder.sh"), "run", "python3", "-B",
                              "/ratnes/tools/compare/sweep/consoles.py", "here", "/ratnes/.compare_batch_tmp/consoles/jobs.json"],
                             cwd=L.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if ran.returncode:
            sys.exit(ran.stderr[-1000:])
        with open(args.out, "a", encoding="utf-8") as out:
            out.write(ran.stdout)
        print("%d of %d" % (min(at + args.chunk, len(todo)), len(todo)), flush=True)


def verdict(found):
    if "error" in found:
        return "error"
    if found["bytes"] <= 1 or found["nes"] == found["famicom"]:
        return "alike"
    most = {name: max(colours for _, colours in found[name]) for name in CONSOLES}
    return "stuck" if most["nes"] <= 2 < most["famicom"] else "apart"


def read(path):
    with open(path, encoding="utf-8") as kept:
        return [json.loads(line) for line in kept]


def show(args):
    found = read(args.out)
    for kind in ("stuck", "apart", "error", "alike"):
        group = [f for f in found if verdict(f) == kind]
        print("%s: %d" % (kind, len(group)))
        for f in group if kind != "alike" else []:
            print("  ", f["id"], f.get("error") or "%s | %s" % tuple(" ".join(str(c) for _, c in f[n]) for n in CONSOLES))


def rows(args):
    import common
    import headers
    import library as L
    known = headers.database(args.db)
    came_to = {f["id"]: verdict(f) for f in read(args.out)}
    lines = {}
    for game in L.library(args):
        sold = any(name in os.path.basename(game["local_rom"]).partition("(")[2] for name in SOLD)
        if came_to.get(game["id"]) == "stuck" or came_to.get(game["id"]) == "apart" and not sold:
            crc = headers.crc(common.load_rom_spec(game["local_rom"])[0])
            title = known[crc].title if crc in known else os.path.basename(game["local_rom"]).rsplit(".", 1)[0]
            lines[crc] = title.replace("\ua789", ":")
    for crc, title in sorted(lines.items(), key=lambda line: (line[1], line[0])):
        print(crc, title)


def table(args):
    with open(NEEDS, encoding="utf-8") as listed:
        for line in listed:
            if line.strip() and line[0] != "#":
                print("    0x%s, // %s" % tuple(line.rstrip("\n").split(" ", 1)))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", required=True)
    for name, run in (("play", play), ("list", show), ("rows", rows), ("table", table), ("here", here)):
        action = actions.add_parser(name)
        action.set_defaults(run=run)
        if name == "here":
            action.add_argument("jobs")
            action.add_argument("--bin", default="/work/build/ratnes-fast")
            continue
        if name == "table":
            continue
        if name == "rows":
            action.add_argument("db")
        action.add_argument("out")
        if name in ("play", "rows"):
            import common
            action.add_argument("--only", default="", help="only games whose result name contains this text")
            action.add_argument("--index", default=common.env_path("RATNES_GAMES_INDEX", common.DEFAULT_GAMES_INDEX))
            action.add_argument("--zips", default=common.env_path("RATNES_GAMES_ZIPS", common.DEFAULT_GAMES_ZIPS))
            action.add_argument("--chunk", type=int, default=200, help="games in one builder run")
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
