import json, os
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, MagicMock
import ha_location, checkin, haos, report_web

class LocationTests(TestCase):
    entity='device_tracker.phone'
    now=datetime(2026,12,10,9,tzinfo=checkin.TZ)
    def payload(self,**attrs):
        return {'entity_id':self.entity,'state':'not_home','last_updated':self.now.isoformat(),'attributes':{'latitude':ha_location.CHU[0]+0.0001,'longitude':ha_location.CHU[1],'gps_accuracy':10,'source_type':'gps',**attrs}}
    def test_valid(self):
        status,p=ha_location.assess(self.payload(),self.entity,self.now)
        self.assertEqual(status,'location_ready');self.assertNotEqual(p.latitude,ha_location.CHU[0])
    def test_invalid(self):
        for attrs,reason in [({'source_type':'router'},'location_not_gps'),({'gps_accuracy':90},'location_inaccurate'),({'gps_accuracy':0},'location_invalid'),({'latitude':0},'location_outside'),({'longitude':float('nan')},'location_invalid'),({'latitude':True},'location_invalid')]:
            with self.subTest(attrs=attrs):self.assertEqual(ha_location.assess(self.payload(**attrs),self.entity,self.now),(reason,None))
    def test_stale(self):
        for dt in (-121,1):
            p=self.payload();p['last_updated']=(self.now+timedelta(seconds=dt)).isoformat()
            self.assertEqual(ha_location.assess(p,self.entity,self.now),('location_stale',None))
    def test_unavailable(self):
        p=self.payload();p['state']='unavailable';self.assertEqual(ha_location.assess(p,self.entity,self.now),('location_unavailable',None))
    def test_api_proxy(self):
        with patch.dict(os.environ,{'SUPERVISOR_TOKEN':'test'}),patch('ha_location.requests.Session') as factory:
            s=factory.return_value.__enter__.return_value;s.get.return_value.status_code=200;s.get.return_value.json.return_value=self.payload()
            self.assertEqual(ha_location.read(self.entity,self.now)[0],'location_ready')
            self.assertEqual(s.get.call_args.args[0],ha_location.API+self.entity);self.assertFalse(s.get.call_args.kwargs['allow_redirects']);self.assertFalse(s.trust_env)
            s.reset_mock();self.assertEqual(ha_location.read('device_tracker.x/../secret',self.now)[0],'location_not_configured');s.get.assert_not_called()
    def test_config(self):
        self.assertFalse(haos.options({})['auto_checkin']);self.assertEqual(haos.options({'location_entity':self.entity})['location_entity'],self.entity)
        with self.assertRaises(ValueError):haos.options({'auto_checkin':True})
    def test_http_roundtrip(self):
        # Real socket on loopback; no external endpoint and no booking data.
        self.assertEqual(checkin.test_http(),'checkin_http_ok')
    def test_due_and_guard(self):
        with TemporaryDirectory() as d:
            root=Path(d);(root/'bookings').mkdir();(root/'checkin_codes').mkdir();row={'date':'2026-12-10','start':'09:00','end':'18:00','seat_id':159820,'lid':878,'state':'confirmed'}
            (root/'bookings'/ '2026-12-10.json').write_text(json.dumps(row));(root/'checkin_codes'/'2026-12-10.txt').write_text('FAKE')
            status,p=ha_location.assess(self.payload(),self.entity,self.now)
            with patch('checkin.ha_location.read',return_value=('location_stale',None)),patch('checkin.requests.Session') as factory:
                self.assertEqual(checkin.run_due(root,self.entity,self.now),'location_stale');factory.assert_not_called()
            with patch('checkin.ha_location.read',return_value=(status,p)),patch('checkin.datetime') as dt,patch('checkin.requests.Session') as factory:
                dt.combine.side_effect=datetime.combine;dt.now.return_value=self.now
                s=factory.return_value.__enter__.return_value;s.post.return_value.status_code=200;s.post.return_value.json.return_value={'isCheckIn':True,'html':'<form id="s-lc-checkout-form"></form>','time':'test'}
                self.assertEqual(checkin.run_due(root,self.entity,self.now),'confirmed');self.assertEqual(checkin.run_due(root,self.entity,self.now),'no_due_checkin');s.post.assert_called_once();self.assertEqual(s.post.call_args.kwargs['data']['latitude'],str(p.latitude));self.assertEqual(checkin.stored_state(root,row),'confirmed');self.assertNotIn('FAKE',checkin.state_file(root,row).read_text());self.assertNotIn('latitude',checkin.state_file(root,row).read_text())
    def test_unknown_lid_blocks(self):
        with TemporaryDirectory() as d:
            root=Path(d);(root/'bookings').mkdir();(root/'checkin_codes').mkdir();row={'date':'2026-12-10','start':'09:00','end':'18:00','seat_id':171974,'state':'confirmed'}
            (root/'bookings'/'2026-12-10.json').write_text(json.dumps(row));(root/'checkin_codes'/'2026-12-10.txt').write_text('FAKE')
            with patch('checkin.ha_location.read') as read:self.assertEqual(checkin.run_due(root,self.entity,self.now),'no_due_checkin');read.assert_not_called()
    def test_dashboard(self):
        with TemporaryDirectory() as d:
            html=report_web.dashboard(Path(d),{'location_entity':self.entity,'location_status':'location_ready'},'test').decode();self.assertIn('Tester le POST HTTP local',html);self.assertIn('Vérifier la localisation HA',html);self.assertIn('Faire le check-in réel',html)
