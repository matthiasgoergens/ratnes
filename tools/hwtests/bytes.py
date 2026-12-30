"""What single tests leave behind on ratnes, beside what is expected: bytes.py cpu|ppu|oam|bus RATNES KEY... [-- OPTIONS...]

Each test gets a ROM of its own, whose RAM still has its bytes at the end. With one test in the ROM the verdict can be
"right" for the bytes of another place."""
import os
import sys
import tempfile

import roms
import score


def main():
    args, options = sys.argv[1:], []
    if "--" in args:
        at = args.index("--")
        args, options = args[:at], args[at + 1:]
    which, table = args[0], roms.expected(args[0])
    cases = {c.key: c for c in roms.cases(which)}
    for key in args[2:]:
        case = cases[key]
        with tempfile.TemporaryDirectory() as folder:
            rom = os.path.join(folder, "one.nes")
            with open(rom, "wb") as f:
                f.write(roms.rom(which, [case]).image())
            for place in (None,) if which == "cpu" else range(4):
                ram = score.run_ratnes(args[1], rom, 200, *options, place=place)
                verdict = ("not run", "right", "wrong", "wrong in time")[(score.verdicts(ram)[1] or [0])[0]]
                at = case.count * (place or 0)
                print("%s%s: %s, expected %s got %s" % (key, "" if place is None else ", place %d" % place, verdict,
                      table[key][2][at : at + case.count].hex(), ram[0x300 : 0x300 + case.count].hex()))


if __name__ == "__main__":
    main()
