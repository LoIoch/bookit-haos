"""Explicit early departure via the observed standalone Bookit checkout form."""
import json,re,time
from datetime import datetime,date
from bs4 import BeautifulSoup
import requests
import app,booking_history,checkin,mail_import,reservation_actions
from persistence import atomic,claim

URL=app.BASE+'/r/checkout'
OUTCOMES={
    'sending':'Check-out interrompu ou en cours — vérifier Bookit',
    'confirmed':'Check-out confirmé — place libérée',
    'refused':'Check-out refusé ou limité par Bookit',
    'email_required':'Check-out : Bookit demande aussi une adresse e-mail',
    'unknown':'Check-out incertain — vérifier Bookit',
    'preflight_failed':'Check-out non envoyé : formulaire ou réservation non vérifié',
}
FIELDS={'latitude','longitude','email','code'}
TIME=re.compile(r'([0-2]\d:[0-5]\d) (?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche) (\d{1,2}) ([a-zàâéèêëîïôùûüç]+) (\d{4})',re.I)

def eligible(root,row,now):
    if not row or row.get('state')!='confirmed' or booking_history.released(root,row) or booking_history.checkout_state(root,row) is not None:return False
    if reservation_actions.read_state(root,row) in ('sending','unknown','confirmed'):return False
    if not re.fullmatch(r'[A-Za-z0-9-]{1,32}',row.get('checkin_code') or ''):return False
    try:
        if not checkin.local_time(row,'start')<=now<checkin.local_time(row,'end'):return False
    except (ValueError,TypeError,KeyError):return False
    # Code must identify one unreleased reservation in the account's history for that day.
    return sum(r['checkin_code'].casefold()==row['checkin_code'].casefold() and not booking_history.released(root,r) for r in booking_history.read(root,day=row['date']))==1

def form_verified(response):
    if response.status_code!=200 or len(response.content)>512*1024:return False
    soup=BeautifulSoup(response.text,'html.parser')
    forms=soup.select('form#s-lc-checkout-form')
    if len(forms)!=1:return False
    fields=[t.get('name') for t in forms[0].select('input[name]')]
    flags=re.findall(r'\bisCheckOutRestrictionEnabled\s*:\s*([01])\b',response.text)
    return len(fields)==len(FIELDS) and set(fields)==FIELDS and flags==['0']

def response_state(status,payload,row):
    if status==429:return 'refused'
    if status!=200 or not isinstance(payload,dict):return 'unknown'
    if payload.get('isEmailRequired') is True:return 'email_required'
    html=payload.get('html');stamp=payload.get('time')
    if not isinstance(html,str) or len(html)>65536 or not isinstance(stamp,str):return 'unknown'
    match=TIME.fullmatch(' '.join(stamp.split()))
    if not match:return 'unknown'
    hh,day,month,year=match.groups()
    try:
        departure=date(int(year),mail_import.MONTHS[month.casefold()],int(day)).isoformat()
        if departure!=row['date'] or not row['start']<=hh<=row['end'] or int(hh[:2])>23:return 'unknown'
    except (KeyError,ValueError,TypeError):return 'unknown'
    soup=BeautifulSoup(html,'html.parser')
    seat=soup.select('a#s-lc-main-book-again-link[href]')
    new=soup.select('a#s-lc-main-booking-link[href]')
    starts=[d.find_next_sibling('dd') for d in soup.select('dl dt') if d.get_text(' ',strip=True)=='Heure de début:']
    if (len(seat)!=1 or seat[0]['href']!='/seat/'+str(row['seat_id']) or len(new)!=1 or new[0]['href']!='/r/new'
            or len(starts)!=1 or starts[0] is None or starts[0].get_text(' ',strip=True)!=row['start']):return 'unknown'
    return 'confirmed'

def perform(root,row,now,events,session):
    if not eligible(root,row,now):return 'preflight_failed'
    started=time.monotonic()
    try:
        r=session.get(URL,timeout=(5,10),allow_redirects=False)
        valid=form_verified(r)
        events.append({'test':'checkout_http','method':'GET','route':'/r/checkout','status':r.status_code,'duration_ms':round((time.monotonic()-started)*1000),'response_bytes':len(r.content),'form_verified':valid})
    except (requests.RequestException,ValueError,TypeError):
        events.append({'test':'checkout_http','method':'GET','route':'/r/checkout','result':'network_or_parse_error','duration_ms':round((time.monotonic()-started)*1000)})
        return 'preflight_failed'
    if not valid or now.timestamp()+time.monotonic()-started>=checkin.local_time(row,'end').timestamp():return 'preflight_failed'
    # Persist the intent before the first and only mutating request. No code
    # or response body in the journal/diagnostics.
    path=booking_history.checkout_path(root,row)
    if not claim(path,json.dumps({'result':'sending','at':now.isoformat()}).encode()):return 'unknown'
    started=time.monotonic()
    try:
        r=session.post(URL,data={'latitude':'','longitude':'','email':'','code':row['checkin_code']},headers={'Accept':'application/json, */*; q=0.01','X-Requested-With':'XMLHttpRequest','Origin':app.BASE,'Referer':URL},timeout=(5,15),allow_redirects=False)
        try:payload=r.json() if len(r.content)<=65536 else None
        except ValueError:payload=None
        result=response_state(r.status_code,payload,row)
        events.append({'test':'checkout_http','method':'POST','route':'/r/checkout','status':r.status_code,'duration_ms':round((time.monotonic()-started)*1000),'response_bytes':len(r.content),'result':result})
    except (requests.RequestException,ValueError,TypeError):
        events.append({'test':'checkout_http','method':'POST','route':'/r/checkout','result':'network_or_parse_error','duration_ms':round((time.monotonic()-started)*1000)})
        result='unknown'
    atomic(path,json.dumps({'result':result,'at':datetime.now(checkin.TZ).isoformat()}).encode())
    return result

def run(root,identity,now,retention):
    import haos
    events=haos.PersistentEvents(root,now,True,retention)
    events.report_mode='checkout'
    row=reservation_actions.find(root,identity)
    if row:
        events.append({'test':'run_started','target_date':row['date'],'seat_id':row['seat_id'],'start':row['start'],'end':row['end'],'booking_id':booking_history.key(row)})
    try:
        with requests.Session() as session:
            session.trust_env=False
            result=perform(root,row,max(now,datetime.now(checkin.TZ)),events,session)
    except (ValueError,OSError,TypeError,KeyError):
        result='unknown' if row and booking_history.checkout_state(root,row) else 'preflight_failed'
    events.append({'test':'checkout_result','result':result})
    events.finish()
    return result
