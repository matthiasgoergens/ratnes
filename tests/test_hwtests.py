"""The four test ROMs that tools/hwtests builds, run on ratnes.

Their expected values come from a simulation of the console's chips, transistor by transistor (tools/hwtests/README.md
says how). The ROMs are built here, so the repository holds none."""
import os
import sys
import tempfile
import unittest

import harness

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "..", "tools", "hwtests")
sys.path.insert(0, TOOLS)
import roms
import score
import subjects

KINDS = {0: "not run", 2: "wrong", 3: "wrong in time"}
# What ratnes still gets wrong, by ROM and place of the clocks. A write to $2004 takes effect in dot 0 of the pre-render line, and the
# next cycle of the DMA has put another byte on the PPU's bus by then (docs/semantics-ppu.md, "Known differences", issue #14).
KNOWN = {("oam", 2): ["REGISTERS TO OAM/BEGIN 4: wrong", "REGISTERS TO OAM/BEGIN 7: wrong"]}


class HardwareTests(unittest.TestCase):
    """Every test in every ROM is right but for KNOWN, in all the states that a console can wake up in and that a test can tell."""

    def check(self, which, options=(), place=None):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "tests.nes")
            with open(path, "wb") as f:
                f.write(roms.rom(which).image())
            state, found = score.verdicts(score.run_ratnes(harness.RATNES, path, roms.FRAMES[which], *options, place=place))
        names = [c.key for c in roms.order(which)]
        self.assertEqual(state, 2, "the ROM has not finished: %d of %d tests" % (sum(map(bool, found)), len(names)))
        self.assertEqual(len(found), len(names))
        wrong = ["%s: %s" % (n, KINDS[v]) for n, v in zip(names, found) if v != 1]
        self.assertEqual(sorted(wrong), KNOWN.get((which, place), []), "%d of %d" % (len(wrong), len(names)))

    def test_cpu_early_chips(self):
        for first in "01":
            with self.subTest(get_first=first):
                self.check("cpu", ("--power-on-unexpected-dmc-reload", "0", "--power-on-get-first", first))

    def test_cpu_later_chips(self):
        for first in "01":
            with self.subTest(get_first=first):
                self.check("cpu", ("--power-on-unexpected-dmc-reload", "1", "--power-on-get-first", first))

    def test_ppu(self):
        for place in range(4):
            with self.subTest(place=place):
                self.check("ppu", place=place)

    def test_oam(self):
        for place in range(4):
            with self.subTest(place=place):
                self.check("oam", place=place)

    def test_bus(self):
        for place in range(4):
            with self.subTest(place=place):
                self.check("bus", place=place)


class SubjectTests(unittest.TestCase):
    """The tests here cover what AccuracyCoin covers (tools/hwtests/subjects.py)."""

    def setUp(self):
        with open(os.path.join(HERE, "expected", "accuracycoin.txt")) as f:
            self.subjects = [line.split("\t")[0] for line in f if line.strip() and line[0] != "#"]
        self.names = {which: [c.key for c in roms.cases(which)] for which in roms.NAMES}

    def test_each_subject_has_a_test(self):
        for subject in self.subjects:
            with self.subTest(subject=subject):
                self.assertTrue(subjects.tests_of(subject, self.names) or subject in subjects.LEFT_OUT, "no test")

    def test_the_map_names_nothing_else(self):
        self.assertEqual(sorted(set(subjects.SUBJECTS) - set(self.subjects)), [])
        self.assertEqual(sorted(set(subjects.LEFT_OUT) - set(self.subjects)), [])


if __name__ == "__main__":
    unittest.main()
