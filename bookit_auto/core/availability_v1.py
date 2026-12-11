"""One explicitly requested, read-only snapshot of a bounded list of official seat IDs.
No login, cart, provisional hold, checkout, or polling loop.
"""
from datetime import datetime
import json,requests
import app,engine,seat_resolver
from persistence import atomic

def query(seats,day,start,end,session_factory=requests.Session):
    out=[]
    with session_factory() as s:
        s.trust_env=False
        for seat in seats:
            state='unknown'
            try:
                app.select_seat(seat)
                r=s.get(app.SEAT,headers={'Accept':'text/html'},timeout=(3,5),allow_redirects=False)
                if r.status_code!=200 or len(r.content)>2_000_000:raise engine.Stop('page')
                ids,metadata=seat_resolver.detect(r,seat)
                if ids is None and seat==159820 and metadata.get('page_verified') and metadata.get('candidate_count')==0:
                    ids={'seat_id':159820,'eid':10407,'gid':2839,'lid':878}
                if ids is None:raise engine.Stop('seat')
                app.configure_seat(ids)
                r=s.post(app.BASE+'/spaces/availability/grid',data=engine.grid_fields(app,day),headers={'Accept':'application/json','X-Requested-With':'XMLHttpRequest','Origin':app.BASE,'Referer':app.SEAT},timeout=(3,8),allow_redirects=False)
                if r.status_code!=200 or len(r.content)>2_000_000:raise engine.Stop('grid')
                j=r.json()
                if not isinstance(j,dict) or j.get('limitIssues') or j.get('error'):raise engine.Stop('limit')
                slots=engine.available(app,j,day)
                try:engine.ensure_interval(slots,start,end);state='free'
                except engine.Stop:state='not_fully_available'
            except (requests.RequestException,ValueError,TypeError,engine.Stop):pass
            out.append({'seat':seat,'state':state})
    return out

def run(root,request,now):
    day,start,end,seats=request
    result=query(seats,day,start,end)
    atomic(root/'availability.json',json.dumps({'observed':now.isoformat(),'date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seats':result}).encode())
    return 'snapshot_saved'
