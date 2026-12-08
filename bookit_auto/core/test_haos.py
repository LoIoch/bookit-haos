import unittest, tempfile, json
from datetime import datetime
from pathlib import Path
from unittest.mock import patch, MagicMock
from requests.cookies import RequestsCookieJar, create_cookie
import haos, app, engine

class HAOSTest(unittest.TestCase):
    def cfg(self,**kw):
        return haos.options({**dict(username='test-user',password='test-secret',mode='schedule',booking_days_ahead=3,start='17:30',end='22:00',weekdays=list(range(1,8))),**kw})
    def test_idle_defaults(self):
        self.assertEqual(haos.options({})['mode'],'idle')
        self.assertEqual(haos.options({})['offset'],4)
    def test_no_schedule_without_hours(self):
        with self.assertRaises(ValueError):haos.options({'mode':'schedule','username':'u','password':'p'})
    def test_invalid_times(self):
        for s in ('8:00','25:00','09:61','22:00:00'):
            with self.assertRaises(ValueError):haos.hm(s)
    def test_target_and_due(self):
        c=self.cfg(booking_days_ahead=3,weekdays=[5]); now=datetime(2026,12,8,21,0,20,tzinfo=haos.TZ)
        self.assertEqual(haos.target_for(now,c).isoformat(),'2026-12-11');self.assertTrue(haos.due(now,c));self.assertFalse(haos.due(now.replace(minute=1),c));self.assertFalse(haos.due(now.replace(day=9),c))
    def test_j_plus_four_default_and_weekend(self):
        c=haos.options({'mode':'schedule','username':'u','password':'p','saturday':True,'sunday':True,'days_ahead':3})
        self.assertEqual(c['offset'],4)
        self.assertEqual(c['days'],{6,7})
        for day,target in [(8,'2026-12-12'),(9,'2026-12-13')]:
            now=datetime(2026,12,day,21,0,tzinfo=haos.TZ)
            self.assertEqual(haos.target_for(now,c).isoformat(),target)
            self.assertTrue(haos.due(now,c))
            self.assertFalse(haos.due(now.replace(hour=20),c))
        self.assertFalse(haos.due(datetime(2026,12,10,21,tzinfo=haos.TZ),c))
        self.assertEqual(self.cfg(booking_days_ahead=4)['offset'],4)
        self.assertEqual(self.cfg(booking_days_ahead=3)['offset'],3)
        with self.assertRaises(ValueError):self.cfg(booking_days_ahead=5)
    def test_dst(self):
        for d,offset in [(datetime(2026,1,1,21,tzinfo=haos.TZ),3600),(datetime(2026,7,1,21,tzinfo=haos.TZ),7200)]:
            self.assertEqual(d.utcoffset().total_seconds(),offset);self.assertTrue(haos.due(d,self.cfg()))
    def test_claim_once(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'attempts'/'test';self.assertTrue(haos.claim(p));self.assertFalse(haos.claim(p))
    def test_cookie_cache(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);cfg=self.cfg();jar=RequestsCookieJar()
            jar.set_cookie(create_cookie('test','dummy-secret-cookie',domain='idp.uliege.be',secure=True));jar.set_cookie(create_cookie('cart','not-stored',domain='bookit.lib.uliege.be',secure=True))
            cache=haos.Cache(root,cfg);self.assertEqual(cache.save(jar),1);self.assertNotIn(b'dummy-secret-cookie',cache.path.read_bytes());self.assertEqual(cache.path.stat().st_mode&0o777,0o600)
            restored=RequestsCookieJar();self.assertEqual(cache.load(restored),1);self.assertEqual(restored.get('test'),'dummy-secret-cookie');self.assertIsNone(restored.get('cart'))
            self.assertEqual(haos.Cache(root,{**cfg,'password':'different'}).load(RequestsCookieJar()),0)
    def test_consent_not_automatic(self):
        c=MagicMock();page=MagicMock();soup=MagicMock();soup.get_text.return_value='LibAuth';button={'name':'yes','value':'yes'}
        with patch.object(haos.consent_page,'classify',return_value=(soup,('yes','https://idp-fed.uliege.be/simplesaml/module.php/consent/consent.php',[('StateId','test')],button,[]))),patch.object(haos.consent_page,'metadata',return_value={}):
            with self.assertRaises(app.ProtocolError):haos.known_consent(c,page,self.cfg(),[])
            c.call.assert_not_called()
            soup.get_text.return_value='Unknown application';
            with self.assertRaises(app.ProtocolError):haos.known_consent(c,page,self.cfg(consent_reviewed=True),[])
            c.call.assert_not_called()
            soup.get_text.return_value='LibAuth';haos.known_consent(c,page,self.cfg(consent_reviewed=True),[]);c.call.assert_called_once()
    def fake_run(self,live):
        from datetime import date
        day=date(2026,12,11);start=datetime(2026,12,11,17,30);end=datetime(2026,12,11,22)
        cfg=self.cfg();events=[]
        with tempfile.TemporaryDirectory() as d,patch.object(haos.diag,'MemoryClient') as client,patch.object(haos.diag,'attach_trace'),patch.object(haos,'prepare_login',return_value=(MagicMock(),None)),patch.object(haos,'is_signed_in',return_value=True),patch.object(haos,'parse_courses',return_value=[{}]),patch.object(haos.diag,'BookitDryRun'),patch.object(haos.engine,'post_json'),patch.object(haos.engine,'available',return_value={start:(end,'dummy')}),patch.object(haos.engine,'grid_diagnostics',return_value=[]),patch.object(haos.engine,'prepare'),patch.object(haos.engine,'auth_start'),patch.object(haos.app,'auth'),patch.object(haos.engine,'checkout_data',return_value=[('returnUrl','/seat/159820'),('logoutUrl','logout'),('session','1')]),patch.object(haos.Cache,'save',return_value=0),patch.object(haos.reservation,'submit_once') as submit:
            haos.perform(cfg,Path(d),events,datetime(2026,12,8,21,tzinfo=haos.TZ),live)
            self.assertTrue(any(x.get('test')=='bookit_checkout_ready' for x in events))
            if live:submit.assert_called_once()
            else:submit.assert_not_called()
    def test_dry_run_never_submits(self):self.fake_run(False)
    def test_live_submits_once(self):self.fake_run(True)
    def test_existing_guard_before_login(self):
        with tempfile.TemporaryDirectory() as d,patch.object(haos.diag,'MemoryClient') as c:
            p=Path(d)/'bookings';p.mkdir();(p/'2026-12-11.json').write_text('{}');events=[]
            haos.perform(self.cfg(),Path(d),events,datetime(2026,12,8,21,tzinfo=haos.TZ),True)
            c.assert_not_called();self.assertEqual(events[0]['result'],'duplicate_guard')
    def test_day_switches_and_weekend_profiles(self):
        from datetime import date
        cfg=self.cfg(friday=True,saturday=True,sunday=False,saturday_start='10:00',saturday_end='17:00')
        self.assertEqual(cfg['days'],{5,6})
        self.assertEqual(tuple(t.isoformat(timespec='minutes') for t in haos.interval_for(date(2026,12,12),cfg)),('10:00','17:00'))
        self.assertEqual(tuple(t.isoformat(timespec='minutes') for t in haos.interval_for(date(2026,12,13),cfg)),('09:00','18:00'))
        self.assertTrue(haos.due(datetime(2026,12,9,21,tzinfo=haos.TZ),cfg))
        self.assertFalse(haos.due(datetime(2026,12,10,21,tzinfo=haos.TZ),cfg))
    def test_weekend_only_no_week_hours(self):
        cfg=haos.options({'mode':'schedule','username':'u','password':'p','saturday':True,'sunday':True})
        self.assertEqual(cfg['days'],{6,7})
        self.assertEqual(cfg['profiles']['week'],(None,None))
    def test_no_days_selected(self):
        with self.assertRaises(ValueError):self.cfg(monday=False)
    def test_seat_options(self):
        for seat in ('https://evil.invalid/seat/123','http://bookit.lib.uliege.be/seat/123','https://bookit.lib.uliege.be/seat/123?x=y','0'):
            with self.assertRaises(ValueError):self.cfg(seat_url=seat)
        cfg=self.cfg(seat_url='https://bookit.lib.uliege.be/seat/12345',equipment_id=99,group_id=22,location_id=3)
        original=dict(app.IDS)
        try:
            app.configure_seat(cfg['ids'])
            self.assertEqual(app.SEAT,'https://bookit.lib.uliege.be/seat/12345')
            self.assertEqual(app.IDS,{'eid':99,'gid':22,'lid':3,'seat_id':12345})
            self.assertEqual(engine.grid_fields(app,datetime(2026,12,9).date())['seatId'],12345)
        finally:app.configure_seat(original)
    def test_persistent_history(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);now=datetime(2026,12,8,21,tzinfo=haos.TZ)
            events=haos.PersistentEvents(root,now,False,10);events.append({'test':'safe','result':'ok'})
            saved=json.loads(events.path.read_text());self.assertFalse(saved['complete']);self.assertEqual(saved['events'][0]['test'],'safe')
            events.finish();self.assertTrue(json.loads((root/'last-report.json').read_text())['complete'])
            self.assertEqual(events.path.stat().st_mode&0o777,0o600)
    def test_report_name_guard(self):
        import report_web
        self.assertTrue(report_web.valid_report_name('20261208T210000-abcdef12.json'))
        for name in ('../options.json','session.enc','last-report.json','/data/options.json','20261208T210000-abcdef12.json/..'):
            self.assertFalse(report_web.valid_report_name(name))
if __name__=='__main__':unittest.main()
