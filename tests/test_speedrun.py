"""Tests for tools/speedrun, which judges speedruns with `ratnes` (docs/speedrun.md).

The runs are of synthetic ROMs. Where the tool states a number, the test gets it
from `ratnes run` by another way, or from the program and the movie it wrote.
Some tests put a false `ratnes` in front of the real one, to see what the tool
makes of an executable that fails.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from itertools import product
from pathlib import Path

from harness import RATNES, ines, ratnes
from test_host import make_rnm
from exact_delay import _build_rom, _emit_exact_delay, _parse_peeks
from test_timing import build_counter_rom

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "speedrun")
sys.path.append(os.path.join(ROOT, "tools"))

from speedrun import category as categories  # noqa: E402
from speedrun import checkpoints, claims, lag, movies, regions, retime, splice, verdict  # noqa: E402
from speedrun.emulator import Unjudged  # noqa: E402

BLANK = "........"
START = "....T..."
A = ".......A"

# The counter ROM's NMI counts in $02 the frames on which A is held (tests/test_timing.py).
SPLITS = {"start": "press-any:T", "first": "ram:ge:0002:01", "end": "ram:ge:0002:03"}


def pads(count, held):
    """Controller 1 on `count` frames, blank but for the frames in `held`."""
    return [held.get(k, BLANK) for k in range(count)]


# Start on frame 4, and A on frames 8, 9 and 11: $02 is 3 at the end of frame 11.
RUN = pads(20, {4: START, 8: A, 9: A, 11: A})
# From the start of frame 4 to the end of frame 11.
RUN_FRAMES = 8


class Speedrun(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name

    def save(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def rom(self, data=None, name="game.nes"):
        self.rom_bytes = data or build_counter_rom()
        return self.save(name, self.rom_bytes)

    def movie(self, pad1, name="run.rnm", rom=None, **kwargs):
        frames = [f if f.startswith("f") else "f . %s -" % f for f in pad1]
        return self.save(name, make_rnm(rom or self.rom_bytes, frames, **kwargs))

    def category(self, name="category.json", **changes):
        data = {
            "name": "Counter, three presses",
            "region": "ntsc",
            "rom-sha256": [hashlib.sha256(self.rom_bytes).hexdigest()],
            "splits": SPLITS,
            "interval": "start..end",
        }
        for key, value in changes.items():
            data[key.replace("_", "-")] = value
        return self.save(name, json.dumps({k: v for k, v in data.items() if v is not None}))

    def false_ratnes(self, body, name="false-ratnes"):
        """An executable that runs `body` with `args`, and `real(args)` to hand over to the real one."""
        path = self.save(name, "\n".join([
            "#!%s" % sys.executable,
            "import os, subprocess, sys",
            "args = sys.argv[1:]",
            "def real(args):",
            "    done = subprocess.run([%r] + args, stdout=-1, stderr=-1)" % os.path.abspath(RATNES),
            "    return done.returncode, done.stdout.decode(), done.stderr.decode()",
            "def leave(code, out='', err=''):",
            "    sys.stdout.write(out)",
            "    sys.stderr.write(err)",
            "    sys.stdout.flush()",
            "    sys.stderr.flush()",
            "    os._exit(code)",
            body,
            "leave(*real(args))",
        ]) + "\n")
        os.chmod(path, 0o755)
        return path

    def tool(self, *args, executable=RATNES):
        """The exit code, the output and stderr of `python3 tools/speedrun ...`."""
        env = dict(os.environ, RATNES=os.path.abspath(executable), PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run([sys.executable, TOOL] + [str(arg) for arg in args], env=env, timeout=600,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")

    def judged(self, *args, **kwargs):
        """The exit code of a command and its JSON."""
        code, out, err = self.tool(*args, "--json", **kwargs)
        self.assertTrue(out, err)
        return code, json.loads(out)

    def after(self, rom, movie, frames):
        """CPU cycles and master clocks after so many frames, from `ratnes run --time`."""
        done = ratnes("run", rom, "--movie", movie, "--frames", frames, "--time")
        self.assertEqual(done.returncode, 0, done.stderr)
        printed = dict(line.split(": ") for line in done.stdout.decode().splitlines())
        return int(printed["cycles"]), int(printed["master"])

    def texts(self, receipt, check, result="failed"):
        return [r["text"] for r in receipt["reasons"] if r["check"] == check and r["result"] == result]


class SpeedrunVerify(Speedrun):
    def test_a_run_that_verifies(self):
        rom = self.rom()
        movie = self.movie(RUN)
        category = self.category()
        code, out, err = self.tool("verify", rom, movie, "--category", category, "--claim", "0:00.133")
        self.assertEqual((code, err), (0, ""), out)
        self.assertTrue(out.startswith("VERIFIED: Counter, three presses\n"), out)
        self.assertNotIn("REJECTED", out)

        code, receipt = self.judged("verify", rom, movie, "--category", category, "--claim", "0:00.133")
        self.assertEqual((code, receipt["verdict"], receipt["reasons"]), (0, "VERIFIED", []))
        self.assertEqual(set(receipt["checks"].values()), {"passed", "not asked"})
        self.assertEqual(receipt["checks"]["input-rules"], "not asked")
        interval = receipt["interval"]
        self.assertEqual(interval["frames"], RUN_FRAMES)
        self.assertEqual(interval["time"], "0:00:00.133")
        self.assertEqual(interval["master"], self.after(rom, movie, 12)[1] - self.after(rom, movie, 4)[1])
        # With rendering off no frame is short. A frame's end is seen on a CPU cycle, of 12 master clocks.
        self.assertLess(abs(interval["master"] - 8 * 341 * 262 * 4), 12)
        self.assertEqual(Fraction(interval["seconds"]["numerator"], interval["seconds"]["denominator"]),
                         Fraction(interval["master"] * 11, 236_250_000))
        frames = {name: split["frame"] for name, split in receipt["splits"].items()}
        self.assertEqual(frames, {"start": 4, "first": 8, "end": 11})

    def test_the_replay_in_a_receipt_is_the_whole_movie(self):
        rom = self.rom()
        movie = self.movie(RUN)
        _, receipt = self.judged("verify", rom, movie, "--category", self.category())
        state = os.path.join(self.dir, "state")
        done = ratnes("run", rom, "--movie", movie, "--time", "--save-state", state)
        printed = dict(line.split(": ") for line in done.stdout.decode().splitlines())
        for key in ("frames", "lag", "cycles", "master"):
            self.assertEqual(receipt["replay"][key], int(printed[key]))
        self.assertEqual(receipt["replay"]["frames"], len(RUN))
        with open(state, "rb") as f:
            self.assertEqual(receipt["final-state-sha256"], hashlib.sha256(f.read()).hexdigest())

    def test_a_claim_is_judged_within_the_tolerance(self):
        rom = self.rom()
        movie = self.movie(RUN)
        category = self.category()
        cases = [
            ("8f", None, 0), ("7f", None, 0), ("9f", None, 0), ("6f", None, 1), ("10f", None, 1),
            ("8f", 0, 0), ("7f", 0, 1), ("9f", 0, 1), ("6f", 2, 0), ("5f", 2, 1),
            ("0:00.133", 0, 0), ("0.133", 0, 0), ("0.134", 0, 0), ("0.135", 0, 1), ("0.131", 0, 1),
            ("0.116", None, 0), ("0.150", None, 0), ("0.099", None, 1), ("0.167", None, 1),
            ("1:00.133", None, 1), ("133", None, 1),
        ]
        for claim, tolerance, expected in cases:
            with self.subTest(claim=claim, tolerance=tolerance):
                extra = [] if tolerance is None else ["--tolerance", tolerance]
                code, receipt = self.judged("verify", rom, movie, "--category", category, "--claim", claim, *extra)
                self.assertEqual(code, expected, receipt["reasons"])
                self.assertEqual(receipt["verdict"], ["VERIFIED", "REJECTED"][expected])
                self.assertEqual(receipt["checks"]["claim"], ["passed", "failed"][expected])
                self.assertEqual(len(receipt["reasons"]), expected)

    def test_a_goal_that_never_happens(self):
        rom = self.rom()
        movie = self.movie(pads(20, {4: START, 8: A, 9: A}))
        code, out, _ = self.tool("verify", rom, movie, "--category", self.category(), "--claim", "8f")
        self.assertEqual(code, 1, out)
        self.assertTrue(out.startswith("REJECTED: "), out)
        code, receipt = self.judged("verify", rom, movie, "--category", self.category(), "--claim", "8f")
        self.assertEqual(code, 1)
        self.assertEqual(self.texts(receipt, "events"), ["'end' did not happen"])
        self.assertIsNone(receipt["interval"])
        # The replay is still described, and the claim is not judged against nothing.
        self.assertEqual(receipt["splits"]["first"]["frame"], 8)
        self.assertEqual(receipt["splits"]["end"], {"event": SPLITS["end"], "happened": False})
        self.assertEqual(receipt["checks"]["claim"], "not judged")
        self.assertIsNotNone(receipt["final-state-sha256"])

    def test_neither_end_happens(self):
        rom = self.rom()
        code, receipt = self.judged("verify", rom, self.movie(pads(12, {})), "--category", self.category())
        self.assertEqual(code, 1)
        self.assertEqual(self.texts(receipt, "events"), ["'start' and 'end' did not happen"])

    def test_a_split_between_the_ends_may_be_missing(self):
        rom = self.rom()
        category = self.category(splits=dict(SPLITS, never="pc=FFF0"))
        code, receipt = self.judged("verify", rom, self.movie(RUN), "--category", category)
        self.assertEqual((code, receipt["verdict"]), (0, "VERIFIED"), receipt["reasons"])
        self.assertEqual(receipt["interval"]["frames"], RUN_FRAMES)
        self.assertEqual(receipt["notes"], ["the split 'never' did not happen; it is not an end of the interval"])

    def test_start_after_end(self):
        rom = self.rom()
        movie = self.movie(pads(20, {5: A, 6: A, 7: A, 10: START}))
        for splits in (SPLITS, dict(SPLITS, never="pc=FFF0")):
            code, receipt = self.judged("verify", rom, movie, "--category", self.category(splits=splits))
            self.assertEqual((code, receipt["verdict"]), (1, "REJECTED"))
            self.assertEqual(self.texts(receipt, "order"),
                             ["'end' (frame 7) happened before 'start' (frame 10)"])
            self.assertEqual(receipt["checks"]["events"], "passed")
            self.assertIsNone(receipt["interval"])

    def test_start_and_end_at_one_instant(self):
        rom = self.rom()
        category = self.category(splits=dict(SPLITS, start="ram:ge:0002:03"))
        code, receipt = self.judged("verify", rom, self.movie(RUN), "--category", category)
        self.assertEqual(code, 1)
        self.assertEqual(self.texts(receipt, "order"), ["'end' happened at the same instant as 'start'"])

    def test_a_rom_that_the_category_does_not_accept(self):
        rom = self.rom()
        movie = self.movie(RUN)
        category = self.category(rom_sha256=["0" * 64])
        code, receipt = self.judged("verify", rom, movie, "--category", category)
        self.assertEqual((code, receipt["verdict"]), (1, "REJECTED"))
        self.assertEqual([r["check"] for r in receipt["reasons"]], ["rom"])
        # Any of several will do, in either case, and a category without a list takes any.
        digest = hashlib.sha256(self.rom_bytes).hexdigest()
        for accepted in (["0" * 64, digest.upper()], None):
            code, receipt = self.judged("verify", rom, movie, "--category", self.category(rom_sha256=accepted))
            self.assertEqual(code, 0, receipt["reasons"])
        self.assertIn("the category accepts any ROM", receipt["notes"])

    def test_a_movie_of_another_rom(self):
        rom = self.rom()
        movie = self.movie(RUN, rom=b"another ROM")
        code, receipt = self.judged("verify", rom, movie, "--category", self.category())
        self.assertEqual((code, receipt["verdict"]), (1, "REJECTED"))
        self.assertEqual([r["check"] for r in receipt["reasons"]], ["movie"])
        self.assertIn(hashlib.sha256(b"another ROM").hexdigest(), receipt["reasons"][0]["text"])
        # It was not replayed all the same.
        self.assertIsNone(receipt["replay"])
        # An FM2 names the MD5 of the ROM without its header.
        text = make_rnm(self.rom_bytes, ["f . %s -" % pad for pad in RUN]).decode()
        for digest, expected in ((hashlib.md5(self.rom_bytes[16:]).hexdigest(), 0), ("0" * 32, 1)):
            lines = ["rom-md5 " + digest if "rom-sha256" in line else line for line in text.splitlines()]
            movie = self.save("md5.rnm", "\n".join(lines) + "\n")
            code, receipt = self.judged("verify", rom, movie, "--category", self.category())
            self.assertEqual(code, expected, receipt["reasons"])
        self.assertIn("MD5", self.texts(receipt, "movie")[0])

    def test_a_movie_that_names_no_rom(self):
        rom = self.rom()
        text = make_rnm(self.rom_bytes, ["f . %s -" % pad for pad in RUN]).decode()
        movie = self.save("anon.rnm", "".join(line for line in text.splitlines(True) if "rom-sha256" not in line))
        code, receipt = self.judged("verify", rom, movie, "--category", self.category())
        self.assertEqual(code, 0)
        self.assertEqual(receipt["notes"], ["the movie does not say which ROM it was made for"])

    def test_the_wrong_region(self):
        rom = self.rom()
        movie = self.movie(RUN, region="pal")
        code, receipt = self.judged("verify", rom, movie, "--category", self.category())
        self.assertEqual((code, receipt["verdict"]), (1, "REJECTED"))
        self.assertEqual([r["check"] for r in receipt["reasons"]], ["region"])
        code, receipt = self.judged("verify", rom, movie, "--category", self.category(region="pal"), "--claim", "8f")
        self.assertEqual(code, 0, receipt["reasons"])
        self.assertEqual(Fraction(*receipt["interval"]["seconds"].values()),
                         Fraction(8 * 341 * 312 * 5 * 8, 212_813_700))
        # A ROM whose header states PAL refuses an NTSC movie.
        rom = self.rom(build_counter_rom(pal=True))
        code, receipt = self.judged("verify", rom, self.movie(RUN), "--category", self.category())
        self.assertEqual(code, 1)
        self.assertEqual(self.texts(receipt, "movie"),
                         ["the movie is for a console of region ntsc, and the ROM's header says pal"])

    def test_every_reason_is_given(self):
        rom = self.rom()
        movie = self.movie(pads(20, {4: START, 5: "RL......", 8: A, 9: A, 11: A}))
        category = self.category(rom_sha256=["1" * 64], input_rules={"opposite-directions": False})
        code, receipt = self.judged("verify", rom, movie, "--category", category, "--claim", "100f")
        self.assertEqual(code, 1)
        self.assertEqual([r["check"] for r in receipt["reasons"]], ["rom", "input-rules", "claim"])

    def test_an_fm2_movie(self):
        # Our frame k is the FM2's frame k + 1 (docs/movie-format.md).
        rom = self.rom()
        fm2 = os.path.join(self.dir, "run.fm2")
        self.assertEqual(ratnes("movie", "convert", self.movie(RUN), fm2).returncode, 0)
        rules = {"input-inside-frame": False, "max-presses-per-second": {"A": 2}}
        code, receipt = self.judged("verify", rom, fm2, "--category", self.category(input_rules=rules), "--claim", "8f")
        self.assertEqual((code, receipt["interval"]["frames"]), (0, 8), receipt["reasons"])
        rules["max-presses-per-second"]["A"] = 1
        code, receipt = self.judged("verify", rom, fm2, "--category", self.category(input_rules=rules))
        self.assertEqual((code, receipt["input-violations"][0]["frame"]), (1, 8))


class SpeedrunRules(Speedrun):
    def judge(self, frames, rules, **kwargs):
        rom = self.rom()
        movie = self.movie(frames, **kwargs)
        return self.judged("verify", rom, movie, "--category", self.category(input_rules=rules))

    def broken(self, frames, rules, **kwargs):
        """The frames of each violation. The run has to be sound but for them, and pass without the rule."""
        code, receipt = self.judge(frames, rules, **kwargs)
        self.assertEqual((code, receipt["verdict"]), (1, "REJECTED"), receipt["reasons"])
        self.assertEqual({r["check"] for r in receipt["reasons"]}, {"input-rules"})
        self.assertEqual(receipt["interval"]["frames"], RUN_FRAMES)
        self.assertEqual({v["rule"] for v in receipt["input-violations"]}, set(rules))
        code, allowed = self.judge(frames, {}, **kwargs)
        self.assertEqual(code, 0, allowed["reasons"])
        return [(v["frame"], v["last-frame"]) for v in receipt["input-violations"]]

    def test_input_that_breaks_no_rule(self):
        rules = {"opposite-directions": False, "controller-2": False, "reset": False,
                 "input-inside-frame": False, "max-presses-per-second": {"A": 2, "T": 1}}
        code, receipt = self.judge(RUN, rules)
        self.assertEqual((code, receipt["checks"]["input-rules"], receipt["input-violations"]), (0, "passed", []))

    def test_opposite_directions(self):
        frames = list(RUN)
        frames[6] = frames[7] = "RL......"
        frames[14] = "..DU...."
        frames[15] = "R..U...."
        self.assertEqual(self.broken(frames, {"opposite-directions": False}), [(6, 7), (14, 14)])
        # True allows what false forbids.
        self.assertEqual(self.judge(frames, {"opposite-directions": True})[0], 0)

    def test_controller_2(self):
        frames = ["f . %s %s" % (pad, A if k in (13, 14, 16) else BLANK) for k, pad in enumerate(RUN)]
        self.assertEqual(self.broken(frames, {"controller-2": False}, port1="gamepad"), [(13, 14), (16, 16)])

    def test_reset_and_power(self):
        frames = ["f . %s -" % pad for pad in RUN]
        frames[14] = "f r %s -" % BLANK
        frames[15] = "f r %s -" % BLANK
        frames[17] = "f p %s -" % BLANK
        # The button is held on frame 15, so there is one reset.
        self.assertEqual(self.broken(frames, {"reset": False}), [(14, 14), (17, 17)])

    def test_a_power_cycle_on_frame_0_is_the_power_on(self):
        frames = ["f . %s -" % pad for pad in RUN]
        frames[0] = "f p %s -" % BLANK
        self.assertEqual(self.judge(frames, {"reset": False})[0], 0)

    def test_presses_per_second(self):
        # A goes down on frames 8 and 11, twice; frame 9 only holds it.
        self.assertEqual(self.broken(RUN, {"max-presses-per-second": {"A": 1}}), [(8, 11)])
        self.assertEqual(self.judge(RUN, {"max-presses-per-second": {"A": 2}})[0], 0)
        self.assertEqual(self.judge(RUN, {"max-presses-per-second": {"B": 0}})[0], 0)

    def test_input_inside_a_frame(self):
        # `ratnes` says on which cycle frame 14 begins.
        rom = self.rom()
        begins = self.after(rom, self.movie(RUN), 14)[0]
        rules = {"input-inside-frame": False}
        late = ["e %d . ......B. ........" % (begins + 1000)]
        code, receipt = self.judge(RUN, rules, events=late)
        self.assertEqual(code, 1)
        self.assertEqual(receipt["input-violations"][0]["text"], "the input changes 1000 CPU cycles into the frame")
        self.assertEqual(self.broken(RUN, rules, events=late), [(14, 14)])
        # On the frame's first cycle, or without a change, or after the end, nothing is inside a frame.
        for cycle, pad in ((begins, "......B."), (begins + 1000, BLANK), (begins * 9, "......B.")):
            code, receipt = self.judge(RUN, rules, events=["e %d . %s ........" % (cycle, pad)])
            self.assertEqual(code, 0, receipt["reasons"])

    def test_opposite_directions_inside_a_frame(self):
        frames = list(RUN)
        frames[14] = "R......."
        rom = self.rom()
        ends = self.after(rom, self.movie(RUN), 15)[0]
        events = ["e %d . RL...... ........" % (ends - 5)]
        self.assertEqual(self.broken(frames, {"opposite-directions": False}, events=events), [(14, 14)])


class SpeedrunCannotJudge(Speedrun):
    """An error must be neither a VERIFIED nor a REJECTED."""

    def inconclusive(self, rom, movie, category, *args, **kwargs):
        code, out, _ = self.tool("verify", rom, movie, "--category", category, *args, **kwargs)
        self.assertEqual(code, 2, out)
        self.assertTrue(out.startswith("INCONCLUSIVE: "), out)
        code, receipt = self.judged("verify", rom, movie, "--category", category, *args, **kwargs)
        self.assertEqual((code, receipt["verdict"]), (2, "INCONCLUSIVE"))
        self.assertNotIn("failed", receipt["checks"].values())
        self.assertTrue(receipt["reasons"])
        return " / ".join(reason["text"] for reason in receipt["reasons"])

    def test_unsupported_movies(self):
        rom = self.rom()
        frames = ["f . %s -" % pad for pad in RUN]
        fraw = ["fraw 0 AA== - -"] * 20
        cases = [
            (dict(extra_headers=["savestate abc"]), frames, "savestate start"),
            (dict(extra_headers=["fourscore 1"]), fraw, "fourscore"),
            (dict(port0="zapper"), fraw, "zapper"),
            (dict(port2="other:3"), frames, "expansion device"),
            (dict(extra_headers=["extra RAMInitSeed 5"]), frames, "RAMInitSeed"),
        ]
        for rules in ({}, {"opposite-directions": False}):
            for kwargs, lines, said in cases:
                with self.subTest(said=said, rules=rules):
                    movie = self.movie(lines, **kwargs)
                    self.assertIn(said, self.inconclusive(rom, movie, self.category(input_rules=rules)))

    def test_files_that_ratnes_cannot_read(self):
        rom = self.rom()
        self.inconclusive(rom, self.save("bad.rnm", "rnm 1\nnonsense\n"), self.category())
        self.inconclusive(rom, self.save("bad.txt", "rnm 1\n"), self.category())
        rom = self.rom(b"not a ROM image")
        self.inconclusive(rom, self.movie(RUN), self.category())
        # Mapper 98 has no board (tests/test_cart.py).
        rom = self.rom(ines(b"\xEA", mapper=98))
        self.assertIn("board is not supported", self.inconclusive(rom, self.movie(RUN), self.category()))

    def test_an_event_that_ratnes_does_not_know(self):
        rom = self.rom()
        category = self.category(splits=dict(SPLITS, end="ram:gt:0002:03"))
        self.assertIn("gt:0002:03", self.inconclusive(rom, self.movie(RUN), category))

    def test_an_executable_that_fails(self):
        rom = self.rom()
        movie = self.movie(RUN)
        category = self.category()
        in_run = "if args[0] == 'run':\n    "
        # These say so only while they are asked for 'end', and would replay the movie without it.
        with_end = ("missing_end = \"ratnes: split 'end' did not occur during the run\\n\"\n"
                    "if any(arg.startswith('end=') for arg in args):\n    ")
        cases = {
            "killed": in_run + "os.kill(os.getpid(), 4)",
            "silent failure": in_run + "leave(1)",
            "silent success": in_run + "leave(0)",
            "unknown failure": in_run + "leave(1, '', 'ratnes: something new\\n')",
            "missing split and more": with_end + "leave(1, '', missing_end + 'ratnes: something new\\n')",
            "missing split, other exit code": with_end + "leave(3, '', missing_end)",
            "always another missing split": in_run + "leave(1, '', \"ratnes: split '%s' did not occur during the run"
                                                     "\\n\" % args[args.index('--split') + 1].split('=')[0])",
            "output cut short": in_run + "code, out, err = real(args); leave(code, out[:-40], err)",
            "no interval": in_run + "code, out, err = real(args)\n"
                           "    leave(code, ''.join(l for l in out.splitlines(True) if 'interval' not in l), err)",
            "wrong interval": in_run + "code, out, err = real(args); leave(code, out.replace('frames=8', 'frames=7'))",
            "wrong time": in_run + "code, out, err = real(args); leave(code, out.replace('00.133', '00.132'))",
            "output after a failure": in_run + "code, out, err = real(args); leave(1, out, err)",
            "no movie info": "if args[:2] == ['movie', 'info']:\n    leave(0)",
            "no version": "if args == ['--version']:\n    leave(1)",
        }
        for name, body in cases.items():
            with self.subTest(name):
                self.inconclusive(rom, movie, category, executable=self.false_ratnes(body))
        killed = self.false_ratnes(cases["killed"])
        self.assertIn("killed by signal 4", self.inconclusive(rom, movie, category, executable=killed))
        # With the message alone the run is rejected, and without a fault it is verified.
        lost = self.false_ratnes(with_end + "leave(1, '', missing_end)")
        code, receipt = self.judged("verify", rom, movie, "--category", category, executable=lost)
        self.assertEqual((code, receipt["verdict"]), (1, "REJECTED"))
        code, _ = self.judged("verify", rom, movie, "--category", category, executable=self.false_ratnes(""))
        self.assertEqual(code, 0)

    def test_no_executable(self):
        rom = self.rom()
        movie = self.movie(RUN)
        self.inconclusive(rom, movie, self.category(), executable=os.path.join(self.dir, "nothing"))
        self.inconclusive(rom, movie, self.category(), executable=self.save("text", "not a program"))

    def test_a_replay_that_takes_too_long(self):
        rom = self.rom()
        slow = self.false_ratnes("if args[0] == 'run':\n    import time; time.sleep(30)")
        said = self.inconclusive(rom, self.movie(RUN), self.category(), "--timeout", "1", executable=slow)
        self.assertIn("stopped", said)

    def test_a_failed_check_stands_beside_an_error(self):
        rom = self.rom()
        movie = self.movie(pads(20, {4: START, 6: "RL......"}), extra_headers=["savestate abc"])
        category = self.category(input_rules={"opposite-directions": False})
        code, receipt = self.judged("verify", rom, movie, "--category", category)
        self.assertEqual((code, receipt["verdict"]), (1, "REJECTED"))
        self.assertEqual([(r["check"], r["result"]) for r in receipt["reasons"]],
                         [("input-rules", "failed"), ("replay", "not judged")])

    def test_a_fault_in_the_tool_is_no_verdict(self):
        # Python itself would leave with 1, which means REJECTED.
        rom = self.rom()
        script = ("import sys; sys.path.append(%r); from speedrun import cli, verdict; verdict.verify = None; "
                  "sys.exit(cli.main(sys.argv[1:]))" % os.path.join(ROOT, "tools"))
        done = subprocess.run([sys.executable, "-B", "-c", script, "verify", rom, self.movie(RUN), "--category",
                               self.category(), "--ratnes", RATNES], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stdout), (2, b""))
        self.assertIn(b"Traceback", done.stderr)

    def test_things_to_put_right_first(self):
        rom = self.rom()
        movie = self.movie(RUN)
        category = self.category()
        cases = [
            ("verify", rom, movie),
            ("verify", rom, movie, "--category", category, "--claim", "soon"),
            ("verify", rom, movie, "--category", category, "--tolerance", "-1"),
            ("verify", rom, movie, "--category", os.path.join(self.dir, "none.json")),
            ("verify", rom, os.path.join(self.dir, "none.rnm"), "--category", category),
            ("verify", os.path.join(self.dir, "none.nes"), movie, "--category", category),
            ("verify", rom, movie, "--category", category, "--receipt", os.path.join(self.dir, "no", "folder")),
            ("nothing",),
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.tool(*args)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err)


class SpeedrunReceipt(Speedrun):
    def setUp(self):
        super().setUp()
        self.game = self.rom()
        self.run_movie = self.movie(RUN)
        self.rules = self.category(input_rules={"reset": False})
        self.receipt = os.path.join(self.dir, "receipt.json")

    def write(self, *args, movie=None, executable=RATNES):
        code, out, err = self.tool("verify", self.game, movie or self.run_movie, "--category", self.rules,
                                   "--receipt", self.receipt, *args, executable=executable)
        self.assertEqual(err, "")
        with open(self.receipt) as f:
            return code, json.load(f)

    def check(self, *args, movie=None, executable=RATNES):
        return self.judged("verify", self.game, movie or self.run_movie, "--category", self.rules,
                           "--check-receipt", self.receipt, *args, executable=executable)

    def test_a_receipt_checks_out(self):
        code, receipt = self.write("--claim", "0:00.133", "--tolerance", "2")
        self.assertEqual((code, receipt["verdict"]), (0, "VERIFIED"))
        with open(self.run_movie, "rb") as f:
            self.assertEqual(receipt["movie-sha256"], hashlib.sha256(f.read()).hexdigest())
        with open(RATNES, "rb") as f:
            self.assertEqual(receipt["executable-sha256"], hashlib.sha256(f.read()).hexdigest())
        self.assertEqual(receipt["rom-sha256"], hashlib.sha256(self.rom_bytes).hexdigest())
        self.assertEqual(receipt["ratnes-version"], ratnes("--version").stdout.decode().strip())
        self.assertEqual(receipt["power-on"]["ram"], "fill:00")
        self.assertEqual(receipt["power-on"]["alignment"], "0")
        self.assertEqual((receipt["claim"], receipt["tolerance-frames"]), ("0:00.133", 2))
        code, checked = self.check()
        self.assertEqual((code, checked["matches"], checked["differences"]), (0, True, []))
        code, out, _ = self.tool("verify", self.game, self.run_movie, "--category", self.rules,
                                 "--check-receipt", self.receipt)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("RECEIPT MATCHES"), out)

    def test_a_tampered_receipt_does_not(self):
        _, receipt = self.write("--claim", "8f")

        def interval(key, value):
            return lambda r: r["interval"].update({key: value})

        cases = {
            "interval/frames": interval("frames", 7),
            "interval/master": interval("master", receipt["interval"]["master"] - 1),
            "interval/seconds/numerator": lambda r: r["interval"]["seconds"].update(numerator=1),
            "splits/end/frame": lambda r: r["splits"]["end"].update(frame=10),
            "final-state-sha256": lambda r: r.update({"final-state-sha256": "0" * 64}),
            "rom-sha256": lambda r: r.update({"rom-sha256": "0" * 64}),
            "verdict": lambda r: r.update(verdict="REJECTED"),
            "power-on/alignment": lambda r: r["power-on"].update(alignment="1"),
            "executable-sha256": lambda r: r.update({"executable-sha256": "0" * 64}),
            "replay": lambda r: r.pop("replay"),
            "note": lambda r: r.update(note="trust me"),
        }
        for path, change in cases.items():
            with self.subTest(path):
                changed = json.loads(json.dumps(receipt))
                change(changed)
                with open(self.receipt, "w") as f:
                    json.dump(changed, f)
                code, checked = self.check()
                self.assertEqual((code, checked["matches"]), (1, False))
                self.assertTrue(all(d["value"].startswith(path) for d in checked["differences"]))
                code, out, _ = self.tool("verify", self.game, self.run_movie, "--category", self.rules,
                                         "--check-receipt", self.receipt)
                self.assertEqual(code, 1)
                self.assertTrue(out.startswith("RECEIPT DIFFERS"), out)

    def test_a_receipt_of_another_movie(self):
        self.write("--claim", "8f")
        code, checked = self.check(movie=self.movie(RUN + [BLANK], name="longer.rnm"))
        self.assertEqual(code, 1)
        changed = {d["value"] for d in checked["differences"]}
        self.assertIn("movie-sha256", changed)
        self.assertIn("final-state-sha256", changed)

    def test_a_receipt_of_a_run_that_was_rejected(self):
        code, receipt = self.write("--claim", "80f")
        self.assertEqual((code, receipt["verdict"]), (1, "REJECTED"))
        # It matches, but nobody may take the exit code for a VERIFIED.
        code, checked = self.check()
        self.assertEqual((code, checked["matches"], checked["now"]["verdict"]), (1, True, "REJECTED"))

    def test_an_error_does_not_confirm_a_receipt(self):
        self.write()
        code, checked = self.check(executable=self.false_ratnes("if args[0] == 'run':\n    leave(1)"))
        self.assertEqual((code, checked["matches"], checked["now"]["verdict"]), (2, False, "INCONCLUSIVE"))

    def test_another_executable_with_the_same_results(self):
        self.write()
        code, out, _ = self.tool("verify", self.game, self.run_movie, "--category", self.rules,
                                 "--check-receipt", self.receipt, executable=self.false_ratnes(""))
        self.assertEqual(code, 1)
        self.assertIn("Only the executable is another one.", out)

    def test_files_that_are_no_receipt(self):
        for text in ("{}", "[]", "nonsense", json.dumps({"format": verdict.FORMAT}),
                     json.dumps({"format": verdict.FORMAT, "claim": "soon", "tolerance-frames": 1})):
            with self.subTest(text):
                with open(self.receipt, "w") as f:
                    f.write(text)
                code, out, err = self.tool("verify", self.game, self.run_movie, "--category", self.rules,
                                           "--check-receipt", self.receipt)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("not a receipt", err)

    def test_nothing_in_a_receipt_says_whose_it_is(self):
        said = "ratnes: cannot open '/srv/somebody/secret/file' or %s\\n"
        faulty = self.false_ratnes("if args[0] == 'run':\n    leave(1, '', '%s' %% args[1])" % said)
        for executable in (RATNES, faulty):
            _, receipt = self.write(executable=executable)
            text = json.dumps(receipt)
            for word in (self.dir, os.path.basename(self.dir), "somebody", "secret", os.path.dirname(TOOL),
                         os.path.basename(self.run_movie)):
                self.assertNotIn(word, text)
        self.assertIn("file", receipt["reasons"][0]["text"])


# The CPU cycle on which a read of $2002 suppresses the second vblank flag if the PPU powers on
# two dots ahead at alignment 0, and sees nothing amiss if it is 0 dots or 1 dot ahead
# (tests/test_power_on_phase.py).
RACE_CYCLE = 57173


def race_rom():
    """Reads $2002 on RACE_CYCLE, and again 300 cycles later into $11. Then it sets $12 to 1,
    but 60,000 cycles (two frames) later if the second read had no vblank flag."""
    code = bytearray()
    _emit_exact_delay(code, RACE_CYCLE - 7 - 4)
    code.extend((0xAD, 0x02, 0x20))        # LDA $2002, which reads on RACE_CYCLE
    _emit_exact_delay(code, 300)
    code.extend((0xAD, 0x02, 0x20))        # LDA $2002
    code.extend((0x85, 0x11))              # STA $11
    code.extend((0x30, 0x03))              # BMI flagged
    late_jump = len(code)
    code.extend((0x4C, 0, 0))              # JMP late
    flagged = 0xC000 + len(code)
    code.extend((0xA9, 0x01, 0x85, 0x12))  # flagged: LDA #1; STA $12
    spin = 0xC000 + len(code)
    code.extend((0x4C, spin & 0xFF, spin >> 8))
    late = 0xC000 + len(code)
    code[late_jump + 1:late_jump + 3] = bytes((late & 0xFF, late >> 8))
    _emit_exact_delay(code, 60000)
    code.extend((0x4C, flagged & 0xFF, flagged >> 8))
    return _build_rom(code)


class SpeedrunPhases(Speedrun):
    def setUp(self):
        super().setUp()
        self.game = self.rom(race_rom())
        self.frames = pads(8, {0: START})

    def flag(self, alignment, dot_offset, get_first):
        """Bit 7 of $11 in one power-on state, from `ratnes run` alone."""
        movie = self.movie(self.frames, name="one.rnm", alignment=alignment)
        done = ratnes("run", self.game, "--movie", movie, "--peek", "0011",
                      "--power-on-dot-offset", dot_offset, "--power-on-get-first", get_first)
        self.assertEqual(done.returncode, 0, done.stderr)
        return bool(_parse_peeks(done.stdout)["0011"] & 0x80)

    def test_a_goal_that_depends_on_the_phase(self):
        category = self.category(splits={"start": "press-any:T", "end": "ram:ge:0011:80"})
        movie = self.movie(self.frames)
        code, report = self.judged("phases", self.game, movie, "--category", category, "--jobs", 3)
        self.assertEqual(code, 1)
        rows = report["states"]
        phases = [(r["alignment"], r["dot_offset"], r["get_first"]) for r in rows if r["ram"] == "fill:00"]
        self.assertEqual(phases, [(a, d, g) for a in range(4) for d in range(3) for g in range(2)])
        self.assertEqual([r["ram"] for r in rows[24:]], ["fill:ff", "stripes"])
        self.assertEqual([k for k, r in enumerate(rows) if r["recorded"]], [0])
        for row in rows[:24]:
            with self.subTest(row=row):
                reached = self.flag(row["alignment"], row["dot_offset"], row["get_first"])
                self.assertEqual(row["result"], "reached" if reached else "not reached")
                if row["alignment"] == 0:
                    self.assertEqual(reached, row["dot_offset"] < 2)
        count = report["count"]
        self.assertGreaterEqual(count["reached"], 4)
        self.assertGreaterEqual(count["not reached"], 2)
        self.assertEqual((sum(count.values()), count["not judged"]), (len(rows), 0))
        code, out, _ = self.tool("phases", self.game, movie, "--category", category)
        self.assertEqual(code, 1)
        self.assertIn("The goal is reached in %d of 26 power-on states." % count["reached"], out)

    def test_a_time_that_depends_on_the_phase(self):
        category = self.category(splits={"start": "press-any:T", "end": "ram:eq:0012:01"})
        code, report = self.judged("phases", self.game, self.movie(self.frames), "--category", category)
        self.assertEqual((code, report["count"]["reached"]), (0, 26))
        for row in report["states"][:24]:
            flagged = self.flag(row["alignment"], row["dot_offset"], row["get_first"])
            self.assertEqual(row["frames"], 3 if flagged else 5, row)
        slow = sum(row["frames"] == 5 for row in report["states"])
        self.assertGreaterEqual(slow, 2)
        _, out, _ = self.tool("phases", self.game, self.movie(self.frames), "--category", category)
        self.assertIn("  in 3 frames: %d states\n  in 5 frames: %d states\n" % (26 - slow, slow), out)

    def test_a_goal_that_depends_on_ram(self):
        # The program never writes $0300: the condition holds from the start, or never.
        category = self.category(splits={"start": "press-any:T", "end": "ram:eq:0300:FF"})
        movie = self.movie(self.frames, ram="fill:ff", alignment=6)
        _, report = self.judged("phases", self.game, movie, "--category", category, "--all")
        self.assertEqual(len(report["states"]), 3 * 24)
        for row in report["states"]:
            self.assertEqual(row["result"], "reached" if row["ram"] == "fill:ff" else "not reached", row)
        # Alignment 6 is alignment 2 on NTSC (crates/nes/src/clock.rt).
        recorded = [row for row in report["states"] if row["recorded"]]
        self.assertEqual([(r["ram"], r["alignment"]) for r in recorded], [("fill:ff", 2)])

    def test_the_phases_of_the_other_regions(self):
        # The PPU divides by 5 on both. A CPU cycle is 3.2 dots on PAL and 3 on Dendy.
        category = {"splits": {"start": "press-any:T", "end": "ram:eq:0012:01"}}
        for region, count in (("pal", 5 * 4 * 2), ("dendy", 5 * 3 * 2)):
            movie = self.movie(self.frames, region=region)
            _, report = self.judged("phases", self.game, movie, "--category", self.category(region=region, **category))
            self.assertEqual(len(report["states"]), count + 2)
            self.assertEqual(report["count"]["not judged"], 0)

    def test_an_error_is_not_a_lost_run(self):
        category = self.category(splits={"start": "press-any:T", "end": "ram:eq:0012:01"})
        faulty = self.false_ratnes("if args[0] == 'run' and 'state3.rnm' in args[3]:\n    leave(1)")
        movie = self.movie(self.frames)
        code, report = self.judged("phases", self.game, movie, "--category", category, executable=faulty)
        self.assertEqual(code, 2)
        self.assertEqual([k for k, r in enumerate(report["states"]) if r["result"] == "not judged"], [3])
        self.assertEqual(report["count"], {"reached": 25, "not reached": 0, "not judged": 1})


class SpeedrunLag(Speedrun):
    def test_lag_and_align_preserve_read_frames(self):
        rom = self.rom()
        both = ["f . %s %s" % (v, A if i % 2 else START) for i, v in enumerate(RUN)]
        movie = self.movie(both, port1="gamepad", alignment=1, extra_headers=["comment both ports"])
        totals = [0]
        for n in range(1, len(RUN) + 1):
            done = ratnes("run", rom, "--movie", movie, "--frames", n, "--time")
            self.assertEqual(done.returncode, 0, done.stderr)
            totals.append(int(dict(line.split(": ") for line in done.stdout.decode().splitlines())["lag"]))
        skipped = [k for k in range(len(RUN)) if totals[k] != totals[k + 1]]
        self.assertTrue(0 < len(skipped) < len(RUN))
        pad = Path(self.dir) / "input.pad"
        code, report = self.judged("lag", rom, movie, "--save-pads", pad)
        self.assertEqual(code, 0)
        self.assertEqual(report["lag-frames"], skipped)
        self.assertEqual(report["lag"], totals[-1])
        self.assertEqual(report["records"], len(RUN) - totals[-1])
        self.assertEqual(pad.read_text().splitlines(),
                         [line[4:].replace(" ", "|") for k, line in enumerate(both) if k not in skipped])
        self.assertEqual(hashlib.sha256(pad.read_bytes()).hexdigest(), report["pads-sha256"])
        out = Path(self.dir) / "out.rnm"
        code, aligned = self.judged("align", rom, movie, "--pads", pad, "--max-lag", len(skipped),
                                    "--save-movie", out)
        self.assertEqual((code, aligned["frames"], aligned["lag-frames"]), (0, len(RUN), skipped))
        self.assertEqual(aligned["pads-sha256"], report["pads-sha256"])
        self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), aligned["movie-sha256"])
        lines = out.read_text().splitlines()
        self.assertIn("comment both ports", lines)
        self.assertIn("power-on.alignment 1", lines)
        expected = ["f . ........ ........" if i in skipped else row for i, row in enumerate(both)]
        self.assertEqual([line for line in lines if line.startswith("f ")], expected)
        _, replay = self.judged("lag", rom, out)
        for field in ("movie-sha256", "pads-sha256", "lag-frames", "frames", "records"):
            self.assertEqual(aligned[field], replay[field])

    def test_align_single_record_and_respect_existing_files(self):
        rom = self.rom()
        movie = self.movie([BLANK])
        pad = self.save("a.pad", ".......A|........")
        out = Path(self.dir) / "new.rnm"
        args = ("align", rom, movie, "--pads", pad, "--save-movie", out)
        self.assertEqual(self.tool(*args, "--max-lag", 0)[0], 2)
        self.assertFalse(out.exists())
        code, report = self.judged(*args)
        self.assertEqual((code, report["records"]), (0, 1))
        self.assertEqual(report["lag-frames"], list(range(report["frames"] - 1)))
        self.assertTrue(out.read_text().endswith("f . .......A -\n"))
        original = out.read_bytes()
        self.assertEqual(self.tool(*args)[0], 2)
        self.assertEqual(out.read_bytes(), original)
        self.assertEqual(self.tool("lag", rom, movie, "--save-pads", pad)[0], 2)
        self.assertEqual(Path(pad).read_text(), ".......A|........")

    def test_all_lag_stops_at_limit(self):
        rom = self.rom(race_rom())
        movie = self.movie(RUN)
        code, report = self.judged("lag", rom, movie)
        self.assertEqual((code, report["lag-frames"], report["records"]), (0, list(range(20)), 0))
        self.assertEqual(report["replays"], 1)
        pad = self.save("blank.pad", "........|........\n" * 2)
        out = Path(self.dir) / "out.rnm"
        code, _, err = self.tool("align", rom, movie, "--pads", pad, "--save-movie", out, "--max-lag", 5)
        self.assertEqual(code, 2)
        self.assertIn("--max-lag", err)
        self.assertFalse(out.exists())

    def test_bad_pad_data_and_commands(self):
        rom = self.rom()
        movie = self.movie(RUN)
        out = Path(self.dir) / "out.rnm"
        for bad in ("", ".......A|.......B", ".......A|.......A", "........|........x",
                    "........ ........", "........|........\n\n", b"\xff....A..|........", "-|........"):
            pad = self.save("bad.pad", bad)
            code, _, err = self.tool("align", rom, movie, "--pads", pad, "--save-movie", out)
            self.assertEqual(code, 2, bad)
            self.assertNotIn("Traceback", err)
            self.assertFalse(out.exists())
        for row in ["f r ........ -", "f p ........ -", "f .+04 ........ -"]:
            self.assertEqual(self.tool("lag", rom, self.movie([row] + RUN))[0], 2)
        self.assertEqual(self.tool("lag", rom, self.movie(RUN, events=["e 100 . ........ ........"]))[0], 2)

    def test_corrupt_replay_does_not_export(self):
        rom = self.rom()
        movie = self.movie(RUN)
        out = Path(self.dir) / "output.pad"
        for field in ("lag: 55", "frames: 1", "lag: 3\nlag: 3"):
            exe = self.false_ratnes("\n".join([
                "if args[0] == 'run':",
                "    code, out, err = real(args)",
                "    key = %r" % field.split(":")[0],
                "    leave(code, ''.join(%r + '\\n' if s.startswith(key + ':') else s "
                "for s in out.splitlines(True)), err)" % field,
            ]))
            code, _, err = self.tool("lag", rom, movie, "--save-pads", out, executable=exe)
            self.assertEqual(code, 2)
            self.assertIn("could not judge", err)
            self.assertFalse(out.exists())

    def test_invalid_lag_list_does_not_fall_back(self):
        rom = self.rom()
        movie = self.movie(RUN)
        out = Path(self.dir) / "out.pad"
        for rows in [[], [1, 0], [0, 0], [0, 20], [0, -1], [0, "1?"]]:
            text = "".join("lag-frame %s\n" % v for v in rows)
            exe = self.false_ratnes("\n".join([
                "if '--lag-frames' in args:",
                "    leave(0, %r + 'frames: 20\\nlag: 2\\ncycles: 3\\nmaster: 36\\n')" % text,
            ]))
            code, _, err = self.tool("lag", rom, movie, "--save-pads", out, executable=exe)
            self.assertEqual(code, 2, rows)
            self.assertIn("could not judge", err)
            self.assertFalse(out.exists())

    def test_report_and_older_release_agree(self):
        rom = self.rom()
        movie = self.movie(RUN)
        pad = self.save("new.pad", ".......A|........\n" * 6)
        older = self.false_ratnes("if '--lag-frames' in args: leave(1, '', 'usage: ratnes --version\\n')",
                                  "older")
        # Calculate every lag position independently, even on a release without the flag.
        recent = self.false_ratnes("\n".join([
            "if '--lag-frames' in args:",
            "    args.remove('--lag-frames')",
            "    code, out, err = real(args)",
            "    count = int(dict(s.split(': ') for s in out.splitlines())['frames'])",
            "    prev, text = 0, ''",
            "    for i in range(count):",
            "        prefix = real(args + ['--frames', str(i + 1)])[1]",
            "        total = int(dict(s.split(': ') for s in prefix.splitlines())['lag'])",
            "        if total > prev: text += 'lag-frame %d\\n' % i",
            "        prev = total",
            "    leave(code, text + out, err)",
        ]), "newer")
        a, b = Path(self.dir) / "a.rnm", Path(self.dir) / "b.rnm"
        args = ("align", rom, movie, "--pads", pad, "--save-movie")
        first, slow = self.judged(*args, a, executable=older)
        second, fast = self.judged(*args, b, executable=recent)
        self.assertEqual((first, second), (0, 0))
        self.assertEqual(a.read_bytes(), b.read_bytes())
        self.assertGreater(slow.pop("replays"), fast.pop("replays"))
        self.assertEqual(slow, fast)
        code, report = self.judged("lag", rom, b, executable=recent)
        self.assertEqual((code, report.pop("replays"), report), (0, 1, fast))

        hint = self.save("last.json", json.dumps(report))
        stale = self.save("stale.json", '{"lag-frames":[1,3,4,2000]}')
        for name, exe, prior in (("first", recent, hint), ("changed", recent, stale), ("old", older, stale)):
            out = Path(self.dir) / (name + ".rnm")
            code, retry = self.judged(*args, out, "--lag-hint", prior, executable=exe)
            self.assertEqual(code, 0)
            self.assertEqual(out.read_bytes(), a.read_bytes())
            replays = retry.pop("replays")
            self.assertEqual(retry, fast)
            if name == "first":
                self.assertEqual(replays, 1)
            else:
                self.assertGreater(replays, 1)

    def test_bad_lag_hints_do_not_create_a_movie(self):
        rom = self.rom()
        movie = self.movie(RUN)
        pad = self.save("one.pad", ".......A|........\n")
        out = Path(self.dir) / "out.rnm"
        args = ("align", rom, movie, "--pads", pad, "--save-movie", out, "--lag-hint")
        for values in (None, 0, [0, True], [0, 1.0], ["2"], [-1], [2, 2], [3, 1], [1 << 64]):
            hint = self.save("bad.json", json.dumps({"lag-frames": values}))
            code, _, err = self.tool(*args, hint)
            self.assertEqual(code, 2, values)
            self.assertIn("--lag-hint", err)
            self.assertFalse(out.exists())
        for text in ("[", "[]", "{}"):
            self.assertEqual(self.tool(*args, self.save("bad.json", text))[0], 2)
            self.assertFalse(out.exists())
        hint = self.save("long.json", '{"lag-frames":[0,1,2,3,4]}')
        self.assertEqual(self.tool(*args, hint, "--max-lag", 0)[0], 2)
        self.assertFalse(out.exists())

    def test_alignment_remeasures_the_suffix(self):
        # The third provisional gap disappears after the first two moves.
        # Refuse an excess only after the earlier records have been lined up.
        class Changing(lag.Timeline):
            def write_movie(self):
                pass

            def report(self):
                return next(self.reports)

        pairs = [(1, 0), (2, 0), (4, 0), (8, 0), (16, 0)]
        trial = Changing(None, None, None, None, "", [True, True], pairs)
        trial.limit = 2
        trial.reports = iter([[0, 1, 4], [0, 3], [0, 3]])
        self.assertEqual(lag.measure(trial, True), [0, 3])
        self.assertEqual(trial.frames, [(0, 0), *pairs[:2], (0, 0), *pairs[2:]])

    def test_every_short_lag_pattern_with_and_without_insertions(self):
        for pattern in product((0, 1), repeat=8):
            skipped = [i for i, flag in enumerate(pattern) if flag]
            self.assertEqual(lag.scan(8, lambda end: sum(pattern[:end])), skipped)
            rows = [i for i, flag in enumerate(pattern) if not flag] + [8]

            def insert(first, count):
                rows[first:first] = [None] * count

            self.assertEqual(lag.scan(len(rows), lambda end: sum(pattern[:end]), insert), skipped)
            self.assertEqual(rows, [None if i in skipped else i for i in range(9)])


class SpeedrunCheckpoints(Speedrun):
    def test_shift_shortlist_and_winner_match_full_replays(self):
        args = ["shift", self.rom(), self.movie(RUN), "--category", self.category(),
                "--button", "A", "--frame", 11, "--radius", 4]
        # The preceding hold ends on 9, so moving the isolated press earlier
        # would join it. Two later positions pass the test at frame 13.
        _, full = self.judged(*args)
        out = os.path.join(self.dir, "pick.rnm")
        code, fast = self.judged(*args, "--screen-at", 13, "end", "--save-best", out, "--jobs", 2)
        self.assertEqual(code, 0, fast)
        self.assertEqual([t["offset"] for t in fast["trials"]], [0, 1, 2])
        self.assertEqual(fast["trials"], full["trials"][:3])
        self.assertEqual(fast["best"], full["best"])
        self.assertEqual(fast["best"]["movie-sha256"], hashlib.sha256(Path(out).read_bytes()).hexdigest())
        self.assertEqual(fast["screen"]["matched"], 2)
        self.assertEqual(fast["screen"]["edits"], 4)
        self.assertIn("2 of 4 edits matched end", self.tool(*args, "--screen-at", 13, "end")[1])

    def test_retime_shards_and_cached_winner(self):
        path = os.path.join(self.dir, "trials")
        args = ["retime", self.rom(), self.movie(RUN), "--category", self.category(),
                "--window", 5, 12, "--remove", 1]
        _, full = self.judged(*args)
        args += ["--screen-at", 10, "end", "--trial-dir", path]
        parts = [self.judged(*args, "--shard", i, 2)[1] for i in (1, 2)]
        code, fast = self.judged(*args)
        self.assertEqual(code, 0)
        self.assertEqual(fast["best"], full["best"])
        self.assertEqual(fast["saved-frames"], 1)
        self.assertGreater(fast["screen"]["matched"], 0)
        self.assertEqual(fast["screen"]["matched"], fast["reused"])
        self.assertEqual({r["movie-sha256"] for p in parts for r in p["trials"]},
                         {r["movie-sha256"] for r in fast["trials"]})
        for row in fast["trials"]:
            self.assertIn(row, full["trials"])
        _, short = self.judged(*args[:-5], "--screen-at", 19, "end")
        self.assertEqual(short["screen"]["too-short"], len(full["trials"]) - 1)
        self.assertEqual(short["trials"], full["trials"][:1])

    def test_splice_can_finish_with_a_rejected_original(self):
        rom = self.rom()
        first = self.movie(pads(20, {4: START, 6: A}))
        donor = self.movie(pads(20, {8: A, 9: A}), name="donor.rnm")
        args = ["splice", rom, first, donor, "--category", self.category(), "--window", 5, 12]
        _, full = self.judged(*args)
        code, fast = self.judged(*args, "--screen-at", 9, "end")
        self.assertEqual(code, 0)
        self.assertEqual(fast["best"], full["best"])
        self.assertEqual([r["begin"] for r in fast["trials"]], [None, 7])
        self.assertEqual(fast["screen"]["matched"], 1)
        code, none = self.judged(*args, "--screen-at", 8, "end")
        self.assertEqual(code, 1)
        self.assertEqual(none["trials"], full["trials"][:1])

    def test_check_frame_zero_and_multiple_conditions(self):
        rom = self.rom()
        category = self.category(splits=dict(SPLITS, zero="ram:eq:0002:00,le:0002:04"))
        code, report = self.judged("retime", rom, self.movie(RUN), "--category", category,
                                   "--window", 0, 12, "--remove", 1, "--screen-at", 0, "zero")
        self.assertEqual(code, 0, report)
        self.assertGreater(report["screen"]["matched"], 0)
        self.assertEqual(report["screen"]["matched"], report["screen"]["edits"])
        tests = checkpoints.conditions("ram:eq:1+2:1234,ne:2+1:1234,ge:1:12,le:2:34")
        self.assertTrue(checkpoints.matches(bytes.fromhex("001234"), tests))
        self.assertFalse(checkpoints.matches(bytes.fromhex("003412"), tests))

    def test_batches_preserve_the_original_and_count_every_edit(self):
        rom = self.rom()
        run = RUN + [A, BLANK] * 69
        code, report = self.judged("retime", rom, self.movie(run), "--category", self.category(),
                                   "--window", 20, len(run) - 1, "--remove", 1,
                                   "--screen-at", 4, "end")
        self.assertEqual(code, 0)
        self.assertEqual(len(report["trials"]), 1)
        self.assertEqual(report["best"]["frames"], RUN_FRAMES)
        self.assertEqual(report["screen"]["matched"], 0)
        self.assertEqual(report["screen"]["edits"], 138)
        self.assertGreater(report["screen"]["batches"], 1)
        self.assertLess(report["screen"]["replayed-frames"], 138 * 5)

    def test_pal_checkpoint_and_console_command(self):
        rom = self.rom(build_counter_rom(pal=True))
        cat = self.category(region="pal")
        movie = self.movie(RUN, region="pal")
        args = ["retime", rom, movie, "--category", cat, "--window", 5, 12, "--remove", 1]
        _, full = self.judged(*args)
        code, report = self.judged(*args, "--screen-at", 10, "end")
        self.assertEqual(code, 0)
        self.assertGreater(report["screen"]["matched"], 0)
        self.assertEqual(report["best"], full["best"])
        self.movie(RUN + ["f r %s -" % BLANK], region="pal")
        code, _, err = self.tool(*args, "--screen-at", 10, "end")
        self.assertEqual(code, 2)
        self.assertIn("console commands", err)

    def test_no_guess_on_a_missing_or_broken_checkpoint(self):
        args = ["retime", self.rom(), self.movie(RUN), "--category", self.category(),
                "--window", 5, 10, "--remove", 1]
        for event in ("ram:eq:800:01", "ram:ge:0002:01@2", "ram:lt:1:00", "ram:ge:0+z:1"):
            with self.assertRaises(movies.MovieError):
                checkpoints.conditions(event)
        for frame, name in ((-1, "end"), (3, "absent"), (5, "start")):
            self.assertEqual(self.tool(*args, "--screen-at", frame, name)[0], 2)
        fake = self.false_ratnes("if args[0] == 'pipe': leave(0, 'ok bye\\n')")
        out = os.path.join(self.dir, "no.rnm")
        code, _, err = self.tool(*args, "--screen-at", 12, "end", "--save-best", out, executable=fake)
        self.assertEqual(code, 2)
        self.assertIn("checkpoint transcript", err)
        self.assertFalse(os.path.exists(out))

    def test_check_counters_and_restore_against_first_replay(self):
        ram = b"ok peek 0000 " + b"00" * 2048
        raw = [b"ok ratnes-pipe 1 ntsc 256 240 48000", b"ok skipped 2 2 2 9", b"ok saved 4",
               b"ok skipped 1 3 3 11", ram, b"ok loaded 2 9", b"ok skipped 1 4 3 11", ram, b"ok bye"]
        self.assertEqual(checkpoints.replies(raw, "ntsc", 2, 1, 2), [bytes(2048)])
        for i, value in [(5, b"ok loaded 2 8"), (6, b"ok skipped 1 3 3 11"),
                         (6, b"ok skipped 1 4 3 10"), (6, b"ok skipped 1 4 3 " + b"9" * 5000),
                         (7, ram[:-2] + b"11"), (7, ram[:-2])]:
            with self.assertRaises(Unjudged):
                checkpoints.replies(raw[:i] + [value] + raw[i + 1:], "ntsc", 2, 1, 2)


class SpeedrunShift(Speedrun):
    def test_window_tests_each_hold_independently_and_replays_the_original_once(self):
        rom = self.rom()
        movie = self.movie(pads(22, {4: START, 8: A, 9: A, 14: A, 18: A}))
        path = os.path.join(self.dir, "winner.rnm")
        args = ["shift", rom, movie, "--category", self.category(), "--button", "A",
                "--window", 8, 14, "--radius", 2]
        code, report = self.judged(*args, "--save-best", path, "--jobs", 3)
        self.assertEqual(code, 0, report)
        self.assertEqual((code, report), self.judged(*args))
        self.assertEqual(report["holds"], [{"begin": 8, "stop": 10}, {"begin": 14, "stop": 15}])
        self.assertEqual([(row["begin"], row["offset"]) for row in report["trials"]],
                         [(8, i) for i in (-2, -1, 0, 1, 2)] + [(14, i) for i in (-2, -1, 1, 2)])
        best = report["best"]
        self.assertEqual((best["begin"], best["offset"], report["saved-frames"]), (14, -2, 2))
        with open(path, encoding="utf-8") as f:
            frames = movies.parse(f.read()).frames
        self.assertEqual([i for i, frame in enumerate(frames) if frame.pads[0] & 1], [8, 9, 12, 18])
        self.assertIn("Best offset -2 for the press at frame 14", self.tool(*args)[1])

    def test_window_selects_only_press_starts_and_refuses_bad_ranges(self):
        rom = self.rom()
        args = ["shift", rom, self.movie(RUN), "--category", self.category(),
                "--button", "A", "--radius", 1]
        for window in [(9, 10), (11, 8), (0, len(RUN)), (-1, 11)]:
            self.assertEqual(self.tool(*args, "--window", *window)[0], 2)
        self.assertEqual(self.tool(*args, "--window", 8, 11, "--frame", 8)[0], 2)
        code, report = self.judged(*args, "--window", 9, 11)
        self.assertEqual(code, 0)
        self.assertEqual(report["holds"], [{"begin": 11, "stop": 12}])
        self.assertEqual(report["best"]["offset"], 0)
        self.assertIn("original movie wins", self.tool(*args, "--window", 8, 11)[1])

    def test_move_just_the_press(self):
        rom = self.rom()
        path = os.path.join(self.dir, "earlier.rnm")
        movie = self.movie(pads(19, {4: START, 6: A, 10: A, 11: A, 12: A}))
        code, report = self.judged("shift", rom, movie, "--category", self.category(),
                                   "--button", "A", "--frame", 11, "--edge", "press",
                                   "--radius", 6, "--save-best", path)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["edge"], "press")
        self.assertEqual([r["offset"] for r in report["trials"]], [-2, -1, 0, 1, 2])
        self.assertEqual(report["trials"][-1]["verdict"], "REJECTED")
        self.assertEqual((report["best"]["offset"], report["saved-frames"]), (-2, 2))
        with open(path, encoding="utf-8") as f:
            frames = movies.parse(f.read()).frames
        self.assertEqual([i for i, frame in enumerate(frames) if frame.pads[0] & 1], [6, 8, 9, 10, 11, 12])

    def test_move_just_the_release(self):
        rom = self.rom()
        path = os.path.join(self.dir, "longer.rnm")
        movie = self.movie(pads(20, {4: START, 8: A, 9: A, 13: A}))
        args = ["shift", rom, movie, "--category", self.category(), "--button", "A",
                "--frame", 8, "--edge", "release", "--radius", 6]
        code, report = self.judged(*args, "--save-best", path)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["edge"], "release")
        self.assertEqual([r["offset"] for r in report["trials"]], [-1, 0, 1, 2])
        self.assertEqual((report["best"]["offset"], report["saved-frames"]), (1, 3))
        with open(path, encoding="utf-8") as f:
            frames = movies.parse(f.read()).frames
        self.assertEqual([i for i, frame in enumerate(frames) if frame.pads[0] & 1], [8, 9, 10, 13])
        self.assertIn("Moving only the release", self.tool(*args)[1])

    def test_save_fastest_verified_movie(self):
        rom = self.rom()
        category = self.category()
        original = self.movie(pads(22, {4: START, 8: A, 9: A, 14: A}))
        path = os.path.join(self.dir, "winner.rnm")
        args = ["shift", rom, original, "--category", category, "--button", "A",
                "--frame", "14", "--radius", "5"]
        code, report = self.judged(*args, "--save-best", path, "--jobs", "2")
        self.assertEqual(code, 0, report)
        self.assertEqual((code, report), self.judged(*args))
        self.assertEqual([r["offset"] for r in report["trials"]], list(range(-3, 6)))
        self.assertEqual((report["begin"], report["stop"]), (14, 15))
        best = report["best"]
        self.assertEqual((best["offset"], best["frames"], report["saved-frames"]), (-3, 8, 3))
        code, receipt = self.judged("verify", rom, path, "--category", category)
        self.assertEqual(code, 0)
        self.assertEqual(receipt["movie-sha256"], best["movie-sha256"])
        self.assertEqual(receipt["interval"]["master"], best["master"])
        self.assertEqual(self.tool(*args, "--save-best", original)[0], 2)
        self.assertEqual(self.judged("verify", rom, original, "--category", category)[1]["interval"]["frames"], 11)

    def test_tie_break_and_press_length(self):
        rom = self.rom()
        args = ["shift", rom, self.movie(RUN), "--category", self.category(), "--frame", 9,
                "--button", "A", "--radius", 2]
        code, report = self.judged(*args)
        self.assertEqual(code, 0)
        self.assertEqual(report["best"]["offset"], 0)
        self.assertEqual([r["offset"] for r in report["trials"]], [-2, -1, 0])
        path = os.path.join(self.dir, "first.rnm")
        code, report = self.judged(*args, "--tie-break", "first", "--save-best", path)
        self.assertEqual(code, 0)
        self.assertEqual((report["best"]["offset"], report["saved-master"]), (-2, 0))
        with open(path, encoding="utf-8") as f:
            parsed = movies.parse(f.read())
        self.assertEqual([i for i, frame in enumerate(parsed.frames) if frame.pads[0] & 1], [6, 7, 11])
        self.assertEqual(self.tool(*args, "--tie-break", "nowhere")[0], 2)
        code, out, err = self.tool(*args, "--tie-break", "first")
        self.assertEqual(code, 0, err)
        self.assertIn("Best offset -2", out)

    def test_pad_two_and_category_rules(self):
        rom = self.rom()
        second = pads(len(RUN), {7: "R.......", 8: ".L......"})
        movie = self.movie(["f . %s %s" % pair for pair in zip(RUN, second)], port1="gamepad")
        category = self.category(input_rules={"opposite-directions": False})
        args = ["shift", rom, movie, "--category", category, "--frame", 8,
                "--button", "L", "--pad", 2, "--radius", 1]
        code, report = self.judged(*args)
        self.assertEqual(code, 0, report)
        self.assertEqual([r["verdict"] for r in report["trials"]], ["REJECTED", "VERIFIED", "VERIFIED"])
        self.assertEqual(report["best"]["offset"], 0)
        self.category(input_rules={"controller-2": False})
        path = os.path.join(self.dir, "none.rnm")
        code, report = self.judged(*args, "--save-best", path)
        self.assertEqual((code, report["best"]), (1, None))
        self.assertFalse(os.path.exists(path))

    def test_unjudged_replay_and_unsupported_inputs(self):
        rom = self.rom()
        movie = self.movie(RUN)
        path = os.path.join(self.dir, "none.rnm")
        args = ["shift", rom, movie, "--category", self.category(), "--frame", 8, "--button", "A",
                "--radius", 1, "--save-best", path]
        faulty = self.false_ratnes("if args[0] == 'run':\n"
                                   "    with open(args[3]) as f:\n"
                                   "        if [l for l in f if l.startswith('f ')][7].split()[2].endswith('A'):\n"
                                   "            leave(1)")
        code, report = self.judged(*args, executable=faulty)
        self.assertEqual((code, report["best"]), (2, None))
        self.assertEqual([r["verdict"] for r in report["trials"]], ["INCONCLUSIVE", "VERIFIED"])
        self.assertEqual(self.tool(*args, "--frame", 10)[0], 2)
        self.assertEqual(self.tool(*args, "--frame", 100)[0], 2)
        self.movie(RUN, events=["e 100 . ........ ........"])
        code, _, err = self.tool(*args)
        self.assertEqual(code, 2)
        self.assertIn("cycle-stamped", err)
        self.assertFalse(os.path.exists(path))


class SpeedrunTrials(Speedrun):
    def setUp(self):
        super().setUp()
        self.romfile = self.rom()
        self.runfile = self.movie(pads(22, {4: START, 8: A, 9: A, 14: A, 18: A}))
        self.categoryfile = self.category()
        self.args = ["shift", self.romfile, self.runfile, "--category", self.categoryfile,
                     "--button", "A", "--window", 8, 14, "--radius", 2]
        self.store = Path(self.dir) / "replays"
        self.output = Path(self.dir) / "winner.rnm"

    def test_missing_endpoint_takes_one_run_for_an_edit_and_two_for_verify(self):
        trace = Path(self.dir) / "trace"
        exe = self.false_ratnes("if args[0] == 'run':\n    open(%r, 'a').write('x')" % str(trace))
        args = ["retime", self.romfile, self.movie(RUN), "--category", self.categoryfile,
                "--remove", 1, "--window", 11, 11, "--trial-dir", self.store]
        code, report = self.judged(*args, executable=exe)
        original, miss = report["trials"]
        self.assertEqual((code, original["verdict"], miss["verdict"]), (0, "VERIFIED", "REJECTED"))
        self.assertEqual(trace.read_text(), "xx")
        record, = self.store.glob("*/%s.json" % miss["movie-sha256"])
        short = json.loads(record.read_bytes())["receipt"]
        self.assertEqual((short["format"], short["missing"]), (verdict.MISSED, ["end"]))
        self.assertEqual(short["replay"]["frames"], 19)
        self.assertIsNone(short["splits"])
        with self.assertRaises(ValueError):
            verdict.read_receipt(self.save("short.json", json.dumps(short)))
        trace.write_text("")
        code, again = self.judged(*args, executable=exe)
        self.assertEqual((code, again["trials"], again["reused"], trace.read_text()),
                         (0, report["trials"], 1, "x"))
        edited = self.movie(RUN[:11] + RUN[12:], name="edited.rnm")
        code, full = self.judged("verify", self.romfile, edited, "--category", self.categoryfile, executable=exe)
        self.assertEqual((code, trace.read_text(), full["reasons"]), (1, "xxx", miss["reasons"]))
        self.assertEqual(full["replay"], short["replay"])
        self.assertEqual(full["splits"]["first"]["frame"], 8)
        self.assertIsNotNone(full["final-state-sha256"])

    def test_missed_optional_split_still_times_the_edit(self):
        path = self.category(splits=dict(SPLITS, extra="ram:ge:0002:04"))
        args = ["retime", self.romfile, self.runfile, "--category", path,
                "--remove", 1, "--window", 18, 18, "--tie-break", "extra"]
        code, report = self.judged(*args)
        original, edit = report["trials"]
        self.assertEqual((code, edit["verdict"], edit["master"]), (0, "VERIFIED", original["master"]))
        self.assertIsNone(edit["tie-master"])

    def test_broken_output_with_a_missing_goal_cannot_be_reused(self):
        exe = self.false_ratnes(
            "if args[0] == 'run':\n"
            "    code, out, err = real(args)\n"
            "    if code == 1: leave(code, out.replace('cycles: ', 'lost: '), err)\n"
            "    leave(code, out, err)")
        args = ["retime", self.romfile, self.movie(RUN), "--category", self.categoryfile,
                "--remove", 1, "--window", 11, 11, "--trial-dir", self.store, "--save-best", self.output]
        code, report = self.judged(*args, executable=exe)
        edit = report["trials"][1]
        self.assertEqual((code, edit["verdict"], report["best"]), (2, "INCONCLUSIVE", None))
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.store.glob("*/%s.json" % edit["movie-sha256"])))

    def test_shards_include_the_original_and_fill_exactly_the_gaps_on_resume(self):
        code, full = self.judged(*self.args)
        self.assertEqual(code, 0)
        edits = [row for row in full["trials"] if row["offset"]]
        for part in (3, 1):
            code, report = self.judged(*self.args, "--shard", part, 3, "--trial-dir", self.store, "--jobs", 2)
            self.assertEqual((code, report["reused"]), (0, 0))
            self.assertEqual(report["shard"], {"index": part, "count": 3, "total-edits": len(edits)})
            self.assertEqual([r for r in report["trials"] if r["offset"]], edits[part - 1::3])
            self.assertEqual([r for r in report["trials"] if not r["offset"]],
                             [r for r in full["trials"] if not r["offset"]])
        code, report = self.judged(*self.args, "--trial-dir", self.store, "--save-best", self.output)
        self.assertEqual(report.pop("reused"), len(edits) - len(edits[1::3]))
        self.assertEqual((code, report), (0, full))
        self.assertEqual(hashlib.sha256(self.output.read_bytes()).hexdigest(), full["best"]["movie-sha256"])

    def test_zero_offset_joins_are_edits_and_a_cached_winner_gets_replayed(self):
        first = self.movie(pads(20, {4: START, 6: A}))
        donor = self.movie(pads(20, {8: A, 9: A}), name="donor.rnm")
        args = ["splice", self.romfile, first, donor, "--category", self.categoryfile, "--window", 5, 12,
                "--trial-dir", self.store]
        trace = Path(self.dir) / "trace"
        exe = self.false_ratnes("if args[0] == 'run':\n    open(%r, 'a').write('x')" % str(trace))
        for part, expected in [(1, [None, 5, 9]), (2, [None, 7])]:
            code, report = self.judged(*args, "--shard", part, 2, executable=exe)
            self.assertEqual(code, 2 - part, report)
            self.assertEqual([r["begin"] for r in report["trials"]], expected)
        trace.write_text("")
        code, report = self.judged(*args, "--save-best", self.output, executable=exe)
        self.assertEqual((code, report["reused"], report["best"]["begin"]), (0, 3, 7))
        # The original misses the end and takes two runs. The winning join takes one.
        self.assertEqual(trace.read_text(), "xxx")
        self.assertEqual(self.judged(*args)[1]["reused"], 0)

    def test_retime_rejects_damaged_receipts_and_separates_categories(self):
        args = ["retime", self.romfile, self.runfile, "--remove", 1, "--window", 6, 15,
                "--trial-dir", self.store, "--category"]
        code, report = self.judged(*args, self.categoryfile)
        self.assertEqual((code, report["reused"]), (0, 0))
        winner = report["best"]["movie-sha256"]
        record, = self.store.glob("*/%s.json" % winner)
        data = json.loads(record.read_bytes())
        data["receipt"]["interval"]["master"] -= 1
        record.write_text(json.dumps(data))
        code, _, err = self.tool(*args, self.categoryfile, "--save-best", self.output)
        self.assertEqual(code, 2)
        self.assertIn("trial record", err)
        self.assertFalse(self.output.exists())
        other = self.category(name="other.json", interval="start..first")
        self.assertEqual(self.judged(*args, other)[1]["reused"], 0)

    def test_unjudged_trials_retry_and_bad_shards_cannot_save(self):
        for pair in [(0, 2), (3, 2), (1, 0)]:
            self.assertEqual(self.tool(*self.args, "--shard", *pair, "--save-best", self.output)[0], 2)
        flag = self.save("block", "1")
        exe = self.false_ratnes("if args[0] == 'run' and os.path.exists(%r): leave(3)" % flag)
        args = self.args + ["--trial-dir", self.store, "--shard", 1, 4, "--save-best", self.output]
        code, report = self.judged(*args, executable=exe)
        self.assertEqual((code, report["best"]), (2, None))
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.store.glob("*/*.json")), [])
        os.remove(flag)
        code, report = self.judged(*args, executable=exe)
        self.assertEqual((code, report["reused"]), (0, 0))


class SpeedrunSplice(Speedrun):
    def test_empty_movies_are_rejected_before_the_boundary_scan(self):
        rom = self.rom()
        empty = self.movie([], name="empty.rnm")
        full = self.movie(RUN)
        category = self.category()
        for first, donor in ((empty, full), (full, empty)):
            for extra in ([], ["--donor-window", 0, 0, "--match-ram", "0001"]):
                args = ["splice", rom, first, donor, "--category", category, "--window", 0, 0]
                self.assertEqual(self.tool(*args, *extra)[0], 2)

    def test_match_ram_extends_a_partial_run_at_its_last_boundary(self):
        rom = self.rom()
        first = self.movie(pads(7, {4: START, 6: A}))
        donor = self.movie(pads(20, {8: A, 9: A, 10: A}), name="later.rnm")
        path = os.path.join(self.dir, "extended.rnm")
        category = self.category()
        args = ["splice", rom, first, donor, "--category", category, "--window", 7, 7]
        # Before frame 7 the opening has one A counted and A held. Only
        # donor boundary 9 agrees. The two following presses reach the end.
        code, joined = self.judged(*args, "--donor-window", 7, 11, "--match-ram", "0001+2",
                                   "--save-best", path, "--screen-at", 8, "end")
        self.assertEqual(code, 0)
        self.assertEqual((joined["pairs"], joined["eligible"], joined["offsets"]), (5, 1, [2]))
        self.assertEqual(joined["match-ram"], [1, 2])
        self.assertEqual(joined["screen"]["matched"], 1)
        self.assertEqual([row["verdict"] for row in joined["trials"]], ["REJECTED", "VERIFIED"])
        self.assertEqual((joined["best"]["begin"], joined["best"]["stop"]), (7, 9))
        _, exact = self.judged(*args, "--offset", 2)
        self.assertEqual(joined["trials"], exact["trials"])
        code, receipt = self.judged("verify", rom, path, "--category", category)
        self.assertEqual((code, receipt["interval"]["frames"]), (0, 5))
        self.assertEqual(joined["best"]["movie-sha256"], receipt["movie-sha256"])

    def test_matching_reduces_only_identical_movies_across_gaps(self):
        for left, right in product(product(range(2), repeat=4), repeat=2):
            for a, b in [("01100", "1001"), ("00000", "0000"), ("10101", "1010")]:
                expected = {left: (None, None, 0)}
                count = 0
                for i, x in enumerate(a):
                    for j, y in enumerate(b):
                        if x == y:
                            expected.setdefault(left[:i] + right[j:], (i, j, j - i))
                            count += 1
                report = {"eligible": 0}
                actual = list(splice.matching(left, right, enumerate(a), enumerate(b), report))
                self.assertEqual(actual, list(expected.values()))
                self.assertEqual(count, report["eligible"])

    def test_matching_from_power_on_and_no_match(self):
        rom = self.rom()
        first = self.movie(RUN)
        args = ["splice", rom, first, first, "--category", self.category(), "--match-ram", "2"]
        code, report = self.judged(*args, "--window", 0, 0, "--donor-window", 0, 0)
        self.assertEqual((code, report["eligible"], len(report["trials"])), (0, 1, 1))
        args += ["--window", 1, 3, "--donor-window", 12, 14]
        code, report = self.judged(*args)
        self.assertEqual((code, report["eligible"], report["pairs"], report["offsets"]), (0, 0, 9, []))
        self.assertIn("RAM matched at 0 of 9", self.tool(*args)[1])

    def test_matching_rejects_invalid_ranges_inputs_and_transcripts(self):
        rom = self.rom()
        first = self.movie(RUN)
        args = ["splice", rom, first, first, "--category", self.category(), "--window", 4, 11]
        target = ["--donor-window", 3, 10]
        for extra in (target, ["--match-ram", "2"], ["--donor-window", 6, 20, "--match-ram", "2"],
                      target + ["--match-ram", "2", "--offset", 0]):
            self.assertEqual(self.tool(*args, *extra)[0], 2)
        for cells in ("", "0x02", "01+1", "0002+", "800", "Z"):
            self.assertEqual(self.tool(*args, *target, "--match-ram", cells)[0], 2)
        fake = self.false_ratnes("if args[0] == 'pipe': leave(0, 'ok bye\\n')")
        code, _, err = self.tool(*args, *target, "--match-ram", "02", executable=fake)
        self.assertEqual(code, 2)
        self.assertIn("checkpoint transcript", err)

    def test_join_reduction_agrees_with_enumerating_each_cut(self):
        inputs = [movies.Frame((i, 0), False, False, False) for i in range(2)]
        offsets = [-1, 0, 1]
        for left, right in product(product(inputs, repeat=5), repeat=2):
            expected = {left: (None, None, 0)}
            for d in offsets:
                for i in range(1, 4):
                    expected.setdefault(left[:i] + right[i + d:], (i, i + d, d))
            edits = list(splice.changes(left, right, (1, 3), offsets))
            self.assertEqual(edits, list(expected.values()))

    def test_the_two_movies_can_finish_together_when_neither_can_alone(self):
        rom = self.rom()
        first = self.movie(pads(20, {4: START, 6: A}))
        donor = self.movie(pads(20, {8: A, 9: A}), name="donor.rnm")
        path = os.path.join(self.dir, "joined.rnm")
        category = self.category()
        args = ["splice", rom, first, donor, "--category", category, "--window", 5, 12]
        for movie in (first, donor):
            self.assertEqual(self.judged("verify", rom, movie, "--category", category)[0], 1)
        code, report = self.judged(*args, "--jobs", 2, "--save-best", path)
        self.assertEqual(code, 0, report)
        self.assertEqual((code, report), self.judged(*args))
        self.assertEqual([row["begin"] for row in report["trials"]], [None, 5, 7, 9])
        self.assertEqual((report["best"]["begin"], report["best"]["stop"]), (7, 7))
        self.assertIsNone(report["saved-frames"])
        self.assertIn("Best join at frame 7 with donor frame 7", self.tool(*args)[1])
        code, receipt = self.judged("verify", rom, path, "--category", category)
        self.assertEqual((code, receipt["interval"]["frames"]), (0, 6))
        self.assertEqual(receipt["movie-sha256"], report["best"]["movie-sha256"])
        self.assertEqual(self.tool(*args, "--save-best", path)[0], 2)

    def test_offset_moves_the_donor_on_both_controllers_and_preserves_the_header(self):
        rom = self.rom()
        first = self.movie(["f . %s %s" % (p, BLANK) for p in RUN], port1="gamepad",
                           extra_headers=["comment first movie"])
        pads1 = pads(19, {8: A, 9: A, 10: A})
        pads2 = pads(19, {9: START})
        donor = self.movie(["f . %s %s" % p for p in zip(pads1, pads2)], port1="gamepad",
                           name="donor.rnm", extra_headers=["comment second movie"])
        output = os.path.join(self.dir, "joined.rnm")
        category = self.category()
        args = ["splice", rom, first, donor, "--category", category, "--window", 5, 6,
                "--offset", -1, "--offset", 2, "--offset", 2]
        code, report = self.judged(*args, "--save-best", output)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["eligible"], 4)
        self.assertEqual(report["offsets"], [-1, 2])
        self.assertEqual([r["begin"] for r in report["trials"]], [None, 5, 5])
        self.assertEqual((report["best"]["offset"], report["saved-frames"]), (2, 3))
        with open(output, encoding="utf-8") as f:
            parsed = movies.parse(f.read())
        self.assertEqual(parsed.header["comment"], "first movie")
        self.assertEqual(len(parsed.frames), 17)
        self.assertEqual(parsed.frames[7].pads, (1, 8))
        self.assertEqual(self.judged("verify", rom, output, "--category", category)[0], 0)

    def test_identical_movies_and_unusable_joins(self):
        rom = self.rom()
        first = self.movie(RUN)
        category = self.category()

        def join(donor, *options):
            return ["splice", rom, first, donor, "--category", category, "--window", 6, 17, *options]

        code, same = self.judged(*join(first))
        self.assertEqual(code, 0, same)
        self.assertEqual(len(same["trials"]), 1)
        self.assertEqual(self.tool("splice", rom, first, first, "--category", category, "--window", 19, 6)[0], 2)
        for offset in (-7, 3):
            self.assertEqual(self.tool(*join(first, "--offset", offset))[0], 2)
        for donor in (self.movie(RUN, "pal.rnm", region="pal"), self.movie(RUN, "other.rnm", rom=b"other"),
                      self.movie(RUN + ["f r ........ -"], "reset.rnm")):
            self.assertEqual(self.tool(*join(donor))[0], 2)


class SpeedrunRetime(Speedrun):
    def test_cut_reduction_keeps_every_distinct_movie_once(self):
        inputs = [movies.Frame((0, i), False, False, False) for i in range(2)]
        for frames in product(inputs, repeat=7):
            for delta, at in product((-3, -2, -1, 1, 2), (None, 5)):
                reference = {frames: (None, None, 0)}
                tail = frames
                if at is not None:
                    if delta < 0:
                        tail = frames[:at] + (frames[at],) * -delta + frames[at:]
                    else:
                        tail = frames[:at] + frames[at + delta:]
                width = max(1, -delta)
                for i in range(1, 6 - width):
                    if delta < 0:
                        changed = tail[:i] + tail[i + width:]
                    else:
                        changed = tail[:i] + (tail[i],) * delta + tail[i:]
                    reference.setdefault(changed, (i, i + width, delta))
                edits, count = retime.changes(frames, (1, 4), delta, at)
                self.assertEqual(count, 5 - width)
                self.assertEqual(edits, list(reference.values()))

    def test_remove_frames_and_check_the_saved_result_from_power_on(self):
        rom = self.rom()
        movie = self.movie(RUN)
        category = self.category()
        path = os.path.join(self.dir, "earlier.rnm")
        args = ["retime", rom, movie, "--category", category, "--window", 5, 10, "--remove", 2]
        code, report = self.judged(*args, "--save-best", path, "--jobs", 2)
        self.assertEqual(code, 0, report)
        self.assertEqual((code, report), self.judged(*args))
        self.assertEqual(report["eligible"], 5)
        # Cuts at 5 and 6 are equivalent. The three remaining edits each lose a press.
        self.assertEqual([row["begin"] for row in report["trials"]], [None, 5, 7, 8, 9])
        self.assertEqual([row["verdict"] for row in report["trials"][2:]], ["REJECTED"] * 3)
        self.assertEqual(report["best"]["begin"], 5)
        self.assertEqual(report["saved-frames"], 2)
        self.assertEqual(report["saved-master"], self.after(rom, movie, 12)[1] - self.after(rom, path, 10)[1])
        code, receipt = self.judged("verify", rom, path, "--category", category)
        self.assertEqual((code, receipt["interval"]["frames"]), (0, RUN_FRAMES - 2))
        self.assertEqual(receipt["movie-sha256"], report["best"]["movie-sha256"])
        self.assertIn("Best change -2 input frames at frame 5", self.tool(*args)[1])

    def test_repeat_copies_both_controllers_and_can_restore_a_missing_goal(self):
        rom = self.rom()
        second = pads(len(RUN), {8: START})
        first = pads(len(RUN), {4: START, 8: A})
        movie = self.movie(["f . %s %s" % pair for pair in zip(first, second)], port1="gamepad")
        path = os.path.join(self.dir, "repeated.rnm")
        args = ["retime", rom, movie, "--category", self.category(), "--window", 7, 10, "--repeat", 2]
        code, report = self.judged(*args, "--save-best", path)
        self.assertEqual(code, 0, report)
        self.assertEqual([r["begin"] for r in report["trials"]], [None, 7, 8, 9])
        self.assertEqual(report["trials"][0]["verdict"], "REJECTED")
        self.assertIsNone(report["saved-master"])
        self.assertEqual(report["best"]["begin"], 8)
        with open(path, encoding="utf-8") as f:
            frames = movies.parse(f.read()).frames
        self.assertEqual(len(frames), len(RUN) + 2)
        self.assertEqual([f.pads for f in frames[8:11]], [(1, 8)] * 3)
        self.assertEqual(self.tool(*args, "--save-best", path)[0], 2)

    def test_deduplication_and_protected_rows(self):
        rom = self.rom()
        tail = [BLANK, A, BLANK, A, "f r ........ -", "f p ........ -", A, A, A]
        movie = self.movie(RUN + tail)
        args = ["retime", rom, movie, "--category", self.category(), "--window", 20, 28]
        code, report = self.judged(*args, "--remove", 2)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["eligible"], 5)
        self.assertEqual([r["begin"] for r in report["trials"]], [None, 20, 26])
        self.assertEqual(report["best"]["offset"], 0)
        self.assertEqual(report["saved-frames"], 0)
        self.assertIn("original movie wins", self.tool(*args, "--remove", 2)[1])
        code, report = self.judged(*args, "--repeat", 1)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["eligible"], 7)
        self.assertEqual([r["begin"] for r in report["trials"]], [None, 20, 21, 22, 23, 26])

    def test_balance_against_a_later_row_leaves_the_suffix_on_its_frame(self):
        rom = self.rom()
        second = pads(len(RUN), {14: A, 15: START, 18: A})
        movie = self.movie(["f . %s %s" % pair for pair in zip(RUN, second)], port1="gamepad")
        category = self.category()
        path = os.path.join(self.dir, "paired.rnm")
        args = ["retime", rom, movie, "--category", category, "--balance-at", 14]
        code, report = self.judged(*args, "--window", 5, 7, "--remove", 2, "--save-best", path)
        self.assertEqual(code, 0, report)
        self.assertEqual((report["saved-frames"], report["balance-at"]), (2, 14))
        with open(path, encoding="utf-8") as f:
            frames = movies.parse(f.read()).frames
        self.assertEqual(len(frames), len(RUN))
        self.assertEqual([i for i, f in enumerate(frames) if f.pads[0] & 1], [6, 7, 9])
        self.assertEqual([i for i, f in enumerate(frames) if f.pads[1] & 1], [12, 13, 14, 18])
        self.assertEqual(frames[15].pads[1], 8)
        # Two extra A frames reach the goal early. This time remove the two
        # distinct controller 2 inputs beginning on original frame 14.
        path = os.path.join(self.dir, "balanced-repeat.rnm")
        code, report = self.judged(*args, "--window", 8, 8, "--repeat", 2, "--save-best", path)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["saved-frames"], 1)
        with open(path, encoding="utf-8") as f:
            frames = movies.parse(f.read()).frames
        self.assertEqual(len(frames), len(RUN))
        self.assertEqual([i for i, f in enumerate(frames) if f.pads[1]], [18])

    def test_identical_balanced_edits_and_bad_anchors(self):
        rom = self.rom()
        movie = self.movie(RUN + ["f r ........ -"])
        args = ["retime", rom, movie, "--category", self.category(), "--window", 12, 16]
        for edit in ["--remove", "--repeat"]:
            code, result = self.judged(*args, edit, 2, "--balance-at", 18)
            self.assertEqual(code, 0, result)
            self.assertEqual([row["offset"] for row in result["trials"]], [0])
            for anchor in (15, 20, 21):
                self.assertEqual(self.tool(*args, edit, 2, "--balance-at", anchor)[0], 2)
        self.assertEqual(self.tool(*args, "--repeat", 2, "--balance-at", 19)[0], 2)

    def test_invalid_and_inconclusive_edits_do_not_create_a_movie(self):
        rom = self.rom()
        movie = self.movie(RUN)
        path = os.path.join(self.dir, "unjudged.rnm")
        args = ["retime", rom, movie, "--category", self.category(), "--save-best", path]
        for changes in [["--remove", 0], ["--repeat", 1, "--remove", 1], ["--remove", 3],
                        ["--repeat", 1, "--tie-break", "typo"]]:
            self.assertEqual(self.tool(*args, "--window", 6, 7, *changes)[0], 2)
        faulty = self.false_ratnes("if args[0] == 'run':\n"
                                   "    with open(args[3]) as f:\n"
                                   "        if sum(l.startswith('f ') for l in f) == 19:\n"
                                   "            leave(1)")
        code, report = self.judged(*args, "--window", 5, 7, "--remove", 1, executable=faulty)
        self.assertEqual((code, report["best"]), (2, None))
        self.assertEqual([r["verdict"] for r in report["trials"]], ["VERIFIED", "INCONCLUSIVE"])
        self.movie(RUN, events=["e 100 . ........ ........"])
        self.assertEqual(self.tool(*args, "--window", 5, 7, "--remove", 1)[0], 2)
        self.assertFalse(os.path.exists(path))


class SpeedrunTrim(Speedrun):
    def test_retry_in_groups_and_preserve_all_split_times(self):
        rom = self.rom()
        pads1 = RUN.copy()
        for i in [5, 6, 7, 8, 13, 14, 15, 16]:
            pads1[i] = pads1[i][:6] + "B" + pads1[i][7]
        movie = self.movie(pads1)
        category = self.category(splits=dict(SPLITS, b="press-any:B"))
        path = os.path.join(self.dir, "short.rnm")
        args = ["trim", rom, movie, "--category", category, "--button", "B", "--window", 5, 16, "--radius", 1]
        code, report = self.judged(*args, "--save-best", path)
        self.assertEqual(code, 0, report)
        # Moving the first press would change an optional split. The second can move.
        self.assertEqual(report["removed"], [8, 13, 16])
        self.assertEqual(report["trials"], 4)
        self.assertEqual((0, report["best"]), self.judged("verify", rom, path, "--category", category))
        with open(path, encoding="utf-8") as f:
            frames = movies.parse(f.read()).frames
        self.assertEqual([i for i, frame in enumerate(frames) if frame.pads[0] & 2], [5, 6, 7, 14, 15])
        self.assertEqual([i for i, frame in enumerate(frames) if frame.pads[0] & 1], [8, 9, 11])
        self.assertEqual(self.tool(*args, "--save-best", path)[0], 2)
        self.assertIn("Removed 3 frames", self.tool(*args)[1])

    def test_only_shorten_complete_holds_and_keep_the_last_frame_held(self):
        rom = self.rom()
        frames = ["f . %s %s" % (pad, A if i in (4, 5, 10, 11, 12, 13, 16) else BLANK)
                  for i, pad in enumerate(RUN)]
        movie = self.movie(frames, port1="gamepad")
        args = ["trim", rom, movie, "--category", self.category(), "--button", "A",
                "--pad", 2, "--window", 5, 16, "--radius", 10]
        for edge, dropped in [("press", [10, 11, 12]), ("release", [11, 12, 13]), ("both", [11, 12, 13])]:
            code, report = self.judged(*args, "--edge", edge)
            self.assertEqual(code, 0, report)
            self.assertEqual(report["removed"], dropped)
        self.assertEqual(self.tool(*args, "--window", 10, 11)[0], 2)

    def test_a_change_after_the_goal_still_has_to_match_the_final_state(self):
        rom = self.rom()
        pads1 = RUN.copy()
        pads1[14:17] = [A] * 3
        movie = self.movie(pads1)
        args = ["trim", rom, movie, "--category", self.category(), "--button", "A",
                "--edge", "release", "--window", 14, 16]
        code, report = self.judged(*args)
        self.assertEqual(code, 0, report)
        self.assertEqual((report["removed"], report["trials"]), ([], 2))
        self.assertEqual(report["original"], report["best"]["movie-sha256"])

    def test_do_not_save_if_the_original_fails_or_a_trial_cannot_be_judged(self):
        rom = self.rom()
        movie = self.movie(RUN)
        path = os.path.join(self.dir, "none.rnm")
        args = ["trim", rom, movie, "--category", self.category(), "--button", "A",
                "--window", 8, 9, "--save-best", path]
        faulty = self.false_ratnes("""
if args[0] == 'run':
    with open(args[3]) as f:
        if not [l for l in f if l.startswith('f ')][9].split()[2].endswith('A'):
            leave(1)
""")
        code, report = self.judged(*args, executable=faulty)
        self.assertEqual((code, report["best"], report["trials"]), (2, None, 1))
        self.movie(RUN[:11])
        code, report = self.judged(*args)
        self.assertEqual((code, report["best"], report["trials"]), (1, None, 0))
        self.assertFalse(os.path.exists(path))


class SpeedrunCompare(Speedrun):
    def test_saved_state_on_both_kinds_of_boundary(self):
        rom = self.rom()
        first = self.movie(RUN)
        alt = pads(20, {4: START, 8: A, 9: A, 11: "R......A"})
        paths = [first, self.movie(alt, "right.rnm"), first]
        args = ["compare", rom, *paths, "--category", self.category()]
        self.assertNotIn("states", self.judged(*args)[1]["movies"][0])
        args += ["--state-at", "start", "--state-at", "end", "--breakdown"]
        code, data = self.judged(*args, "--jobs", "2")
        self.assertEqual(code, 0, data)
        self.assertEqual((code, data), self.judged(*args))
        ref, changed, same = (row["states"] for row in data["movies"])
        for name, count in [("start", 4), ("end", 12)]:
            path = os.path.join(self.dir, name + ".state")
            done = ratnes("run", rom, "--movie", first, "--frames", count, "--save-state", path)
            self.assertEqual(done.returncode, 0, done.stderr)
            with open(path, "rb") as f:
                self.assertEqual(ref[name]["sha256"], hashlib.sha256(f.read()).hexdigest())
            self.assertEqual(ref[name]["boundary"], count)
            self.assertIsNone(ref[name]["different-sections"])
            self.assertEqual(same[name]["different-sections"], [])
            self.assertEqual(same[name]["ram-differences"], [])
        self.assertEqual(changed["start"]["different-sections"], [])
        self.assertIn("CONS", changed["end"]["different-sections"])
        self.assertIn({"address": 1, "first": 1, "this": 129}, changed["end"]["ram-differences"])
        code, text, err = self.tool(*args)
        self.assertEqual(code, 0, err)
        self.assertIn("Same state as movie 1.", text)
        self.assertIn("$0001  $01 -> $81", text)

    def test_missing_state_and_wrong_boundary(self):
        rom = self.rom()
        paths = [self.movie(RUN[:10]), self.movie(RUN, "full.rnm")]
        args = ["compare", rom, *paths, "--category", self.category(), "--state-at", "end"]
        code, report = self.judged(*args)
        self.assertEqual(code, 0)
        short, full = report["movies"]
        self.assertIsNone(short["states"]["end"])
        self.assertIsNone(full["states"]["end"]["ram-differences"])
        self.assertEqual(full["states"]["end"]["boundary"], 12)
        self.assertEqual(self.tool(*args, "--state-at", "unknown")[0], 2)
        false = self.false_ratnes("if '--frames' in args: args[args.index('--frames') + 1] = '13'")
        code, report = self.judged(*args, executable=false)
        self.assertEqual(code, 2)
        full = report["movies"][1]
        self.assertIn("requested split", full["state-problem"])
        self.assertEqual(full["interval"]["frames"], RUN_FRAMES)
        self.assertIsNone(full["states"]["end"])

    def test_damaged_save_and_zero_frame_do_not_report_state_equality(self):
        rom = self.rom()
        movie = self.movie(RUN)
        args = ["compare", rom, movie, movie, "--category", self.category(), "--state-at", "start"]
        false = self.false_ratnes("""
if '--save-state' in args:
    done = real(args)
    with open(args[args.index('--save-state') + 1], 'r+b') as f:
        f.truncate(35)
    leave(*done)
""")
        code, report = self.judged(*args, executable=false)
        self.assertEqual(code, 2)
        self.assertIn("truncated", report["movies"][1]["state-problem"])
        self.movie([START] + RUN)
        code, report = self.judged(*args)
        self.assertEqual(code, 2)
        self.assertIn("first frame", report["movies"][0]["state-problem"])
        self.assertIsNone(report["movies"][1]["states"]["start"])

    def test_segment_boundaries_and_realigned_inputs(self):
        rom = self.rom()
        shifted = [BLANK, BLANK] + RUN
        # Start two frames later, gain one frame in segment one, lose one in segment two.
        swapped = pads(22, {6: START, 9: A, 11: A, 13: A})
        paths = [self.movie(RUN), self.movie(shifted, "shift.rnm"), self.movie(swapped, "swap.rnm")]
        args = ["compare", rom, *paths, "--category", self.category()]
        code, plain = self.judged(*args)
        self.assertEqual(code, 0)
        self.assertNotIn("segments", plain["movies"][0])
        args.append("--breakdown")
        code, data = self.judged(*args, "--jobs", "2")
        self.assertEqual((code, data), self.judged(*args))
        self.assertEqual(code, 0)
        one, two, three = data["movies"]
        self.assertEqual([(r["begin"], r["stop"], r["frames"]) for r in one["segments"]], [(4, 9, 5), (9, 12, 3)])
        self.assertEqual([r["input-ranges"] for r in two["segments"]], [[], []])
        self.assertEqual([r["difference"]["frames"] for r in three["segments"]], [-1, 1])
        for row in one, two, three:
            for key in "frames", "master":
                self.assertEqual(sum(s[key] for s in row["segments"]), row["interval"][key])
        a, b = three["segments"]
        self.assertEqual(a["input-ranges"][-1], {"offset": 4, "frames": 1, "first": 8, "this": None})
        self.assertEqual(b["input-ranges"][-1], {"offset": 3, "frames": 1, "first": None, "this": 13})
        self.assertEqual(b["input-ranges"][0]["frames"], 3)
        self.assertEqual(b["input-ranges"][0]["first-input"], A + " " + BLANK)
        code, text, err = self.tool(*args, "--jobs", "4")
        self.assertEqual(code, 0, err)
        self.assertIn("first -> end  4f", text)
        self.assertIn("movie 1 frames 9-11, here 10-12", text)
        self.assertEqual(self.tool(*args, "--jobs", "0")[0], 2)

    def test_segment_missing_backwards_and_bad_reference(self):
        rom = self.rom()
        paths = [self.movie(RUN[:10]), self.movie(RUN, "full.rnm")]
        category = self.category(splits={"first": SPLITS["first"], "start": SPLITS["start"], "end": SPLITS["end"]})
        args = ["--category", category, "--breakdown", "--jobs", "2"]
        code, report = self.judged("compare", rom, *paths, *args)
        self.assertEqual(code, 0)
        a, b = [r["segments"] for r in report["movies"]]
        self.assertEqual([s["problem"] for s in a], ["splits out of order", "missing split"])
        self.assertIsNone(b[1]["difference"])
        self.assertIsNone(b[1]["input-ranges"])
        bad = self.movie(RUN, "bad.rnm", extra_headers=["savestate abc"])
        code, report = self.judged("compare", rom, bad, *paths, *args)
        self.assertEqual(code, 2)
        self.assertIsNone(report["movies"][0]["segments"])
        self.assertIsNone(report["movies"][2]["segments"][1]["difference"])

    def test_segment_accounts_for_both_pads_and_event_offsets(self):
        rom = self.rom()
        begins = self.after(rom, self.movie(RUN), 7)[0]
        frames = ["f . %s %s" % (pad, BLANK) for pad in RUN]
        paths = [self.movie(frames, "at%d.rnm" % n, port1="gamepad",
                            events=["e %d . %s %s" % (begins + n, BLANK, START)]) for n in (100, 101)]
        code, report = self.judged("compare", rom, *paths, "--category", self.category(), "--breakdown")
        self.assertEqual(code, 0, report)
        change, = report["movies"][1]["segments"][0]["input-ranges"]
        self.assertEqual((change["offset"], change["first"], change["frames"]), (3, 7, 1))
        self.assertIn(START + " at cycle +100", change["first-input"])
        self.assertIn(START + " at cycle +101", change["this-input"])

    def test_split_times_and_the_first_different_input(self):
        rom = self.rom()
        slow = pads(25, {4: START, 8: A, 9: A, 14: A})
        late = pads(25, {6: START, 10: A, 11: A, 13: A})
        paths = [self.movie(RUN), self.movie(slow, name="slow.rnm"), self.movie(late, name="late.rnm"),
                 self.movie(RUN, name="same.rnm"), self.movie(RUN + [BLANK], name="longer.rnm"),
                 self.movie(RUN[:10], name="cut.rnm")]
        code, report = self.judged("compare", rom, *paths, "--category", self.category())
        self.assertEqual(code, 0)
        first, slow, late, same, longer, cut = report["movies"]
        # The master clocks on which frames 4, 12 and 15 begin.
        start, end, slow_end = (self.after(rom, paths[1], frames)[1] for frames in (4, 12, 15))
        self.assertEqual(first["splits"]["end"],
                         {"frame": 11, "master": end, "since-start": {"frames": 8, "master": end - start}})
        self.assertEqual(slow["difference"], {"start": {"frames": 0, "master": 0}, "first": {"frames": 0, "master": 0},
                                              "end": {"frames": 3, "master": slow_end - end}})
        self.assertEqual(slow["first-different-input"],
                         {"frame": 11, "first": A + " " + BLANK, "this": BLANK + " " + BLANK})
        # Two frames late at the start is no difference in the time since then.
        self.assertEqual(late["difference"]["end"]["frames"], 0)
        self.assertLess(abs(late["difference"]["end"]["master"]), 12 + 12)
        self.assertEqual((late["first-different-input"]["frame"], late["splits"]["start"]["frame"]), (4, 6))
        self.assertEqual((same["input"], longer["input"], cut["input"]), ("same", "longer", "shorter"))
        self.assertIsNone(cut["splits"]["end"])
        self.assertNotIn("end", cut["difference"])
        code, out, _ = self.tool("compare", rom, *paths, "--category", self.category())
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^end +0:00:00\.133 8f +0:00:00\.183 11f \(\+0:00:00\.049 \+3f\)")
        self.assertIn("Movie 2's input first differs on frame 11", out)

    def test_input_inside_a_frame_is_compared(self):
        rom = self.rom()
        begins = self.after(rom, self.movie(RUN), 14)[0]
        paths = [self.movie(RUN, name="%d.rnm" % after, events=["e %d . %s ........" % (begins + after, START)])
                 for after in (100, 101)]
        _, report = self.judged("compare", rom, *paths, "--category", self.category())
        found = report["movies"][1]["first-different-input"]
        self.assertEqual(found["frame"], 14)
        self.assertIn("+100", found["first"])
        self.assertIn("+101", found["this"])

    def test_a_movie_that_cannot_be_replayed(self):
        rom = self.rom()
        paths = [self.movie(RUN), self.movie(RUN, name="odd.rnm", extra_headers=["savestate abc"])]
        for order in (paths, paths[::-1]):
            code, report = self.judged("compare", rom, *order, "--category", self.category())
            self.assertEqual(code, 2)
            self.assertEqual(sorted(bool(row["problem"]) for row in report["movies"]), [False, True])
            self.assertEqual(self.tool("compare", rom, *order, "--category", self.category())[0], 2)


class SpeedrunInputs(Speedrun):
    def test_press_frames_use_the_same_indices_as_shift(self):
        self.rom()
        movie = self.movie(RUN)
        code, report = self.judged("inputs", movie, "--presses")
        self.assertEqual(code, 0)
        self.assertEqual(report["buttons"]["1A"]["press-frames"], [8, 11])
        self.assertEqual(report["buttons"]["1T"]["press-frames"], [4])
        self.assertIn("frames 8, 11", self.tool("inputs", movie, "--presses")[1])
        self.assertNotIn("press-frames", self.judged("inputs", movie)[1]["buttons"]["1A"])

    def test_statistics(self):
        self.rom()
        frames = ["f . %s %s" % (A if k % 2 else BLANK, BLANK) for k in range(130)]
        frames[0] = "f . %s %s" % (START, BLANK)
        frames[50] = "f r RL...... ......B."
        frames[51] = "f . RL...... ........"
        movie = self.movie(frames, port1="gamepad")
        code, report = self.judged("inputs", movie)
        self.assertEqual((code, report["frames"], report["violations"]), (0, 130, None))
        # Frame 51 should have pressed A and did not. Any 60 frames hold 30 odd ones.
        self.assertEqual(report["buttons"]["1A"], {"presses": 64, "most-in-a-second": 30})
        self.assertEqual(report["buttons"]["1T"], {"presses": 1, "most-in-a-second": 1})
        self.assertEqual(report["buttons"]["2B"], {"presses": 1, "most-in-a-second": 1})
        self.assertNotIn("2A", report["buttons"])
        self.assertEqual(report["opposite-directions"],
                         [{"controller": 1, "buttons": "LR", "frame": 50, "last-frame": 51}])
        self.assertEqual(report["resets"], [{"frame": 50, "what": "reset"}])
        self.assertEqual((report["controller-2-frames"], report["last-input"]), (1, 129))
        self.assertEqual(report["changes-inside-frames"], 0)

    def test_violations(self):
        self.rom()
        movie = self.movie(RUN)
        for limit, expected in ((1, 1), (2, 0)):
            category = self.category(input_rules={"max-presses-per-second": {"A": limit}})
            code, report = self.judged("inputs", movie, "--category", category)
            self.assertEqual((code, len(report["violations"])), (expected, expected))
            code, out, _ = self.tool("inputs", movie, "--category", category)
            self.assertEqual(code, expected)
            self.assertIn("rules broken: %d\n" % expected, out)

    def test_a_movie_that_cannot_be_read(self):
        self.rom()
        for movie in (self.save("bad.rnm", "rnm 1\nnonsense\n"),
                      self.movie(["fraw 0 AA== - -"], port0="zapper")):
            code, out, err = self.tool("inputs", movie)
            self.assertEqual((code, out), (2, ""))
            self.assertTrue(err.startswith("speedrun: "), err)

    def test_events_without_a_replay(self):
        # Frame 14's true start is about where it is estimated to be.
        rom = self.rom()
        begins = self.after(rom, self.movie(RUN), 14)[0]
        self.assertLess(abs(regions.guessed_frame_start("ntsc", 14) - begins), 100)
        movie = self.movie(RUN, events=["e %d . %s ........" % (begins + 9000, A)])
        code, report = self.judged("inputs", movie)
        self.assertEqual((code, report["frames-are-exact"], report["changes-inside-frames"]), (0, False, 1))
        self.assertEqual(report["last-input"], 15)
        self.assertIn("estimates", self.tool("inputs", movie)[1])


class SpeedrunParts(unittest.TestCase):
    """The parts that need no executable."""

    def test_claims(self):
        cases = {"4:56.789": Fraction(296789, 1000), "0:04:56.789": Fraction(296789, 1000),
                 "1:02:03.5": Fraction(37235, 10), "296.789": Fraction(296789, 1000), "75": 75,
                 "75:00": 4500, "0:00.001": Fraction(1, 1000)}
        for text, seconds in cases.items():
            self.assertEqual(claims.parse(text), claims.Claim(None, seconds), text)
        self.assertEqual(claims.parse("1234f"), claims.Claim(1234, None))
        for text in ("", "f", "-1", "-5f", "1.5f", "4:60", "4:5", "4:5.6", "1:75:00", "1:2:03", "4:56.", ".5",
                     "1e3", "4:56.789 ", "4:56.789\n", "nan", "\u0664:56", "4;56", "1/2"):
            with self.subTest(text):
                self.assertRaises(ValueError, claims.parse, text)

    def test_a_claim_one_frame_off_is_within_one_frame(self):
        # A time is cut to the millisecond, so a claim a frame short may look a little shorter.
        frame = regions.frame_seconds("ntsc")
        for frames in range(100, 200):
            for off, within in ((-2, False), (-1, True), (0, True), (1, True), (2, False)):
                written = claims.clock((frames + off) * frame)
                claim = claims.parse(written)
                self.assertEqual(claims.holds(claim, frames, frames * frame, 1, "ntsc"), within, (frames, off))

    def test_category_files(self):
        good = {"name": "x", "region": "ntsc", "splits": {"a": "press:T", "b": "pc=C000"}, "interval": "a..b"}
        self.assertEqual(categories.Category(good, "").splits, good["splits"])
        bad = [
            {"nmae": "x"}, {"name": ""}, {"name": 5}, {"region": "usa"}, {"rom-sha256": []}, {"rom-sha256": ["12"]},
            {"rom-sha256": "0" * 64}, {"splits": {}}, {"splits": {"a b": "press:T"}}, {"splits": {"a": 5, "b": "x"}},
            {"splits": {"a": "press:T"}}, {"interval": "a"}, {"interval": "a..a"}, {"interval": "a..c"},
            {"interval": ["a", "b"]}, {"input-rules": []}, {"input-rules": {"resets": False}},
            {"input-rules": {"reset": 0}}, {"input-rules": {"reset": "no"}},
            {"input-rules": {"max-presses-per-second": 15}},
            {"input-rules": {"max-presses-per-second": {"X": 15}}},
            {"input-rules": {"max-presses-per-second": {"A": 1.5}}},
            {"input-rules": {"max-presses-per-second": {"A": True}}},
        ]
        for change in bad:
            with self.subTest(change):
                self.assertRaises(categories.CategoryError, categories.Category, dict(good, **change), "")
        for key in good:
            with self.subTest(missing=key):
                short = {k: v for k, v in good.items() if k != key}
                self.assertRaises(categories.CategoryError, categories.Category, short, "")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "category.json")
            text = json.dumps(good)
            for broken in ("{", text[:-1] + ', "name": "y"}', "[]", '"x"'):
                with open(path, "w") as f:
                    f.write(broken)
                self.assertRaises(categories.CategoryError, categories.load, path)
            with open(path, "w") as f:
                f.write(text)
            self.assertEqual(categories.load(path).sha256, hashlib.sha256(text.encode()).hexdigest())

    def test_the_example_in_the_documentation_loads(self):
        with open(os.path.join(ROOT, "docs", "speedrun.md"), encoding="utf-8") as f:
            example = f.read().split("```json\n")[1].split("```")[0]
        self.assertTrue(categories.Category(json.loads(example), "").has_rules())

    def movie(self, *lines):
        return movies.parse("\n".join(("rnm 1", "region ntsc") + lines) + "\n")

    def test_the_input_that_events_leave(self):
        # Frames begin on cycles 0, 100 and 200, and the replay ends on 300.
        movie = self.movie(
            "f . %s -" % A, "f . %s -" % BLANK, "f . %s -" % BLANK,
            "e 0 . ......B. ........",    # overwrites frame 0 before it is seen
            "e 50 . ......B. ........",   # no change
            "e 60 . ....T... ........",   # overwritten before it is seen
            "e 60 . ........ ........",
            "e 150 r ........ ........",
            "e 250 p ........ ........",
            "e 300 . ....T... ........")  # after the end
        spans = movies.timeline(movie, [0, 100, 200, 300], 300)
        off = (0, 0)
        self.assertEqual(spans, [
            [movies.Span(0, (2, 0), False, False), movies.Span(60, off, False, False)],
            [movies.Span(0, off, False, False), movies.Span(50, off, True, False)],
            [movies.Span(0, off, False, False), movies.Span(50, off, False, True)],
        ])
        self.assertEqual(movies.changes_inside(spans), [(0, 60), (1, 50), (2, 50)])
        self.assertEqual(movies.resets(spans), [(1, "reset"), (2, "power cycle")])
        self.assertEqual(movies.presses(spans)[0]["T"], [])

    def test_a_movie_of_events_alone(self):
        movie = self.movie("e 50 . .......A ........", "e 210 . ........ ........")
        spans = movies.timeline(movie, [0, 100, 200], 211)
        # Without `f` lines a frame does not release the button.
        self.assertEqual([[s.pads[0] for s in each] for each in spans], [[0, 1], [1], [1, 0]])
        self.assertEqual(movies.presses(spans)[0]["A"], [0])

    def test_presses_in_a_second(self):
        # 60 NTSC frames last 0.9983 s: presses 59 frames apart are in one second, 60 apart are not.
        self.assertEqual([regions.frames_per_second(r) for r in regions.REGIONS], [60, 50, 50])
        self.assertEqual(movies.most_in_a_second([0, 59], "ntsc"), 2)
        self.assertEqual(movies.most_in_a_second([0, 60], "ntsc"), 1)
        self.assertEqual(movies.most_in_a_second([0, 50], "pal"), 1)
        self.assertEqual(movies.most_in_a_second([], "ntsc"), 0)
        self.assertEqual(movies.too_fast([0, 59], 1, "ntsc"), [(0, 59)])
        self.assertEqual(movies.too_fast([0, 60], 1, "ntsc"), [])
        self.assertEqual(movies.too_fast([0, 2, 4, 200, 202], 1, "ntsc"), [(0, 4), (200, 202)])

    def test_a_judgement_needs_every_check(self):
        for left_out in verdict.CHECKS:
            judgement = verdict.Judgement()
            for name in verdict.CHECKS:
                if name != left_out:
                    judgement.passed(name)
            self.assertEqual(judgement.verdict(), "INCONCLUSIVE")
            judgement.passed(left_out)
            self.assertEqual(judgement.verdict(), "VERIFIED")
            judgement.failed(left_out, "")
            self.assertEqual(judgement.verdict(), "REJECTED")


if __name__ == "__main__":
    unittest.main()
