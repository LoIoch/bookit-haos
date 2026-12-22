"""Private per-reservation action references and explicitly requested cancellation.
Only the official, observed single-reservation cancellation is supported.
Never use the cancel-all endpoint or send a check-out based on assumptions.
"""
import base64, hashlib, json, re, time
from datetime import datetime, date
from urllib.parse import urlsplit, parse_qsl
from cryptography.fernet import Fernet, InvalidToken
from bs4 import BeautifulSoup
import requests
import app, booking_history, checkin, http_audit, mail_import
from persistence import atomic

TOKEN=re.compile(r'[a-f0-9]{12}')
LOCAL_FIELDS=('date','start','end','seat_id','lid')
OFFICIAL_ID=re.compile(r'[1-9][0-9]{0,15}')
OUTCOMES={
    'preflight':'Annulation : vérification en cours ou interrompue',
    'sending':'Annulation : réponse inconnue, vérifier Bookit',
    'confirmed':'Annulation confirmée',
    'refused':'Annulation refusée par Bookit',
    'unknown':'Annulation incertaine — vérifier Bookit',
    'preflight_failed':'Annulation non envoyée : réservation non vérifiée',
}

def token_from_url(url):
    try:
        p=urlsplit(url)
        if p.scheme!='https' or p.hostname!='bookit.lib.uliege.be' or p.port not in (None,443) or p.username is not None or p.password is not None or p.path!='/equipment/cancel' or p.fragment:return None
        fields=parse_qsl(p.query,keep_blank_values=True,strict_parsing=True)
        if len(fields)==1 and fields[0][0]=='id' and TOKEN.fullmatch(fields[0][1]):return fields[0][1]
    except (ValueError,TypeError):pass
    return None

def cipher(root):
    key=http_audit.installation_key(root)
    if key is None:raise ValueError('action_key_unavailable')
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(key+b'booking-action-v1').digest()))

def reference_path(root,row):return root/'booking_references'/(booking_history.key(row)+'.enc')
def state_path(root,row):return root/'cancel_actions'/(booking_history.key(row)+'.json')

def read_reference(root,row):
    try:
        p=reference_path(root,row)
        if p.is_symlink() or p.stat().st_size>8192:return None
        ref=json.loads(cipher(root).decrypt(p.read_bytes()))
        if ref['booking_id']!=booking_history.key(row) or any(ref[k]!=row.get(k) for k in LOCAL_FIELDS):return None
        if not TOKEN.fullmatch(ref['token']) or not mail_import.LABEL.fullmatch(ref['label']) or ref.get('official_id') is not None and not OFFICIAL_ID.fullmatch(ref['official_id']):return None
        return ref
    except (OSError,ValueError,TypeError,KeyError,InvalidToken,AttributeError):return None

def save_reference(root,row,msg):
    token=msg.get('cancel_ref')
    if not isinstance(token,str) or not TOKEN.fullmatch(token):return False
    ref={**{k:row.get(k) for k in LOCAL_FIELDS},'booking_id':booking_history.key(row),'label':msg['label'],'token':token,'official_id':msg.get('official_id')}
    old=read_reference(root,row)
    if ref['official_id'] is not None and not OFFICIAL_ID.fullmatch(ref['official_id']):return False
    if old is not None:
        if any(old.get(k)!=ref.get(k) for k in ref if k!='official_id'):return False
        if old.get('official_id') and ref['official_id'] and old['official_id']!=ref['official_id']:return False
        if not old.get('official_id') and ref['official_id']:atomic(reference_path(root,row),cipher(root).encrypt(json.dumps(ref).encode()))
        return True
    return atomic(reference_path(root,row),cipher(root).encrypt(json.dumps(ref).encode()),exclusive=True)

def read_state(root,row):
    try:
        p=state_path(root,row)
        if p.is_symlink() or p.stat().st_size>4096:return None
        state=json.loads(p.read_text())
        return state.get('result') if state.get('result') in OUTCOMES else None
    except (OSError,ValueError,TypeError,AttributeError):return None

def mark(root,row,result,now):
    atomic(state_path(root,row),json.dumps({'result':result,'at':now.isoformat()}).encode())

def find(root,identity):
    try:
        if not booking_history.valid_key(identity):return None
    except (TypeError,ValueError):return None
    return next((r for r in booking_history.read(root,day=identity[:10]) if booking_history.key(r)==identity),None)

def eligible(root,row,now):
    if not row or row['state']!='confirmed' or booking_history.released(root,row) or booking_history.checkout_state(root,row) is not None:return False
    try:return now<checkin.local_time(row,'start') and read_reference(root,row) is not None
    except (ValueError,KeyError,TypeError):return False

def select_booking(html,row,ref):
    # The captured public page exposes the individual booking ID and slot.
    # Require exactly one matching card; never fall back to cancelling the group.
    import mail_v1
    soup=BeautifulSoup(html,'html.parser')
    matches=[]
    for card in soup.select('#s-lc-eq-cancel-items .s-lc-eq-cancel-booking'):
        title=card.select_one('h2')
        slot=card.select_one('.s-lc-eq-cancel-booking-times')
        button=card.select_one('button.s-lc-cancel-single[data-id]')
        if not title or not slot or not button or button.has_attr('disabled'):continue
        if title.get_text(' ',strip=True)!=ref['label']:continue
        text=' '.join(slot.get_text(' ',strip=True).replace(',',' ').split())
        m=mail_v1.HOURS.fullmatch(text)
        if not m:continue
        a,b,d,month,y=m.groups()
        try:day=date(int(y),mail_import.MONTHS[month.casefold()],int(d)).isoformat()
        except (ValueError,KeyError):continue
        if (day,a.zfill(5),b.zfill(5))!=(row['date'],row['start'],row['end']):continue
        booking_id=button.get('data-id')
        if not OFFICIAL_ID.fullmatch(booking_id or '') or card.get('id')!='booking_'+booking_id or ref.get('official_id') and ref['official_id']!=booking_id:continue
        matches.append(booking_id)
    return matches[0] if len(matches)==1 else None

def cancel(root,row,now,events,session):
    # Explicit UI authorization and coordinator serialization are prerequisites.
    if not eligible(root,row,now):return 'preflight_failed'
    ref=read_reference(root,row)
    mark(root,row,'preflight',now)
    url=app.BASE+'/equipment/cancel'
    page_url=url+'?id='+ref['token'] # strict hex token; never logged
    started=time.monotonic()
    try:
        response=session.get(url,params={'id':ref['token']},timeout=(5,10),allow_redirects=False)
        events.append({'test':'cancel_http','method':'GET','route':'/equipment/cancel','status':response.status_code,'duration_ms':round((time.monotonic()-started)*1000),'response_bytes':len(response.content)})
        bid=select_booking(response.text,row,ref) if response.status_code==200 and len(response.content)<=512*1024 else None
    except (requests.RequestException,ValueError,TypeError):
        events.append({'test':'cancel_http','method':'GET','route':'/equipment/cancel','result':'network_or_parse_error','duration_ms':round((time.monotonic()-started)*1000)})
        bid=None
    if bid is None or now.timestamp()+time.monotonic()-started>=checkin.local_time(row,'start').timestamp():
        mark(root,row,'preflight_failed',now);return 'preflight_failed'
    events.append({'test':'cancel_preflight','result':'exact_single_reservation'})
    mark(root,row,'sending',now)
    started=time.monotonic()
    try:
        response=session.post(app.BASE+'/ajax/equipment/cancel/'+ref['token']+'/'+bid,headers={'Accept':'application/json, text/javascript, */*; q=0.01','X-Requested-With':'XMLHttpRequest','Origin':app.BASE,'Referer':page_url},timeout=(5,15),allow_redirects=False)
        try:data=response.json() if len(response.content)<=65536 else None
        except ValueError:data=None
        success=data.get('success') if isinstance(data,dict) else None
        events.append({'test':'cancel_http','method':'POST','route':'/ajax/equipment/cancel/<reference>/<booking>','status':response.status_code,'duration_ms':round((time.monotonic()-started)*1000),'response_bytes':len(response.content),'success':success if type(success) is bool else None})
        result='confirmed' if response.status_code==200 and success is True else 'refused' if response.status_code==200 and success is False or response.status_code==429 else 'unknown'
    except requests.RequestException:
        events.append({'test':'cancel_http','method':'POST','route':'/ajax/equipment/cancel/<reference>/<booking>','result':'network_error','duration_ms':round((time.monotonic()-started)*1000)})
        result='unknown'
    if result=='confirmed':
        atomic(booking_history.cancellation_path(root,row),json.dumps({'state':'cancelled_server','at':datetime.now(checkin.TZ).isoformat()}).encode())
    mark(root,row,result,datetime.now(checkin.TZ))
    return result

def run(root,identity,now,retention):
    import haos
    events=haos.PersistentEvents(root,now,True,retention)
    events.report_mode='cancellation'
    row=find(root,identity)
    if row:
        events.append({'test':'run_started','target_date':row['date'],'seat_id':row['seat_id'],'start':row['start'],'end':row['end'],'booking_id':booking_history.key(row)})
    try:
        with requests.Session() as session:
            session.trust_env=False
            result=cancel(root,row,max(now,datetime.now(checkin.TZ)),events,session)
    except (ValueError,OSError,TypeError,KeyError):
        # If the final post was attempted, report uncertainty, not a local refusal.
        result='unknown' if row and read_state(root,row) in ('sending','confirmed') else 'preflight_failed'
    events.append({'test':'cancel_result','result':result})
    events.finish()
    return result
