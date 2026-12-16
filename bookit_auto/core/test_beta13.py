"""Current half-hour availability and immediate check-in wake-ups, no live requests."""
from datetime import datetime,date,timedelta
from pathlib import Path
import tempfile,unittest
from unittest.mock import patch,MagicMock
import accounts,availability_v1,booking_history,checkin,configuration,coordinator,dashboard_v1,haos,mail_v1,recovery,watch_v1
from persistence import atomic
from test_v1 import raw,FakePool,guard

NOW=datetime(2026,12,16,9,1,tzinfo=configuration.TZ)
DAY=NOW.date().isoformat()
START=datetime.combine(NOW.date(),configuration.hm('09:00'))
END=START+timedelta(minutes=30)

class CurrentSlotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=accounts.Store(self.root)
        self.store.save('owner','Moi','',raw(mode='idle',favorites=['159821']))
        self.pool=FakePool();self.c=coordinator.Coordinator(self.store,self.pool)
    def tearDown(self):self.tmp.cleanup()
    def cfg(self):return accounts.validate(self.store.list()[0]['raw'])
    def test_exact_current_slot_watch_accepts_0901_and_0929(self):
        for minute in (1,29):
            with tempfile.TemporaryDirectory() as d:
                root=Path(d);now=NOW.replace(minute=minute)
                row=watch_v1.create(root,self.cfg(),now,DAY,'09:00','09:00','09:30','')
                self.assertTrue(watch_v1.due(row,now));row=watch_v1.begin(root,row,now)
                with patch.object(availability_v1,'probe',return_value={START:(END,'fresh')}):
                    result=watch_v1.scan(row,[159820],now,MagicMock())
                self.assertEqual((result['reason'],result['start']),('found','09:00'))
                row=watch_v1.accept(root,self.cfg(),row,result,now)
                self.assertEqual(row['state'],'booking')
                j=recovery.read(root/'attempts'/'instant.lock')
                self.assertEqual(j['intent']['start'],'09:00')
                self.assertEqual(datetime.fromisoformat(j['deadline']),min(now+timedelta(minutes=5),NOW.replace(minute=30)))
    def test_elapsed_0900_slot_not_requested_at_0930(self):
        now=NOW.replace(minute=30)
        with self.assertRaisesRegex(ValueError,'watch_interval'):
            watch_v1.create(self.root,self.cfg(),now,DAY,'09:00','09:00','09:30','')
        with self.assertRaisesRegex(ValueError,'instant_interval'):
            self.c.book_now('owner',DAY,'09:00','09:30',now=now)
    def test_scan_rejects_elapsed_slot_even_if_grid_incorrectly_offers_it(self):
        row=watch_v1.create(self.root,self.cfg(),NOW,DAY,'09:00','09:30','10:00','')
        row=watch_v1.begin(self.root,row,NOW)
        later=NOW.replace(minute=31)
        slots={START:(END,'old'),END:(END+timedelta(minutes=30),'new')}
        with patch.object(availability_v1,'probe',return_value=slots):
            result=watch_v1.scan(row,[159820],later,MagicMock())
        self.assertEqual(result['start'],'09:30')
    def test_immediate_guard_runs_current_slot_and_preserves_cutoff(self):
        now=NOW.replace(minute=29)
        self.c.book_now('owner',DAY,'09:00','09:30','159820',now=now)
        self.c.tick(now)
        args,_=self.pool.calls[0];cfg=args[2]
        self.assertTrue(cfg['immediate'])
        self.assertFalse(haos.manual_interval_expired(cfg,START,END,now))
        self.assertTrue(haos.manual_interval_expired(cfg,START,END,NOW.replace(minute=30)))
        self.assertTrue(haos.manual_interval_expired({**cfg,'immediate':False},START,END,now))
        self.assertEqual(cfg['recovery_deadline'],NOW.replace(minute=30).isoformat())
    def test_deadline_for_long_booking_is_first_half_hour_not_end(self):
        row=self.c.book_now('owner',DAY,'09:00','17:00',now=NOW.replace(minute=28))
        self.assertEqual(row['deadline'],NOW.replace(minute=30).isoformat())
    def test_checkin_uses_actual_code_and_existing_presence_rules(self):
        now=NOW.replace(minute=29)
        self.store.save('owner','Moi','',raw(auto_checkin=True,location_mode='gps',location_entity='device_tracker.phone'))
        guard(self.root,day=DAY,state='confirmed',seat=159820,start='09:00',end='09:30')
        # A previous check while waiting for the code must not delay the next one.
        self.c.last_check['owner']=1000
        self.store.enqueue('owner',{'kind':'confirmation','day':DAY,'start':'09:00','end':'09:30','label':'ROUGE-059','code':'TEST1','library':'Santé - CHU'})
        with patch.object(coordinator.time,'monotonic',return_value=1000):self.c.tick(now)
        args,f=self.pool.calls[0];self.assertEqual(args[1],'mail')
        mid=args[6][0][0]
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'TEST1')
        f.set_result([(mid,'applied')])
        with patch.object(coordinator.time,'monotonic',return_value=1001):self.c.tick(now+timedelta(seconds=1))
        self.assertEqual(self.pool.calls[1][0][1],'checkin')
        self.assertEqual(self.pool.calls[1][0][2]['location_mode'],'gps')
        self.assertEqual(checkin.eligibility(booking_history.read(self.root)[0],NOW.replace(minute=30)),'expired')

if __name__=='__main__':unittest.main()
