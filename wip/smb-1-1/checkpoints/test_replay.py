"""Offline checks of the published metadata and the replay guards."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import replay


class Checkpoints(unittest.TestCase):
    def test_all_checkpoints(self):
        checkpoints = sorted(replay.HERE.glob("[0-9]*.json"))
        self.assertTrue(checkpoints)
        for path in checkpoints:
            with self.subTest(name=path.name):
                replay.load(int(path.stem))

    def test_431_inputs(self):
        previous = {h for _, _, h in replay.load(430)["files"]}
        current = replay.load(431)
        self.assertEqual(current["manifest_sha256"],
                         "e57b61197fc02a5638011f556b25c73873e9339d5e4ac65a2b22a7a5f5b18ccf")
        self.assertEqual(sum(row[1] for row in current["files"]), 6885494802)
        needed = [size for _, size, sha in current["files"] if sha not in previous]
        self.assertEqual((len(needed), sum(needed)), (22, 2248609354))

    def test_compact_checkpoints(self):
        checkpoints = sorted((replay.HERE / "compact").glob("[0-9]*.json"))
        self.assertTrue(checkpoints)
        for path in checkpoints:
            with self.subTest(name=path.name):
                original = replay.load(int(path.stem))
                compact = replay.load(int(path.stem), compact=True)
                self.assertNotEqual(compact["manifest_sha256"], original["manifest_sha256"])
                for case in replay.CASES:
                    self.assertEqual(compact["checks"][case]["result"],
                                     original["checks"][case]["result"])

    def test_compact_435_inputs(self):
        original = replay.load(435)
        compact = replay.load(435, compact=True)
        self.assertEqual(compact["manifest_sha256"],
                         "a11d391b435f1f9513bcace9b42f4569d6346787cd92393a5755a77da909d720")
        self.assertEqual(compact["checker_sha256"], original["checker_sha256"])
        self.assertEqual((len(compact["files"]), len(compact["joint_order"])), (105, 89))
        command = [sys.executable, "-B", str(replay.HERE / "replay.py"), "435", "--compact"]
        self.assertEqual(subprocess.check_output(command + ["--manifest"]), replay.manifest(compact))
        lines = subprocess.check_output(command + ["--from-lower", "435"], text=True).splitlines()
        self.assertEqual(lines, [
            "435 frames (compact), 105 inputs, 10,381,013,616 bytes",
            "Absent from 435 by digest: 44 inputs, 3,399,175,717 bytes",
            "Checker not run",
        ])

    def test_missing_compact_record_never_uses_original(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(replay, "HERE", Path(folder)):
            (Path(folder) / "435.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                replay.load(435, compact=True)

    def test_432_inputs(self):
        previous = {h for _, _, h in replay.load(431)["files"]}
        current = replay.load(432)
        self.assertEqual(current["manifest_sha256"],
                         "66976d26bbc11e334e4bafa17231edb3bafeca8e799ebd4bf08ade3f88076af7")
        self.assertEqual(len(current["files"]), 113)
        self.assertEqual(sum(row[1] for row in current["files"]), 6582102902)
        needed = [size for _, size, sha in current["files"] if sha not in previous]
        self.assertEqual((len(needed), sum(needed)), (22, 1779728040))

    def test_controls(self):
        record = replay.load(431)
        claim = replay.arguments(record, "claim")
        for case, changes in [("more", 5), ("fact", 1)]:
            other = replay.arguments(record, case)
            self.assertEqual(len(claim), len(other))
            self.assertEqual(sum(x != y for x, y in zip(claim, other)), changes)

    def test_metadata_changes(self):
        record = replay.load(431)
        for key in ["files", "joint_order", "checks"]:
            with self.subTest(key=key):
                changed = copy.deepcopy(record)
                if key == "checks":
                    changed[key]["more"]["result"] = changed[key]["claim"]["result"]
                else:
                    changed[key].reverse()
                with patch.object(Path, "read_text", return_value=json.dumps(changed)):
                    with self.assertRaises(ValueError):
                        replay.load(431)

    def test_modified_input(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "file"
            path.write_bytes(b"abc")
            record = {"files": [[path.name, 3, replay.sha256(path)]]}
            replay.check_files(record, path.parent)
            path.write_bytes(b"abd")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                replay.check_files(record, path.parent)
            path.write_bytes(b"ab")
            with self.assertRaisesRegex(ValueError, "size mismatch"):
                replay.check_files(record, path.parent)

    @patch("replay.subprocess.run")
    def test_replay_requires_exact_controls(self, run):
        record = replay.load(431)
        root = Path(".")
        binary = root / "liftcheck"
        image = root / "image"
        with patch("replay.sha256", return_value="0" * 64):
            with self.assertRaisesRegex(ValueError, "checker digest"):
                replay.replay(record, root, binary, image)
            run.assert_not_called()
        with patch("replay.sha256", return_value=record["checker_sha256"]), patch("builtins.print"):
            for failure in (None, "unexpected reason", "accepted"):
                replies = []
                for case in replay.CASES:
                    status = int(case != "claim")
                    line = replay.verdict(431, case) + "\n"
                    if case == "fact" and failure:
                        if failure == "accepted":
                            status = 0
                        else:
                            line = "another rejection\n"
                    replies.append(subprocess.CompletedProcess([], status, line.encode()))
                run.side_effect = replies
                if failure:
                    with self.assertRaisesRegex(ValueError, "fact returned"):
                        replay.replay(record, root, binary, image)
                else:
                    replay.replay(record, root, binary, image)
                    self.assertEqual(run.call_count, 3)


if __name__ == "__main__":
    unittest.main()
