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
from myunicast.auth import prepare_login, complete_login, is_signed_in
from myunicast.extract import parse_courses
from myunicast.http import BASE, UnicastError

TZ = ZoneInfo('Europe/Brussels')
DATA = Path('/data')
VERSION = '0.5.0'

def hm(s):
    if not isinstance(s,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',s):
        raise ValueError('invalid_time')
    return time.fromisoformat(s)

def options(raw):
    mode=raw.get('mode','idle')
    if mode not in ('idle','diagnostic','schedule'):raise ValueError('invalid_mode')
    u=raw.get('username',''); p=raw.get('password','')
    if mode!='idle' and (not isinstance(u,str) or not u.strip() or not isinstance(p,str) or not p):raise ValueError('credentials_required')
    offset=raw.get('days_ahead',3); days=raw.get('weekdays',[1,2,3,4,5,6,7])
    if type(offset) is not int or offset not in (1,2,3):raise ValueError('invalid_days_ahead')
    if not isinstance(days,list) or not days or any(type(d) is not int or not 1<=d<=7 for d in days):raise ValueError('invalid_weekdays')
    trigger=hm(raw.get('trigger','21:00'))
    start,end=raw.get('start',''),raw.get('end','')
    if mode=='schedule' or start or end:
        start,end=hm(start),hm(end)
        if start>=end:raise ValueError('invalid_interval')
    else:start=end=None
    consent=raw.get('consent_reviewed',False)
    if type(consent) is not bool:raise ValueError('invalid_consent')
    return dict(mode=mode,username=u,password=p,trigger=trigger,offset=offset,days=set(days),start=start,end=end,consent=consent)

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

def target_for(now,cfg):return now.date()+timedelta(days=cfg['offset'])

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

def perform(cfg,root,events,now,live=False):
    day=target_for(now,cfg)
    if live and (root/'bookings'/(day.isoformat()+'.json')).exists():
        events.append({'test':'booking_confirmation','result':'duplicate_guard'});return
    cache=Cache(root,cfg)
    with TemporaryDirectory() as d:
        c=diag.MemoryClient(Path(d)/'unused',load=False)
        events.append({'test':'session_cache_load','cookie_count':cache.load(c.session.cookies)})
        diag.attach_trace(c.session,events)
        try:
            r,f=prepare_login(c)
            if f is not None:complete_login(c,r,f,cfg['username'],cfg['password'])
            page=c.get(BASE+'/mes_cours')
            signed=is_signed_in(page)
            count=len(parse_courses(page.text,page.url)) if signed else 0
            events.append({'test':'authenticated_courses','signed_in_marker':signed,'course_count':count})
            if not (signed and count):raise engine.Stop('unconfirmed_login')
            transport=diag.BookitDryRun(c.session,events)
            transport.call('GET',app.SEAT)
            j=engine.post_json(app,transport,'/spaces/availability/grid',engine.grid_params(app,day,transport.log))
            slots=engine.available(app,j,day)
            events.append({'test':'bookit_grid','date':day.isoformat(),'available_count':len(slots)})
            if not slots:
                events.append({'test':'booking','result':'unavailable'});return
            if cfg['start'] is None:
                if live:raise engine.Stop('interval_required')
                start=min(slots);end=slots[start][0]
            else:
                start=datetime.combine(day,cfg['start']);end=datetime.combine(day,cfg['end'])
            try:engine.ensure_interval(slots,start,end)
            except engine.Stop:
                events.append({'test':'booking','result':'requested_interval_unavailable'});return
            events.append({'test':'selected_slot','date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seat_id':159820})
            b=engine.prepare(app,transport,day,slots,start,end)
            r=engine.auth_start(app,transport,b)
            r=app.auth(transport,r,allow_password=False,consent_handler=lambda p:known_consent(transport,p,cfg,events))
            payload=engine.checkout_data(app,r)
            events.append({'test':'bookit_checkout_ready','result':'success','confirmation_sent':False})
            # Never persist Bookit cart or LibAuth transaction cookies.
            events.append({'test':'session_cache_save','cookie_count':cache.save(c.session.cookies)})
            if live:
                # Explicit opt-in via schedule mode; original validated single POST.
                reservation.submit_once(c.session,day,start,end,payload,events,ask=lambda _: 'RESERVER',directory=root/'bookings')
        except app.ProtocolError as e:
            allowed={'sso_not_reused','consent_declined','auth_page','http_error','saml_form','redirect_limit','post_redirect','unknown_host','final_forbidden','post_forbidden'}
            events.append({'test':'bookit_stop','code':e.code if e.code in allowed else 'other'})
            if e.code=='sso_not_reused':cache.reset()
        except UnicastError:
            cache.reset();events.append({'test':'auth_stop','result':'not_confirmed'})
        except engine.Stop:events.append({'test':'bookit_stop','code':'unexpected_structure'})
        except requests.RequestException:events.append({'test':'network','result':'error'})
        finally:c.session.close()

def run_once(cfg,root,now,live=False):
    events=[]
    try:perform(cfg,root,events,now,live)
    except Exception:events.append({'test':'local_error','result':'stopped'})
    result={'version':VERSION,'mode':'schedule' if live else 'diagnostic','time':now.isoformat(),'events':events}
    # Structured and sanitized metadata only; no raw exceptions.
    atomic(root/'last-report.json',json.dumps(result,ensure_ascii=False,indent=2).encode())
    print(json.dumps(result,ensure_ascii=False),flush=True)

def main():
    os.umask(0o077)
    DATA.mkdir(parents=True,exist_ok=True)
    root=DATA/'bookit';root.mkdir(mode=0o700,exist_ok=True)
    lock=(root/'process.lock').open('a')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:print('Une instance est déjà active.',flush=True);return
    try:cfg=options(json.loads((DATA/'options.json').read_text()))
    except (OSError,ValueError,TypeError):print('Configuration invalide : vérifier les options.',flush=True);return
    print('Bookit Auto 0.5.0 | mode '+cfg['mode']+' | Europe/Brussels',flush=True)
    if cfg['mode']=='diagnostic':run_once(cfg,root,datetime.now(TZ),False)
    if cfg['mode']=='schedule':print('Planification active à '+cfg['trigger'].strftime('%H:%M')+' ; une tentative par jour sélectionné.',flush=True)
    while True:
        now=datetime.now(TZ)
        if cfg['mode']=='schedule' and due(now,cfg) and claim(root/'attempts'/(now.date().isoformat()+'.lock')):
            run_once(cfg,root,now,True)
        clock.sleep(1 if cfg['mode']=='schedule' else 30)

if __name__=='__main__':main()
