"""Opt-in Pi release check. Never prints private source config or event text.

Run from the deployed project: python3 tests/pi_release_acceptance.py --switch-pages
Reports are written under the project; screenshots are a separate safe-fixture step.
The published report uses an explicit safe whitelist: no raw environment, command
line, private state hash, personal config, dynamic error text or device identifiers.
"""
import argparse
import copy
import hashlib
import json
import logging
import math
import os
import re
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "piboard"))

KNOWN_APP_IDS = frozenset({"uk_station", "system_status"})
KNOWN_SOURCE_IDS = frozenset({"train", "weather", "calendar", "custom", "mock"})
KNOWN_LAYOUTS = frozenset({"single", "dual", "carousel"})
KNOWN_ORIENTATIONS = frozenset({"portrait", "landscape"})
KNOWN_COLOR_THEMES = frozenset({"amber", "green", "white"})
KNOWN_LANGUAGES = frozenset({"hybrid", "en"})
KNOWN_RAIL_MODES = frozenset({"mock", "trainiac", "huxley2", "transportapi"})
KNOWN_WEATHER_MODES = frozenset({"auto", "manual"})
KNOWN_CALENDAR_LABELS = frozenset({"iCal live", "Google Calendar (mock)"})
KNOWN_OVERVIEW_STATES = frozenset({"LIVE", "WAIT", "MOCK", "STALE"})
KNOWN_SDL_BACKENDS = frozenset({"kmsdrm", "x11", "wayland", "dummy", "offscreen"})
SAFE_VERSION_FIELDS = {
    'version': r'v?\d+\.\d+\.\d+(?:-rc\.\d+)?',
    'tag': r'v\d+\.\d+\.\d+(?:-rc\.\d+)?',
    'commit': r'[a-f0-9]{7,40}(?:\+local)?',
    'source': r'git|tracked-file-release-sync|hybrid-[0-9a-f]{12}|sync-to-pi\.sh|runtime-zip',
}
ACTIVE_STATES = frozenset({
    "active", "inactive", "failed", "activating", "deactivating",
    "reloading", "refreshing", "maintenance",
})
ENABLED_STATES = frozenset({
    "enabled", "enabled-runtime", "linked", "linked-runtime", "alias",
    "masked", "masked-runtime", "static", "indirect", "disabled",
    "generated", "transient", "bad",
})


def api(path, data=None):
    request = urllib.request.Request("http://127.0.0.1:8080" + path,
        data=None if data is None else json.dumps(data).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.load(response)


def canonical(value):
    value = copy.deepcopy(value)
    value.pop("dirty", None)
    return value


def command(*args):
    return subprocess.check_output(args, text=True, timeout=10).strip()


def _safe_enum(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"


def _safe_error_type(error):
    name = type(error).__name__
    if isinstance(name, str) and name.isidentifier() and len(name) <= 64:
        return name
    return "Exception"


def _safe_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _safe_throttled(value):
    if (isinstance(value, str) and value.startswith("0x") and 2 < len(value) <= 18
            and all(char in "0123456789abcdefABCDEF" for char in value[2:])):
        return value
    return "unknown"


def summarize_version(version):
    if not isinstance(version, dict):
        return {}
    summary = {}
    for key, pattern in SAFE_VERSION_FIELDS.items():
        value = version.get(key)
        if isinstance(value, str) and re.fullmatch(pattern, value):
            summary[key] = value
    return summary


def summarize_state(state):
    """Return only fixed-enum/boolean/count fields from a state snapshot."""
    if not isinstance(state, dict):
        return {}
    apps = state.get("apps") if isinstance(state.get("apps"), dict) else {}
    apps_summary = {}
    for app_id in sorted(KNOWN_APP_IDS):
        app = apps.get(app_id)
        if not isinstance(app, dict):
            continue
        summary = {}
        layout = _safe_enum(app.get("layout"), KNOWN_LAYOUTS)
        if layout != "unknown":
            summary["layout"] = layout
        slots = app.get("slots")
        if isinstance(slots, list):
            summary["slots"] = [
                slot for slot in slots
                if isinstance(slot, str) and slot in KNOWN_SOURCE_IDS
            ]
        settings = app.get("app_settings")
        if isinstance(settings, dict):
            safe_settings = {}
            for key in ("color_theme", "animations_enabled", "language", "overview_rail"):
                if key not in settings:
                    continue
                value = settings[key]
                if key == "color_theme" and isinstance(value, str) and value in KNOWN_COLOR_THEMES:
                    safe_settings[key] = value
                elif key == "language" and isinstance(value, str) and value in KNOWN_LANGUAGES:
                    safe_settings[key] = value
                elif key in ("animations_enabled", "overview_rail") and isinstance(value, bool):
                    safe_settings[key] = value
            if safe_settings:
                summary["app_settings"] = safe_settings
        apps_summary[app_id] = summary

    device = state.get("device_settings") if isinstance(state.get("device_settings"), dict) else {}
    device_summary = {}
    orientation = _safe_enum(device.get("orientation"), KNOWN_ORIENTATIONS)
    if orientation != "unknown":
        device_summary["orientation"] = orientation

    schema_version = state.get("schema_version")
    if not isinstance(schema_version, int) or isinstance(schema_version, bool):
        schema_version = "unknown"
    source_configs = state.get("source_configs") if isinstance(state.get("source_configs"), dict) else {}
    return {
        "schema_version": schema_version,
        "current_app": _safe_enum(state.get("current_app"), KNOWN_APP_IDS),
        "source_ids": sorted(sid for sid in source_configs if sid in KNOWN_SOURCE_IDS),
        "apps": apps_summary,
        "device_settings": device_summary,
    }


def parse_systemd_environment(text):
    result = {}
    if not isinstance(text, str):
        return result
    import shlex
    try:
        parts = shlex.split(text)
    except ValueError:
        parts = text.split()
    for part in parts:
        if "=" in part:
            key, value = part.split("=", 1)
            if key:
                result[key] = value
    return result


def parse_process_environment(raw):
    result = {}
    if isinstance(raw, bytes):
        for entry in raw.split(b"\0"):
            if b"=" not in entry:
                continue
            key, value = entry.split(b"=", 1)
            result[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
    elif isinstance(raw, str):
        result = parse_systemd_environment(raw.replace("\0", " "))
    return result


def summarize_service(active_raw, enabled_raw, exec_start_raw, environment_raw,
                      runtime_environ_raw, project_root=None):
    project_root = ROOT if project_root is None else Path(project_root)
    exec_start = exec_start_raw if isinstance(exec_start_raw, str) else ""
    service_env = parse_systemd_environment(environment_raw)
    runtime_env = parse_process_environment(runtime_environ_raw)
    runtime_backend = runtime_env.get("SDL_VIDEODRIVER", "")
    if runtime_backend not in KNOWN_SDL_BACKENDS:
        runtime_backend = "unknown"
    return {
        "active": _safe_enum(active_raw, ACTIVE_STATES),
        "enabled": _safe_enum(enabled_raw, ENABLED_STATES),
        "exec_start_matches_project": bool(
            exec_start and str(project_root) in exec_start and "main.py" in exec_start),
        "environment_sdl_video_driver_kmsdrm":
            service_env.get("SDL_VIDEODRIVER") == "kmsdrm",
        "environment_sdl_audio_driver_dummy":
            service_env.get("SDL_AUDIODRIVER") == "dummy",
        "runtime_sdl_backend": runtime_backend,
    }


def summarize_fetched_provider(sid, provider, saved_config, content, providers, raw,
                               now=None):
    summary = {
        "fetch": "pass",
        "rows": len(content.rows),
        "configured_source_used": provider.config == saved_config,
    }
    if sid == "train":
        raw_error = getattr(raw, "error", "") if raw is not None else ""
        raw_mode = getattr(raw, "mode", "") if raw is not None else ""
        departures = getattr(raw, "departures", None) if raw is not None else None
        summary.update(
            mode=_safe_enum(provider.config.get("data_source", "mock"), KNOWN_RAIL_MODES),
            departures=len(departures) if departures is not None else None,
            upstream_error=bool(raw_error) if raw is not None else None,
            live_response_verified=bool(raw is not None and not raw_error and raw_mode == "departures"),
        )
        if raw_error:
            summary["fetch"] = "handled_upstream_error"
            summary["upstream_error_handled"] = True
    elif sid == "weather":
        footer = getattr(content, "footer", None)
        summary.update(
            mode=_safe_enum(provider.config.get("location_mode"), KNOWN_WEATHER_MODES),
            live=footer == "Open-Meteo",
            location_config_matches_saved=provider.config == saved_config,
        )
    elif sid == "calendar":
        raw_label = getattr(raw, "source_label", None) if raw is not None else None
        raw_events = getattr(raw, "events", None) if raw is not None else None
        summary.update(
            subscription_configured=bool(provider.config.get("ical_url")),
            source=_safe_enum(raw_label, KNOWN_CALENDAR_LABELS),
            events=len(raw_events) if raw_events is not None else None,
        )
    elif sid == "mock":
        if now is None:
            import datetime
            now = datetime.datetime.now()

        def overview_state(result):
            state = result.get("state") if isinstance(result, dict) else None
            return _safe_enum(state, KNOWN_OVERVIEW_STATES)

        summary["overview_states"] = {
            "train": overview_state(provider._overview_rail()),
            "calendar": overview_state(provider._overview_calendar_from_content(
                providers["calendar"].get_content(), now)),
            "weather": overview_state(provider._overview_weather_from_content(
                providers["weather"].get_content(), now)),
        }
    return summary


def collect_provider_summaries(providers, private_state):
    source_configs = private_state.get("source_configs", {}) if isinstance(private_state, dict) else {}
    if not isinstance(source_configs, dict):
        source_configs = {}
    summaries = {}
    for sid in ("train", "weather", "calendar", "custom", "mock"):
        provider = providers[sid]
        saved_config = copy.deepcopy(source_configs.get(sid, {}))
        try:
            content = provider.fetch()
            provider._cached_content = content
            raw = getattr(getattr(provider, "_source", None), "_cached_data", None)
            summary = summarize_fetched_provider(
                sid, provider, saved_config, content, providers, raw)
        except Exception as error:
            summary = {"fetch": "fail", "error_type": _safe_error_type(error)}
        summaries[sid] = summary
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--switch-pages", action="store_true", required=True)
    parser.add_argument("--out-dir", default=".visual-review/v0.1.2")
    parser.add_argument("--expected-commit")
    parser.add_argument("--expected-version")
    args = parser.parse_args()
    if "Raspberry Pi" not in Path("/sys/firmware/devicetree/base/model").read_text():
        raise SystemExit("This check is for the deployed Raspberry Pi only")
    out = (ROOT / args.out_dir).resolve()
    if ROOT not in out.parents:
        raise SystemExit("Output must be inside the project")
    out.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.CRITICAL)
    before = api("/api/state")
    state_summary = summarize_state(before)
    report = {"version": summarize_version(api("/api/version")),
              "api_schema_version": state_summary.get("schema_version", "unknown"),
              "source_ids": state_summary.get("source_ids", []), "pages": {}, "data": {}}
    if args.expected_commit:
        assert report["version"].get("commit") == args.expected_commit
    if args.expected_version:
        assert report["version"].get("version") == args.expected_version
    manifest_path = ROOT / ".visual-review/v0.1.2/manifest.json"
    manifest = json.loads(manifest_path.read_text())
    assert all((ROOT / p).is_file() and hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == h
               for p, h in manifest.items()), "Deployed source checksum mismatch"
    report["source_checksums"] = {"files": len(manifest), "mismatches": 0,
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest()}
    report["api_state_summary"] = {
        "current_app": state_summary.get("current_app", "unknown"),
        "apps": state_summary.get("apps", {}),
        "device_settings": state_summary.get("device_settings", {}),
    }
    for path, payload in (("/api/layout", {"slots": [{}]}),
                          ("/api/source/custom/config", {"title": []})):
        try:
            api(path, payload)
        except urllib.error.HTTPError as error:
            assert error.code == 400
        else:
            raise AssertionError("Invalid live API write was accepted")
    assert canonical(api("/api/state")) == canonical(before)
    report["invalid_write_rejected_without_mutation"] = True
    pid = int(command("systemctl", "show", "piboard.service", "-p", "MainPID", "--value"))
    active_status = command("systemctl", "is-active", "piboard.service")
    enabled_status = command("systemctl", "is-enabled", "piboard.service")
    exec_start = command("systemctl", "show", "piboard.service", "-p", "ExecStart", "--value")
    service_environment = command("systemctl", "show", "piboard.service", "-p", "Environment", "--value")
    with open(f"/proc/{pid}/environ", "rb") as file:
        runtime_environ = file.read()
    report["service"] = summarize_service(
        active_status, enabled_status, exec_start, service_environment,
        runtime_environ, ROOT)
    from simple_websocket import Client
    ws = Client.connect("ws://127.0.0.1:8080/ws")
    try:
        assert json.loads(ws.receive(timeout=8))["type"] == "state"
        api("/api/state")
        ws.send(json.dumps({"action": "get_state"}))
        assert json.loads(ws.receive(timeout=8))["type"] == "state"
        report["http_with_websocket"] = "pass"
    finally:
        ws.close()
    original = before["apps"]["uk_station"]
    preset = before["source_configs"]["mock"].get("preset")
    if preset is None:
        raise SystemExit("Explicit original preset required for exact API restoration")
    try:
        api("/api/current-app", {"app_id": "uk_station"})
        api("/api/source/mock/config", {"preset": "overview"})
        for page, slot in (("overview", "mock"), ("train", "train"), ("weather", "weather"),
                           ("calendar", "calendar"), ("custom", "custom")):
            api("/api/app/uk_station/layout", {"layout": "single", "slots": [slot]})
            time.sleep(3)
            state = api("/api/state")
            assert state["apps"]["uk_station"]["slots"] == [slot]
            assert command("systemctl", "show", "piboard.service", "-p", "MainPID", "--value") == str(pid)
            report["pages"][page] = "API selected; same render process alive"
    finally:
        api("/api/source/mock/config", {"preset": preset})
        api("/api/app/uk_station/layout", {"layout": original["layout"], "slots": original["slots"]})
        api("/api/current-app", {"app_id": before["current_app"]})
    assert canonical(api("/api/state")) == canonical(before), "Runtime state was not restored"
    disk = json.loads((ROOT / "piboard/data/state.json").read_text())
    backup = json.loads((ROOT / ".visual-review/v0.1.2/state.before.json").read_text())
    report["private_state_preserved"] = disk == backup
    assert disk == backup, "Private persisted state differs from pre-release backup"
    # Fetch with the full saved configuration from private persisted state.
    # The console/API snapshot may omit secret fields, so never use it here.
    private_state = copy.deepcopy(disk)
    from state import app_state
    from main import build_providers
    app_state._state = copy.deepcopy(private_state)
    providers = build_providers()
    report["data"] = collect_provider_summaries(providers, private_state)
    def ticks():
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[11]) + int(fields[12])
    start, started = ticks(), time.monotonic()
    time.sleep(5)
    cpu = (ticks() - start) / os.sysconf("SC_CLK_TCK") / (time.monotonic() - started) * 100
    memory = {line.split(":", 1)[0]: line.split(":", 1)[1].strip()
              for line in Path(f"/proc/{pid}/status").read_text().splitlines()
              if line.startswith(("VmRSS:", "VmHWM:"))}
    device = api("/api/device-status")
    report["device"] = {"hostname": "<redacted-host>", "temp_c": _safe_number(device.get("temp_c")),
        "throttled": _safe_throttled(device.get("throttled")),
        "cpu_percent_one_core_5s": round(cpu, 2), **memory}
    report["timestamp_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (out / "acceptance.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0 if all(v["fetch"] in ("pass", "handled_upstream_error")
                    for v in report["data"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
