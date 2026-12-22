"""Central mailbox routing and durable confirmation/cancellation reconciliation.
Route by exact local reservation, without relying on mail account aliases.
"""
import json, re, sqlite3, threading
from datetime import datetime,date,time
import mail_import, booking_history, libraries, reservation_actions
from persistence import atomic,exists

SUBJECTS={'réservation effectuée':'confirmation','réservation annulée':'no_show',"annulation d'une réservation":'cancellation'}
HOURS=re.compile(r'(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})\s+(?:(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+)?(\d{1,2})\s+([a-zéûôîàè]+)\s+(\d{4})',re.I)

def parse_fields(kind,library,label,hours,code=''):
    """Validate extracted MIME fields directly, without synthetic HA events."""
    if kind not in SUBJECTS.values():raise ValueError('subject')
    library=mail_import.single(library);label=mail_import.single(label)
    if not mail_import.LABEL.fullmatch(label):raise ValueError('label')
    m=HOURS.fullmatch(mail_import.single(hours))
    if not m:raise ValueError('hours')
    a,b,d,month,y=m.groups();day=date(int(y),mail_import.MONTHS[month.casefold()],int(d));start=time.fromisoformat(a.zfill(5));end=time.fromisoformat(b.zfill(5))
    if start>=end:raise ValueError('interval')
    code=mail_import.single(code) if kind=='confirmation' else ''
    if kind=='confirmation' and not re.fullmatch(r'[A-Z0-9]{3,8}',code):raise ValueError('code')
    return dict(kind=kind,day=day.isoformat(),start=start.strftime('%H:%M'),end=end.strftime('%H:%M'),label=label,code=code,library=library)

class Router:
    """Process durable previously accepted messages independently of IMAP ingestion."""
    def __init__(self,store):
        self.store_db=store;self.wake=threading.Event()
    def route_pending(self):
        for mid,msg in self.store_db.pending(None)[:3]:
            account,state=match_account(self.store_db,msg)
            if account:self.store_db.assign_mail(mid,account)
            else:self.store_db.finish_mail(mid,state)
    def start(self,stop):
        def run():
            while not stop.is_set():
                try:self.route_pending()
                except (ValueError,TypeError,KeyError,OverflowError,OSError,sqlite3.Error):
                    try:self.store_db.mail_audit('router','error',detail={'reason':'local_error'})
                    except (OSError,sqlite3.Error):pass
                self.wake.wait(10);self.wake.clear()
        threading.Thread(target=run,name='bookit-mail-router',daemon=True).start()

def normalized(s):return ' '.join(s.casefold().replace('–','-').split())

def exact_candidates(root,msg,catalogue,resolve=None,labels=None):
    labels={} if labels is None else labels
    candidates=[];unknown=False;intervals=[]
    history=booking_history.read(root,day=msg['day'])
    if msg['day'] in booking_history.invalid_guards(root,history):unknown=True
    for row in history:
        if (row['date'],row['start'],row['end'])!=(msg['day'],msg['start'],msg['end']):continue
        intervals.append(row)
        site=libraries.location(row,catalogue)
        if site is None:unknown=True;continue
        if normalized(site['name'])!=normalized(msg['library']):continue
        lid=row.get('lid') or (878 if row['seat_id'] in mail_import.KNOWN else None)
        k=(row['seat_id'],lid)
        if k not in labels:labels[k]=(resolve or public_label)(*k)
        label=labels[k]
        if label is None:unknown=True
        elif label==msg['label']:candidates.append(row)
    if msg['kind']=='confirmation':
        # Known codes distinguish successive versions. Never transfer an old code
        # to a new version, and never guess between several code-less attempts.
        linked=[];unlinked=[]
        for r in candidates:
            ref=reservation_actions.read_reference(root,r) if msg.get('cancel_ref') else None
            if ref:
                if ref['token']==msg['cancel_ref'] and (not ref.get('official_id') or not msg.get('official_id') or ref['official_id']==msg['official_id']):linked.append(r)
            else:unlinked.append(r)
        candidates=linked or unlinked
        known=[r for r in candidates if r['checkin_code']==msg['code']]
        if known:candidates=known
        else:candidates=[r for r in candidates if not r['checkin_code']]
    return candidates,unknown,intervals

def match_account(store,msg,resolve=None,today=None):
    """Only a unique exact reservation version may receive an anonymous message."""
    today=today or datetime.now(mail_import.TZ).date().isoformat()
    catalogue=store.catalogue();matches=[];linked=[];unknown=False;labels={}
    for a in store.list():
        ident=a['id'];root=store.root_for(ident)
        rows,uncertain,_=exact_candidates(root,msg,catalogue,resolve,labels)
        unknown=unknown or uncertain
        matches.extend([ident]*len(rows))
        if msg.get('cancel_ref'):
            for r in rows:
                ref=reservation_actions.read_reference(root,r)
                if ref and ref['token']==msg['cancel_ref'] and (not ref.get('official_id') or not msg.get('official_id') or ref['official_id']==msg['official_id']):linked.append(ident)
    if len(linked)==1:return linked[0],'pending'
    if len(linked)>1:return None,'review'
    if len(matches)>1:return None,'review'
    if len(matches)==1 and not unknown:return matches[0],'pending'
    return None,'review' if msg['day']<today else 'pending'

def reconcile(root,msg,resolve=None,catalogue=None):
    resolver=(lambda seat,lid:resolve(seat)) if resolve is not None else None
    candidates,unknown,intervals=exact_candidates(root,msg,catalogue or libraries.DEFAULT,resolver)
    if len(candidates)>1:return 'review'
    if unknown:return 'pending'
    if not candidates:return 'review' if intervals or msg['day']<datetime.now(mail_import.TZ).date().isoformat() else 'pending'
    row=candidates[0];cancel=booking_history.cancellation_path(root,row)
    if msg['kind']!='confirmation':
        atomic(cancel,json.dumps({'state':'cancelled_mail','kind':msg['kind']}).encode());return 'applied'
    if booking_history.released(root,row):return 'review' # Never resurrect a cancelled reservation.
    path=booking_history.code_path(root,row);old=row['checkin_code']
    if old and old!=msg['code']:return 'review'
    if not old and not atomic(path,msg['code'].encode(),exclusive=True):return 'review'
    if row['state']=='submitted_or_unknown':
        record=booking_history.booking_path(root,row);r=json.loads(record.read_text());r['state']='confirmed';atomic(record,json.dumps(r).encode())
    if msg.get('cancel_ref') and not reservation_actions.save_reference(root,row,msg):return 'review'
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
