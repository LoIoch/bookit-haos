"""One explicitly authorized, date-limited availability watch per account.
Only the coordinator creates booking intents; scan workers perform read-only queries.
Never hold a seat, reuse a checksum, or automatically repeat a refused submission.
"""
from datetime import datetime,date,timedelta
from pathlib import Path
import json,secrets,re,requests,time
from contextlib import nullcontext
import availability_v1,configuration,engine,recovery,seat_resolver
from persistence import atomic,exists,sync_directory

MIN_DURATION=timedelta(minutes=30)
MAX_SCANS=49
MAX_BOOKING_ROUNDS=3
INTERVAL=timedelta(minutes=30)
DEFAULT_OPENING="08:00"
PASSES=5
PASS_GAP=5
BURST_BUDGET=120
GLOBAL_GAP=timedelta(minutes=1)
RESUME_REASONS={'occupied','unavailable','availability_unverified','retry_exhausted','expired','temporary_error','pending','hold_unverified','worker_interrupted','opening_window_missed'}
LABELS={'waiting':'Surveillance active','booking':'Réservation en cours','finished':'Surveillance terminée',
        'scheduled':'En attente de vérification','partial':'Vérification partielle — durée maximale atteinte','scanning':'Vérification en cours','no_match':'Aucun créneau compatible','unknown':'Disponibilité non vérifiée',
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
        if not isinstance(row['seats'],list) or not 1<=len(row['seats'])<=seat_resolver.MAX_SEATS or len(set(row['seats']))!=len(row['seats']) or any(type(s) is not int or s<1 for s in row['seats']):return None
        start,latest,end=times(row)
        if not start<=latest<=end-MIN_DURATION:return None
        if 'opening' in row:configuration.hm(row['opening'])
        if not all(type(row[k]) is int and 0<=row[k]<=limit for k,limit in [('scans',MAX_SCANS),('booking_rounds',MAX_BOOKING_ROUNDS),('booking_scan',MAX_SCANS)]):return None
        if row['booking_scan']>row['scans']:return None
        for k in ('created_at','next_at'):aware(row[k])
        if row.get('last_at'):aware(row['last_at'])
        return row
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return None

def first_scan(row):
    d=date.fromisoformat(row['date'])
    return datetime.combine(d,configuration.hm(row.get('opening',DEFAULT_OPENING)),configuration.TZ)+INTERVAL

def state_label(row,now):
    if row['state']=='waiting' and now<first_scan(row):return 'Surveillance programmée'
    if row['state']=='finished' and row.get('reason')=='cancelled':return LABELS['cancelled']
    return LABELS[row['state']]

def validate_parameters(root,cfg,now,day,earliest,latest,end,seats,opening):
    if not cfg['consent'] or not cfg['username'] or not cfg['password']:raise ValueError('consent_required')
    d=date.fromisoformat(day)
    if not recovery.instant_open(d,now):raise ValueError('instant_closed')
    start,last,stop=(datetime.combine(d,configuration.hm(v),configuration.TZ) for v in (earliest,latest,end))
    first=datetime.combine(d,configuration.hm(opening),configuration.TZ)+INTERVAL
    if not start<=last<=stop-MIN_DURATION or max(now,first)>=recovery.instant_cutoff(last,stop):raise ValueError('watch_interval')
    wanted=seat_resolver.parse_seats(seats,cfg['candidate_seats'])
    if exists(root/'bookings'/(d.isoformat()+'.json')):raise ValueError('instant_guard')
    return {'date':d.isoformat(),'earliest':earliest,'latest':latest,'end':end,'opening':opening,'seats':wanted}

def create(root,cfg,now,day,earliest,latest,end,seats,opening=DEFAULT_OPENING):
    params=validate_parameters(root,cfg,now,day,earliest,latest,end,seats,opening)
    old=read(root)
    if exists(path(root)) and (not old or old['state']!='finished'):raise ValueError('watch_exists')
    row={**params,'schema':1,'id':secrets.token_hex(12),'state':'waiting','reason':'scheduled','created_at':now.isoformat(),'last_at':None,'scans':0,'booking_rounds':0,'booking_scan':0}
    row['next_at']=max(now,first_scan(row)).isoformat()
    write(root,row);lifecycle(root,row,'created',now)
    return row

def expected(root,day,watch_id=None):
    row=read(root)
    if not row or row['date']!=day or (watch_id is not None and row['id']!=watch_id):raise ValueError('watch_stale')
    return row

def modify(root,cfg,now,day,earliest,latest,end,seats,opening,watch_id=None):
    row=expected(root,day,watch_id)
    if row['state']!='waiting':raise ValueError('watch_exists')
    if row['reason']=='scanning':raise ValueError('account_busy')
    params=validate_parameters(root,cfg,now,day,earliest,latest,end,seats,opening)
    row={**row,**params,'reason':'scheduled','updated_at':now.isoformat()}
    row['next_at']=(next_scan(row,now) if row['scans'] else max(now,first_scan(row))).isoformat()
    row.pop('last_states',None)
    write(root,row);lifecycle(root,row,'updated',now)
    return row

def finish(root,row,reason,now=None):
    now=now or datetime.now(configuration.TZ)
    row=write(root,{**row,'state':'finished','reason':reason,'finished_at':now.isoformat()})
    lifecycle(root,row,'finished',now)
    return row

def linked(root,row):
    j=recovery.read(root/'attempts'/'instant.lock')
    return j if j and j.get('watch_id')==row['id'] and j.get('watch_scan',0)>=row['booking_scan'] and j['intent']['date']==row['date'] else None

def sync(root,cfg,now,active=False):
    """Recover the link to any queued booking even after crash between the two writes."""
    row=read(root)
    if not row or row['state']=='finished':return row
    if 'opening' not in row:
        row={**row,'opening':DEFAULT_OPENING}
        if row['state']=='waiting' and not active:
            row['next_at']=(next_scan(row,now) if row.get('last_at') and aware(row['last_at']).date()==now.date() else max(now,first_scan(row))).isoformat()
        write(root,row);lifecycle(root,row,'migrated',now)
    j=linked(root,row)
    if j and j['watch_scan']>row['booking_scan']:
        row=write(root,{**row,'state':'booking','reason':'found','booking_scan':j['watch_scan'],'booking_rounds':min(MAX_BOOKING_ROUNDS,row['booking_rounds']+1)})
    guard=recovery.submission_outcome(root,{'intent':{'date':row['date']}})
    if guard:
        # Guard may initially be uncertain while a worker is still writing its confirmed result.
        if active and guard=='submission_unknown':return row
        return finish(root,row,guard,now)
    if not (cfg['consent'] and cfg['username'] and cfg['password']):
        return finish(root,row,'configuration_changed',now)
    if row['state']=='booking':
        if not j:return finish(root,row,'storage_error',now)
        if j['state']!='finished':return row
        if j['reason'] not in RESUME_REASONS:return finish(root,row,j['reason'],now)
        if row['booking_rounds']>=MAX_BOOKING_ROUNDS:return finish(root,row,'attempt_limit',now)
        row=write(root,{**row,'state':'waiting','reason':'booking_failed'})
    if row['state']=='waiting' and not active and row['reason'] in ('scanning','found'):
        row=write(root,{**row,'reason':'unknown'});lifecycle(root,row,'interrupted',now)
    _,latest,end=times(row)
    if now>=recovery.instant_cutoff(latest,end):return finish(root,row,'expired',now)
    if row['scans']>=MAX_SCANS and not active:return finish(root,row,'scan_limit',now)
    return row

def next_scan(row,now):
    first=first_scan(row)
    if now<first:return first
    return first+((now-first)//INTERVAL+1)*INTERVAL

def due(row,now):
    return row and row['state']=='waiting' and now.date().isoformat()==row['date'] and now>=max(first_scan(row),aware(row['next_at'])) and now<recovery.instant_cutoff(*times(row)[1:])

def begin(root,row,now):
    return write(root,{**row,'reason':'scanning','last_at':now.isoformat(),'next_at':next_scan(row,now).isoformat(),'scans':row['scans']+1})

def defer(root,row,now,reason):
    row=write(root,{**row,'reason':reason,'next_at':next_scan(row,now).isoformat()})
    lifecycle(root,row,'deferred',now)
    return row

def stop(root,row,now,active_booking=False):
    if not row or row['state']=='finished':raise ValueError('watch_exists')
    j=linked(root,row)
    if j and j['state']!='finished':
        if active_booking or j['state']=='running':raise ValueError('account_busy')
        recovery.cancel_instant(root,now,row['date'])
    return finish(root,row,'cancelled',now)

def restart(root,cfg,now,day,earliest,latest,end,seats,opening,watch_id):
    row=expected(root,day,watch_id)
    if row['state']!='finished':raise ValueError('watch_exists')
    j=linked(root,row)
    if j and j['state']!='finished':raise ValueError('account_busy')
    # Explicit reactivation is a new intent. No old scans, counters or cart are reused.
    return create(root,cfg,now,day,earliest,latest,end,seats,opening)

def delete(root,now,day,watch_id):
    """Remove only the surveillance intent, never booking guards, codes or reports."""
    row=expected(root,day,watch_id)
    if row['state']!='finished':
        row=stop(root,row,now)
    j=linked(root,row)
    if j and j['state']!='finished':raise ValueError('account_busy')
    path(root).unlink()
    sync_directory(root)
    lifecycle(root,row,'deleted',now)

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

def scan(row,seats,now,session_factory=requests.Session,*,probe_fn=None,clock_now=None,allowed=None):
    """Return only the first matching seat and earliest complete allowed interval."""
    start,latest,end=times(row)
    floor=start.replace(tzinfo=None);current=now.replace(tzinfo=None)
    latest=latest.replace(tzinfo=None);end=end.replace(tzinfo=None)
    states=[]
    probe_fn=probe_fn or availability_v1.probe
    with session_factory() as s:
        s.trust_env=False
        for seat in seats:
            if allowed is not None and not allowed():
                return {'id':row['id'],'scan':row['scans'],'reason':'partial','states':states}
            try:
                slots=probe_fn(s,seat,date.fromisoformat(row['date']))
                if clock_now is not None:current=clock_now().replace(tzinfo=None)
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
                return {'id':row['id'],'scan':row['scans'],'reason':'server_refused','states':states,'pause_until':availability_v1.backoff(clock_now() if clock_now else now,exc.retry_after).isoformat()}
            except (availability_v1.ProbeUnavailable,requests.RequestException):
                states.append({'seat':seat,'state':'unknown'})
                return {'id':row['id'],'scan':row['scans'],'reason':'unknown','states':states}
            except (ValueError,TypeError,engine.Stop):
                states.append({'seat':seat,'state':'unknown'})
    return {'id':row['id'],'scan':row['scans'],'reason':'unknown' if any(r['state']=='unknown' for r in states) else 'no_match','states':states}

def scan_burst(row,seats,now,session_factory=requests.Session,*,sleep=time.sleep,monotonic=time.monotonic):
    # A bounded, sequential batch. No holds, no parallel traffic and no retries after refusal.
    started=monotonic();observations=[];cache={}
    def clock_now():return now+timedelta(seconds=max(0,monotonic()-started))
    cutoff=recovery.instant_cutoff(*times(row)[1:])
    def allowed():return monotonic()-started<BURST_BUDGET and clock_now().date().isoformat()==row['date'] and clock_now()>=first_scan(row) and clock_now()<cutoff
    def probe(s,seat,day):
        return availability_v1.probe(s,seat,day,metadata_cache=cache)
    with session_factory() as session:
        for i in range(PASSES):
            if not allowed():break
            at=clock_now()
            result=scan(row,seats,at,lambda:nullcontext(session),probe_fn=probe,clock_now=clock_now,allowed=allowed)
            observations.append({'pass':i+1,'started_at':at.isoformat(),'finished_at':clock_now().isoformat(),
                                 'reason':result['reason'],'states':result.get('states',[])})
            if result['reason']!='no_match' or i==PASSES-1:break
            if monotonic()-started+PASS_GAP>=BURST_BUDGET or clock_now()+timedelta(seconds=PASS_GAP)>=cutoff:break
            sleep(PASS_GAP)
    if not observations:result={'id':row['id'],'scan':row['scans'],'reason':'partial','states':[]}
    end_reason=result['reason'] if result['reason']!='no_match' else 'completed' if len(observations)==PASSES else 'cutoff' if clock_now()+timedelta(seconds=PASS_GAP)>=cutoff else 'budget'
    return {**result,'observations':observations,'passes':len(observations),'burst_end':end_reason}

def write_report(root,row,event,now,retention=100):
    import report_web
    name=now.strftime('%Y%m%dT%H%M%S')+'-face'+secrets.token_hex(2)+'.json'
    evidence={'version':'watch-v2','mode':'watch','time':now.isoformat(),'complete':True,'events':[
        {'test':'run_started','target_date':row['date'],'start':row['earliest'],'end':row['end']},
        {'watch_id':row['id'],'opening':row.get('opening',DEFAULT_OPENING),'latest':row['latest'],'next_at':row['next_at'],'seats':row['seats'],**event}]}
    atomic(root/'reports'/name,json.dumps(evidence,ensure_ascii=False).encode(),exclusive=True)
    scans=sorted((p for p in (root/'reports').glob('*-face????.json') if report_web.valid_report_name(p.name)),reverse=True)
    for p in scans[max(10,min(retention,100)):]:
        doc=report_web.read_report(p)
        if doc and doc.get('mode')=='watch':p.unlink(missing_ok=True)

def lifecycle(root,row,event,now):
    # The watch file is authoritative even when the optional report cannot be saved.
    try:write_report(root,row,{'test':'watch_lifecycle','event':event,'state':row['state'],'reason':row['reason']},now)
    except OSError:print('Surveillance : journal non enregistré',flush=True)

def scan_report(root,row,result,now,retention=100):
    write_report(root,row,{'test':'watch_scan','scan':row['scans'],'result':result.get('reason'),'states':result.get('states',[]),
                          'passes':result.get('passes',1),'burst_end':result.get('burst_end'),'observations':result.get('observations',[]),
                          'selected_seat':result.get('seat'),'selected_start':result.get('start')},now,retention)

def accept(root,cfg,row,result,now):
    """Callback in coordinator. No HTTP, and re-check all authorization/guard constraints."""
    if not row or row['state']!='waiting' or result.get('id')!=row['id'] or result.get('scan')!=row['scans']:return
    if row['reason']!='scanning':return
    reason=result.get('reason')
    row=write(root,{**row,'reason':reason if reason in ('found','no_match','unknown','server_refused','partial') else 'unknown',
                    'last_states':result.get('states',[])})
    if reason=='server_refused':return finish(root,row,reason,now)
    if reason!='found':return row
    if not (cfg['consent'] and cfg['username'] and cfg['password']):return finish(root,row,'configuration_changed',now)
    if recovery.submission_outcome(root,{'intent':{'date':row['date']}}):return sync(root,cfg,now)
    start=datetime.combine(date.fromisoformat(row['date']),configuration.hm(result['start']),configuration.TZ)
    earliest,latest,end=times(row)
    seat=result.get('seat')
    if seat not in row['seats'] or not earliest<=start<=latest or now>=recovery.instant_cutoff(start,end):return defer(root,row,now,'booking_failed')
    # Preserve the selected preferred seat; later favorites may be used for the same exact interval.
    # The booking coordinator will re-filter to avoid conflicts with other accounts.
    seats=row['seats'][row['seats'].index(seat):][:8]
    try:
        recovery.queue_instant(cfg,root,now,row['date'],result['start'],row['end'],','.join(map(str,seats)),watch_id=row['id'],watch_scan=row['scans'])
    except ValueError as exc:
        if str(exc) in ('recovery_near','instant_cooldown'):return defer(root,row,now,'booking_failed')
        if str(exc)=='instant_guard':return sync(root,cfg,now)
        return finish(root,row,'storage_error',now)
    return sync(root,cfg,now)
