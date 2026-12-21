"""Full-cycle restart safety, durable coordination and honest diagnostics (offline)."""
import json,tempfile,unittest
from datetime import datetime,date,timedelta
from pathlib import Path
from unittest.mock import patch,MagicMock
from types import SimpleNamespace
import requests
import app,accounts,configuration,coordinator,dashboard_v1,engine,haos,recovery,report_web,scheduling
from persistence import atomic
from test_v1 import raw,FakePool,NOW,DAY,guard
from test_beta9 import IDS,START,END,MID
from diagnostic_bookit import MetadataLog

class DurableRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=accounts.Store(self.root);self.store.save('owner','Moi','',raw())
        self.pool=FakePool();self.c=coordinator.Coordinator(self.store,self.pool)
        self.opening=NOW.replace(hour=21,minute=0,second=0)
        self.path=scheduling.guard(self.root,self.opening)
    def tearDown(self):self.tmp.cleanup()
    def cfg(self):return accounts.validate(self.store.list()[0]['raw'])
    def test_worker_crash_full_retry_30_then_60_and_no_more(self):
        self.c.tick(NOW);self.assertEqual(recovery.read(self.path)['cycle'],1)
        self.pool.calls[0][1].set_exception(RuntimeError())
        t=self.opening+timedelta(seconds=5)
        self.c.tick(t)
        r=recovery.read(self.path);self.assertEqual(r['state'],'waiting');self.assertEqual(r['reason'],'worker_interrupted');self.assertEqual(datetime.fromisoformat(r['due_at']),t+timedelta(seconds=30))
        self.c.tick(t+timedelta(seconds=29));self.assertEqual(len(self.pool.calls),1)
        self.c.tick(t+timedelta(seconds=30));self.assertEqual(len(self.pool.calls),2)
        self.assertEqual(self.pool.calls[1][0][2]['recovery_cycle'],2)
        # Worker died during its second full cycle, after the old one-minute opening window.
        self.pool.calls[1][1].set_exception(RuntimeError())
        t2=t+timedelta(seconds=40);self.c.tick(t2)
        self.assertEqual(datetime.fromisoformat(recovery.read(self.path)['due_at']),t2+timedelta(seconds=60))
        self.c.tick(t2+timedelta(seconds=60));self.assertEqual(len(self.pool.calls),3)
        self.pool.calls[2][1].set_exception(RuntimeError());self.c.tick(t2+timedelta(seconds=61))
        r=recovery.read(self.path);self.assertEqual(r['reason'],'retry_exhausted');self.assertEqual(r['state'],'finished')
        self.c.tick(t2+timedelta(seconds=100));self.assertEqual(len(self.pool.calls),3)
        self.assertEqual(len(list((self.root/'reports').glob('*.json'))),3)
    def test_reboot_recovers_running_claim_without_replay_until_delay(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW)
        self.c.tick(self.opening+timedelta(seconds=10))
        self.assertEqual(len(self.pool.calls),0)
        self.assertEqual(recovery.read(self.path)['reason'],'worker_interrupted')
        self.c.tick(self.opening+timedelta(seconds=40));self.assertEqual(len(self.pool.calls),1)
        self.assertEqual(self.pool.calls[0][0][2]['recovery_cycle'],2)
    def test_reboot_with_confirmed_or_uncertain_guard_never_replays(self):
        for state in ('confirmed','submitted_or_unknown'):
            with self.subTest(state=state):
                self.path.unlink(missing_ok=True)
                recovery.initial(self.path,self.cfg(),self.opening,NOW)
                guard(self.root,state=state,operation_id=recovery.read(self.path)['operation_id'])
                self.c.tick(self.opening+timedelta(seconds=10))
                self.assertEqual(len(self.pool.calls),0)
                self.assertEqual(recovery.read(self.path)['reason'],'confirmed' if state=='confirmed' else 'submission_unknown')
                (self.root/'bookings'/(DAY+'.json')).unlink()
    def test_worker_completed_waiting_journal_not_reset_by_coordinator(self):
        self.c.tick(NOW)
        t=self.opening+timedelta(seconds=4)
        recovery.finish(self.path,self.root,'temporary_error',t)
        self.pool.calls[0][1].set_result('temporary_error');self.c.tick(t+timedelta(seconds=1))
        self.assertEqual(datetime.fromisoformat(recovery.read(self.path)['due_at']),t+timedelta(seconds=30))
    def test_legacy_empty_claim_never_replayed(self):
        atomic(self.path,b'attempted\n')
        self.c.tick(self.opening+timedelta(seconds=70))
        self.assertEqual(len(self.pool.calls),0);self.assertIsNone(recovery.read(self.path))
    def test_first_dispatch_can_be_late_but_bounded(self):
        self.c.tick(self.opening+timedelta(seconds=75));self.assertEqual(len(self.pool.calls),1)
        self.assertEqual(recovery.read(self.path)['cycle'],1)
    def test_unattempted_expired_opening_does_not_dispatch(self):
        self.c.tick(self.opening+timedelta(seconds=301));self.assertEqual(len(self.pool.calls),0)
    def test_no_retry_after_business_refusal_or_occupied(self):
        for outcome in ('refused','occupied','auth_required','unsafe_response','submission_unknown','storage_error'):
            self.path.unlink(missing_ok=True)
            recovery.initial(self.path,self.cfg(),self.opening,NOW)
            r=recovery.finish(self.path,self.root,outcome,self.opening)
            self.assertEqual(r['state'],'finished')
            self.assertEqual(r['reason'],outcome)
            self.assertIsNone(recovery.pending(self.cfg(),self.root,self.opening+timedelta(seconds=35)))
    def test_user_pauses_while_waiting_does_not_resume(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW);recovery.finish(self.path,self.root,'temporary_error',self.opening)
        self.store.save('owner','Moi','',raw(mode='idle'))
        self.c.tick(self.opening+timedelta(seconds=35))
        self.assertEqual(len(self.pool.calls),0);self.assertEqual(recovery.read(self.path)['reason'],'configuration_changed')
    def test_new_config_different_hours_disables_old_recovery(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW);recovery.finish(self.path,self.root,'temporary_error',self.opening)
        self.store.save('owner','Moi','',raw(start='10:00'))
        self.c.tick(self.opening+timedelta(seconds=35))
        self.assertEqual(len(self.pool.calls),0);self.assertEqual(recovery.read(self.path)['reason'],'configuration_changed')
    def test_remove_or_change_trigger_cancels_waiting_journal(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW)
        recovery.finish(self.path,self.root,'temporary_error',self.opening)
        self.store.set_booking_trigger('21:00:10')
        recovery.cancel_changed(self.root,self.cfg(),self.opening+timedelta(seconds=5))
        self.assertEqual(recovery.read(self.path)['reason'],'configuration_changed')
    def test_expired_recovery_closed(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW);recovery.finish(self.path,self.root,'temporary_error',self.opening)
        self.c.tick(self.opening+timedelta(seconds=301))
        self.assertEqual(len(self.pool.calls),0);self.assertEqual(recovery.read(self.path)['reason'],'expired')
    def test_red_recovery_panel_and_imap_not_home(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW);recovery.finish(self.path,self.root,'temporary_error',self.opening)
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=self.opening
            html=dashboard_v1.render(self.store,self.c,'owner','home','csrf').decode()
        self.assertIn('Nouvelle tentative prévue',html);self.assertIn('Reprise à',html);self.assertNotIn('Import automatique IMAP',html)
        self.assertIn(b'Import automatique IMAP',dashboard_v1.render(self.store,self.c,'owner','diagnostics','csrf'))
    def test_missed_worker_dispatch_has_honest_report(self):
        from concurrent.futures import Future
        self.c.active['owner']=(Future(),'mail',None)
        self.c.tick(NOW)
        self.assertEqual(self.c.booking_waits['owner']['waits'][0]['reason'],'account_busy')
        self.c.tick(self.opening+timedelta(seconds=301))
        reports=list((self.root/'reports').glob('*.json'))
        self.assertEqual(len(reports),1)
        doc=json.loads(reports[0].read_text())
        self.assertIn('Compte occupé',report_web.summarize(doc)['incidents'])
        self.assertEqual(len(self.pool.calls),0)
    def test_broken_process_pool_replaced_before_recovery(self):
        from concurrent.futures.process import BrokenProcessPool
        self.pool.shutdown=MagicMock()
        self.c.owns_pool=True
        self.c.tick(NOW)
        self.pool.calls[0][1].set_exception(BrokenProcessPool('simulated worker exit'))
        replacement=FakePool()
        with patch.object(coordinator,'ProcessPoolExecutor',return_value=replacement):
            self.c.tick(self.opening)
        self.assertIs(self.c.pool,replacement);self.pool.shutdown.assert_called_once()
        self.c.tick(self.opening+timedelta(seconds=30))
        self.assertEqual(len(replacement.calls),1)
        self.assertEqual(replacement.calls[0][0][2]['recovery_cycle'],2)
    def test_next_days_display_code_before_history(self):
        guard(self.root,state='confirmed')
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'VISIBLE123')
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.c,'owner','home','csrf').decode()
        self.assertLess(html.index('VISIBLE123'),html.index('Historique et gestion des codes'))
        self.assertIn('Les 7 prochains jours',html)
    def test_recovery_journal_has_no_credentials(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW)
        self.assertNotIn('dummy-private-password',self.path.read_text());self.assertNotIn('username',self.path.read_text())
    def test_durable_worker_outcome_before_log_flush(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW)
        cfg=recovery.worker_cfg(self.cfg(),self.path,recovery.read(self.path))
        def fake_perform(cfg,root,events,now,live,opening):
            events.append({'test':'bookit_stop','code':'cart_invalid_bookings','cart_step':'update'})
        def fake_finish(events):
            self.assertEqual(recovery.read(self.path)['state'],'waiting')
            self.assertTrue(any(e.get('test')=='cycle_result' for e in events))
        with patch.object(haos,'perform',side_effect=fake_perform),patch.object(haos.PersistentEvents,'finish',fake_finish),patch.object(haos,'datetime',wraps=datetime) as dt:
            dt.now.return_value=self.opening
            self.assertEqual(haos.run_once(cfg,self.root,NOW,True,self.opening),'temporary_error')
        self.assertEqual(recovery.read(self.path)['state'],'waiting')
    def test_durable_final_guard_wins_even_if_unknown_error(self):
        recovery.initial(self.path,self.cfg(),self.opening,NOW)
        guard(self.root,state='submitted_or_unknown',operation_id=recovery.read(self.path)['operation_id'])
        self.assertEqual(recovery.finish(self.path,self.root,'local_error',self.opening)['reason'],'submission_unknown')
    def test_guards_cannot_be_reinterpreted_as_other_dates(self):
        row=recovery.initial(self.path,self.cfg(),self.opening,NOW)
        row['intent']['date']='../../danger'
        atomic(self.path,recovery.encode(row))
        self.assertIsNone(recovery.read(self.path));self.c.tick(self.opening);self.assertEqual(len(self.pool.calls),0)

class OutcomeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def classify(self,events,expected=None):return haos.cycle_outcome(events,self.root,date.fromisoformat(DAY),expected)
    def test_only_explicit_verified_occupancy_is_final(self):
        for state in ('occupied','pending','availability_unverified','temporary_error','unsafe_response'):
            events=[{'test':'candidate_result','seat_id':159820,'result':state},{'test':'booking','result':'unavailable'}]
            self.assertEqual(self.classify(events),state)
        self.assertEqual(self.classify([{'test':'candidate_result','seat_id':159820,'result':'occupied'}],[159820,159821]),'availability_unverified')
    def test_false_occupancy_not_inferred_from_empty_grid(self):
        cfg=accounts.validate(raw())
        for state in ('reserved','pending','empty'):
            rows=[] if state=='empty' else [{'start':DAY+'T08:00:00','end':DAY+'T08:30:00','state':state}]
            with patch.object(engine,'post_json',return_value={}),patch.object(engine,'available',return_value={}),patch.object(engine,'grid_diagnostics',return_value=rows):
                events=[];haos.choose_interval(cfg,date.fromisoformat(DAY),MagicMock(),events)
                self.assertEqual(self.classify(events),{'reserved':'occupied','pending':'pending','empty':'availability_unverified'}[state])
    def test_no_replay_after_retry_after_or_credential_refusal(self):
        for terminal in ({'test':'bookit_stop','code':'http_error','http_status':503,'retry_after_present':True},
                         {'test':'bookit_stop','code':'http_error','http_status':429},
                         {'test':'bookit_stop','code':'booking_limit'},
                         {'test':'bookit_stop','code':'server_refused'}):
            self.assertEqual(self.classify([terminal]),'refused')
        self.assertEqual(self.classify([{'test':'auth_stop','retryable':False}]),'auth_required')
        self.assertEqual(self.classify([{'test':'auth_stop','retryable':True}]),'temporary_error')
    @patch.object(haos.clock,'sleep')
    def test_alternative_seat_after_transient_cart_errors(self,sleep):
        other={**IDS,'seat_id':159822}
        cfg=accounts.validate(raw(seat=159821,favorites=['159822'],saturday_start='09:00',saturday_end='10:00'))
        events=[]
        with patch.object(haos,'choose_interval',return_value=({START:(END,'fresh')},START,END)),patch.object(engine,'prepare',side_effect=[engine.Stop('bad','cart_invalid_bookings')]*3+[{'end':END.isoformat()}]) as prepare:
            found=haos.prepare_candidates(cfg,START.date(),MagicMock(),events,[IDS,other],True,None)
            self.assertEqual(found[0]['ids']['seat_id'],159822);self.assertEqual(prepare.call_count,4)
        self.assertTrue(any(e.get('test')=='candidate_result' and e.get('result')=='temporary_error' for e in events))
    def test_recovered_run_report_marks_previous_incident(self):
        doc={'mode':'schedule','complete':True,'events':[{'test':'recovery_cycle','cycle':2,'previous_reason':'temporary_error'}, {'test':'booking_result','result':'confirmed'}, {'test':'cycle_result','state':'finished','reason':'confirmed'}]}
        report=report_web.summarize(doc);self.assertEqual(report['kind'],'ok');self.assertIn('avec incident',report['label']);self.assertEqual(report['retries'],1)
    def test_storage_error_stops_but_local_runtime_can_restart(self):
        self.assertEqual(self.classify([{'test':'local_error','storage_error':True}]),'storage_error')
        self.assertEqual(self.classify([{'test':'local_error','storage_error':False}]),'local_error')
