"""Bounded opening-window and read-only availability policy; no checkout retries."""

import flow
from datetime import datetime, timedelta
from contextlib import contextmanager
import time
from persistence import exists

PREP_SECONDS = 30
LATE_SECONDS = 60
GRID_RETRY_DELAYS = (1, 2)
GRID_RETRY_WINDOW = 20

def opening_on(day, trigger, tz):
    candidate = datetime.combine(day, trigger, tzinfo=tz).replace(fold=0)
    # Reject nonexistent local times during the DST jump. Choose first fold in autumn.
    if datetime.fromtimestamp(candidate.timestamp(), tz).replace(tzinfo=None) != candidate.replace(tzinfo=None):
        return None
    return candidate

def target(opening, cfg):
    return opening.date() + timedelta(days=cfg['offset'])

def eligible(opening, cfg):
    day=target(opening,cfg)
    return (day.isoweekday() in cfg['days'] or day.isoformat() in cfg.get('date_intervals',{})) and day.isoformat() not in cfg.get('skip_dates',())

def guard(root, opening):
    return root/'attempts'/(opening.date().isoformat()+'.lock')


def blocked(root, opening, cfg):
    if exists(guard(root,opening)):return True
    import configuration,booking_history
    day=target(opening,cfg);start,end=configuration.interval_for(day,cfg)
    return booking_history.satisfies(root,day,start,end,configuration.seats_for(day,cfg))


def active_opening(now, cfg, root=None):
    for delta in (-1, 0, 1):
        opening = opening_on(now.date()+timedelta(days=delta), cfg['trigger'], now.tzinfo)
        if opening is not None and eligible(opening, cfg) and -PREP_SECONDS <= now.timestamp()-opening.timestamp() < LATE_SECONDS:
            if root is None or not blocked(root, opening, cfg):
                return opening
    return None

def upcoming(now, cfg, root, limit=7):
    result=[]
    for delta in range(-1, 367):
        opening=opening_on(now.date()+timedelta(days=delta),cfg['trigger'],now.tzinfo)
        if opening is None or not eligible(opening,cfg) or now.timestamp()-opening.timestamp()>=LATE_SECONDS:
            continue
        if blocked(root, opening, cfg):
            continue
        result.append(opening)
        if len(result)>=limit:break
    return result

@flow.protocol
def wait_open(opening, now, sleep=time.sleep, monotonic=time.monotonic):
    # Never consult the target grid before the configured opening, even on a clock correction.
    deadline=monotonic()+PREP_SECONDS+5
    while True:
        remaining=opening.timestamp()-now().timestamp()
        if remaining<=0:return -remaining<LATE_SECONDS
        if monotonic()>=deadline:return False
        (yield flow.wait(min(remaining,1.0,max(0,deadline-monotonic())),sleep))

def may_retry(rows,start,end):
    """Only a missing/unknown grid can be an opening delay. Explicit occupancy stops."""
    for row in rows:
        if row.get('state') not in ('reserved','pending'):continue
        a=datetime.fromisoformat(row['start']);b=datetime.fromisoformat(row['end'])
        if a<end and start<b:return False
    return True

def retry_allowed(opening, now, delay):
    seconds=now.timestamp()-opening.timestamp()
    return 0<=seconds and seconds+delay<=GRID_RETRY_WINDOW

@contextmanager
def phase(events,name,monotonic=time.monotonic):
    started=monotonic();events.append({'test':'phase','name':name,'state':'started'})
    try:
        yield
    except BaseException:
        events.append({'test':'phase','name':name,'state':'stopped','duration_ms':round((monotonic()-started)*1000)})
        raise
    else:
        events.append({'test':'phase','name':name,'state':'finished','duration_ms':round((monotonic()-started)*1000)})
