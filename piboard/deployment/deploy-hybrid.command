#!/bin/bash
# Run from this checkout on the Mac on the same LAN as PiBoard.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
repo=$(pwd -P)
opts=(-o StrictHostKeyChecking=yes -o ConnectTimeout=8 -o ServerAliveInterval=10)
if [[ -n "${PIBOARD_SSH_IDENTITY:-}" ]]; then
  opts+=(-i "$PIBOARD_SSH_IDENTITY")
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/stage"
export COPYFILE_DISABLE=1
python3 "$repo/piboard/deployment/stage-runtime.py" \
  "$repo" "$repo/piboard" "$tmp/stage" "$tmp/files"
cd "$tmp/stage"
test -s board/presentation.py
test -s web/static/console.css
test -s web/static/night-express.svg
test ! -e data/state.json
grep -q 'id="language"' web/templates/index.html
while IFS= read -r file; do shasum -a 256 "$file"; done < "$tmp/files" > SHA256SUMS
build=$(shasum -a 256 SHA256SUMS | cut -c1-12)
bash "$repo/piboard/deployment/build-info.sh" "$repo" "hybrid-$build" > BUILD_INFO
marker_sha=$(shasum -a 256 BUILD_INFO | cut -d' ' -f1)
echo "PiBoard 中英融合版  $build"
cat BUILD_INFO
if [[ "${1:-}" == --check ]]; then
  shasum -a 256 -c SHA256SUMS >/dev/null
  echo "本地文件校验通过，未连接设备。"
  exit 0
fi
target="${PIBOARD_PI_HOST:-}"
if [[ -z "$target" && -f "$repo/.env.piboard-host" ]]; then
  target=$(<"$repo/.env.piboard-host")
fi
if [[ -z "$target" || "$target" == -* || "$target" == *[[:space:]]* ||
      "$target" == *[!A-Za-z0-9._@:-]* ]]; then
  echo "请设置 PIBOARD_PI_HOST 或在仓库根目录的 .env.piboard-host 中写入 user@host。" >&2
  exit 2
fi
echo "核对设备服务目录并准备部署…"
stage=$(ssh "${opts[@]}" "$target" 'set -eu
  root="$HOME/CC-UK-TR/piboard"
  test "$(systemctl show -p WorkingDirectory --value piboard.service)" = "$root"
  test -f "$root/main.py" && test -f "$root/data/state.json" && test ! -L "$root" || exit 1
  sudo -n true
  mktemp -d "$HOME/CC-UK-TR/.hybrid.XXXXXXXX"')
[[ "$stage" =~ ^/home/[a-zA-Z0-9_-]+/CC-UK-TR/\.hybrid\.[a-zA-Z0-9]+$ ]] || exit 1
tar -cf - . | ssh "${opts[@]}" "$target" "tar -xf - -C '$stage'"
ssh "${opts[@]}" "$target" "bash -s -- '$stage' '$build' '$marker_sha'" <<'REMOTE'
set -euo pipefail
umask 077
stage=$1
build=$2
root="$HOME/CC-UK-TR/piboard"
backup="$stage/previous"
cd "$stage"
test "$(sha256sum BUILD_INFO | cut -d' ' -f1)" = "$3"
test "$(sha256sum SHA256SUMS | cut -c1-12)" = "$build"
sha256sum -c SHA256SUMS >/dev/null
python=python3
if [[ -x "$HOME/CC-UK-TR/.venv/bin/python" ]]; then python="$HOME/CC-UK-TR/.venv/bin/python"; fi
"$python" -m compileall -q .
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy "$python" -c 'import pygame, flask_sock, icalendar, requests, apps.assembly, board.presentation, web.server'
python3 -m json.tool "$root/data/state.json" >/dev/null
echo "校验完成，原版本将保存在 $backup"
rollback() {
  code=$?
  trap - EXIT HUP INT TERM
  if [[ -d "$backup" ]]; then
    sudo -n systemctl stop piboard.service
    if [[ -d "$root" ]]; then mv "$root" "$stage/failed"; fi
    mv "$backup" "$root"
  fi
  sudo -n systemctl start piboard.service
  echo "部署中断，已请求启动原版本。" >&2
  exit "$code"
}
trap rollback EXIT
trap 'exit 1' HUP INT TERM
sudo -n systemctl stop piboard.service
cp -a "$root" "$stage/next"
while read -r digest file; do
  mkdir -p "$stage/next/$(dirname "$file")"
  cp -f "$file" "$stage/next/$file"
done < SHA256SUMS
(cd "$stage/next" && sha256sum -c "$stage/SHA256SUMS" >/dev/null)
cmp "$root/data/state.json" "$stage/next/data/state.json"
cp BUILD_INFO "$stage/next/BUILD_INFO"
mv "$root" "$backup"
mv "$stage/next" "$root"
sudo -n systemctl start piboard.service
python3 - "$build" "$backup" "$root" <<'PY'
import json, sys, time, urllib.request
from pathlib import Path
def get(route):
    with urllib.request.urlopen("http://127.0.0.1:8080/api/" + route, timeout=4) as r:
        return json.load(r)
expected = dict(line.split("=", 1) for line in Path("BUILD_INFO").read_text().splitlines())
assert expected["source"] == "hybrid-" + sys.argv[1]
for _ in range(30):
    try:
        if get("version") == expected:
            break
    except (OSError, ValueError, KeyError):
        pass
    time.sleep(1)
else:
    raise SystemExit("新版服务未就绪")
time.sleep(5)
status = get("device-status")
sources = status["sources"]
if not {"calendar", "weather", "train"} <= sources.keys():
    raise SystemExit("缺少数据源状态")
state = lambda root: json.loads((Path(root) / "data/state.json").read_text())
if state(sys.argv[2]) != state(sys.argv[3]):
    raise SystemExit("配置校验失败")
print("数据源", {key: val["state"] for key, val in sources.items()})
print("语言", status["apps"]["uk_station"]["app_settings"].get("language", "hybrid"))
PY
systemctl is-active --quiet piboard.service
trap - EXIT HUP INT TERM
echo "部署成功，配置校验通过。备份目录 $backup"
REMOTE
