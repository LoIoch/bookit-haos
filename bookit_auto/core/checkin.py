"""Check-in eligibility, isolated HTTP tests and configured-source live submission."""
from datetime import datetime, date, time
import datetime as dt
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import booking_history

TZ = ZoneInfo('Europe/Brussels')


def local_time(row, key):
    naive=dt.datetime.combine(date.fromisoformat(row['date']),time.fromisoformat(row[key]))
    if naive.tzinfo is not None:raise ValueError('unexpected_timezone')
    first=naive.replace(tzinfo=TZ,fold=0)
    second=naive.replace(tzinfo=TZ,fold=1)
    # The Bookit record has no UTC offset: do not infer a fold or a skipped hour.
    if first.utcoffset()!=second.utcoffset() or dt.datetime.fromtimestamp(first.timestamp(),TZ).replace(tzinfo=None)!=naive:
        raise ValueError('ambiguous_local_time')
    return first


def window(row):
    start=local_time(row,'start').timestamp()
    return dt.datetime.fromtimestamp(start-600,TZ),dt.datetime.fromtimestamp(start+1800,TZ)


def eligibility(row, now):
    if row.get('state') != 'confirmed':
        return 'unconfirmed'
    if now.tzinfo is None or now.utcoffset() is None:
        return 'invalid'
    try:
        opens, closes = window(row)
        ends = local_time(row,'end')
        if ends.timestamp()<=local_time(row,'start').timestamp():return 'invalid'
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
    row = next((r for r in booking_history.read(root) if r['date'] == day and r['state'] == 'confirmed' and not booking_history.checkin_blocked(root,r)), None)
    if row is None:
        raise ValueError('not_confirmed')
    try:simulated_now = local_time(row,'start')
    except (ValueError,TypeError,KeyError):return 'checkin_sim_invalid'
    if eligibility(row, simulated_now) == 'missing_code':
        return 'checkin_sim_missing_code'
    if eligibility(row, simulated_now) != 'awaiting_presence':
        return 'checkin_sim_invalid'
    # Synthetic presence is confined to this offline test; no coordinates are needed.
    result = response_state(200, {'isCheckIn': True, 'html': '<form id="s-lc-checkout-form"></form>', 'time': 'Heure simulée'})
    return 'checkin_sim_ok' if result == 'confirmed' else 'checkin_sim_invalid'

# Live execution uses the selected source, never the loopback fixture.
# Limit automation to the verified CHU location ID; legacy rows are manual only.
import json
from persistence import atomic, claim, exists
import requests
import ha_location
import checkin_http_test

CHU_LID=878
URL='https://bookit.lib.uliege.be/r/checkin'

def state_file(root,row):
    return root/'checkin_results'/(booking_history.key(row)+'.json')

def stored_state(root,row):
    try:
        p=state_file(root,row)
        if not exists(p):return None
        if p.is_symlink() or p.stat().st_size>16384:return 'unknown'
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
    """One actual submission for a confirmed reservation at a configured library.
    Fixed mode uses the reserved library reference; it does not observe presence.
    No retries on ambiguous or negative responses; unknown libraries remain manual.
    """
    import reservation_actions
    catalogue=entity.get('libraries') if isinstance(entity,dict) else None
    if catalogue is not None:
        import libraries
        match=lambda r:libraries.location(r,catalogue) is not None
    else:match=known_chu
    rows=[r for r in booking_history.read(root,since=now.date().isoformat()) if not booking_history.checkin_blocked(root,r) and reservation_actions.read_state(root,r) not in ('sending','unknown') and match(r) and eligibility(r,now)=='awaiting_presence' and stored_state(root,r) is None]
    if len(rows)!=1:return 'no_due_checkin'
    if catalogue is not None:
        site=libraries.location(rows[0],catalogue)
        center=(site['latitude'],site['longitude'])
        source={**entity,'fixed_latitude':center[0],'fixed_longitude':center[1]} if entity.get('location_mode')=='fixed' else entity
        status,pos=ha_location.read_source(source,now,center,site['radius'])
    else:status,pos=ha_location.read_source(entity,now)
    if status not in ('location_ready','location_fixed_ready') or pos is None:return status
    row=rows[0]; current=datetime.now(TZ)
    if eligibility(row,current)!='awaiting_presence' or booking_history.checkin_blocked(root,row) or reservation_actions.read_state(root,row) in ('sending','unknown'):return 'no_due_checkin'
    if status=='location_ready' and not 0<=current.timestamp()-pos.observed.timestamp()<=ha_location.MAX_AGE:return 'location_stale'
    path=state_file(root,row)
    record={'state':'unknown','at':current.isoformat()}
    if not claim(path, json.dumps(record).encode()):return 'already_attempted'
    try:
        with requests.Session() as s:
            s.trust_env=False
            status,payload=post_form(s,URL,pos.latitude,pos.longitude,row['checkin_code'])
            result=response_state(status,payload)
        record['state']=result if result in ('confirmed','not_confirmed') else 'unknown'
    except (requests.RequestException,ValueError):pass
    atomic(path, json.dumps(record).encode())
    return record['state']

def test_http():
    try:
        status,payload=checkin_http_test.roundtrip(post_form)
        return 'checkin_http_ok' if response_state(status,payload)=='confirmed' else 'checkin_http_failed'
    except (requests.RequestException,ValueError,OSError):return 'checkin_http_failed'
