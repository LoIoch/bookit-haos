"""Offline standalone-checkout tests; synthetic identities, no real codes or requests."""
import json,tempfile,unittest
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
import requests
import accounts,booking_history as history,checkout,configuration,coordinator,dashboard_v1,mail_v1,mqtt_v1,report_web,checkin
from persistence import atomic
from test_v1 import FakePool,raw,guard
from test_beta21 import response

NOW=datetime(2026,12,22,18,11,tzinfo=configuration.TZ)
DAY=NOW.date().isoformat()
CODE='DUMMY23'
SEAT=159821
PAGE='<form id="s-lc-checkout-form">'+''.join('<input name="'+f+'">' for f in ('latitude','longitude','email','code'))+'</form><script>var springyPage = {isCheckOutRestrictionEnabled: 0};</script>'
def payload(seat=SEAT,start='11:00',stamp='18:11 mardi 22 décembre 2026'):
    return {'html':'<dl class="dl-horizontal"><dt>Nom / Courriel:</dt><dd>Private Example / example@example.invalid</dd><dt>Heure de début:</dt><dd>'+start+'</dd></dl><a id="s-lc-main-book-again-link" href="/seat/'+str(seat)+'">Réserver à nouveau</a><a id="s-lc-main-booking-link" href="/r/new">Nouvelle réservation</a>','time':stamp}

class CheckoutTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.store=accounts.Store(self.root);self.store.save('owner','Moi','',raw(mode='idle'))
        guard(self.root,day=DAY,state='confirmed',seat=SEAT,start='11:00',end='22:00')
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),CODE.encode())
        self.coord=coordinator.Coordinator(self.store,FakePool())
        self.session=Mock()
        self.session.get.return_value=response(PAGE)
        self.session.post.return_value=response(json.dumps(payload()))
    def row(self):return history.read(self.root,day=DAY)[0]
    def perform(self):
        events=[];result=checkout.perform(self.root,self.row(),NOW,events,self.session)
        return result,events
    def test_exact_capture_shape_checks(self):
        self.assertTrue(checkout.form_verified(response(PAGE)))
        self.assertFalse(checkout.form_verified(response(PAGE.replace(': 0',': 1'))))
        self.assertFalse(checkout.form_verified(response(PAGE.replace('name="code"','name="other"'))))
        self.assertEqual(checkout.response_state(200,payload(),self.row()),'confirmed')
        for data in (payload(seat=159822),payload(start='12:00'),payload(stamp='18:11 mercredi 23 décembre 2026'),{'html':'<p>Merci</p>','time':'18:11 mardi 22 décembre 2026'}, {'isEmailRequired':True}):
            self.assertNotEqual(checkout.response_state(200,data,self.row()),'confirmed')
    def test_success_and_durable_no_replay(self):
        result,events=self.perform()
        self.assertEqual(result,'confirmed')
        self.assertTrue(history.released(self.root,self.row()))
        self.assertFalse(history.cancelled(self.root,self.row()))
        self.assertEqual(history.checkout_state(self.root,self.row()),'confirmed')
        self.assertTrue(history.checkin_blocked(self.root,self.row()))
        self.assertEqual(self.session.post.call_args.kwargs['data'],{'latitude':'','longitude':'','email':'','code':CODE})
        self.assertEqual(self.session.post.call_args.args,(checkout.URL,))
        self.assertFalse(self.session.post.call_args.kwargs['allow_redirects'])
        self.assertNotIn(CODE,json.dumps(events));self.assertNotIn('example@example.invalid',json.dumps(events))
        self.assertNotIn(CODE,history.checkout_path(self.root,self.row()).read_text())
        self.assertEqual(self.perform()[0],'preflight_failed')
        self.assertEqual(self.session.post.call_count,1)
        self.assertFalse(history.satisfies(self.root,DAY,'11:00','22:00',(SEAT,)))
    def test_claim_written_before_network_and_unknown_never_replayed(self):
        def fail(*args,**kwargs):
            self.assertEqual(history.checkout_state(self.root,self.row()),'sending')
            raise requests.Timeout()
        self.session.post.side_effect=fail
        result,events=self.perform()
        self.assertEqual(result,'unknown')
        self.assertFalse(history.released(self.root,self.row()))
        self.assertTrue(history.checkin_blocked(self.root,self.row()))
        self.assertEqual(self.perform()[0],'preflight_failed')
        self.assertEqual(self.session.post.call_count,1)
        report={'mode':'checkout','events':events+[{'test':'checkout_result','result':'unknown'}],'complete':True}
        self.assertEqual(report_web.summarize(report)['kind'],'warn')
        self.assertEqual(report_web.summarize(report)['execution'],'Check-out')
    def test_get_restriction_or_bad_form_no_post(self):
        self.session.get.return_value=response(PAGE.replace(': 0',': 1'))
        self.assertEqual(self.perform()[0],'preflight_failed')
        self.session.post.assert_not_called()
        self.assertIsNone(history.checkout_state(self.root,self.row()))
    def test_email_required_explicit_no_release(self):
        self.session.post.return_value=response(json.dumps({'isEmailRequired':True}))
        self.assertEqual(self.perform()[0],'email_required')
        self.assertFalse(history.released(self.root,self.row()))
        self.assertTrue(history.checkin_blocked(self.root,self.row()))
    def test_ineligible_future_expired_or_missing_code(self):
        row=self.row()
        self.assertFalse(checkout.eligible(self.root,row,NOW-timedelta(days=1)))
        self.assertFalse(checkout.eligible(self.root,row,NOW+timedelta(days=1)))
        self.assertFalse(checkout.eligible(self.root,{**row,'checkin_code':''},NOW))
    def test_new_reservation_same_day_independent(self):
        self.perform()
        record=dict(date=DAY,start='18:30',end='22:00',seat_id=159823,state='confirmed',lid=878)
        p=history.record_attempt(self.root/'bookings',record)
        r=history.by_day(self.root,history.read(self.root))[DAY]
        self.assertEqual(r['booking_id'],p.stem);self.assertFalse(history.released(self.root,r))
        self.assertTrue(history.released(self.root,next(r for r in history.read(self.root) if r['booking_id']==DAY)))
    def test_explicit_ui_and_dispatch(self):
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.coord,'owner','planning','token',selected_day=DAY).decode()
        self.assertIn('Libérer cette place (check-out)',html)
        f={'action':'checkout_booking','account':'owner','date':DAY,'booking_id':DAY}
        with self.assertRaisesRegex(ValueError,'checkout_unavailable'):dashboard_v1.mutate(self.store,self.coord,f)
        with patch.object(coordinator,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            self.assertEqual(dashboard_v1.mutate(self.store,self.coord,{**f,'confirm_checkout':'1'}),('owner','planning'))
        self.assertEqual(self.coord.pool.calls[0][0][1],'checkout')
        with self.assertRaisesRegex(ValueError,'account_busy'):self.coord.checkout_booking('owner',DAY,NOW)
    def test_duplicate_code_cross_accounts_not_dispatched(self):
        friend=self.store.save('','Ami','',raw('friend',159823,mode='idle'))
        other=self.store.root_for(friend)
        guard(other,day=DAY,state='confirmed',seat=159823,start='11:00',end='22:00')
        atomic(other/'checkin_codes'/(DAY+'.txt'),CODE.encode())
        with self.assertRaisesRegex(ValueError,'checkout_unavailable'):self.coord.checkout_booking('owner',DAY,NOW)
        self.assertFalse(self.coord.pool.calls)
    def test_checked_out_visible_and_historical_code_preserved(self):
        self.perform()
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.coord,'owner','planning','token',selected_day=DAY).decode()
        self.assertIn('Libérée (check-out)',html);self.assertIn(CODE,html)
        self.assertNotIn('name="action" value="checkout_booking"',html)
        msg=list(mqtt_v1.messages(self.store.list()[0],self.root,NOW))
        self.assertIn(('bookit_auto/owner/state','Libérée (check-out)',False),msg)
    def test_crash_marker_blocks_checkin_and_checkout(self):
        history.checkout_path(self.root,self.row()).parent.mkdir()
        history.checkout_path(self.root,self.row()).write_text('invalid')
        self.assertTrue(history.checkin_blocked(self.root,self.row()))
        self.assertFalse(checkout.eligible(self.root,self.row(),NOW))
        self.assertFalse(history.released(self.root,self.row()))
