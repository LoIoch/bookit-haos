import json, tempfile, unittest
from datetime import datetime, date, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock, PropertyMock
from requests.cookies import RequestsCookieJar, create_cookie
import app, engine, haos, job_plan, booking_history, report_web, telemetry, university_auth

class V070(unittest.TestCase):
    now=datetime(2026,12,9,10,tzinfo=haos.TZ)
    def job(self,**changes):
        return dict(at='2026-12-09 10:00',date='2026-12-10',start='09:00',end='18:00',seats='159820, https://bookit.lib.uliege.be/seat/171974',**{}) | changes
    def cfg(self,**changes):
        return haos.options(dict(mode='schedule',username='u',password='p',scheduled_jobs=[self.job()])|changes)
    def test_schedule_without_recurrence(self):
        cfg=self.cfg();self.assertEqual(cfg['days'],set());j=cfg['jobs'][0]
        self.assertEqual(j['seats'],(159820,171974));self.assertEqual(j['day'],date(2026,12,10));self.assertEqual(j['at'],self.now)
    def test_invalid_schedule(self):
        for row in [self.job(at='2026-12-09 25:00'),self.job(date='2026-12-14'),self.job(date='2026-12-13'),self.job(date='2026-12-09',start='09:00'),self.job(seats='159820,159820'),self.job(seats='https://evil.invalid/seat/1'),self.job(at='2026-03-29 02:30',date='2026-03-30'),self.job(seats=','.join(str(i) for i in range(1,102)))]:
            with self.subTest(row=row),self.assertRaises(ValueError):job_plan.parse([row],haos.TZ)
    def test_long_legacy_job_list(self):
        seats=tuple(range(1,101));row=self.job(seats=" , ".join(map(str,seats[:50]))+" "+" ".join(map(str,seats[50:])))
        self.assertEqual(job_plan.parse([row],haos.TZ)[0]["seats"],seats)
    def test_job_at_21_j4(self):
        self.assertEqual(job_plan.parse([self.job(at='2026-12-09 21:00',date='2026-12-13')],haos.TZ)[0]['at'].hour,21)
    def test_job_seconds_preserve_legacy_guard_and_opening(self):
        old=job_plan.parse([self.job(at='2026-12-09 21:00',date='2026-12-13')],haos.TZ)[0]
        zero=job_plan.parse([self.job(at='2026-12-09 21:00:00',date='2026-12-13')],haos.TZ)[0]
        later=job_plan.parse([self.job(at='2026-12-09 21:00:01',date='2026-12-13')],haos.TZ)[0]
        self.assertEqual(old['id'],zero['id']);self.assertEqual(later['at'].second,1)
        with self.assertRaises(ValueError):job_plan.parse([self.job(at='2026-12-09 20:59:59',date='2026-12-13')],haos.TZ)
    def test_duplicate_jobs(self):
        with self.assertRaises(ValueError):job_plan.parse([self.job(),self.job()],haos.TZ)
    def test_job_claim_and_expiry(self):
        cfg=self.cfg();j=cfg['jobs'][0]
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.assertEqual(job_plan.active(self.now,cfg,root),j);self.assertIsNone(job_plan.active(self.now.replace(minute=1),cfg,root))
            self.assertTrue(haos.claim(job_plan.guard(root,j)));self.assertIsNone(job_plan.active(self.now,cfg,root));self.assertEqual(job_plan.state(self.now,root,j),'Exécuté — voir rapport')
    def test_history_does_not_block_job(self):
        cfg=self.cfg();j=cfg['jobs'][0]
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'bookings';p.mkdir();(p/'2026-12-10.json').write_text('{}');self.assertEqual(job_plan.active(self.now,cfg,root),j)
    def test_job_config_does_not_change_base(self):
        cfg=self.cfg();m=job_plan.configuration(cfg,cfg['jobs'][0]);self.assertEqual(m['candidate_seats'],(159820,171974));self.assertNotIn('manual_day',cfg);self.assertEqual(haos.interval_for(m['manual_day'],m),(time(9),time(18)))
    def exercise_candidates(self,scenario):
        # Dates are safely in the future relative to the test process's wall clock.
        cfg=self.cfg();cfg=job_plan.configuration(cfg,cfg['jobs'][0]);cfg['manual_day']=date(2099,12,10)
        start=datetime(2099,12,10,9);end=datetime(2099,12,10,18);events=[];seen=[]
        def page(method,url,*args,**kw):
            seat=int(url.rsplit('/',1)[1]);return SimpleNamespace(url=url,text=f'<script>var a={{seatId:{seat},eid:10407,gid:2839,lid:878}}</script>')
        def grid(cfg,day,transport,events,opening):
            seen.append(cfg['ids']['seat_id'])
            if scenario=='limit':raise engine.LimitStop('limit')
            if scenario=='first' or len(seen)>1 and scenario!='none':return {},start,end
            return None
        with tempfile.TemporaryDirectory() as d,patch.object(haos.diag,'MemoryClient'),patch.object(haos.diag,'attach_trace'),patch.object(haos,'prepare_login',return_value=(MagicMock(),None)),patch.object(haos,'is_signed_in',return_value=True),patch.object(haos.diag,'BookitDryRun') as transport,patch.object(haos.Cache,'save',return_value=0),patch.object(haos,'choose_interval',side_effect=grid),patch.object(engine,'prepare') as cart,patch.object(engine,'auth_start'),patch.object(app,'auth'),patch.object(engine,'checkout_data'),patch.object(haos.reservation,'submit_once') as submit:
            transport.return_value.call.side_effect=page
            haos.perform(cfg,Path(d),events,self.now,True)
            return seen,cart.call_count,submit.call_count,events
    def test_fallback_only_before_cart(self):
        seen,cart,submit,ev=self.exercise_candidates('second');self.assertEqual(seen,[159820,171974]);self.assertEqual((cart,submit),(1,1));self.assertEqual(next(x for x in ev if x.get('test')=='selected_slot')['seat_id'],171974)
    def test_first_free_stops(self):
        seen,cart,submit,events=self.exercise_candidates('first')
        self.assertEqual((seen,cart,submit),([159820],1,1))
        self.assertEqual([e['seat_id'] for e in events if e.get('test')=='seat_discovery'],[159820])
    def test_no_free_no_cart(self):
        self.assertEqual(self.exercise_candidates('none')[:3],([159820,171974],0,0))
    def test_limit_no_fallback(self):
        self.assertEqual(self.exercise_candidates('limit')[:3],([159820],0,0))
    def test_history_and_codes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'bookings';folder.mkdir();row={'date':'2026-12-10','start':'09:00','end':'18:00','seat_id':159820,'state':'confirmed'};p=folder/'2026-12-10.json';p.write_text(json.dumps(row))
            form={'csrf':['dummy'],'date':['2026-12-10'],'code':['Example123']};self.assertEqual(booking_history.set_code(root,form),'code_saved');self.assertEqual(booking_history.read(root)[0]['checkin_code'],'Example123');self.assertEqual((root/'checkin_codes'/'2026-12-10.txt').stat().st_mode&0o777,0o600);self.assertNotIn('Example123',p.read_text());self.assertNotIn('Example123',json.dumps(haos.public_status(self.cfg(),root)))
            with self.assertRaises(ValueError):booking_history.set_code(root,{**form,'date':['2026-12-11']})
            with self.assertRaises(ValueError):booking_history.set_code(root,{**form,'date':['../options']})
            self.assertEqual(booking_history.set_code(root,{**form,'code':['']}),'code_saved');self.assertEqual(booking_history.read(root)[0]['checkin_code'],'')
            p.write_text(json.dumps({**row,'state':'submitted_or_unknown'}))
            with self.assertRaises(ValueError):booking_history.set_code(root,form)
    def test_sso_portal_return_and_no_unicast(self):
        client=MagicMock();login=SimpleNamespace(url='https://idp.uliege.be/simplesaml/module.php/core/loginuserpass',text='<html><form method="post"><input name="username"><input type="password" name="password"></form></html>',status_code=200)
        relay=SimpleNamespace(url=login.url,status_code=200,text='<html><form method="post" action="https://my.uliege.be/mellon/postResponse"><input type="hidden" name="SAMLResponse" value="test-only"></form></html>')
        done=SimpleNamespace(url='https://my.uliege.be/accueil/',status_code=200,text='<html><body>Accueil</body></html>');client.get.return_value=login;client.request.side_effect=[relay,done]
        r,f=university_auth.prepare_login(client);self.assertIs(university_auth.complete_login(client,r,f,'test','secret'),done);client.get.assert_called_once_with('https://my.uliege.be/accueil/');self.assertEqual(client.request.call_count,2);self.assertEqual(client.request.call_args_list[1].args[1],'https://my.uliege.be/mellon/postResponse')
    def test_wrong_ldap_destination(self):
        client=MagicMock();client.get.return_value=SimpleNamespace(url='https://idp.uliege.be/login',status_code=200,text='<html><form method="post" action="https://evil.invalid"><input name="username"><input type="password" name="password"></form></html>')
        with self.assertRaises(university_auth.AuthError):university_auth.prepare_login(client)
        client.request.assert_not_called()
    def test_no_second_password(self):
        client=MagicMock();login=SimpleNamespace(url='https://idp.uliege.be/login',text='<html><form method="post"><input name="username"><input type="password" name="password"></form></html>',status_code=200);client.get.return_value=login;client.request.return_value=login
        r,f=university_auth.prepare_login(client)
        with self.assertRaises(university_auth.AuthError):university_auth.complete_login(client,r,f,'u','p')
        client.request.assert_called_once()
    def test_trace_does_not_read_body(self):
        r=MagicMock();r.url='https://my.uliege.be/accueil/';r.headers={'Content-Type':'text/html'};r.status_code=200;r.request.method='GET';r.request.headers={};type(r).content=PropertyMock(side_effect=AssertionError('body read'));type(r).text=PropertyMock(side_effect=AssertionError('body read'))
        self.assertEqual(telemetry.trace_response(r)['kind'],'html')
    def test_buffer_defers_report_even_at_confirmation(self):
        with tempfile.TemporaryDirectory() as d:
            ev=haos.PersistentEvents(Path(d),self.now,True,10);ev.append({'test':'start'})
            with patch.object(ev,'write',wraps=ev.write) as w:
                for _ in range(20):ev.append({'test':'http_step'})
                w.assert_not_called();ev.append({'test':'booking_confirmation','result':'sending_once'});w.assert_not_called()
                self.assertFalse(ev.path.exists())
                ev.finish();w.assert_called_once_with(True)
            doc=json.loads(ev.path.read_text());self.assertTrue(doc['complete']);self.assertEqual(len(doc['events']),22);self.assertEqual(doc['checkpoint_count'],0)
    def test_dashboard_contains_jobs(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);status=haos.public_status(self.cfg(),root);html=report_web.dashboard(root,status,'csrf').decode();self.assertIn('Programmations ponctuelles',html);self.assertIn('159820 → 171974',html)

if __name__=='__main__':unittest.main()
