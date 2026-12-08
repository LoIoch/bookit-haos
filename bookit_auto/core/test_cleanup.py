import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
import app, haos, engine, reservation, report_web, seat_resolver, telemetry
from myunicast.http import Client

class CleanupTest(unittest.TestCase):
    now=datetime(2026,12,8,17,tzinfo=haos.TZ)
    def test_old_options_preserved_except_technical_ids(self):
        raw=dict(username='u',password='p',mode='schedule',seat_url='https://bookit.lib.uliege.be/seat/171974',equipment_id=999,group_id=999,location_id=999,monday=True,saturday=True,start='11:00',end='22:00',saturday_start='09:30',saturday_end='17:30',booking_days_ahead=4,trigger='21:00',consent_reviewed=True,log_retention=123)
        cfg=haos.options(raw)
        self.assertEqual(cfg,haos.options({k:v for k,v in raw.items() if k not in ('equipment_id','group_id','location_id')}))
        self.assertEqual(cfg['ids'],{'seat_id':171974});self.assertEqual(cfg['days'],{1,6});self.assertEqual(cfg['retention'],123)
    def exercise_discovery(self,seat,body):
        cfg=haos.options(dict(username='u',password='p',seat_url=str(seat)));events=[]
        with tempfile.TemporaryDirectory() as d,patch.object(haos.diag,'MemoryClient'),patch.object(haos.diag,'attach_trace'),patch.object(haos,'prepare_login',return_value=(MagicMock(),None)),patch.object(haos,'is_signed_in',return_value=True),patch.object(haos,'parse_courses',return_value=[{}]),patch.object(haos.diag,'BookitDryRun') as transport,patch.object(haos,'choose_interval',return_value=None) as grid,patch.object(haos.Cache,'save',return_value=0),patch.object(haos.reservation,'submit_once') as submit:
            transport.return_value.call.return_value=SimpleNamespace(url=app.BASE+'/seat/'+str(seat),text=body)
            haos.perform(cfg,Path(d),events,self.now,False);submit.assert_not_called()
            return events,grid.call_count
    def test_unrecognized_other_seat_stops_before_grid(self):
        events,n=self.exercise_discovery(171974,'<html></html>');self.assertEqual(n,0)
        self.assertTrue(any(x.get('result')=='seat_metadata_unresolved' for x in events))
    def test_verified_other_library_uses_page_ids(self):
        events,n=self.exercise_discovery(171974,'<script>var a={seatId:171974,eid:10238,gid:2844,lid:966}</script>')
        self.assertEqual(n,1);self.assertEqual(next(x for x in events if x.get('test')=='seat_discovery')['ids'],dict(seat_id=171974,eid=10238,gid=2844,lid=966))
    def test_only_known_default_can_fallback(self):
        events,n=self.exercise_discovery(159820,'<html></html>');self.assertEqual(n,1)
        self.assertEqual(next(x for x in events if x.get('test')=='seat_discovery')['source'],'known_default')
    def test_ambiguous_default_is_not_fallback(self):
        events,n=self.exercise_discovery(159820,'<script>var a={seatId:159820,eid:10407,gid:2839,lid:878};var b={seatId:159820,eid:10405,gid:2839,lid:878}</script>');self.assertEqual(n,0)
        self.assertTrue(any(x.get('result')=='seat_metadata_ambiguous' for x in events))
    def test_bookit_sso_relay_and_no_ldap(self):
        c=MagicMock();page=SimpleNamespace(url='https://idp-fed.uliege.be/simplesaml/test',text='<form method="post" action="https://eu.libauth.com/relay"><input type="hidden" name="SAMLResponse" value="test-only"></form>')
        final=SimpleNamespace(url=app.BASE+'/spaces/auth',text='<form action="/ajax/equipment/checkout"></form>')
        c.call.return_value=final;self.assertIs(app.auth(c,page),final);c.call.assert_called_once()
        c.reset_mock();page.text='<form method="post"><input name="password" type="password"></form>'
        with self.assertRaises(app.ProtocolError) as e:app.auth(c,page)
        self.assertEqual(e.exception.code,'sso_not_reused');c.call.assert_not_called()
    def test_in_memory_only(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'not-created';client=Client(path,load=False);client.save();client.session.close();self.assertFalse(path.exists())
    def test_checkout_single_post_guard(self):
        app.configure_seat(dict(seat_id=159820,eid=10407,gid=2839,lid=878));session=MagicMock();session.request.return_value.status_code=200;session.request.return_value.json.return_value='<div class="s-lc-eq-success-title">OK</div>'
        day=self.now.date();start=self.now.replace(tzinfo=None);end=start.replace(hour=18);data=[('returnUrl','/seat/159820'),('logoutUrl','logout'),('session','1')]
        with tempfile.TemporaryDirectory() as d:
            events=[];reservation.submit_once(session,day,start,end,data,events,ask=lambda _: 'RESERVER',directory=Path(d));reservation.submit_once(session,day,start,end,data,events,ask=lambda _: 'RESERVER',directory=Path(d));session.request.assert_called_once()
            self.assertTrue(any(e.get('result')=='confirmed' for e in events));self.assertEqual(events[-1]['result'],'duplicate_guard')
    def test_report_type_and_secret_filter(self):
        r={'mode':'schedule','complete':True,'events':[{'test':'manual_test','real':True},{'test':'booking_result','result':'confirmed'}]}
        self.assertEqual(report_web.summarize(r)['execution'],'Test réel')
        self.assertEqual(report_web.summarize({'mode':'schedule','events':[]})['execution'],'Planifié')
        d=telemetry.filter_event({'kind':'grid_parameters','source':'secret'});self.assertEqual(d['source'],'validated_defaults');self.assertNotIn('secret',json.dumps(d))
