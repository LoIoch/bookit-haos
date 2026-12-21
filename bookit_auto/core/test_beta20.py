"""Regression coverage for independent reservation records and deterministic intents."""
import json, tempfile, unittest
from pathlib import Path
from unittest.mock import Mock
from datetime import date, datetime
import requests
import app, booking_history as history, checkin, mail_v1, reservation, recovery
from persistence import atomic
from test_v1 import DAY, guard, payload

class IndependentBookings(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.directory=self.root/'bookings'
        self.day=date.fromisoformat(DAY)
        self.start=datetime.combine(self.day,datetime.strptime('08:00','%H:%M').time())
        self.end=self.start.replace(hour=22)
        self.session=Mock()
        self.session.request.return_value.status_code=200
        self.session.request.return_value.json.return_value='<div class="s-lc-eq-success-title">OK</div>'
        self.oldids=app.IDS.copy()
    def tearDown(self):
        app.configure_seat(self.oldids);self.tmp.cleanup()
    def submit(self,seat=159821,op='a'*24):
        app.configure_seat(dict(seat_id=seat,eid=10407,gid=2839,lid=878))
        events=[]
        reservation.submit_once(self.session,self.day,self.start,self.end,[('returnUrl','/seat/'+str(seat)),('logoutUrl','logout'),('session','1')],events,ask=lambda _: 'RESERVER',directory=self.directory,operation_id=op)
        return events
    def test_preserve_legacy_record_code_and_cancellation(self):
        guard(self.root,state='confirmed')
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'OLD')
        old=history.read(self.root)[0]
        atomic(history.cancellation_path(self.root,old),b'{"state":"cancelled_mail"}')
        first=history.booking_path(self.root,old).read_bytes()
        self.submit()
        rows=history.read(self.root)
        self.assertEqual(len(rows),2)
        new=next(r for r in rows if r['seat_id']==159821)
        self.assertEqual(history.booking_path(self.root,old).read_bytes(),first)
        self.assertTrue(history.cancelled(self.root,old));self.assertFalse(history.cancelled(self.root,new))
        self.assertEqual(history.read_code(self.root,DAY),'OLD')
        self.assertEqual(history.set_code(self.root,{'csrf':['x'],'date':[DAY],'booking_id':[new['booking_id']],'code':['NEW']}),'code_saved')
        self.assertEqual(history.read_code(self.root,new['booking_id']),'NEW')
        self.assertNotEqual(checkin.state_file(self.root,old),checkin.state_file(self.root,new))
        self.assertTrue(history.satisfies(self.root,self.day,'08:00','22:00',[159821]))
        self.assertFalse(history.satisfies(self.root,self.day,'08:00','22:00',[159820]))
    def test_refusal_does_not_change_previous_confirmed_record(self):
        guard(self.root,state='confirmed')
        self.session.request.return_value.json.return_value={'limitIssues':['synthetic refusal']}
        events=self.submit()
        self.assertEqual(events[-1]['result'],'refused')
        self.assertEqual(len(history.read(self.root)),1)
        self.assertEqual(recovery.submission_outcome(self.root,{'intent':{'date':DAY},'operation_id':'a'*24}),'refused')
        self.assertEqual(recovery.submission_outcome(self.root,{'intent':{'date':DAY},'operation_id':'b'*24}),None)
    def test_uncertain_operation_remains_independent(self):
        self.session.request.side_effect=requests.ReadTimeout()
        self.submit(op='a'*24)
        self.session.request.side_effect=None
        self.submit(op='b'*24)
        self.assertEqual(self.session.request.call_count,2)
        for op,state in [('a'*24,'submission_unknown'),('b'*24,'confirmed'),('c'*24,None)]:
            self.assertEqual(recovery.submission_outcome(self.root,{'intent':{'date':DAY},'operation_id':op}),state)
    def test_mail_ambiguous_same_place_does_not_apply_to_new_record(self):
        guard(self.root,state='confirmed',seat=159820)
        self.submit(159820)
        self.assertEqual(mail_v1.reconcile(self.root,payload()),'review')
        msg=payload();msg['kind']='no_show';msg['code']=''
        self.assertEqual(mail_v1.reconcile(self.root,msg),'review')
        self.assertEqual(len(list((self.root/'cancellations').glob('*.json'))),0)
    def test_known_code_matches_version_without_overwriting_other(self):
        guard(self.root,state='confirmed',seat=159820)
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'TEST1')
        self.submit(159820)
        self.assertEqual(mail_v1.reconcile(self.root,payload()),'applied')
        rows=history.read(self.root)
        self.assertEqual([r['checkin_code'] for r in rows if r['booking_id']!=DAY],[''])
    def test_valid_history_other_day_not_flagged(self):
        guard(self.root,state='confirmed')
        guard(self.root,day='2026-12-15',state='confirmed')
        self.assertEqual(history.invalid_guards(self.root,history.read(self.root,day=DAY)),[])

if __name__=='__main__':unittest.main()
