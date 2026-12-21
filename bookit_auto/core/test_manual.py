import unittest, tempfile, re, json, io
from datetime import datetime, date, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode
import haos, seat_resolver, manual_test, report_web, app, engine

class ManualAndDiscovery(unittest.TestCase):
    now=datetime(2026,12,8,17,tzinfo=haos.TZ)
    def page(self,body,seat=12345):return SimpleNamespace(url='https://bookit.lib.uliege.be/seat/'+str(seat),text=body)
    def form(self,**kw):return {k:[v] for k,v in {**dict(seat='https://bookit.lib.uliege.be/seat/12345',date='2026-12-09',start='10:00',end='10:30',action='real',confirm='RESERVER',csrf='token'),**kw}.items()}
    def test_numeric_fields(self):
        ids,_=seat_resolver.detect(self.page('<script>var options={seatId:12345,eid:99,gid:22,lid:3}</script>'),12345)
        self.assertEqual(ids,{'seat_id':12345,'eid':99,'gid':22,'lid':3})
    def test_attributes(self):
        ids,_=seat_resolver.detect(self.page('<div data-seat-id="12345" data-equipment-id="99" data-group-id="22" data-location-id="3"></div>'),12345)
        self.assertEqual(ids['eid'],99)
    def test_no_guessing_or_wrong_seat(self):
        for page in [self.page('<script>var a={seatId:12346,eid:99,gid:22,lid:3}</script>'),self.page('<script>var a={eid:99,gid:22,lid:3}</script>'),self.page('',12346)]:
            self.assertIsNone(seat_resolver.detect(page,12345)[0])
    def test_ambiguity(self):
        ids,meta=seat_resolver.detect(self.page('<script>var a={seatId:12345,eid:99,gid:22,lid:3};var b={seatId:12345,eid:98,gid:22,lid:3};</script>'),12345)
        self.assertIsNone(ids);self.assertEqual(meta['candidate_count'],2)
    def test_confirmation_and_validation(self):
        self.assertTrue(manual_test.parse(self.form(),self.now)['live'])
        self.assertFalse(manual_test.parse(self.form(action='diagnostic',confirm=''),self.now)['live'])
        for fields in [dict(confirm=''),dict(date='2026-12-13'),dict(date='2026-12-07'),dict(date='2026-12-08',start='16:00'),dict(seat='https://evil.invalid/seat/3'),dict(end='09:00'),dict(action='other')]:
            with self.assertRaises(ValueError):manual_test.parse(self.form(**fields),self.now)
        form=self.form();form['confirm'].append('RESERVER')
        with self.assertRaises(ValueError):manual_test.parse(form,self.now)
    def test_manual_configuration_isolated(self):
        cfg=haos.options(dict(mode='schedule',username='u',password='p',saturday=True));m=manual_test.configuration(cfg,manual_test.parse(self.form(),self.now))
        self.assertEqual(haos.target_for(self.now,m),date(2026,12,9));self.assertEqual(haos.interval_for(date(2026,12,9),m),(time(10),time(10,30)))
        self.assertEqual(cfg['ids']['seat_id'],159820);self.assertEqual(haos.target_for(self.now,cfg),date(2026,12,12));self.assertEqual(cfg['days'],{6})
    def test_manual_new_intent_not_blocked_by_history(self):
        cfg=manual_test.configuration(haos.options({'username':'u','password':'p'}),manual_test.parse(self.form(),self.now));events=[]
        with tempfile.TemporaryDirectory() as d,patch.object(haos.diag,'MemoryClient') as client,patch.object(haos,'prepare_login',return_value=(None,None)),patch.object(haos,'is_signed_in',return_value=False):
            root=Path(d);(root/'bookings').mkdir();(root/'bookings'/'2026-12-09.json').write_text('{}');haos.perform(cfg,root,events,self.now,True)
            client.assert_called_once();self.assertEqual((root/'bookings'/'2026-12-09.json').read_text(),'{}')
    def test_dashboard_form_and_csrf(self):
        with tempfile.TemporaryDirectory() as d:
            cfg=haos.options({'username':'u','password':'p'});status=haos.public_status(cfg,Path(d));html=report_web.dashboard(Path(d),status,'test-token').decode()
            self.assertIn('Test manuel immédiat',html);self.assertIn('value="test-token"',html);self.assertNotIn('password',html)
            self.assertNotIn('action="manual"',report_web.dashboard(Path(d),{**status,'busy':True},'test-token').decode())
    def test_post_rejects_bad_token_and_redirects(self):
        with tempfile.TemporaryDirectory() as d,patch.object(report_web.secrets,'token_urlsafe',return_value='known-token'):
            submit=MagicMock(return_value='started');cls=report_web.handler(Path(d),lambda:{},submit)
            def post(token,ip='172.30.32.2'):
                h=object.__new__(cls);h.client_address=(ip,1);h.path='/manual';body=urlencode({'csrf':token}).encode();h.headers={'Content-Type':'application/x-www-form-urlencoded','Content-Length':str(len(body))};h.rfile=io.BytesIO(body);h.connection=MagicMock();h.reply=MagicMock();h.send_response=MagicMock();h.send_header=MagicMock();h.end_headers=MagicMock();h.do_POST();return h
            post('wrong');post('é');post('known-token','127.0.0.1');submit.assert_not_called()
            h=post('known-token');submit.assert_called_once();h.send_response.assert_called_once_with(303);h.send_header.assert_any_call('Location','./?notice=started')
