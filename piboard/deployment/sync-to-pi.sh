#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 0 ]]; then
  PI_HOST="$1"
elif [[ -n "${PIBOARD_PI_HOST:-}" ]]; then
  PI_HOST="${PIBOARD_PI_HOST}"
else
  echo "Usage: $0 <pi-user@pi-host-or-ip>" >&2
  echo "Or set PIBOARD_PI_HOST=<pi-user@pi-host-or-ip>." >&2
  exit 2
fi

case "${PI_HOST}" in
  ''|-*|*[!A-Za-z0-9._@:-]*)
    echo "Invalid PI_HOST." >&2
    exit 2
    ;;
esac

LOCAL_ROOT="${PIBOARD_LOCAL_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
REPO_ROOT="$(cd "${LOCAL_ROOT}/.." && pwd)"
if [[ "${PI_HOST}" != *@* && -z "${PIBOARD_REMOTE_ROOT:-}" ]]; then
  echo "PI_HOST must include a user, for example pi@<pi-host>." >&2
  echo "Alternatively set PIBOARD_REMOTE_ROOT explicitly." >&2
  exit 2
fi

REMOTE_USER="${PI_HOST%@*}"
REMOTE_ROOT="${PIBOARD_REMOTE_ROOT:-/home/${REMOTE_USER}/CC-UK-TR/piboard}"
SERVICE_NAME="${PIBOARD_SERVICE_NAME:-piboard.service}"

case "${REMOTE_USER}" in
  ''|*[!A-Za-z0-9._-]*)
    echo "Invalid remote user." >&2
    exit 2
    ;;
esac
while [[ "${REMOTE_ROOT}" != "/" && "${REMOTE_ROOT}" == */ ]]; do
  REMOTE_ROOT="${REMOTE_ROOT%/}"
done
case "${REMOTE_ROOT}" in
  /)
    echo "Invalid remote root." >&2
    exit 2
    ;;
  /*) ;;
  *)
    echo "Remote root must be an absolute path." >&2
    exit 2
    ;;
esac
case "${REMOTE_ROOT}" in
  *[!A-Za-z0-9._/-]*|*/../*|*/..|*/./*|*/.)
    echo "Invalid remote root." >&2
    exit 2
    ;;
esac
case "${SERVICE_NAME}" in
  ''|-*|*[!A-Za-z0-9_.@-]*)
    echo "Invalid service name." >&2
    exit 2
    ;;
esac

SSH_OPTS=(-o StrictHostKeyChecking=yes -o ConnectTimeout=8 -o ServerAliveInterval=10)
if [[ -n "${PIBOARD_SSH_IDENTITY:-}" ]]; then
  SSH_OPTS+=(-i "${PIBOARD_SSH_IDENTITY}")
fi
RSYNC_RSH="ssh"
for option in "${SSH_OPTS[@]}"; do
  RSYNC_RSH="${RSYNC_RSH} $(printf '%q' "${option}")"
done

WORK_TMP="$(mktemp -d)"
STAGE_DIR="${WORK_TMP}/stage"
BUILD_INFO_TMP="${WORK_TMP}/BUILD_INFO"
SERVICE_TMP="${WORK_TMP}/piboard.service"
FILES_TMP="${WORK_TMP}/files"
cleanup() {
  rm -rf "${WORK_TMP}"
}
trap cleanup EXIT HUP INT TERM

mkdir -p "${STAGE_DIR}"
python3 "${LOCAL_ROOT}/deployment/stage-runtime.py" \
  "${REPO_ROOT}" "${LOCAL_ROOT}" "${STAGE_DIR}" "${FILES_TMP}"

test -s "${STAGE_DIR}/main.py"
bash "${LOCAL_ROOT}/deployment/build-info.sh" "${REPO_ROOT}" sync-to-pi.sh > "${BUILD_INFO_TMP}"

echo "Preparing remote runtime directory and stopping any existing ${SERVICE_NAME}"
ssh "${SSH_OPTS[@]}" "${PI_HOST}" "set -eu
  mkdir -p '${REMOTE_ROOT}'
  load_state=\$(systemctl show --property=LoadState --value '${SERVICE_NAME}')
  if [ \"\$load_state\" != not-found ]; then
    sudo systemctl stop '${SERVICE_NAME}'
  fi"

echo "Syncing reviewed runtime files"
rsync -az -e "${RSYNC_RSH}" \
  "${STAGE_DIR}/" \
  "${PI_HOST}:${REMOTE_ROOT}/"

rsync -az -e "${RSYNC_RSH}" "${BUILD_INFO_TMP}" "${PI_HOST}:${REMOTE_ROOT}/BUILD_INFO"

echo "Validating synced files"
ssh "${SSH_OPTS[@]}" "${PI_HOST}" "set -eu
  cache_dir=\$(mktemp -d \"\${TMPDIR:-/tmp}/piboard-pycache.XXXXXXXX\")
  trap 'rm -rf \"\$cache_dir\"' EXIT HUP INT TERM
  PYTHONPYCACHEPREFIX=\"\$cache_dir\" python3 -m compileall -q '${REMOTE_ROOT}'
  if [ -f '${REMOTE_ROOT}/data/state.json' ]; then
    python3 -m json.tool '${REMOTE_ROOT}/data/state.json' >/dev/null
  fi"

SERVICE_TEMPLATE="${LOCAL_ROOT}/deployment/piboard-kmsdrm.service"
sed \
  -e "s|^User=.*|User=${REMOTE_USER}|" \
  -e "s|^WorkingDirectory=.*|WorkingDirectory=${REMOTE_ROOT}|" \
  -e "s|^ExecStart=/usr/bin/python3 .*main.py|ExecStart=/usr/bin/python3 ${REMOTE_ROOT}/main.py|" \
  "${SERVICE_TEMPLATE}" > "${SERVICE_TMP}"

echo "Installing service file and starting ${SERVICE_NAME}"
ssh "${SSH_OPTS[@]}" "${PI_HOST}" "set -eu
  umask 077
  service_tmp=\$(mktemp \"\${TMPDIR:-/tmp}/piboard.service.XXXXXXXX\")
  trap 'rm -f \"\$service_tmp\"' EXIT HUP INT TERM
  cat > \"\$service_tmp\"
  sudo install -m 0644 \"\$service_tmp\" '/etc/systemd/system/${SERVICE_NAME}'
  sudo systemctl daemon-reload
  sudo systemctl start '${SERVICE_NAME}'
  systemctl is-active --quiet '${SERVICE_NAME}'" < "${SERVICE_TMP}"

echo "Waiting for local PiBoard API"
for attempt in {1..20}; do
  if ssh "${SSH_OPTS[@]}" "${PI_HOST}" \
    "curl -fsS -o /dev/null http://127.0.0.1:8080/api/device-status" 2>/dev/null; then
    echo "PiBoard API is ready."
    exit 0
  fi
  sleep 1
done

echo "PiBoard API did not respond on 127.0.0.1:8080 after 20 seconds" >&2
exit 1
