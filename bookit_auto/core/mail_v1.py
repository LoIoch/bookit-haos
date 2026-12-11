"""Central mailbox routing and durable confirmation/cancellation reconciliation.
The mailbox alias must be assigned by trusted HA mailbox rules, not by arbitrary body text.
"""
import json, re, sqlite3
from email.utils import parseaddr
from datetime import datetime,date,time
from html import unescape
from dataclasses import asdict
import mail_import, booking_history, libraries
from persistence import atomic,exists

SUBJECTS={'réservation effectuée':'confirmation','réservation annulée':'no_show',"annulation d'une réservation":'cancellation'}
HOURS=re.compile(r'(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})\s+(?:(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+)?(\d{1,2})\s+([a-zéûôîàè]+)\s+(\d{4})',re.I)

def parse(data,entry):
    if not isinstance(data,dict) or not entry or data.get('entry_id')!=entry or data.get('initial') is not True:raise ValueError('untrusted_event')
    if str(data.get('folder','')).casefold()!='bookit':raise ValueError('wrong_folder')
    subject=re.sub(r'^(?:(?:FW|FWD|TR)\s*:\s*)+','',str(data.get('subject','')),flags=re.I).casefold()
    match=re.fullmatch(r'uliège library\s*[-–]\s*(.+)',subject)
    if not match or match[1] not in SUBJECTS:raise ValueError('subject')
    kind=SUBJECTS[match[1]];custom=data.get('custom')
    if isinstance(custom,str):
        if len(custom)>16000:raise ValueError('size')
        custom=json.loads(custom)
    if not isinstance(custom,dict):raise ValueError('custom')
    account=mail_import.single(custom.get('account')).casefold()
    library=mail_import.single(custom.get('library'))
    label=mail_import.single(custom.get('place'))
    if not mail_import.LABEL.fullmatch(label):raise ValueError('label')
    m=HOURS.fullmatch(mail_import.single(custom.get('horaire')))
    if not m:raise ValueError('hours')
    a,b,d,month,y=m.groups();day=date(int(y),mail_import.MONTHS[month.casefold()],int(d));start=time.fromisoformat(a.zfill(5));end=time.fromisoformat(b.zfill(5))
    if start>=end:raise ValueError('interval')
    code=mail_import.single(custom.get('code')) if kind=='confirmation' else ''
    if kind=='confirmation' and not re.fullmatch(r'[A-Z0-9]{3,8}',code):raise ValueError('code')
    return account,dict(kind=kind,day=day.isoformat(),start=start.strftime('%H:%M'),end=end.strftime('%H:%M'),label=label,code=code,library=library)

class Listener(mail_import.Listener):
    def __init__(self,store,entry=None):
        super().__init__(store.root,None,entry or '');self.store_db=store;self.live_config=entry is None
    def process_pending(self):pass # durable inbox is drained by the account coordinator
    def handle(self,obj):
        event=obj.get('event')
        if obj.get('type')!='event' or obj.get('id')!=1 or not isinstance(event,dict) or event.get('event_type')!='imap_content':return
        self.received+=1;self.last_at=datetime.now(mail_import.TZ).isoformat(timespec='seconds');self.reason=None
        try:
            data=event.get('data');rows=self.store_db.list()
            entry=self.store_db.setting('imap_entry') if self.live_config else self.entry_id
            if self.live_config and not self.store_db.imap_enabled():raise ValueError('disabled')
            if len(rows)>1 and not entry:raise ValueError('entry_required_multi')
            if not isinstance(data,dict):raise ValueError('invalid_event')
            if entry and data.get('entry_id')!=entry:raise ValueError('wrong_entry')
            try:
                email,payload=parse(data,entry)
                account=next((a['id'] for a in rows if a['email']==email),None)
            except ValueError:
                # Legacy direct confirmations: optional entry filter for owner only.
                if len(rows)!=1:raise ValueError('invalid_multi_message')
                reason=mail_import.filter_reason(data,entry)
                if reason:raise ValueError(reason)
                if parseaddr(str(data.get('sender','')))[1].casefold()!='alerts@mail.libcal.com':raise ValueError('wrong_sender')
                old=mail_import.parse_event(data,datetime.now(mail_import.TZ).date())
                if old is None:raise ValueError('invalid_confirmation')
                account='owner';payload={**asdict(old),'kind':'confirmation','library':'Santé – CHU'}
            if account is None:raise ValueError('unmapped_account')
            if self.store_db.enqueue(account,payload):self.count+=1;self.last='queued'
            else:self.last='duplicate'
        except (ValueError,TypeError,KeyError,OverflowError,OSError,sqlite3.Error) as exc:
            self.last='ignored_or_error'
            known={'disabled','entry_required_multi','invalid_event','wrong_entry','invalid_multi_message','wrong_folder','not_initial','wrong_subject','wrong_sender','invalid_confirmation','unmapped_account','inbox_full'}
            self.reason=str(exc) if isinstance(exc,ValueError) and str(exc) in known else 'local_error'


def normalized(s):return ' '.join(s.casefold().replace('–','-').split())

def reconcile(root,msg,resolve=None,catalogue=None):
    # Never infer a different seat/account or erase a submission guard.
    candidates=[r for r in booking_history.read(root) if r['date']==msg['day'] and r['start']==msg['start'] and r['end']==msg['end']]
    if len(candidates)!=1:return 'review' if msg['day']<datetime.now(mail_import.TZ).date().isoformat() else 'pending'
    row=candidates[0];site=libraries.location(row,catalogue or libraries.DEFAULT)
    if site is None or normalized(site['name'])!=normalized(msg.get('library','')):return 'review'
    lid=row.get('lid') or (878 if row['seat_id'] in mail_import.KNOWN else None)
    label=resolve(row['seat_id']) if resolve is not None else public_label(row['seat_id'],lid)
    if label!=msg['label']:return 'pending' if label is None else 'review'
    day=msg['day'];cancel=root/'cancellations'/(day+'.json')
    if msg['kind']!='confirmation':
        atomic(cancel,json.dumps({'state':'cancelled_mail','kind':msg['kind']}).encode());return 'applied'
    if exists(cancel):return 'review' # order may be ambiguous; don't resurrect
    path=root/'checkin_codes'/(day+'.txt');old=booking_history.read_code(root,day)
    if old and old!=msg['code']:return 'review'
    if not old and not atomic(path,msg['code'].encode(),exclusive=True):return 'review'
    if row['state']=='submitted_or_unknown':
        # The exact trusted confirmation resolves the uncertainty, not another POST.
        guard=root/'bookings'/(day+'.json');r=json.loads(guard.read_text());r['state']='confirmed';atomic(guard,json.dumps(r).encode())
    return 'applied'

# New location resolver: match the actual official seat page and exact location ID.
def public_label(seat,lid):
    if lid==878 and seat in mail_import.KNOWN:return mail_import.KNOWN[seat]
    if type(seat) is not int or not 1<=seat<=999999999 or type(lid) is not int:return None
    import requests,seat_resolver
    from bs4 import BeautifulSoup
    try:
        with requests.Session() as s:
            s.trust_env=False;r=s.get('https://bookit.lib.uliege.be/seat/'+str(seat),timeout=(3,5),allow_redirects=False)
        if r.status_code!=200 or len(r.content)>2_000_000:return None
        ids,_=seat_resolver.detect(r,seat)
        if not ids or ids['lid']!=lid:return None
        labels=set(mail_import.LABEL.findall(' '.join(t.get_text(' ',strip=True) for t in BeautifulSoup(r.text,'html.parser').select('title,h1,h2'))))
        return next(iter(labels)) if len(labels)==1 else None
    except (requests.RequestException,ValueError,TypeError):return None
