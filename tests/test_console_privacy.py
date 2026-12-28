"""Offline regressions for console secret redaction and write-only credentials."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "piboard"))

from state import AppState
from web import server


TRAIN_KEY = "fixture-rail-A"
REPLACED_TRAIN_KEY = "fixture-rail-B"
CALENDAR_URL = "https://calendar.example.invalid/private/SYNTH-CAL-TOKEN-9c2b/basic.ics"
REPLACED_CALENDAR_URL = (
    "https://calendar.example.invalid/private/REPLACED-CAL-TOKEN-6a1d/basic.ics"
)
CUSTOM_TOKEN = "SYNTH-CUSTOM-TOKEN-4d8e"
REPLACED_CUSTOM_TOKEN = "SYNTH-CUSTOM-REPLACED-8f0b"
WEATHER_KEY = "SYNTH-WEATHER-API-KEY-3b7c"

RAIL_URL = 'https://rail.example.invalid/private-path'
BASELINE_SECRETS = (TRAIN_KEY, CALENDAR_URL, CUSTOM_TOKEN, RAIL_URL)
SECRET_KEYS = frozenset({"api_key", "ical_url", "access_token", "huxley2_base_url"})

SCHEMAS = {
    "train": {
        "station_crs": {"type": "string", "default": "KGX"},
        "destination_crs": {"type": "string", "default": ""},
        "api_key": {"type": "string", "secret": True, "default": ""},
        "data_source": {
            "type": "select",
            "options": ["mock", "huxley2", "trainiac", "transportapi"],
            "default": "mock",
        },
        "huxley2_base_url": {"type": "string", "default": ""},
    },
    "calendar": {
        # Deliberately untagged: known secret names must stay private anyway.
        "ical_url": {"type": "string", "default": ""},
        "lookahead_days": {"type": "number", "default": 3},
    },
    "weather": {
        "city": {"type": "string", "default": ""},
        # Deliberately untagged: known secret names must stay private anyway.
        "api_key": {"type": "string", "default": ""},
    },
    "custom": {
        "title": {"type": "string", "default": "PiBoard"},
        "access_token": {"type": "string", "secret": True, "default": ""},
    },
    "mock": {
        "preset": {"type": "string", "default": "overview"},
    },
}

BASE_CONFIGS = {
    "train": {
        "station_crs": "KGX",
        "destination_crs": "",
        "api_key": TRAIN_KEY,
        "data_source": "mock",
        "huxley2_base_url": RAIL_URL,
    },
    "calendar": {
        "ical_url": CALENDAR_URL,
        "lookahead_days": 3,
    },
    "weather": {
        "city": "Synthetic City",
        "api_key": "",
    },
    "custom": {
        "title": "Synthetic",
        "access_token": CUSTOM_TOKEN,
    },
    "mock": {
        "preset": "overview",
    },
}

EXPECTED_SECRET_FIELDS = {
    "train": {"api_key": True, "huxley2_base_url": True},
    "calendar": {"ical_url": True},
    "weather": {"api_key": False},
    "custom": {"access_token": True},
    "mock": {},
}

ROUTES = ("rest_source", "compat_rest_provider", "ws_source", "compat_ws_provider")


class FakeProvider:
    default_refresh_interval = 60

    def __init__(self, provider_id):
        self.provider_id = provider_id
        self.display_name = provider_id.title()
        self.schema = copy.deepcopy(SCHEMAS[provider_id])
        self.config = copy.deepcopy(BASE_CONFIGS[provider_id])

    def fetch(self):
        raise AssertionError("offline privacy tests must not fetch")

    def get_refresh_interval(self):
        return float(self.default_refresh_interval)

    def get_config_schema(self):
        return copy.deepcopy(self.schema)

    def update_config(self, new_config):
        self.config.update(new_config)


class ConsolePrivacyTests(unittest.TestCase):
    def setUp(self):
        # Isolated in-memory state; never load or persist local state files.
        self.state = object.__new__(AppState)
        self.state._init()
        self.providers = {sid: FakeProvider(sid) for sid in SCHEMAS}
        for sid, provider in self.providers.items():
            self.state.update_source_config(sid, copy.deepcopy(provider.config))
        self.fetcher = Mock()
        self.patcher = patch.object(server, "app_state", self.state)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.app = server.create_app(self.providers, self.fetcher)
        self.client = self.app.test_client()

    def reset_source(self, source_id):
        config = copy.deepcopy(BASE_CONFIGS[source_id])
        self.providers[source_id].config = copy.deepcopy(config)
        self.state.update_source_config(source_id, copy.deepcopy(config))

    def send_write(self, route, source_id, payload):
        if route == "rest_source":
            response = self.client.post(
                f"/api/source/{source_id}/config", json=payload)
            self.assertEqual(response.status_code, 200, response.get_json())
        elif route == "compat_rest_provider":
            response = self.client.post(
                f"/api/provider/{source_id}/config", json=payload)
            self.assertEqual(response.status_code, 200, response.get_json())
        elif route == "ws_source":
            server._handle_ws_message(
                {"action": "update_source_config", "source_id": source_id,
                 "config": payload},
                self.providers, self.fetcher, Mock())
        elif route == "compat_ws_provider":
            server._handle_ws_message(
                {"action": "update_config", "provider_id": source_id,
                 "config": payload},
                self.providers, self.fetcher, Mock())
        else:
            raise AssertionError(f"unknown route {route}")

    def assert_response_omits(self, response, secrets):
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        text = response.get_data(as_text=True)
        for secret in secrets:
            self.assertNotIn(secret, text)

    def assert_stored_secrets_intact(self):
        for source_id, config in BASE_CONFIGS.items():
            stored = self.state.get_source_config(source_id)
            for key, value in config.items():
                if key in SECRET_KEYS:
                    self.assertEqual(stored[key], value)
            for key, value in self.providers[source_id].config.items():
                if key in SECRET_KEYS:
                    self.assertEqual(value, config[key])

    def test_rest_state_and_sources_hide_secret_values_and_redact_configs(self):
        for url in ("/api/state", "/api/sources", "/api/providers"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assert_response_omits(response, BASELINE_SECRETS)
                self.assert_stored_secrets_intact()

        state_data = self.client.get("/api/state").get_json()
        configs = state_data["source_configs"]
        self.assertEqual(configs["train"]["station_crs"], "KGX")
        self.assertEqual(configs["calendar"]["lookahead_days"], 3)
        self.assertEqual(configs["weather"]["city"], "Synthetic City")
        self.assertEqual(configs["custom"]["title"], "Synthetic")

        sources = self.client.get("/api/sources").get_json()
        providers = self.client.get("/api/providers").get_json()
        self.assertEqual(providers, sources)
        for source_id, expected in EXPECTED_SECRET_FIELDS.items():
            with self.subTest(source_id=source_id):
                item = sources[source_id]
                self.assertEqual(item["secret_fields"], expected)
                self.assertFalse(
                    set(item["config"]) & SECRET_KEYS,
                    f"secret keys must be omitted from {source_id}.config",
                )
        self.assertEqual(sources["train"]["config"]["station_crs"], "KGX")
        self.assertEqual(sources["calendar"]["config"]["lookahead_days"], 3)
        self.assertEqual(sources["weather"]["config"]["city"], "Synthetic City")
        self.assertEqual(sources["custom"]["config"]["title"], "Synthetic")

    def test_legacy_app_fields_stay_private_in_snapshots_and_broadcasts(self):
        app = self.state._state['apps']['uk_station']
        app['app_settings']['api_key'] = TRAIN_KEY
        app['old_settings'] = {'url': CALENDAR_URL}
        self.state._state['apps']['unknown'] = {'old_settings': CUSTOM_TOKEN}
        for url in ('/api/state', '/api/device-status'):
            self.assert_response_omits(self.client.get(url), BASELINE_SECRETS)
        ws = Mock()
        with patch.object(server, '_ws_clients', {ws}):
            self.client.post('/api/app/uk_station/settings', json={'language': 'en'})
            ws.send.assert_called_once()
            self.assertNotIn(TRAIN_KEY, str(ws.send.call_args))
        self.assertEqual(app['app_settings']['api_key'], TRAIN_KEY)

    def test_failed_disk_write_does_not_confirm_clear_or_change_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state.json'
            self.state.set_save_path(str(path))
            self.state.save(str(path))
            before = path.read_bytes()
            with patch('state.os.replace', side_effect=OSError(CALENDAR_URL)):
                r = self.client.post('/api/source/calendar/config?wait=1', json={'ical_url': ''})
            self.assertEqual(r.status_code, 500)
            self.assertFalse(r.get_json().get('saved'))
            self.assertNotIn(CALENDAR_URL, r.get_data(as_text=True))
            self.assert_stored_secrets_intact()
            self.fetcher.force_refresh.assert_not_called()
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_ws_initial_and_get_state_hide_secret_values_without_mutating_storage(self):
        handlers = {}

        def route(_sock, path):
            def register(fn):
                handlers[path] = fn
                return fn
            return register

        with patch("flask_sock.Sock.route", route):
            server.create_app(self.providers, self.fetcher)

        ws = Mock()
        ws.receive.side_effect = [json.dumps({"action": "get_state"}), None]
        handlers["/ws"](ws)
        raw_messages = [call.args[0] for call in ws.send.call_args_list]
        self.assertEqual(len(raw_messages), 2)
        messages = [json.loads(raw) for raw in raw_messages]
        self.assertEqual([message["type"] for message in messages], ["state", "state"])
        for raw, message in zip(raw_messages, messages):
            with self.subTest(message=message):
                for secret in BASELINE_SECRETS:
                    self.assertNotIn(secret, raw)
                self.assertIn("source_configs", message["data"])
        self.assert_stored_secrets_intact()

    def test_saving_non_secret_fields_without_secret_preserves_stored_values(self):
        cases = (
            ("train", {"station_crs": "BHM"}, "station_crs", "BHM",
             {"api_key": TRAIN_KEY}),
            ("calendar", {"lookahead_days": 2}, "lookahead_days", 2,
             {"ical_url": CALENDAR_URL}),
            ("custom", {"title": "Changed"}, "title", "Changed",
             {"access_token": CUSTOM_TOKEN}),
        )
        for route in ROUTES:
            for source_id, payload, field, expected, secrets in cases:
                with self.subTest(route=route, source_id=source_id):
                    self.reset_source(source_id)
                    self.send_write(route, source_id, payload)
                    stored = self.state.get_source_config(source_id)
                    self.assertEqual(stored[field], expected)
                    self.assertEqual(self.providers[source_id].config[field], expected)
                    for key, value in secrets.items():
                        self.assertEqual(stored[key], value)
                        self.assertEqual(self.providers[source_id].config[key], value)
                    response = self.client.get("/api/sources")
                    self.assert_response_omits(response, tuple(secrets.values()))
                    item = response.get_json()[source_id]
                    for key in secrets:
                        self.assertIs(item["secret_fields"][key], True)

    def test_explicit_empty_string_clears_secret_across_routes(self):
        cases = (
            ("train", "api_key", TRAIN_KEY),
            ("calendar", "ical_url", CALENDAR_URL),
            ("custom", "access_token", CUSTOM_TOKEN),
        )
        for route in ROUTES:
            for source_id, key, old_secret in cases:
                with self.subTest(route=route, source_id=source_id, key=key):
                    self.reset_source(source_id)
                    self.send_write(route, source_id, {key: ""})
                    self.assertEqual(self.state.get_source_config(source_id)[key], "")
                    self.assertEqual(self.providers[source_id].config[key], "")
                    for url in ("/api/state", "/api/sources", "/api/providers"):
                        response = self.client.get(url)
                        self.assert_response_omits(response, (old_secret,))
                    item = self.client.get("/api/sources").get_json()[source_id]
                    self.assertIs(item["secret_fields"][key], False)
                    self.assertNotIn(key, item["config"])

    def test_nonempty_secret_replaces_value_without_leaking_across_routes(self):
        cases = (
            ("train", "api_key", TRAIN_KEY, REPLACED_TRAIN_KEY),
            ("calendar", "ical_url", CALENDAR_URL, REPLACED_CALENDAR_URL),
            ("custom", "access_token", CUSTOM_TOKEN, REPLACED_CUSTOM_TOKEN),
            ("weather", "api_key", "", WEATHER_KEY),
        )
        for route in ROUTES:
            for source_id, key, old_secret, new_secret in cases:
                with self.subTest(route=route, source_id=source_id, key=key):
                    self.reset_source(source_id)
                    self.send_write(route, source_id, {key: new_secret})
                    self.assertEqual(
                        self.state.get_source_config(source_id)[key], new_secret)
                    self.assertEqual(self.providers[source_id].config[key], new_secret)
                    secrets_to_hide = tuple(
                        value for value in (old_secret, new_secret) if value)
                    for url in ("/api/state", "/api/sources", "/api/providers"):
                        response = self.client.get(url)
                        self.assert_response_omits(response, secrets_to_hide)
                    item = self.client.get("/api/sources").get_json()[source_id]
                    self.assertIs(item["secret_fields"][key], True)
                    self.assertNotIn(key, item["config"])
                    # Reading redacted outbound views must not alter stored secrets.
                    self.assertEqual(
                        self.state.get_source_config(source_id)[key], new_secret)
                    self.assertEqual(self.providers[source_id].config[key], new_secret)


if __name__ == "__main__":
    unittest.main()
