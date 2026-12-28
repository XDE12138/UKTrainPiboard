"""Station transitions, failure handling, static redraw and bilingual notices."""
import os
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'piboard'))
from hybrid_preview import fixture
from bindings.train_to_uk import TrainToUKBinding
from board.presentation import DisplayProvider, present, source_health
from data.fetcher import DataFetcher
from providers.train_bridge import TrainSourceBridge


class RailScreen(unittest.TestCase):
    def setUp(self):
        self.providers = fixture()
        self.p = TrainSourceBridge({'data_source': 'trainiac', 'station_crs': 'BHM'})
        old = self.providers['train'].get_content().payload
        self.raw = replace(old, source='trainiac')
        self.providers['train'] = self.p
        self.now = self.raw.fetched_at
        self.fetcher = DataFetcher()
        self.addCleanup(self.fetcher.stop)
        self.publish(self.raw)

    def publish(self, raw):
        with patch.object(self.p._source, 'fetch', return_value=raw):
            return self.fetcher._do_fetch(self.p)

    def view(self, delta=0, lang='hybrid', key='train'):
        return present(key, self.providers, lang, self.now + delta)

    def test_live_bus_station_platform_and_unknown(self):
        bus = replace(self.raw.departures[0], is_bus=True, estimated_dep='', platform='BUS')
        self.publish(replace(self.raw, departures=[bus, bus] + self.raw.departures))
        for lang, tag in [('hybrid', '巴士'), ('en', 'BUS')]:
            board = self.view(lang=lang)
            self.assertIn(tag, board.page_label)
            self.assertIn(tag, board.rows[0].left)
            self.assertIn(tag, str(self.view(lang=lang, key='mock').rows))
            self.assertNotIn('PLATFORM BUS', str(board))
            self.assertNotIn('站台 BUS', str(board))
            self.assertNotIn('HUXLEY', str(board).upper())
            self.assertNotIn('ON TIME', board.status_text.upper())
            self.assertNotIn('准点', board.subtitle)
            self.assertIn('00:45', board.rows[1].right)
            self.assertIn('01:00', board.rows[1].right)
            self.assertIn('01:15', board.rows[3].right)

    def test_error_does_not_extend_success_and_expires_at_120(self):
        for offset in (61, 119):
            self.assertFalse(self.publish(replace(self.raw, departures=[], fetched_at=self.now + offset,
                                                  source='', error='HTTP 500')))
            self.assertEqual(self.p.last_success, self.now)
            self.assertEqual(source_health(self.providers, self.now + offset)['train']['state'], 'ERROR')
            self.assertNotIn('London', str(self.view(offset, key='mock')))
            for lang, stale in [('hybrid', '过期'), ('en', 'STALE')]:
                board = self.view(offset, lang)
                self.assertIn('London', board.title)
                self.assertIn(stale, board.header_left)
                self.assertIn('UK', board.status_text)
                for text in ('ON TIME', '准点', 'LIVE', 'HTTP', 'PLATFORM', '站台', '预计'):
                    self.assertNotIn(text, str(board))
                self.assertNotIn('London', str(self.view(120, lang)))
        self.assertTrue(self.publish(replace(self.raw, fetched_at=self.now + 122)))
        self.assertIn('London', self.view(122).title)
        self.assertFalse(self.p.refresh_failed)

    def test_no_cache_failure_no_raw_errors_or_demo(self):
        self.p.update_config({'station_crs': 'KGX'})
        self.assertIsNone(self.p.last_success)
        self.assertFalse(self.publish(replace(self.raw, station_crs='KGX', departures=[], error='HTTP 500')))
        for lang in ('hybrid', 'en'):
            board = self.view(lang=lang)
            self.assertTrue(board.source_error)
            for text in ('HTTP', 'HUXLEY', 'DEMO', 'London', 'BHM'):
                self.assertNotIn(text, str(board))

    def test_station_change_during_request_drops_old_result(self):
        def change_station():
            self.p.update_config({'station_crs': 'KGX'})
            return TrainToUKBinding().transform(self.raw)
        with patch.object(self.p, 'fetch', side_effect=change_station):
            self.assertFalse(self.fetcher._do_fetch(self.p))
        self.assertIsNone(self.p._cached_content)
        self.assertEqual(self.p.rail_diagnostics()['source'], '')
        self.assertEqual(source_health(self.providers, self.now)['train']['state'], 'WAIT')
        self.assertNotIn('London', str(self.view()))

    def test_stale_cache_stamp_and_static_deadline(self):
        from apps.uk_station.app import UKStationApp
        from layouts.single import SingleLayout
        from config import COLORS
        p = DisplayProvider('train', self.providers, 'hybrid')
        self.assertIn('预计', self.view(62).subtitle)
        self.assertIn('过期', self.view(70).header_left)
        app = UKStationApp({'single': SingleLayout(COLORS)}, self.providers, 'single', ['train'],
                           {'animations_enabled': False})
        with patch('time.time', return_value=self.now + 119):
            self.assertIn('London', p.get_content().title)
            app._schedule_next_clock_render(app._active_providers(), 1000)
            self.assertLessEqual(app.next_render_ms(1000), 2001)
        with patch('time.time', return_value=self.now + 120):
            self.assertNotIn('London', str(p.get_content()))

    def test_bridge_select_and_last_source(self):
        self.assertIn('trainiac', self.p.get_config_schema()['data_source']['options'])
        self.assertEqual(self.p.rail_diagnostics()['source'], 'trainiac')
        self.publish(replace(self.raw, source='huxley2'))
        self.assertTrue(self.p.rail_diagnostics()['fallback'])
        self.p.update_config({'destination_crs': 'YRK'})
        self.assertIsNone(self.p._cached_content)
        self.assertFalse(self.p.rail_diagnostics()['fallback'])

    def test_cycle_and_all_layouts_drop_stale_predictions(self):
        import pygame
        from apps.uk_station.app import UKStationApp
        from config import COLORS
        from layouts.single import SingleLayout
        from layouts.dual import DualLayout
        from layouts.carousel import CarouselLayout
        mock = self.providers['mock']
        mock.set_linked_train_provider(self.p)
        mock.update_config({'preset': 'cycle', 'cycle_presets': ['train']})
        mock.fetch()
        self.assertEqual(mock.get_content().provider_id, 'mock:train')
        layouts = {cls.layout_id: cls(COLORS) for cls in (SingleLayout, DualLayout, CarouselLayout)}
        for name, slots in [('single', ['mock']), ('dual', ['train', 'weather']),
                            ('carousel', ['train', 'weather', 'calendar'])]:
            for lang in ('hybrid', 'en'):
                app = UKStationApp(layouts, self.providers, name, slots,
                                   {'language': lang, 'animations_enabled': False})
                surface = pygame.Surface((600, 992))
                for offset in (0, 71, 120):
                    with patch('time.time', return_value=self.now + offset):
                        app.render(surface, 0)
                        board = app._active_providers()[0].get_content()
                        self.assertEqual('London' in board.title, offset < 120)
                        if offset >= 71:
                            self.assertNotIn('01:00', str(board))
                            self.assertNotIn('ON TIME', str(board))

    def test_legacy_failure_preserves_last_snapshot_without_logging_url(self):
        with patch.object(self.p, 'fetch', side_effect=ValueError('https://private.example/key')), \
                self.assertLogs('data.fetcher') as messages:
            self.assertFalse(self.fetcher._do_fetch(self.p))
        self.assertNotIn('private.example', str(messages.output))
        self.assertEqual(self.p.last_success, self.now)
        self.assertIn('过期', self.view(30).header_left)
        self.assertNotIn('London', str(self.view(120)))

    def test_static_render_does_not_miss_change_during_draw(self):
        from apps.uk_station.app import UKStationApp
        from layouts.single import SingleLayout
        from config import COLORS
        app = UKStationApp({'single': SingleLayout(COLORS)}, self.providers, 'single', ['mock'],
                           {'animations_enabled': False})
        with patch('time.time', return_value=self.now + 10) as clock, \
                patch.object(app._current_layout, 'render') as draw:
            draw.side_effect = lambda *_: self.p.update_config({'station_crs': 'KGX'})
            app.render(None, 0)
            self.assertLessEqual(app.next_render_ms(1), 1)
            self.p.update_config({'station_crs': 'BHM'})
            self.publish(self.raw)
            clock.return_value = self.now + 119.99
            draw.side_effect = lambda *_: setattr(clock, 'return_value', self.now + 120.01)
            app.render(None, 0)
            self.assertLessEqual(app.next_render_ms(1), 1)

    def test_empty_live_board_and_legacy_unknown(self):
        self.publish(replace(self.raw, departures=[]))
        for lang, title in [('hybrid', '暂无车次'), ('en', 'NO SERVICES')]:
            self.assertEqual(self.view(lang=lang).title, title)
            self.assertNotIn('London', str(self.view(lang=lang, key='mock')))
        self.p.update_config({'data_source': 'transportapi'})
        ds = [{'destination_name': 'York', 'aimed_departure_time': '00:40'},
              {'destination_name': 'Leeds', 'aimed_departure_time': '00:55', 'status': 'CANCELLED'}]
        with patch('requests.get') as get, patch('time.time', return_value=1797208500):
            get.return_value.json.return_value = {'departures': {'all': ds}}
            self.assertTrue(self.fetcher._do_fetch(self.p))
        view = present('train', self.providers, 'en', 1797208500)
        self.assertNotIn('ON TIME', str(view).upper())
        self.assertIn('UNKNOWN', view.status_text)
        self.assertIn('CANCELLED', view.rows[0].right)
        self.assertIn('TRANSPORTAPI', view.footer)

    def test_old_forecast_not_next_even_with_fresh_board(self):
        # A real 13:07 BHM response still predicted a 13:06 bus as on time.
        minute = int(self.now // 60) * 60
        first = replace(self.raw.departures[0], destination='Walsall', is_bus=True,
                        estimated_dep='On time', forecast_at=minute)
        second = replace(self.raw.departures[1], estimated_dep='01:55', forecast_at=minute + 300)
        self.publish(replace(self.raw, departures=[first, second]))
        for lang in ('en', 'hybrid'):
            for page in ('mock', 'train'):
                board = DisplayProvider(page, self.providers, lang)
                with patch('time.time', return_value=minute + 59):
                    self.assertIn('Walsall', str(board.get_content()))
                with patch('time.time', return_value=minute + 60):
                    view = board.get_content()
                    self.assertNotIn('Walsall', str(view))
                    self.assertIn('Manchester', str(view))
                    self.assertIn('01:55', str(view))
        self.p.refresh_failed = True
        self.assertNotIn('Walsall', str(self.view(71)))
        self.assertIn('Manchester', self.view(71).title)

    def test_legacy_past_prediction_not_offered(self):
        self.p.update_config({'data_source': 'transportapi'})
        ds = [{'destination_name': 'York', 'aimed_departure_time': '00:40', 'expected_departure_time': '00:45'},
              {'destination_name': 'Leeds', 'aimed_departure_time': '05:55'},
              {'destination_name': 'Hull', 'aimed_departure_time': '07:50', 'expected_departure_time': '08:55'}]
        with patch('requests.get') as get, patch('time.time', return_value=1797237300):
            get.return_value.json.return_value = {'departures': {'all': ds}}
            self.assertTrue(self.fetcher._do_fetch(self.p))
            self.assertEqual(present('train', self.providers, 'en', 1797237300).title, 'Hull')
