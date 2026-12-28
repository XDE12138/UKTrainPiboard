"""Offline privacy checks for the deployment scripts.

Never connects to a device or reads local private files. Temporary fixtures
use fake ssh/rsync executables and a minimal runtime-files.txt manifest.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DEPLOYMENT = ROOT / "piboard" / "deployment"
MARKER = b"DO_NOT_SHIP"
RUNTIME = {
    "apps/assembly.py",
    "board/presentation.py",
    "config.py",
    "main.py",
    "providers/__init__.py",
    "renderer.py",
    "sources/trainiac.py",
    "state.py",
    "version.py",
    "web/static/console.css",
    "web/static/night-express.svg",
    "web/templates/index.html",
}
PRIVATE_PATHS = {
    "providers/local_private.py", "providers/extra_new.py",
    "providers/linked.py", "providers/linked_dir/leak.py",
    "providers/__pycache__/leak.py", "data/state.json",
    "data/state.localrun-backup.tmp", ".env",
}


class DeploymentPrivacyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workdir = Path(temp.name)
        self.base = self.workdir
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("GIT_", "PIBOARD_"))}
        self.env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
        )
        self.has_git = self.git_available()

    def git_available(self):
        for command in (["git"], ["/usr/bin/arch", "-arm64", "/usr/bin/git"]):
            try:
                result = subprocess.run(
                    [*command, "--version"], env=self.env,
                    capture_output=True, text=True)
            except OSError:
                continue
            if result.returncode == 0:
                self.git_prefix = command
                return True
        return False

    def git(self, repo, *args):
        result = subprocess.run(
            [*self.git_prefix, "-c", "user.email=test@example.invalid",
             "-c", "user.name=Test", *args],
            cwd=repo, env=self.env, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"git failed: {result.stderr}")
        return result

    def write(self, path, text, mode=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if mode is not None:
            path.chmod(mode)

    def make_fixture(self, *, git, nested_archive=False):
        root = self.base
        if nested_archive:
            self.write(root / "VERSION", "v9.9.9\n")
            self.git(root, "init", "-q")
            repo = root / "archive" / "repo"
        else:
            repo = root / "repo"
        pb = repo / "piboard"
        for rel in RUNTIME:
            if rel == "sources/trainiac.py":
                content = "SOURCE = 'trainiac'\n"
            elif rel == "web/templates/index.html":
                content = '<input id="language">\n'
            else:
                content = f"# {rel}\n"
            self.write(pb / rel, content)
        self.write(pb / "sources/trainiac.py", "SOURCE = 'trainiac'\n")
        self.write(repo / "VERSION", "v1.2.3\n")
        self.write(pb / "deployment" / "runtime-files.txt",
                   "".join(rel + "\n" for rel in sorted(RUNTIME)))
        for name in ("build-info.sh", "deploy-hybrid.command",
                     "piboard-kmsdrm.service", "stage-runtime.py",
                     "sync-to-pi.sh"):
            dest = pb / "deployment" / name
            shutil.copyfile(DEPLOYMENT / name, dest)
            if name in ("sync-to-pi.sh", "deploy-hybrid.command"):
                dest.chmod(0o755)

        # Arbitrary runtime-looking files, private state and symlinks.
        self.write(pb / "providers" / "extra_new.py",
                   f"VALUE = '{MARKER.decode()}'\n")
        self.write(pb / "providers" / "local_private.py",
                   f"VALUE = '{MARKER.decode()}'\n")
        self.write(pb / "providers" / "__pycache__" / "leak.py",
                   f"# {MARKER.decode()}\n")
        self.write(pb / "data" / "state.json",
                   f'{{"secret": "{MARKER.decode()}"}}\n')
        self.write(pb / "data" / "state.localrun-backup.tmp",
                   f"{MARKER.decode()}\n")
        self.write(pb / ".env", f"SECRET={MARKER.decode()}\n")
        outside = repo / "outside-secret.py"
        self.write(outside, f"SECRET = '{MARKER.decode()}'\n")
        (pb / "providers").mkdir(parents=True, exist_ok=True)
        os.symlink(outside, pb / "providers" / "linked.py")
        outside_dir = repo / "outside-dir"
        self.write(outside_dir / "leak.py", f"SECRET = '{MARKER.decode()}'\n")
        os.symlink(outside_dir, pb / "providers" / "linked_dir")
        if git:
            self.git(repo, "init", "-q")
            tracked = ["VERSION"] + ["piboard/" + rel for rel in RUNTIME]
            tracked += ["piboard/providers/extra_new.py",
                        "piboard/providers/linked.py"]
            self.git(repo, "add", *tracked)
            self.git(repo, "commit", "-qm", "fixture")
        return repo, pb

    def fake_bin(self, ssh_script, *, rsync=False):
        bindir = self.base / f"bin-{len(list(self.base.glob('bin-*')))}"
        bindir.mkdir()
        self.write(bindir / "ssh", ssh_script, mode=0o755)
        if rsync:
            self.write(bindir / "rsync", """#!/bin/sh
printf '%s\\n' "$*" >> "$RSYNC_LOG"
prev=""
last=""
for arg in "$@"; do
  prev="$last"
  last="$arg"
done
mkdir -p "$CAPTURE_DIR"
case "$prev" in
  */)
    cp -R "${prev}." "$CAPTURE_DIR/"
    ;;
  *)
    cp "$prev" "$CAPTURE_DIR/$(basename "$last")"
    ;;
esac
exit 0
""", mode=0o755)
        return bindir

    def sync_env(self):
        ssh_log = self.base / "ssh.log"
        rsync_log = self.base / "rsync.log"
        capture = self.base / "capture"
        service = self.base / "service.capture"
        bindir = self.fake_bin("""#!/bin/sh
printf '%s\\n' "$*" >> "$SSH_LOG"
last=""
for arg in "$@"; do last="$arg"; done
case "$last" in
  *"piboard.service.XXXXXXXX"*)
    cat > "$SERVICE_CAPTURE"
    ;;
  *)
    cat > /dev/null
    ;;
esac
exit 0
""", rsync=True)
        env = dict(self.env)
        env.update(
            PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
            SSH_LOG=str(ssh_log),
            RSYNC_LOG=str(rsync_log),
            SERVICE_CAPTURE=str(service),
            CAPTURE_DIR=str(capture),
        )
        return env, ssh_log, rsync_log, capture, service

    def deploy_env(self):
        ssh_log = self.base / "deploy-ssh.log"
        tar_capture = self.base / "deploy.tar"
        bindir = self.fake_bin("""#!/bin/sh
printf '%s\\n' "$*" >> "$SSH_LOG"
last=""
for arg in "$@"; do last="$arg"; done
case "$last" in
  *"mktemp -d"*)
    printf '/home/pi/CC-UK-TR/.hybrid.AbCd1234\\n'
    ;;
  *"tar -xf -"*)
    cat > "$TAR_CAPTURE"
    ;;
  *)
    cat > /dev/null
    ;;
esac
exit 0
""")
        env = dict(self.env)
        env.update(
            PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
            SSH_LOG=str(ssh_log),
            TAR_CAPTURE=str(tar_capture),
        )
        return env, ssh_log, tar_capture

    def assert_no_private_content(self, paths):
        for path in paths:
            if path.is_file():
                self.assertNotIn(MARKER, path.read_bytes())

    def assert_staging_fails(self, repo, pb):
        env, ssh_log, rsync_log, _, _ = self.sync_env()
        result = subprocess.run(
            ["bash", str(pb / "deployment/sync-to-pi.sh"),
             "pi@secret-host.example"],
            cwd=repo, env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(ssh_log.exists())
        self.assertFalse(rsync_log.exists())

    def test_sync_to_pi_manifest_with_fake_transport(self):
        if not self.has_git:
            self.skipTest("Git executable unavailable")
        repo, pb = self.make_fixture(git=True)
        env, ssh_log, rsync_log, capture, service = self.sync_env()
        result = subprocess.run(
            ["bash", str(pb / "deployment/sync-to-pi.sh"),
             "pi@secret-host.example"],
            cwd=repo, env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout + result.stderr
        self.assertNotIn("secret-host.example", output)
        self.assertNotIn("hostname", output)
        self.assertIn("PiBoard API is ready.", output)

        captured = {str(p.relative_to(capture))
                    for p in capture.rglob("*") if p.is_file()}
        self.assertEqual(captured, RUNTIME | {"BUILD_INFO"})
        for rel in PRIVATE_PATHS:
            self.assertFalse((capture / rel).exists(), rel)
        self.assertFalse(any(p.is_symlink() for p in capture.rglob("*")))
        self.assert_no_private_content(capture.rglob("*"))

        rsync_args = rsync_log.read_text(encoding="utf-8")
        self.assertIn("StrictHostKeyChecking=yes", rsync_args)
        self.assertIn("ConnectTimeout=8", rsync_args)
        self.assertIn("ServerAliveInterval=10", rsync_args)
        ssh_args = ssh_log.read_text(encoding="utf-8")
        self.assertIn("StrictHostKeyChecking=yes", ssh_args)
        self.assertNotIn("/tmp/piboard.service", ssh_args)
        self.assertIn("piboard.service.XXXXXXXX", ssh_args)
        self.assertIn("piboard-pycache.XXXXXXXX", ssh_args)
        self.assertIn("systemctl is-active --quiet", ssh_args)
        self.assertNotIn("systemctl status", ssh_args)
        self.assertIn("curl -fsS -o /dev/null", ssh_args)
        self.assertNotIn("curl -fsS http://127.0.0.1:8080/api/device-status",
                         ssh_args)
        service_text = service.read_text(encoding="utf-8")
        self.assertIn("User=pi\n", service_text)
        self.assertIn(
            "WorkingDirectory=/home/pi/CC-UK-TR/piboard\n", service_text)
        self.assertIn(
            "ExecStart=/usr/bin/python3 /home/pi/CC-UK-TR/piboard/main.py",
            service_text)

    def test_sync_non_git_archive_uses_same_manifest(self):
        if not self.has_git:
            self.skipTest("Git executable unavailable")
        repo, pb = self.make_fixture(git=False, nested_archive=True)
        env, _, _, capture, _ = self.sync_env()
        result = subprocess.run(
            ["bash", str(pb / "deployment/sync-to-pi.sh"),
             "pi@secret-host.example"],
            cwd=repo, env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        captured = {str(p.relative_to(capture))
                    for p in capture.rglob("*") if p.is_file()}
        self.assertEqual(captured, RUNTIME | {"BUILD_INFO"})
        for rel in PRIVATE_PATHS:
            self.assertFalse((capture / rel).exists(), rel)
        self.assertFalse(any(p.is_symlink() for p in capture.rglob("*")))
        self.assert_no_private_content(capture.rglob("*"))

    def test_required_file_missing_or_symlink_fails_before_connect(self):
        if not self.has_git:
            self.skipTest("Git executable unavailable")
        for use_git in (True, False):
            for problem in ("missing", "symlink"):
                with self.subTest(git=use_git, problem=problem):
                    self.base = self.workdir / f"{use_git}-{problem}"
                    self.base.mkdir()
                    repo, pb = self.make_fixture(git=use_git)
                    target = pb / "renderer.py"
                    target.unlink()
                    if problem == "symlink":
                        outside = repo / "replacement.py"
                        self.write(outside, "# replacement\n")
                        os.symlink(outside, target)
                    self.assert_staging_fails(repo, pb)

    def test_git_required_file_must_be_tracked(self):
        if not self.has_git:
            self.skipTest("Git executable unavailable")
        repo, pb = self.make_fixture(git=True)
        self.write(pb / "providers" / "required_extra.py", "# extra\n")
        manifest = pb / "deployment" / "runtime-files.txt"
        manifest.write_text(manifest.read_text(encoding="utf-8")
                            + "providers/required_extra.py\n", encoding="utf-8")
        self.assert_staging_fails(repo, pb)

    def test_sync_rejects_invalid_host_root_and_service(self):
        for overrides in ({"PIBOARD_PI_HOST": "-oProxyCommand=echo"},
                          {"PIBOARD_REMOTE_ROOT": "/"},
                          {"PIBOARD_SERVICE_NAME": "-evil.service"}):
            with self.subTest(overrides=overrides):
                self.base = self.workdir / f"invalid-{len(list(self.workdir.iterdir()))}"
                self.base.mkdir()
                repo, pb = self.make_fixture(git=False)
                env, ssh_log, rsync_log, _, _ = self.sync_env()
                env.update(overrides)
                args = ["bash", str(pb / "deployment/sync-to-pi.sh")]
                if "PIBOARD_PI_HOST" not in overrides:
                    args.append("pi@secret-host.example")
                result = subprocess.run(
                    args, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(ssh_log.exists())
                self.assertFalse(rsync_log.exists())

    def test_deploy_hybrid_check_and_staging(self):
        cases = (True, False) if self.has_git else (False,)
        for use_git in cases:
            with self.subTest(git=use_git):
                self.base = self.workdir / ("deploy-git" if use_git
                                            else "deploy-archive")
                self.base.mkdir()
                repo, pb = self.make_fixture(git=use_git)
                env, ssh_log, tar_capture = self.deploy_env()
                self.write(repo / ".env.piboard-host",
                           "pi@secret-hybrid.example\n")
                check = subprocess.run(
                    ["bash", str(pb / "deployment/deploy-hybrid.command"),
                     "--check"],
                    cwd=repo, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True)
                self.assertEqual(check.returncode, 0, check.stderr)
                self.assertIn("本地文件校验通过", check.stdout)
                self.assertNotIn("secret-hybrid.example",
                                 check.stdout + check.stderr)
                self.assertFalse(ssh_log.exists())

                result = subprocess.run(
                    ["bash", str(pb / "deployment/deploy-hybrid.command")],
                    cwd=repo, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("secret-hybrid.example",
                                 result.stdout + result.stderr)
                ssh_args = ssh_log.read_text(encoding="utf-8")
                self.assertIn("StrictHostKeyChecking=yes", ssh_args)
                self.assertIn("ConnectTimeout=8", ssh_args)
                self.assertIn("ServerAliveInterval=10", ssh_args)

                with tarfile.open(tar_capture, "r") as archive:
                    members = archive.getmembers()
                    names = {m.name[2:] if m.name.startswith("./") else m.name
                             for m in members if m.isfile()}
                    for member in members:
                        self.assertFalse(member.issym(), member.name)
                        self.assertFalse(member.islnk(), member.name)
                        if member.isfile():
                            data = archive.extractfile(member).read()
                            self.assertNotIn(MARKER, data, member.name)
                self.assertEqual(
                    names, RUNTIME | {"SHA256SUMS", "BUILD_INFO"})
                for rel in PRIVATE_PATHS:
                    self.assertNotIn(rel, names)


if __name__ == "__main__":
    unittest.main()
