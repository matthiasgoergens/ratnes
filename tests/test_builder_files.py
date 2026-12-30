"""Which files tools/builder.sh sends to the builder. It needs git, but no builder.

https://github.com/mikolalysenko/ratnes/issues/57
"""
import os
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "builder.sh")


@unittest.skipUnless(shutil.which("git"), "needs git")
class BuilderFilesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = os.path.realpath(folder.name)
        self.git("init", "-q")
        with open(SCRIPT, encoding="utf-8") as script:
            self.write("tools/builder.sh", script.read())
        self.write(".gitignore", "/ignored/\n/.compare_batch_tmp/\n")
        for name in ("src/a.rt", "src/gone.rt", "with a space.txt", "tracked.NES"):
            self.write(name, "old")
        self.git("add", "-A")

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, *args], check=True, capture_output=True)

    def write(self, name, text):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as out:
            out.write(text)

    def run_script(self, *args, **env):
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("RATNES_", "GIT_"))}
        return subprocess.run(["bash", os.path.join(self.root, "tools", "builder.sh"), *args],
                              env={**clean, "RATNES_BUILDER_ENV": "/nonexistent", **env}, capture_output=True, text=True)

    def files(self, **env):
        done = self.run_script("files", **env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return sorted(done.stdout.splitlines())

    def test_only_what_git_tracks_is_sent(self):
        tracked = [".gitignore", "src/a.rt", "tools/builder.sh", "with a space.txt"]
        os.remove(os.path.join(self.root, "src/gone.rt"))
        self.write("ignored/secret.txt", "x")
        self.write("drafts/notes.txt", "x")
        self.write("drafts/game.nes", "x")
        self.assertEqual(self.files(), tracked)
        # All that git doesn't ignore, if asked for, but never a ROM image.
        self.assertEqual(self.files(RATNES_SEND_NEW="1"), sorted([*tracked, "drafts/notes.txt"]))
        self.git("add", "-N", "drafts/notes.txt")
        self.assertEqual(self.files(), sorted([*tracked, "drafts/notes.txt"]))

    def test_the_comparison_tools_job_lists_are_sent(self):
        self.write(".compare_batch_tmp/one/jobs.json", "[]")
        self.assertIn(".compare_batch_tmp/one/jobs.json", self.files())

    def test_what_stays_here_is_named(self):
        self.write("drafts/notes.txt", "x")
        done = self.run_script("dev")
        self.assertNotEqual(done.returncode, 0)  # no builder is configured
        self.assertIn("drafts/notes.txt", done.stderr)
        self.assertNotIn("drafts/notes.txt", self.run_script("dev", RATNES_SEND_NEW="1").stderr)

    def test_a_folder_without_git_is_refused(self):
        shutil.rmtree(os.path.join(self.root, ".git"))
        done = self.run_script("files")
        self.assertEqual(done.returncode, 2)
        self.assertIn("not a git checkout", done.stderr)


if __name__ == "__main__":
    unittest.main()
