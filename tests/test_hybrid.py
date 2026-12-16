"""Offline acceptance of the production language, cache and health paths."""
import unittest
from dataclasses import replace
from unittest.mock import patch

from hybrid_preview import NOW, fixture
from bindings.train_to_uk import TrainToUKBinding
from board.presentation import present
from data.fetcher import DataFetcher
from providers.calendar_bridge import CalendarSourceBridge
from state import AppState
from web import server


class HybridTest(unittest.TestCase):
    def setUp(self):
        self.providers = fixture()
        self.now = NOW.timestamp()

    def view(self, key="mock", language="hybrid"):
        return present(key, self.providers, language, self.now)

    def test_clock_and_case(self):
        self.assertEqual(self.view().subtitle, "项目进度讨论")
        self.assertEqual(self.view().rows[0].right, "25分钟后")
        self.assertIn("10:00  Design review", [r.left for r in self.view("calendar").rows])
        self.assertEqual(self.view(language="en").rows[0].right, "IN 25 MIN")
        self.assertEqual(self.view("weather").subtitle, "局部多云")
        self.assertEqual(self.view("weather", "en").subtitle, "PARTLY CLOUDY")
        self.assertEqual(self.view("weather").rows[1].right, "-6°C / 5°C")

    def test_section_headers_replace_blank_spacer_rows(self):
        for key, headers in [('mock', ['WEATHER', 'SCHEDULE', 'RAIL']),
                             ('calendar', ['今天', '明天']), ('weather', ['FORECAST'])]:
            rows = self.view(key).rows
            self.assertEqual([row.left for row in rows if row.section], headers)
            self.assertTrue(all(row.left or row.right for row in rows))

    def test_next_day_and_ongoing(self):
        calendar = self.providers["calendar"].get_content()
        calendar.expires_at = self.now + 86400
        self.now = NOW.replace(hour=9, minute=15).timestamp()
        self.assertEqual(self.view().rows[0].right, "进行中")
        self.now = NOW.replace(hour=21).timestamp()
        self.assertEqual(self.view("calendar").page_label, "明天 10:00")
        self.assertEqual(self.view().subtitle, "Design review")
        self.assertNotIn("健身", str(self.view("calendar").rows))

    def test_demo_cannot_become_live_by_changing_config(self):
        p = CalendarSourceBridge()
        p._cached_content = p.fetch()
        self.providers["calendar"] = p
        p.update_config({"ical_url": "fixture"})
        self.assertTrue(self.view("calendar").header_left.startswith("DEMO"))
        self.assertEqual(self.view().subtitle, "")
        self.assertIn("日历", self.view().footer)

    def test_stale_excluded_and_failed_refresh_preserves_cache(self):
        self.now += 601
        self.assertIn("过期", self.view("weather").status_text)
        self.assertFalse(self.view("calendar").rows)
        self.assertNotIn("项目进度讨论", str(self.view()))
        self.assertNotIn("London", str(self.view("train")))
        p = self.providers["weather"]
        original = p.get_content()
        fetcher = DataFetcher()
        self.addCleanup(fetcher.stop)
        with patch.object(p, "fetch", side_effect=ValueError("fixture")):
            self.assertFalse(fetcher._do_fetch(p))
        self.assertIs(original, p.get_content())
        self.assertIn("更新失败", self.view("weather").status_text)

    def test_rail_status_and_recovery(self):
        p = self.providers["train"]
        success = p.get_content()
        self.assertIn("预计 01:00", self.view("train").subtitle)
        self.assertIn("已取消", self.view("train").rows[1].right)
        failure = TrainToUKBinding().transform(replace(success.payload, departures=[], error="HTTP 500"))
        fetcher = DataFetcher()
        self.addCleanup(fetcher.stop)
        with patch.object(p, "fetch", side_effect=[failure, success]):
            self.assertFalse(fetcher._do_fetch(p))
            self.assertIn("铁路更新失败", self.view().status_text.replace(" ", ""))
            self.assertNotEqual(self.view(language="en").status_color, "green")
            self.assertTrue(fetcher._do_fetch(p))
            self.assertEqual(self.view().status_color, "green")

    def test_optional_rail_does_not_hide_independent_status(self):
        self.providers["train"].refresh_failed = True
        view = present("mock", self.providers, "hybrid", self.now, overview_rail=False)
        self.assertNotIn("铁路", view.status_text)
        self.assertIn("更新失败", self.view("train").status_text)

    def test_empty_and_manual_content(self):
        self.assertEqual(self.view("custom").subtitle, "暂无内容")
        custom = self.providers["custom"]
        custom.update_config({"title": "个人看板", "rows": ["Mixed 中文"]})
        custom.fetch()
        self.assertEqual(self.view("custom").rows[0].left, "Mixed 中文")

    def test_console_contract(self):
        state = object.__new__(AppState)
        state._init()
        with patch.object(server, "app_state", state), patch.object(server, "_read_throttled", return_value=None):
            client = server.create_app(self.providers, None).test_client()
            self.assertIn('id="language"', client.get("/").get_data(as_text=True))
            url = "/api/app/uk_station/settings"
            self.assertEqual(client.post(url, json={"language": "unknown"}).status_code, 400)
            for language in ("en", "hybrid"):
                self.assertEqual(client.post(url, json={"language": language}).status_code, 200)
                self.assertEqual(state.get_app_settings("uk_station")["language"], language)
            data = client.get("/api/device-status").get_json()["sources"]
            self.assertEqual(set(data), {"weather", "train", "calendar"})
            self.assertTrue(all(set(v) == {"state", "updated"} for v in data.values()))
            self.assertNotIn("fixture", str(data))

    def test_render_all_layouts(self):
        import pygame
        from apps.uk_station.app import UKStationApp
        from config import COLORS
        from layouts.single import SingleLayout
        from layouts.dual import DualLayout
        from layouts.carousel import CarouselLayout
        pygame.init()
        self.addCleanup(pygame.quit)
        pygame.display.set_mode((1, 1))
        layouts = {c.layout_id: c(COLORS) for c in (SingleLayout, DualLayout, CarouselLayout)}
        app = UKStationApp(layouts, self.providers, "single", ["mock"], {})
        with patch("time.time", return_value=self.now):
            for mode, slots in [("single", ["mock"]), ("dual", ["calendar", "train"]),
                                ("carousel", ["weather", "mock", "calendar"])]:
                for language in ("en", "hybrid"):
                    app.on_state_changed(mode, slots, {"language": language, "animations_enabled": False})
                    for size in [(600, 1024), (1024, 600)]:
                        app.render(pygame.Surface(size), 0)
                    self.assertIsNotNone(app.next_render_ms(0))
                    content = app._active_providers()[0].get_content()
                    self.assertEqual(content.provider_id, "mock:overview" if mode == "single" else slots[0])
