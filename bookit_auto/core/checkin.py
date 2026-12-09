"""Check-in eligibility, isolated HTTP tests and configured-source live submission."""
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import booking_history

TZ = ZoneInfo('Europe/Brussels')


def window(row):
    start = datetime.combine(date.fromisoformat(row['date']), time.fromisoformat(row['start']), tzinfo=TZ)
    return start - timedelta(minutes=10), start + timedelta(minutes=30)


def eligibility(row, now):
    if row.get('state') != 'confirmed':
        return 'unconfirmed'
    if now.tzinfo is None or now.utcoffset() is None:
        return 'invalid'
    try:
        opens, closes = window(row)
        ends = datetime.combine(date.fromisoformat(row['date']), time.fromisoformat(row['end']), tzinfo=TZ)
    except (ValueError, KeyError, TypeError):
        return 'invalid'
    if now.timestamp() < opens.timestamp():
        return 'early'
    if now.timestamp() > closes.timestamp() or now.timestamp() >= ends.timestamp():
        return 'expired'
    if not row.get('checkin_code'):
        return 'missing_code'
    return 'awaiting_presence'


def response_state(status, payload):
    """Use only the observed explicit flag and form marker; never store the HTML."""
    if type(status) is not int or status != 200 or not isinstance(payload, dict):
        return 'unconfirmed'
    if payload.get('isCheckIn') is False:
        return 'not_confirmed'
    html = payload.get('html')
    if payload.get('isCheckIn') is not True or not isinstance(html, str) or len(html) > 250_000:
        return 'unconfirmed'
    if not isinstance(payload.get('time'), str) or not payload['time'].strip():
        return 'unconfirmed'
    if not BeautifulSoup(html, 'html.parser').select_one('form#s-lc-checkout-form'):
        return 'unconfirmed'
    return 'confirmed'


def simulate(root, form):
    """Explicit test with a synthetic clock and response, no network or disk mutation."""
    if set(form) != {'csrf', 'date'} or any(len(v) != 1 for v in form.values()):
        raise ValueError('invalid_form')
    day = form['date'][0]
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError('invalid_date')
    row = next((r for r in booking_history.read(root) if r['date'] == day and r['state'] == 'confirmed'), None)
    if row is None:
        raise ValueError('not_confirmed')
    simulated_now = window(row)[0] + timedelta(minutes=10)
    if eligibility(row, simulated_now) == 'missing_code':
        return 'checkin_sim_missing_code'
    if eligibility(row, simulated_now) != 'awaiting_presence':
        return 'checkin_sim_invalid'
    # Synthetic presence is confined to this offline test; no coordinates are needed.
    result = response_state(200, {'isCheckIn': True, 'html': '<form id="s-lc-checkout-form"></form>', 'time': 'Heure simulée'})
    return 'checkin_sim_ok' if result == 'confirmed' else 'checkin_sim_invalid'

# Live execution uses the selected source, never the loopback fixture.
# Limit automation to the verified CHU location ID; legacy rows are manual only.
import json, os, secrets
import requests
import ha_location
import checkin_http_test

CHU_LID=878
URL='https://bookit.lib.uliege.be/r/checkin'

def state_file(root,row):
    return root/'checkin_results'/(date.fromisoformat(row['date']).isoformat()+'.json')

def stored_state(root,row):
    try:
        p=state_file(root,row)
        if not p.exists():return None
        data=json.loads(p.read_text(encoding='utf-8'))
        state=data.get('state')
        return state if state in ('confirmed','not_confirmed','unknown') else 'unknown'
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return 'unknown'

def post_form(session,url,lat,lon,code):
    # Identical HTTP encoding for the live submission and isolated loopback test.
    origin=url.rsplit('/r/checkin',1)[0]
    r=session.post(url,data={'latitude':str(lat),'longitude':str(lon),'email':'','code':code},headers={'Accept':'application/json, */*; q=0.01','X-Requested-With':'XMLHttpRequest','Origin':origin,'Referer':url},timeout=(5,15),allow_redirects=False)
    return r.status_code,r.json()

def known_chu(row):
    # Exact previously verified default, including pre-0.7.2 booking records.
    return row.get('lid')==CHU_LID or (row.get('lid') is None and row.get('seat_id')==159820)

def run_due(root,entity,now):
    """One actual submission for a confirmed CHU reservation and a validated configured location source.
    No retries on ambiguous or negative responses. Other locations remain manual.
    """
    rows=[r for r in booking_history.read(root) if known_chu(r) and eligibility(r,now)=='awaiting_presence' and stored_state(root,r) is None]
    if len(rows)!=1:return 'no_due_checkin'
    status,pos=ha_location.read_source(entity,now)
    if status not in ('location_ready','location_fixed_ready') or pos is None:return status
    row=rows[0]; current=datetime.now(TZ)
    if eligibility(row,current)!='awaiting_presence':return 'no_due_checkin'
    if status=='location_ready' and not 0<=current.timestamp()-pos.observed.timestamp()<=ha_location.MAX_AGE:return 'location_stale'
    path=state_file(root,row);path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    record={'state':'unknown','at':current.isoformat()}
    try:
        with path.open('x',encoding='utf-8') as f:json.dump(record,f);f.flush();os.fsync(f.fileno())
        fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    except FileExistsError:return 'already_attempted'
    try:
        with requests.Session() as s:
            s.trust_env=False
            status,payload=post_form(s,URL,pos.latitude,pos.longitude,row['checkin_code'])
            result=response_state(status,payload)
        record['state']=result if result in ('confirmed','not_confirmed') else 'unknown'
    except (requests.RequestException,ValueError):pass
    tmp=path.with_name(path.name+'.'+secrets.token_hex(8)+'.tmp')
    try:
        with tmp.open('x',encoding='utf-8') as f:json.dump(record,f);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
        fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:tmp.unlink(missing_ok=True)
    return record['state']

def test_http():
    try:
        status,payload=checkin_http_test.roundtrip(post_form)
        return 'checkin_http_ok' if response_state(status,payload)=='confirmed' else 'checkin_http_failed'
    except (requests.RequestException,ValueError,OSError):return 'checkin_http_failed'
