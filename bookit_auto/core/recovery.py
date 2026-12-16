"""Durable, bounded full-process recovery for an already authorised scheduled or immediate booking.

Reuse the scheduling claim itself as the journal; explicit immediate intents have their own journal. Legacy/invalid claims are never
replayed. The separate date-level submission guard is always authoritative.
No credentials, session tokens or cart checksums are persisted here.
"""
from datetime import datetime,timedelta,date,time
import re
import json,secrets
import configuration,job_plan,scheduling,seat_resolver
from persistence import atomic,claim,exists

DELAYS=(30,60)
MAX_CYCLES=1+len(DELAYS)
WINDOW=300
CURRENT_SLOT=timedelta(minutes=30)
RETRYABLE={'temporary_error','availability_unverified','pending','worker_interrupted','opening_window_missed','local_error','hold_unverified'}
RESULTS=RETRYABLE|{'confirmed','submission_unknown','occupied','refused','auth_required','unsafe_response','storage_error','unavailable','expired','configuration_changed','cancelled','retry_exhausted'}
STATES={'queued','running','waiting','finished'}

def identity(cfg,opening):
    day=cfg.get('manual_day') or scheduling.target(opening,cfg)
    start,end=configuration.interval_for(day,cfg)
    if not start or not end:raise ValueError('recovery_interval')
    return {'opening':opening.isoformat(),'date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),
            'seats':list(cfg.get('candidate_seats',(cfg['ids']['seat_id'],))), 'job_id':cfg.get('job_id')}

def encode(row):return json.dumps(row,ensure_ascii=False,separators=(',',':')).encode()
def write(path,row):atomic(path,encode(row));return row
def read(path):
    try:
        if path.is_symlink() or path.stat().st_size>8192:return None
        row=json.loads(path.read_text())
        if not isinstance(row,dict) or row.get('schema')!=1 or row.get('state') not in STATES:return None
        if type(row.get('cycle')) is not int or not 0<=row['cycle']<=MAX_CYCLES:return None
        if row['state']=='queued' and (row['cycle']!=0 or row.get('instant') is not True):return None
        if row['state'] in ('running','waiting') and row['cycle']==0:return None
        if row['cycle']==0 and row.get('instant') is not True:return None
        if 'instant' in row and row['instant'] is not True:return None
        if 'watch_id' in row and (row.get('instant') is not True or not re.fullmatch(r'[a-f0-9]{24}',row['watch_id']) or type(row.get('watch_scan')) is not int or not 1<=row['watch_scan']<=49):return None
        wanted=row.get('intent')
        if not isinstance(wanted,dict) or row.get('reason') not in RESULTS|{None}:return None
        if set(wanted)!={'opening','date','start','end','seats','job_id'}:return None
        if date.fromisoformat(wanted['date']).isoformat()!=wanted['date']:return None
        if not configuration.hm(wanted['start'])<configuration.hm(wanted['end']):return None
        if not isinstance(wanted['seats'],list) or not 1<=len(wanted['seats'])<=8 or any(type(v) is not int or v<1 for v in wanted['seats']):return None
        if wanted['job_id'] is not None and not re.fullmatch(r'[a-f0-9]{24}',wanted['job_id']):return None
        cart_seats=row.get('cart_seats',[])
        if not isinstance(cart_seats,list) or any(type(v) is not int or v not in wanted['seats'] for v in cart_seats):return None
        opening=datetime.fromisoformat(wanted['opening'])
        if opening.tzinfo is None:return None
        for key in ('deadline','started_at','due_at'):
            if datetime.fromisoformat(row[key]).tzinfo is None:return None
        if datetime.fromisoformat(row['deadline'])>opening+timedelta(seconds=WINDOW):return None
        if row.get('instant'):
            d=date.fromisoformat(wanted['date']);start=datetime.combine(d,configuration.hm(wanted['start']),configuration.TZ);end=datetime.combine(d,configuration.hm(wanted['end']),configuration.TZ)
            if datetime.fromisoformat(row['deadline'])>instant_cutoff(start,end):return None
        return row
    except (OSError,ValueError,TypeError,KeyError):return None

def initial(path,cfg,opening,now):
    wanted=identity(cfg,opening)
    start=datetime.fromisoformat(wanted['date']+'T'+wanted['start']).replace(tzinfo=opening.tzinfo)
    deadline=min(opening+timedelta(seconds=WINDOW),start)
    row={'schema':1,'intent':wanted,'state':'running','cycle':1,'started_at':now.isoformat(),
         'due_at':now.isoformat(),'deadline':deadline.isoformat(),'reason':None}
    return row if claim(path,encode(row)) else None

def submission_outcome(root,row):
    day=row['intent']['date'];path=root/'bookings'/(day+'.json')
    if not exists(path):return None
    try:
        if path.is_symlink() or path.stat().st_size>16384:return 'submission_unknown'
        guard=json.loads(path.read_text())
        if guard.get('state')=='confirmed' and guard.get('date')==day:return 'confirmed'
    except (OSError,ValueError,TypeError,AttributeError):pass
    return 'submission_unknown'

def submitted(root,row):return submission_outcome(root,row) is not None

def interruption_report(root,row,now,interrupted=True):
    # A worker may have died before flushing RAM diagnostics. Persist a compact explanation.
    import report_web
    wanted=row['intent']
    name=now.strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(4)+'.json'
    report={'version':'recovery-journal-v1','mode':'schedule','time':now.isoformat(),'complete':False,'events':[
        {'test':'run_started','target_date':wanted['date'],'opening':wanted['opening'],'start':wanted['start'],'end':wanted['end'],'seat_id':wanted['seats'][0]},
        {'test':'recovery_cycle','cycle':row['cycle']},
        {'test':'worker_interrupted' if interrupted else 'recovery_expired','reason':'worker_interrupted' if interrupted else 'expired'},
        {'test':'cycle_result','cycle':row['cycle'],'state':row['state'],'reason':row['reason'],'result':'worker_interrupted' if interrupted else 'expired','next_at':row['due_at'] if row['state']=='waiting' else None}]}
    atomic(root/'reports'/name,json.dumps(report,ensure_ascii=False).encode())
    report_web.record_incident(root,name,report)

def finish(path,root,outcome,now,cart_seats=()):
    row=read(path)
    if not row or row['state']!='running':return row
    interrupted=outcome=='worker_interrupted'
    if outcome!='confirmed':outcome=submission_outcome(root,row) or outcome
    if outcome not in RESULTS:outcome='unsafe_response'
    row={**row,'state':'finished','reason':outcome,'finished_at':now.isoformat(),
         'cart_seats':sorted(set(row.get('cart_seats',[]))|(set(row['intent']['seats']) if interrupted else set(cart_seats)&set(row['intent']['seats'])))}
    if outcome in RETRYABLE and row['cycle']<MAX_CYCLES:
        due=now+timedelta(seconds=DELAYS[row['cycle']-1])
        if due<datetime.fromisoformat(row['deadline']):
            row.update(state='waiting',due_at=due.isoformat())
        else:row['reason']='retry_exhausted';row['last_reason']=outcome
    elif outcome in RETRYABLE:row['reason']='retry_exhausted';row['last_reason']=outcome
    write(path,row)
    if interrupted:
        try:interruption_report(root,row,now)
        except (OSError,ValueError,TypeError,KeyError):pass
    return row

def begin(path,row,now):
    # Coordinator alone calls begin; caller verified current plan and date guard.
    if row['state'] not in ('waiting','queued') or now<datetime.fromisoformat(row['due_at']) or now>=datetime.fromisoformat(row['deadline']):raise ValueError('recovery_not_due')
    return write(path,{**row,'state':'running','cycle':row['cycle']+1,'started_at':now.isoformat(),'previous_reason':row['reason'],'reason':None})

def instant_open(day,now):
    delta=(day-now.date()).days
    return 0<=delta<4 or delta==4 and now.time()>=time(21)

def instant_cutoff(start,end):
    """Explicit booking can include the current half-hour, never an elapsed one.
    The server still has to offer the exact interval on its live grid.
    """
    return min(start+CURRENT_SLOT,end)

def instant_configuration(cfg,wanted):
    return {**cfg,'manual_day':date.fromisoformat(wanted['date']),
            'manual_interval':(configuration.hm(wanted['start']),configuration.hm(wanted['end'])),
            'ids':{'seat_id':wanted['seats'][0]},'candidate_seats':tuple(wanted['seats']), 'immediate':True}

def queue_instant(cfg,root,now,day,start,end,seats,*,watch_id=None,watch_scan=None):
    if not cfg['consent'] or not cfg['username'] or not cfg['password']:raise ValueError('consent_required')
    day=date.fromisoformat(day);start=configuration.hm(start);end=configuration.hm(end)
    if not instant_open(day,now):raise ValueError('instant_closed')
    if not start or not end or start>=end:raise ValueError('instant_interval')
    start_at=datetime.combine(day,start,tzinfo=now.tzinfo);end_at=datetime.combine(day,end,tzinfo=now.tzinfo)
    if now>=instant_cutoff(start_at,end_at):raise ValueError('instant_interval')
    wanted_seats=[seat_resolver.seat_id(v.strip()) for v in seats.split(',') if v.strip()] if seats.strip() else list(cfg['candidate_seats'])
    if not 1<=len(wanted_seats)<=8 or len(set(wanted_seats))!=len(wanted_seats):raise ValueError('invalid_favorites')
    if exists(root/'bookings'/(day.isoformat()+'.json')):raise ValueError('instant_guard')
    path=root/'attempts'/'instant.lock';previous=read(path)
    if exists(path):
        if not previous or previous['state']!='finished':raise ValueError('recovery_near')
        if now-datetime.fromisoformat(previous.get('finished_at',previous['started_at']))<timedelta(seconds=60):raise ValueError('instant_cooldown')
        # Preserve evidence before replacing a completed explicit intent.
        if not claim(path.with_name('instant-'+secrets.token_hex(8)+'.lock'),encode(previous)):raise ValueError('storage_error')
    wanted={'opening':now.isoformat(),'date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seats':wanted_seats,'job_id':None}
    deadline=min(now+timedelta(seconds=WINDOW),instant_cutoff(start_at,end_at))
    cart_seats=set()
    for old in recent(root,now,limit=30):
        if old['intent']['date']==wanted['date'] and now-datetime.fromisoformat(old.get('finished_at',old['started_at']))<timedelta(seconds=WINDOW):
            cart_seats.update(old.get('cart_seats',[]))
    row={'schema':1,'instant':True,'intent':wanted,'state':'queued','cycle':0,'started_at':now.isoformat(),
         'cart_seats':sorted(cart_seats&set(wanted_seats)),
         'due_at':now.isoformat(),'deadline':deadline.isoformat(),'reason':None}
    if watch_id is not None:row.update(watch_id=watch_id,watch_scan=watch_scan)
    return write(path,row)

def cancel_instant(root,now,day):
    path=root/'attempts'/'instant.lock';row=read(path)
    if not row or row['intent']['date']!=day or row['state'] not in ('queued','waiting'):raise ValueError('calendar_locked')
    return write(path,{**row,'state':'finished','reason':'cancelled','finished_at':now.isoformat()})

def plans(cfg,root,now):
    # Look up only recent known claims. A historic empty lock never becomes a retry.
    for job in cfg.get('jobs',[]):
        opening=job['at']
        if -scheduling.PREP_SECONDS<=now.timestamp()-opening.timestamp()<=86400:
            yield job_plan.configuration(cfg,job),opening,job_plan.guard(root,job),job['day'].isoformat() not in cfg.get('skip_dates',())
    for delta in (-1,0,1):
        opening=scheduling.opening_on(now.date()+timedelta(days=delta),cfg['trigger'],now.tzinfo)
        if opening and -scheduling.PREP_SECONDS<=now.timestamp()-opening.timestamp():
            yield cfg,opening,scheduling.guard(root,opening),scheduling.eligible(opening,cfg)

def pending(cfg,root,now,*,active=False):
    """Return one pending journal, including waiting-before-due. No replay if config changed."""
    path=root/'attempts'/'instant.lock'
    instant=read(path)
    explicit=[]
    if instant and instant['state']!='finished':
        wanted=instant['intent'];opening=datetime.fromisoformat(wanted['opening'])
        explicit=[(instant_configuration(cfg,wanted),opening,path,bool(cfg['consent'] and cfg['username'] and cfg['password']))]
    for planned,opening,path,eligible in (*explicit,*plans(cfg,root,now)):
        row=read(path)
        if not row or row['state']=='finished':continue
        if active:continue
        if submitted(root,row):
            finish(path,root,'worker_interrupted',now) if row['state']=='running' else write(path,{**row,'state':'finished','reason':submission_outcome(root,row),'finished_at':now.isoformat()});continue
        if now>=datetime.fromisoformat(row['deadline']):
            interrupted=row['state']=='running'
            row=write(path,{**row,'state':'finished','reason':'expired','finished_at':now.isoformat()})
            try:interruption_report(root,row,now,interrupted)
            except (OSError,ValueError,TypeError,KeyError):pass
            continue
        if not eligible or (not row.get('instant') and cfg['mode']!='schedule') or row['intent']!=identity(planned,opening):
            write(path,{**row,'state':'finished','reason':'configuration_changed','finished_at':now.isoformat()});continue
        if row['state']=='running':
            row=finish(path,root,'worker_interrupted',now)
        if row and row['state'] in ('queued','waiting'):
            return planned,opening,path,row
    return None

def missed_report(root,state,now):
    import report_web
    intended=state.get('intent')
    if not intended:return
    waits=state.get('waits',[])
    report={'version':'recovery-journal-v1','mode':'schedule','time':now.isoformat(),'complete':True,'events':[
        {'test':'run_started','target_date':intended['date'],'opening':intended['opening'],'start':intended['start'],'end':intended['end'],'seat_id':intended['seats'][0]},
        {'test':'worker_dispatch_missed','waits':waits,'reason':waits[-1]['reason'] if waits else 'unknown'},
        {'test':'cycle_result','state':'finished','reason':'dispatch_missed','result':'dispatch_missed'}]}
    name=now.strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(4)+'.json'
    atomic(root/'reports'/name,json.dumps(report,ensure_ascii=False).encode())
    report_web.record_incident(root,name,report)

def cancel_changed(root,cfg,now):
    """Stop a waiting intent if the user edits its date, interval, seats, trigger or mode."""
    for path in (root/'attempts').glob('*.lock'):
        row=read(path)
        if not row or row['state'] not in ('waiting','queued'):continue
        if now>=datetime.fromisoformat(row['deadline']):continue
        if row.get('instant'):
            if not (cfg['consent'] and cfg['username'] and cfg['password']):write(path,{**row,'state':'finished','reason':'configuration_changed','finished_at':now.isoformat()})
            continue
        wanted=row['intent'];opening=datetime.fromisoformat(wanted['opening']).astimezone(configuration.TZ)
        if wanted['job_id']:
            job=next((j for j in cfg.get('jobs',[]) if j['id']==wanted['job_id']),None)
            current=job_plan.configuration(cfg,job) if job else None
            eligible=job is not None and job['day'].isoformat() not in cfg.get('skip_dates',())
        else:
            current=cfg
            expected=scheduling.opening_on(opening.date(),cfg['trigger'],configuration.TZ)
            eligible=expected==opening and scheduling.eligible(opening,cfg)
        if cfg['mode']!='schedule' or not eligible or current is None or identity(current,opening)!=wanted:
            write(path,{**row,'state':'finished','reason':'configuration_changed','finished_at':now.isoformat()})

def worker_cfg(cfg,path,row):
    return {**cfg,'recovery_path':str(path),'recovery_cycle':row['cycle'],'recovery_deadline':row['deadline'],
            'recovery_previous_reason':row.get('previous_reason'),'recovery_cart_seats':tuple(row.get('cart_seats',[])), 'watch_booking':bool(row.get('watch_id'))}

def recent(root,now,limit=8):
    paths=[]
    for p in (root/'attempts').glob('*.lock'):
        try:paths.append((p.stat().st_mtime,p))
        except OSError:continue
    paths=[p for _,p in sorted(paths,reverse=True)[:30]]
    rows=[]
    for path in paths:
        row=read(path)
        if not row:continue
        if datetime.fromisoformat(row['started_at'])<now-timedelta(days=7):continue
        # A stale orphan waiting state is never represented as still actively scheduled.
        if row['state']!='finished' and now>=datetime.fromisoformat(row['deadline']):row={**row,'state':'finished','reason':'expired'}
        outcome=submission_outcome(root,row)
        if outcome:row={**row,'state':'finished','reason':outcome}
        rows.append(row)
    return rows[:limit]
