"""Offline regression tests for 0.8.0. No production HTTP requests."""
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import re
import http.client
import requests
import app, booking_history, checkin, haos, mail_import, persistence, report_web, reservation, scheduling


class Reliability(TestCase):
    now = datetime(2026, 12, 9, 21, tzinfo=haos.TZ)

    def config(self):
        return haos.options({'mode':'schedule','username':'u','password':'p','sunday':True})

    def test_recurring_does_not_starve_other_work_after_claim(self):
        with TemporaryDirectory() as d:
            root=Path(d);cfg=self.config()
            self.assertEqual(scheduling.active_opening(self.now,cfg,root),self.now)
            self.assertTrue(persistence.claim(scheduling.guard(root,self.now)))
            self.assertIsNone(scheduling.active_opening(self.now,cfg,root))

    def test_unreadable_history_does_not_block_recurring_claim(self):
        with TemporaryDirectory() as d:
            root=Path(d);cfg=self.config()
            guard=root/'bookings'/'2026-12-13.json'
            persistence.claim(guard,b'broken data')
            self.assertEqual(scheduling.active_opening(self.now,cfg,root),self.now)
            self.assertFalse(scheduling.guard(root,self.now).exists())

    def test_atomic_claim_concurrent_and_private(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'nested'/'claim'; results=[]
            threads=[Thread(target=lambda i=i:results.append(persistence.claim(path,str(i).encode()))) for i in range(12)]
            for t in threads:t.start()
            for t in threads:t.join()
            self.assertEqual(results.count(True),1)
            self.assertEqual(results.count(False),11)
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertIn(path.read_text(),[str(i) for i in range(12)])
            self.assertEqual(list(path.parent.iterdir()),[path])

    def test_failed_directory_sync_leaves_claim_and_no_post(self):
        with TemporaryDirectory() as d:
            root=Path(d);session=Mock();events=[]
            app.configure_seat(dict(seat_id=159820,eid=10407,gid=2839,lid=878))
            day=self.now.date();start=self.now.replace(tzinfo=None);end=start.replace(hour=22)
            payload=[('returnUrl','/seat/159820'),('logoutUrl','logout'),('session','1')]
            with patch('persistence.sync_directory',side_effect=OSError('synthetic')):
                with self.assertRaises(OSError):reservation.submit_once(session,day,start,end,payload,events,ask=lambda _: 'RESERVER',directory=root)
            self.assertTrue((root/(day.isoformat()+'.json')).exists());session.request.assert_not_called()
            session.request.return_value.status_code=200
            session.request.return_value.json.return_value='<div class="s-lc-eq-success-title">OK</div>'
            reservation.submit_once(session,day,start,end,payload,events,ask=lambda _: 'RESERVER',directory=root)
            session.request.assert_called_once()
            self.assertEqual(len(list(root.glob('*.json'))),2)

    def test_new_intent_after_lost_response_keeps_both_records(self):
        with TemporaryDirectory() as d:
            root=Path(d);session=Mock();session.request.side_effect=requests.Timeout();events=[]
            app.configure_seat(dict(seat_id=159820,eid=10407,gid=2839,lid=878))
            day=self.now.date();start=self.now.replace(tzinfo=None);end=start.replace(hour=22)
            payload=[('returnUrl','/seat/159820'),('logoutUrl','logout'),('session','1')]
            for _ in range(2):reservation.submit_once(session,day,start,end,payload,events,ask=lambda _: 'RESERVER',directory=root)
            self.assertEqual(session.request.call_count,2)
            self.assertEqual(len(list(root.glob('*.json'))),2)
            self.assertEqual(json.loads((root/(day.isoformat()+'.json')).read_text())['state'],'submitted_or_unknown')

    def test_corrupt_code_does_not_hide_booking(self):
        with TemporaryDirectory() as d:
            root=Path(d);day='2026-12-13'
            persistence.atomic(root/'bookings'/(day+'.json'),json.dumps(dict(date=day,start='09:00',end='18:00',seat_id=159820,state='confirmed',lid=878)).encode())
            persistence.atomic(root/'checkin_codes'/(day+'.txt'),b'\xff')
            self.assertEqual(booking_history.read(root)[0]['checkin_code'],'')

    def test_broken_symlink_is_still_guard(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'claim';path.symlink_to('absent')
            self.assertTrue(persistence.exists(path));self.assertFalse(persistence.claim(path))

    def test_invalid_options_type(self):
        for data in ([],None,False,{'username':7},{'password':[]}):
            with self.subTest(data=data),self.assertRaises(ValueError):haos.options(data)

    def test_mail_queue_waits_without_overwriting_existing_code(self):
        from test_mail_import import event, row, TODAY
        with TemporaryDirectory() as d:
            root=Path(d);gate=Lock();listener=mail_import.Listener(root,gate)
            obj={'type':'event','id':1,'event':{'event_type':'imap_content','data':event()}}
            with patch('mail_import.datetime') as t:
                t.now.return_value=self.now.replace(day=TODAY.day)
                with gate:
                    listener.handle(obj)
                    self.assertEqual(listener.status()['mail_pending'],1)
                row(root)
                listener.process_pending()
                self.assertEqual(listener.status()['mail_pending'],0)
                self.assertEqual(listener.status()['mail_result'],'imported')
                self.assertNotIn('AB12',repr(listener.status()))
                self.assertEqual(booking_history.read_code(root,'2026-12-13'),'AB12')

    def test_dashboard_actual_selected_interval(self):
        r={'mode':'diagnostic','complete':True,'events':[{'test':'run_started','start':None,'end':None},{'test':'selected_slot','start':'09:00','end':'09:30'},{'test':'bookit_checkout_ready','result':'success'}]}
        self.assertEqual(report_web.summarize(r)['start'],'09:00')

    def test_main_wires_http_callbacks(self):
        with TemporaryDirectory() as d:
            path=Path(d);(path/'options.json').write_text('{}')
            with patch.object(haos,'DATA',path),patch.object(haos.report_web,'start') as start,patch.object(haos.clock,'sleep',side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):haos.main()
                self.assertEqual(len(start.call_args.args),6)
                self.assertTrue(callable(start.call_args.args[-1]))

    def test_ingress_real_http_csrf_and_callback(self):
        # Only the test server substitutes the peer address; production checks the real peer.
        class IngressFixture(ThreadingHTTPServer):
            def get_request(self):
                sock,addr=super().get_request()
                return sock,('172.30.32.2',addr[1])
        with TemporaryDirectory() as d:
            root=Path(d);callback=Mock(return_value='code_saved')
            server=IngressFixture(('127.0.0.1',0),report_web.handler(root,lambda:{'mode':'idle','manual_enabled':True},Mock(),save_code=callback))
            thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
            try:
                conn.request('GET','/');res=conn.getresponse();html=res.read().decode();self.assertEqual(res.status,200)
                self.assertEqual(res.getheader('Cache-Control'),'no-store')
                token=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
                headers={'Content-Type':'application/x-www-form-urlencoded'}
                conn.request('POST','/checkin-code','csrf=bad&date=2026-12-13&code=FAKE',headers);res=conn.getresponse();res.read();self.assertEqual(res.status,403);callback.assert_not_called()
                conn.request('POST','/checkin-code','csrf='+token+'&date=2026-12-13&code=FAKE',headers);res=conn.getresponse();res.read();self.assertEqual(res.status,303);callback.assert_called_once()
                self.assertEqual(res.getheader('Location'),'./?notice=code_saved')
            finally:
                conn.close();server.shutdown();server.server_close();thread.join()

    def test_scheduler_tick_checkin_after_completed_attempt(self):
        with TemporaryDirectory() as d:
            root=Path(d);cfg={**self.config(),'auto_checkin':True};gate=Lock()
            with patch.object(haos,'run_once') as book,patch.object(checkin,'run_due',return_value='no_due_checkin') as ci,patch.object(haos.clock,'monotonic',return_value=100):
                stamp,result=haos.scheduler_tick(cfg,root,gate,0,self.now)
                self.assertIsNone(result);book.assert_called_once();ci.assert_not_called()
                stamp,result=haos.scheduler_tick(cfg,root,gate,stamp,self.now)
                self.assertEqual(result,'no_due_checkin');self.assertEqual(stamp,100);ci.assert_called_once();book.assert_called_once()
                self.assertFalse(gate.locked())

    def test_dst_window_absolute_minutes_and_ambiguous_time(self):
        row=dict(date='2026-03-29',start='03:05',end='05:00',state='confirmed',checkin_code='FAKE')
        opens,closes=checkin.window(row)
        self.assertEqual(opens.strftime('%H:%M'),'01:55')
        self.assertEqual(closes.timestamp()-opens.timestamp(),2400)
        self.assertEqual(checkin.eligibility(row,opens),'awaiting_presence')
        row.update(date='2026-10-25',start='02:30')
        self.assertEqual(checkin.eligibility(row,self.now),'invalid')

    def test_invalid_guard_is_visible_without_releasing(self):
        with TemporaryDirectory() as d:
            root=Path(d);path=root/'bookings'/'2026-12-13.json';persistence.claim(path,b'broken')
            html=report_web.dashboard(root,{'mode':'idle','now':self.now.isoformat()}).decode()
            self.assertIn('Historique illisible',html);self.assertIn('13/12/2026',html);self.assertTrue(path.exists())
