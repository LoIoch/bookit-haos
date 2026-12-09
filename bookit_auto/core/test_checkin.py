from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import checkin, booking_history, report_web

class CheckinTests(TestCase):
    def setUp(self):
        self.row={'date':'2026-12-10','start':'09:00','end':'18:00','seat_id':159820,'state':'confirmed','checkin_code':'TestCode'}
        self.start=datetime(2026,12,10,9,tzinfo=checkin.TZ)
        self.ok={'isCheckIn':True,'html':'<form id="s-lc-checkout-form"></form>','time':'test'}
    def test_window(self):
        self.assertEqual(checkin.window(self.row),(self.start-timedelta(minutes=10),self.start+timedelta(minutes=30)))
    def test_edges(self):
        for delta,state in [(-11,'early'),(-10,'awaiting_presence'),(0,'awaiting_presence'),(30,'awaiting_presence'),(31,'expired')]:
            self.assertEqual(checkin.eligibility(self.row,self.start+timedelta(minutes=delta)),state)
    def test_code_and_confirmation(self):
        self.assertEqual(checkin.eligibility({**self.row,'checkin_code':''},self.start),'missing_code')
        self.assertEqual(checkin.eligibility({**self.row,'state':'submitted_or_unknown'},self.start),'unconfirmed')
        self.assertEqual(checkin.eligibility(self.row,self.start.replace(tzinfo=None)),'invalid')
    def test_success_structure(self):
        self.assertEqual(checkin.response_state(200,self.ok),'confirmed')
        for data in [{},{**self.ok,'isCheckIn':'true'},{**self.ok,'html':'<p>OK</p>'},{**self.ok,'time':''},None]:
            self.assertEqual(checkin.response_state(200,data),'unconfirmed')
        self.assertEqual(checkin.response_state(200,{**self.ok,'isCheckIn':False}),'not_confirmed')
        self.assertEqual(checkin.response_state(400,self.ok),'unconfirmed')
    def test_offline_sim_and_no_mutation(self):
        with TemporaryDirectory() as d:
            root=Path(d);(root/'bookings').mkdir();p=root/'bookings'/'2026-12-10.json';p.write_text(json.dumps({k:v for k,v in self.row.items() if k!='checkin_code'}))
            form={'csrf':['dummy'],'date':['2026-12-10']}
            self.assertEqual(checkin.simulate(root,form),'checkin_sim_missing_code')
            booking_history.set_code(root,{**form,'code':['TestCode']});before={f:f.read_bytes() for f in root.rglob('*') if f.is_file()}
            with patch('requests.sessions.Session.request',side_effect=AssertionError('network forbidden')):
                self.assertEqual(checkin.simulate(root,form),'checkin_sim_ok')
            self.assertEqual(before,{f:f.read_bytes() for f in root.rglob('*') if f.is_file()})
            with self.assertRaises(ValueError):checkin.simulate(root,{**form,'date':['../invalid']})
            html=report_web.dashboard(root,{'now':self.start.isoformat()},'test').decode();self.assertIn('Fenêtre ouverte',html);self.assertIn('Simuler au début',html)
