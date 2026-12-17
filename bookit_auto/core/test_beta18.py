"""Regressions for valid opening/closing bounds vs genuine missing or occupied slots."""
import tempfile,unittest
from datetime import datetime,date,time,timedelta
from pathlib import Path
from unittest.mock import patch,MagicMock
import accounts,app,configuration,engine,haos,recovery,report_web
from test_v1 import raw

DAY=date(2026,12,21)
OPENING=datetime(2026,12,17,21,0,1,tzinfo=configuration.TZ)
SEAT=159888
IDS={'seat_id':SEAT,'eid':10407,'gid':2839,'lid':878}
def at(h,m=0):return datetime.combine(DAY,time(h,m))

def grid(seat=SEAT,first=at(8,30),last=at(22),reserved=(),pending=(),unknown=(),missing=()):
    rows=[]
    while first<last:
        a,b=first,first+timedelta(minutes=30)
        if a not in missing:
            row={'itemId':seat,'start':a.isoformat(),'end':b.isoformat(),'checksum':'test'}
            if a in reserved:row['className']='s-lc-eq-checkout'
            if a in pending:row['className']='s-lc-eq-pending'
            if a in unknown:row['className']='unexpected'
            rows.append(row)
        first=b
    return {'slots':rows,'bookings':[],'windowEnd':False,'isPreCreatedBooking':False}

class OpeningBoundsTests(unittest.TestCase):
    def setUp(self):
        self.original=app.IDS.copy();app.configure_seat(IDS)
    def tearDown(self):
        if len(self.original)==4:app.configure_seat(self.original)
        else:app.select_seat(self.original['seat_id'])
    def cfg(self,start='08:00',end='22:00',**extras):
        return {**accounts.validate(raw(seat=SEAT,start=start,end=end)),**extras}
    def choose(self,grids,cfg=None,opening=None):
        events=[]
        with patch.object(engine,'post_json',side_effect=grids) as post,patch.object(haos.clock,'sleep') as sleep,patch.object(haos,'datetime',wraps=datetime) as clk:
            clk.now.return_value=OPENING
            out=haos.choose_interval(cfg or self.cfg(),DAY,MagicMock(),events,opening)
        return out,events,post.call_count,sleep.call_count
    def test_exact_incident_dec17_corrected_without_extra_queries(self):
        out,events,n,s=self.choose([grid()],opening=OPENING)
        self.assertEqual(out[1:],(at(8,30),at(22)))
        self.assertEqual((n,s),(1,0))
        adj=next(x for x in events if x['test']=='interval_adjusted')
        self.assertEqual((adj['requested_start'],adj['start'],adj['end']),('08:00','08:30','22:00'))
    def test_adjust_end_and_both_bounds(self):
        out,_,_,_=self.choose([grid(last=at(20))],self.cfg(end='23:00'))
        self.assertEqual(out[1:],(at(8,30),at(20)))
    def test_never_trim_occupied_pending_or_unknown_boundary(self):
        for state in ('reserved','pending','unknown'):
            for slot in (at(8,30),at(21,30)):
                with self.subTest(state=state,slot=slot):
                    out,events,_,_=self.choose([grid(**{state:(slot,)})])
                    self.assertIsNone(out)
                    self.assertFalse(any(e['test']=='interval_adjusted' for e in events))
    def test_never_trim_incomplete_contradictory_grid(self):
        incomplete=grid(missing=(at(10),))
        duplicate=grid();duplicate['slots'].append(duplicate['slots'][0])
        for response in (incomplete,duplicate,{'slots':[]}):
            out,events,_,_=self.choose([response])
            self.assertIsNone(out);self.assertFalse(any(e['test']=='interval_adjusted' for e in events))
    def test_exact_valid_interval_not_changed(self):
        out,events,_,_=self.choose([grid()],self.cfg(start='09:00',end='19:00'))
        self.assertEqual(out[1:],(at(9),at(19)))
        self.assertFalse(any(e['test']=='interval_adjusted' for e in events))
    def test_fresh_grid_reconsiders_original_intent(self):
        out,events,n,s=self.choose([grid(unknown=(at(8,30),)),grid(first=at(8))],opening=OPENING)
        self.assertEqual(out[1:],(at(8),at(22)));self.assertEqual((n,s),(2,1))
        self.assertFalse(any(e['test']=='interval_adjusted' for e in events))
    def test_outside_grid_explicit_outcome_no_restarts(self):
        out,events,n,s=self.choose([grid()],self.cfg(start='07:00',end='08:00'),opening=OPENING)
        self.assertIsNone(out);self.assertEqual((n,s),(1,0))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(haos.cycle_outcome(events,Path(d),DAY,[SEAT]),'outside_hours')
        self.assertIn('outside_hours',recovery.RESULTS);self.assertNotIn('outside_hours',recovery.RETRYABLE)
    def test_surveillance_keeps_exact_interval(self):
        out,events,_,_=self.choose([grid()],self.cfg(watch_booking=True))
        self.assertIsNone(out);self.assertFalse(any(e['test']=='interval_adjusted' for e in events))
    def test_occupied_primary_goes_directly_to_backup_and_honors_hours(self):
        backup=159889
        cfg=self.cfg(candidate_seats=(SEAT,backup))
        events=[]
        with patch.object(engine,'post_json',side_effect=[grid(reserved=(at(9),)),grid(seat=backup)]) as post,patch.object(engine,'prepare',return_value={'cart':'ok'}) as cart,patch.object(haos.clock,'sleep') as sleep:
            found=haos.prepare_candidates(cfg,DAY,MagicMock(),events,[IDS,{**IDS,'seat_id':backup}],True,OPENING)
        self.assertEqual(found[0]['ids']['seat_id'],backup);self.assertEqual(found[2:],(at(8,30),at(22)))
        self.assertEqual(post.call_count,2);sleep.assert_not_called();cart.assert_called_once()
        self.assertEqual(cart.call_args.args[-2:],(at(8,30),at(22)))
        self.assertEqual([x['seat_id'] for x in events if x['test']=='candidate_seat'],[SEAT,backup])
        events.append({'test':'booking_result','result':'confirmed'})
        summary=report_web.summarize({'mode':'schedule','complete':True,'events':events})
        self.assertIn('horaire ajusté',summary['label']);self.assertEqual(summary['incidents'],[])
        self.assertEqual(summary['adjustment']['requested_start'],'08:00')
