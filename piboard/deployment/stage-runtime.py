"""Stage the reviewed PiBoard runtime file manifest for deployment."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

MANIFEST = Path(__file__).resolve().with_name("runtime-files.txt")


def fail(message):
    sys.stderr.write(message + "\n")
    raise SystemExit(1)


def git(repo, *args):
    command = ["git", "-C", str(repo), *args]
    result = subprocess.run(command, check=False, capture_output=True)
    if (result.returncode != 0 and sys.platform == "darwin"
            and (result.returncode not in (0, 1) or b"xcrun" in result.stderr)):
        try:
            return subprocess.run(
                ["/usr/bin/arch", "-arm64", "/usr/bin/git", *command[1:]],
                check=False, capture_output=True)
        except OSError:
            pass
    return result


def regular_file(root, rel):
    parts = rel.split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        return False
    current = root
    for part in parts[:-1]:
        current = os.path.join(current, part)
        try:
            if not stat.S_ISDIR(os.lstat(current).st_mode):
                return False
        except OSError:
            return False
    try:
        mode = os.lstat(os.path.join(current, parts[-1])).st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode)


def main():
    if len(sys.argv) not in (4, 5):
        fail("usage: stage-runtime.py <repo> <piboard> <stage> [<list>]")
    repo, pb_root, stage = (Path(arg).resolve() for arg in sys.argv[1:4])
    try:
        entries = [line.strip() for line in
                   MANIFEST.read_text(encoding="utf-8").splitlines()
                   if line.strip()]
    except OSError as exc:
        fail(f"Unable to read runtime manifest: {exc}")
    if not entries or len(set(entries)) != len(entries):
        fail("Runtime manifest is empty or contains duplicates.")
    for rel in entries:
        if rel.startswith("/") or any(part in ("", ".", "..")
                                      for part in rel.split("/")):
            fail(f"Invalid runtime manifest entry: {rel}")

    top = git(repo, "rev-parse", "--show-toplevel")
    if (top.returncode == 0
            and os.path.realpath(top.stdout.decode("utf-8", "replace").strip())
            == os.path.realpath(str(repo))):
        result = git(repo, "ls-files", "-s", "-z", "--", "piboard")
        if result.returncode != 0:
            fail("Unable to list tracked runtime files.")
        tracked = {}
        for entry in result.stdout.split(b"\0"):
            if not entry:
                continue
            meta, sep, raw_path = entry.partition(b"\t")
            if not sep:
                continue
            fields = meta.split()
            if len(fields) < 3 or fields[2] != b"0":
                continue
            path = raw_path.decode("utf-8", "surrogateescape")
            if path.startswith("piboard/"):
                tracked[path[len("piboard/"):]] = fields[0].decode()
        for rel in entries:
            if tracked.get(rel) not in ("100644", "100755"):
                fail(f"Runtime file is not tracked as a regular file: {rel}")
            if not regular_file(pb_root, rel):
                fail(f"Runtime file is missing or not a regular file: {rel}")
    elif os.path.lexists(repo / ".git"):
        fail("Unable to inspect git repository.")
    else:
        for rel in entries:
            if not regular_file(pb_root, rel):
                fail(f"Runtime file is missing or not a regular file: {rel}")

    stage.mkdir(parents=True, exist_ok=True)
    for rel in entries:
        source = pb_root.joinpath(*rel.split("/"))
        target = stage.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        os.chmod(target, 0o644)
    if len(sys.argv) == 5:
        Path(sys.argv[4]).write_text(
            "".join(rel + "\n" for rel in entries), encoding="utf-8")


if __name__ == "__main__":
    main()
