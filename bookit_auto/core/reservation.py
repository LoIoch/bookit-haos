"""Explicitly confirmed single personal booking; no automatic checkout retries."""

import flow
import json,secrets
from datetime import datetime,timezone
from persistence import atomic
import requests
from bs4 import BeautifulSoup
import app, engine, booking_history


def overlap_refusal(response):
    """Known explicit Bookit business refusal; a generic 500 remains uncertain."""
    if response.status_code!=500:return False
    body=getattr(response,'text','')
    if not isinstance(body,str) or len(body)>8192:return False
    text=' '.join(BeautifulSoup(body,'html.parser').get_text(' ',strip=True).casefold().split())
    return 'les réservations simultanées ne sont pas autorisées : vous avez déjà une autre réservation en parallèle à ce créneau.' in text

@flow.protocol
def submit_once(session, day, start, end, data, events, ask=input, directory=None, operation_id=None):
    # Separate from dry-run transport; strictly one verified endpoint and no redirects.
    if len(data)!=3 or dict(data).get('returnUrl')!='/seat/'+str(app.context().IDS['seat_id']) or dict(data).get('logoutUrl')!='logout' or not str(dict(data).get('session','')).isdigit():
        raise engine.Stop('Structure finale non reconnue')
    print(f"RESERVATION REELLE : place {app.context().IDS['seat_id']}, {day.isoformat()}, {start:%H:%M}–{end:%H:%M}",flush=True)
    if ask('Tape RESERVER uniquement si tu as besoin de ce créneau : ').strip()!='RESERVER':
        events.append({'test':'booking_confirmation','result':'cancelled'});return
    if directory is None:raise ValueError('persistent_guard_directory_required')
    record={'date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seat_id':app.context().IDS['seat_id'],'lid':app.context().IDS.get('lid'),'state':'submitted_or_unknown','operation_id':operation_id or secrets.token_hex(12),'submitted_at':datetime.now(timezone.utc).isoformat()}
    guard=(yield flow.blocking(booking_history.record_attempt,directory,record))
    events.append({'test':'booking_confirmation','result':'sending_once',**{k:v for k,v in record.items() if k!='state'},'booking_id':guard.stem})
    try:
        r=(yield flow.call(session.request,'POST', app.BASE+'/ajax/equipment/checkout', files=[(k,(None,str(v))) for k,v in data], headers={'Accept':'application/json, text/javascript, */*; q=0.01','X-Requested-With':'XMLHttpRequest','Origin':app.BASE,'Referer':app.BASE+'/spaces/auth'},timeout=(15,45),allow_redirects=False))
        try: html=r.json()
        except ValueError: html=None
        ok=r.status_code==200 and isinstance(html,str) and bool(BeautifulSoup(html,'html.parser').select_one('.s-lc-eq-success-title'))
    except requests.RequestException:
        events.append({'test':'booking_result','result':'unknown'});print('Résultat incertain : vérifie Bookit. Ne relance pas.');return
    overlap=not ok and overlap_refusal(r)
    if not ok and (overlap or r.status_code==429 or bool(getattr(r,'headers',{}).get('Retry-After')) and r.status_code>=400 or isinstance(html,dict) and bool(html.get('limitIssues'))):
        record['state']='refused'
        if overlap:record['refusal_reason']='overlapping_reservation'
        (yield flow.blocking(atomic,guard,json.dumps(record).encode()))
        events.append({'test':'booking_result','result':'refused','status':r.status_code,**({'reason':'overlapping_reservation'} if overlap else {})});return
    if not ok:
        events.append({'test':'booking_result','result':'unknown','status':r.status_code});print('Confirmation non reconnue : vérifie Bookit. Ne relance pas.');return
    record['state']='confirmed'
    (yield flow.blocking(atomic,guard, json.dumps(record).encode()))
    events.append({'test':'booking_result','result':'confirmed','status':r.status_code});print('Réservation confirmée par le serveur. Vérifie aussi ton compte Bookit.')
