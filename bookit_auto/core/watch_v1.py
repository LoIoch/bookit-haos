"""One explicitly authorized, date-limited availability watch per account.
Only the coordinator creates booking intents; scan workers perform read-only queries.
Never hold a seat, reuse a checksum, or automatically repeat a refused submission.
"""
from datetime import datetime,date,timedelta
from pathlib import Path
import json,secrets,re,requests
import availability_v1,configuration,engine,recovery,seat_resolver
from persistence import atomic,exists

MIN_DURATION=timedelta(minutes=30)
MAX_SCANS=49
MAX_BOOKING_ROUNDS=3
INTERVAL=timedelta(minutes=30)
GLOBAL_GAP=timedelta(minutes=1)
RESUME_REASONS={'occupied','unavailable','availability_unverified','retry_exhausted','expired','temporary_error','pending','hold_unverified','worker_interrupted','opening_window_missed'}
LABELS={'waiting':'Surveillance active','booking':'Réservation en cours','finished':'Surveillance terminée',
        'scheduled':'En attente de vérification','scanning':'Vérification en cours','no_match':'Aucun créneau compatible','unknown':'Disponibilité non vérifiée',
        'found':'Créneau repéré','server_refused':'Refus/limitation Bookit — surveillance arrêtée','expired':'Heure limite dépassée',
        'cancelled':'Surveillance arrêtée','confirmed':'Réservation confirmée','submission_unknown':'Soumission incertaine — vérifier Bookit',
        'attempt_limit':'Limite de tentatives atteinte','scan_limit':'Limite de consultations atteinte',
        'configuration_changed':'Compte ou consentement à vérifier','internal_conflict':'Places utilisées par un autre compte local',
        'booking_failed':'Pas de réservation — prochaine vérification prévue','storage_error':'Stockage ou demande protégée — vérifier'}

def path(root):return root/'watch.json'
def write(root,row):
    atomic(path(root),json.dumps(row,ensure_ascii=False,separators=(',',':')).encode());return row
def aware(s):
    v=datetime.fromisoformat(s)
    if v.tzinfo is None:raise ValueError('naive')
    return v.astimezone(configuration.TZ)
def times(row):
    d=date.fromisoformat(row['date'])
    return tuple(datetime.combine(d,configuration.hm(row[k]),configuration.TZ) for k in ('earliest','latest','end'))
def read(root):
    try:
        p=path(root)
        if p.is_symlink() or p.stat().st_size>16384:return None
        row=json.loads(p.read_text())
        if row.get('schema')!=1 or row['state'] not in ('waiting','booking','finished') or not re.fullmatch('[a-f0-9]{24}',row['id']):return None
        if not isinstance(row['seats'],list) or not 1<=len(row['seats'])<=8 or len(set(row['seats']))!=len(row['seats']) or any(type(s) is not int or s<1 for s in row['seats']):return None
        start,latest,end=times(row)
        if not start<=latest<=end-MIN_DURATION:return None
        if not all(type(row[k]) is int and 0<=row[k]<=limit for k,limit in [('scans',MAX_SCANS),('booking_rounds',MAX_BOOKING_ROUNDS),('booking_scan',MAX_SCANS)]):return None
        if row['booking_scan']>row['scans']:return None
        for k in ('created_at','next_at'):aware(row[k])
        if row.get('last_at'):aware(row['last_at'])
        return row
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return None

def create(root,cfg,now,day,earliest,latest,end,seats):
    if not cfg['consent'] or not cfg['username'] or not cfg['password']:raise ValueError('consent_required')
    d=date.fromisoformat(day)
    if not recovery.instant_open(d,now):raise ValueError('instant_closed')
    start,last,stop=(datetime.combine(d,configuration.hm(v),configuration.TZ) for v in (earliest,latest,end))
    if not start<=last<=stop-MIN_DURATION or now>=recovery.instant_cutoff(last,stop):raise ValueError('watch_interval')
    wanted=[seat_resolver.seat_id(s.strip()) for s in seats.split(',') if s.strip()] if seats.strip() else list(cfg['candidate_seats'])
    if not 1<=len(wanted)<=8 or len(set(wanted))!=len(wanted):raise ValueError('invalid_favorites')
    if exists(root/'bookings'/(d.isoformat()+'.json')):raise ValueError('instant_guard')
    old=read(root)
    if exists(path(root)) and (not old or old['state']!='finished'):raise ValueError('watch_exists')
    return write(root,{'schema':1,'id':secrets.token_hex(12),'state':'waiting','reason':'scheduled','date':d.isoformat(),'earliest':earliest,'latest':latest,'end':end,
                      'seats':wanted,'created_at':now.isoformat(),'next_at':now.isoformat(),'last_at':None,'scans':0,'booking_rounds':0,'booking_scan':0})

def finish(root,row,reason):
    return write(root,{**row,'state':'finished','reason':reason})

def linked(root,row):
    j=recovery.read(root/'attempts'/'instant.lock')
    return j if j and j.get('watch_id')==row['id'] and j.get('watch_scan',0)>=row['booking_scan'] and j['intent']['date']==row['date'] else None

def sync(root,cfg,now,active=False):
    """Recover the link to any queued booking even after crash between the two writes."""
    row=read(root)
    if not row or row['state']=='finished':return row
    j=linked(root,row)
    if j and j['watch_scan']>row['booking_scan']:
        row=write(root,{**row,'state':'booking','reason':'found','booking_scan':j['watch_scan'],'booking_rounds':min(MAX_BOOKING_ROUNDS,row['booking_rounds']+1)})
    guard=recovery.submission_outcome(root,{'intent':{'date':row['date']}})
    if guard:
        # Guard may initially be uncertain while a worker is still writing its confirmed result.
        if active and guard=='submission_unknown':return row
        return finish(root,row,guard)
    if not (cfg['consent'] and cfg['username'] and cfg['password']):
        return finish(root,row,'configuration_changed')
    if row['state']=='booking':
        if not j:return finish(root,row,'storage_error')
        if j['state']!='finished':return row
        if j['reason'] not in RESUME_REASONS:return finish(root,row,j['reason'])
        if row['booking_rounds']>=MAX_BOOKING_ROUNDS:return finish(root,row,'attempt_limit')
        row=write(root,{**row,'state':'waiting','reason':'booking_failed'})
    if row['state']=='waiting' and not active and row['reason'] in ('scanning','found'):
        row=write(root,{**row,'reason':'unknown'})
    _,latest,end=times(row)
    if now>=recovery.instant_cutoff(latest,end):return finish(root,row,'expired')
    if row['scans']>=MAX_SCANS:return finish(root,row,'scan_limit')
    return row

def next_scan(row,now):
    # One initial check, then only on the requested date, shortly after each half hour.
    start,latest,_=times(row)
    if now.date()<start.date():return max(start-timedelta(minutes=30),datetime.combine(start.date(),datetime.min.time(),configuration.TZ))
    boundary=now.replace(second=0,microsecond=0,minute=0)+timedelta(minutes=1 if now.minute<1 else 31 if now.minute<31 else 61)
    if boundary<=now+timedelta(minutes=2):boundary+=INTERVAL
    return boundary

def due(row,now):
    return row and row['state']=='waiting' and now>=aware(row['next_at']) and now<recovery.instant_cutoff(*times(row)[1:])

def begin(root,row,now):
    return write(root,{**row,'reason':'scanning','last_at':now.isoformat(),'next_at':next_scan(row,now).isoformat(),'scans':row['scans']+1})

def defer(root,row,now,reason):
    return write(root,{**row,'reason':reason,'next_at':next_scan(row,now).isoformat()})

def stop(root,row,now,active_booking=False):
    if not row or row['state']=='finished':raise ValueError('watch_exists')
    j=linked(root,row)
    if j and j['state']!='finished':
        if active_booking or j['state']=='running':raise ValueError('account_busy')
        recovery.cancel_instant(root,now,row['date'])
    return finish(root,row,'cancelled')

def global_ready(root,now):
    p=root/'watch-last-scan.json'
    if not exists(p):return True
    try:
        if p.is_symlink() or p.stat().st_size>1024:return False
        row=json.loads(p.read_text())
        return now>=max(aware(row['at'])+GLOBAL_GAP,aware(row['pause_until']) if row.get('pause_until') else now)
    except (OSError,ValueError,TypeError,KeyError):return False

def record_global(root,now,pause_until=None):
    row={'at':now.isoformat()}
    if pause_until is not None:row['pause_until']=max(now+INTERVAL,pause_until).isoformat()
    atomic(root/'watch-last-scan.json',json.dumps(row).encode())

def scan(row,seats,now,session_factory=requests.Session):
    """Return only the first matching seat and earliest complete allowed interval."""
    start,latest,end=times(row)
    floor=start.replace(tzinfo=None);current=now.replace(tzinfo=None)
    latest=latest.replace(tzinfo=None);end=end.replace(tzinfo=None)
    states=[]
    with session_factory() as s:
        s.trust_env=False
        for seat in seats:
            try:
                slots=availability_v1.probe(s,seat,date.fromisoformat(row['date']))
                matched=None
                for candidate in sorted(slots):
                    if not floor<=candidate<=latest or candidate.second or candidate.microsecond or current>=recovery.instant_cutoff(candidate,end):continue
                    try:engine.ensure_interval(slots,candidate,end)
                    except engine.Stop:continue
                    matched=candidate;break
                if matched is not None:
                    states.append({'seat':seat,'state':'free'})
                    return {'id':row['id'],'scan':row['scans'],'reason':'found','seat':seat,'start':matched.strftime('%H:%M'),'states':states}
                states.append({'seat':seat,'state':'not_fully_available'})
            except availability_v1.ProbeRefused as exc:
                states.append({'seat':seat,'state':'unknown'})
                return {'id':row['id'],'scan':row['scans'],'reason':'server_refused','states':states,'pause_until':availability_v1.backoff(now,exc.retry_after).isoformat()}
            except (availability_v1.ProbeUnavailable,requests.RequestException):
                states.append({'seat':seat,'state':'unknown'})
                return {'id':row['id'],'scan':row['scans'],'reason':'unknown','states':states}
            except (ValueError,TypeError,engine.Stop):
                states.append({'seat':seat,'state':'unknown'})
    return {'id':row['id'],'scan':row['scans'],'reason':'unknown' if any(r['state']=='unknown' for r in states) else 'no_match','states':states}

def scan_report(root,row,result,now,retention=100):
    # Normal no-match checks are diagnostic observations, not reservation failures.
    import report_web
    name=now.strftime('%Y%m%dT%H%M%S')+'-'+'face'+secrets.token_hex(2)+'.json'
    evidence={'version':'watch-v1','mode':'watch','time':now.isoformat(),'complete':True,'events':[
        {'test':'run_started','target_date':row['date'],'start':row['earliest'],'end':row['end']},
        {'test':'watch_scan','scan':row['scans'],'latest':row['latest'],'result':result.get('reason'),'states':result.get('states',[]),'selected_seat':result.get('seat'),'selected_start':result.get('start')}] }
    atomic(root/'reports'/name,json.dumps(evidence,ensure_ascii=False).encode(),exclusive=True)
    # Bound the independent scan history without pruning booking diagnostics.
    scans=sorted((p for p in (root/'reports').glob('*-face????.json') if report_web.valid_report_name(p.name)),reverse=True)
    for p in scans[max(10,min(retention,100)):]:
        doc=report_web.read_report(p)
        if doc and doc.get('mode')=='watch':p.unlink(missing_ok=True)

def accept(root,cfg,row,result,now):
    """Callback in coordinator. No HTTP, and re-check all authorization/guard constraints."""
    if not row or row['state']!='waiting' or result.get('id')!=row['id'] or result.get('scan')!=row['scans']:return
    if row['reason']!='scanning':return
    reason=result.get('reason')
    row=write(root,{**row,'reason':reason if reason in ('found','no_match','unknown','server_refused') else 'unknown',
                    'last_states':result.get('states',[])})
    if reason=='server_refused':return finish(root,row,reason)
    if reason!='found':return row
    if not (cfg['consent'] and cfg['username'] and cfg['password']):return finish(root,row,'configuration_changed')
    if recovery.submission_outcome(root,{'intent':{'date':row['date']}}):return sync(root,cfg,now)
    start=datetime.combine(date.fromisoformat(row['date']),configuration.hm(result['start']),configuration.TZ)
    earliest,latest,end=times(row)
    seat=result.get('seat')
    if seat not in row['seats'] or not earliest<=start<=latest or now>=recovery.instant_cutoff(start,end):return defer(root,row,now,'booking_failed')
    # Preserve the selected preferred seat; later favorites may be used for the same exact interval.
    # The booking coordinator will re-filter to avoid conflicts with other accounts.
    seats=row['seats'][row['seats'].index(seat):]
    try:
        recovery.queue_instant(cfg,root,now,row['date'],result['start'],row['end'],','.join(map(str,seats)),watch_id=row['id'],watch_scan=row['scans'])
    except ValueError as exc:
        if str(exc) in ('recovery_near','instant_cooldown'):return defer(root,row,now,'booking_failed')
        if str(exc)=='instant_guard':return sync(root,cfg,now)
        return finish(root,row,'storage_error')
    return sync(root,cfg,now)
