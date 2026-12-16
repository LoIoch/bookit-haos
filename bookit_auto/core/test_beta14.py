"""Persistent surveillance, bounded bursts and long ordered lists; offline only."""
from datetime import datetime,timedelta
from pathlib import Path
import tempfile,unittest
from unittest.mock import patch,MagicMock
import accounts,availability_v1,configuration,coordinator,dashboard_v1,recovery,seat_resolver,watch_v1,report_web
from test_v1 import raw,FakePool

NOW=datetime(2026,12,16,7,0,tzinfo=configuration.TZ)
DAY='2026-12-18'
WAVE=NOW+timedelta(days=2,hours=1,minutes=30)
IDS=list(range(159821,159852))
LIST=' '.join(map(str,IDS[:10]))+', '+',\n'.join(map(str,IDS[10:]))

class BurstClock:
    def __init__(self):self.t=0;self.sleeps=[]
    def monotonic(self):return self.t
    def sleep(self,s):self.sleeps.append(s);self.t+=s

class WatchPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.store=accounts.Store(self.root);self.store.save('owner','Moi','',raw(mode='idle'))
        self.pool=FakePool();self.c=coordinator.Coordinator(self.store,self.pool)
    def tearDown(self):self.temp.cleanup()
    def cfg(self):return accounts.validate(self.store.list()[0]['raw'])
    def create(self):
        return self.c.start_watch('owner',DAY,'12:00','13:00','17:00',LIST,NOW,opening='08:00')
    def tick(self,t,mono):
        with patch.object(coordinator.time,'monotonic',return_value=mono):self.c.tick(t)
    def render(self,tab,now=NOW):
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=now
            return dashboard_v1.render(self.store,self.c,'owner',tab,'csrf',selected_day=DAY).decode()
    def test_long_list_persists_without_future_queries(self):
        row=self.create()
        self.assertEqual(row['seats'],IDS);self.assertEqual(watch_v1.read(self.root),row)
        self.assertEqual(row['next_at'],WAVE.isoformat())
        self.c=coordinator.Coordinator(accounts.Store(self.root),self.pool)
        self.tick(NOW,1000);self.tick(WAVE-timedelta(seconds=1),179000)
        self.assertEqual(len(self.pool.calls),0)
        self.tick(WAVE,179001)
        self.assertEqual(self.pool.calls[0][0][1],'watch')
        self.assertEqual(self.pool.calls[0][0][6][1],tuple(IDS))
    def test_calendar_home_and_diagnostics_future_and_terminal(self):
        self.create()
        for tab in ('planning','home','diagnostics'):
            self.assertIn('Surveillance programmée',self.render(tab))
        self.assertIn('Modifier la surveillance',self.render('planning'))
        self.assertIn('31 place(s)',self.render('diagnostics'))
        self.assertIn('programmation enregistrée',self.render('diagnostics'))
        self.c.stop_watch('owner',DAY,NOW)
        self.assertIn('Surveillance terminée',self.render('planning'))
        self.assertIn('Surveillance arrêtée',self.render('diagnostics'))
    def test_edit_preserves_id_and_changes_first_wave(self):
        old=self.create()
        new=self.c.update_watch('owner',DAY,'11:00','14:00','18:00','159850 159849','09:00',NOW+timedelta(minutes=1))
        self.assertEqual(new['id'],old['id'])
        self.assertEqual(new['created_at'],old['created_at'])
        self.assertEqual(new['next_at'],(WAVE+timedelta(hours=1)).isoformat())
        self.assertEqual(watch_v1.read(self.root)['seats'],[159850,159849])
        self.assertIn('modification enregistrée',self.render('diagnostics'))
        self.tick(WAVE,180000);self.assertEqual(len(self.pool.calls),0)
    def test_large_favorites_and_instant_journal(self):
        self.store.save('owner','Moi','',raw(mode='idle',favorites=list(map(str,IDS))))
        self.assertEqual(self.cfg()['candidate_seats'],(159820,*IDS))
        j=self.c.book_now('owner',DAY,'12:00','17:00',LIST,NOW)
        self.assertEqual(j['intent']['seats'],IDS)
        self.assertEqual(recovery.read(self.root/'attempts'/'instant.lock')['intent']['seats'],IDS)
    def test_invalid_list_does_not_replace_saved_watch(self):
        row=self.create()
        for invalid in ('123, 123','123 invalid',' '.join(map(str,range(1,102)))):
            with self.assertRaises(ValueError):
                self.c.update_watch('owner',DAY,'12:00','13:00','17:00',invalid,'08:00',NOW)
            self.assertEqual(watch_v1.read(self.root),row)
    def test_migrate_old_future_watch_no_immediate_network(self):
        row=self.create();row.pop('opening');row['next_at']=NOW.isoformat()
        watch_v1.write(self.root,row)
        self.tick(NOW,1000)
        self.assertEqual(len(self.pool.calls),0)
        self.assertEqual(watch_v1.read(self.root)['next_at'],WAVE.isoformat())
    def test_five_passes_over_all_31_ids_and_schedule(self):
        row=watch_v1.begin(self.root,self.create(),WAVE)
        clock=BurstClock()
        with patch.object(availability_v1,'probe',return_value={}) as probe:
            result=watch_v1.scan_burst(row,IDS,WAVE,MagicMock(),sleep=clock.sleep,monotonic=clock.monotonic)
        self.assertEqual(clock.sleeps,[5,5,5,5]);self.assertEqual(result['passes'],5)
        self.assertEqual([x.args[1] for x in probe.call_args_list],IDS*5)
        self.assertEqual(row['next_at'],(WAVE+timedelta(minutes=30)).isoformat())
        watch_v1.scan_report(self.root,row,result,WAVE)
        reports=[report_web.read_report(p) for p in (self.root/'reports').glob('*.json')]
        scan=next(e for r in reports for e in r['events'] if e['test']=='watch_scan')
        self.assertEqual(len(scan['observations']),5)
        self.assertEqual(len(scan['observations'][4]['states']),31)
    def test_burst_stops_at_selected_31st_seat(self):
        row=watch_v1.begin(self.root,self.create(),WAVE)
        clock=BurstClock()
        start=datetime.fromisoformat(DAY+'T12:00')
        slots={start+timedelta(minutes=30*i):(start+timedelta(minutes=30*(i+1)),'fake') for i in range(10)}
        with patch.object(availability_v1,'probe',side_effect=lambda s,seat,d,**kw:slots if seat==IDS[-1] else {}) as probe:
            result=watch_v1.scan_burst(row,IDS,WAVE,MagicMock(),sleep=clock.sleep,monotonic=clock.monotonic)
        self.assertEqual(result['seat'],IDS[-1]);self.assertEqual(probe.call_count,31);self.assertEqual(clock.sleeps,[])
        current=watch_v1.accept(self.root,self.cfg(),row,result,WAVE)
        self.assertEqual(current['state'],'booking')
        self.assertEqual(recovery.read(self.root/'attempts'/'instant.lock')['intent']['seats'],[IDS[-1]])
    def test_refusal_and_slow_burst_are_bounded(self):
        row=watch_v1.begin(self.root,self.create(),WAVE);clock=BurstClock()
        with patch.object(availability_v1,'probe',side_effect=availability_v1.ProbeRefused('refusal','60')) as probe:
            r=watch_v1.scan_burst(row,IDS,WAVE,MagicMock(),sleep=clock.sleep,monotonic=clock.monotonic)
        self.assertEqual(r['reason'],'server_refused');self.assertEqual(probe.call_count,1)
        def slow(*args,**kwargs):clock.t+=60;return {}
        with patch.object(availability_v1,'probe',side_effect=slow) as probe:
            r=watch_v1.scan_burst(row,IDS,WAVE,MagicMock(),sleep=clock.sleep,monotonic=clock.monotonic)
        self.assertEqual(r['reason'],'partial');self.assertEqual(probe.call_count,2)
    def test_metadata_cache_reuses_only_verified_identity(self):
        s=MagicMock()
        s.get.return_value=MagicMock(status_code=200,headers={},content=b'page')
        s.post.return_value=MagicMock(status_code=200,headers={},content=b'{}');s.post.return_value.json.return_value={}
        ids={'seat_id':159821,'eid':1,'gid':2,'lid':3};cache={}
        with patch.object(seat_resolver,'detect',return_value=(ids,{})),patch.object(availability_v1.engine,'available',return_value={}):
            availability_v1.probe(s,159821,NOW.date(),metadata_cache=cache)
            availability_v1.probe(s,159821,NOW.date(),metadata_cache=cache)
        self.assertEqual(s.get.call_count,1);self.assertEqual(s.post.call_count,2)

if __name__=='__main__':unittest.main()
