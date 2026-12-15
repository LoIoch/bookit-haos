"""Bounded multi-account orchestration. Legacy protocol runs in isolated processes.
Only the coordinator creates booking claims; a worker never processes two accounts at once.
"""
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from datetime import datetime
import threading,time
import accounts,haos,job_plan,scheduling,booking_history,checkin,mail_v1,libraries,availability_v1,recovery
from persistence import claim,exists

MAX_WORKERS=4

def execute(kind,cfg,root,now,opening=None,pending=()):
    if kind=='booking':
        return haos.run_once(cfg,root,now,True,opening)
    if kind=='availability':return availability_v1.run(root,pending,now)
    if kind=='diagnostic':
        haos.run_once(cfg,root,now,False);return None
    if kind=='checkin':
        return checkin.run_due(root,cfg,now)
    if kind=='mail':return [(ident,mail_v1.reconcile(root,msg,catalogue=cfg['libraries'])) for ident,msg in pending]
    raise ValueError('unknown_operation')

def intent(cfg,root,now):
    if cfg['mode']!='schedule':return None
    job=job_plan.active(now,cfg,root)
    if job is not None:return job_plan.configuration(cfg,job),job['at'],job_plan.guard(root,job)
    opening=scheduling.active_opening(now,cfg,root)
    if opening is not None:return cfg,opening,scheduling.guard(root,opening)
    # A slow worker, a reboot or an internal conflict must not silently consume the
    # whole opportunity. Admit a first attempt within the same bounded recovery window.
    for planned,opening,path,eligible in recovery.plans(cfg,root,now):
        if not eligible or not scheduling.LATE_SECONDS<=now.timestamp()-opening.timestamp()<recovery.WINDOW:continue
        day=haos.target_for(opening,planned);start,_=haos.interval_for(day,planned)
        if start is None or datetime.combine(day,start,tzinfo=now.tzinfo)<=now:continue
        if not exists(path) and not exists(root/'bookings'/(day.isoformat()+'.json')):
            return planned,opening,path
    return None

def conflicts(a,b):
    # Conservative date-level exclusion if a time interval is not known.
    return a[0]==b[0] and (not a[1] or not a[2] or not b[1] or not b[2] or a[1]<b[2] and b[1]<a[2])

def wanted(cfg,opening):
    day=haos.target_for(opening,cfg);start,end=haos.interval_for(day,cfg)
    return day.isoformat(),start.strftime('%H:%M') if start else '',end.strftime('%H:%M') if end else '',set(cfg.get('candidate_seats',(cfg['ids']['seat_id'],)))

def candidate_filter(cfg,opening,blocked):
    request=wanted(cfg,opening);excluded=set()
    for other in blocked:
        if conflicts(request,other):excluded.update(other[3])
    seats=tuple(s for s in cfg.get('candidate_seats',(cfg['ids']['seat_id'],)) if s not in excluded)
    return {**cfg,'ids':{'seat_id':seats[0]},'candidate_seats':seats} if seats else None

class Coordinator:
    def __init__(self,store,executor=None):
        self.store=store;self.pool=executor or ProcessPoolExecutor(max_workers=MAX_WORKERS,mp_context=get_context('spawn'))
        self.lock=threading.RLock();self.active={};self.last_check={};self.last_mail={};self.diagnostics=set();self.results={};self.stop=threading.Event();self.last_availability=-1000;self.booking_waits={};self.previous_tick=None;self.booking_claims={};self.pool_broken=False;self.owns_pool=executor is None
    def save(self,*args):
        with self.lock:
            if args[0] in self.active:raise ValueError('account_busy')
            ident=self.store.save(*args)
            # Only on explicit configuration writes, not by scanning all claims each tick.
            account=next(a for a in self.store.list() if a['id']==ident)
            recovery.cancel_changed(self.store.root_for(ident),accounts.validate(account['raw']),datetime.now(accounts.configuration.TZ))
            return ident
    def book_now(self,ident,day,start,end,seats='',now=None):
        now=now or datetime.now(accounts.configuration.TZ)
        with self.lock:
            a=next((x for x in self.store.list() if x['id']==ident),None)
            if a is None:raise ValueError('account')
            cfg=accounts.validate(a['raw']);root=self.store.root_for(ident)
            if ident in self.active:raise ValueError('account_busy')
            if recovery.pending(cfg,root,now):raise ValueError('recovery_near')
            if intent(cfg,root,now):raise ValueError('schedule_near')
            if cfg['mode']=='schedule':
                openings=scheduling.upcoming(now,cfg,root,limit=1)+[j['at'] for j in job_plan.upcoming(now,cfg,root)]
                if openings and min(t.timestamp() for t in openings)-now.timestamp()<recovery.WINDOW:raise ValueError('schedule_near')
            return recovery.queue_instant(cfg,root,now,day,start,end,seats)
    def cancel_now(self,ident,day):
        with self.lock:
            if ident in self.active:raise ValueError('account_busy')
            return recovery.cancel_instant(self.store.root_for(ident),datetime.now(accounts.configuration.TZ),day)
    def availability(self,ident,day,start,end):
        from datetime import date,time as daytime,timedelta
        now=datetime.now(accounts.configuration.TZ);day=date.fromisoformat(day);start=daytime.fromisoformat(start);end=daytime.fromisoformat(end)
        if not now.date()<=day<=now.date()+timedelta(days=4) or not start<end or start.second or end.second or start.microsecond or end.microsecond or start.tzinfo or end.tzinfo:raise ValueError('invalid_interval')
        with self.lock:
            if ident in self.active or len(self.active)>=MAX_WORKERS or time.monotonic()-self.last_availability<60:raise ValueError('busy_or_rate_limit')
            a=next((x for x in self.store.list() if x['id']==ident),None)
            if a is None:raise ValueError('account')
            cfg=accounts.validate(a['raw']);root=self.store.root_for(ident)
            if recovery.pending(cfg,root,now):raise ValueError('recovery_near')
            if cfg['mode']=='schedule':
                openings=scheduling.upcoming(now,cfg,root,limit=1)+[j['at'] for j in job_plan.upcoming(now,cfg,root)]
                if openings and min(t.timestamp() for t in openings)-now.timestamp()<180:raise ValueError('schedule_near')
                if cfg['auto_checkin'] and any(checkin.eligibility(r,now)=='awaiting_presence' for r in booking_history.read(root,since=now.date().isoformat())):raise ValueError('checkin_near')
            self.last_availability=time.monotonic()
            self.launch(ident,'availability',cfg,now,pending=(day,datetime.combine(day,start),datetime.combine(day,end),cfg['candidate_seats']))
    def record_booking_wait(self,ident,opening,now,reason,active_kind=None,planned=None):
        key=opening.isoformat()
        state=self.booking_waits.get(ident)
        if state is None or state['opening']!=key:
            state={'opening':key,'waits':[]};self.booking_waits[ident]=state
        if planned is not None:state['intent']=recovery.identity(planned,opening)
        event={'at':now.isoformat(),'reason':reason,'workers_active':len(self.active)}
        if active_kind is not None:event['active_kind']=active_kind
        waits=state['waits']
        # One record for each change of reason, count consecutive observations.
        condition={k:v for k,v in event.items() if k!='at'}
        if waits and all(waits[-1].get(k)==v for k,v in condition.items()) and waits[-1].get('active_kind')==event.get('active_kind'):
            waits[-1]['last_at']=now.isoformat();waits[-1]['observations']+=1
        elif len(waits)<120:waits.append({**event,'observations':1,'last_at':now.isoformat()})
    def launch(self,ident,kind,cfg,now,opening=None,pending=(),request=None):
        try:future=self.pool.submit(execute,kind,cfg,self.store.root_for(ident),now,opening,pending)
        except BrokenProcessPool:
            self.pool_broken=True;raise
        self.active[ident]=(future,kind,request)
    def tick(self,now=None):
        now=now or datetime.now(accounts.configuration.TZ);mono=time.monotonic()
        with self.lock:
            previous_tick=self.previous_tick;self.previous_tick=now
            for ident,(f,kind,req) in list(self.active.items()):
                if not f.done():continue
                path=self.booking_claims.pop(ident,None) if kind=='booking' else None
                try:
                    result=f.result()
                    if kind=='mail':
                        for mid,state in result:
                            self.store.finish_mail(mid,state)
                    self.results[ident]=kind+':'+(result if isinstance(result,str) else 'finished')
                    if path is not None:
                        # Normally the worker has already durably recorded its outcome.
                        recovery.finish(path,self.store.root_for(ident),result if isinstance(result,str) else 'unavailable',now)
                except Exception as exc:
                    self.results[ident]=kind+':interrupted_or_error'
                    if isinstance(exc,BrokenProcessPool):self.pool_broken=True
                    if path is not None:
                        recovery.finish(path,self.store.root_for(ident),'worker_interrupted',now)
                del self.active[ident]
            if self.pool_broken:
                if self.active or not self.owns_pool:return
                self.pool.shutdown(wait=False,cancel_futures=True)
                self.pool=ProcessPoolExecutor(max_workers=MAX_WORKERS,mp_context=get_context('spawn'))
                self.pool_broken=False
            rows=self.store.list();valid=[];occupied=[];catalogue=self.store.catalogue()
            for a in rows:
                root=self.store.root_for(a['id'])
                try:cfg=accounts.validate(a['raw']);cfg['libraries']=catalogue
                except ValueError:self.results[a['id']]='invalid_configuration';continue
                valid.append((a,cfg,root))
                for r in booking_history.read(root,since=now.date().isoformat()):
                    if not exists(root/'cancellations'/(r['date']+'.json')):occupied.append((a['id'],(r['date'],r['start'],r['end'],{r['seat_id']})))
            # All due higher-priority requests are reserved locally before lower-priority dispatch.
            # If no non-conflicting seat, wait within the existing opening window; do not consume claim.
            waiting_recovery=set()
            for a,cfg,root in valid:
                ident=a['id']
                pending=recovery.pending(cfg,root,now,active=ident in self.active)
                journal=None
                if pending:
                    planned,opening,guard,journal=pending
                    waiting_recovery.add(ident)
                    if now<datetime.fromisoformat(journal['due_at']):
                        self.results[ident]='booking:retry_waiting'
                        continue
                    plan=(planned,opening,guard)
                else:plan=intent(cfg,root,now)
                if not plan:
                    missed=self.booking_waits.pop(ident,None)
                    if missed and now.timestamp()-datetime.fromisoformat(missed['opening']).timestamp()>=recovery.WINDOW:
                        try:recovery.missed_report(root,missed,now);self.results[ident]='booking:dispatch_missed'
                        except (OSError,ValueError,TypeError,KeyError):pass
                    continue
                planned,opening,guard=plan
                if ident in self.active:
                    self.record_booking_wait(ident,opening,now,'account_busy',self.active[ident][1],planned)
                    occupied.append((ident,wanted(planned,opening)));continue
                blockers=[x for owner,x in occupied if owner!=ident]
                blockers += [r for owner,(_,_,r) in self.active.items() if owner!=ident and r is not None]
                filtered=candidate_filter(planned,opening,blockers)
                if filtered is None:
                    self.record_booking_wait(ident,opening,now,'internal_conflict',planned=planned)
                    self.results[ident]='waiting_internal_conflict';continue
                req=wanted(filtered,opening)
                occupied.append((ident,req))
                if len(self.active)>=MAX_WORKERS:
                    self.record_booking_wait(ident,opening,now,'worker_capacity',planned=planned)
                    continue
                if self.pool_broken:continue
                row=recovery.begin(guard,journal,now) if journal else recovery.initial(guard,planned,opening,now)
                if row:
                    wait=self.booking_waits.pop(ident,None)
                    filtered={**recovery.worker_cfg(filtered,guard,row),'dispatch_diagnostic':{
                        'tick_at':now.isoformat(),'previous_tick_at':previous_tick.isoformat() if previous_tick else None,'submitted_at':datetime.now(accounts.configuration.TZ).isoformat(),
                        'workers_active_before_submit':len(self.active),
                        'waits':wait['waits'] if wait and wait['opening']==opening.isoformat() else [],
                    }}
                    try:
                        self.launch(ident,'booking',filtered,now,opening,request=req)
                        self.booking_claims[ident]=guard
                    except Exception as exc:
                        self.results[ident]='worker_unavailable_claim_preserved'
                        if isinstance(exc,BrokenProcessPool):self.pool_broken=True
                        recovery.finish(guard,root,'worker_interrupted',now)
            # Other work never occupies a booking worker during preparation for that account.
            for a,cfg,root in valid:
                ident=a['id']
                if ident in self.active or ident in waiting_recovery or self.pool_broken or len(self.active)>=MAX_WORKERS or intent(cfg,root,now):continue
                pending=self.store.pending(ident)
                if pending and mono-self.last_mail.get(ident,-1000)>=30:
                    self.last_mail[ident]=mono;self.launch(ident,'mail',cfg,now,pending=pending[:3]);continue
                if cfg['auto_checkin'] and any(msg['kind']!='confirmation' and msg['day']==now.date().isoformat() for msg in self.store.unresolved(ident)):continue
                if cfg['auto_checkin']:
                    # Do not check in while an anonymous cancellation for this exact interval is unresolved.
                    intervals={(r['date'],r['start'],r['end']) for r in booking_history.read(root,since=now.date().isoformat())}
                    if any(m['kind']!='confirmation' and (m['day'],m['start'],m['end']) in intervals for m in self.store.unresolved(None)):continue
                if cfg['mode']=='schedule' and cfg['auto_checkin'] and mono-self.last_check.get(ident,-1000)>=30:
                    self.last_check[ident]=mono
                    due=any(libraries.location(r,catalogue) is not None and checkin.eligibility(r,now)=='awaiting_presence' and checkin.stored_state(root,r) is None and not exists(root/'cancellations'/(r['date']+'.json')) for r in booking_history.read(root,since=now.date().isoformat()))
                    if due:self.launch(ident,'checkin',cfg,now);continue
                # Explicit diagnostic mode runs once per startup, without final confirmation.
                if cfg['mode']=='diagnostic' and ident not in self.diagnostics:
                    self.diagnostics.add(ident);self.launch(ident,'diagnostic',cfg,now)
    def run(self):
        while not self.stop.is_set():
            try:self.tick()
            except Exception:print('Coordinateur : erreur locale (aucune relance de soumission)',flush=True)
            self.stop.wait(1)
    def start(self):
        t=threading.Thread(target=self.run,name='bookit-coordinator',daemon=True);t.start();return t
