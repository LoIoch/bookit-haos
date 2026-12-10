"""HAOS adapter for the validated Windows 0.4.5 protocol. No browser, no check-in."""
from datetime import datetime, date, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, urlunsplit, urlencode
from zoneinfo import ZoneInfo
import hashlib, json, os, re, secrets, time as clock, fcntl
import requests
from cryptography.fernet import Fernet, InvalidToken
import base64
import app, engine, diagnostic_bookit as diag, consent_page, reservation, session_store
from university_auth import prepare_login, complete_login, is_signed_in, AuthError

TZ = ZoneInfo('Europe/Brussels')
DATA = Path('/data')
VERSION = '0.7.5'
DAY_KEYS=('monday','tuesday','wednesday','thursday','friday','saturday','sunday')
import report_web
import scheduling, job_plan, booking_history
import seat_resolver, manual_test, threading, checkin, ha_location, mail_import

def hm(s):
    if not isinstance(s,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',s):
        raise ValueError('invalid_time')
    return time.fromisoformat(s)

def options(raw):
    mode=raw.get('mode','idle')
    if mode not in ('idle','diagnostic','schedule'):raise ValueError('invalid_mode')
    u=raw.get('username','');p=raw.get('password','')
    if mode!='idle' and (not isinstance(u,str) or not u.strip() or not isinstance(p,str) or not p):raise ValueError('credentials_required')
    offset=raw.get('booking_days_ahead',4)
    if type(offset) is not int or offset not in (1,2,3,4):raise ValueError('invalid_days_ahead')
    # Compatibility for an old raw configuration; new HAOS switches take priority.
    if any(k in raw for k in DAY_KEYS):
        flags=[raw.get(k,False) for k in DAY_KEYS]
        if any(type(x) is not bool for x in flags):raise ValueError('invalid_weekdays')
        days={i for i,x in enumerate(flags,1) if x}
    else:
        legacy=raw.get('weekdays',[])
        if not isinstance(legacy,list) or any(type(d) is not int or not 1<=d<=7 for d in legacy):raise ValueError('invalid_weekdays')
        days=set(legacy)
    jobs=job_plan.parse(raw.get('scheduled_jobs',[]),TZ)
    if mode=='schedule' and not days and not jobs:raise ValueError('select_days')
    trigger=hm(raw.get('trigger','21:00'))
    def interval(first,last,defaults,required):
        start,end=raw.get(first,defaults[0]),raw.get(last,defaults[1])
        if not start and not end and not required:return (None,None)
        start,end=hm(start),hm(end)
        if start>=end:raise ValueError('invalid_interval')
        return start,end
    profiles={
        'week':interval('start','end',('',''),mode=='schedule' and bool(days & {1,2,3,4,5})),
        'saturday':interval('saturday_start','saturday_end',('09:00','18:00'),mode=='schedule' and 6 in days),
        'sunday':interval('sunday_start','sunday_end',('09:00','18:00'),mode=='schedule' and 7 in days),
    }
    ids={'seat_id':seat_resolver.seat_id(raw.get('seat_url','https://bookit.lib.uliege.be/seat/159820'))}
    consent=raw.get('consent_reviewed',False)
    if type(consent) is not bool:raise ValueError('invalid_consent')
    retention=raw.get('log_retention',100)
    if type(retention) is not int or not 10<=retention<=365:raise ValueError('invalid_log_retention')
    mail_enabled=raw.get('mail_import_enabled',False)
    mail_entry=raw.get('mail_entry_id','')
    if type(mail_enabled) is not bool or not isinstance(mail_entry,str) or (mail_entry and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',mail_entry)):raise ValueError('invalid_mail_configuration')
    auto=raw.get('auto_checkin',False);entity=raw.get('location_entity','')
    location_mode=raw.get('location_mode','gps')
    if location_mode not in ('gps','fixed') or type(auto) is not bool or not isinstance(entity,str):
        raise ValueError('invalid_location_configuration')
    if location_mode=='gps' and ((entity and not ha_location.ENTITY.fullmatch(entity)) or (auto and not entity)):
        raise ValueError('invalid_location_configuration')
    fixed_latitude=ha_location.number(raw.get('fixed_latitude',0.0),-90,90)
    fixed_longitude=ha_location.number(raw.get('fixed_longitude',0.0),-180,180)
    if location_mode=='fixed' and auto and ha_location.distance(fixed_latitude,fixed_longitude)>ha_location.RADIUS:
        raise ValueError('invalid_location_configuration')
    return dict(mail_import_enabled=mail_enabled,mail_entry_id=mail_entry,auto_checkin=auto,location_entity=entity,location_mode=location_mode,fixed_latitude=fixed_latitude,fixed_longitude=fixed_longitude,mode=mode,username=u,password=p,trigger=trigger,offset=offset,days=days,profiles=profiles,ids=ids,consent=consent,retention=retention,jobs=jobs)

def interval_for(day,cfg):
    return cfg.get('manual_interval') or cfg['profiles'][{6:'saturday',7:'sunday'}.get(day.isoweekday(),'week')]

def atomic(path, content):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+secrets.token_hex(8)+'.tmp')
    try:
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as f:f.write(content);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)

class Cache:
    # Encryption is derived from the configured password; no independent key file.
    # Supervisor's options.json itself is not encrypted by this app.
    def __init__(self,root,cfg):
        self.path=root/'session.enc';self.salt=root/'session.salt'
        self.user=cfg['username'];self.password=cfg['password']
    def cipher(self):
        if not self.salt.exists():atomic(self.salt,secrets.token_bytes(16))
        salt=self.salt.read_bytes()
        if len(salt)!=16:raise ValueError('invalid_salt')
        key=hashlib.scrypt((self.user+'\0'+self.password).encode(),salt=salt,n=2**14,r=8,p=1,dklen=32)
        return Fernet(base64.urlsafe_b64encode(key))
    def load(self,jar):
        if not self.path.exists():return 0
        try:rows=session_store.decode(self.cipher().decrypt(self.path.read_bytes()),clock.time())
        except (OSError,ValueError,TypeError,KeyError,InvalidToken):return 0
        for c in rows:jar.set_cookie(c)
        return len(rows)
    def save(self,jar):
        blob,count=session_store.encode(jar,clock.time())
        atomic(self.path,self.cipher().encrypt(blob));return count
    def reset(self):self.path.unlink(missing_ok=True)

def target_for(now,cfg):return cfg.get('manual_day') or now.date()+timedelta(days=cfg['offset'])

def due(now,cfg):
    # No catch-up outside the chosen minute. Brussels time including DST.
    return now.hour==cfg['trigger'].hour and now.minute==cfg['trigger'].minute and target_for(now,cfg).isoweekday() in cfg['days']

def claim(path):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    try:
        with path.open('x') as f:f.write('attempted\n');f.flush();os.fsync(f.fileno())
        return True
    except FileExistsError:return False

def known_consent(c,page,cfg,events):
    found=consent_page.classify(page)
    if found is None:return None
    events.append({'test':'consent_metadata',**consent_page.metadata(page)})
    soup,(_,target,hidden,button,boxes)=found
    # Do not log names, values, raw page or SAML data. User explicitly enables
    # this after reviewing the Bookit/LibAuth consent on the official site.
    visible=soup.get_text(' ',strip=True).casefold()
    known=any(x in visible for x in ('libauth','bookit','springshare'))
    if not cfg['consent'] or not known:
        events.append({'test':'consent_required','known_service':known})
        raise app.ProtocolError('consent_declined','Consentement explicite nécessaire')
    pairs=hidden+[(button['name'],button.get('value',''))]+[(b['name'],b.get('value','on')) for b in boxes]
    p=urlsplit(target)
    result=c.call('GET',urlunsplit((p.scheme,p.netloc,p.path,urlencode(pairs),'')))
    events.append({'test':'consent_accepted','remember_requested':bool(boxes)})
    return result

def cache_save(cache,jar,events,stage):
    try:events.append({'test':'session_cache_save','cookie_count':cache.save(jar),'stage':stage})
    except (OSError,ValueError):events.append({'test':'session_cache_save','result':'failed','stage':stage})

def choose_interval(cfg,day,transport,events,opening=None):
    profile_start,profile_end=interval_for(day,cfg)
    start=datetime.combine(day,profile_start) if profile_start else None
    end=datetime.combine(day,profile_end) if profile_end else None
    for attempt in range(1,4):
        events.append({'test':'grid_query','attempt':attempt})
        with scheduling.phase(events,'grid'):
            j=engine.post_json(app,transport,'/spaces/availability/grid',engine.grid_params(app,day,transport.log))
            if j.get('limitIssues'):raise engine.LimitStop('Limite Bookit')
            if j.get('error'):raise engine.CartRefused('Grille refusée')
            slots=engine.available(app,j,day)
            rows=engine.grid_diagnostics(app,j,day)
        events.append({'test':'bookit_grid','date':day.isoformat(),'available_count':len(slots),'seat_id':cfg['ids']['seat_id'],'attempt':attempt})
        events.append({'test':'grid_slots','slots':rows,'attempt':attempt})
        if start is None and slots:
            start=min(slots);end=slots[start][0]
        if start is not None:
            try:
                engine.ensure_interval(slots,start,end)
                return slots,start,end
            except engine.Stop:pass
        if opening is None or attempt==3 or start is None or not scheduling.may_retry(rows,start,end):break
        delay=scheduling.GRID_RETRY_DELAYS[attempt-1]
        if not scheduling.retry_allowed(opening,datetime.now(TZ),delay):break
        events.append({'test':'grid_retry','delay_seconds':delay,'reason':'opening_not_yet_visible'})
        clock.sleep(delay)
        if not scheduling.retry_allowed(opening,datetime.now(TZ),0):break
    events.append({'test':'booking','result':'requested_interval_unavailable' if slots else 'unavailable'})
    return None

def perform(cfg,root,events,now,live=False,opening=None):
    day=target_for(opening or now,cfg)
    if live and (root/'bookings'/(day.isoformat()+'.json')).exists():
        events.append({'test':'booking_confirmation','result':'duplicate_guard'});return
    app.select_seat(cfg['ids']['seat_id'])
    cache=Cache(root,cfg)
    with TemporaryDirectory() as d:
        c=diag.MemoryClient(Path(d)/'unused',load=False)
        # A fresh daily LDAP session avoids expired IdP sessions.
        # Recent successful sessions can still be reused (e.g. diagnostic just before opening).
        try:recent=0<=clock.time()-cache.path.stat().st_mtime<=3600
        except OSError:recent=False
        cached=cache.load(c.session.cookies) if not live or recent else 0
        events.append({'test':'session_cache_load','cookie_count':cached,'policy':'reuse' if not live or recent else 'fresh_daily_login'})
        diag.attach_trace(c.session,events)
        try:
            with scheduling.phase(events,'authentication'):
                r,f=prepare_login(c)
                if f is not None:
                    page=complete_login(c,r,f,cfg['username'],cfg['password'])
                else:page=r
                signed=is_signed_in(page)
                events.append({'test':'university_authenticated','signed_in_marker':signed})
                if not signed:raise AuthError('unconfirmed_login')
                cache_save(cache,c.session.cookies,events,'authentication')
            transport=diag.BookitDryRun(c.session,events)
            candidates=[]
            with scheduling.phase(events,'warmup'):
                for seat in cfg.get('candidate_seats',(cfg['ids']['seat_id'],)):
                    app.select_seat(seat)
                    seat_page=transport.call('GET',app.SEAT)
                    found,metadata=seat_resolver.detect(seat_page,seat)
                    source='page'
                    if found is None and metadata.get('page_verified') and metadata.get('candidate_count')==0 and seat==159820:
                        found={'seat_id':159820,'eid':10407,'gid':2839,'lid':878};source='known_default'
                    events.append({'test':'seat_discovery',**metadata,'source':source if found else 'unresolved','ids':found,'seat_id':seat})
                    if found is None:
                        events.append({'test':'booking','result':'seat_metadata_ambiguous' if metadata.get('candidate_count',0)>1 else 'seat_metadata_unresolved'});return
                    candidates.append(found)
            if opening is not None:
                with scheduling.phase(events,'wait_opening'):
                    allowed=scheduling.wait_open(opening,lambda:datetime.now(TZ),sleep=clock.sleep)
                if not allowed:
                    events.append({'test':'booking','result':'opening_window_missed'});return
                events.append({'test':'opening_reached','delay_ms':round((datetime.now(TZ).timestamp()-opening.timestamp())*1000)})
            selected=None
            for found in candidates:
                cfg={**cfg,'ids':found};app.configure_seat(found)
                events.append({'test':'candidate_seat','seat_id':found['seat_id']})
                # Alternative seats are queried once each; retry only the usual single-seat opening.
                retry_opening=opening if live and len(candidates)==1 and ('job_id' not in cfg or (opening is not None and (day-opening.date()).days==4 and opening.time()==time(21))) else None
                selected=choose_interval(cfg,day,transport,events,retry_opening)
                if selected is not None:break
            if selected is None:return
            slots,start,end=selected
            if 'manual_day' in cfg and start<=datetime.now(TZ).replace(tzinfo=None):
                events.append({'test':'booking','result':'manual_start_passed'});return
            events.append({'test':'selected_slot','date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seat_id':cfg['ids']['seat_id']})
            with scheduling.phase(events,'cart'):
                b=engine.prepare(app,transport,day,slots,start,end)
            with scheduling.phase(events,'bookit_sso'):
                r=engine.auth_start(app,transport,b)
                r=app.auth(transport,r,allow_password=False,consent_handler=lambda p:known_consent(transport,p,cfg,events))
                payload=engine.checkout_data(app,r)
            events.append({'test':'bookit_checkout_ready','result':'success','confirmation_sent':False})
            # Never persist Bookit cart or LibAuth transaction cookies. Final confirmation is never replayed.
            if live:
                with scheduling.phase(events,'checkout'):
                    reservation.submit_once(c.session,day,start,end,payload,events,ask=lambda _: 'RESERVER',directory=root/'bookings')
            cache_save(cache,c.session.cookies,events,'bookit_sso')
        except app.ProtocolError as e:
            allowed={'sso_not_reused','consent_declined','auth_page','http_error','saml_form','redirect_limit','post_redirect','unknown_host','final_forbidden','post_forbidden'}
            events.append({'test':'bookit_stop','code':e.code if e.code in allowed else 'other'})
            if e.code=='sso_not_reused':cache.reset()
        except AuthError:
            cache.reset();events.append({'test':'auth_stop','result':'not_confirmed'})
        except engine.LimitStop:events.append({'test':'bookit_stop','code':'booking_limit'})
        except engine.CartRefused:events.append({'test':'bookit_stop','code':'server_refused'})
        except engine.Stop:events.append({'test':'bookit_stop','code':'unexpected_structure'})
        except requests.RequestException:events.append({'test':'network','result':'error'})
        finally:c.session.close()

class PersistentEvents(list):
    """Buffered sanitized events; durable checkpoint before checkout and at finish."""
    def __init__(self,root,now,live,retention):
        super().__init__()
        self.root=root;self.retention=retention;self.now=now;self.live=live;self.started=clock.monotonic()
        self.path=root/'reports'/(now.strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(4)+'.json')
        self.last_write=0;self.checkpoint_ms=0;self.checkpoint_count=0
        self.write(False)
    def document(self,complete):
        return {'version':VERSION,'mode':'schedule' if self.live else 'diagnostic','time':self.now.isoformat(),'complete':complete,'duration_ms':round((clock.monotonic()-self.started)*1000),'checkpoint_ms':round(self.checkpoint_ms),'checkpoint_count':self.checkpoint_count,'events':list(self)}
    def write(self,complete):
        started=clock.monotonic()
        data=json.dumps(self.document(complete),ensure_ascii=False,indent=2).encode()
        atomic(self.path,data);atomic(self.root/'last-report.json',data)
        self.last_write=clock.monotonic()
        self.checkpoint_ms+=(self.last_write-started)*1000;self.checkpoint_count+=1
    def append(self,event):
        super().append({**event,'elapsed_ms':round((clock.monotonic()-self.started)*1000),'at':datetime.now(TZ).isoformat(timespec='milliseconds')})
        if len(self)==1 or event.get('test') in ('booking_confirmation','booking_result') or clock.monotonic()-self.last_write>=2:
            self.write(False)
    def finish(self):
        self.write(True)
        for p in sorted(self.path.parent.glob('*.json'),reverse=True)[self.retention:]:
            if report_web.valid_report_name(p.name):p.unlink(missing_ok=True)
        print(json.dumps(self.document(True),ensure_ascii=False),flush=True)

def run_once(cfg,root,now,live=False,opening=None):
    events=PersistentEvents(root,now,live,cfg['retention'])
    if 'job_id' in cfg:events.append({'test':'scheduled_job','id':cfg['job_id']})
    elif 'manual_day' in cfg:events.append({'test':'manual_test','real':live})
    day=target_for(opening or now,cfg);start,end=interval_for(day,cfg)
    events.append({'test':'run_started','target_date':day.isoformat(),'opening':opening.isoformat() if opening else None,'seat_id':cfg['ids']['seat_id'],'start':start.strftime('%H:%M') if start else None,'end':end.strftime('%H:%M') if end else None})
    try:perform(cfg,root,events,now,live,opening)
    except Exception:events.append({'test':'local_error','result':'stopped'})
    finally:events.finish()

def public_status(cfg,root):
    now=datetime.now(TZ)
    if cfg is None:return {'mode':'invalid','version':VERSION,'now':now.isoformat()}
    def fmt(t):return t.strftime('%H:%M') if t else '—'
    plans=[]
    if cfg['mode']=='schedule':
        for opening in scheduling.upcoming(now,cfg,root):
            day=target_for(opening,cfg);start,end=interval_for(day,cfg)
            plans.append({'opening':opening.isoformat(),'target':day.isoformat(),'start':fmt(start),'end':fmt(end),'seats':[cfg['ids']['seat_id']],'kind':'Récurrent'})
        for j in job_plan.upcoming(now,cfg,root):
            plans.append({'opening':j['at'].isoformat(),'target':j['day'].isoformat(),'start':fmt(j['start']),'end':fmt(j['end']),'seats':list(j['seats']),'kind':'Ponctuel'})
        plans.sort(key=lambda p:datetime.fromisoformat(p['opening']).timestamp())
    return {'version':VERSION,'mode':cfg['mode'],'now':now.isoformat(),'seat_id':cfg['ids']['seat_id'],
            'offset':cfg['offset'],'trigger':fmt(cfg['trigger']),'days':sorted(cfg['days']),
            'profiles':{k:[fmt(t) for t in v] for k,v in cfg['profiles'].items()},'plans':plans,'manual_enabled':bool(cfg['username'] and cfg['password']),
            'auto_checkin':cfg['auto_checkin'],'location_entity':cfg['location_entity'],'location_mode':cfg.get('location_mode','gps'),
            'jobs':[{'at':j['at'].isoformat(),'date':j['day'].isoformat(),'start':fmt(j['start']),'end':fmt(j['end']),'seats':list(j['seats']),'state':job_plan.state(now,root,j)} for j in cfg['jobs']]}

def main():
    os.umask(0o077)
    DATA.mkdir(parents=True,exist_ok=True)
    root=DATA/'bookit';root.mkdir(mode=0o700,exist_ok=True)
    lock=(root/'process.lock').open('a')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:print('Une instance est déjà active.',flush=True);return
    cfg=None
    try:cfg=options(json.loads((DATA/'options.json').read_text()))
    except (OSError,ValueError,TypeError):
        report_web.start(root,lambda:public_status(None,root))
        events=PersistentEvents(root,datetime.now(TZ),False,100);events.append({'test':'configuration','result':'invalid'});events.finish()
        print('Configuration invalide : vérifier les options, puis redémarrer.',flush=True)
        while True:clock.sleep(30)
    gate=threading.Lock()
    mail=mail_import.Listener(root,gate,cfg['mail_entry_id']) if cfg['mail_import_enabled'] else None
    if mail is not None:mail.start()
    def manual_submit(form):
        now=datetime.now(TZ)
        if not cfg['username'] or not cfg['password']:return 'credentials_required'
        try:request=manual_test.parse(form,now)
        except (ValueError,TypeError,OverflowError):return 'invalid_request'
        if cfg['mode']=='schedule':
            upcoming=scheduling.upcoming(now,cfg,root,limit=1)+[j['at'] for j in job_plan.upcoming(now,cfg,root)]
            if upcoming and min(t.timestamp() for t in upcoming)-now.timestamp()<600:return 'schedule_near'
        if request['live'] and (root/'bookings'/(request['day'].isoformat()+'.json')).exists():return 'duplicate_guard'
        if not gate.acquire(False):return 'busy'
        def worker():
            try:run_once(manual_test.configuration(cfg,request),root,datetime.now(TZ),request['live'])
            finally:gate.release()
        try:threading.Thread(target=worker,daemon=True).start()
        except Exception:gate.release();return 'local_error'
        return 'started'
    location_status='location_not_configured' if cfg['location_mode']=='gps' and not cfg['location_entity'] else 'location_not_checked'
    def location_test():
        nonlocal location_status
        location_status,_=ha_location.read_source(cfg,datetime.now(TZ))
        return location_status
    def live_checkin():
        nonlocal location_status
        if not gate.acquire(False):return 'busy'
        try:
            result=checkin.run_due(root,cfg,datetime.now(TZ))
            if result.startswith('location_'):
                location_status=result;return result
            return 'checkin_live_'+result
        except (OSError,ValueError):return 'local_error'
        finally:gate.release()
    def status():return {**public_status(cfg,root),'busy':gate.locked(),'location_status':location_status,**(mail.status() if mail is not None else {'mail_connection':'disabled'})}
    report_web.start(root,status,manual_submit,location_test,live_checkin)
    print('Bookit Auto '+VERSION+' | mode '+cfg['mode']+' | Europe/Brussels',flush=True)
    if cfg['mode']=='diagnostic':
        with gate:run_once(cfg,root,datetime.now(TZ),False)
    if cfg['mode']=='schedule':print('Planification active à '+cfg['trigger'].strftime('%H:%M')+' ; une tentative par jour sélectionné.',flush=True)
    last_check=0
    while True:
        now=datetime.now(TZ)
        job=job_plan.active(now,cfg,root) if cfg['mode']=='schedule' else None
        opening=scheduling.active_opening(now,cfg) if cfg['mode']=='schedule' else None
        if job is not None and gate.acquire(False):
            try:
                if claim(job_plan.guard(root,job)):run_once(job_plan.configuration(cfg,job),root,now,True,job['at'])
            finally:gate.release()
        elif opening is not None and gate.acquire(False):
            try:
                if claim(root/'attempts'/(opening.date().isoformat()+'.lock')):run_once(cfg,root,now,True,opening)
            finally:gate.release()
        elif cfg['mode']=='schedule' and cfg['auto_checkin'] and clock.monotonic()-last_check>=30 and gate.acquire(False):
            try:
                last_check=clock.monotonic()
                result=checkin.run_due(root,cfg,now)
                if result.startswith('location_'):location_status=result
                if result in ('confirmed','not_confirmed','unknown'):print('Check-in : '+result,flush=True)
            except (OSError,ValueError):print('Check-in : erreur locale',flush=True)
            finally:gate.release()
        clock.sleep(1 if cfg['mode']=='schedule' else 30)

if __name__=='__main__':main()
