"""Calendar-first explicit booking and ambiguous own-cart recovery; offline only."""
import tempfile,unittest
from datetime import datetime,date,timedelta
from pathlib import Path
from unittest.mock import patch,MagicMock
import accounts,configuration,coordinator,dashboard_v1,engine,haos,recovery,report_web
from persistence import atomic
from test_v1 import raw,FakePool,guard

NOW=datetime(2026,12,15,12,0,tzinfo=configuration.TZ)
DAY='2026-12-17'

class ImmediateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=accounts.Store(self.root);self.store.save('owner','Moi','',raw(mode='idle',favorites=['159821']))
        self.pool=FakePool();self.c=coordinator.Coordinator(self.store,self.pool)
        self.path=self.root/'attempts'/'instant.lock'
    def tearDown(self):self.tmp.cleanup()
    def book(self,now=NOW,day=DAY,start='09:00',end='17:00',seats=''):
        return self.c.book_now('owner',day,start,end,seats,now)
    def cfg(self):return accounts.validate(self.store.list()[0]['raw'])
    def test_explicit_intent_runs_even_in_pause_and_survives_restart(self):
        self.book();self.assertEqual(recovery.read(self.path)['state'],'queued')
        self.assertNotIn('dummy-private-password',self.path.read_text())
        self.c=coordinator.Coordinator(accounts.Store(self.root),self.pool)
        self.c.tick(NOW+timedelta(seconds=1))
        args,f=self.pool.calls[0];cfg=args[2]
        self.assertEqual(args[1],'booking')
        self.assertEqual(cfg['manual_day'],date.fromisoformat(DAY))
        self.assertEqual(cfg['candidate_seats'],(159820,159821))
        self.assertTrue(cfg['immediate']);self.assertEqual(cfg['recovery_cycle'],1)
        self.assertEqual(self.cfg()['mode'],'idle')
        f.set_exception(RuntimeError('simulated worker stopped'))
        self.c.tick(NOW+timedelta(seconds=2))
        self.assertEqual(recovery.read(self.path)['state'],'waiting')
        self.c.tick(NOW+timedelta(seconds=31));self.assertEqual(len(self.pool.calls),1)
        self.c.tick(NOW+timedelta(seconds=32));self.assertEqual(len(self.pool.calls),2)
        self.assertEqual(self.pool.calls[1][0][2]['recovery_cycle'],2)
        self.assertEqual(self.pool.calls[1][0][2]['recovery_cart_seats'],(159820,159821))
    def test_window_and_interval_and_duplicate(self):
        for day,start,end in [('2026-12-20','09:00','17:00'),('2026-12-19','09:00','17:00'),('2026-12-15','09:00','17:00'),(DAY,'17:00','09:00')]:
            with self.assertRaises(ValueError):self.book(day=day,start=start,end=end)
        self.book(now=NOW.replace(hour=21),day='2026-12-19')
        with self.assertRaises(ValueError):self.book(now=NOW.replace(hour=21),day='2026-12-19')
    def test_final_guard_is_authoritative(self):
        guard(self.root,day=DAY)
        with self.assertRaisesRegex(ValueError,'instant_guard'):self.book()
        self.assertFalse(self.path.exists())
    def test_guard_after_queue_prevents_dispatch(self):
        self.book();guard(self.root,day=DAY);self.c.tick(NOW)
        self.assertEqual(len(self.pool.calls),0)
        self.assertEqual(recovery.read(self.path)['reason'],'submission_unknown')
    def test_expiry_without_dispatch_no_late_booking(self):
        self.book();self.c.tick(NOW+timedelta(seconds=301))
        self.assertEqual(len(self.pool.calls),0);self.assertEqual(recovery.read(self.path)['reason'],'expired')
    def test_cancel_queue_and_archive(self):
        self.book();recovery.cancel_instant(self.root,NOW+timedelta(seconds=1),DAY)
        self.c.tick(NOW+timedelta(seconds=2));self.assertEqual(len(self.pool.calls),0)
        with self.assertRaisesRegex(ValueError,'instant_cooldown'):self.book(NOW+timedelta(seconds=30))
        self.book(NOW+timedelta(seconds=62))
        self.assertEqual(len(list((self.root/'attempts').glob('instant-*.lock'))),1)
    def test_cannot_cancel_active(self):
        self.book();self.c.tick(NOW)
        with self.assertRaises(ValueError):recovery.cancel_instant(self.root,NOW,DAY)
    def test_preferences_do_not_change_explicit_queued_request(self):
        self.book(seats='159821')
        self.c.save('owner','Moi','',raw(mode='idle',seat=159822))
        self.c.tick(NOW)
        self.assertEqual(self.pool.calls[0][0][2]['candidate_seats'],(159821,))
    def test_consent_revocation_cancels(self):
        self.book();self.c.save('owner','Moi','',raw(mode='idle',consent_reviewed=False))
        self.c.tick(NOW)
        self.assertEqual(len(self.pool.calls),0);self.assertEqual(recovery.read(self.path)['reason'],'configuration_changed')
    def test_calendar_single_booking_ui(self):
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.c,'owner','planning','csrf',selected_day=DAY).decode()
        self.assertIn('Réserver maintenant',html);self.assertIn('name="action" value="book_now"',html)
        self.assertNotIn('datetime-local',html);self.assertNotIn('name="action" value="job"',html)
        self.assertIn('Préremplir le calendrier',html)
        self.book()
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.c,'owner','planning','csrf',selected_day=DAY).decode()
        self.assertIn('En attente de lancement',html);self.assertIn('name="action" value="cancel_now"',html)
        self.assertNotIn('name="action" value="book_now"',html)
    def test_calendar_and_home_visible_code(self):
        guard(self.root,day=DAY,state='confirmed')
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'VISIBLE123')
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.c,'owner','planning','csrf',selected_day=DAY).decode()
            home=dashboard_v1.render(self.store,self.c,'owner','home','csrf').decode()
        self.assertIn('VISIBLE123',html);self.assertIn('VISIBLE123',home)
        self.assertNotIn('name="action" value="book_now"',html)
    def test_immediate_near_scheduled_opening_is_refused(self):
        self.store.save('owner','Moi','',raw(thursday=True))
        # Book on another day when the owner's weekly opening is imminent
        with self.assertRaisesRegex(ValueError,'schedule_near'):
            self.book(NOW.replace(hour=20,minute=59,second=40)-timedelta(days=5),day='2026-12-12')

class OwnHoldTests(unittest.TestCase):
    def test_current_or_previous_cart_may_explain_reserved_slot(self):
        cfg=accounts.validate(raw())
        day=date.fromisoformat(DAY)
        for previous in ('none','same_cycle','durable','other_seat'):
            events=[]
            current=cfg
            if previous=='same_cycle':events.append({'test':'selected_slot','date':DAY,'seat_id':159820})
            if previous=='durable':current={**cfg,'recovery_cart_seats':(159820,)}
            if previous=='other_seat':current={**cfg,'recovery_cart_seats':(159821,)}
            rows=[{'start':DAY+'T08:00:00','end':DAY+'T08:30:00','state':'reserved'}]
            with patch.object(engine,'post_json',return_value={}),patch.object(engine,'available',return_value={}),patch.object(engine,'grid_diagnostics',return_value=rows),tempfile.TemporaryDirectory() as d:
                haos.choose_interval(current,day,MagicMock(),events)
                outcome=haos.cycle_outcome(events,Path(d),day)
                self.assertEqual(outcome,'hold_unverified' if previous in ('same_cycle','durable') else 'occupied')
    def test_journal_preserves_possible_cart_holds_and_no_replay_after_final(self):
        cfg=accounts.validate(raw());opening=NOW
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);path=root/'attempts'/'test.lock'
            recovery.initial(path,cfg,opening,NOW)
            row=recovery.finish(path,root,'hold_unverified',NOW,cart_seats=[159820])
            self.assertEqual(row['state'],'waiting');self.assertEqual(row['cart_seats'],[159820])
            recovery.begin(path,row,NOW+timedelta(seconds=30))
            guard(root,day=row['intent']['date'])
            self.assertEqual(recovery.finish(path,root,'hold_unverified',NOW+timedelta(seconds=31))['reason'],'submission_unknown')

if __name__=='__main__':unittest.main()
