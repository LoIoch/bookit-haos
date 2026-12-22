"""Reservation records are evidence, not day locks. Legacy date records remain readable."""
from datetime import date
import json,re,secrets
from persistence import atomic,sync_directory,ensure_directory,exists

KEY=re.compile(r'\d{4}-\d{2}-\d{2}(?:--[a-f0-9]{24})?')
STATES={'confirmed','submitted_or_unknown','refused'}

def key(row):return row.get('booking_id',row['date'])

def valid_key(value):
    return isinstance(value,str) and KEY.fullmatch(value) and date.fromisoformat(value[:10]).isoformat()==value[:10]

def booking_path(root,row):return root/'bookings'/(key(row)+'.json')
def code_path(root,row):return root/'checkin_codes'/(key(row)+'.txt')
def cancellation_path(root,row):return root/'cancellations'/(key(row)+'.json')
def cancelled(root,row):return exists(cancellation_path(root,row))
def checkout_path(root,row):return root/'checkout_actions'/(key(row)+'.json')
def checkout_state(root,row):
    p=checkout_path(root,row)
    try:
        if not exists(p):return None
        if p.is_symlink() or p.stat().st_size>4096:return 'unknown'
        state=json.loads(p.read_text()).get('result')
        return state if state in ('sending','confirmed','refused','email_required','unknown') else 'unknown'
    except (OSError,ValueError,TypeError,AttributeError):return 'unknown'
def released(root,row):return cancelled(root,row) or checkout_state(root,row)=='confirmed'
def checkin_blocked(root,row):return cancelled(root,row) or checkout_state(root,row) is not None


def record_attempt(directory,record):
    """Use the old filename for the first reservation, then append new identities.
    An existing or invalid old record never blocks a fresh intent and is not overwritten.
    """
    day=record['date']
    if not valid_key(day) or len(day)!=10:raise ValueError('invalid_date')
    data=json.dumps(record).encode()
    path=directory/(day+'.json')
    if not exists(path) and atomic(path,data,exclusive=True):return path
    for _ in range(3):
        path=directory/(day+'--'+secrets.token_hex(12)+'.json')
        if atomic(path,data,exclusive=True):return path
    raise OSError('reservation_identity_unavailable')

def load(path):
    if not valid_key(path.stem) or path.is_symlink() or path.stat().st_size>16384:return None
    row=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(row,dict) or row.get('date')!=path.stem[:10] or row.get('state') not in STATES or type(row.get('seat_id')) is not int:return None
    return row

def read(root,since=None,limit=None,*,include_refused=False,day=None):
    out=[]
    for p in (root/'bookings').glob(day+'*.json' if day is not None else '*.json'):
        if day is not None and p.stem[:10]!=day:continue
        if since and p.stem[:10]<since:continue
        try:
            row=load(p)
            if row is None or row['state']=='refused' and not include_refused:continue
            code=read_code(root,p.stem)
            out.append({**{k:row.get(k) for k in ('date','start','end','seat_id','state','lid','operation_id','submitted_at')},'booking_id':p.stem,'checkin_code':code})
        except (OSError,ValueError,TypeError,AttributeError):continue
    out.sort(key=lambda r:(r['date'],r.get('submitted_at') or '',key(r)),reverse=True)
    return out if limit is None else out[:limit]

def satisfies(root,day,start,end,seats):
    """A planned intention already fulfilled need not be dispatched again.
    Explicit new requests still go through Bookit, which has final authority.
    """
    day=day.isoformat() if isinstance(day,date) else day
    if not start or not end:return False
    start=start.strftime('%H:%M') if hasattr(start,'strftime') else start
    end=end.strftime('%H:%M') if hasattr(end,'strftime') else end
    return any(r['state']=='confirmed' and not released(root,r) and r['start']==start and r['end']==end and r['seat_id'] in seats for r in read(root,day=day))

def by_day(root,history):
    """Prefer a live confirmed row over unknown/annulled rows in compact summaries.
    The detailed calendar lists every record independently.
    """
    out={}
    def rank(r):return 0 if released(root,r) else 2 if r['state']=='confirmed' else 1
    for row in history:
        old=out.get(row['date'])
        if old is None or rank(row)>rank(old):out[row['date']]=row
    return out

def invalid_guards(root,history):
    """Invalid history requires review but no longer locks a date."""
    known={key(r) for r in history}
    dates=set()
    for path in (root/'bookings').glob('*.json'):
        try:
            if not valid_key(path.stem) or path.stem in known:continue
            row=load(path)
            if row is not None:continue
            dates.add(path.stem[:10])
        except (OSError,ValueError,TypeError,AttributeError):
            if KEY.fullmatch(path.stem):dates.add(path.stem[:10])
    return sorted(dates,reverse=True)

def read_code(root,identity):
    try:
        if not valid_key(identity):return ''
        p=root/'checkin_codes'/(identity+'.txt')
        if p.is_symlink() or p.stat().st_size>128:return ''
        v=p.read_text(encoding='utf-8').strip()
        return v if re.fullmatch(r'[A-Za-z0-9-]{1,32}',v) else ''
    except (OSError,UnicodeError,ValueError):return ''

def set_code(root,form):
    if set(form) not in ({'csrf','date','code'},{'csrf','date','code','booking_id'}) or any(len(v)!=1 for v in form.values()):raise ValueError('invalid_form')
    day=form['date'][0];code=form['code'][0].strip();identifier=form.get('booking_id',[None])[0]
    if date.fromisoformat(day).isoformat()!=day or code and not re.fullmatch(r'[A-Za-z0-9-]{1,32}',code):raise ValueError('invalid_code')
    rows=[r for r in read(root) if r['date']==day and r['state']=='confirmed' and not released(root,r) and (identifier is None or key(r)==identifier)]
    if len(rows)!=1:raise ValueError('not_confirmed')
    p=code_path(root,rows[0]);ensure_directory(p.parent)
    if not code:
        p.unlink(missing_ok=True);sync_directory(p.parent)
        return 'code_saved'
    atomic(p,code.encode('utf-8'));return 'code_saved'
