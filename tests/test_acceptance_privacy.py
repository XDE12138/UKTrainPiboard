"""Offline privacy checks for release acceptance helpers using synthetic data."""
import copy
import datetime
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ACCEPTANCE = load_module("pi_release_acceptance_under_test",
                         "tests/pi_release_acceptance.py")
EXPORT_SCREENS = load_module("export_acceptance_screens_under_test",
                             "piboard/deployment/export-acceptance-screens.py")


class FakeRow:
    pass


class FakeContent:
    def __init__(self, rows=1, footer="Open-Meteo"):
        self.rows = [FakeRow() for _ in range(rows)]
        self.footer = footer


class FakeRaw:
    def __init__(self, **values):
        self.__dict__.update(values)


class FakeSource:
    def __init__(self, data):
        self._cached_data = data


class FakeProvider:
    def __init__(self, config, content=None, raw=None, error=None):
        self.config = copy.deepcopy(config)
        self._content = content
        self._error = error
        if raw is not None:
            self._source = FakeSource(raw)

    def fetch(self):
        if self._error is not None:
            raise self._error
        return self._content

    def get_content(self):
        return self._content


class AcceptancePrivacyTests(unittest.TestCase):
    def test_state_summary_whitelists_safe_fields_only(self):
        secret = "SYNTHETIC-SECRET-CALENDAR-URL-123"
        state = {
            "schema_version": 1,
            "current_app": "uk_station",
            "apps": {
                "uk_station": {
                    "layout": "single",
                    "slots": ["mock"],
                    "app_settings": {
                        "color_theme": "amber",
                        "animations_enabled": False,
                        "language": "hybrid",
                        "overview_rail": True,
                        "private_note": secret,
                    },
                },
                "system_status": {"layout": "single", "slots": [], "app_settings": {}},
                "extra_app": {"layout": "single", "slots": ["secret-source"],
                              "app_settings": {"private": secret}},
            },
            "source_configs": {
                "train": {"station_crs": "BHM", "api_key": "SYNTHETIC-API-KEY"},
                "calendar": {"ical_url": secret},
                "weather": {"city": "SyntheticCity", "api_key": "SYNTHETIC-WX"},
                "custom": {"title": "Synthetic Private Title"},
                "mock": {"preset": "cycle"},
                "secret_extra": {"api_key": secret},
            },
            "device_settings": {
                "brightness": 0.42, "orientation": "portrait", "hostname": "synthetic-host",
            },
        }
        summary = ACCEPTANCE.summarize_state(state)
        text = json.dumps(summary)
        for forbidden in (secret, "BHM", "SYNTHETIC-API-KEY", "SyntheticCity",
                          "SYNTHETIC-WX", "Synthetic Private Title", "synthetic-host",
                          "secret_extra", "secret-source", "private_note"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(summary["current_app"], "uk_station")
        self.assertEqual(summary["source_ids"],
                         ["calendar", "custom", "mock", "train", "weather"])
        self.assertEqual(summary["apps"]["uk_station"]["layout"], "single")
        self.assertEqual(summary["apps"]["uk_station"]["slots"], ["mock"])
        self.assertNotIn("extra_app", summary["apps"])
        self.assertNotIn("private_note",
                         summary["apps"]["uk_station"].get("app_settings", {}))
        self.assertEqual(summary["device_settings"], {"orientation": "portrait"})

    def test_state_summary_suppresses_unexpected_enums(self):
        summary = ACCEPTANCE.summarize_state({
            "schema_version": True,
            "current_app": "SYNTHETIC-APP",
            "apps": {"uk_station": {
                "layout": "SYNTHETIC-LAYOUT", "slots": ["SYNTHETIC-SLOT"],
                "app_settings": {"color_theme": "SYNTHETIC-THEME",
                                 "animations_enabled": "SYNTHETIC-BOOL"},
            }},
            "device_settings": {"orientation": "SYNTHETIC-ORIENTATION"},
            "source_configs": {"SYNTHETIC-SOURCE": {"api_key": "SYNTHETIC-KEY"}},
        })
        text = json.dumps(summary)
        for forbidden in ("SYNTHETIC",):
            self.assertNotIn(forbidden, text)
        self.assertEqual(summary["current_app"], "unknown")
        self.assertEqual(summary["schema_version"], "unknown")
        self.assertEqual(summary["source_ids"], [])
        self.assertEqual(summary["apps"]["uk_station"], {"slots": []})
        self.assertEqual(summary["device_settings"], {})

    def test_version_summary_uses_whitelist(self):
        self.assertEqual(ACCEPTANCE.summarize_version(
            {key: 'private.example.invalid' for key in ('source', 'version', 'tag', 'commit')}), {})
        version = {
            "version": "v0.1.2",
            "commit": "abc123def456",
            "tag": "v0.1.2",
            "source": "tracked-file-release-sync",
            "deployed_at_utc": "2026-11-12T00:00:00Z",
            "hostname": "synthetic-host",
            "operator": "synthetic-user",
            "token": "SYNTHETIC-VERSION-SECRET",
        }
        summary = ACCEPTANCE.summarize_version(version)
        self.assertEqual(summary["version"], "v0.1.2")
        self.assertEqual(summary["commit"], "abc123def456")
        text = json.dumps(summary)
        for forbidden in ("synthetic-host", "synthetic-user", "SYNTHETIC-VERSION-SECRET",
                          "deployed_at_utc"):
            self.assertNotIn(forbidden, text)

    def test_service_summary_redacts_command_environment_and_process_secrets(self):
        project = Path("/synthetic/project")
        summary = ACCEPTANCE.summarize_service(
            "active", "enabled",
            f"/usr/bin/python3 {project}/piboard/main.py --portrait --token=SYNTHETIC-CLI-SECRET",
            "SDL_VIDEODRIVER=kmsdrm SDL_AUDIODRIVER=dummy "
            "API_TOKEN=SYNTHETIC-ENV-SECRET HOST=synthetic-host",
            b"SDL_VIDEODRIVER=kmsdrm\0OTHER=SYNTHETIC-PROC-SECRET\0",
            project_root=project,
        )
        text = json.dumps(summary)
        for forbidden in ("SYNTHETIC-CLI-SECRET", "SYNTHETIC-ENV-SECRET",
                          "SYNTHETIC-PROC-SECRET", "synthetic-host",
                          "/usr/bin/python3", "--portrait", "/synthetic/project"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(summary["active"], "active")
        self.assertEqual(summary["enabled"], "enabled")
        self.assertTrue(summary["exec_start_matches_project"])
        self.assertTrue(summary["environment_sdl_video_driver_kmsdrm"])
        self.assertTrue(summary["environment_sdl_audio_driver_dummy"])
        self.assertEqual(summary["runtime_sdl_backend"], "kmsdrm")

        suspicious = ACCEPTANCE.summarize_service(
            "SYNTHETIC-ACTIVE SECRET", "SYNTHETIC-ENABLED SECRET", "SYNTHETIC-COMMAND",
            "BAD=SYNTHETIC-ENV-SECRET", b"SDL_VIDEODRIVER=SYNTHETIC-BACKEND-SECRET\0",
            project_root=project,
        )
        suspicious_text = json.dumps(suspicious)
        for forbidden in ("SYNTHETIC",):
            self.assertNotIn(forbidden, suspicious_text)
        self.assertEqual(suspicious["active"], "unknown")
        self.assertEqual(suspicious["enabled"], "unknown")
        self.assertEqual(suspicious["runtime_sdl_backend"], "unknown")
        self.assertFalse(suspicious["exec_start_matches_project"])

    def test_provider_summaries_omit_personal_config_and_dynamic_errors(self):
        train_config = {
            "station_crs": "BHM", "api_key": "fixture-rail-C",
            "data_source": "huxley2",
        }
        train = FakeProvider(train_config)
        raw = FakeRaw(
            departures=[1, 2], mode="departures",
            error="HTTP 500 https://example.invalid/?key=SYNTHETIC-ERROR-SECRET",
        )
        summary = ACCEPTANCE.summarize_fetched_provider(
            "train", train, train_config, FakeContent(rows=1), {}, raw)
        text = json.dumps(summary)
        for forbidden in ("BHM", "fixture-rail-C", "SYNTHETIC-ERROR-SECRET",
                          "example.invalid"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(summary["fetch"], "handled_upstream_error")
        self.assertTrue(summary["upstream_error_handled"])
        self.assertNotIn("reason", summary)

        weather_config = {
            "location_mode": "manual", "city": "SyntheticCity",
            "api_key": "SYNTHETIC-WX-KEY",
        }
        weather = FakeProvider(weather_config)
        summary = ACCEPTANCE.summarize_fetched_provider(
            "weather", weather, weather_config, FakeContent(rows=3), {}, None)
        text = json.dumps(summary)
        for forbidden in ("SyntheticCity", "SYNTHETIC-WX-KEY", "Open-Meteo"):
            self.assertNotIn(forbidden, text)
        self.assertTrue(summary["configured_source_used"])
        self.assertTrue(summary["location_config_matches_saved"])
        self.assertTrue(summary["live"])
        redacted = {key: value for key, value in weather_config.items() if key != "api_key"}
        redacted_provider = FakeProvider(redacted)
        summary = ACCEPTANCE.summarize_fetched_provider(
            "weather", redacted_provider, weather_config,
            FakeContent(footer="Open-Meteo"), {}, None)
        self.assertFalse(summary["configured_source_used"])
        self.assertFalse(summary["location_config_matches_saved"])

        calendar_config = {
            "ical_url": "https://calendar.invalid/private.ics", "lookahead_days": 3,
        }
        calendar = FakeProvider(calendar_config)
        raw = FakeRaw(source_label="iCal live", events=[1, 2, 3])
        summary = ACCEPTANCE.summarize_fetched_provider(
            "calendar", calendar, calendar_config, FakeContent(rows=1), {}, raw)
        text = json.dumps(summary)
        self.assertNotIn("private.ics", text)
        self.assertTrue(summary["subscription_configured"])
        self.assertEqual(summary["source"], "iCal live")
        self.assertEqual(summary["events"], 3)
        malicious_raw = FakeRaw(source_label="SYNTHETIC-LABEL", events=[1])
        summary = ACCEPTANCE.summarize_fetched_provider(
            "calendar", calendar, calendar_config, FakeContent(rows=1), {}, malicious_raw)
        self.assertEqual(summary["source"], "unknown")
        self.assertNotIn("SYNTHETIC-LABEL", json.dumps(summary))

        mock_content = FakeContent(rows=0)
        mock_provider = FakeProvider({}, content=mock_content)
        mock_provider._overview_rail = lambda: {
            "state": "MOCK", "detail": "SYNTHETIC-MOCK-DETAIL"}
        mock_provider._overview_calendar_from_content = lambda content, now: {
            "state": "LIVE", "next_label": "SYNTHETIC-EVENT"}
        mock_provider._overview_weather_from_content = lambda content, now: {
            "state": "SYNTHETIC-SECRET-STATE"}
        providers = {
            "calendar": FakeProvider({}, content=FakeContent(rows=0)),
            "weather": FakeProvider({}, content=FakeContent(rows=0)),
        }
        summary = ACCEPTANCE.summarize_fetched_provider(
            "mock", mock_provider, {}, mock_content, providers, None,
            now=datetime.datetime.now())
        self.assertEqual(summary["overview_states"],
                         {"train": "MOCK", "calendar": "LIVE", "weather": "unknown"})
        text = json.dumps(summary)
        for forbidden in ("SYNTHETIC",):
            self.assertNotIn(forbidden, text)

    def test_collect_provider_summaries_uses_private_state_and_safe_errors(self):
        private_configs = {
            "train": {"station_crs": "BHM", "api_key": "SYNTHETIC-TRAIN-KEY",
                      "data_source": "mock"},
            "weather": {"location_mode": "manual", "city": "SyntheticCity",
                        "api_key": "", "units": "metric"},
            "calendar": {"ical_url": "https://calendar.invalid/private.ics",
                         "lookahead_days": 3},
            "custom": {"title": "Synthetic Private Title", "rows": []},
            "mock": {"preset": "cycle"},
        }
        private_state = {"source_configs": private_configs}
        content = FakeContent(rows=1, footer="Open-Meteo")
        providers = {
            sid: FakeProvider(config, content=content)
            for sid, config in private_configs.items()
        }
        providers["train"]._source = FakeSource(FakeRaw(
            departures=[], mode="departures", error=""))
        providers["calendar"]._source = FakeSource(FakeRaw(
            source_label="iCal live", events=[]))
        providers["custom"] = FakeProvider(
            private_configs["custom"], error=RuntimeError(
                "SYNTHETIC-ERROR-DETAIL https://example.invalid/?key=SYNTHETIC-KEY"))
        providers["mock"]._overview_rail = lambda: {"state": "MOCK"}
        providers["mock"]._overview_calendar_from_content = lambda c, now: {"state": "MOCK"}
        providers["mock"]._overview_weather_from_content = lambda c, now: {"state": "MOCK"}

        report = ACCEPTANCE.collect_provider_summaries(providers, private_state)
        for sid in ("train", "weather", "calendar", "mock"):
            self.assertTrue(report[sid]["configured_source_used"], sid)
        self.assertEqual(report["custom"],
                         {"fetch": "fail", "error_type": "RuntimeError"})
        text = json.dumps(report)
        for forbidden in ("BHM", "SYNTHETIC-TRAIN-KEY", "SyntheticCity",
                          "private.ics", "Synthetic Private Title",
                          "SYNTHETIC-ERROR-DETAIL", "SYNTHETIC-KEY"):
            self.assertNotIn(forbidden, text)

    def test_acceptance_script_does_not_publish_state_hash_or_raw_service_fields(self):
        source = (ROOT / "tests/pi_release_acceptance.py").read_text()
        self.assertNotIn("state_sha256", source)
        self.assertNotIn('report["service"]["exec_start"]', source)
        self.assertNotIn('report["service"]["environment"]', source)
        self.assertIn("app_state._state = copy.deepcopy(private_state)", source)
        self.assertIn('report["private_state_preserved"] = disk == backup', source)

    def test_export_screens_default_creates_new_ignored_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with patch.object(EXPORT_SCREENS, "VISUAL_REVIEW_ROOT", root / ".visual-review"):
                first = EXPORT_SCREENS.prepare_output_dir()
                self.assertTrue(first.is_dir())
                self.assertEqual(first.parent.name, ".visual-review")
                marker = first / "keep.txt"
                marker.write_text("synthetic")
                second = EXPORT_SCREENS.prepare_output_dir()
                self.assertNotEqual(first, second)
                self.assertTrue(second.is_dir())
                self.assertTrue(marker.exists())
                explicit = EXPORT_SCREENS.prepare_output_dir(second)
                self.assertEqual(explicit, second)

    def test_export_screens_default_avoids_tracked_artifacts(self):
        self.assertEqual(EXPORT_SCREENS.VISUAL_REVIEW_ROOT, ROOT / ".visual-review")
        source = (ROOT / "piboard/deployment/export-acceptance-screens.py").read_text()
        self.assertNotIn("review_artifacts", source)
        self.assertIn(".visual-review", source)
        self.assertIn("default_output_dir", source)


if __name__ == "__main__":
    unittest.main()
