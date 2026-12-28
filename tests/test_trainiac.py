"""Offline tests for the pure Trainiac v1 departure parser.

Run: python3 -m unittest discover -s tests -p test_trainiac.py
"""
import copy
from datetime import datetime, timezone
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'piboard'))

from sources.trainiac import parse_departures


class TrainiacParseTests(unittest.TestCase):
    NOW = datetime(2026, 11, 29, 18, 32, 45, tzinfo=timezone.utc).timestamp()
    GENERATED = '2026-11-29T18:32:32+00:00'

    def departure(self, **overrides):
        value = {
            'train': {
                'id': '791W60MP29',
                'uid': 'G38988',
                'headcode': '1W60',
                'operator': {'code': 'AW', 'name': 'Transport for Wales'},
            },
            'service_class': 'passenger',
            'origin': {'type': 'station', 'crs': 'SWA', 'name': 'Swansea'},
            'destination': {'type': 'station', 'crs': 'MAN', 'name': 'Manchester Piccadilly'},
            'via': [],
            'station': {'type': 'station', 'crs': 'CRE', 'name': 'Crewe'},
            'departs': {
                'scheduled': '2026-11-29T18:30:00+00:00',
                'estimate': {
                    'type': 'forecast',
                    'at': '2026-11-29T18:44:00+00:00',
                    'source': 'darwin',
                },
                'delay_minutes': 14,
            },
            'platform': {'type': 'known', 'number': '6', 'source': 'forecast'},
            'calling_points': [
                {
                    'station': {'type': 'station', 'crs': 'WML', 'name': 'Wilmslow'},
                    'time': {
                        'scheduled': '2026-11-29T18:48:00+00:00',
                        'estimate': {
                            'type': 'forecast',
                            'at': '2026-11-29T19:01:00+00:00',
                            'source': 'darwin',
                        },
                        'delay_minutes': 13,
                    },
                    'platform': {'type': 'known', 'number': '3', 'source': 'forecast'},
                },
            ],
            'destination_arrival': '2026-11-29T19:14:00+00:00',
            'coaches': 5,
            'formation_changes': [],
            'formed_from': None,
            'delay_reason': 'This train has been delayed by train crew being delayed',
            'advertised': True,
        }
        value.update(overrides)
        return value

    def payload(self, data=None, **overrides):
        value = {
            'type': 'ok',
            'request': {
                'station': {
                    'query': 'CRE',
                    'resolution': {'type': 'station', 'crs': 'CRE', 'name': 'Crewe'},
                },
                'calling_at': {
                    'query': 'MAN',
                    'resolution': {'type': 'station', 'crs': 'MAN', 'name': 'Manchester Piccadilly'},
                },
                'from_time': None,
                'to_time': None,
                'limit': 15,
                'network': 'gb',
            },
            'data': [self.departure()] if data is None else data,
            'generated_at': self.GENERATED,
            'live_data': {'type': 'arriving'},
        }
        value.update(overrides)
        return value

    def parse(self, payload, crs='CRE', dest='MAN', now=None):
        return parse_departures(
            payload, crs, dest, self.NOW if now is None else now
        )

    # ------------------------------------------------------------------
    # Valid parsing and normalisation
    # ------------------------------------------------------------------

    def test_parses_passenger_departure_and_metadata(self):
        board = self.parse(self.payload())

        self.assertEqual(board.station_name, 'Crewe')
        self.assertEqual(board.station_crs, 'CRE')
        self.assertEqual(board.mode, 'departures')
        self.assertEqual(board.source, 'trainiac')
        self.assertEqual(board.error, '')
        self.assertEqual(board.messages, [])
        self.assertEqual(
            board.fetched_at,
            datetime.fromisoformat(self.GENERATED).timestamp(),
        )

        self.assertEqual(len(board.departures), 1)
        dep = board.departures[0]
        self.assertEqual(dep.destination, 'Manchester Piccadilly')
        self.assertEqual(dep.scheduled_dep, '18:30')
        self.assertEqual(dep.estimated_dep, '18:44')
        self.assertEqual(dep.forecast_at, datetime(2026, 11, 29, 18, 44, tzinfo=timezone.utc).timestamp())
        self.assertEqual(dep.platform, '6')
        self.assertEqual(dep.operator, 'Transport for Wales')
        self.assertEqual(dep.calling_at, [('Wilmslow', '18:48')])
        self.assertFalse(dep.is_cancelled)
        self.assertFalse(dep.is_bus)

    def test_crs_and_destination_are_normalised_for_matching(self):
        board = self.parse(self.payload(), crs='cre', dest='man')
        self.assertEqual(board.station_crs, 'CRE')
        self.assertEqual(board.departures[0].destination, 'Manchester Piccadilly')

    def test_empty_data_list_is_a_valid_empty_board(self):
        board = self.parse(self.payload(data=[]))
        self.assertEqual(board.departures, [])
        self.assertEqual(board.source, 'trainiac')

    def test_on_time_when_estimate_matches_scheduled_instant(self):
        dep = self.departure()
        dep['departs'] = {
            'scheduled': '2026-07-01T12:30:00+01:00',
            'estimate': {
                'type': 'forecast',
                'at': '2026-07-01T11:30:00+00:00',
                'source': 'live_report',
            },
            'delay_minutes': 0,
        }
        now = datetime(2026, 7, 1, 11, 30, 5, tzinfo=timezone.utc).timestamp()
        board = self.parse(
            self.payload(
                data=[dep],
                generated_at='2026-07-01T11:30:00+00:00',
            ),
            now=now,
        )
        self.assertEqual(board.departures[0].scheduled_dep, '12:30')
        self.assertEqual(board.departures[0].estimated_dep, 'On time')

    def test_delayed_no_estimate_and_unknown_are_distinct(self):
        delayed = self.departure()
        delayed['departs']['estimate'] = {'type': 'delayed_no_estimate'}
        unknown = self.departure()
        unknown['departs']['estimate'] = {'type': 'no_information'}
        board = self.parse(self.payload(data=[delayed, unknown]))

        self.assertEqual(board.departures[0].estimated_dep, 'Delayed')
        self.assertFalse(board.departures[0].is_cancelled)
        self.assertEqual(board.departures[1].estimated_dep, '')
        self.assertFalse(board.departures[1].is_cancelled)

    def test_cancelled_departure_is_kept(self):
        cancelled = self.departure()
        cancelled['departs']['estimate'] = {'type': 'cancelled'}
        board = self.parse(self.payload(data=[cancelled]))

        self.assertEqual(len(board.departures), 1)
        dep = board.departures[0]
        self.assertTrue(dep.is_cancelled)
        self.assertEqual(dep.estimated_dep, 'Cancelled')
        self.assertEqual(dep.scheduled_dep, '18:30')

    def test_early_forecast_shows_estimate_time(self):
        early = self.departure()
        early['departs'] = {
            'scheduled': '2026-11-29T18:30:00+00:00',
            'estimate': {
                'type': 'forecast',
                'at': '2026-11-29T18:28:00+00:00',
                'source': 'darwin',
            },
            'delay_minutes': -2,
        }
        board = self.parse(self.payload(data=[early]))
        self.assertEqual(board.departures[0].estimated_dep, '18:28')

    # ------------------------------------------------------------------
    # Filtering and platform handling
    # ------------------------------------------------------------------

    def test_only_passenger_and_bus_are_shown(self):
        passenger = self.departure()
        bus = self.departure(service_class='bus')
        freight = self.departure(service_class='freight')
        empty_stock = self.departure(service_class='empty_stock')
        board = self.parse(
            self.payload(data=[passenger, bus, freight, empty_stock])
        )

        self.assertEqual(len(board.departures), 2)
        self.assertFalse(board.departures[0].is_bus)
        self.assertTrue(board.departures[1].is_bus)

    def test_bus_number_is_not_a_platform(self):
        bus = self.departure(
            service_class='bus',
            platform={'type': 'known', 'number': 'BUS', 'source': 'forecast'},
        )
        board = self.parse(self.payload(data=[bus]))
        self.assertEqual(len(board.departures), 1)
        self.assertTrue(board.departures[0].is_bus)
        self.assertEqual(board.departures[0].platform, '')

    def test_advertised_false_and_actual_departures_are_hidden(self):
        hidden = self.departure(advertised=False)
        departed = self.departure()
        departed['departs']['estimate'] = {
            'type': 'actual',
            'at': '2026-11-29T18:29:00+00:00',
        }
        shown = self.departure()
        board = self.parse(self.payload(data=[hidden, departed, shown]))

        self.assertEqual(len(board.departures), 1)
        self.assertEqual(board.departures[0].estimated_dep, '18:44')

    def test_withheld_and_unknown_platforms_stay_hidden(self):
        withheld = self.departure(
            platform={'type': 'withheld', 'number': '9'},
        )
        unknown = self.departure(
            platform={'type': 'unknown', 'number': '8'},
        )
        board = self.parse(self.payload(data=[withheld, unknown]))

        self.assertEqual(board.departures[0].platform, '')
        self.assertEqual(board.departures[1].platform, '')

    def test_withheld_platform_is_not_restored_from_calling_points(self):
        dep = self.departure(platform={'type': 'withheld'})
        dep['calling_points'][0]['platform'] = {
            'type': 'known',
            'number': '6',
            'source': 'forecast',
        }
        board = self.parse(self.payload(data=[dep]))
        self.assertEqual(board.departures[0].platform, '')

    # ------------------------------------------------------------------
    # Europe/London time handling, DST and midnight
    # ------------------------------------------------------------------

    def test_winter_time_uses_europe_london(self):
        dep = self.departure()
        dep['departs'] = {
            'scheduled': '2026-01-15T23:30:00+00:00',
            'estimate': {
                'type': 'forecast',
                'at': '2026-01-16T00:15:00+00:00',
                'source': 'darwin',
            },
            'delay_minutes': 45,
        }
        dep['calling_points'][0]['time']['scheduled'] = '2026-01-16T00:05:00+00:00'
        now = datetime(2026, 1, 15, 23, 31, tzinfo=timezone.utc).timestamp()
        board = self.parse(
            self.payload(
                data=[dep],
                generated_at='2026-01-15T23:30:30+00:00',
            ),
            now=now,
        )
        self.assertEqual(board.departures[0].scheduled_dep, '23:30')
        self.assertEqual(board.departures[0].estimated_dep, '00:15')
        self.assertEqual(board.departures[0].calling_at, [('Wilmslow', '00:05')])

    def test_summer_time_and_cross_day(self):
        dep = self.departure()
        dep['departs'] = {
            'scheduled': '2026-07-01T23:30:00+00:00',
            'estimate': {
                'type': 'forecast',
                'at': '2026-07-02T00:10:00+00:00',
                'source': 'darwin',
            },
            'delay_minutes': 40,
        }
        dep['calling_points'][0]['time']['scheduled'] = '2026-07-02T00:20:00+00:00'
        now = datetime(2026, 7, 1, 23, 31, tzinfo=timezone.utc).timestamp()
        board = self.parse(
            self.payload(
                data=[dep],
                generated_at='2026-07-01T23:30:30+00:00',
            ),
            now=now,
        )
        # UTC+1 in July: 23:30Z is 00:30 BST on the next UK day.
        self.assertEqual(board.departures[0].scheduled_dep, '00:30')
        self.assertEqual(board.departures[0].estimated_dep, '01:10')
        self.assertEqual(board.departures[0].calling_at, [('Wilmslow', '01:20')])

    def test_uk_dst_spring_forward_and_autumn_back(self):
        cases = [
            (
                '2026-03-29T00:30:00+00:00',
                '2026-03-29T01:30:00+00:00',
                '2026-03-29T00:30',
                '2026-03-29T02:30',
            ),
            (
                '2026-10-25T00:30:00+00:00',
                '2026-10-25T02:00:00+00:00',
                '2026-10-25T01:30',
                '2026-10-25T02:00',
            ),
        ]
        for scheduled, estimate, expected_scheduled, expected_estimate in cases:
            with self.subTest(scheduled=scheduled):
                dep = self.departure()
                dep['departs'] = {
                    'scheduled': scheduled,
                    'estimate': {
                        'type': 'forecast',
                        'at': estimate,
                        'source': 'darwin',
                    },
                    'delay_minutes': 60,
                }
                stamp = datetime.fromisoformat(scheduled)
                now = stamp.timestamp() + 5
                board = self.parse(
                    self.payload(
                        data=[dep],
                        generated_at=scheduled,
                    ),
                    now=now,
                )
                self.assertEqual(
                    board.departures[0].scheduled_dep,
                    expected_scheduled[-5:],
                )
                self.assertEqual(
                    board.departures[0].estimated_dep,
                    expected_estimate[-5:],
                )

    def test_autumn_repeated_wall_clock_is_compared_by_instant(self):
        dep = self.departure()
        dep['departs'] = {
            'scheduled': '2026-10-25T00:30:00+00:00',  # 01:30 BST
            'estimate': {
                'type': 'forecast',
                'at': '2026-10-25T01:30:00+00:00',  # 01:30 GMT, an hour later
                'source': 'darwin',
            },
            'delay_minutes': 60,
        }
        stamp = datetime.fromisoformat(dep['departs']['scheduled'])
        board = self.parse(
            self.payload(
                data=[dep],
                generated_at=dep['departs']['scheduled'],
            ),
            now=stamp.timestamp() + 5,
        )
        self.assertEqual(board.departures[0].scheduled_dep, '01:30')
        self.assertEqual(board.departures[0].estimated_dep, '01:30')

    def test_iso_offset_is_converted_to_uk_local_time(self):
        dep = self.departure()
        dep['departs'] = {
            'scheduled': '2026-07-01T13:30:00+02:00',
            'estimate': {
                'type': 'forecast',
                'at': '2026-07-01T13:30:00+02:00',
                'source': 'darwin',
            },
            'delay_minutes': 0,
        }
        now = datetime(2026, 7, 1, 11, 30, 5, tzinfo=timezone.utc).timestamp()
        board = self.parse(
            self.payload(
                data=[dep],
                generated_at='2026-07-01T11:30:00+00:00',
            ),
            now=now,
        )
        self.assertEqual(board.departures[0].scheduled_dep, '12:30')
        self.assertEqual(board.departures[0].estimated_dep, 'On time')

    # ------------------------------------------------------------------
    # Freshness and live data protocol checks
    # ------------------------------------------------------------------

    def test_fetched_at_is_capped_at_now_for_future_generated_at(self):
        generated = self.NOW + 30
        generated_iso = datetime.fromtimestamp(
            generated, timezone.utc
        ).isoformat()
        board = self.parse(
            self.payload(generated_at=generated_iso),
            now=self.NOW,
        )
        self.assertEqual(board.fetched_at, self.NOW)

    def test_generated_at_age_boundary(self):
        fresh = self.parse(
            self.payload(generated_at='2026-11-29T18:31:46+00:00'),
            now=self.NOW,
        )
        self.assertEqual(
            fresh.fetched_at,
            datetime.fromisoformat('2026-11-29T18:31:46+00:00').timestamp(),
        )

        with self.assertRaises(ValueError):
            self.parse(
                self.payload(generated_at='2026-11-29T18:31:45+00:00'),
                now=self.NOW,
            )

    def test_generated_at_future_boundary(self):
        at_limit = datetime.fromtimestamp(
            self.NOW + 60, timezone.utc
        ).isoformat()
        board = self.parse(self.payload(generated_at=at_limit), now=self.NOW)
        self.assertEqual(board.fetched_at, self.NOW)

        over_limit = datetime.fromtimestamp(
            self.NOW + 61, timezone.utc
        ).isoformat()
        with self.assertRaises(ValueError):
            self.parse(self.payload(generated_at=over_limit), now=self.NOW)

    def test_live_data_must_be_arriving(self):
        for live_data in (
            {'type': 'impaired', 'feeds': []},
            {'type': 'unknown'},
            {},
            None,
            {'type': 'arriving '},
        ):
            with self.subTest(live_data=live_data):
                with self.assertRaises(ValueError):
                    self.parse(self.payload(live_data=live_data))

    def test_generated_at_requires_aware_timestamp(self):
        for generated_at in (
            '2026-11-29T18:32:32',
            'not a time',
            None,
            123,
        ):
            with self.subTest(generated_at=generated_at):
                with self.assertRaises(ValueError):
                    self.parse(self.payload(generated_at=generated_at))

    # ------------------------------------------------------------------
    # Request/station/destination/protocol validation
    # ------------------------------------------------------------------

    def test_payload_must_be_ok_object(self):
        for payload in (
            [],
            None,
            'ok',
            self.payload(type='error'),
            self.payload(type='OK'),
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    self.parse(payload)

    def test_request_station_resolution_must_match_requested_crs(self):
        wrong_crs = copy.deepcopy(self.payload())
        wrong_crs['request']['station']['resolution']['crs'] = 'BHM'
        with self.assertRaises(ValueError):
            self.parse(wrong_crs)

        group = copy.deepcopy(self.payload())
        group['request']['station']['resolution'] = {
            'type': 'group',
            'name': 'London Terminals',
            'stations': [{'crs': 'KGX', 'name': 'London Kings Cross'}],
        }
        with self.assertRaises(ValueError):
            self.parse(group)

        missing_name = copy.deepcopy(self.payload())
        missing_name['request']['station']['resolution']['name'] = ''
        with self.assertRaises(ValueError):
            self.parse(missing_name)

    def test_calling_at_destination_filter_is_validated(self):
        wrong_dest = copy.deepcopy(self.payload())
        wrong_dest['request']['calling_at']['resolution']['crs'] = 'BHM'
        with self.assertRaises(ValueError):
            self.parse(wrong_dest)

        missing_dest = copy.deepcopy(self.payload())
        missing_dest['request']['calling_at'] = None
        with self.assertRaises(ValueError):
            self.parse(missing_dest)

        no_dest_payload = copy.deepcopy(self.payload())
        no_dest_payload['request']['calling_at'] = None
        board = self.parse(no_dest_payload, dest='')
        self.assertEqual(board.station_crs, 'CRE')

        unexpected_filter = copy.deepcopy(self.payload())
        with self.assertRaises(ValueError):
            self.parse(unexpected_filter, dest='')

    def test_missing_request_or_resolution_is_rejected(self):
        no_request = copy.deepcopy(self.payload())
        del no_request['request']
        with self.assertRaises(ValueError):
            self.parse(no_request)

        no_resolution = copy.deepcopy(self.payload())
        del no_resolution['request']['station']['resolution']
        with self.assertRaises(ValueError):
            self.parse(no_resolution)

    def test_data_must_be_a_list_not_disguised_as_empty(self):
        for data in (None, {}, 'trains', 0):
            with self.subTest(data=data):
                payload = self.payload()
                payload['data'] = data
                with self.assertRaises(ValueError):
                    self.parse(payload)

        missing = self.payload()
        del missing['data']
        with self.assertRaises(ValueError):
            self.parse(missing)

    def test_data_item_must_be_an_object_with_valid_structure(self):
        for item in (
            None,
            'departure',
            [],
            {},
            self.departure(advertised='yes'),
            self.departure(advertised=None),
            self.departure(service_class=None),
            self.departure(station=None),
            self.departure(destination=None),
            self.departure(train=None),
        ):
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    self.parse(self.payload(data=[item]))

    def test_departure_station_must_be_requested_station(self):
        wrong = self.departure()
        wrong['station'] = {'type': 'station', 'crs': 'BHM', 'name': 'Birmingham New Street'}
        with self.assertRaises(ValueError):
            self.parse(self.payload(data=[wrong]))

        location = self.departure()
        location['station'] = {'type': 'location', 'name': 'Crewe junction'}
        with self.assertRaises(ValueError):
            self.parse(self.payload(data=[location]))

        missing_crs = self.departure()
        missing_crs['station'] = {'type': 'station', 'name': 'Crewe'}
        with self.assertRaises(ValueError):
            self.parse(self.payload(data=[missing_crs]))

    def test_departs_and_estimate_structure_is_validated(self):
        bad_cases = [
            {},
            {'scheduled': '2026-11-29T18:30:00+00:00'},
            {
                'scheduled': '2026-11-29T18:30:00+00:00',
                'estimate': {'type': 'surprise'},
            },
            {
                'scheduled': '2026-11-29T18:30:00+00:00',
                'estimate': {'type': 'forecast'},
            },
            {
                'scheduled': '2026-11-29T18:30:00+00:00',
                'estimate': {'type': 'forecast', 'at': '2026-11-29T18:44:00'},
            },
            {
                'scheduled': '2026-11-29T18:30:00',
                'estimate': {'type': 'no_information'},
            },
            {
                'scheduled': '2026-11-29T18:30:00+00:00',
                'estimate': None,
            },
        ]
        for departs in bad_cases:
            with self.subTest(departs=departs):
                dep = self.departure(departs=departs)
                with self.assertRaises(ValueError):
                    self.parse(self.payload(data=[dep]))

    def test_platform_structure_is_validated(self):
        for platform in (
            None,
            {},
            {'type': 'mystery'},
            {'type': 'known'},
            {'type': 'known', 'number': ''},
            {'type': 'known', 'number': None},
        ):
            with self.subTest(platform=platform):
                dep = self.departure(platform=platform)
                with self.assertRaises(ValueError):
                    self.parse(self.payload(data=[dep]))

    def test_calling_points_structure_is_validated(self):
        for calling_points in (
            None,
            {},
            'Wilmslow',
            [None],
            [{'station': None, 'time': None}],
            [{
                'station': {'type': 'station', 'crs': 'WML', 'name': 'Wilmslow'},
                'time': {'scheduled': 'bad'},
            }],
        ):
            with self.subTest(calling_points=calling_points):
                dep = self.departure(calling_points=calling_points)
                with self.assertRaises(ValueError):
                    self.parse(self.payload(data=[dep]))

    def test_destination_must_be_a_named_place(self):
        for destination in (
            None,
            {},
            {'type': 'station', 'crs': 'MAN'},
            {'type': 'station', 'crs': 'MAN', 'name': ''},
            {'type': 'other', 'crs': 'MAN', 'name': 'Manchester'},
        ):
            with self.subTest(destination=destination):
                dep = self.departure(destination=destination)
                with self.assertRaises(ValueError):
                    self.parse(self.payload(data=[dep]))

    def test_operator_must_be_present(self):
        dep = self.departure()
        del dep['train']['operator']['name']
        with self.assertRaises(ValueError):
            self.parse(self.payload(data=[dep]))

    def test_cancelled_departure_still_validates_structure(self):
        dep = self.departure()
        dep['departs']['estimate'] = {'type': 'cancelled'}
        dep['platform'] = {'type': 'garbage'}
        with self.assertRaises(ValueError):
            self.parse(self.payload(data=[dep]))


if __name__ == '__main__':
    unittest.main()
