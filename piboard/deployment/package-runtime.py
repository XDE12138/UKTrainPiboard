"""Build an offline-verifiable PiBoard runtime ZIP from a local release tag."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2]
ENTRYPOINTS = ["config.py", "main.py", "state.py", "version.py", "renderer.py"]
MODULES = {"apps", "bindings", "board", "data", "host", "layouts", "providers",
           "sources", "web", "third_party"}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def package(tag, out):
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError("Expected a stable vX.Y.Z tag")
    commit = git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}").decode().strip()
    timestamp = int(git("show", "-s", "--format=%ct", commit))
    date = datetime.fromtimestamp(timestamp, timezone.utc).timetuple()[:6]
    # Never read runtime files from a working tree that may contain private data.
    names = git("ls-tree", "-rz", "--name-only", commit, "--", "piboard").decode().split("\0")
    files = ENTRYPOINTS + sorted(
        name[len("piboard/"):] for name in names
        if name and name.split("/")[1] in MODULES
        and (name.endswith((".py", ".html", ".js", ".css", ".svg", ".otf"))
             or Path(name).name in {"LICENSE", "NOTICE.md"}))
    runtime = {name: git("show", f"{commit}:piboard/{name}") for name in files}
    manifest = "".join(f"{sha256(data).hexdigest()}  {name}\n"
                       for name, data in runtime.items()).encode()
    build = sha256(manifest).hexdigest()[:12]
    prefix = f"PiBoard-{tag}"
    contents = {
        "LICENSE": git("show", f"{commit}:LICENSE"),
        "VERSION": (tag + "\n").encode(),
        "README.md": (
            f"# PiBoard {tag}\n\nGit commit `{commit}` · Runtime build `{build}`\n\n"
            "解压到新目录，保留旧设备上的私有配置。仅在受信任的局域网中使用。\n\n"
            "Extract into a fresh directory. Keep existing device settings private. "
            "Use the console only on a trusted LAN.\n\n"
            "## 本地预览 / Local preview\n\n"
            "```sh\ncd piboard\npython3 -m pip install -r requirements.txt\n"
            "python3 main.py --window\n```\n\n"
            "控制台 / Console [http://localhost:8080](http://localhost:8080)\n\n"
            "Verify the runtime files inside `piboard/` with `shasum -a 256 -c SHA256SUMS`.\n"
        ).encode(),
        "piboard/requirements.txt": git("show", f"{commit}:piboard/requirements.txt"),
        "piboard/data/state.example.json": git("show", f"{commit}:piboard/data/state.example.json"),
        "piboard/SHA256SUMS": manifest,
        **{"piboard/" + name: data for name, data in runtime.items()},
    }
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f"{prefix}-runtime.zip"
    with ZipFile(archive, "w") as z:
        for path, data in contents.items():
            entry = ZipInfo(f"{prefix}/{path}", date)
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    checksum = sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{checksum}  {archive.name}\n")
    print(f"{archive.name}  {len(runtime)} runtime files  {build}  SHA256 {checksum}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--out-dir", type=Path, default=ROOT / ".visual-review/releases")
    args = parser.parse_args()
    package(args.tag, args.out_dir)
