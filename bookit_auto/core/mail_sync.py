"""Sole automatic mail ingestion: read-only Gmail IMAP, durable UID cursor."""
import email, imaplib, ssl, threading, re, json, sqlite3, hashlib, time
from email.policy import default
from email.utils import parseaddr
from datetime import datetime, timedelta, timezone
from html import unescape
from bs4 import BeautifulSoup
import mail_v1, mail_import, http_audit, reservation_actions, configuration

LIMIT=512*1024
MONTHS='Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()

def text_parts(msg):
    if msg.get_content_disposition()=='attachment' or msg.get_content_type()=='message/rfc822':return
    if msg.is_multipart():
        for part in msg.iter_parts():yield from text_parts(part)
    else:yield msg


def calendar_identity(msg,payload,token):
    """The attached ICS exposes LibCal-Equipment-<numeric ID>, not the cart ID."""
    ids=set()
    for part in msg.walk():
        if part.get_content_type()!='text/calendar':continue
        value=part.get_content()
        if not isinstance(value,str) or len(value)>65536:continue
        text=re.sub(r'\r?\n[ \t]','',value)
        refs=set(re.findall(r'https://bookit\.lib\.uliege\.be/equipment/cancel\?id=([a-f0-9]{12})(?![a-zA-Z0-9_-])',text))
        uid=re.findall(r'(?m)^UID:LibCal-Equipment-([1-9][0-9]{0,15})\r?$',text)
        if refs!={token} or len(uid)!=1:continue
        try:
            dates=[]
            for field in ('DTSTART','DTEND'):
                matches=re.findall(r'(?m)^'+field+r':([0-9]{8}T[0-9]{6}Z)\r?$',text)
                if len(matches)!=1:raise ValueError('calendar_time')
                dates.append(datetime.strptime(matches[0],'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc).astimezone(mail_import.TZ))
            if dates[0].date().isoformat()==dates[1].date().isoformat()==payload['day'] and (dates[0].strftime('%H:%M'),dates[1].strftime('%H:%M'))==(payload['start'],payload['end']):ids.add(uid[0])
        except ValueError:continue
    if len(ids)>1:raise ValueError('ambiguous_content')
    return next(iter(ids),None)

def parse_mime(raw,forwarded,catalogue,key):
    msg=email.message_from_bytes(raw,policy=default)
    sender=parseaddr(str(msg.get('From','')))[1].casefold()
    if sender!='alerts@mail.libcal.com' and not forwarded:raise ValueError('wrong_sender')
    subject=re.sub(r'^(?:(?:FW|FWD|TR)\s*:\s*)+','',str(msg.get('Subject','')),flags=re.I).casefold()
    m=re.fullmatch(r'uliège library\s*[-–]\s*(.+)',subject)
    if not m or m[1] not in mail_v1.SUBJECTS:raise ValueError('subject')
    kind=mail_v1.SUBJECTS[m[1]]
    parts=[];refs=set();tokens=set()
    # Ignore attached messages and files; inspect the actual text/html alternatives.
    for part in text_parts(msg):
        if part.get_content_maintype()!='text' or part.get_content_disposition()=='attachment' or part.get_content_type() not in ('text/plain','text/html'):continue
        value=part.get_content()
        if not isinstance(value,str):continue
        soup=BeautifulSoup(value,'html.parser') if part.get_content_type()=='text/html' or '<html' in value.lower() else None
        if soup:
            parts.append(soup.get_text(' ',strip=True))
            for link in soup.select('a[href]'):
                token=reservation_actions.token_from_url(link['href'])
                if token:tokens.add(token)
                target=http_audit.url_evidence(link['href'],key)
                if target.get('reservation_reference_fingerprint'):refs.add(target['reservation_reference_fingerprint'])
        else:
            parts.append(value)
            for url in re.findall(r'https://bookit\.lib\.uliege\.be/equipment/cancel\?id=[A-Za-z0-9_-]+',value):
                token=reservation_actions.token_from_url(url)
                if token:tokens.add(token)
                fp=http_audit.url_evidence(url,key).get('reservation_reference_fingerprint')
                if fp:refs.add(fp)
    payloads=[]
    for part in parts:
        text=' '.join(unescape(part).split())
        hours=list(mail_v1.HOURS.finditer(text))
        if len(hours)!=1:continue
        hour=hours[0]
        if kind in ('confirmation','no_show'):
            site=re.search(r'Lieu\s*:\s*(.*?)\s*Heure et jour\s*:',text,re.I)
            if not site:continue
            section=site[1]
            names=[v['name'] for v in catalogue.values() if mail_v1.normalized(section).startswith(mail_v1.normalized(v['name'])+' ') or mail_v1.normalized(section).startswith(mail_v1.normalized(v['name'])+',') or mail_v1.normalized(section)==mail_v1.normalized(v['name'])]
        else:
            section=text[max(0,hour.start()-90):hour.start()]
            names=[v['name'] for v in catalogue.values() if mail_v1.normalized(v['name']) in mail_v1.normalized(text)]
        labels=set(mail_import.LABEL.findall(section))
        if len(labels)!=1 or len(names)!=1:continue
        codes=set(re.findall(r'Code de check-in/check-out\s*:\s*([A-Z0-9]{3,8})\b',text))
        if kind=='confirmation' and len(codes)!=1:continue
        try:
            payload=mail_v1.parse_fields(kind,names[0],next(iter(labels)),hour[0],next(iter(codes),''))
        except (ValueError,TypeError,KeyError):continue
        if payload not in payloads:payloads.append(payload)
    if len(payloads)!=1 or len(refs)>1 or len(tokens)>1:raise ValueError('ambiguous_content')
    payload=payloads[0]
    if kind=='confirmation' and len(tokens)==1:
        payload['cancel_ref']=next(iter(tokens))
        identity=calendar_identity(msg,payload,payload['cancel_ref'])
        if identity:payload['official_id']=identity
    return payload,next(iter(refs),None)

def require(result):
    status,data=result
    if status!='OK':raise imaplib.IMAP4.error('imap_command_failed')
    return data

def sync_once(store,config,client_factory=imaplib.IMAP4_SSL,now=None):
    now=now or datetime.now(mail_import.TZ)
    clock_start=time.monotonic()
    if not re.fullmatch(r'[A-Za-z0-9 _/-]{1,80}',config['folder']):raise ValueError('invalid_folder')
    identity=hashlib.sha256((config['email']+'\0'+config['folder']).encode()).hexdigest()
    old=json.loads(store.setting('mail_sync_cursor','{}'))
    with client_factory('imap.gmail.com',993,ssl_context=ssl.create_default_context(),timeout=12) as client:
        require(client.login(config['email'],config['password']))
        require(client.select('"'+config['folder']+'"',readonly=True))
        _,values=client.response('UIDVALIDITY')
        if not values or not values[0] or not re.fullmatch(rb'[0-9]+',values[0]):raise ValueError('uidvalidity')
        valid=values[0].decode()
        last=int(old.get('uid',0)) if old.get('identity')==identity and old.get('validity')==valid and old.get('reference_schema')==1 else 0
        since=now.date()-timedelta(days=7)
        data=require(client.uid('SEARCH',None,'SINCE',f'{since.day:02d}-{MONTHS[since.month-1]}-{since.year}'))
        uids=sorted({int(u) for u in (data[0] or b'').split() if int(u)>last})
        scanned=0;started=time.monotonic()
        for uid in uids[:30]:
            if store.mail_sync_config()!=config:break
            if time.monotonic()-started>45:break
            if quiet(now+timedelta(seconds=time.monotonic()-clock_start),store.booking_trigger()):break
            sizes=require(client.uid('FETCH',str(uid),'(RFC822.SIZE)'))
            size_match=re.search(rb'RFC822.SIZE (\d+)',b' '.join(x for x in sizes if isinstance(x,bytes)))
            if not size_match:raise ValueError('message_size')
            if int(size_match[1])>LIMIT:
                store.mail_audit('gmail_sync','ignored',detail={'reason':'message_too_large','uid':uid})
            else:
                fetched=require(client.uid('FETCH',str(uid),'(BODY.PEEK[])'))
                raw=next((x[1] for x in fetched if isinstance(x,tuple) and isinstance(x[1],bytes)),None)
                if raw is None:raise ValueError('missing_message')
                if len(raw)>LIMIT:raise ValueError('message_size')
                try:
                    payload,reference=parse_mime(raw,store.setting('mail_forwarded')=='on',store.catalogue(),http_audit.installation_key(store.root))
                except (ValueError,TypeError,KeyError,LookupError) as exc:
                    reason=str(exc) if str(exc) in ('subject','wrong_sender','ambiguous_content') else 'invalid_mime'
                    store.mail_audit('gmail_sync','ignored',detail={'reason':reason,'uid':uid})
                else:
                    if payload['day']<now.date().isoformat():
                        store.mail_audit('gmail_sync','ignored',detail={'reason':'past_reservation','uid':uid})
                    else:store.enqueue('owner' if len(store.list())==1 else None,payload,source='gmail_sync',reference=reference,source_uid=uid)
            store.set_setting('mail_sync_cursor',json.dumps({'identity':identity,'validity':valid,'uid':uid,'reference_schema':1}))
            scanned+=1
        if scanned or not store.setting('mail_sync_last_success'):
            store.mail_audit('gmail_sync','scan_complete',detail={'messages':scanned})
        store.set_setting('mail_sync_last_success',now.isoformat())
        return scanned

def quiet(now,trigger):
    """Keep the live booking window clear even if the global time was adjusted."""
    t=configuration.trigger_time(trigger)
    return any(-180<=(now-datetime.combine(now.date()+timedelta(days=d),t,tzinfo=now.tzinfo)).total_seconds()<60 for d in (-1,0,1))

class SyncService:
    def __init__(self,store,stop,router=None):
        self.store=store;self.stop=stop;self.router=router
        self.wake=threading.Event();self.phase='waiting'
    def request(self):
        # Coalesced request: it cannot bypass the retry deadline or opening window.
        self.wake.set()
    def run(self):
        failures=0;retry_at=0
        while not self.stop.is_set():
            self.wake.clear()
            delay=60
            try:
                config=self.store.mail_sync_config()
                now=datetime.now(mail_import.TZ)
                remaining=retry_at-time.monotonic()
                if not config.get('enabled'):self.phase='disabled'
                elif quiet(now,self.store.booking_trigger()):self.phase='paused';delay=15
                elif remaining>0:self.phase='error';delay=min(60,remaining)
                else:
                    self.phase='checking'
                    sync_once(self.store,config,now=now)
                    if failures:self.store.mail_audit('gmail_sync','recovered')
                    self.store.set_setting('mail_sync_last_error','')
                    self.phase='ready';failures=0;retry_at=0
                    if self.router:self.router.wake.set()
            except (OSError,ValueError,TypeError,KeyError,imaplib.IMAP4.error,sqlite3.Error,ssl.SSLError) as exc:
                failures+=1;self.phase='error';delay=min(600,60*failures)
                retry_at=time.monotonic()+delay
                try:
                    self.store.set_setting('mail_sync_last_error',type(exc).__name__)
                    self.store.mail_audit('gmail_sync','error',detail={'exception_type':type(exc).__name__})
                except (OSError,sqlite3.Error):pass
            self.wake.wait(delay)

def start(store,stop,router=None):
    service=SyncService(store,stop,router)
    threading.Thread(target=service.run,name='bookit-gmail-sync',daemon=True).start()
    return service
