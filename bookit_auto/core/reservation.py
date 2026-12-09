"""Explicitly confirmed single personal booking; no automatic checkout retries."""
import json, os, secrets
import requests
from bs4 import BeautifulSoup
import app, engine


def submit_once(session, day, start, end, data, events, ask=input, directory=None):
    # Separate from dry-run transport; strictly one verified endpoint and no redirects.
    if len(data)!=3 or dict(data).get('returnUrl')!='/seat/'+str(app.IDS['seat_id']) or dict(data).get('logoutUrl')!='logout' or not str(dict(data).get('session','')).isdigit():
        raise engine.Stop('Structure finale non reconnue')
    print(f"RESERVATION REELLE : place {app.IDS['seat_id']}, {day.isoformat()}, {start:%H:%M}–{end:%H:%M}",flush=True)
    if ask('Tape RESERVER uniquement si tu as besoin de ce créneau : ').strip()!='RESERVER':
        events.append({'test':'booking_confirmation','result':'cancelled'});return
    if directory is None:raise ValueError('persistent_guard_directory_required')
    directory.mkdir(parents=True,exist_ok=True)
    guard=directory/(day.isoformat()+'.json')
    record={'date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seat_id':app.IDS['seat_id'],'lid':app.IDS.get('lid'),'state':'submitted_or_unknown'}
    try:
        with guard.open('x',encoding='utf-8') as f:json.dump(record,f);f.flush();os.fsync(f.fileno())
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    except FileExistsError:
        events.append({'test':'booking_confirmation','result':'duplicate_guard'});print('Une soumission existe déjà pour cette date. Vérifie Bookit.');return
    events.append({'test':'booking_confirmation','result':'sending_once',**{k:v for k,v in record.items() if k!='state'}})
    try:
        r=session.request('POST', app.BASE+'/ajax/equipment/checkout', files=[(k,(None,str(v))) for k,v in data], headers={'Accept':'application/json, text/javascript, */*; q=0.01','X-Requested-With':'XMLHttpRequest','Origin':app.BASE,'Referer':app.BASE+'/spaces/auth'},timeout=(15,45),allow_redirects=False)
        try: html=r.json()
        except ValueError: html=None
        ok=r.status_code==200 and isinstance(html,str) and bool(BeautifulSoup(html,'html.parser').select_one('.s-lc-eq-success-title'))
    except requests.RequestException:
        events.append({'test':'booking_result','result':'unknown'});print('Résultat incertain : vérifie Bookit. Ne relance pas.');return
    if not ok:
        events.append({'test':'booking_result','result':'unknown','status':r.status_code});print('Confirmation non reconnue : vérifie Bookit. Ne relance pas.');return
    record['state']='confirmed'
    tmp=guard.with_name(guard.name+'.'+secrets.token_hex(8)+'.tmp')
    try:
        with tmp.open('x',encoding='utf-8') as f:json.dump(record,f);f.flush();os.fsync(f.fileno())
        os.replace(tmp,guard)
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:tmp.unlink(missing_ok=True)
    events.append({'test':'booking_result','result':'confirmed','status':r.status_code});print('Réservation confirmée par le serveur. Vérifie aussi ton compte Bookit.')
