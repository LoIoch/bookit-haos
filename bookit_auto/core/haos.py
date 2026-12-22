"""HAOS application: configuration, booking orchestration and lifecycle."""

import flow
from functools import partial
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, urlencode
import hashlib, json, os, secrets, time as clock, fcntl
import requests
from cryptography.fernet import Fernet, InvalidToken
import base64
import app, engine, diagnostic_bookit as diag, consent_page, reservation, session_store, http_audit
from university_auth import prepare_login, complete_login, is_signed_in, AuthError

from configuration import TZ, DAY_KEYS, hm, options, interval_for, for_day, seats_for
DATA = Path('/data')
VERSION = '1.0.0-beta.25'
import report_web
import scheduling, job_plan, booking_history, recovery
from persistence import atomic, claim, exists, ensure_directory
import seat_resolver, manual_test, threading, checkin, ha_location

class Cache:
    # Encryption is derived from the configured password; no independent key file.
    # Supervisor's options.json itself is not encrypted by this app.
    def __init__(self,root,cfg):
        self.path=root/'session.enc';self.salt=root/'session.salt'
        self.user=cfg['username'];self.password=cfg['password'];self._cipher=None
    def cipher(self):
        if self._cipher is not None:return self._cipher
        if not self.salt.exists():atomic(self.salt,secrets.token_bytes(16))
        salt=self.salt.read_bytes()
        if len(salt)!=16:raise ValueError('invalid_salt')
        key=hashlib.scrypt((self.user+'\0'+self.password).encode(),salt=salt,n=2**14,r=8,p=1,dklen=32)
        self._cipher=Fernet(base64.urlsafe_b64encode(key))
        return self._cipher
    def load(self,jar):
        if not self.path.exists():return 0
        try:rows=session_store.decode(self.cipher().decrypt(self.path.read_bytes()),clock.time())
        except (OSError,ValueError,TypeError,KeyError,InvalidToken):return 0
        for c in rows:jar.set_cookie(c)
        return len(rows)
    def save(self,jar):
        blob,count=session_store.encode(jar,clock.time())
        atomic(self.path,self.cipher().encrypt(blob));return count
    def reset(self):self.path.unlink(missing_ok=True)

def target_for(now,cfg):return cfg.get('manual_day') or now.date()+timedelta(days=cfg['offset'])

def due(now,cfg):
    # Compatibility helper: the 60-second late window starts at the configured second.
    opening=scheduling.opening_on(now.date(),cfg['trigger'],now.tzinfo)
    return opening is not None and 0<=now.timestamp()-opening.timestamp()<scheduling.LATE_SECONDS and scheduling.eligible(opening,cfg)

@flow.protocol
def known_consent(c,page,cfg,events):
    found=consent_page.classify(page)
    if found is None:return None
    events.append({'test':'consent_metadata',**consent_page.metadata(page)})
    soup,(_,target,hidden,button,boxes)=found
    # Do not log names, values, raw page or SAML data. User explicitly enables
    # this after reviewing the Bookit/LibAuth consent on the official site.
    visible=soup.get_text(' ',strip=True).casefold()
    known=any(x in visible for x in ('libauth','bookit','springshare'))
    if not cfg['consent'] or not known:
        events.append({'test':'consent_required','known_service':known})
        raise app.ProtocolError('consent_declined','Consentement explicite nécessaire')
    pairs=hidden+[(button['name'],button.get('value',''))]+[(b['name'],b.get('value','on')) for b in boxes]
    p=urlsplit(target)
    result=(yield flow.call(c.call,'GET',urlunsplit((p.scheme,p.netloc,p.path,urlencode(pairs),''))))
    events.append({'test':'consent_accepted','remember_requested':bool(boxes)})
    return result

def cache_save(cache,jar,events,stage):
    try:events.append({'test':'session_cache_save','cookie_count':cache.save(jar),'stage':stage})
    except (OSError,ValueError):events.append({'test':'session_cache_save','result':'failed','stage':stage})

@flow.protocol
def choose_interval(cfg,day,transport,events,opening=None):
    profile_start,profile_end=interval_for(day,cfg)
    requested_start=datetime.combine(day,profile_start) if profile_start else None
    requested_end=datetime.combine(day,profile_end) if profile_end else None
    for attempt in range(1,4):
        # Re-evaluate the original intent on each fresh grid, not a previously
        # shortened interval. A surveillance booking already selected exact hours.
        start,end=requested_start,requested_end
        events.append({'test':'grid_query','attempt':attempt})
        with scheduling.phase(events,'grid'):
            j=(yield flow.call(engine.post_json,app.context(),transport,'/spaces/availability/grid',engine.grid_params(app.context(),day,transport.log)))
            if j.get('limitIssues'):raise engine.LimitStop('Limite Bookit')
            if j.get('error'):raise engine.CartRefused('Grille refusée')
            slots=engine.available(app.context(),j,day)
            rows=engine.grid_diagnostics(app.context(),j,day)
        events.append({'test':'bookit_grid','date':day.isoformat(),'available_count':len(slots),'seat_id':cfg['ids']['seat_id'],'attempt':attempt})
        events.append({'test':'grid_slots','slots':rows,'attempt':attempt})
        if start is None and slots:
            start=min(slots);end=slots[start][0]
        if start is not None:
            # Try the exact request first; there is no need to infer opening
            # bounds for an already valid interval.
            try:
                engine.ensure_interval(slots,start,end)
                return slots,start,end
            except engine.Stop:pass
            window=engine.offered_window(rows,day) if not cfg.get('watch_booking') and requested_start is not None else None
            if window:
                start,end=max(requested_start,window[0]),min(requested_end,window[1])
                if start>=end:
                    events.append({'test':'candidate_result','seat_id':cfg['ids']['seat_id'],'result':'outside_hours'})
                    events.append({'test':'booking','result':'outside_hours','requested_start':requested_start.strftime('%H:%M'),'requested_end':requested_end.strftime('%H:%M'),'offered_start':window[0].strftime('%H:%M'),'offered_end':window[1].strftime('%H:%M')})
                    return None
                if (start,end)!=(requested_start,requested_end):
                    try:
                        engine.ensure_interval(slots,start,end)
                    except engine.Stop:pass
                    else:
                        events.append({'test':'interval_adjusted','seat_id':cfg['ids']['seat_id'],'date':day.isoformat(),
                            'requested_start':requested_start.strftime('%H:%M'),'requested_end':requested_end.strftime('%H:%M'),
                            'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),
                            'offered_start':window[0].strftime('%H:%M'),'offered_end':window[1].strftime('%H:%M'),
                            'reason':'offered_grid_bounds'})
                        return slots,start,end
        if opening is None or attempt==3 or start is None or not scheduling.may_retry(rows,start,end):break
        delay=scheduling.GRID_RETRY_DELAYS[attempt-1]
        if not scheduling.retry_allowed(opening,datetime.now(TZ),delay):break
        events.append({'test':'grid_retry','delay_seconds':delay,'reason':'opening_not_yet_visible'})
        (yield flow.wait(delay,clock.sleep))
        if not scheduling.retry_allowed(opening,datetime.now(TZ),0):break
    overlap=[r['state'] for r in rows if start is not None and end is not None and datetime.fromisoformat(r['start'])<end and start<datetime.fromisoformat(r['end'])]
    reason='occupied' if 'reserved' in overlap else 'pending' if 'pending' in overlap else 'availability_unverified'
    seat=cfg['ids']['seat_id']
    possible_own_hold=seat in cfg.get('recovery_cart_seats',()) or any(e.get('test')=='selected_slot' and e.get('date')==day.isoformat() and e.get('seat_id')==seat for e in events)
    if possible_own_hold and reason in ('occupied','pending'):reason='hold_unverified'
    events.append({'test':'candidate_result','seat_id':seat,'result':reason})
    events.append({'test':'booking','result':'requested_interval_unavailable' if slots else 'unavailable'})
    return None

# Restart preparation only, never submission or SAML relays. A fresh grid supplies
# fresh checksums; ambiguous temporary holds are never treated as proof of competing bookings.
# Explicit refusals remain authoritative.
RECOVERABLE_CART_CODES=frozenset(('invalid_json','invalid_json_structure','invalid_timestamp',
    'cart_invalid_bookings','cart_missing_fields','cart_end_mismatch','cart_invalid_duration_options','grid_missing_slots','grid_invalid_slot'))
PREPARATION_RETRY_DELAYS=(2,4)
PREPARATION_RETRY_WINDOW=30

def preparation_failure(exc,stage):
    if isinstance(exc,engine.Stop):
        info=engine.stop_event(exc)
        recoverable=type(exc) is engine.Stop and info['code'] in RECOVERABLE_CART_CODES
        # A wrong seat or start, explicit limit/refusal, or disallowed duration stays fatal.
    elif isinstance(exc,app.ProtocolError):
        info={'code':exc.code,'http_status':exc.status,'retry_after_present':exc.retry_after}
        recoverable=exc.code=='http_error' and exc.status in (408,500,502,503,504) and not exc.retry_after
    else:
        timeout=isinstance(exc,requests.Timeout)
        info={'code':'network_timeout' if timeout else 'network_error'}
        recoverable=isinstance(exc,(requests.Timeout,requests.ConnectionError)) and not isinstance(exc,requests.exceptions.SSLError)
    cart_step=getattr(exc,'cart_step',None)
    if cart_step in ('add','update','duration'):info['cart_step']=cart_step
    return {**info,'test':'preparation_incident','stage':stage,'recoverable':recoverable}

@flow.protocol
def discover_seat(seat,transport,events,live):
    app.select_seat(seat)
    try:seat_page=(yield flow.call(transport.call,'GET',app.context().SEAT))
    except (requests.RequestException,app.ProtocolError) as exc:
        issue=preparation_failure(exc,'warmup');events.append({**issue,'seat_id':seat})
        if live and issue['recoverable']:
            events.append({'test':'candidate_result','seat_id':seat,'result':'temporary_error'});return None
        raise
    found,metadata=seat_resolver.detect(seat_page,seat);source='page'
    if found is None and metadata.get('page_verified') and metadata.get('candidate_count')==0 and seat==159820:
        found={'seat_id':159820,'eid':10407,'gid':2839,'lid':878};source='known_default'
    events.append({'test':'seat_discovery',**metadata,'source':source if found else 'unresolved','ids':found,'seat_id':seat})
    if found is None:
        events.append({'test':'candidate_result','seat_id':seat,'result':'unsafe_response'})
        events.append({'test':'booking','result':'seat_metadata_ambiguous' if metadata.get('candidate_count',0)>1 else 'seat_metadata_unresolved'})
    return found

def manual_interval_expired(cfg,start,end,now):
    if 'manual_day' not in cfg:return False
    cutoff=recovery.instant_cutoff(start,end) if cfg.get('immediate') else start
    return now.replace(tzinfo=None)>=cutoff

@flow.protocol
def prepare_candidates(cfg,day,transport,events,candidates,live,opening):
    deadline=clock.monotonic()+PREPARATION_RETRY_WINDOW
    restarts=0
    for candidate_index,found in enumerate(candidates):
        if cfg.get('recovery_deadline') and datetime.now(TZ)>=datetime.fromisoformat(cfg['recovery_deadline']):
            events.append({'test':'booking','result':'recovery_deadline_passed'});return None
        if set(found)=={'seat_id'}:
            found=(yield flow.call(discover_seat,found['seat_id'],transport,events,live))
            if found is None:continue
        cfg={**cfg,'ids':found};app.configure_seat(found)
        events.append({'test':'candidate_seat','seat_id':found['seat_id']})
        retry_opening=opening if live and candidate_index==0 and ('job_id' not in cfg or (opening is not None and (day-opening.date()).days==4 and time(21)<=opening.time()<time(21,1))) else None
        first=True
        while True:
            if cfg.get('recovery_deadline') and datetime.now(TZ)>=datetime.fromisoformat(cfg['recovery_deadline']):
                events.append({'test':'booking','result':'recovery_deadline_passed'});return None
            stage='grid'
            try:
                # A restart is exactly one fresh grid query, not another opening polling loop.
                selected=(yield flow.call(choose_interval,cfg,day,transport,events,retry_opening if first else None))
                if selected is None:break
                slots,start,end=selected
                if manual_interval_expired(cfg,start,end,datetime.now(TZ)):
                    events.append({'test':'booking','result':'manual_start_passed'});return None
                events.append({'test':'selected_slot','date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seat_id':found['seat_id']})
                stage='cart'
                with scheduling.phase(events,'cart'):
                    b=(yield flow.call(engine.prepare,app.context(),transport,day,slots,start,end))
                return cfg,b,start,end
            except (app.ProtocolError,engine.Stop,requests.RequestException) as exc:
                incident=preparation_failure(exc,stage)
                events.append({**incident,'seat_id':found['seat_id']})
                if not live or not incident['recoverable']:raise
                if restarts>=len(PREPARATION_RETRY_DELAYS) or clock.monotonic()+PREPARATION_RETRY_DELAYS[restarts]>deadline:
                    if candidate_index+1<len(candidates):
                        events.append({'test':'candidate_result','seat_id':found['seat_id'],'result':'temporary_error'})
                        break
                    raise
                delay=PREPARATION_RETRY_DELAYS[restarts]
                restarts+=1;first=False
                events.append({'test':'preparation_retry','attempt':restarts,'delay_seconds':delay,'stage':stage,'code':incident['code']})
                (yield flow.wait(delay,clock.sleep))
                if clock.monotonic()>deadline:raise
    return None

@flow.protocol
def perform(cfg,root,events,now,live=False,opening=None):
    day=target_for(opening or now,cfg)
    cfg=for_day(day,cfg)
    if cfg.get('recovery_deadline') and datetime.now(TZ)>=datetime.fromisoformat(cfg['recovery_deadline']):
        events.append({'test':'booking','result':'recovery_deadline_passed'});return
    app.select_seat(cfg['ids']['seat_id'])
    cache=Cache(root,cfg)
    c=(yield flow.choice(diag.MemoryClient,diag.async_memory_client))
    try:
        # A fresh daily LDAP session avoids expired IdP sessions.
        # Recent successful sessions can still be reused (e.g. diagnostic just before opening).
        try:recent=0<=clock.time()-cache.path.stat().st_mtime<=3600
        except OSError:recent=False
        cached=(yield flow.blocking(cache.load,c.session.cookies)) if not live or recent else 0
        events.append({'test':'session_cache_load','cookie_count':cached,'policy':'reuse' if not live or recent else 'fresh_daily_login'})
        diag.attach_trace(c.session,events)
        try:
            with scheduling.phase(events,'authentication'):
                r,f=(yield flow.call(prepare_login,c))
                if f is not None:
                    page=(yield flow.call(complete_login,c,r,f,cfg['username'],cfg['password']))
                else:page=r
                signed=is_signed_in(page)
                events.append({'test':'university_authenticated','signed_in_marker':signed})
                if not signed:raise AuthError('unconfirmed_login')
                (yield flow.blocking(cache_save,cache,c.session.cookies,events,'authentication'))
            transport=diag.BookitDryRun(c.session,events)
            candidates=[]
            with scheduling.phase(events,'warmup'):
                seats=cfg.get('candidate_seats',(cfg['ids']['seat_id'],))
                for i,seat in enumerate(seats):
                    if cfg.get('recovery_deadline') and datetime.now(TZ)>=datetime.fromisoformat(cfg['recovery_deadline']):
                        events.append({'test':'booking','result':'recovery_deadline_passed'});return
                    found=(yield flow.call(discover_seat,seat,transport,events,live))
                    if found:
                        candidates.append(found)
                        # Only the main candidate needs metadata before opening.
                        # Discover alternatives lazily, after the previous candidate fails.
                        candidates.extend({'seat_id':alternative} for alternative in seats[i+1:])
                        break
            if not candidates:return
            if opening is not None:
                with scheduling.phase(events,'wait_opening'):
                    current=datetime.now(TZ)
                    if cfg.get('recovery_deadline') and current>=opening:
                        allowed=current<datetime.fromisoformat(cfg['recovery_deadline'])
                    else:allowed=(yield flow.call(scheduling.wait_open,opening,lambda:datetime.now(TZ),sleep=clock.sleep))
                if not allowed:
                    events.append({'test':'booking','result':'opening_window_missed'});return
                events.append({'test':'opening_reached','delay_ms':round((datetime.now(TZ).timestamp()-opening.timestamp())*1000)})
            prepared=(yield flow.call(prepare_candidates,cfg,day,transport,events,candidates,live,opening))
            if prepared is None:return
            cfg,b,start,end=prepared
            with scheduling.phase(events,'bookit_sso'):
                r=(yield flow.call(engine.auth_start,app.context(),transport,b))
                r=(yield flow.call(app.auth,transport,r,allow_password=False,consent_handler=partial(known_consent,transport,cfg=cfg,events=events)))
                payload=engine.checkout_data(app.context(),r)
            if cfg.get('recovery_deadline') and datetime.now(TZ)>=datetime.fromisoformat(cfg['recovery_deadline']):
                events.append({'test':'booking','result':'recovery_deadline_passed'});return
            if manual_interval_expired(cfg,start,end,datetime.now(TZ)):
                events.append({'test':'booking','result':'manual_start_passed'});return
            events.append({'test':'bookit_checkout_ready','result':'success','confirmation_sent':False})
            # Never persist Bookit cart or LibAuth transaction cookies. Final confirmation is never replayed.
            if live:
                with scheduling.phase(events,'checkout'):
                    (yield flow.call(reservation.submit_once,c.session,day,start,end,payload,events,ask=lambda _: 'RESERVER',directory=root/'bookings',operation_id=cfg.get('operation_id')))
            (yield flow.blocking(cache_save,cache,c.session.cookies,events,'bookit_sso'))
        except app.ProtocolError as e:
            allowed={'sso_not_reused','consent_declined','auth_page','http_error','saml_form','redirect_limit','post_redirect','unknown_host','final_forbidden','post_forbidden','server_retry_after'}
            events.append({'test':'bookit_stop','code':e.code if e.code in allowed else 'other','http_status':e.status,'retry_after_present':e.retry_after})
            if e.code=='sso_not_reused':(yield flow.blocking(cache.reset))
        except AuthError as exc:
            (yield flow.blocking(cache.reset));events.append({'test':'auth_stop','result':'not_confirmed','retryable':exc.retryable,'http_status':exc.status,'retry_after_present':exc.retry_after})
        except engine.Stop as exc:events.append(engine.stop_event(exc))
        except requests.RequestException as exc:events.append({'test':'network','result':'timeout' if isinstance(exc,requests.Timeout) else 'error','retryable':isinstance(exc,(requests.Timeout,requests.ConnectionError)) and not isinstance(exc,requests.exceptions.SSLError)})
    finally:(yield flow.call(c.session.close))

class PersistentEvents(list):
    """Keep diagnostics in RAM until the operation ends; booking guards are separate."""
    def __init__(self,root,now,live,retention):
        super().__init__()
        self.root=root;self.retention=retention;self.now=now;self.live=live;self.started=clock.monotonic()
        self.path=root/'reports'/(now.strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(4)+'.json')
        self.deferred=[];self.finished_ms=None;self.processing_ms=0
        self.audit_key=http_audit.installation_key(root)
    def document(self,complete):
        return {'version':VERSION,'mode':getattr(self,'report_mode','schedule' if self.live else 'diagnostic'),'time':self.now.isoformat(),'complete':complete,'duration_ms':self.finished_ms if self.finished_ms is not None else round((clock.monotonic()-self.started)*1000),'checkpoint_ms':0,'checkpoint_count':0,'diagnostics_mode':'buffered_after_run','diagnostic_processing_ms':self.processing_ms,'events':list(self)}
    def write(self,complete):
        data=json.dumps(self.document(complete),ensure_ascii=False,indent=2).encode()
        atomic(self.path,data);atomic(self.root/'last-report.json',data)
    def append(self,event):
        super().append({**event,'elapsed_ms':round((clock.monotonic()-self.started)*1000),'at':datetime.now(TZ).isoformat(timespec='milliseconds')})
    def defer_api_exchange(self,build,kind='api_exchange'):
        index=len(self)
        self.append({'kind':kind,'pending':True})
        self.deferred.append((index,build))
    def finish(self):
        started=clock.monotonic()
        self.finished_ms=round((started-self.started)*1000)
        audit_budget=1700*1024
        final_audit_budget=300*1024
        for index,build in self.deferred:
            timestamp={k:self[index][k] for k in ('elapsed_ms','at')}
            kind=self[index]['kind']
            try:item=build() or {'kind':kind,'capture_limit':'metadata_unavailable'}
            except Exception:item={'kind':kind,'capture_limit':'metadata_unavailable'}
            if kind=='http_exchange':
                size=len(json.dumps(item,ensure_ascii=False,indent=2).encode())
                is_final=item.get('url',{}).get('path')=='/ajax/equipment/checkout'
                if size>(final_audit_budget if is_final else audit_budget):
                    item={k:v for k,v in item.items() if k in ('kind','method','url','status','response_bytes')}
                    item['capture_limit']='report_budget'
                elif is_final:final_audit_budget-=size
                else:audit_budget-=size
            self[index]={**item,**timestamp}
        self.deferred.clear()
        self.processing_ms=round((clock.monotonic()-started)*1000)
        self.write(True)
        try:report_web.record_incident(self.root,self.path.name,self.document(True))
        except (OSError,ValueError,TypeError,KeyError,AttributeError):print('Résumé des incidents indisponible',flush=True)
        valid=(p for p in self.path.parent.glob('*.json') if report_web.valid_report_name(p.name))
        for p in sorted(valid,reverse=True)[self.retention:]:
            p.unlink(missing_ok=True)
            try:report_web.prune_incident(self.root,p.name)
            except (OSError,ValueError):pass
        # Keep the add-on log compact; detailed reports live in the exported archive.
        print(json.dumps({k:v for k,v in self.document(True).items() if k!='events'},ensure_ascii=False),flush=True)

def cycle_outcome(events,root,day,expected_seats=None):
    if any(e.get('test')=='booking_result' and e.get('result')=='confirmed' for e in events):return 'confirmed'
    if any(e.get('test')=='booking_result' and e.get('result')=='refused' for e in events):return 'refused'
    if any(e.get('test')=='booking_confirmation' and e.get('result')=='sending_once' for e in events):return 'submission_unknown'
    terminal=next((e for e in reversed(events) if e.get('test') in ('bookit_stop','auth_stop','network','local_error','booking_confirmation','booking')), {})
    if terminal.get('test')=='local_error':
        # A cleanup exception must not turn a known refusal into a retryable result.
        terminal=next((e for e in reversed(events) if e.get('test') in ('bookit_stop','auth_stop','network')),terminal)
    kind=terminal.get('test');code=terminal.get('code');result=terminal.get('result')
    if kind=='auth_stop':return 'temporary_error' if terminal.get('retryable') else 'auth_required'
    if kind=='network':return 'temporary_error' if terminal.get('retryable') else 'unsafe_response'
    if kind=='local_error':return 'storage_error' if terminal.get('storage_error') else 'local_error'
    if kind=='booking_confirmation':return 'cancelled' if result=='cancelled' else 'submission_unknown'
    if kind=='bookit_stop':
        if terminal.get('retry_after_present') or terminal.get('http_status')==429:return 'refused'
        if code in ('booking_limit','server_refused'):return 'refused'
        if code=='sso_not_reused':return 'temporary_error'
        if code in RECOVERABLE_CART_CODES or code=='http_error' and terminal.get('http_status') in (408,500,502,503,504):return 'temporary_error'
        return 'unsafe_response'
    if result=='opening_window_missed':return 'opening_window_missed'
    if result in ('manual_start_passed','recovery_deadline_passed'):return 'expired'
    candidates={e['seat_id']:e['result'] for e in events if e.get('test')=='candidate_result'}
    if candidates:
        states=set(candidates.values())
        if states<= {'occupied','outside_hours'}:return ('occupied' if 'occupied' in states else 'outside_hours') if expected_seats is None or set(expected_seats)<=set(candidates) else 'availability_unverified'
        if 'temporary_error' in states:return 'temporary_error'
        if 'hold_unverified' in states:return 'hold_unverified'
        if 'pending' in states:return 'pending'
        if 'availability_unverified' in states:return 'availability_unverified'
        if 'unsafe_response' in states:return 'unsafe_response'
    return 'unavailable'

@flow.protocol
def run_once(cfg,root,now,live=False,opening=None):
    cfg=for_day(target_for(opening or now,cfg),cfg)
    worker_started=datetime.now(TZ).isoformat()
    events=(yield flow.blocking(PersistentEvents,root,now,live,cfg['retention']))
    if cfg.get('booking_backend'):events.append({'test':'booking_backend','backend':cfg['booking_backend']})
    if 'dispatch_diagnostic' in cfg:
        events.append({'test':'worker_dispatch',**cfg['dispatch_diagnostic'],'worker_started_at':worker_started})
    if 'recovery_cycle' in cfg:events.append({'test':'recovery_cycle','cycle':cfg['recovery_cycle'],'previous_reason':cfg.get('recovery_previous_reason')})
    if 'job_id' in cfg:events.append({'test':'scheduled_job','id':cfg['job_id']})
    elif cfg.get('immediate'):events.append({'test':'immediate_booking','real':live,'source':'availability_watch' if cfg.get('watch_booking') else 'manual'})
    elif 'manual_day' in cfg:events.append({'test':'manual_test','real':live})
    day=target_for(opening or now,cfg);start,end=interval_for(day,cfg)
    events.append({'test':'run_started','target_date':day.isoformat(),'opening':opening.isoformat() if opening else None,'seat_id':cfg['ids']['seat_id'],'start':start.strftime('%H:%M') if start else None,'end':end.strftime('%H:%M') if end else None})
    try:(yield flow.call(perform,cfg,root,events,now,live,opening))
    except Exception as exc:events.append({'test':'local_error','result':'stopped','exception_type':type(exc).__name__,'storage_error':isinstance(exc,OSError)})
    finally:
        journal=(yield flow.blocking(recovery.read,Path(cfg['recovery_path']))) if cfg.get('recovery_path') else None
        outcome=cycle_outcome(events,root,day,journal['intent']['seats'] if journal else None) if live else 'unavailable'
        if live and cfg.get('recovery_path'):
            row=(yield flow.blocking(recovery.finish,Path(cfg['recovery_path']),root,outcome,datetime.now(TZ),cart_seats=[e['seat_id'] for e in events if e.get('test')=='selected_slot']))
            if row:
                events.append({'test':'cycle_result','result':outcome,'cycle':row['cycle'],'state':row['state'],'reason':row['reason'],'last_reason':row.get('last_reason'),'next_at':row['due_at'] if row['state']=='waiting' else None})
                outcome=row['reason']
        (yield flow.blocking(events.finish))
    return outcome

async def run_async(cfg,root,now,live=False,opening=None):
    with app.isolated_seat():
        return await run_once._async_flow({**cfg,'booking_backend':'async_http'},root,now,live,opening)

def public_status(cfg,root):
    now=datetime.now(TZ)
    if cfg is None:return {'mode':'invalid','version':VERSION,'now':now.isoformat()}
    def fmt(t):return t.strftime('%H:%M') if t else '—'
    plans=[]
    if cfg['mode']=='schedule':
        for opening in scheduling.upcoming(now,cfg,root):
            day=target_for(opening,cfg);start,end=interval_for(day,cfg)
            plans.append({'opening':opening.isoformat(),'target':day.isoformat(),'start':fmt(start),'end':fmt(end),'seats':list(seats_for(day,cfg)),'kind':'Récurrent'})
        for j in job_plan.upcoming(now,cfg,root):
            plans.append({'opening':j['at'].isoformat(),'target':j['day'].isoformat(),'start':fmt(j['start']),'end':fmt(j['end']),'seats':list(j['seats']),'kind':'Ponctuel'})
        plans.sort(key=lambda p:datetime.fromisoformat(p['opening']).timestamp())
    return {'version':VERSION,'mode':cfg['mode'],'now':now.isoformat(),'seat_id':cfg['ids']['seat_id'],
            'offset':cfg['offset'],'trigger':cfg['trigger'].strftime('%H:%M:%S'),'days':sorted(cfg['days']),
            'profiles':{k:[fmt(t) for t in v] for k,v in cfg['profiles'].items()},'plans':plans,'manual_enabled':bool(cfg['username'] and cfg['password']),
            'auto_checkin':cfg['auto_checkin'],'location_entity':cfg['location_entity'],'location_mode':cfg.get('location_mode','gps'),
            'jobs':[{'at':j['at'].isoformat(),'date':j['day'].isoformat(),'start':fmt(j['start']),'end':fmt(j['end']),'seats':list(j['seats']),'state':job_plan.state(now,root,j)} for j in cfg['jobs']]}

def scheduler_tick(cfg, root, gate, last_check, now=None):
    """One serialized scheduling decision. Never wait for the gate or replay a claim."""
    if cfg['mode']!='schedule' or not gate.acquire(False):return last_check,None
    try:
        now=now or datetime.now(TZ)
        job=job_plan.active(now,cfg,root)
        opening=scheduling.active_opening(now,cfg,root)
        if job is not None:
            if claim(job_plan.guard(root,job)):
                run_once(job_plan.configuration(cfg,job),root,now,True,job['at'])
        elif opening is not None:
            if claim(scheduling.guard(root,opening)):
                run_once(cfg,root,now,True,opening)
        elif cfg['auto_checkin'] and clock.monotonic()-last_check>=30:
            last_check=clock.monotonic()
            result=checkin.run_due(root,cfg,now)
            if result in ('confirmed','not_confirmed','unknown'):
                print('Check-in : '+result,flush=True)
            return last_check,result
    except (OSError,ValueError):
        print('Planification : erreur locale ou de stockage',flush=True)
    finally:gate.release()
    return last_check,None


def main():
    os.umask(0o077)
    DATA.mkdir(parents=True,exist_ok=True)
    root=DATA/'bookit';ensure_directory(root)
    with (root/'process.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print('Une instance est déjà active.',flush=True);return
        serve(root)


def serve(root):
    cfg=None
    try:cfg=options(json.loads((DATA/'options.json').read_text()))
    except (OSError,ValueError,TypeError):
        report_web.start(root,lambda:public_status(None,root))
        events=PersistentEvents(root,datetime.now(TZ),False,100);events.append({'test':'configuration','result':'invalid'});events.finish()
        print('Configuration invalide : vérifier les options, puis redémarrer.',flush=True)
        while True:clock.sleep(30)
    gate=threading.Lock()
    def manual_submit(form):
        now=datetime.now(TZ)
        if not cfg['username'] or not cfg['password']:return 'credentials_required'
        try:request=manual_test.parse(form,now)
        except (ValueError,TypeError,OverflowError):return 'invalid_request'
        if cfg['mode']=='schedule':
            upcoming=scheduling.upcoming(now,cfg,root,limit=1)+[j['at'] for j in job_plan.upcoming(now,cfg,root)]
            if upcoming and min(t.timestamp() for t in upcoming)-now.timestamp()<600:return 'schedule_near'
        if not gate.acquire(False):return 'busy'
        def worker():
            try:run_once(manual_test.configuration(cfg,request),root,datetime.now(TZ),request['live'])
            except OSError:print('Test manuel : erreur de stockage',flush=True)
            finally:gate.release()
        try:threading.Thread(target=worker,daemon=True).start()
        except Exception:gate.release();return 'local_error'
        return 'started'
    location_status='location_not_configured' if cfg['location_mode']=='gps' and not cfg['location_entity'] else 'location_not_checked'
    location_checked_at=None
    def location_test():
        nonlocal location_status,location_checked_at
        location_status,_=ha_location.read_source(cfg,datetime.now(TZ))
        location_checked_at=datetime.now(TZ).isoformat()
        return location_status
    def live_checkin():
        nonlocal location_status,location_checked_at
        if not gate.acquire(False):return 'busy'
        try:
            result=checkin.run_due(root,cfg,datetime.now(TZ))
            if result.startswith('location_'):
                location_status=result;location_checked_at=datetime.now(TZ).isoformat();return result
            return 'checkin_live_'+result
        except (OSError,ValueError):return 'local_error'
        finally:gate.release()
    def save_code(form):
        if not gate.acquire(False):return 'busy'
        try:return booking_history.set_code(root,form)
        finally:gate.release()
    def status():return {**public_status(cfg,root),'busy':gate.locked(),'location_status':location_status,'location_checked_at':location_checked_at}
    report_web.start(root,status,manual_submit,location_test,live_checkin,save_code)
    print('Bookit Auto '+VERSION+' | mode '+cfg['mode']+' | Europe/Brussels',flush=True)
    if cfg['mode']=='diagnostic':
        with gate:run_once(cfg,root,datetime.now(TZ),False)
    if cfg['mode']=='schedule':print('Planification active à '+cfg['trigger'].strftime('%H:%M:%S')+' ; une tentative par jour sélectionné.',flush=True)
    last_check=0
    while True:
        last_check,result=scheduler_tick(cfg,root,gate,last_check)
        if result and result.startswith('location_'):
            location_status=result;location_checked_at=datetime.now(TZ).isoformat()
        clock.sleep(1 if cfg['mode']=='schedule' else 30)

if __name__=='__main__':main()
