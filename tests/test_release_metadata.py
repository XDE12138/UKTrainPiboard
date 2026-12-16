"""Offline checks for the deployment marker, without touching the real checkout."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "piboard/deployment/build-info.sh"


class ReleaseMetadataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        (self.root / "VERSION").write_text("v1.2.3\n")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.email=test@example.invalid", "-c", "user.name=Test", *args],
            cwd=self.root, env=self.env, text=True).strip()

    def marker(self):
        result = subprocess.check_output(
            ["bash", str(HELPER), str(self.root), "test"], env=self.env,
            stderr=subprocess.PIPE, text=True)
        return dict(line.split("=", 1) for line in result.splitlines())

    def test_exact_tag_dirty_and_untagged_builds(self):
        try:
            subprocess.run(["git", "--version"], check=True, capture_output=True, env=self.env)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("Git executable unavailable to this Python interpreter")
        self.git("init", "-q")
        self.git("add", "VERSION")
        self.git("commit", "-qm", "fixture")
        self.git("tag", "-a", "v1.2.3", "-m", "fixture")
        commit = self.git("rev-parse", "HEAD")
        marker = self.marker()
        self.assertEqual(marker["tag"], "v1.2.3")
        self.assertEqual(marker["commit"], commit)
        self.assertEqual(marker["source"], "test")
        (self.root / "change.py").write_text("# local\n")
        marker = self.marker()
        self.assertEqual(marker["tag"], "")
        self.assertEqual(marker["commit"], commit + "+local")
        self.git("add", "change.py")
        self.git("commit", "-qm", "next")
        self.assertEqual(self.marker()["tag"], "")
        self.assertEqual(self.marker()["commit"], self.git("rev-parse", "HEAD"))

    def test_archive_has_no_git_identity(self):
        marker = self.marker()
        self.assertEqual(marker["version"], "v1.2.3")
        self.assertEqual(marker["commit"], "unknown")
        self.assertEqual(marker["tag"], "")

    def test_invalid_version_fails_before_deployment(self):
        (self.root / "VERSION").write_text("v1.2.3\ntag=unexpected\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.marker()


if __name__ == "__main__":
    unittest.main()
