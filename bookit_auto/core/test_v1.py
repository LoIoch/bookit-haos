"""Offline multi-account beta regression tests. No real Bookit requests."""
import tempfile,unittest,json,re,threading,os,time as clock
from io import BytesIO
from zipfile import ZipFile
from concurrent.futures import Future,ProcessPoolExecutor
from multiprocessing import get_context
from datetime import datetime,date,timedelta
from pathlib import Path
from unittest.mock import patch,MagicMock
from http.server import ThreadingHTTPServer
from urllib.parse import urljoin
import requests
import accounts,coordinator,configuration,haos,app,checkin,mail_v1,mqtt_v1,dashboard_v1,libraries,ha_location,availability_v1
from persistence import atomic,exists

NOW=datetime(2026,12,10,20,59,40,tzinfo=configuration.TZ)
DAY='2026-12-14'

def raw(user='test',seat=159820,**kw):
    return {**accounts.DEFAULT,'username':user,'password':'dummy-private-password','seat_url':str(seat),'mode':'schedule','monday':True,'consent_reviewed':True,**kw}

def guard(root,day=DAY,state='submitted_or_unknown',seat=159820,lid=878,start='08:00',end='22:00',operation_id=None):
    atomic(root/'bookings'/(day+'.json'),json.dumps(dict(date=day,state=state,seat_id=seat,lid=lid,start=start,end=end,operation_id=operation_id)).encode())

def payload(**kw):return dict(kind='confirmation',day=DAY,start='08:00',end='22:00',label='ROUGE-059',code='TEST1',library='Santé - CHU',**kw)

def event(email='owner@example.invalid',subject='Réservation effectuée',**kw):
    data={'account':email,'place':'ROUGE-059','library':'Santé - CHU','horaire':'08:00 - 22:00 lundi 14 décembre 2026','code':'TEST1',**kw}
    return {'type':'event','id':1,'event':{'event_type':'imap_content','data':{'entry_id':'test-entry','folder':'bookit','initial':True,'subject':'ULiège Library - '+subject,'custom':json.dumps(data)}}}

class FakePool:
    def __init__(self):self.calls=[]
    def submit(self,*args):
        f=Future();self.calls.append((args,f));return f

def process_probe(seat,folder):
    # Force overlapping execution with a file barrier, then inspect global app state.
    app.select_seat(seat);Path(folder,str(seat)).touch();end=clock.monotonic()+10
    while len(list(Path(folder).iterdir()))<2 and clock.monotonic()<end:clock.sleep(.01)
    return os.getpid(),app.IDS['seat_id'],len(list(Path(folder).iterdir()))

class V1(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def store(self,legacy=None):return accounts.Store(self.root,legacy)
    def owner(self,s,**kw):s.save('owner','Moi','owner@example.invalid',raw(**kw))
    def friend(self,s,seat=159821,**kw):return s.save('','Ami','friend@example.invalid',raw('friend',seat,**kw))
    def test_migration_preserves_existing_guard_and_pauses_fixed(self):
        guard(self.root);s=self.store(raw(location_mode='fixed',auto_checkin=True,fixed_latitude=ha_location.CHU[0],fixed_longitude=ha_location.CHU[1]));a=s.list()[0]
        self.assertEqual(a['raw']['mode'],'idle');self.assertEqual(a['raw']['previous_mode'],'schedule');self.assertFalse(a['raw']['auto_checkin']);self.assertEqual(a['raw']['migration_notice'],'fixed_review');self.assertEqual(a['raw']['location_mode'],'fixed');self.assertTrue(exists(self.root/'bookings'/(DAY+'.json')))
        self.assertEqual(accounts.Store(self.root,raw('different')).list()[0]['raw']['username'],'test')
    def test_encrypted_config_and_unique_login(self):
        s=self.store();self.owner(s);friend=self.friend(s);self.assertNotEqual(s.root_for(friend),s.root_for('owner'))
        self.assertNotIn(b'dummy-private-password',s.db.read_bytes());self.assertNotIn(b'dummy-private-password',s.encrypt(raw()))
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):s.save('','Duplicate','dup@example.invalid',raw('TEST',159822))
        with self.assertRaises(ValueError):s.save('owner','Moi','owner@example.invalid',raw('other'))
    def test_invalid_favorites_and_fixed(self):
        for r in [raw(favorites=['159820']),raw(favorites=['https://example.invalid/seat/1']),raw(trigger='20:00')]:
            with self.assertRaises(ValueError):accounts.validate(r)
    def test_simultaneous_distinct_seats(self):
        s=self.store();self.owner(s);friend=self.friend(s);pool=FakePool();c=coordinator.Coordinator(s,pool);c.tick(NOW)
        self.assertEqual(len(pool.calls),2);self.assertEqual(set(c.active),{'owner',friend});self.assertTrue((s.root_for(friend)/'attempts'/'2026-12-10.lock').exists())
        c.tick(NOW);self.assertEqual(len(pool.calls),2)
    def competing_job(self,s,seats):
        return self.friend(s,159821,scheduled_jobs=[dict(at='2026-12-10 21:00',date=DAY,start='08:00',end='22:00',seats=seats)])
    def test_owner_priority_and_alternative(self):
        s=self.store();self.owner(s);friend=self.competing_job(s,'159820,159821');pool=FakePool();c=coordinator.Coordinator(s,pool);c.tick(NOW)
        self.assertEqual(pool.calls[0][0][2]['ids']['seat_id'],159820);self.assertEqual(pool.calls[1][0][2]['ids']['seat_id'],159821)
    def test_same_seat_waits_without_claim(self):
        s=self.store();self.owner(s);friend=self.competing_job(s,'159820');pool=FakePool();c=coordinator.Coordinator(s,pool);c.tick(NOW)
        self.assertEqual(len(pool.calls),1);self.assertFalse(list((s.root_for(friend)/'attempts').glob('*.lock')))
        pool.calls[0][1].set_result('occupied');c.tick(NOW);self.assertEqual(len(pool.calls),2)
        dispatch=pool.calls[1][0][2]['dispatch_diagnostic']
        self.assertEqual(dispatch['waits'][0]['reason'],'internal_conflict')
        self.assertEqual(dispatch['waits'][0]['observations'],1)
    def test_account_busy_wait_and_tick_times_recorded(self):
        s=self.store();self.owner(s);friend=self.friend(s);pool=FakePool();c=coordinator.Coordinator(s,pool)
        mail=Future();c.active[friend]=(mail,'mail',None)
        c.tick(NOW);c.tick(NOW+timedelta(seconds=1))
        self.assertEqual(len(pool.calls),1)
        mail.set_result([]);c.tick(NOW+timedelta(seconds=2))
        self.assertEqual(len(pool.calls),2)
        dispatch=pool.calls[1][0][2]['dispatch_diagnostic']
        self.assertEqual(dispatch['tick_at'],(NOW+timedelta(seconds=2)).isoformat())
        self.assertEqual(dispatch['previous_tick_at'],(NOW+timedelta(seconds=1)).isoformat())
        self.assertEqual(dispatch['waits'][0]['reason'],'account_busy')
        self.assertEqual(dispatch['waits'][0]['active_kind'],'mail')
        # The number of active workers can change between observations, and is part of the trace.
        self.assertEqual(sum(r['observations'] for r in dispatch['waits']),2)
        self.assertNotIn('password',json.dumps(dispatch))
        self.assertNotIn(friend,json.dumps(dispatch))
    def test_confirmed_seat_stays_blocked_for_friend(self):
        s=self.store();self.owner(s);friend=self.competing_job(s,'159820');guard(s.root_for('owner'),state='confirmed');pool=FakePool();c=coordinator.Coordinator(s,pool);c.tick(NOW);self.assertEqual(len(pool.calls),0)
    def test_skip_date_no_claim(self):
        s=self.store();self.owner(s,skip_dates=[DAY]);pool=FakePool();coordinator.Coordinator(s,pool).tick(NOW);self.assertEqual(pool.calls,[])
    def test_worker_failure_keeps_claim(self):
        s=self.store();self.owner(s);pool=FakePool();c=coordinator.Coordinator(s,pool);c.tick(NOW);pool.calls[0][1].set_exception(RuntimeError());c.tick(NOW);self.assertEqual(len(pool.calls),1)
    def test_mail_routing_and_dedupe_persistent(self):
        s=self.store();self.owner(s);friend=self.friend(s);l=mail_v1.Listener(s,'test-entry');obj=event('friend@example.invalid');l.handle(obj);l.handle(obj)
        l.handle(event('unknown@example.invalid'));s2=accounts.Store(self.root);guard(s2.root_for(friend),state='confirmed')
        self.assertEqual(len(s2.pending(None)),1);mail_v1.Listener(s2,'test-entry').route_pending()
        self.assertEqual(s2.pending('owner'),[]);self.assertEqual(len(s2.pending(friend)),1);self.assertEqual(s2.pending(friend)[0][1]['code'],'TEST1')
    def test_mail_wrong_entry_rejected(self):
        s=self.store();self.owner(s);l=mail_v1.Listener(s,'wrong');l.handle(event());self.assertEqual(s.counts(),{})
    def test_legacy_imap_no_entry_after_migration(self):
        s=self.store(raw(mail_import_enabled=True,mail_entry_id=''));l=mail_v1.Listener(s)
        obj=event();d=obj['event']['data'];d.pop('entry_id');d['sender']='Book it <alerts@mail.libcal.com>';d['custom']={'type':'bookit_reservation','code':['TEST1'],'lieu':['Santé – CHU ROUGE-059'],'horaire':['08:00 - 22:00 lundi 14 décembre 2026']}
        with patch.object(mail_v1,'datetime') as clock:
            clock.now.return_value=NOW;l.handle(obj);l.handle(obj)
            self.assertEqual(l.last,'duplicate');self.assertEqual(l.count,1);self.assertEqual(l.received,2)
            self.assertEqual(s.pending('owner')[0][1]['code'],'TEST1')
            s.set_setting('imap_entry','other');l.handle(obj);self.assertEqual(l.reason,'wrong_entry')
            s.set_setting('imap_entry','');d['sender']='other@example.invalid';l.handle(obj);self.assertEqual(l.reason,'wrong_sender')
            d['sender']='alerts@mail.libcal.com';self.friend(s);l.handle(obj);self.assertEqual(l.last,'queued');self.assertEqual(len(s.pending(None)),1)
    @patch.object(mail_v1,'datetime',wraps=datetime)
    def test_anonymous_forward_waits_then_routes_exact_seat(self,mail_clock):
        mail_clock.now.return_value=NOW
        s=self.store();self.owner(s);friend=self.friend(s);s.set_setting('imap_enabled','on');s.set_setting('imap_forwarded','on');l=mail_v1.Listener(s)
        obj=event(place='ROUGE-060');d=obj['event']['data'];d.pop('entry_id');d['sender']='friend@example.invalid';custom=json.loads(d['custom']);custom.pop('account');d['custom']=custom
        l.handle(obj);l.handle(obj);self.assertEqual(l.last,'duplicate');self.assertEqual(len(s.pending(None)),1)
        guard(self.root,state='confirmed');l.route_pending();self.assertEqual(len(s.pending(None)),1)
        guard(s.root_for(friend),seat=159821,state='confirmed');l.route_pending();self.assertEqual(s.pending(None),[]);self.assertEqual(s.pending('owner'),[])
        mid,msg=s.pending(friend)[0];self.assertEqual(mail_v1.reconcile(s.root_for(friend),msg),'applied');self.assertEqual(haos.booking_history.read_code(s.root_for(friend),DAY),'TEST1')
    def test_anonymous_ambiguous_never_assigned(self):
        s=self.store();self.owner(s);friend=self.friend(s);guard(self.root,state='confirmed');guard(s.root_for(friend),state='confirmed')
        s.enqueue(None,payload());mail_v1.Listener(s,'test-entry').route_pending();self.assertEqual(s.unassigned_counts(),{'review':1});self.assertEqual(s.pending('owner'),[]);self.assertEqual(s.pending(friend),[])
    def test_anonymous_unknown_metadata_defers(self):
        s=self.store();self.owner(s);friend=self.friend(s);guard(self.root,state='confirmed');guard(s.root_for(friend),seat=159999,state='confirmed')
        self.assertEqual(mail_v1.match_account(s,payload(),resolve=lambda seat,lid:'ROUGE-059' if seat==159820 else None,today=DAY),(None,'pending'))
    def test_forward_requires_trusted_folder_opt_in(self):
        s=self.store();self.owner(s);self.friend(s);s.set_setting('imap_enabled','on');l=mail_v1.Listener(s)
        obj=event();d=obj['event']['data'];d['sender']='friend@example.invalid';d.pop('entry_id');l.handle(obj);self.assertEqual(l.reason,'wrong_sender')
        s.set_setting('imap_forwarded','on');d['folder']='INBOX';l.handle(obj);self.assertEqual(l.reason,'wrong_folder');self.assertEqual(s.pending(None),[])
    @patch.object(dashboard_v1,'datetime',wraps=datetime)
    def test_code_ui_preserves_and_explicitly_deletes(self,ui_clock):
        ui_clock.now.return_value=NOW
        s=self.store();self.owner(s);guard(self.root,state='confirmed');atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'TEST1');c=coordinator.Coordinator(s,FakePool())
        for tab in ('home','planning'):self.assertIn(b'TEST1',dashboard_v1.render(s,c,'owner',tab,'fake'))
        self.assertIn(b'Import automatique IMAP',dashboard_v1.render(s,c,'owner','diagnostics','fake'))
        f={'account':'owner','action':'code','date':DAY,'code':'','csrf':'fake'}
        with self.assertRaises(ValueError):dashboard_v1.mutate(s,c,f)
        self.assertEqual(haos.booking_history.read_code(self.root,DAY),'TEST1')
        f['action']='delete_code'
        with self.assertRaises(ValueError):dashboard_v1.mutate(s,c,f)
        f['confirm_delete']='1';dashboard_v1.mutate(s,c,f);self.assertEqual(haos.booking_history.read_code(self.root,DAY),'')
    def test_confirmation_resolves_uncertainty_without_post(self):
        guard(self.root);self.assertEqual(mail_v1.reconcile(self.root,payload()),'applied');r=haos.booking_history.read(self.root)[0];self.assertEqual(r['state'],'confirmed');self.assertEqual(r['checkin_code'],'TEST1')
    def test_cancellation_keeps_guard_and_no_resurrection(self):
        guard(self.root,state='confirmed');p=payload();p['kind']='no_show';p['code']='';self.assertEqual(mail_v1.reconcile(self.root,p),'applied');self.assertTrue(exists(self.root/'bookings'/(DAY+'.json')));self.assertEqual(mail_v1.reconcile(self.root,payload()),'review')
    def test_wrong_library_not_applied(self):
        guard(self.root);p=payload();p['library']='Other';self.assertEqual(mail_v1.reconcile(self.root,p),'review');self.assertEqual(haos.booking_history.read(self.root)[0]['state'],'submitted_or_unknown')
    def test_three_subjects(self):
        for subject,kind in [('Réservation effectuée','confirmation'),('Réservation annulée','no_show'),("Annulation d'une réservation",'cancellation')]:
            self.assertEqual(mail_v1.parse(event(subject=subject)['event']['data'],'test-entry')[1]['kind'],kind)
    def test_non_chu_gps_geofence(self):
        cat=libraries.validate({'999':{'name':'Fictif','latitude':50.,'longitude':5.,'radius':100}});self.assertIsNotNone(libraries.location({'lid':999},cat))
        p={'entity_id':'device_tracker.test','state':'home','last_updated':NOW.isoformat(),'attributes':{'source_type':'gps','latitude':50.,'longitude':5.,'gps_accuracy':10}}
        self.assertEqual(ha_location.assess(p,'device_tracker.test',NOW,(50.,5.),100)[0],'location_ready');self.assertEqual(ha_location.assess(p,'device_tracker.test',NOW,(51.,5.),100)[0],'location_outside')
    def test_worker_fixed_source_dispatch(self):
        cfg=accounts.validate(raw(location_mode='fixed',auto_checkin=True,fixed_latitude=ha_location.CHU[0],fixed_longitude=ha_location.CHU[1]))
        with patch.object(checkin,'run_due',return_value='confirmed') as run:
            self.assertEqual(coordinator.execute('checkin',cfg,self.root,NOW),'confirmed');run.assert_called_once_with(self.root,cfg,NOW)
    def test_fixed_source_checks_reserved_site(self):
        cfg=accounts.validate(raw(location_mode='fixed',auto_checkin=True,fixed_latitude=ha_location.CHU[0],fixed_longitude=ha_location.CHU[1]))
        with patch.object(ha_location,'read') as read:
            self.assertEqual(ha_location.read_source(cfg,NOW,ha_location.CHU,120)[0],'location_fixed_ready')
            self.assertEqual(ha_location.read_source(cfg,NOW,(51.,5.),120)[0],'location_outside');read.assert_not_called()
    def test_fixed_source_ui_saves(self):
        s=self.store();self.owner(s);c=coordinator.Coordinator(s,FakePool())
        html=dashboard_v1.render(s,c,'owner','settings','fake');self.assertIn(b'Coordonn',html);self.assertNotIn(b'fixed_latitude',html)
        f={'account':'owner','action':'presence','location_mode':'fixed','auto_checkin':'1'}
        self.assertEqual(dashboard_v1.mutate(s,c,f),('owner','settings'));self.assertEqual(s.list()[0]['raw']['location_mode'],'fixed');self.assertTrue(s.list()[0]['raw']['auto_checkin'])
    def test_fixed_source_scheduler_and_durable_checkin(self):
        now=datetime.fromisoformat(DAY+'T08:00:00').replace(tzinfo=configuration.TZ)
        s=self.store();self.owner(s,location_mode='fixed',auto_checkin=True,fixed_latitude=ha_location.CHU[0],fixed_longitude=ha_location.CHU[1]);guard(self.root,state='confirmed')
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'TEST1')
        pool=FakePool();coordinator.Coordinator(s,pool).tick(now)
        self.assertEqual(len(pool.calls),1);args=pool.calls[0][0][1:];self.assertEqual(args[0],'checkin')
        with patch.object(checkin,'datetime') as clock,patch.object(ha_location,'read') as gps,patch.object(checkin,'post_form',return_value=(200,{'isCheckIn':True,'html':'<form id="s-lc-checkout-form"></form>','time':'test'})) as post:
            clock.now.return_value=now
            self.assertEqual(coordinator.execute(*args),'confirmed');self.assertEqual(coordinator.execute(*args),'no_due_checkin');post.assert_called_once();gps.assert_not_called()
    def test_fixed_source_uses_reserved_library_not_account_coordinates(self):
        now=datetime.fromisoformat(DAY+'T08:00:00').replace(tzinfo=configuration.TZ)
        s=self.store();self.owner(s,location_mode='fixed',auto_checkin=True)
        cat=libraries.validate({'999':{'name':'Fictif','latitude':50.,'longitude':5.,'radius':100}})
        cfg=accounts.validate(s.list()[0]['raw']);cfg['libraries']=cat
        guard(self.root,state='confirmed',seat=159999,lid=999);atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'TEST1')
        with patch.object(checkin,'datetime') as clock,patch.object(ha_location,'read') as gps,patch.object(checkin,'post_form',return_value=(200,{'isCheckIn':True,'html':'<form id="s-lc-checkout-form"></form>','time':'test'})) as post:
            clock.now.return_value=now
            self.assertEqual(checkin.run_due(self.root,{**cfg,'libraries':{}},now),'no_due_checkin');post.assert_not_called()
            self.assertEqual(checkin.run_due(self.root,cfg,now),'confirmed');self.assertEqual(post.call_args.args[2:4],(50.,5.));gps.assert_not_called()
    def test_existing_database_survives_empty_supervisor_options(self):
        s=self.store();self.owner(s);guard(self.root,state='confirmed');atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'TEST1')
        s2=accounts.Store(self.root,{})
        self.assertEqual(s2.list()[0]['raw']['username'],'test');self.assertEqual(haos.booking_history.read_code(self.root,DAY),'TEST1')
    def test_mqtt_payloads_no_secrets(self):
        s=self.store();self.owner(s);guard(self.root,state='confirmed');a=s.list()[0];messages=list(mqtt_v1.messages(a,self.root,NOW));self.assertEqual(len(messages),8);self.assertNotIn('dummy-private-password',repr(messages));self.assertNotIn('TEST1',repr(messages))
    def test_ui_never_renders_password(self):
        s=self.store();self.owner(s);c=coordinator.Coordinator(s,FakePool())
        for tab in ['home','planning','places','accounts','settings','diagnostics']:
            self.assertNotIn(b'dummy-private-password',dashboard_v1.render(s,c,'owner',tab,'fake'))
    def test_real_loopback_http_and_csrf(self):
        s=self.store();c=coordinator.Coordinator(s,FakePool());server=ThreadingHTTPServer(('127.0.0.1',0),dashboard_v1.handler(s,c,'127.0.0.1'));threading.Thread(target=server.serve_forever,daemon=True).start();base=f'http://127.0.0.1:{server.server_port}/'
        try:
            r=requests.get(base+'?tab=accounts',timeout=3);self.assertEqual(r.status_code,200);csrf=re.search('name="csrf" value="([^"]+)"',r.text)[1]
            form={'csrf':'wrong','action':'identity','account':'','username':'friend','password':'secret','seat_url':'159821','label':'Ami','email':'friend@example.invalid'};self.assertEqual(requests.post(base,data=form,timeout=3).status_code,403);form['csrf']=csrf
            self.assertEqual(requests.post(base,data=form,allow_redirects=False,timeout=3).status_code,303);self.assertEqual(len(s.list()),2)
        finally:server.shutdown();server.server_close()
    def test_global_diagnostic_zip_all_accounts_and_retained_reports(self):
        s=self.store();self.owner(s);friend=self.friend(s);empty=s.save('','Autre','',raw('another',159823))
        c=coordinator.Coordinator(s,FakePool())
        main_report={'events':[{'test':'run_started','seat_id':159820}],'complete':False}
        friend_report={'events':[{'test':'booking_result','result':'unknown'}],'complete':True}
        for i in range(35):
            atomic(self.root/'reports'/f'20261210T210000-{i:08x}.json',json.dumps(main_report).encode())
        name='20261210T210000-00000000.json'
        atomic(s.root_for(friend)/'reports'/name,json.dumps(friend_report).encode())
        atomic(self.root/'last-report.json',b'SECRET_LAST_REPORT')
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'SECRET_CODE')
        atomic(self.root/'reports'/'private.json',b'SECRET_NOT_A_REPORT')
        bad='20261210T210000-abcdef12.json'
        atomic(self.root/'reports'/bad,b'corrupt')
        linked='20261210T210000-abcdef13.json'
        (self.root/'reports'/linked).symlink_to(self.root/'accounts.sqlite3')
        server=ThreadingHTTPServer(('127.0.0.1',0),dashboard_v1.handler(s,c,'127.0.0.1'))
        threading.Thread(target=server.serve_forever,daemon=True).start();base=f'http://127.0.0.1:{server.server_port}/'
        try:
            for ident in ('owner',friend):
                ui=requests.get(base,params={'account':ident,'tab':'diagnostics'},timeout=3)
                self.assertEqual(ui.status_code,200);self.assertIn('href="./?export=reports"',ui.text)
                response=requests.get(base,params={'account':ident,'export':'reports'},timeout=3)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.headers['Content-Type'],'application/zip')
                self.assertRegex(response.headers['Content-Disposition'],r'attachment; filename="bookit-diagnostics-\d{8}-\d{6}\.zip"')
                self.assertEqual(response.headers['Cache-Control'],'no-store')
                self.assertEqual(int(response.headers['Content-Length']),len(response.content))
                with ZipFile(BytesIO(response.content)) as archive:
                    names=archive.namelist()
                    self.assertEqual(len(names),37)
                    self.assertEqual(json.loads(archive.read('owner/reports/'+name)),main_report)
                    self.assertEqual(json.loads(archive.read('accounts/'+friend+'/reports/'+name)),friend_report)
                    self.assertTrue(all(n=='manifest.json' or '/reports/' in n for n in names))
                    manifest={a['id']:a for a in json.loads(archive.read('manifest.json'))['accounts']}
                    self.assertEqual(manifest['owner']['reports'],35)
                    self.assertEqual(set(manifest['owner']['skipped']),{bad,linked})
                    self.assertEqual(manifest[friend]['reports'],1)
                    self.assertEqual(manifest[empty]['reports'],0)
                    contents=b''.join(archive.read(n) for n in names)
                    for secret in (b'SECRET_',b'dummy-private-password',b'owner@example.invalid',b'friend@example.invalid'):
                        self.assertNotIn(secret,contents)
        finally:server.shutdown();server.server_close()
    def test_diagnostic_zip_requires_ingress(self):
        s=self.store();c=coordinator.Coordinator(s,FakePool())
        server=ThreadingHTTPServer(('127.0.0.1',0),dashboard_v1.handler(s,c,'172.30.32.2'))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            response=requests.get(f'http://127.0.0.1:{server.server_port}/?export=reports',timeout=3)
            self.assertEqual(response.status_code,403)
        finally:server.shutdown();server.server_close()
    def test_process_isolation_overlapping_global_state(self):
        with ProcessPoolExecutor(max_workers=2,mp_context=get_context('spawn')) as pool:
            f1=pool.submit(process_probe,159820,self.tmp.name);f2=pool.submit(process_probe,159821,self.tmp.name);a,b=f1.result(20),f2.result(20)
        self.assertNotEqual(a[0],b[0]);self.assertEqual((a[1],b[1]),(159820,159821));self.assertEqual((a[2],b[2]),(2,2))
    def test_availability_never_prepares_cart(self):
        s=MagicMock();session=MagicMock();session.__enter__.return_value=s
        r=MagicMock(status_code=200,url='https://bookit.lib.uliege.be/seat/159820',text='<script>var a={seatId:159820,eid:10407,gid:2839,lid:878}</script>',content=b'x');s.get.return_value=r
        grid=MagicMock(status_code=200,content=b'x');grid.json.return_value={'slots':[{'itemId':159820,'start':DAY+' 08:00:00','end':DAY+' 08:30:00','checksum':'fixture'}]};s.post.return_value=grid
        day=date.fromisoformat(DAY);start=datetime.fromisoformat(DAY+'T08:00');end=datetime.fromisoformat(DAY+'T08:30');result=availability_v1.query([159820],day,start,end,lambda:session)
        self.assertEqual(result,[{'seat':159820,'state':'free'}]);self.assertEqual(s.post.call_count,1);self.assertTrue(s.post.call_args.args[0].endswith('/spaces/availability/grid'))

if __name__=='__main__':unittest.main()
