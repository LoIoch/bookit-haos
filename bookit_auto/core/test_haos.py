import unittest, tempfile, json
from datetime import datetime
from pathlib import Path
from unittest.mock import patch, MagicMock
from requests.cookies import RequestsCookieJar, create_cookie
import haos, app, engine

class HAOSTest(unittest.TestCase):
    def cfg(self,**kw):
        return haos.options(dict(username='test-user',password='test-secret',mode='schedule',start='17:30',end='22:00',**kw))
    def test_idle_defaults(self):self.assertEqual(haos.options({})['mode'],'idle')
    def test_no_schedule_without_hours(self):
        with self.assertRaises(ValueError):haos.options({'mode':'schedule','username':'u','password':'p'})
    def test_invalid_times(self):
        for s in ('8:00','25:00','09:61','22:00:00'):
            with self.assertRaises(ValueError):haos.hm(s)
    def test_target_and_due(self):
        c=self.cfg(days_ahead=3,weekdays=[5]); now=datetime(2026,12,8,21,0,20,tzinfo=haos.TZ)
        self.assertEqual(haos.target_for(now,c).isoformat(),'2026-12-11');self.assertTrue(haos.due(now,c));self.assertFalse(haos.due(now.replace(minute=1),c));self.assertFalse(haos.due(now.replace(day=9),c))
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
        with tempfile.TemporaryDirectory() as d,patch.object(haos.diag,'MemoryClient') as client,patch.object(haos.diag,'attach_trace'),patch.object(haos,'prepare_login',return_value=(MagicMock(),None)),patch.object(haos,'is_signed_in',return_value=True),patch.object(haos,'parse_courses',return_value=[{}]),patch.object(haos.diag,'BookitDryRun'),patch.object(haos.engine,'post_json'),patch.object(haos.engine,'available',return_value={start:(end,'dummy')}),patch.object(haos.engine,'prepare'),patch.object(haos.engine,'auth_start'),patch.object(haos.app,'auth'),patch.object(haos.engine,'checkout_data',return_value=[('returnUrl','/seat/159820'),('logoutUrl','logout'),('session','1')]),patch.object(haos.Cache,'save',return_value=0),patch.object(haos.reservation,'submit_once') as submit:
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
if __name__=='__main__':unittest.main()
