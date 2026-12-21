"""Import only matching confirmation events from HA's IMAP integration.
No mailbox credentials, raw email, or codes in logs. No Bookit check-in calls.
"""
from datetime import date, time, timedelta, datetime
from zoneinfo import ZoneInfo
from html import unescape
from dataclasses import dataclass, field
import json, os, re, threading
from persistence import atomic
import time as clock
import requests
import websocket
from bs4 import BeautifulSoup
import booking_history, seat_resolver

TZ = ZoneInfo('Europe/Brussels')
WS = 'ws://supervisor/core/websocket'
MONTHS = dict(zip('janvier février mars avril mai juin juillet août septembre octobre novembre décembre'.split(), range(1,13)))
LABEL = re.compile(r'\b[A-ZÉÈÊÀÛÎÇ]{2,20}-[0-9]{3}\b')
SUBJECT = re.compile(r'(?:(?:FW|FWD|TR)\s*:\s*)*ULiège Library\s*[-–]\s*Réservation effectuée', re.I)
# Verified by the earlier booking reports and the user's corresponding confirmation.
KNOWN = {159820: 'ROUGE-059', 159821: 'ROUGE-060'}

@dataclass(frozen=True)
class Confirmation:
    day: str
    start: str
    end: str
    label: str
    code: str = field(repr=False)


def single(value):
    if isinstance(value,list):
        if len(value)!=1: raise ValueError('ambiguous_field')
        value=value[0]
    if not isinstance(value,str) or not 1<=len(value)<=2048: raise ValueError('invalid_field')
    return ' '.join(unescape(value).split())


def filter_reason(data, entry_id=''):
    if not isinstance(data,dict): return 'invalid_event'
    folder=data.get('folder')
    if not isinstance(folder,str) or folder.casefold()!='bookit': return 'wrong_folder'
    if entry_id and data.get('entry_id')!=entry_id: return 'wrong_entry'
    if data.get('initial') is not True: return 'not_initial'
    if not isinstance(data.get('subject'),str) or not SUBJECT.fullmatch(data['subject'].strip()): return 'wrong_subject'
    return None


def parse_event(data, today):
    if filter_reason(data): return None
    custom=data.get('custom')
    if isinstance(custom,str):
        if len(custom)>8192: return None
        try: custom=json.loads(custom)
        except ValueError: return None
    if not isinstance(custom,dict) or custom.get('type')!='bookit_reservation': return None
    try:
        code=single(custom.get('code'))
        if not re.fullmatch(r'[A-Z0-9]{3,8}',code): return None
        place=single(custom.get('lieu'))
        if not re.search(r'Santé\s*[-–]\s*CHU',place,re.I): return None
        labels=set(LABEL.findall(place))
        if len(labels)!=1: return None
        hours=single(custom.get('horaire'))
        m=re.fullmatch(r'(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})\s+(?:(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+)?(\d{1,2})\s+([a-zéûôîàè]+)\s+(\d{4})',hours,re.I)
        if not m: return None
        a,b,d,month,y=m.groups(); day=date(int(y),MONTHS[month.casefold()],int(d))
        start=time.fromisoformat(a.zfill(5)); end=time.fromisoformat(b.zfill(5))
        if not today<=day<=today+timedelta(days=4) or start>=end: return None
        return Confirmation(day.isoformat(),start.strftime('%H:%M'),end.strftime('%H:%M'),next(iter(labels)),code)
    except (ValueError,TypeError,KeyError,OverflowError): return None


def official_label(seat):
    if seat in KNOWN: return KNOWN[seat]
    if type(seat) is not int or not 1<=seat<=999999999: return None
    try:
        with requests.Session() as s:
            s.trust_env=False
            r=s.get('https://bookit.lib.uliege.be/seat/'+str(seat),headers={'Accept':'text/html'},timeout=(3,5),allow_redirects=False)
        if r.status_code!=200 or len(r.content)>2_000_000: return None
        ids,_=seat_resolver.detect(r,seat)
        if ids is None or ids['lid']!=878: return None
        soup=BeautifulSoup(r.text,'html.parser')
        labels=set(LABEL.findall(' '.join(t.get_text(' ',strip=True) for t in soup.select('title,h1,h2'))))
        return next(iter(labels)) if len(labels)==1 else None
    except (requests.RequestException,ValueError,TypeError): return None


def matching(root, msg):
    rows=[r for r in booking_history.read(root) if r['date']==msg.day and r['start']==msg.start and r['end']==msg.end and r['state']=='confirmed' and not booking_history.cancelled(root,r) and (r['lid']==878 or (r['lid'] is None and r['seat_id'] in KNOWN))]
    return rows[0] if len(rows)==1 else None


def store(root,msg,resolve=official_label,gate=None):
    if gate is not None and not gate.acquire(False):return 'busy'
    try:row=matching(root,msg)
    finally:
        if gate is not None:gate.release()
    if row is None: return 'no_match'
    label=resolve(row['seat_id'])
    if label is None: return 'seat_unverified'
    if label!=msg.label: return 'no_match'
    # Resolve public metadata without holding the scheduler's mutex.
    if gate is not None and not gate.acquire(False):
        return 'busy'
    try:
        again=matching(root,msg)
        if again is None or booking_history.key(again)!=booking_history.key(row): return 'no_match'
        if again['checkin_code']: return 'duplicate' if again['checkin_code']==msg.code else 'conflict'
        target=booking_history.code_path(root,again)
        if atomic(target, msg.code.encode('utf-8'), exclusive=True):
            return 'imported'
        return 'duplicate' if booking_history.read_code(root,booking_history.key(again))==msg.code else 'conflict'
    finally:
        if gate is not None:gate.release()


def receive(ws):
    raw=ws.recv()
    if not isinstance(raw,str) or not 0<len(raw)<=100_000: raise ValueError('invalid_message')
    obj=json.loads(raw)
    if not isinstance(obj,dict): raise ValueError('invalid_message')
    return obj


def subscribe(ws, token):
    if receive(ws).get('type')!='auth_required': raise ValueError('auth_required')
    ws.send(json.dumps({'type':'auth','access_token':token}))
    if receive(ws).get('type')!='auth_ok': raise ValueError('auth_failed')
    ws.send(json.dumps({'id':1,'type':'subscribe_events','event_type':'imap_content'}))
    reply=receive(ws)
    if reply.get('type')!='result' or reply.get('id')!=1 or reply.get('success') is not True: raise ValueError('subscription_failed')


class Listener:
    def __init__(self,root,gate,entry_id=''):
        self.root=root; self.gate=gate; self.entry_id=entry_id; self.connection='connecting'; self.last='waiting'
        self.count=0; self.received=0; self.last_at=None; self.reason=None
        self.pending=[]

    def status(self):
        return {'mail_connection':self.connection,'mail_result':self.last,'mail_count':self.count,'mail_last_at':self.last_at,'mail_received':self.received,'mail_reason':self.reason,'mail_pending':len(self.pending)}

    def handle(self,obj):
        event=obj.get('event')
        if obj.get('type')!='event' or obj.get('id')!=1 or not isinstance(event,dict) or event.get('event_type')!='imap_content': return
        self.received+=1
        data=event.get('data')
        self.last_at=datetime.now(TZ).isoformat(timespec='seconds')
        self.reason=filter_reason(data,self.entry_id)
        if self.reason: self.last='ignored'; return
        msg=parse_event(data,datetime.now(TZ).date())
        if msg is None: self.last='ignored'; self.reason='invalid_confirmation'; return
        # Keep a bounded, volatile queue instead of blocking WebSocket reception
        # during the booking opening. Never persist an unmatched email/code.
        if msg not in self.pending:
            if len(self.pending)>=50:
                self.last='queue_full';return
            self.pending.append(msg)
        self.process_pending()

    def process_pending(self):
        if not self.pending:return
        if not self.gate.acquire(False):
            self.last='busy';return
        self.gate.release()
        for msg in self.pending[:3]:
            if msg.day < datetime.now(TZ).date().isoformat():
                self.pending.remove(msg);continue
            try: result=store(self.root,msg,gate=self.gate)
            except (OSError,ValueError): result='local_error'
            self.last=result; self.last_at=datetime.now(TZ).isoformat(timespec='seconds')
            if result=='busy':return
            self.pending.remove(msg)
            if result=='imported': self.count+=1
            print('Import Bookit IMAP : '+result,flush=True)

    def set_connection(self,state):
        self.connection=state
    def run(self):
        delay=2
        while True:
            ws=None
            try:
                token=os.environ.get('SUPERVISOR_TOKEN')
                if not token: self.set_connection('no_token'); clock.sleep(30); continue
                self.set_connection('connecting')
                ws=websocket.create_connection(WS,timeout=10,http_no_proxy=['supervisor'],redirect_limit=0,suppress_origin=True)
                subscribe(ws,token); self.set_connection('connected'); delay=2
                ws.settimeout(5); ping=None; seq=1; last_seen=clock.monotonic()
                while True:
                    self.process_pending()
                    try: obj=receive(ws)
                    except websocket.WebSocketTimeoutException:
                        if clock.monotonic()-last_seen<45:continue
                        if ping is not None:raise
                        seq+=1; ping=seq; last_seen=clock.monotonic()
                        ws.send(json.dumps({'id':ping,'type':'ping'})); continue
                    last_seen=clock.monotonic()
                    if obj.get('type')=='pong' and obj.get('id')==ping: ping=None
                    self.handle(obj)
            except (OSError,ValueError,websocket.WebSocketException): self.set_connection('disconnected')
            finally:
                if ws is not None:
                    try: ws.close(timeout=1)
                    except Exception: pass
            clock.sleep(delay); delay=min(60,delay*2)

    def start(self):
        threading.Thread(target=self.run,name='bookit-imap',daemon=True).start()
