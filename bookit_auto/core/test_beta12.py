"""Availability watch: deterministic unit and integration tests; no live requests."""
from datetime import datetime,date,timedelta
from pathlib import Path
import tempfile,unittest
from unittest.mock import patch,MagicMock
import app,accounts,availability_v1,configuration,coordinator,dashboard_v1,engine,recovery,watch_v1,report_web
from test_v1 import raw,FakePool,guard

NOW=datetime(2026,12,16,7,0,tzinfo=configuration.TZ)
DAY='2026-12-16'

class WatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=accounts.Store(self.root);self.store.save('owner','Moi','',raw(mode='idle',favorites=['159821','159822']))
        self.pool=FakePool();self.c=coordinator.Coordinator(self.store,self.pool)
    def tearDown(self):self.tmp.cleanup()
    def cfg(self):return accounts.validate(self.store.list()[0]['raw'])
    def start(self,now=NOW,day=DAY,earliest='08:00',latest='10:00',end='12:00',seats=''):
        return self.c.start_watch('owner',day,earliest,latest,end,seats,now,opening='06:30')
    def result(self,row,reason='found',seat=159821,start='08:30'):
        return {'id':row['id'],'scan':row['scans'],'reason':reason,'seat':seat,'start':start,'states':[{'seat':seat,'state':'free' if reason=='found' else 'unknown'}]}
    def clock_tick(self,now,mono):
        with patch.object(coordinator.time,'monotonic',return_value=mono):self.c.tick(now)
    def test_scans_and_booking_use_same_date_guard(self):
        self.start();self.clock_tick(NOW,1000)
        args,f=self.pool.calls[0];self.assertEqual(args[1],'watch');self.assertEqual(args[2],{})
        row=watch_v1.read(self.root);self.assertEqual(row['scans'],1)
        f.set_result(self.result(row));self.clock_tick(NOW+timedelta(seconds=5),1005)
        self.assertEqual(len(self.pool.calls),2)
        args,f=self.pool.calls[1];self.assertEqual(args[1],'booking')
        self.assertEqual(args[2]['candidate_seats'],(159821,159822))
        self.assertTrue(args[2]['watch_booking'])
        self.assertEqual(watch_v1.read(self.root)['state'],'booking')
        guard(self.root,day=DAY,state='confirmed',seat=159821)
        f.set_result('confirmed');self.clock_tick(NOW+timedelta(seconds=8),1008)
        self.assertEqual(watch_v1.read(self.root)['reason'],'confirmed')
        self.clock_tick(NOW+timedelta(hours=1),4600);self.assertEqual(len(self.pool.calls),2)
        reports=list((self.root/'reports').glob('*.json'))
        self.assertGreaterEqual(len(reports),3)
        self.assertTrue(all(report_web.summarize(report_web.read_report(p))['kind']=='ok' for p in reports))
    def test_next_check_only_after_half_hour(self):
        self.start();self.clock_tick(NOW,1000);row=watch_v1.read(self.root)
        self.pool.calls[0][1].set_result(self.result(row,'no_match'))
        self.clock_tick(NOW+timedelta(seconds=5),1005)
        self.assertEqual(watch_v1.read(self.root)['next_at'],NOW.replace(minute=30).isoformat())
        self.clock_tick(NOW.replace(minute=29),2740);self.assertEqual(len(self.pool.calls),1)
        self.clock_tick(NOW.replace(minute=30),2800);self.assertEqual(len(self.pool.calls),2)
    def test_tomorrow_no_initial_check_then_start_on_target_day(self):
        self.start(day='2026-12-17');self.clock_tick(NOW,1000)
        row=watch_v1.read(self.root);self.assertEqual(row['next_at'],(NOW+timedelta(days=1)).isoformat())
        self.clock_tick(NOW+timedelta(hours=5),19000);self.assertEqual(len(self.pool.calls),0)
        self.clock_tick(NOW+timedelta(days=1),87400);self.assertEqual(len(self.pool.calls),1)
    def test_refusal_stops_no_booking(self):
        self.start();self.clock_tick(NOW,1000);row=watch_v1.read(self.root)
        self.pool.calls[0][1].set_result(self.result(row,'server_refused'));self.clock_tick(NOW+timedelta(seconds=1),1001)
        self.assertEqual(watch_v1.read(self.root)['reason'],'server_refused')
        self.clock_tick(NOW+timedelta(hours=1),4600);self.assertEqual(len(self.pool.calls),1)
    def test_stop_during_read_only_scan_discards_result(self):
        self.start();self.clock_tick(NOW,1000);row=watch_v1.read(self.root)
        self.c.stop_watch('owner',DAY,NOW);self.pool.calls[0][1].set_result(self.result(row));self.clock_tick(NOW+timedelta(seconds=5),1005)
        self.assertEqual(len(self.pool.calls),1);self.assertEqual(watch_v1.read(self.root)['reason'],'cancelled')
        self.assertFalse((self.root/'attempts'/'instant.lock').exists())
    def test_old_submission_after_scan_allows_new_watch_booking(self):
        self.start();self.clock_tick(NOW,1000);row=watch_v1.read(self.root)
        guard(self.root,day=DAY)
        self.pool.calls[0][1].set_result(self.result(row));self.clock_tick(NOW+timedelta(seconds=1),1001)
        self.assertEqual(watch_v1.read(self.root)['reason'],'found');self.assertEqual(watch_v1.read(self.root)['state'],'booking');self.assertEqual(len(self.pool.calls),2)
    def test_validation_duplicate_and_invalid_date(self):
        for kw in [{'latest':'12:00'},{'earliest':'11:00'},{'latest':'06:00'},{'day':'2026-12-21'},{'seats':'159820,159820'}]:
            with self.assertRaises(ValueError):self.start(**kw)
        self.start()
        with self.assertRaises(ValueError):self.start()
        with self.assertRaisesRegex(ValueError,'watch_exists'):self.c.book_now('owner',DAY,'08:00','12:00',now=NOW)
    def test_global_throttle_and_priority(self):
        friend=self.store.save('','Pote','',raw('friend',159823,mode='idle'))
        self.start();self.c.start_watch(friend,DAY,'08:00','10:00','12:00',now=NOW,opening='06:30')
        self.clock_tick(NOW,1000);self.assertEqual(len(self.pool.calls),1)
        self.assertEqual(self.pool.calls[0][0][3],self.root)
        self.pool.calls[0][1].set_result(self.result(watch_v1.read(self.root),'no_match'))
        self.clock_tick(NOW+timedelta(seconds=30),1030);self.assertEqual(len(self.pool.calls),1)
        self.clock_tick(NOW+timedelta(seconds=60),1060);self.assertEqual(len(self.pool.calls),2)
        self.assertEqual(self.pool.calls[1][0][3],self.store.root_for(friend))
    def test_restart_recovers_queued_intent(self):
        row=self.start();row=watch_v1.begin(self.root,row,NOW)
        recovery.queue_instant(self.cfg(),self.root,NOW,DAY,'08:30','12:00','159821',watch_id=row['id'],watch_scan=row['scans'])
        self.c=coordinator.Coordinator(accounts.Store(self.root),self.pool)
        self.clock_tick(NOW+timedelta(seconds=1),1001)
        self.assertEqual(self.pool.calls[0][0][1],'booking')
        self.assertEqual(watch_v1.read(self.root)['booking_rounds'],1)
    def test_after_occupied_booking_waits_for_next_scan(self):
        self.start();self.clock_tick(NOW,1000);row=watch_v1.read(self.root)
        self.pool.calls[0][1].set_result(self.result(row));self.clock_tick(NOW+timedelta(seconds=5),1005)
        self.pool.calls[1][1].set_result('occupied');self.clock_tick(NOW+timedelta(seconds=10),1010)
        self.assertEqual(watch_v1.read(self.root)['state'],'waiting')
        self.clock_tick(NOW.replace(minute=31),2860);self.assertEqual(self.pool.calls[2][0][1],'watch')
    def test_scan_worker_crash_does_not_replay_reads_immediately(self):
        self.start();self.clock_tick(NOW,1000)
        self.c=coordinator.Coordinator(accounts.Store(self.root),FakePool())
        self.clock_tick(NOW+timedelta(seconds=1),1001)
        self.assertEqual(watch_v1.read(self.root)['reason'],'unknown');self.assertEqual(len(self.c.pool.calls),0)
    def test_expired_watch_never_scans(self):
        self.start();self.clock_tick(NOW.replace(hour=10,minute=30),13600)
        self.assertEqual(len(self.pool.calls),0);self.assertEqual(watch_v1.read(self.root)['reason'],'expired')
    def test_delayed_result_cannot_book_an_elapsed_slot(self):
        self.start();self.clock_tick(NOW,1000);row=watch_v1.read(self.root)
        self.pool.calls[0][1].set_result(self.result(row,start='08:30'))
        self.clock_tick(NOW.replace(hour=9),8200)
        self.assertEqual(len(self.pool.calls),1)
        self.assertEqual(watch_v1.read(self.root)['reason'],'booking_failed')
    def test_retry_after_blocks_other_accounts(self):
        friend=self.store.save('','Pote','',raw('friend',159823,mode='idle'))
        self.start();self.c.start_watch(friend,DAY,'08:00','10:00','12:00',now=NOW,opening='06:30')
        self.clock_tick(NOW,1000);row=watch_v1.read(self.root)
        result=self.result(row,'server_refused');result['pause_until']=(NOW+timedelta(hours=1)).isoformat()
        self.pool.calls[0][1].set_result(result);self.clock_tick(NOW+timedelta(seconds=5),1005)
        self.clock_tick(NOW+timedelta(minutes=31),2860)
        self.assertEqual(len(self.pool.calls),1)
        self.clock_tick(NOW+timedelta(hours=1),4600)
        self.assertEqual(len(self.pool.calls),2)
    def test_no_scan_near_daily_opening(self):
        now=NOW.replace(hour=20,minute=57)
        # Thursday opening: target Monday, weekly default enabled.
        self.store.save('owner','Moi','',raw(mode='schedule',booking_days_ahead=4,wednesday=False,thursday=False,sunday=True))
        self.start(now=now,day='2026-12-17')
        self.clock_tick(now,1000);self.assertEqual(len(self.pool.calls),0)
    def test_calendar_and_home(self):
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.c,'owner','planning','csrf',selected_day=DAY).decode()
        self.assertIn('Surveiller une place libre',html);self.assertIn('Début au plus tard',html)
        self.start()
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.c,'owner','planning','csrf',selected_day=DAY).decode()
            home=dashboard_v1.render(self.store,self.c,'owner','home','csrf').decode()
        self.assertIn('Surveillance active',html);self.assertIn('Arrêter la surveillance',html)
        self.assertIn('Surveillance active',home);self.assertNotIn('name="action" value="book_now"',html)
    def test_scan_prefers_first_full_flexible_interval(self):
        row=watch_v1.begin(self.root,self.start(),NOW)
        def slots(seat):
            start=datetime.fromisoformat(DAY+'T09:00') if seat==159820 else datetime.fromisoformat(DAY+'T08:00')
            return {start+timedelta(minutes=30*i):(start+timedelta(minutes=30*(i+1)),'fake') for i in range((12-start.hour)*2)}
        with patch.object(availability_v1,'probe',side_effect=lambda s,seat,d:slots(seat)) as probe:
            result=watch_v1.scan(row,[159820,159821],NOW,MagicMock())
        self.assertEqual((result['seat'],result['start']),(159820,'09:00'))
        probe.assert_called_once()
    def test_incomplete_interval_tries_next_and_stops_on_server_refusal(self):
        row=watch_v1.begin(self.root,self.start(),NOW)
        with patch.object(availability_v1,'probe',side_effect=[{},availability_v1.ProbeRefused('refusal')]) as probe:
            result=watch_v1.scan(row,[159820,159821,159822],NOW,MagicMock())
        self.assertEqual(result['reason'],'server_refused');self.assertEqual(probe.call_count,2)
    def test_read_only_probe_respects_retry_after(self):
        session=MagicMock();original=app.IDS.copy()
        response=MagicMock(status_code=429,headers={'Retry-After':'60'})
        session.get.return_value=response
        with self.assertRaises(availability_v1.ProbeRefused):availability_v1.probe(session,159820,date.fromisoformat(DAY))
        session.post.assert_not_called();self.assertEqual(app.IDS,original)

if __name__=='__main__':unittest.main()
