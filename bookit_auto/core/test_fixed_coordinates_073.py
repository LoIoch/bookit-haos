import unittest
from datetime import datetime, timezone
from unittest.mock import patch
import ha_location, checkin, haos, report_web
from pathlib import Path
from tempfile import TemporaryDirectory
import json


class FixedCoordinatesTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        lat, lon = ha_location.CHU
        self.cfg = dict(location_mode='fixed', fixed_latitude=lat, fixed_longitude=lon)

    def test_fixed_never_reads_tracker(self):
        with patch.object(ha_location, 'read', side_effect=AssertionError('tracker accessed')):
            status, point = ha_location.read_source(self.cfg, self.now)
        self.assertEqual(status, 'location_fixed_ready')
        self.assertEqual((point.latitude, point.longitude), ha_location.CHU)
        self.assertFalse(hasattr(point, 'observed'))

    def test_bad_values(self):
        for value in (float('nan'), float('inf'), True, '50', 91):
            with self.subTest(value=value):
                self.assertEqual(ha_location.read_source(dict(self.cfg, fixed_latitude=value), self.now), ('location_invalid', None))

    def test_outside(self):
        self.assertEqual(ha_location.read_source(dict(self.cfg, fixed_latitude=0, fixed_longitude=0), self.now), ('location_outside', None))

    def test_gps_compatibility(self):
        with patch.object(ha_location, 'read', return_value=('location_stale', None)) as read:
            self.assertEqual(ha_location.read_source('device_tracker.test', self.now), ('location_stale', None))
            read.assert_called_once_with('device_tracker.test', self.now)

    def test_config_without_tracker(self):
        config = haos.options(dict(self.cfg, auto_checkin=True))
        self.assertEqual(config['location_entity'], '')
        self.assertEqual(config['location_mode'], 'fixed')
        with self.assertRaises(ValueError):
            haos.options(dict(self.cfg, auto_checkin=True, fixed_latitude=0))

    def test_fixed_checkin_with_mocked_http(self):
        now = datetime(2026, 12, 10, 9, tzinfo=checkin.TZ)
        with TemporaryDirectory() as d:
            root = Path(d)
            (root/'bookings').mkdir()
            (root/'checkin_codes').mkdir()
            row = dict(date='2026-12-10', start='09:00', end='18:00', seat_id=159820, lid=878, state='confirmed')
            (root/'bookings'/'2026-12-10.json').write_text(json.dumps(row))
            (root/'checkin_codes'/'2026-12-10.txt').write_text('FAKE')
            with patch('ha_location.read', side_effect=AssertionError('tracker accessed')), patch('checkin.datetime') as clock, patch('checkin.requests.Session') as factory:
                clock.combine.side_effect = datetime.combine
                clock.now.return_value = now
                session = factory.return_value.__enter__.return_value
                session.post.return_value.status_code = 200
                session.post.return_value.json.return_value = {'isCheckIn': True, 'html': '<form id="s-lc-checkout-form"></form>', 'time': 'test'}
                self.assertEqual(checkin.run_due(root, self.cfg, now), 'confirmed')
                self.assertEqual(checkin.run_due(root, self.cfg, now), 'no_due_checkin')
                session.post.assert_called_once()
                data = session.post.call_args.kwargs['data']
                self.assertEqual(data['latitude'], str(self.cfg['fixed_latitude']))
                self.assertEqual(data['longitude'], str(self.cfg['fixed_longitude']))

    def test_fixed_dashboard(self):
        with TemporaryDirectory() as d:
            html = report_web.dashboard(Path(d), dict(self.cfg, location_status='location_fixed_ready'), 'test').decode()
            self.assertIn('Vérifier les coordonnées fixes', html)
            self.assertIn('présence non mesurée', html)
            self.assertIn('Non requis', html)
