import json
import tempfile
import unittest
from datetime import datetime,timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
import app, haos, engine, reservation, report_web, seat_resolver, telemetry
from university_auth import Client

class CleanupTest(unittest.TestCase):
    now=datetime(2026,12,8,17,tzinfo=haos.TZ)
    def test_old_options_preserved_except_technical_ids(self):
        raw=dict(username='u',password='p',mode='schedule',seat_url='https://bookit.lib.uliege.be/seat/171974',equipment_id=999,group_id=999,location_id=999,monday=True,saturday=True,start='11:00',end='22:00',saturday_start='09:30',saturday_end='17:30',booking_days_ahead=4,trigger='21:00',consent_reviewed=True,log_retention=123)
        cfg=haos.options(raw)
        self.assertEqual(cfg,haos.options({k:v for k,v in raw.items() if k not in ('equipment_id','group_id','location_id')}))
        self.assertEqual(cfg['ids'],{'seat_id':171974});self.assertEqual(cfg['days'],{1,6});self.assertEqual(cfg['retention'],123)
    def exercise_discovery(self,seat,body):
        cfg=haos.options(dict(username='u',password='p',seat_url=str(seat)));events=[]
        with tempfile.TemporaryDirectory() as d,patch.object(haos.diag,'MemoryClient'),patch.object(haos.diag,'attach_trace'),patch.object(haos,'prepare_login',return_value=(MagicMock(),None)),patch.object(haos,'is_signed_in',return_value=True),patch.object(haos.diag,'BookitDryRun') as transport,patch.object(haos,'choose_interval',return_value=None) as grid,patch.object(haos.Cache,'save',return_value=0),patch.object(haos.reservation,'submit_once') as submit:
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
    def test_checkout_independent_intents_each_submit_once(self):
        app.configure_seat(dict(seat_id=159820,eid=10407,gid=2839,lid=878));session=MagicMock();session.request.return_value.status_code=200;session.request.return_value.json.return_value='<div class="s-lc-eq-success-title">OK</div>'
        day=self.now.date();start=self.now.replace(tzinfo=None);end=start.replace(hour=18);data=[('returnUrl','/seat/159820'),('logoutUrl','logout'),('session','1')]
        with tempfile.TemporaryDirectory() as d:
            events=[];reservation.submit_once(session,day,start,end,data,events,ask=lambda _: 'RESERVER',directory=Path(d));reservation.submit_once(session,day,start,end,data,events,ask=lambda _: 'RESERVER',directory=Path(d));self.assertEqual(session.request.call_count,2)
            self.assertTrue(any(e.get('result')=='confirmed' for e in events));self.assertEqual(events[-1]['result'],'confirmed');self.assertEqual(len(list(Path(d).glob('*.json'))),2)
    def test_report_type_and_secret_filter(self):
        r={'mode':'schedule','complete':True,'events':[{'test':'manual_test','real':True},{'test':'booking_result','result':'confirmed'}]}
        self.assertEqual(report_web.summarize(r)['execution'],'Test réel')
        self.assertEqual(report_web.summarize({'mode':'schedule','events':[]})['execution'],'Planifié')
        d=telemetry.filter_event({'kind':'grid_parameters','source':'secret'});self.assertEqual(d['source'],'validated_defaults');self.assertNotIn('secret',json.dumps(d))


class CartDiagnosticTest(unittest.TestCase):
    def setUp(self):
        from diagnostic_bookit import MetadataLog
        self.events=[]
        self.client=MagicMock()
        self.client.log=MetadataLog(self.events)
        self.start=datetime(2026,12,19,9)
        self.mid=self.start+timedelta(minutes=30)
        self.end=self.mid+timedelta(minutes=30)
        self.site=SimpleNamespace(BASE=app.BASE,IDS=dict(seat_id=159821,eid=10407,gid=2839,lid=878))
        self.slots={self.start:(self.mid,'GRID_SECRET'),self.mid:(self.end,'GRID_SECRET_2')}
        self.row={**self.site.IDS,'id':'PRIVATE_CART_ID','start':self.start.isoformat(),'end':self.mid.isoformat(),'checksum':'PRIVATE_CHECKSUM','options':[self.end.isoformat()],'optionChecksums':['PRIVATE_OPTION']}
    def responses(self,*objects):
        self.client.call.side_effect=[SimpleNamespace(json=lambda obj=obj:obj) for obj in objects]
    def prepare(self):return engine.prepare(self.site,self.client,self.start.date(),self.slots,self.start,self.end)
    def test_valid_update_unchanged(self):
        row={**self.row,'end':self.end.isoformat()}
        self.responses({'bookings':[self.row]},{'bookings':[row]})
        self.assertEqual(self.prepare(),row)
        self.assertEqual(self.client.call.call_count,2)
        self.assertEqual([x.get('cart_step') for x in self.events if x['kind']=='cart_response'],['add','update'])
        self.assertEqual(self.events[-1]['kind'],'cart_validated')
        self.assertNotIn('PRIVATE_',json.dumps(self.events))
        self.assertNotIn('GRID_SECRET',json.dumps(self.events))
    def test_update_failure_reasons_no_retry(self):
        for response,code in [
            ({'bookings':[]},'cart_invalid_bookings'),
            ({'bookings':[self.row]},'cart_end_mismatch'),
            ({'bookings':[{**self.row,'end':self.end.isoformat(),'checksum':''}]},'cart_missing_fields'),
            ({'bookings':[{**self.row,'end':self.end.isoformat(),'seat_id':159999}]},'cart_seat_mismatch'),
            ({'error':'Créneau indisponible'},'server_refused'),
            ({'limitIssues':['Limite atteinte']},'booking_limit'),
            (['réponse incorrecte'],'invalid_json_structure'),
        ]:
            with self.subTest(code=code):
                self.events.clear();self.client.call.reset_mock();self.responses({'bookings':[self.row]},response)
                with self.assertRaises(engine.Stop) as caught:self.prepare()
                self.assertEqual(engine.stop_event(caught.exception),{'test':'bookit_stop','code':code,'cart_step':'update'})
                self.assertEqual(self.client.call.call_count,2)
                self.assertNotIn('PRIVATE_',json.dumps(self.events))
    def test_add_and_duration_stages(self):
        self.responses({'bookings':[]})
        with self.assertRaises(engine.Stop) as caught:self.prepare()
        self.assertEqual(engine.stop_event(caught.exception),{'test':'bookit_stop','code':'cart_invalid_bookings','cart_step':'add'})
        self.client.call.reset_mock()
        self.responses({'bookings':[{**self.row,'options':[],'optionChecksums':[]}]})
        with self.assertRaises(engine.Stop) as caught:self.prepare()
        self.assertEqual(engine.stop_event(caught.exception),{'test':'bookit_stop','code':'cart_duration_unavailable','cart_step':'duration'})
        self.assertEqual(self.client.call.call_count,1)
    def test_snapshot_only_allowlisted_metadata(self):
        data={'kind':'cart_response','cart_step':'update','bookings_is_list':True,'booking_count':1,'booking_fields_present':['checksum','username','PRIVATE_FIELD'],'start':'PRIVATE_DATE','end':'2026-12-19 10:00','error':'PRIVATE_SERVER_MESSAGE','checksum':'PRIVATE_CHECKSUM'}
        self.assertEqual(telemetry.filter_event(data),{'kind':'cart_response','cart_step':'update','bookings_is_list':True,'booking_count':1,'booking_fields_present':['checksum'],'end':'2026-12-19 10:00'})


class PublicApiTraceTest(unittest.TestCase):
    def test_refusal_retains_unknown_fields_and_text_without_tokens(self):
        from diagnostic_bookit import MetadataLog
        events=[];log=MetadataLog(events)
        log.write('api_exchange',path='/spaces/availability/booking/add',status=200,format='json',
            request={'update[id]':'PRIVATE_CART_ID','update[checksum]':'PRIVATE_CHECKSUM','update[end]':'2026-12-19 18:00:00','seat_id':159821},
            response={'unexpectedField':{'error':'La fin a été modifiée','errorCode':'INVALID_END','unexpectedFlag':True},
                      'bookings':[{'start':'2026-12-19 09:00:00','end':'2026-12-19 17:00:00','checksum':'PRIVATE_CHECKSUM'}],
                      'sessionId':'PRIVATE_SESSION','message':'Contact a@example.invalid'})
        event=events[0]
        self.assertEqual(event['response']['unexpectedField']['error'],'La fin a été modifiée')
        self.assertEqual(event['response']['unexpectedField']['errorCode'],'INVALID_END')
        self.assertEqual(event['response']['bookings'][0]['end'],'2026-12-19 17:00:00')
        self.assertEqual(event['request']['seat_id'],159821)
        self.assertNotIn('PRIVATE_',json.dumps(events));self.assertNotIn('a@example.invalid',json.dumps(events))
        log.write('api_exchange',path='/simplesaml/login',request={'password':'NEVER'},response='NEVER',format='json')
        self.assertEqual(len(events),1)
    def test_non_json_no_hidden_form_values(self):
        row=telemetry.filter_event({'kind':'api_exchange','path':'/spaces/availability/booking/add','format':'non_json',
            'response':'<html><body><h1>Service indisponible</h1><form><input value="PRIVATE_PASSWORD"><div>PRIVATE_FORM</div></form><script>PRIVATE_SCRIPT</script><div hidden>PRIVATE_HIDDEN</div></body></html>'})
        self.assertIn('Service indisponible',row['response'])
        self.assertNotIn('PRIVATE_',json.dumps(row))
    def test_grid_capture_limit_does_not_consume_cart_budget(self):
        from diagnostic_bookit import MetadataLog
        events=[];log=MetadataLog(events)
        log.api_budget['/spaces/availability/grid']=1
        log.write('api_exchange',path='/spaces/availability/grid',format='json',response={'slots':[]})
        log.write('api_exchange',path='/spaces/availability/booking/add',format='json',response={'error':'Le panier est vide'})
        self.assertEqual(events[0]['capture_limit'],'per_run_budget')
        self.assertEqual(events[1]['response'],{'error':'Le panier est vide'})


class BufferedProductionDiagnosticsTest(unittest.TestCase):
    def test_detailed_api_redaction_and_write_only_after_booking(self):
        from diagnostic_bookit import MetadataLog
        import requests
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);now=datetime(2026,12,15,21,tzinfo=haos.TZ)
            events=haos.PersistentEvents(root,now,True,10);log=MetadataLog(events)
            with patch.object(log,'prepare_item',wraps=log.prepare_item) as redact:
                log.write('api_exchange',path='/spaces/availability/booking/add',status=200,format='json',
                          request={'update[checksum]':'PRIVATE_CHECKSUM'},response={'message':'Créneau indisponible'},response_bytes=40)
                self.assertFalse(events.path.exists());redact.assert_not_called()
                original=app.IDS.copy()
                try:
                    app.configure_seat(dict(seat_id=159821,eid=10407,gid=2839,lid=878))
                    session=MagicMock()
                    def checkout(*args,**kwargs):
                        pending=[p for p in (root/'bookings').glob('*.json') if json.loads(p.read_text())['state']=='submitted_or_unknown']
                        self.assertEqual(len(pending),1)
                        self.assertFalse(events.path.exists());redact.assert_not_called()
                        return SimpleNamespace(status_code=200,json=lambda:'<div class="s-lc-eq-success-title">OK</div>')
                    session.request.side_effect=checkout
                    day=datetime(2026,12,19).date();start=datetime(2026,12,19,9);end=datetime(2026,12,19,18)
                    payload=[('returnUrl','/seat/159821'),('logoutUrl','logout'),('session','1')]
                    reservation.submit_once(session,day,start,end,payload,events,ask=lambda _: 'RESERVER',directory=root/'bookings')
                    session.request.assert_called_once()
                    self.assertEqual(json.loads((root/'bookings'/'2026-12-19.json').read_text())['state'],'confirmed')
                    self.assertFalse(events.path.exists());redact.assert_not_called()
                    reservation.submit_once(session,day,start,end,payload,events,ask=lambda _: 'RESERVER',directory=root/'bookings')
                    self.assertEqual(session.request.call_count,2)
                finally:app.configure_seat(original)
                events.finish();redact.assert_called_once()
                saved=events.path.read_text();doc=json.loads(saved)
                self.assertIn('Créneau indisponible',saved);self.assertNotIn('PRIVATE_CHECKSUM',saved)
                self.assertEqual(doc['checkpoint_count'],0);self.assertEqual(doc['diagnostics_mode'],'buffered_after_run')
                self.assertTrue(doc['complete']);self.assertEqual(doc['events'][0]['kind'],'api_exchange')
