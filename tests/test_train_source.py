"""No live calls. Exercise the same source instance over several refreshes."""
import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'piboard'))
from sources.train import TrainSource, HUXLEY2_BASE


NOW = 1798459200


def response(data=None, status=200, retry=None):
    r = requests.Response()
    r.status_code = status
    if retry:
        r.headers['Retry-After'] = retry
    r.json = lambda: data
    return r


def trainiac():
    station = {'resolution': {'type': 'station', 'crs': 'BHM', 'name': 'Birmingham'}}
    return {'type': 'ok', 'generated_at': dt.datetime.fromtimestamp(NOW, dt.timezone.utc).isoformat(),
            'request': {'station': station, 'calling_at': None, 'network': 'gb'},
            'data': [], 'live_data': {'type': 'arriving'}}


def huxley():
    return {'crs': 'BHM', 'locationName': 'Birmingham', 'trainServices': None,
            'generatedAt': dt.datetime.fromtimestamp(NOW, dt.timezone.utc).isoformat(),
            'busServices': [{'std': '12:20', 'etd': 'On time', 'platform': 'BUS',
                             'destination': [{'locationName': 'Airport'}]}]}


class RailRequests(unittest.TestCase):
    def setUp(self):
        self.source = TrainSource({'station_crs': 'bhm', 'data_source': 'trainiac'})
        for key, target in [('get', 'requests.get'), ('unix', 'time.time'), ('clock', 'time.monotonic')]:
            p = patch(target)
            setattr(self, key, p.start())
            self.addCleanup(p.stop)
        self.unix.return_value = NOW
        self.clock.return_value = 500

    def test_empty_board_is_success_not_fallback(self):
        self.get.return_value = response(trainiac())
        board = self.source.fetch()
        self.assertEqual((board.source, board.error, board.departures), ('trainiac', '', []))
        self.assertEqual(self.get.call_count, 1)
        self.assertEqual(self.get.call_args.args[0], 'https://api.traini.ac/v1/departures/BHM')

    def test_station_filter_and_backup_bus(self):
        self.source.config['destination_crs'] = 'bhI'
        self.get.side_effect = [response(status=500), response(huxley())]
        board = self.source.fetch()
        self.assertEqual(self.get.call_args_list[0].kwargs['params']['calling_at'], 'BHI')
        self.assertEqual(self.get.call_args.args[0], HUXLEY2_BASE + '/departures/BHM/to/BHI/10')
        self.assertEqual(board.source, 'huxley2')
        self.assertTrue(board.departures[0].is_bus)
        self.assertEqual(board.departures[0].platform, '')
        self.assertEqual(board.departures[0].forecast_at, NOW + 20 * 60)

    def test_backup_after_midnight_and_past_minute(self):
        day = dt.datetime(2026, 12, 28, 23, 59, 30, tzinfo=dt.timezone.utc)
        self.unix.return_value = day.timestamp()
        bus = huxley()['busServices'][0]
        data = dict(huxley(), generatedAt=day.isoformat(), busServices=[
            dict(bus, std='00:02'), dict(bus, std='23:58'), dict(bus, std='23:59', etd='00:03')])
        self.get.side_effect = [response(status=500), response(data)]
        deps = self.source.fetch().departures
        self.assertEqual([d.forecast_at - day.timestamp() for d in deps], [-90, 210, 150])

    def test_repeated_failures_respect_long_backoff(self):
        self.get.return_value = response(status=500)
        for count, seconds in enumerate([60, 120, 300, 900, 900], 1):
            self.assertEqual(self.source.fetch().error, 'HTTP 500')
            self.assertEqual(self.source.retry_after(), seconds)
            self.clock.return_value += seconds - 1
            self.assertEqual(self.source.fetch().error, 'HTTP 500')
            self.assertEqual(self.get.call_count, count * 2)
            self.clock.return_value += 1

    def test_endpoint_backoff_and_reset(self):
        self.get.side_effect = [response(status=500), requests.Timeout(),
                                response(status=500), response(huxley()), response(huxley()),
                                response(trainiac()), response(status=500), response(status=500)]
        for seconds, calls, expected in [(0, 2, ''), (5, 2, ''), (60, 4, 'huxley2'),
                                         (120, 5, 'huxley2'), (180, 6, 'trainiac'), (240, 8, '')]:
            self.clock.return_value = 500 + seconds
            board = self.source.fetch()
            self.assertEqual((self.get.call_count, board.source), (calls, expected))
            self.assertEqual(bool(board.error), not expected)
        self.assertEqual(self.source.retry_after(), 60)

    def test_429_and_redacted_logs(self):
        self.source.config['huxley2_base_url'] = 'https://example.invalid/private-token'
        self.get.side_effect = [response(status=429, retry='240'), response(status=503), response(huxley())]
        with self.assertLogs('sources.train') as logs:
            self.assertEqual(self.source.fetch().error, 'HTTP 429')
        self.assertNotIn('private-token', str(logs.output))
        self.assertNotIn('BHM', str(logs.output))
        self.clock.return_value += 61
        self.assertEqual(self.source.fetch().source, 'huxley2')
        self.assertEqual(self.source.retry_after(), 179)

    def test_invalid_or_stale_never_counts_as_live(self):
        for bad in [{}, {'crs': 'BHM'}, dict(huxley(), crs='KGX'),
                    {k: v for k, v in huxley().items() if k not in ('busServices', 'trainServices')},
                    dict(huxley(), generatedAt='2001-01-01T00:00:00Z'),
                    dict(huxley(), trainServices=[{}]), dict(huxley(), trainServices='bad')]:
            self.get.side_effect = [response({}), response(bad)]
            source = TrainSource(self.source.config)
            self.assertEqual(source.fetch().error, 'BAD DATA')

    def test_backup_then_both_fail_keep_correct_attribution(self):
        from providers.train_bridge import TrainSourceBridge
        p = TrainSourceBridge(self.source.config)
        self.get.side_effect = [response(status=500, retry='240'), response(huxley()), response(status=503)]
        self.assertTrue(p.refresh())
        self.clock.return_value += 60
        self.assertFalse(p.refresh())
        info = p.rail_diagnostics()
        self.assertEqual(info['source'], 'huxley2')
        self.assertTrue(info['fallback'])
        self.assertEqual(info['error'], 'HTTP 500')
        self.assertEqual(info['fallback_error'], 'HTTP 503')

    def test_legacy_is_opt_in_and_no_azure(self):
        self.source.config['data_source'] = 'huxley2'
        self.get.return_value = response(status=500)
        self.assertEqual(self.source.fetch().error, 'HTTP 500')
        self.assertEqual(self.get.call_count, 1)
        self.assertTrue(self.get.call_args.args[0].startswith(HUXLEY2_BASE))

    def test_invalid_crs_no_request(self):
        self.source.config['station_crs'] = '../other'
        self.assertEqual(self.source.fetch().error, 'CONFIG')
        self.get.assert_not_called()
