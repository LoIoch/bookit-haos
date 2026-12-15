import unittest,tempfile,json
from datetime import datetime,date,timedelta,time
from pathlib import Path
from unittest.mock import patch,MagicMock
from types import SimpleNamespace
import haos,scheduling,report_web,engine,app

class SchedulingTest(unittest.TestCase):
    def config(self,**changes):
        return haos.options({**{'username':'dummy','password':'dummy','mode':'schedule','monday':True,'saturday':True,'sunday':True,'start':'10:00','end':'12:00','saturday_start':'10:00','saturday_end':'12:00'},**changes})
    def now(self,day=8,hour=21,minute=0,second=0):return datetime(2026,12,day,hour,minute,second,tzinfo=haos.TZ)
    def test_j4_and_preserved_settings(self):
        c=self.config(days_ahead=3)
        self.assertEqual(c['offset'],4);self.assertEqual(c['days'],{1,6,7});self.assertEqual(haos.target_for(self.now(),c),date(2026,12,12))
        self.assertEqual(haos.target_for(self.now(9),c),date(2026,12,13))
        self.assertEqual(haos.interval_for(date(2026,12,13),c),(time(9),time(18)))
        self.assertEqual(self.config(booking_days_ahead=1)['offset'],1)
    def test_preparation_and_late_window(self):
        c=self.config();opening=self.now()
        for sec,expected in [(-31,None),(-30,opening),(-1,opening),(0,opening),(59,opening),(60,None)]:
            self.assertEqual(scheduling.active_opening(opening+timedelta(seconds=sec),c),expected)
        self.assertIsNone(scheduling.active_opening(self.now(12),c))
    def test_trigger_to_the_second(self):
        c=self.config(trigger='21:00:01');opening=self.now(second=1)
        self.assertEqual(c['trigger'],time(21,0,1))
        self.assertEqual(scheduling.active_opening(opening-timedelta(seconds=30),c),opening)
        self.assertIsNone(scheduling.active_opening(opening-timedelta(seconds=31),c))
        self.assertFalse(haos.due(opening-timedelta(seconds=1),c))
        self.assertTrue(haos.due(opening,c))
        for trigger in ('21:00:60','21:00:1','21:00:01.5'):
            with self.assertRaises(ValueError):self.config(trigger=trigger)
    def test_midnight_and_dst(self):
        c=self.config(trigger='00:00');self.assertEqual(scheduling.active_opening(self.now(7,23,59,45),c),self.now(8,0))
        self.assertIsNone(scheduling.opening_on(date(2026,3,29),time(2,30),haos.TZ))
        self.assertEqual(scheduling.opening_on(date(2026,10,25),time(2,30),haos.TZ).fold,0)
    def test_wait_never_early(self):
        opening=self.now();state=[opening-timedelta(seconds=2),0.0];sleeps=[]
        def sleep(s):sleeps.append(s);state[0]+=timedelta(seconds=s);state[1]+=s
        self.assertTrue(scheduling.wait_open(opening,lambda:state[0],sleep,lambda:state[1]));self.assertEqual(sum(sleeps),2)
        self.assertFalse(scheduling.wait_open(opening,lambda:opening+timedelta(seconds=60)))
    def test_clock_goes_backward(self):
        opening=self.now();elapsed=[0.0]
        self.assertFalse(scheduling.wait_open(opening,lambda:opening-timedelta(seconds=60),lambda s:elapsed.__setitem__(0,elapsed[0]+s),lambda:elapsed[0]))
    def test_retry_rules(self):
        a=datetime(2026,12,12,10);b=datetime(2026,12,12,12)
        self.assertTrue(scheduling.may_retry([],a,b))
        self.assertTrue(scheduling.may_retry([{'state':'unknown','start':a.isoformat(),'end':b.isoformat()}],a,b))
        for state in ('reserved','pending'):
            self.assertFalse(scheduling.may_retry([{'state':state,'start':a.isoformat(),'end':b.isoformat()}],a,b))
        self.assertTrue(scheduling.retry_allowed(self.now(),self.now()+timedelta(seconds=2),3))
        self.assertFalse(scheduling.retry_allowed(self.now(),self.now()+timedelta(seconds=18),3))
    def choose(self,rows,slots,live=True,responses=None):
        day=date(2026,12,12);opening=self.now();c=self.config();ev=[]
        with patch.object(engine,'post_json',return_value={}) as q,patch.object(engine,'available',side_effect=slots),patch.object(engine,'grid_diagnostics',side_effect=rows),patch.object(engine,'grid_params',return_value={}),patch.object(scheduling,'retry_allowed',return_value=True),patch.object(haos.clock,'sleep') as sleep:
            out=haos.choose_interval(c,day,MagicMock(),ev,opening if live else None)
            return out,q.call_count,sleep.call_count,ev
    def test_retry_then_success(self):
        a=datetime(2026,12,12,10);b=datetime(2026,12,12,12)
        out,n,s,ev=self.choose([[],[]],[{},{a:(b,'x')}]);self.assertEqual(n,2);self.assertEqual(s,1);self.assertEqual(out[1:],(a,b))
    def test_retry_bounded_and_diagnostic_once(self):
        out,n,s,ev=self.choose([[],[],[]],[{},{},{}]);self.assertIsNone(out);self.assertEqual((n,s),(3,2));self.assertEqual([x['delay_seconds'] for x in ev if x.get('test')=='grid_retry'],[1,2])
        out,n,s,ev=self.choose([[]],[{}],False);self.assertEqual((n,s),(1,0))
    def test_reserved_stops(self):
        row={'state':'reserved','start':'2026-12-12T10:00:00','end':'2026-12-12T10:30:00'}
        out,n,s,ev=self.choose([[row]],[{}]);self.assertEqual((n,s),(1,0));self.assertIsNone(out)
    def test_explicit_error_no_retry(self):
        with patch.object(engine,'post_json',return_value={'limitIssues':True}) as q,patch.object(engine,'grid_params',return_value={}):
            with self.assertRaises(engine.LimitStop):haos.choose_interval(self.config(),date(2026,12,12),MagicMock(),[],self.now())
            self.assertEqual(q.call_count,1)
    def test_upcoming_skips_claims(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c=self.config();self.assertEqual(scheduling.upcoming(self.now(),c,root)[0],self.now())
            self.assertTrue(haos.claim(root/'attempts'/'2026-12-08.lock'))
            self.assertEqual(scheduling.upcoming(self.now(),c,root)[0],self.now(9))
    def test_dashboard_unknown_no_false_success(self):
        r={'complete':False,'mode':'schedule','events':[{'test':'bookit_checkout_ready','result':'success'},{'test':'booking_confirmation','result':'sending_once'}]}
        self.assertEqual(report_web.summarize(r)['kind'],'warn')
        r['events'].append({'test':'booking_result','result':'confirmed'});self.assertEqual(report_web.summarize(r)['kind'],'ok')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);html=report_web.dashboard(root,{'mode':'idle','version':'0.6.0','seat_id':'<script>','days':[]}).decode()
            self.assertIn('&lt;script&gt;',html);self.assertNotIn('<script>',html);self.assertIn('En pause',html)
    def test_report_timing(self):
        with tempfile.TemporaryDirectory() as d:
            ev=haos.PersistentEvents(Path(d),self.now(),False,10);ev.append({'test':'safe'});ev.finish()
            saved=json.loads(ev.path.read_text());self.assertIn('duration_ms',saved);self.assertIn('elapsed_ms',saved['events'][0]);self.assertIn('at',saved['events'][0])
    def test_cookies_saved_on_unavailable(self):
        c=self.config();events=[]
        with tempfile.TemporaryDirectory() as d,patch.object(haos.diag,'MemoryClient'),patch.object(haos.diag,'attach_trace'),patch.object(haos,'prepare_login',return_value=(MagicMock(),None)),patch.object(haos,'is_signed_in',return_value=True),patch.object(haos.diag,'BookitDryRun') as transport,patch.object(haos,'choose_interval',return_value=None),patch.object(haos.Cache,'save',return_value=2) as save,patch.object(haos.reservation,'submit_once') as submit:
            transport.return_value.call.return_value=SimpleNamespace(url='https://bookit.lib.uliege.be/seat/159820',text='<script>var a={seatId:159820,eid:10407,gid:2839,lid:878}</script>')
            haos.perform(c,Path(d),events,self.now(),False)
            save.assert_called_once();submit.assert_not_called();self.assertTrue(any(x.get('stage')=='authentication' for x in events))
if __name__=='__main__':unittest.main()
