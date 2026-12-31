#!/usr/bin/env python3
"""Which games read at $6000-$7FFF although their cartridge has nothing there.

An iNES 1.0 header promises 8 KiB of RAM whether there is any or not. On a console a read of an empty place gives what is still
on the bus, mostly the high byte of the address (https://www.nesdev.org/wiki/Open_bus_behavior), so with that RAM such a game can go
another way. This plays every game of the library whose cartridge has no RAM by NewRisingSun's database (../../boards/headers.py)
in Mesen, with the buttons of library.py, and notes the reads:

    no_ram.py play DB OUT [--frames 1800] [--jobs 4]      a line for each game; goes on where it was
    no_ram.py list DB OUT                                 the lines of tools/boards/no_ram.txt

Mesen is only asked what the game does, which any emulator can tell. What a console answers is in the document above.
"""
import argparse
import concurrent.futures
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE, os.path.join(HERE, "..", "..", "boards")]
import common
import headers
import library
import mesen_home
import mesen_trace

LUA = """
local n, reads, first, last = 0, 0, "", tonumber(os.getenv("FRAMES"))
emu.addMemoryCallback(function(address)
  reads = reads + 1
  if reads == 1 then first = string.format("\\t%d\\t%04X\\t%04X", n, emu.getState()["cpu.pc"], address) end
end, emu.callbackType.read, 0x6000, 0x7FFF)
emu.addEventCallback(function()
  n = n + 1
  if n >= last then local f = io.open(os.getenv("OUT"), "w") f:write(reads .. first) f:close() emu.stop(0) end
end, emu.eventType.endFrame)
local pads = {}
for from, to, held in string.gmatch(os.getenv("PADS"), "(%d+)-(%d+):(%x+)") do
  pads[#pads + 1] = {tonumber(from), tonumber(to), tonumber(held, 16)}
end
emu.addEventCallback(function()
  local x, now = 0, n + 1
  for _, p in ipairs(pads) do if p[1] <= now and now <= p[2] then x = x | p[3] end end
  local names, held = {"a", "b", "select", "start", "up", "down", "left", "right"}, {}
  for bit, name in ipairs(names) do held[name] = x >> (bit - 1) & 1 == 1 end
  emu.setInput(held, 0)
end, emu.eventType.inputPolled)
"""


def ask(mesen, data, frames):
    """"READS" or "READS<TAB>frame<TAB>program counter<TAB>address" of the first read."""
    settings = mesen_trace.build_mesen_settings(common.rom_header_region(data), "fill:00", "front-loader")
    with tempfile.TemporaryDirectory() as folder, mesen_home.isolated_mesen(mesen) as program:
        rom, script, out = (os.path.join(folder, name) for name in ("game.nes", "reads.lua", "out"))
        with open(rom, "wb") as f:
            f.write(data)
        with open(script, "w") as f:
            f.write(LUA)
        pads = ",".join("%d-%d:%02X" % tuple(p) for p in library.PADS)
        options = ["--%s=%s" % item for item in settings.items()]
        subprocess.run([program, "--testrunner", "--timeout=%d" % (60 + frames // 10), *options, script, rom], capture_output=True,
                       env=dict(os.environ, OUT=out, PADS=pads, FRAMES=str(frames)), timeout=120 + frames // 10)
        with open(out) as f:
            return f.read()


def play(args, known):
    done = set()
    if os.path.exists(args.out):
        with open(args.out) as f:
            done = {line.split("\t")[0] for line in f}
    todo = []
    for game in library.library(args):
        data = common.load_rom_spec(game["local_rom"])[0]
        crc = headers.crc(data)
        if headers.is_plain(data) and crc not in done and crc in known and not known[crc].ram:
            done.add(crc)
            todo.append((crc, data))
    print("%d games to play" % len(todo), flush=True)

    def one(job):
        try:
            return job[0], ask(args.mesen, job[1], args.frames)
        except (OSError, subprocess.TimeoutExpired) as fault:
            return job[0], "error %s" % type(fault).__name__

    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool, open(args.out, "a") as f:
        for crc, said in pool.map(one, todo):
            f.write("%s\t%s\n" % (crc, said))
            f.flush()


def listing(args, known):
    rows = []
    with open(args.out) as f:
        for line in f:
            crc, reads, *first = line.rstrip("\n").split("\t")
            if first:
                rows.append((known[crc].title, crc, int(reads), int(first[0]), first[1], first[2]))
    for title, crc, reads, frame, pc, address in sorted(rows):
        print("%s %5d $%s $%s %6d  %s" % (crc, frame, pc, address, reads, title))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["play", "list"])
    parser.add_argument("db")
    parser.add_argument("out")
    parser.add_argument("--frames", type=int, default=1800)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--only", default="", help="only games whose result name contains this text")
    parser.add_argument("--index", default=common.env_path("RATNES_GAMES_INDEX", common.DEFAULT_GAMES_INDEX))
    parser.add_argument("--zips", default=common.env_path("RATNES_GAMES_ZIPS", common.DEFAULT_GAMES_ZIPS))
    parser.add_argument("--mesen", default=common.env_path("RATNES_REF_MESEN", common.DEFAULT_REF_MESEN))
    args = parser.parse_args()
    {"play": play, "list": listing}[args.action](args, headers.database(args.db))


if __name__ == "__main__":
    main()
