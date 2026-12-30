"""Clock, motion, exits and title search for two-update recordings."""
from __future__ import annotations

import ctypes
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.sentar import route, smb_beam, smb_cadence, smb_fit, smb_lift, smb_menu
from tools.sentar import smb_route, smb_sparse, smb_track, smb_trajectory


def rows(n=200):
    return [[i, 2.004*i, 112, 80, 5*i, 0, 0, 400, 930, 0] for i in range(n)]


class PairedClock(unittest.TestCase):
    def test_opt_in_only_check_clock_support_and_guard_scenes(self):
        points = rows()
        self.assertFalse(smb_sparse.eligible([dict(points=points)]))
        scene = dict(points=points, paired=True)
        self.assertTrue(smb_sparse.eligible([scene]))
        display = smb_cadence.Display([scene])
        self.assertEqual((display.stride, display.row(178), display.breaks), (2, 356, []))
        for other in (dict(points=points), dict(points=points[:12], paired=False)):
            with self.assertRaisesRegex(ValueError, "two-row"):
                smb_sparse.eligible([scene, other])
        self.assertFalse(smb_cadence.paired([points[:90]]))
        for p in points:
            p[4] = 0
        self.assertFalse(smb_cadence.paired([points]))
        for p in points:
            p[4], p[1] = 5*p[0], 3*p[0]
        self.assertFalse(smb_cadence.paired([points]))
        with self.assertRaisesRegex(ValueError, "regular"):
            smb_cadence.Display([scene])

    def test_two_row_refinement_holds_stable_display_phase(self):
        clock = [dict(nominal=2*i, row=2*i) for i in range(200)]
        for i in range(50, 70):
            clock[i]["row"] += 1
        self.assertTrue(smb_fit.stable_clock(clock))
        clock[90]["nominal"] += 1
        self.assertFalse(smb_fit.stable_clock(clock))

    def test_explicit_options(self):
        with TemporaryDirectory() as tmp, patch("sys.stderr"):
            opts = ["rom", "--video", "clip", "-o", str(Path(tmp, "out"))]
            with self.assertRaises(SystemExit):
                route.options(opts+["--paired"])
            self.assertFalse(route.options(opts+["--auto"]).paired)
            for extra in ([], ["--measure-only"], ["--refine-positions"]):
                self.assertTrue(route.options(opts+["--auto", "--paired"]+extra).paired)

    def test_both_strips_have_to_reject_the_eight_pixel_shift(self):
        strip = [80]*12
        strip[2], strip[10] = 30, 60
        info = [dict(bottom=strip, main=strip) for _ in range(4)]
        for outcome in (True, False):
            points = rows(4)
            for p, pos in zip(points, (0, 8, 12, 17)):
                p[4] = pos
            if not outcome:
                info[1]["main"] = [50]*12
            changes = smb_trajectory.repair_scroll(dict(points=points), info, 0)
            self.assertEqual(changes, [1] if outcome else [])
            self.assertEqual([r[4] for r in points], [0, 0, 4, 9] if outcome else [0, 8, 12, 17])

    def test_short_gap_preserves_a_consistent_foreground_path(self):
        points = rows(30)
        movers = {i: [(112, 82, 830), (50, 170, 910)] for i in range(30)}
        movers[8] = []
        count = smb_trajectory.combine(dict(points=points, sky=900, level=11), movers)
        self.assertEqual(count, 29)
        self.assertEqual(points[8][8], -1)
        self.assertEqual(points[10][2:4], [112, 80.36])
        self.assertTrue(all(p[8] == -1 or p[2] > 100 for p in points))
        self.assertIsNone(smb_trajectory.transition(1, 5, 15, 0))
        self.assertIsNone(smb_trajectory.swimming(1, 2, 2, 16, None))

    def test_water_recovery_needs_motion_and_sustained_neighbours(self):
        points = rows(27)
        movers = {p[0]: [(112, 82, 630)] for p in points}
        for p in points:
            p[4] = p[0]*2
        points[5][8] = -1
        self.assertEqual(smb_trajectory.swim_track(points, movers), 1)
        self.assertEqual(points[5][2:4], [111.58, 81.3])
        for p in points:
            p[4] = 0
        self.assertEqual(smb_trajectory.swim_track(points, movers), 0)


class PairedSearch(unittest.TestCase):
    def test_shortlists_only_apply_to_the_original_prefix(self):
        rooms = [dict(level=x) for x in (81, 82, 83)]
        self.assertTrue(smb_sparse.single_probe(rooms, dict(visits=[1, 1, 2])))
        self.assertFalse(smb_sparse.single_probe(rooms, dict(visits=[1, 2, 1])))
        for settings in (dict(menu_delays=[50]), dict(paired=True, menu_delays=[]),
                         dict(paired=True, menu_delays=[50, 50]), dict(paired=True, menu_delays=[-2]),
                         dict(paired=True, menu_delays=[80, 55]), dict(paired=True, menu_delays=[{}])):
            with self.assertRaisesRegex(ValueError, "invalid paired menu proposals"):
                smb_sparse.check_track(dict(settings, rooms=rooms, marks=[[1, 24, 8, 100]]), [])

    def test_batch_stepping_preserves_pads_state_and_errors(self):
        class Model:
            @staticmethod
            def lift_step_fast(rom, state, first, second):
                state.raw = bytes(((state.raw[0]+first) & 255, state.raw[1] ^ second))
                return 7 if first == 17 else 0

        lift = smb_lift.Lift.__new__(smb_lift.Lift)
        lift.lib, lift.state, lift.rom = Model(), ctypes.create_string_buffer(2), None
        seed, keys = bytes((42, 2)), [250, 0x81, 0x301, 0x8002]
        self.assertEqual(lift.advance(seed, keys), smb_beam.advance(lift, seed, keys))
        self.assertEqual(lift.advance(seed, []), seed)
        with self.assertRaisesRegex(ValueError, "error 7"):
            lift.advance(seed, keys+[17, 0])

    def test_vine_requires_correct_goal_player_object_and_destination(self):
        room = dict(goal="pipe", destination=47, paired=True, score=0, timer=0, coins=0)
        c = bytearray(2048)
        c[14], c[0x1d], c[0x16], c[0x750] = 1, 3, 47, 47
        self.assertTrue(smb_track.valid(c, room))
        self.assertFalse(smb_track.valid(c, dict(room, paired=False)))
        self.assertFalse(smb_track.valid(c, dict(room, coins=1)))
        self.assertFalse(smb_track.valid(c, dict(room, destination=2)))
        for address in (14, 0x1d, 0x16, 0x750):
            bad = bytearray(c)
            bad[address] = 0
            self.assertFalse(smb_track.valid(bad, room))

    def test_stationary_room_keeps_phase_alternatives_without_rewriting_observations(self):
        targets = rows(30)
        for p in targets:
            p[4] = 0
        room = dict(goal="pipe", paired=True, coins=0, score=0, width=48, end=95)

        class Beam:
            def __init__(self, lift, seed, start, job, obs):
                self.first, self.end, self.work, self.trials = obs[0][1], 95, 4, []
                self.width = job["width"]

            def run(self, first, mode):
                return [(b"x", dict(loss=abs(first-1), end=self.end, width=self.width))]

        with patch.object(smb_track, "Beam", Beam):
            choices = smb_track.track(None, None, 1, room, targets)
        self.assertEqual(len(choices), 5)
        self.assertEqual(choices[0][1]["search_shift"], 1)
        self.assertEqual(choices[0][1]["end"], 72)
        self.assertEqual((targets[0][1], room["width"]), (0, 48))

    def test_title_proposals_are_generated_from_power_and_never_accepted_as_plan_input(self):
        for count in (0, 210, 230, 262, 272, 273, 359, 360, 2437):
            w = smb_menu.wait(count)
            self.assertEqual(len(w), count)
            self.assertFalse(w.count(4) % 2)
            self.assertLessEqual(set(w), {0, 4})
        result = smb_menu.title(dict(restart=1300, delay=1788))
        self.assertEqual(result.count(8), 1)
        self.assertEqual(result[1300], 8)
        self.assertEqual(len(result), 1788)
        for first, last in ((False, 300), (2, 28), (-1, 40), (None, 90000)):
            with self.assertRaises(ValueError):
                smb_menu.title(dict(restart=first, delay=last))
        plan = dict(version=1, boot=dict(restart=30, delay=400), observations={},
                    stages=[dict(method="short", name="pipe", take=[1, 10])])
        with self.assertRaisesRegex(ValueError, "opening"):
            smb_route.check(plan)

    def test_generated_menu_is_replayed_from_reset_with_no_seed(self):
        class Fake:
            reset = bytes(2048)

            def __init__(self):
                self.inputs = []

            def step(self, before, pad):
                self.inputs.append(pad)
                c = bytearray(before)
                if pad == 8 and len(self.inputs) > 500:
                    c[0x770], c[0x772], c[14] = 1, 3, 7
                return bytes(c)

        lift = Fake()
        setup = dict(restart=90, delay=850)
        end, buttons = smb_beam.start_game(lift, setup)
        self.assertEqual(bytes(lift.inputs), buttons)
        self.assertEqual((buttons.count(4), buttons.count(8)), (4, 2))
        self.assertEqual(end[14], 7)
        with self.assertRaisesRegex(ValueError, "menu timing"):
            smb_beam.start_game(lift, dict(setup, pads=[1]))

    def test_saved_menu_delays_must_reproduce_both_screening_observations(self):
        marks = [[i, 24, 112, 500] for i in range(1, 9)]
        start = dict(delay=47, restart=None)
        with patch.object(smb_menu, "candidates", return_value=[(start, bytes(2048))]), \
                patch.object(smb_menu, "errors", return_value=[1, 1]):
            with self.assertRaisesRegex(smb_track.Miss, "failed to reproduce"):
                smb_menu.rank(None, bytes(10), marks, selected=[47, 68])

    def test_screening_cannot_replace_confirmation_on_all_flights(self):
        marks = [[i, 24, 112, 500] for i in range(1, 9)]
        settings = dict(delay=41, restart=None)
        tests = [(settings, b"first"), (dict(delay=62, restart=None), b"second")]
        with patch.object(smb_menu, "candidates", return_value=iter(tests)), \
                patch.object(smb_menu, "errors", side_effect=[[0, 0], [20]*8, [1, 1], [1]*8]):
            delays, info = smb_menu.rank(None, bytes(10), marks)
        self.assertEqual(delays, [tests[1][0]])
        self.assertEqual(info["tested"], 2)
        self.assertEqual(len(info["trials"]), 2)
        self.assertEqual(info["trials"][0]["matches"], 8)
        with patch.object(smb_menu, "candidates", return_value=iter(tests)), \
                patch.object(smb_menu, "errors", return_value=[0, None]):
            with self.assertRaisesRegex(smb_track.Miss, "corroborated"):
                smb_menu.rank(None, bytes(10), marks)


@unittest.skipUnless(importlib.util.find_spec("numpy"), "optional video-host NumPy")
class Motion(unittest.TestCase):
    def test_registered_background_suppresses_stationary_warm_pixels(self):
        import numpy as np
        from tools.sentar import smb_foreground as fg
        image = np.zeros((220, 256), dtype="i2")
        image[90:104, 75:89] = 148
        self.assertFalse(fg.detect(image, image, image, image))
        zero = np.zeros_like(image)
        x, y, score = fg.detect(image, zero, zero, zero)[0]
        self.assertLessEqual(abs(x-74), 1)
        self.assertLessEqual(abs(y-89), 1)
        self.assertGreater(score, 180)
        self.assertTrue(np.array_equal(image, fg.shifted(fg.shifted(image, 4), -4)))
        self.assertFalse(fg.shifted(image, 512).any())
