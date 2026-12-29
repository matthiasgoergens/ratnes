"""Paired measurements and rejoining searches, without a cartridge or recording."""
from __future__ import annotations

import csv
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.sentar import route, smb_polish, smb_precision, smb_route, smb_steering
from tools.sentar.smb_search import A, B, LEFT, RIGHT
from tools.sentar.smb_trace import encode


def state(x=100, y=80):
    c = bytearray(2048)
    c[14], c[0x770] = 8, 1
    c[0x217], c[0x214] = x, y-1
    return bytes(c)


def sample(picture=11, t=1, x=104):
    return [picture, t, x, 80, 0, 0, 0, 100, 960, 0]


def job(**options):
    data = dict(method="polish", name="fixed", observations="track", width=8,
                timing="a"*64, effects=[], projectiles=[], outlines=[[11, 104, 80]])
    return {**data, **options}


class Tiny:
    """An action lasts one step. Some variants have longer hidden effects."""

    def __init__(self, side_effect=None, stroke=False):
        self.side_effect = side_effect
        self.stroke = stroke

    def step(self, prev, mask):
        c = bytearray(state(104 if mask & (RIGHT | A) else 100))
        if mask & A:
            if self.stroke:
                c[0xff] = 4
            else:
                c[0x1d], c[0x9f] = 1, 249
        if self.side_effect is not None:
            c[self.side_effect] = prev[self.side_effect] | int(bool(mask))
        return bytes(c)


class Platform:
    """A jump moves up for twelve ticks. Directional input has no effect."""

    def __init__(self, remember=False):
        self.remember = remember

    def step(self, prev, pad):
        c = bytearray(state(100))
        takeoff = pad & A and not prev[0x1d]
        c[100] = 12 if takeoff else max(0, prev[100]-1)
        if c[100]:
            c[0x1d], c[0x9f], c[0x214] = 1, 250, 67
        if self.remember:
            c[101] = prev[101]+int(bool(takeoff))
        return bytes(c)


def packet(states, complete, keys=None):
    return dict(rows=len(states), complete=complete, t0=0, trace={"ram": encode(b"".join(states))},
                keys=keys or [0]*len(states))


class Refinement(unittest.TestCase):
    def test_steering_from_first_tick_rejoins_and_counts_each_picture(self):
        measurements = [sample(), sample(12)]
        stage = job(outlines=[[11, 103, 80], [12, 104, 80]])
        out, stats = smb_route.stage(Tiny(), state(), state(), bytes(3), stage, measurements)
        self.assertEqual(out, bytes([RIGHT, 0, 0]))
        self.assertEqual(stats["original"], [0, 2])
        self.assertEqual(stats["blended"], [0, 2])
        self.assertEqual(stats["compared"], 2)
        self.assertEqual(stats["changed"], 1)
        self.assertEqual(stats["edits"][0]["rejoined"], 3)
        self.assertEqual(stats["edits"][0]["kind"], "steering")

    def test_rejoin_requires_full_equality_and_suffix_coverage(self):
        for lift, original in [(Tiny(0x123), bytes(4)), (Tiny(), bytes(1))]:
            found, stats = smb_polish.polish(lift, state(), original, job(), [sample()])
            self.assertEqual(found, original)
            self.assertFalse(stats["edits"])

    def test_bounds_stop_before_pipe_and_never_branch_on_down(self):
        q = smb_polish.Session(Tiny(), state(), bytes(6), job(), [sample(t=3)])
        pipe = bytearray(q.states[5])
        pipe[14] = 2
        q.states[5] = bytes(pipe)
        self.assertEqual(list(smb_steering.regions(q)), [(1, 4)])
        self.assertEqual(smb_steering.choices(32 | B, state()), (32 | B,))
        self.assertTrue(all(k & A and k & (RIGHT | LEFT) != RIGHT | LEFT
                            for k in smb_steering.choices(A | B, state())))

    def test_camera_projectiles_and_hud_even_if_the_state_later_rejoins(self):
        q = smb_polish.Session(Tiny(), state(), bytes(4), job(projectiles=[1]), [sample()])
        for byte in [0x71c, 0x230, 0x770, 0x75f, 0x75c, 0x7ed, 0x7f8, 14]:
            changed = bytearray(state(104))
            changed[byte] += 1
            self.assertFalse(q.allowed(1, bytes(changed)), hex(byte))
        self.assertTrue(q.allowed(1, state(104)))
        self.assertIsNone(q.trial(1, bytes([A]), "steering"))

    def test_coin_vote_allows_only_matching_adjacent_hud(self):
        q = smb_polish.Session(Tiny(), state(), bytes(4), job(effects=[[2, "coin", -1]]), [sample()])
        coin = bytearray(state())
        coin[0x7ee] += 1
        q.states[2] = bytes(coin)
        self.assertTrue(q.allowed(1, bytes(coin)))
        self.assertFalse(q.allowed(3, bytes(coin)))
        coin[0x7f9] += 1
        self.assertFalse(q.allowed(1, bytes(coin)))

    def test_reject_one_lost_picture_even_if_two_others_improve(self):
        measurements = [sample(), sample(12), sample(13, x=100)]
        stage = job(outlines=[[11, 104, 80], [12, 104, 80], [13, 100, 80]])
        q = smb_polish.Session(Tiny(), state(), bytes(4), stage, measurements)
        self.assertIsNone(q.trial(1, bytes([RIGHT]), "steering"))
        q = smb_polish.Session(Tiny(), state(), bytes(4), job(outlines=[[11, 100, 80]]), [sample()])
        self.assertIsNone(q.trial(1, bytes([RIGHT]), "steering"))

    def test_sound_only_proposes_moves_both_detectors_have_to_support(self):
        original = bytes([0, A, 0, 0, 0])
        for event in ("jump", "stroke"):
            q = smb_polish.Session(Tiny(stroke=event == "stroke"), state(), original,
                                   job(effects=[[2, event, 1]]), [sample(t=3)])
            found, stats = smb_polish.combine(q, list(q.onsets()))
            self.assertEqual(found, bytes([0, 0, A, 0, 0]))
            self.assertEqual(stats["blended"], [0, 1])
            self.assertEqual(stats["edits"][0]["kind"], event)
            q.effects = [(2, event, -1)]
            self.assertEqual(list(q.onsets()), [])
            q.effects = [(2, "stroke" if event == "jump" else "jump", 1)]
            self.assertEqual(list(q.onsets()), [])

    def test_walk_requires_a_level_track_and_an_independent_nearby_sound(self):
        path = bytes([0, 0, A])+bytes(19)+bytes([A])+bytes(18)
        measured = [sample(t, t=t, x=100) for t in (3, 5, 7, 9, 11, 13)]
        config = job(outlines=[[p[0], 100, 80] for p in measured])

        def run(signals, stage=config, lift=None):
            return smb_route.stage(lift or Platform(), state(100), None, path, stage, measured, signals)

        cues = [[23., 1.]]
        found, stats = run(cues)
        self.assertEqual(found, bytes(22)+path[22:])
        self.assertEqual(stats["grounded_trials"][0]["takeoff"], 3)
        self.assertEqual(stats["edits"][0]["kind"], "grounded")
        self.assertEqual(stats["blended"], [0, 6])
        for other in ([], [[3., 1.]]+cues, [[40., 1.]]):
            self.assertEqual(run(other)[0], path)
        moved, details = run(cues, dict(config, effects=[[3, "jump", 1]]))
        self.assertNotIn("grounded_trials", details)
        self.assertEqual(details["edits"][0]["kind"], "jump")
        self.assertEqual(moved[2:4], bytes([0, A]))
        self.assertEqual(run(cues, lift=Platform(remember=True))[0], path)
        # One tracker sees an airborne player. The trial must abstain.
        self.assertEqual(run(cues, dict(config, outlines=config["outlines"][:-1]+[[13, 100, 68]]))[0],
                         path)
        self.assertEqual(run(cues, dict(config, outlines=config["outlines"][:4]))[0], path)

    def test_proposals_cannot_overlap_during_a_return_to_the_old_state(self):
        q = smb_polish.Session(Tiny(), state(), bytes(5), job(outlines=[[11, 104, 80], [12, 104, 80]]),
                               [sample(), sample(12, t=2)])
        candidates = [q.trial(t, bytes([RIGHT]), "steering") for t in (1, 2)]
        self.assertTrue(all(candidates))
        found, stats = smb_polish.combine(q, candidates)
        self.assertEqual(found, bytes([RIGHT])+bytes(4))
        self.assertEqual(stats["blended"], [0, 1])


class Clock(unittest.TestCase):
    def test_never_score_partial_ram_and_never_drop_the_camera_constraint(self):
        states = [state()]*5
        baseline = packet(states, [0, 1, 3, 4])
        scenes = [dict(points=[sample(10), sample(), sample(12), sample(13)], shots=[[13]])]
        rows, ids, anchors = smb_precision.samples(scenes, {10: 1, 11: 2, 12: 3, 13: 4},
                                                    baseline, b"".join(states))
        self.assertEqual([r[:2] for r in rows], [[11, 1], [12, 1], [13, 2]])
        self.assertEqual(ids, {11, 13})
        self.assertEqual(anchors, [2])

    def test_recount_two_power_on_traces_and_reject_timing_or_count_changes(self):
        before = packet([state()]*4, [0, 1, 2, 3])
        after = packet([state(), state(104), state(), state()], [0, 1, 2, 3])
        report = dict(original=[0, 1], blended=[0, 1], compared=1, changed=1)
        stage = job(timing=smb_precision.timing(before))
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            summary = smb_precision.compare(folder, stage, [sample()], before, after, report)
            self.assertEqual(summary["remaining"], [])
            with (folder / "positions.csv").open() as f:
                entry, = csv.DictReader(f)
            self.assertEqual([entry["picture"], entry["row"], entry["tick"]], ["11", "2", "1"])
            self.assertEqual([entry["blended_before"], entry["blended_after"]], ["4", "0"])
            with self.assertRaisesRegex(ValueError, "disagree"):
                smb_precision.compare(folder, stage, [sample()], before, after, dict(report, compared=2))
            after["complete"] = [0, 2, 3]
            with self.assertRaisesRegex(ValueError, "clock"):
                smb_precision.compare(folder, stage, [sample()], before, after, report)

    def test_plan_rejects_input_sequences_and_malformed_measurements(self):
        opening = dict(method="beam", name="first", observations="track", end=6, width=1)
        plan = dict(version=1, boot=26, observations={"track": [sample()]}, stages=[opening, job()])
        smb_route.check(plan)
        for extra in ({"pads": [0]}, {"through": 2}, {"width": 0}, {"timing": "x"*64},
                      {"effects": [[1, "coin", True]]}, {"effects": [[1, "jump", 2]]},
                      {"effects": [[1, "stroke", -1], [1, "jump", 1]]}, {"projectiles": [5]},
                      {"outlines": [[11, 3, float("nan")]]}, {"outlines": [[12, 2, 3]]},
                      {"outlines": [[11, 100, 80]]*2}):
            with self.assertRaises(ValueError, msg=str(extra)):
                smb_route.check(dict(plan, stages=[opening, job(**extra)]))
        for stages in ([job()], [job(), opening], [opening, job(), opening]):
            with self.assertRaisesRegex(ValueError, "finish"):
                smb_route.check(dict(plan, stages=stages))

    def test_cli_requires_a_video_search_and_preserves_defaults(self):
        with TemporaryDirectory() as temp, patch("sys.stderr"):
            args = ["rom", "--video", "v", "-o", temp+"/out"]
            self.assertFalse(route.options(args+["--auto"]).refine_positions)
            self.assertTrue(route.options(args+["--auto", "--refine-positions"]).refine_positions)
            for v in ([], ["--auto", "--measure-only"]):
                with self.assertRaises(SystemExit):
                    route.options(args+v+["--refine-positions"])


@unittest.skipUnless(importlib.util.find_spec("numpy"), "optional video-host NumPy")
class VideoHost(unittest.TestCase):
    def test_paired_sound_shift_with_duplicates_silence_and_weak_votes(self):
        import numpy as np
        from tools.sentar import smb_effects as audio

        positions = np.arange(7)*4000+1200
        clip = np.zeros(29000)
        waveform = np.random.default_rng(7).normal(size=1400)
        for i, center in enumerate(positions):
            start = center+int(i == 2)*132
            clip[start:start+1400] = waveform
        offsets = audio.residuals(clip, positions, 132)
        self.assertEqual([audio.vote(offsets[i]) for i in range(7)], [0, 0, 1, 0, 0, 0, 0])
        self.assertFalse(audio.residuals(clip*0, positions, 132))
        for weak in ([1, 1], [0, 1, 2], [-2, -2, -2], [0, 0, 0, 1, 1, 1]):
            self.assertIsNone(audio.vote(weak))

    def test_sound_clock_uses_measured_overlap_at_both_ends(self):
        from types import SimpleNamespace
        import numpy as np
        from tools.sentar import smb_effects as audio

        opts = SimpleNamespace(raw=False, fps=None, video="capture")
        fps = float(audio.region_fps("ntsc"))
        scenes = [{"points": [[1, 0], [2, 6*fps]]}, {"points": [[3, 10*fps], [4, 12*fps]]}]
        grid = {2: 1000, 3: 1240}
        events = [(0, 999)]+[(i+1, 1000+i*30) for i in range(7)]+[(8, 1241)]
        clip = np.zeros(9*audio.HZ, dtype="<i2")
        waveform = np.random.default_rng(17).integers(-6000, 6000, size=1400)
        for i in range(7):
            first = 4*audio.HZ+i*(audio.HZ//2)+int(i == 2)*133
            clip[first:first+len(waveform)] = waveform
        with patch.object(audio, "pcm16", return_value=clip.tobytes()) as read, \
                patch.object(audio, "events", return_value={"jump": events}):
            for missing in ({}, {2: 12}, {2: 50, 3: 50}, {2: 51, 3: 50}):
                moves, reason = audio.measure(opts, 10., None, None, scenes, missing)
                self.assertEqual((moves, reason), ([], {"reason": "incomplete time span"}))
            read.assert_not_called()
            moves, info = audio.measure(opts, 10., None, None, scenes, grid)
        read.assert_called_once_with("capture", 12., 9.)
        self.assertEqual(grid, {2: 1000, 3: 1240})
        self.assertEqual(moves, [[3, "jump", 1]])
        self.assertEqual(info["jump"]["supported"], 7)

    def test_photo_stream_uses_only_requested_ids_and_checks_capture(self):
        import numpy as np
        from tools.sentar import smb_outline as outline
        from tools.sentar.smb_screen import Stream
        from types import SimpleNamespace

        poses = [[0, [16*y+x for y in range(16) for x in range(4, 13)], [], []]]
        scenes = [dict(points=[sample(i, x=8) for i in range(12, 32)])]
        frames = []
        for i in range(20):
            rgb = np.zeros((240, 256, 3), dtype="u1")
            rgb[80:96, 12+int(i == 9)*3:21+int(i == 9)*3] = [224, 96, 12]
            frames.append(rgb.tobytes())

        def decode(sink, opts):
            for i, frame in enumerate(frames):
                sink.append(i/30, frame)

        opts = SimpleNamespace(locate_screen=False, skip=12)
        probe = Stream(outline.Patches(12, scenes, set(), poses))
        decode(probe, opts)
        ids = {12, 19, 21, 29}
        with patch.object(outline, "decode", decode):
            found = outline.measure(opts, None, probe.signature.hexdigest(), scenes, ids, poses)
            self.assertEqual([r[0] for r in found], sorted(ids))
            self.assertGreater(found[2][1], found[1][1]+1)
            with self.assertRaisesRegex(ValueError, "timestamps"):
                outline.measure(opts, None, "wrong", scenes, ids, poses)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            outline.Patches(12, scenes, ids, poses).result()
