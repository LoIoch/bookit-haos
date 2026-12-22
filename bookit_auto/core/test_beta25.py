"""Offline concurrency, HTTP encoding and complete booking protocol regression."""
import asyncio
import json
import tempfile
import unittest
from datetime import datetime,time,timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
import requests

import accounts, app, async_transport, async_executor, coordinator, diagnostic_bookit, haos, recovery, configuration, dashboard_v1
from test_v1 import raw, FakePool, NOW

class Scenario:
    """Different session and account per script. Nothing accesses a live host."""
    def __init__(self,seat,day,gate=None,shared=None,final='ok'):
        self.seat=seat;self.day=day;self.gate=gate;self.shared=shared
        self.final=final;self.paths=[];self.user='simulated-user-'+str(seat)
        self.password='simulated-password-'+str(seat)
        self.cookie='mock-cookie-'+str(seat);self.session=seat+10000000
        self.start=datetime.combine(day,time(9))
        self.end=self.start+timedelta(hours=1)
        self.ids={'seat_id':seat,'eid':10407,'gid':2839,'lid':878}
        self.cart={'id':seat+1,**self.ids,'start':self.start.isoformat(),'end':(self.start+timedelta(minutes=30)).isoformat(),'checksum':'first-'+str(seat),'options':[self.end.isoformat()],'optionChecksums':['last-'+str(seat)]}
    async def handle(self,req):
        path=req.url.path;host=req.url.host;method=req.method
        self.paths.append((method,host,path))
        await asyncio.sleep(.002)
        def html(text,**headers):return httpx.Response(200,text=text,headers={'Content-Type':'text/html; charset=utf-8',**headers})
        def redirect(target,headers=None):return httpx.Response(302,headers={'Location':target,**(headers or {})})
        def obj(value):return httpx.Response(200,json=value)
        vals=parse_qs(req.content.decode(),keep_blank_values=True) if 'application/x-www-form-urlencoded' in req.headers.get('Content-Type','') else {}
        if host=='my.uliege.be' and path=='/accueil/':
            if 'portal='+self.cookie in req.headers.get('Cookie',''):return html('<html><p>Compte connecté</p></html>')
            return redirect('https://idp.uliege.be/login')
        if host=='idp.uliege.be' and path=='/login':
            if method=='GET':return html('<html><form method="post" action="/login"><input name="username"><input name="password" type="password"><input name="csrf" type="hidden" value="synthetic-csrf"></form></html>')
            assert vals['username']==[self.user] and vals['password']==[self.password]
            return html('<html><form method="post" action="https://my.uliege.be/mellon/postResponse"><input type="hidden" name="SAMLResponse" value="synthetic-saml-'+str(self.seat)+'"></form></html>')
        if host=='my.uliege.be' and path=='/mellon/postResponse':
            assert vals['SAMLResponse']==['synthetic-saml-'+str(self.seat)]
            return redirect('https://my.uliege.be/accueil/',{'Set-Cookie':'portal='+self.cookie+'; Secure; Path=/'})
        if host=='idp-fed.uliege.be' and path=='/simplesaml/consent/accept':
            assert method=='GET'
            if req.url.params.get('yes')=='yes':
                return html('<html><form method="post" action="https://bookit.lib.uliege.be/spaces/auth"><input type="hidden" name="SAMLResponse" value="bookit-saml-'+str(self.seat)+'"></form></html>')
            return html('<html><p>Consentement Bookit</p><form method="get"><input type="hidden" name="state" value="synthetic-state"><input type="submit" name="yes" value="yes"></form><form method="get"><input type="hidden" name="state" value="synthetic-state"><input type="submit" name="no" value="no"></form></html>')
        assert host=='bookit.lib.uliege.be'
        if path=='/seat/'+str(self.seat):
            return html('<html><script>var ids='+json.dumps(self.ids)+'</script></html>',**{'Set-Cookie':'bookit='+self.cookie+'; Secure; Path=/'})
        assert 'bookit='+self.cookie in req.headers.get('Cookie',''), (self.seat,path)
        assert 'portal=' not in req.headers.get('Cookie','')
        if path=='/spaces/availability/grid':
            assert vals['seatId']==[str(self.seat)]
            assert req.headers['Referer'].endswith('/seat/'+str(self.seat))
            if self.gate:
                self.shared['arrived']+=1
                if self.shared['arrived']==self.shared['target']:self.gate.set()
                await asyncio.wait_for(self.gate.wait(),8)
            slots=[]
            for i in range(2):
                start=self.start+timedelta(minutes=30*i)
                slots.append({'itemId':self.seat,'start':start.isoformat(),'end':(start+timedelta(minutes=30)).isoformat(),'checksum':'slot-'+str(self.seat)})
            return obj({'slots':slots})
        if path=='/spaces/availability/booking/add':
            if 'add[seat_id]' in vals:
                assert vals['add[seat_id]']==[str(self.seat)] and vals['add[checksum]']==['slot-'+str(self.seat)]
                return obj({'bookings':[self.cart]})
            assert vals['bookings[0][seat_id]']==[str(self.seat)]
            assert vals['update[checksum]']==['last-'+str(self.seat)]
            return obj({'bookings':[{**self.cart,'end':self.end.isoformat(),'checksum':'updated-'+str(self.seat)}]})
        if path=='/ajax/space/times':
            assert vals['bookings[0][seat_id]']==[str(self.seat)]
            assert vals['bookings[0][checksum]']==['updated-'+str(self.seat)]
            return obj({'redirect':'/spaces/auth'})
        if path=='/spaces/auth':
            if method=='GET':return redirect('https://idp-fed.uliege.be/simplesaml/consent/accept')
            assert vals['SAMLResponse']==['bookit-saml-'+str(self.seat)]
            return html('<html><form method="post" action="/ajax/equipment/checkout"></form><script>var conf={sessionId:'+str(self.session)+',returnUrl:"/seat/'+str(self.seat)+'"}</script></html>')
        if path=='/ajax/equipment/checkout':
            assert method=='POST' and 'multipart/form-data' in req.headers['Content-Type']
            body=req.content.decode()
            assert ('\r\n\r\n/seat/'+str(self.seat)+'\r\n') in body and ('\r\n\r\n'+str(self.session)+'\r\n') in body
            if self.final=='timeout':raise httpx.ReadTimeout('synthetic timeout',request=req)
            if self.final=='limited':return httpx.Response(429,headers={'Retry-After':'60'})
            return obj('<html><div class="s-lc-eq-success-title">OK</div></html>')
        raise AssertionError((method,host,path))

    def config(self):
        return {**accounts.validate(raw(self.user,self.seat,password=self.password,start='09:00',end='10:00')),
                'manual_day':self.day,'manual_interval':(time(9),time(10))}
    def client(self):return diagnostic_bookit.MemoryClient(session=async_transport.AsyncSession(transport=httpx.MockTransport(self.handle)))

class AsyncProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def make_run(self,s,root,live=True):
        # The factory is installed by the test only; the actual native HTTP
        # transport, shared flow, all parsers and persistence are exercised.
        now=datetime.now(configuration.TZ)
        return await haos.run_async(s.config(),root,now,live)
    async def test_full_twelve_overlapping_bookings(self):
        day=datetime.now(configuration.TZ).date()+timedelta(days=4)
        gate=asyncio.Event();shared={'arrived':0,'target':12}
        scenarios=[Scenario(159900+i,day,gate,shared) for i in range(12)]
        clients={s.seat:s for s in scenarios}
        with tempfile.TemporaryDirectory() as d,patch.object(diagnostic_bookit,'async_memory_client',side_effect=lambda:clients[app.context().IDS['seat_id']].client()):
            # The task-local context selects the fixture even if earlier storage work finishes out of order.
            roots=[Path(d)/str(s.seat) for s in scenarios]
            results=await asyncio.wait_for(asyncio.gather(*(self.make_run(s,r) for s,r in zip(scenarios,roots))),15)
            self.assertEqual(results,['confirmed']*12)
            self.assertEqual(shared['arrived'],12)
            for s,r in zip(scenarios,roots):
                report=json.loads((r/'last-report.json').read_text())
                self.assertEqual(len([v for v in s.paths if v[2]=='/ajax/equipment/checkout']),1)
                record=json.loads(next((r/'bookings').glob('*.json')).read_text())
                self.assertEqual(record['seat_id'],s.seat)
                self.assertEqual(record['state'],'confirmed')
                self.assertNotIn(s.password,json.dumps(report));self.assertNotIn(s.cookie,json.dumps(report))
                self.assertTrue(any(e.get('test')=='consent_accepted' for e in report['events']))
                self.assertTrue(any(e.get('test')=='booking_backend' and e.get('backend')=='async_http' for e in report['events']))
                self.assertTrue(any(e.get('kind')=='http_exchange' and e.get('url',{}).get('path')=='/ajax/equipment/checkout' for e in report['events']))
    async def test_timeout_after_submission_is_unknown(self):
        await self.check_final('timeout','submission_unknown','submitted_or_unknown')
    async def test_rate_limit_is_not_replayed(self):
        await self.check_final('limited','refused','refused')
    async def check_final(self,final,expected,state):
        s=Scenario(159921,datetime.now(configuration.TZ).date()+timedelta(days=4),final=final)
        with tempfile.TemporaryDirectory() as d,patch.object(diagnostic_bookit,'async_memory_client',side_effect=s.client):
            root=Path(d);self.assertEqual(await self.make_run(s,root),expected)
            self.assertEqual(json.loads(next((root/'bookings').glob('*.json')).read_text())['state'],state)
            self.assertEqual(sum(p[2]=='/ajax/equipment/checkout' for p in s.paths),1)
    async def test_diagnostic_never_submits(self):
        s=Scenario(159922,datetime.now(configuration.TZ).date()+timedelta(days=4))
        with tempfile.TemporaryDirectory() as d,patch.object(diagnostic_bookit,'async_memory_client',side_effect=s.client):
            root=Path(d);await self.make_run(s,root,False)
            self.assertFalse((root/'bookings').exists())
            events=json.loads((root/'last-report.json').read_text())['events']
            self.assertTrue(any(e.get('test')=='bookit_checkout_ready' for e in events))
    async def test_context_isolated_from_legacy_global_and_other_tasks(self):
        old=app.IDS.copy();gate=asyncio.Event();ready=[]
        async def task(seat):
            with app.isolated_seat():
                app.select_seat(seat);ready.append(seat)
                if len(ready)==2:gate.set()
                await gate.wait()
                return app.context().IDS['seat_id']
        self.assertEqual(await asyncio.gather(task(159900),task(159901)),[159900,159901])
        self.assertEqual(app.IDS,old)
    async def test_wait_open_is_non_blocking_and_not_early(self):
        import scheduling
        opening=datetime.now(configuration.TZ)+timedelta(seconds=.07)
        ticker=[]
        async def other():
            await asyncio.sleep(.01);ticker.append(datetime.now(configuration.TZ))
        result,_=await asyncio.gather(scheduling.wait_open._async_flow(opening,lambda:datetime.now(configuration.TZ)),other())
        self.assertTrue(result);self.assertLess(ticker[0],opening);self.assertGreaterEqual(datetime.now(configuration.TZ),opening)
    async def test_transient_preparation_error_retries_with_fresh_grid(self):
        class Temporary(Scenario):
            async def handle(self,req):
                if req.url.path=='/spaces/availability/grid' and not getattr(self,'failed',False):
                    self.failed=True;self.paths.append((req.method,req.url.host,req.url.path))
                    return httpx.Response(502,text='synthetic failure')
                return await super().handle(req)
        s=Temporary(159923,datetime.now(configuration.TZ).date()+timedelta(days=4))
        with tempfile.TemporaryDirectory() as d,patch.object(diagnostic_bookit,'async_memory_client',side_effect=s.client):
            root=Path(d);self.assertEqual(await self.make_run(s,root),'confirmed')
            events=json.loads((root/'last-report.json').read_text())['events']
            self.assertTrue(any(e.get('test')=='preparation_retry' for e in events))
            self.assertEqual(sum(p[2]=='/spaces/availability/grid' for p in s.paths),2)
            self.assertEqual(sum(p[2]=='/ajax/equipment/checkout' for p in s.paths),1)
    async def test_transport_timeout_is_requests_exception(self):
        async def fail(req):raise httpx.ConnectTimeout('test',request=req)
        session=async_transport.AsyncSession(transport=httpx.MockTransport(fail))
        try:
            with self.assertRaises(requests.Timeout):await session.request('GET','https://bookit.lib.uliege.be/')
        finally:await session.close()

class CapacityTests(unittest.TestCase):
    def test_default_and_persisted_limit(self):
        with tempfile.TemporaryDirectory() as d:
            s=accounts.Store(Path(d));self.assertEqual(s.booking_concurrency(),4)
            for bad in (0,13,True,'3.5','x'):
                with self.assertRaises(ValueError):s.set_booking_concurrency(bad)
            s.set_booking_concurrency('12')
            self.assertEqual(accounts.Store(Path(d)).booking_concurrency(),12)
            c=coordinator.Coordinator(s,FakePool())
            self.assertIn('Nombre maximal d’opérations',dashboard_v1.render(s,c,'owner','settings','csrf').decode())
            self.assertEqual(dashboard_v1.mutate(s,c,{'action':'booking_concurrency','account':'owner','concurrency':'8'}),('owner','settings'))
            self.assertEqual(s.booking_concurrency(),8)
    def test_scheduler_admits_twelve_and_caps_at_four_default(self):
        for limit in (4,12):
            with tempfile.TemporaryDirectory() as d:
                s=accounts.Store(Path(d));s.save('owner','Owner','',raw('owner',159901))
                for i in range(2,13):s.save('',f'Friend{i:02}','',raw('user'+str(i),159900+i))
                s.set_booking_concurrency(limit)
                pool=FakePool();c=coordinator.Coordinator(s,pool);c.tick(NOW)
                self.assertEqual(len(pool.calls),limit)
                self.assertEqual(len(c.active),limit)
                self.assertTrue(all(call[0][2]['dispatch_diagnostic']['concurrency_limit']==limit for call in pool.calls))
    def test_production_coordinator_routes_real_immediate_intent_to_async(self):
        now=datetime.now(configuration.TZ);day=now.date()+timedelta(days=1)
        scenario=Scenario(159924,day)
        with tempfile.TemporaryDirectory() as d,patch.object(diagnostic_bookit,'async_memory_client',side_effect=scenario.client):
            root=Path(d);store=accounts.Store(root)
            store.save('owner','Owner','',raw(scenario.user,scenario.seat,password=scenario.password,mode='idle'))
            c=coordinator.Coordinator(store)
            try:
                c.book_now('owner',day.isoformat(),'09:00','10:00',now=now)
                c.tick(now)
                future,kind,_=c.active['owner'];self.assertEqual(kind,'booking')
                self.assertEqual(future.result(10),'confirmed')
                c.tick(datetime.now(configuration.TZ))
                self.assertEqual(c.results['owner'],'booking:confirmed')
                report=json.loads((root/'last-report.json').read_text())
                dispatch=next(e for e in report['events'] if e.get('test')=='worker_dispatch')
                self.assertEqual(dispatch['booking_backend'],'async_http')
                journal=next(recovery.read(p) for p in (root/'attempts').glob('*.lock'))
                self.assertEqual((journal['state'],journal['reason']),('finished','confirmed'))
            finally:c.shutdown()
    def test_native_executor_futures_and_shutdown(self):
        calls=[]
        async def run(cfg,root,now,live,opening):
            calls.append(live);await asyncio.sleep(.005);return 'confirmed'
        with patch.object(haos,'run_async',new=run):
            executor=async_executor.BookingExecutor()
            try:
                f=executor.submit('booking',{},Path('/unused'),NOW)
                self.assertEqual(f.result(2),'confirmed')
            finally:executor.shutdown()
        self.assertEqual(calls,[True])
        self.assertFalse(executor.thread.is_alive())

if __name__=='__main__':unittest.main()
