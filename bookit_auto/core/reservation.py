"""Explicitly confirmed single personal booking; no automatic checkout retries."""
from datetime import date, datetime, time, timedelta
from pathlib import Path
import json, os
import requests
from bs4 import BeautifulSoup
import app, engine, diagnostic_bookit as diag
from diagnostic import report
from local_credentials import Credentials


def guard_dir():
    return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'MyUniCastToolkit' / 'bookit-bookings'


def submit_once(session, day, start, end, data, events, ask=input, directory=None):
    # Separate from dry-run transport; strictly one verified endpoint and no redirects.
    if len(data)!=3 or dict(data).get('returnUrl')!='/seat/'+str(app.IDS['seat_id']) or dict(data).get('logoutUrl')!='logout' or not str(dict(data).get('session','')).isdigit():
        raise engine.Stop('Structure finale non reconnue')
    print(f"RESERVATION REELLE : place {app.IDS['seat_id']}, {day.isoformat()}, {start:%H:%M}–{end:%H:%M}",flush=True)
    if ask('Tape RESERVER uniquement si tu as besoin de ce créneau : ').strip()!='RESERVER':
        events.append({'test':'booking_confirmation','result':'cancelled'});return
    directory=directory or guard_dir();directory.mkdir(parents=True,exist_ok=True)
    guard=directory/(day.isoformat()+'.json')
    record={'date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seat_id':app.IDS['seat_id'],'state':'submitted_or_unknown'}
    try:
        with guard.open('x',encoding='utf-8') as f:json.dump(record,f);f.flush();os.fsync(f.fileno())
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
    record['state']='confirmed';guard.write_text(json.dumps(record),encoding='utf-8')
    events.append({'test':'booking_result','result':'confirmed','status':r.status_code});print('Réservation confirmée par le serveur. Vérifie aussi ton compte Bookit.')


def booking(session, events, ask=input, today=None):
    today=today or date.today()
    raw=ask('Date souhaitée (AAAA-MM-JJ, vide = demain) : ').strip()
    try: day=date.fromisoformat(raw) if raw else today+timedelta(days=1)
    except ValueError: events.append({'test':'booking','result':'invalid_date'});return
    if not today<=day<=today+timedelta(days=3):events.append({'test':'booking','result':'invalid_date'});return
    if (guard_dir()/(day.isoformat()+'.json')).exists():
        events.append({'test':'booking_confirmation','result':'duplicate_guard'});print('Date déjà soumise : vérifier Bookit.');return
    c=diag.BookitDryRun(session,events);c.call('GET',app.SEAT)
    j=engine.post_json(app,c,'/spaces/availability/grid',engine.grid_params(app,day,c.log));slots=engine.available(app,j,day)
    events.append({'test':'bookit_grid','date':day.isoformat(),'available_count':len(slots)})
    engine.show_slots(slots)
    if not slots:return
    try:
        start=datetime.combine(day,time.fromisoformat(ask('Début HH:MM : ').strip()));end=datetime.combine(day,time.fromisoformat(ask('Fin HH:MM : ').strip()))
        engine.ensure_interval(slots,start,end)
        if start<datetime.now() or start.tzinfo or end.tzinfo:raise ValueError
    except (ValueError,TypeError,engine.Stop):events.append({'test':'booking','result':'invalid_interval'});print('Créneau invalide ou indisponible.');return
    if ask('Préparer ce panier temporaire ? [o/N] ').strip().lower()!='o':return
    b=engine.prepare(app,c,day,slots,start,end)
    r=engine.auth_start(app,c,b)
    r=app.auth(c,r,allow_password=False,consent_handler=lambda page:diag.handle_consent(c,page,events))
    data=engine.checkout_data(app,r)
    events.append({'test':'bookit_checkout_ready','result':'success','sso_reused':True,'confirmation_sent':False})
    submit_once(session,day,start,end,data,events,ask)


def main():
    events=[{'test':'real_booking_started'}];store=Credentials()
    try:diag.run(events,ask=store,consent=lambda _: 'o',booking=booking)
    except KeyboardInterrupt:events.append({'result':'interrupted'})
    except Exception:events.append({'result':'unexpected_local_error'})
    finally:store.clear();report(events,mode='Réservation réelle uniquement sur confirmation explicite; secrets exclus')
if __name__=='__main__':main()
