"""The four test ROMs by name: `cpu` (build.py), `ppu`, `oam` and `bus` (ppu.py)."""
import build
import ppu

NAMES = ("cpu", "ppu", "oam", "bus")
FRAMES = {"cpu": 6000, "ppu": 30000, "oam": 20000, "bus": 24000}      # more than each of them takes


def cases(which):
    return build.all_cases() if which == "cpu" else ppu.all_cases(which)


def expected(which):
    """{key: (checksum, cycles, bytes)}, the bytes for each of the four places in turn if the ROM isn't `cpu`."""
    return build.read_expected() if which == "cpu" else ppu.read_expected(which)


def rom(which, some=None, look=True):
    """The ROM with the cases in `some`, or all; without `look` it has no expected values and only says which tests there are."""
    kind = build.Rom if which == "cpu" else ppu.Rom
    return kind(some or cases(which), build.look_up(expected(which)) if look else None)


def order(which):
    """The tests as the ROM runs them, which is also the order of its results. It hangs on how much room each test takes with its
    expected values, so it must be asked of the ROM that has them."""
    return [c for bank, _ in rom(which).banks() for c in bank]
