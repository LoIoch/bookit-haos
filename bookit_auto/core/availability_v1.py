"""Read-only availability snapshots: no login, cart, provisional hold or checkout."""
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import json,requests
import app,engine,seat_resolver
from persistence import atomic

class ProbeUnavailable(engine.Stop):
    """Server unavailable: postpone the scan, not one retry per seat."""

class ProbeRefused(engine.Stop):
    """Stop the complete scan when Bookit signals a refusal or rate limit."""
    def __init__(self,message,retry_after=None):
        super().__init__(message);self.retry_after=retry_after

def backoff(now,value):
    from datetime import timedelta
    until=now+timedelta(minutes=30)
    if isinstance(value,str):
        try:
            if value.strip().isdigit():until=max(until,now+timedelta(seconds=int(value.strip())))
            else:
                t=parsedate_to_datetime(value)
                if t.tzinfo is not None:until=max(until,t.astimezone(now.tzinfo))
        except (ValueError,TypeError,OverflowError):pass
    return until

def verify(r):
    retry=getattr(r,'headers',{}).get('Retry-After')
    if r.status_code in (401,403,429) or isinstance(retry,str) and retry.strip():
        raise ProbeRefused('server_refused',retry if isinstance(retry,str) else None)
    if r.status_code>=500 or r.status_code==408:raise ProbeUnavailable('server_unavailable')
    if r.status_code!=200 or len(r.content)>2_000_000:raise engine.Stop('response')

def probe(s,seat,day,*,metadata_cache=None):
    original=app.IDS.copy()
    try:
        app.select_seat(seat)
        ids=metadata_cache.get(seat) if metadata_cache is not None else None
        if ids is None:
            r=s.get(app.SEAT,headers={'Accept':'text/html'},timeout=(3,5),allow_redirects=False)
            verify(r)
            ids,metadata=seat_resolver.detect(r,seat)
            if ids is None and seat==159820 and metadata.get('page_verified') and metadata.get('candidate_count')==0:
                ids={'seat_id':159820,'eid':10407,'gid':2839,'lid':878}
            if ids is None:raise engine.Stop('seat')
            if metadata_cache is not None:metadata_cache[seat]=ids
        app.configure_seat(ids)
        r=s.post(app.BASE+'/spaces/availability/grid',data=engine.grid_fields(app,day),headers={'Accept':'application/json','X-Requested-With':'XMLHttpRequest','Origin':app.BASE,'Referer':app.SEAT},timeout=(3,8),allow_redirects=False)
        verify(r);j=r.json()
        if not isinstance(j,dict):raise engine.Stop('grid')
        if j.get('limitIssues') or j.get('error'):raise ProbeRefused('server_refused')
        return engine.available(app,j,day)
    finally:
        # A failed public lookup must not leave the reusable worker with a partial
        # identity. A subsequent operation chooses/configures its own seat.
        if len(original)==4:app.configure_seat(original)
        else:app.select_seat(original['seat_id'])


def query(seats,day,start,end,session_factory=requests.Session):
    out=[]
    with session_factory() as s:
        s.trust_env=False
        for seat in seats:
            state='unknown'
            try:
                slots=probe(s,seat,day)
                try:engine.ensure_interval(slots,start,end);state='free'
                except engine.Stop:state='not_fully_available'
            except (ProbeRefused,ProbeUnavailable,requests.RequestException):
                out.append({'seat':seat,'state':'unknown'})
                break
            except (ValueError,TypeError,engine.Stop):pass
            out.append({'seat':seat,'state':state})
    return out

def run(root,request,now):
    day,start,end,seats=request
    result=query(seats,day,start,end)
    atomic(root/'availability.json',json.dumps({'observed':now.isoformat(),'date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seats':result}).encode())
    return 'snapshot_saved'
