"""Resilience, shared trigger and interactive calendar regression tests (offline)."""
import json,tempfile,unittest
from datetime import datetime,date,time,timedelta
from pathlib import Path
from unittest.mock import patch,MagicMock
from types import SimpleNamespace
import requests
import accounts,app,configuration,coordinator,dashboard_v1,engine,haos,job_plan,report_web,scheduling
from diagnostic_bookit import MetadataLog
from persistence import atomic
from test_v1 import raw,FakePool,guard,NOW,DAY

IDS=dict(seat_id=159821,eid=10407,gid=2839,lid=878)
START=datetime(2026,12,19,9);END=datetime(2026,12,19,10);MID=START+timedelta(minutes=30)
DAY2=START.date()

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.original=app.IDS.copy();self.events=[];self.client=MagicMock()
        self.client.log=MetadataLog(self.events)
        self.cfg=accounts.validate(raw(seat=159821,start='09:00',end='10:00',saturday_start='09:00',saturday_end='10:00'))
    def tearDown(self):
        if len(self.original)==4:app.configure_seat(self.original)
        else:app.select_seat(self.original['seat_id'])
    def grid(self,token,state=''):
        return {'slots':[dict(itemId=159821,start=a.isoformat(),end=b.isoformat(),checksum=token+str(i),className=state) for i,(a,b) in enumerate(((START,MID),(MID,END)))]}
    def cart(self,token,end=MID):
        return {'bookings':[{**IDS,'id':'id-'+token,'start':START.isoformat(),'end':end.isoformat(),'checksum':'cart-'+token,'options':[END.isoformat()],'optionChecksums':['option-'+token]}]}
    def responses(self,*objects):
        self.client.call.side_effect=[obj if isinstance(obj,Exception) else SimpleNamespace(json=lambda obj=obj:obj,status_code=200,headers={}) for obj in objects]
    def prepare(self,live=True):
        return haos.prepare_candidates(self.cfg,DAY2,self.client,self.events,[IDS],live,None)
    @patch.object(haos.clock,'sleep')
    def test_incomplete_update_recovers_with_fresh_grid_and_new_checksums(self,sleep):
        self.responses(self.grid('old'),self.cart('old'),{'bookings':[]},self.grid('fresh'),self.cart('fresh'),self.cart('fresh',END))
        result=self.prepare()
        self.assertEqual(result[1]['end'],END.isoformat())
        self.assertEqual(self.client.call.call_count,6)
        requests_sent=[dict(call.args[2]) for call in self.client.call.call_args_list]
        self.assertEqual(requests_sent[1]['add[checksum]'],'old0')
        self.assertEqual(requests_sent[4]['add[checksum]'],'fresh0')
        self.assertEqual(requests_sent[5]['update[checksum]'],'option-fresh')
        self.assertEqual(requests_sent[5]['bookings[0][id]'],'id-fresh')
        incident=next(e for e in self.events if e.get('test')=='preparation_incident')
        self.assertEqual((incident['code'],incident['cart_step']),('cart_invalid_bookings','update'))
        sleep.assert_called_once_with(2)
    @patch.object(haos.clock,'sleep')
    def test_pending_fresh_grid_blocks_cart_restart(self,sleep):
        self.responses(self.grid('old'),self.cart('old'),{'bookings':[]},self.grid('fresh','s-lc-eq-pending'))
        self.assertIsNone(self.prepare())
        self.assertEqual(self.client.call.call_count,4)
        self.assertEqual(self.events[-1]['result'],'unavailable')
    @patch.object(haos.clock,'sleep')
    def test_explicit_refusal_or_limit_no_retry(self,sleep):
        for result,exc in [({'error':'wait'},engine.CartRefused),({'limitIssues':['limit']},engine.LimitStop),({'bookings':[self.cart('old')['bookings'][0]|{'seat_id':159999}]},engine.Stop)]:
            self.client.call.reset_mock();self.responses(self.grid('old'),result)
            with self.assertRaises(exc):self.prepare()
            self.assertEqual(self.client.call.call_count,2)
        sleep.assert_not_called()
    @patch.object(haos.clock,'sleep')
    def test_bounded_timeout_and_retry_after(self,sleep):
        self.responses(requests.ReadTimeout(),requests.ReadTimeout(),requests.ReadTimeout())
        with self.assertRaises(requests.ReadTimeout):self.prepare()
        self.assertEqual(self.client.call.call_count,3)
        self.assertEqual([x.args[0] for x in sleep.call_args_list],[2,4])
        self.client.call.reset_mock();sleep.reset_mock()
        self.responses(app.ProtocolError('http_error','wait',status=429,retry_after=True))
        with self.assertRaises(app.ProtocolError):self.prepare()
        sleep.assert_not_called();self.assertEqual(self.client.call.call_count,1)
    @patch.object(haos.clock,'sleep')
    def test_retry_after_on_http_200(self,sleep):
        self.client.call.side_effect=None
        self.client.call.return_value=SimpleNamespace(json=lambda:{'wait':True},headers={'Retry-After':'60'},status_code=200)
        with self.assertRaises(app.ProtocolError):self.prepare()
        sleep.assert_not_called()
        self.assertEqual(self.events[-1]['code'],'server_retry_after')
    @patch.object(haos.clock,'sleep')
    def test_diagnostic_no_restart(self,sleep):
        self.responses(self.grid('old'),self.cart('old'),{'bookings':[]})
        with self.assertRaises(engine.Stop):self.prepare(False)
        sleep.assert_not_called()
    @patch.object(haos.clock,'sleep')
    def test_real_pipeline_single_intent_submits_once_even_if_unknown(self,sleep):
        # Exercise the actual final persistent guard with a fake HTTP server response.
        for final_ok in (True,False):
            with self.subTest(final_ok=final_ok),tempfile.TemporaryDirectory() as d:
                self.events.clear();self.client.call.reset_mock()
                responses=[SimpleNamespace(url=app.BASE+'/seat/159821',text='<script>var a={seatId:159821,eid:10407,gid:2839,lid:878}</script>')]
                for obj in (self.grid('old'),self.cart('old'),{'bookings':[]},self.grid('fresh'),self.cart('fresh'),self.cart('fresh',END)):
                    responses.append(SimpleNamespace(json=lambda obj=obj:obj,status_code=200,headers={}))
                self.client.call.side_effect=responses
                root=Path(d);payload=[('returnUrl','/seat/159821'),('logoutUrl','logout'),('session','1')]
                with patch.object(haos.diag,'MemoryClient') as client,patch.object(haos.diag,'attach_trace'),patch.object(haos,'prepare_login',return_value=(MagicMock(),None)),patch.object(haos,'is_signed_in',return_value=True),patch.object(haos.Cache,'save',return_value=0),patch.object(haos.diag,'BookitDryRun',return_value=self.client),patch.object(engine,'auth_start'),patch.object(app,'auth'),patch.object(engine,'checkout_data',return_value=payload):
                    session=client.return_value.session
                    if final_ok:session.request.return_value=SimpleNamespace(status_code=200,json=lambda:'<div class="s-lc-eq-success-title">OK</div>')
                    else:session.request.side_effect=requests.ReadTimeout()
                    now=datetime(2026,12,15,21,tzinfo=configuration.TZ)
                    haos.perform(self.cfg,root,self.events,now,True)
                    session.request.assert_called_once()
                    self.assertEqual(self.client.call.call_count,7)
                    state=json.loads((root/'bookings'/'2026-12-19.json').read_text())['state']
                    self.assertEqual(state,'confirmed' if final_ok else 'submitted_or_unknown')
    def test_successful_report_still_marks_incident(self):
        doc={'mode':'schedule','complete':True,'events':[{'test':'preparation_incident','code':'cart_end_mismatch','cart_step':'update'},{'test':'preparation_retry'},{'test':'booking_result','result':'confirmed'}]}
        report=report_web.summarize(doc)
        self.assertEqual(report['kind'],'ok')
        self.assertIn('avec incident',report['label'])
        self.assertEqual(report['retries'],1);self.assertEqual(len(report['incidents']),1)

class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=accounts.Store(self.root);self.store.save('owner','Moi','',raw())
        self.coord=coordinator.Coordinator(self.store,FakePool())
    def tearDown(self):self.tmp.cleanup()
    def cfg(self,ident='owner'):
        return accounts.validate(next(a['raw'] for a in self.store.list() if a['id']==ident))
    def mutate(self,action,**kw):
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            return dashboard_v1.mutate(self.store,self.coord,{'action':action,'account':'owner',**kw})
    def test_trigger_is_shared_and_persistent(self):
        friend=self.store.save('','Pote','',raw('friend',159821,trigger='21:00:15'))
        self.assertEqual(self.cfg(friend)['trigger'],time(21))
        self.mutate('booking_trigger',trigger='21:00:02')
        self.assertEqual(self.cfg()['trigger'],time(21,0,2));self.assertEqual(self.cfg(friend)['trigger'],time(21,0,2))
        self.store=accounts.Store(self.root);self.assertEqual(self.cfg(friend)['trigger'],time(21,0,2))
        with self.assertRaises(ValueError):self.mutate('booking_trigger',trigger='20:59:59')
        self.assertNotIn(b'name="trigger"',dashboard_v1.render(self.store,self.coord,'owner','planning','token'))
        self.assertIn(b'name="trigger"',dashboard_v1.render(self.store,self.coord,'owner','settings','token'))
    def test_old_owner_trigger_migrates(self):
        with tempfile.TemporaryDirectory() as d:
            s=accounts.Store(Path(d),raw(trigger='21:00:03'))
            self.assertEqual(s.booking_trigger(),'21:00:03')
            s.save('','Pote','',raw('friend',159821,trigger='21:00:30'))
            self.assertTrue(all(a['raw']['trigger']=='21:00:03' for a in s.list()))
    def test_override_changes_only_one_weekday_and_can_add_day(self):
        d='2026-12-15' # Tuesday not enabled in weekly defaults
        self.mutate('calendar_save',date=d,start='11:00',end='15:00')
        cfg=self.cfg();opening=datetime(2026,12,11,21,tzinfo=configuration.TZ)
        self.assertTrue(scheduling.eligible(opening,cfg));self.assertEqual(configuration.interval_for(date.fromisoformat(d),cfg),(time(11),time(15)))
        self.assertEqual(configuration.interval_for(date.fromisoformat(DAY),cfg),(time(8),time(22)))
        self.mutate('calendar_reset',date=d)
        self.assertFalse(scheduling.eligible(opening,self.cfg()))
    def test_calendar_override_is_used_by_coordinator(self):
        d='2026-12-15';self.mutate('calendar_save',date=d,start='12:30',end='15:30')
        coord=self.coord;coord.tick(datetime(2026,12,11,20,59,40,tzinfo=configuration.TZ))
        self.assertEqual(len(coord.pool.calls),1)
        cfg=coord.pool.calls[0][0][2]
        self.assertEqual(configuration.interval_for(date.fromisoformat(d),cfg),(time(12,30),time(15,30)))
    def test_override_locked_on_past_but_not_existing_history(self):
        with self.assertRaises(ValueError):self.mutate('calendar_save',date=DAY,start='11:00',end='15:00') # preparation already started
        guard(self.root,day='2026-12-15')
        self.mutate('calendar_save',date='2026-12-15',start='11:00',end='15:00')
        self.assertEqual(configuration.interval_for(date(2026,12,15),self.cfg()),(time(11),time(15)))
    def test_calendar_month_and_date_fields(self):
        self.mutate('calendar_save',date='2026-12-15',start='12:00',end='15:00')
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.coord,'owner','planning','token',selected_day='2026-12-15').decode()
        self.assertIn('Décembre 2026',html);self.assertIn('12:00 – 15:00',html);self.assertIn('name="action" value="calendar_save"',html);self.assertIn('value="12:00"',html)
    def test_calendar_edits_unclaimed_oneoff(self):
        self.mutate('job',at='2026-12-12T21:00:05',date='2026-12-16',start='09:00',end='17:00',seats='159821')
        self.mutate('edit_job_hours',index='0',date='2026-12-16',start='10:00',end='16:00')
        job=self.cfg()['jobs'][0]
        self.assertEqual((job['start'],job['end'],job['at'].time()),(time(10),time(16),time(21,0,5)))
        atomic(job_plan.guard(self.root,job),b'')
        with self.assertRaises(ValueError):self.mutate('edit_job_hours',index='0',date='2026-12-16',start='11:00',end='15:00')
    def test_home_red_incident_even_when_friend_confirmed(self):
        friend=self.store.save('','Ami','',raw('friend',159821))
        doc={'mode':'schedule','complete':True,'time':NOW.isoformat(),'events':[{'test':'run_started','target_date':DAY},{'test':'preparation_incident','code':'cart_end_mismatch'},{'test':'preparation_retry'},{'test':'booking_result','result':'confirmed'}]}
        atomic(self.store.root_for(friend)/'reports'/'20261210T210000-abcdef12.json',json.dumps(doc).encode())
        report_web.initialize_incidents(self.store.root_for(friend))
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.coord,'owner','home','token').decode()
        self.assertIn('incident-card',html);self.assertIn('Ami · Réservation confirmée · avec incident',html)
        self.assertIn('fin modifiée',html)
