"""What single tests leave behind on ratnes, beside what is expected.

    one.py ppu|oam|bus RATNES NAME... [-- OPTIONS...]

NAME is a part of a test's name, group and all, or `@FILE` for the tests whose whole names are in FILE, one to a line. Each of
the four places of the CPU's clock has a line, and `*` marks a difference. OPTIONS go to ratnes, for instance
`--oam-addr-copies on`."""
import concurrent.futures
import os
import sys
import tempfile

import roms
import score


def chosen(which, names):
    lists = [n[1:] for n in names if n[0] == "@"]
    whole = {line for path in lists for line in open(path).read().split("\n")}
    parts = [n for n in names if n[0] != "@"]
    return [c for c in roms.cases(which) if c.key in whole or any(part in c.key for part in parts)]


def ask(which, ratnes, case, options):
    """The bytes that the test leaves in each of the four places."""
    with tempfile.TemporaryDirectory() as folder:
        rom = os.path.join(folder, "one.nes")
        with open(rom, "wb") as f:
            f.write(roms.rom(which, [case], look=False).image())
        return [score.run_ratnes(ratnes, rom, 400, *options, place=place)[0x300 : 0x300 + case.count] for place in range(4)]


def main():
    args = sys.argv[1:]
    options = args[args.index("--") + 1 :] if "--" in args else []
    which, ratnes, *names = args[: args.index("--")] if "--" in args else args
    expected, some = roms.expected(which), chosen(which, names)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for case, rows in zip(some, pool.map(lambda c: ask(which, ratnes, c, options), some)):
            want = expected[case.key][2] if case.key in expected else bytes(4 * case.count)
            print(case.key)
            for place, got in enumerate(rows):
                right = want[place * case.count : (place + 1) * case.count]
                mark = " " if got == right else "*"
                print("  %d %s ratnes %s expected %s" % (place, mark, got.hex().upper(), right.hex().upper()), flush=True)


if __name__ == "__main__":
    main()
