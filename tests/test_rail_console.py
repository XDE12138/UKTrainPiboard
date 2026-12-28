"""Offline regressions for the rail console: diagnostics, validation and writes."""
import copy
import json
import os
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "piboard"))

from state import AppState
from web import server


TRAIN_SCHEMA = {
    "station_crs": {"type": "string", "default": "KGX"},
    "destination_crs": {"type": "string", "default": ""},
    "data_source": {
        "type": "select",
        "options": ["mock", "trainiac", "huxley2", "transportapi"],
        "default": "mock",
    },
    "huxley2_base_url": {"type": "string", "default": ""},
    "api_key": {"type": "string", "secret": True, "default": ""},
}


class FakeTrainProvider:
    provider_id = "train"
    display_name = "Train Departures"
    default_refresh_interval = 60

    def __init__(self, schema=None, config=None):
        self.schema = copy.deepcopy(schema or TRAIN_SCHEMA)
        self.config = dict(config or {
            "station_crs": "KGX",
            "destination_crs": "",
            "data_source": "mock",
            "huxley2_base_url": "",
            "api_key": "",
        })
        self.last_success = None
        self.refresh_failed = False
        self._cached_content = None
        self.update_hook = None
        self.updated_configs = []

    def fetch(self):
        raise AssertionError("offline test must not fetch")

    def get_refresh_interval(self):
        return float(self.default_refresh_interval)

    def get_config_schema(self):
        return copy.deepcopy(self.schema)

    def update_config(self, new_config):
        if self.update_hook:
            self.update_hook(self, new_config)
        self.config.update(new_config)
        self.updated_configs.append(dict(new_config))


class FakeRailTrainProvider(FakeTrainProvider):
    def __init__(self, schema=None, config=None, diagnostics=None, error=None):
        super().__init__(schema=schema, config=config)
        self.diagnostics = diagnostics
        self.diagnostics_error = error

    def rail_diagnostics(self):
        if self.diagnostics_error:
            raise self.diagnostics_error
        return self.diagnostics


class ImmediateFuture:
    def __init__(self, ok):
        self.ok = ok

    def result(self, timeout=None):
        return self.ok


class TimedOutFuture:
    def result(self, timeout=None):
        raise FutureTimeoutError()


class BlockingFuture:
    def __init__(self):
        self.called = threading.Event()
        self.release = threading.Event()

    def result(self, timeout=None):
        self.called.set()
        self.release.wait(timeout)
        return False


class RailConsoleTestBase(unittest.TestCase):
    provider_cls = FakeTrainProvider

    def setUp(self):
        self.state = object.__new__(AppState)
        self.state._init()
        self.provider = self.provider_cls()
        self.providers = {"train": self.provider}
        self.fetcher = Mock()
        self.fetcher.force_refresh.return_value = ImmediateFuture(True)
        self.patcher = patch.object(server, "app_state", self.state)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.app = server.create_app(self.providers, self.fetcher)
        self.client = self.app.test_client()
        self.state.update_source_config("train", dict(self.provider.config))


class RailValidationTests(RailConsoleTestBase):
    def assert_rejected(self, url, payload):
        before = self.state.get_all()
        configs = copy.deepcopy(self.provider.config)
        self.fetcher.force_refresh.reset_mock()
        response = self.client.post(url, data=json.dumps(payload),
                                    content_type="application/json")
        self.assertEqual(response.status_code, 400, (url, payload, response.get_json()))
        self.assertIn("error", response.get_json())
        self.assertEqual(self.state.get_all(), before)
        self.assertEqual(self.provider.config, configs)
        self.fetcher.force_refresh.assert_not_called()

    def test_rest_rejects_invalid_train_crs(self):
        for payload in (
            {"station_crs": ""},
            {"station_crs": "KG"},
            {"station_crs": "KGXY"},
            {"station_crs": "KG X"},
            {"station_crs": "KG-1"},
            {"station_crs": "KG!"},
            {"station_crs": "ＫＧＸ"},
            {"station_crs": "KGÉ"},
            {"station_crs": 123},
            {"destination_crs": "B"},
            {"destination_crs": "BHMM"},
            {"destination_crs": "B M"},
            {"destination_crs": "B-1"},
            {"station_crs": "KGX", "destination_crs": "bad!"},
        ):
            for url in ("/api/source/train/config", "/api/provider/train/config"):
                with self.subTest(url=url, payload=payload):
                    self.assert_rejected(url, payload)

    def test_rest_accepts_three_ascii_alnum_and_optional_empty_destination(self):
        for payload in (
            {"station_crs": "kgx", "destination_crs": ""},
            {"station_crs": "KGX", "destination_crs": "bhm"},
            {"station_crs": "k1x", "destination_crs": "B2M"},
            {"destination_crs": ""},
        ):
            for url in ("/api/source/train/config", "/api/provider/train/config"):
                with self.subTest(url=url, payload=payload):
                    self.fetcher.force_refresh.reset_mock()
                    response = self.client.post(url, json=payload)
                    self.assertEqual(response.status_code, 200, response.get_json())
                    for key, value in payload.items():
                        self.assertEqual(self.state.get_source_config("train")[key], value)
                        self.assertEqual(self.provider.config[key], value)
                    self.fetcher.force_refresh.assert_called_once_with("train")

    def test_ws_canonical_and_compat_reject_invalid_train_crs_before_mutation(self):
        for message in (
            {"action": "update_source_config", "source_id": "train",
             "config": {"station_crs": "BAD!"}},
            {"action": "update_source_config", "source_id": "train",
             "config": {"destination_crs": "BHMM"}},
            {"action": "update_config", "provider_id": "train",
             "config": {"station_crs": "KG"}},
            {"action": "update_config", "provider_id": "train",
             "config": {"destination_crs": "B M"}},
        ):
            with self.subTest(message=message):
                before = self.state.get_all()
                configs = copy.deepcopy(self.provider.config)
                self.fetcher.force_refresh.reset_mock()
                with self.assertRaises(ValueError):
                    server._handle_ws_message(message, self.providers, self.fetcher, Mock())
                self.assertEqual(self.state.get_all(), before)
                self.assertEqual(self.provider.config, configs)
                self.fetcher.force_refresh.assert_not_called()

    def test_ws_canonical_and_compat_accept_valid_lowercase_crs(self):
        for message in (
            {"action": "update_source_config", "source_id": "train",
             "config": {"station_crs": "bhm", "destination_crs": ""}},
            {"action": "update_config", "provider_id": "train",
             "config": {"station_crs": "KGX", "destination_crs": "kgx"}},
        ):
            with self.subTest(message=message):
                self.fetcher.force_refresh.reset_mock()
                server._handle_ws_message(message, self.providers, self.fetcher, Mock())
                cfg = message["config"]
                for key, value in cfg.items():
                    self.assertEqual(self.state.get_source_config("train")[key], value)
                    self.assertEqual(self.provider.config[key], value)
                self.fetcher.force_refresh.assert_called_once_with("train")


class RailDeviceStatusTests(RailConsoleTestBase):
    provider_cls = FakeRailTrainProvider

    def status(self):
        response = self.client.get("/api/device-status")
        self.assertEqual(response.status_code, 200)
        return response, response.get_json()

    def test_takes_fixed_rail_dictionary_and_keeps_sources_shape(self):
        self.provider.diagnostics = {
            "source": "trainiac",
            "fallback": False,
            "error": "",
            "retry_after": 0,
            "api_key": "TOPSECRET123",
            "url": "https://private.example/departures?key=TOPSECRET123",
        }
        response, data = self.status()
        self.assertEqual(data["rail"], {
            "source": "trainiac", "fallback": False, "error": "", "retry_after": 0,
        })
        self.assertEqual(set(data["sources"]["train"]), {"state", "updated"})
        self.assertNotIn("TOPSECRET123", response.get_data(as_text=True))
        self.assertNotIn("private.example", response.get_data(as_text=True))

    def test_reports_fallback_failure_categories_and_retry(self):
        for diagnostics, expected in (
            ({"source": "huxley2", "fallback": True, "error": "NETWORK", "retry_after": 45},
             {"source": "huxley2", "fallback": True, "error": "NETWORK", "retry_after": 45}),
            ({"source": "trainiac", "fallback": False, "error": "HTTP 500", "retry_after": 120},
             {"source": "trainiac", "fallback": False, "error": "HTTP 500", "retry_after": 120}),
            ({"source": "mock", "fallback": False, "error": "TIMEOUT", "retry_after": 0},
             {"source": "mock", "fallback": False, "error": "TIMEOUT", "retry_after": 0}),
            ({"source": "transportapi", "fallback": False, "error": "BAD DATA", "retry_after": 12.9},
             {"source": "transportapi", "fallback": False, "error": "BAD DATA", "retry_after": 12}),
            ({"source": "trainiac", "fallback": False, "error": "CONFIG", "retry_after": 0},
             {"source": "trainiac", "fallback": False, "error": "CONFIG", "retry_after": 0}),
        ):
            with self.subTest(diagnostics=diagnostics):
                self.provider.diagnostics = diagnostics
                _response, data = self.status()
                self.assertEqual(data["rail"], expected)

    def test_sanitizes_unexpected_source_error_and_retry_shapes(self):
        self.provider.diagnostics = {'error': 'TIMEOUT', 'fallback_error': 'HTTP 503?key=TOPSECRET123'}
        response, data = self.status()
        self.assertEqual(data['rail']['fallback_error'], 'ERROR')
        self.assertNotIn('TOPSECRET123', response.get_data(as_text=True))
        for diagnostics, expected in (
            ({"source": "evil", "fallback": "false",
              "error": "HTTP 500 https://private.example?key=TOPSECRET123",
              "retry_after": -5},
             {"source": "", "fallback": False, "error": "ERROR", "retry_after": 0}),
            ({"source": None, "fallback": 1, "error": "TOPSECRET123", "retry_after": True},
             {"source": "", "fallback": False, "error": "ERROR", "retry_after": 0}),
            ({"source": "trainiac", "fallback": False, "error": "HTTP 503", "retry_after": "30"},
             {"source": "trainiac", "fallback": False, "error": "HTTP 503", "retry_after": 0}),
            (None,
             {"source": "", "fallback": False, "error": "", "retry_after": 0}),
        ):
            with self.subTest(diagnostics=diagnostics):
                self.provider.diagnostics = diagnostics
                response, data = self.status()
                self.assertEqual(data["rail"], expected)
                self.assertNotIn("TOPSECRET123", response.get_data(as_text=True))
                self.assertNotIn("private.example", response.get_data(as_text=True))

    def test_omits_rail_when_method_missing_or_raises(self):
        self.providers["train"] = FakeTrainProvider()
        _response, data = self.status()
        self.assertNotIn("rail", data)

        self.providers["train"] = FakeRailTrainProvider(error=RuntimeError("secret detail"))
        response, data = self.status()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("rail", data)
        self.assertNotIn("secret detail", response.get_data(as_text=True))


class RailConfigWriteTests(RailConsoleTestBase):
    def test_refresh_failure_after_config_save_reports_saved(self):
        for url, payload in (
            ("/api/source/train/config", {"station_crs": "bhm"}),
            ("/api/provider/train/config", {"station_crs": "KGX", "destination_crs": ""}),
        ):
            with self.subTest(url=url):
                self.fetcher.force_refresh.return_value = ImmediateFuture(False)
                response = self.client.post(f"{url}?wait=1", json=payload)
                self.assertEqual(response.status_code, 502)
                body = response.get_json()
                self.assertTrue(body.get("saved"))
                self.assertIn("刷新失败", body.get("error", ""))
                for key, value in payload.items():
                    self.assertEqual(self.state.get_source_config("train")[key], value)
                    self.assertEqual(self.provider.config[key], value)

    def test_refresh_timeout_after_config_save_reports_saved(self):
        self.fetcher.force_refresh.return_value = TimedOutFuture()
        response = self.client.post(
            "/api/source/train/config?wait=1", json={"station_crs": "kgx"})
        self.assertEqual(response.status_code, 504)
        body = response.get_json()
        self.assertTrue(body.get("saved"))
        self.assertIn("刷新超时", body.get("error", ""))
        self.assertEqual(self.state.get_source_config("train")["station_crs"], "kgx")
        self.assertEqual(self.provider.config["station_crs"], "kgx")

    def test_refresh_only_failure_is_not_labeled_as_saved_config(self):
        self.fetcher.force_refresh.return_value = ImmediateFuture(False)
        response = self.client.post("/api/source/train/refresh?wait=1")
        self.assertEqual(response.status_code, 502)
        self.assertFalse(response.get_json().get("saved", False))

    def test_rest_and_ws_config_updates_are_serialized(self):
        entered = threading.Event()
        release = threading.Event()
        seen = []

        def hook(provider, new_config):
            if new_config.get("station_crs") == "AAA":
                seen.append(self.state.get_source_config("train")["station_crs"])
                entered.set()
                release.wait(3)

        self.provider.update_hook = hook
        rest_result = {}

        def rest_write():
            rest_result["response"] = self.app.test_client().post(
                "/api/source/train/config", json={"station_crs": "AAA"})

        t1 = threading.Thread(target=rest_write)
        t1.start()
        self.assertTrue(entered.wait(1))
        started = threading.Event()

        def ws_write():
            started.set()
            server._handle_ws_message(
                {"action": "update_source_config", "source_id": "train",
                 "config": {"station_crs": "BBB"}},
                self.providers, self.fetcher, Mock(),
            )

        t2 = threading.Thread(target=ws_write)
        t2.start()
        self.assertTrue(started.wait(1))
        time.sleep(0.1)
        try:
            self.assertEqual(self.state.get_source_config("train")["station_crs"], "AAA")
            self.assertTrue(t2.is_alive(), "second write must wait for the first update")
        finally:
            release.set()
            t1.join(3)
            t2.join(3)
        self.assertEqual(seen, ["AAA"])
        self.assertEqual(rest_result["response"].status_code, 200)
        self.assertEqual(self.state.get_source_config("train")["station_crs"], "BBB")
        self.assertEqual(self.provider.config["station_crs"], "BBB")

    def test_network_wait_does_not_hold_config_lock(self):
        blocking = BlockingFuture()
        lock = threading.Lock()
        futures = [blocking, ImmediateFuture(True)]

        def force_refresh(_sid):
            with lock:
                return futures.pop(0)

        self.fetcher.force_refresh.side_effect = force_refresh
        first = {}

        def first_write():
            first["response"] = self.app.test_client().post(
                "/api/source/train/config?wait=1", json={"station_crs": "AAA"})

        t1 = threading.Thread(target=first_write)
        t1.start()
        self.assertTrue(blocking.called.wait(2))
        second = {}

        def second_write():
            second["response"] = self.app.test_client().post(
                "/api/source/train/config", json={"station_crs": "BBB"})

        t2 = threading.Thread(target=second_write)
        t2.start()
        t2.join(2)
        try:
            self.assertFalse(t2.is_alive(), "waiting for refresh held the config lock")
        finally:
            blocking.release.set()
            t1.join(3)
            t2.join(3)
        self.assertEqual(second["response"].status_code, 200)
        self.assertEqual(self.provider.config["station_crs"], "BBB")
        self.assertEqual(self.state.get_source_config("train")["station_crs"], "BBB")
        self.assertEqual(first["response"].status_code, 502)
        self.assertTrue(first["response"].get_json().get("saved"))


class RailConsoleAssetTests(unittest.TestCase):
    def setUp(self):
        self.js = (ROOT / "piboard/web/static/app.js").read_text(encoding="utf-8")

    def test_trainiac_chinese_notice_and_field_order(self):
        self.assertRegex(self.js, r"trainiac:\s*'Trainiac[^']*非商业")
        self.assertIn("仅限个人非商业使用", self.js)
        self.assertIn("自动回退到 Huxley2", self.js)
        self.assertRegex(self.js, r"train:\s*\[[^\]]*'huxley2_base_url'")
        self.assertNotRegex(self.js, r"'huxley2_base'\s*,")

    def test_rail_health_and_saved_refresh_failure_handling(self):
        self.assertIn("deviceStatus.rail", self.js)
        self.assertIn("railHealth", self.js)
        self.assertIn("retry_after", self.js)
        self.assertRegex(self.js, r"\.saved")
        self.assertIn("配置已保存", self.js)


if __name__ == "__main__":
    unittest.main()
