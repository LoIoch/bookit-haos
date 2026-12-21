"""Explicit one-off personal reservations; no polling or fabricated slots."""
from datetime import datetime, date, time, timedelta
import hashlib, json, re
import seat_resolver, scheduling, booking_history
from persistence import exists

MAX_JOBS=50
MAX_SEATS=seat_resolver.MAX_SEATS

def parse(raw,tz):
    if not isinstance(raw,list) or len(raw)>MAX_JOBS:raise ValueError('invalid_jobs')
    jobs=[];ids=set()
    for row in raw:
        if not isinstance(row,dict) or set(row)!={'at','date','start','end','seats'}:raise ValueError('invalid_job')
        if not all(isinstance(v,str) for v in row.values()):raise ValueError('invalid_job')
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?',row['at']):raise ValueError('invalid_job_time')
        dt=datetime.fromisoformat(row['at']);at=scheduling.opening_on(dt.date(),dt.time(),tz)
        if at is None:raise ValueError('nonexistent_job_time')
        day=date.fromisoformat(row['date'])
        if not all(re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',row[k]) for k in ('start','end')):raise ValueError('invalid_job_interval')
        start,end=time.fromisoformat(row['start']),time.fromisoformat(row['end'])
        if not at.date()<=day<=at.date()+timedelta(days=4) or start>=end or datetime.combine(day,start,tzinfo=tz)<=at:raise ValueError('invalid_job_interval')
        # Never schedule before the usual J+4 opening. The server remains authoritative.
        if (day-at.date()).days==4 and at.time()<time(21):raise ValueError('before_opening')
        seats=tuple(seat_resolver.seat_id(v) for v in seat_resolver.tokens(row['seats']))
        if not 1<=len(seats)<=MAX_SEATS or len(set(seats))!=len(seats):raise ValueError('invalid_job_seats')
        key=hashlib.sha256(json.dumps([at.isoformat(),day.isoformat(),start.isoformat(),end.isoformat(),seats]).encode()).hexdigest()[:24]
        if key in ids:raise ValueError('duplicate_job')
        ids.add(key);jobs.append(dict(id=key,at=at,day=day,start=start,end=end,seats=seats))
    return sorted(jobs,key=lambda j:(j['at'].timestamp(),j['id']))

def guard(root,job):return root/'attempts'/('job-'+job['id']+'.lock')
def blocked(root,job):return exists(guard(root,job)) or booking_history.satisfies(root,job['day'],job['start'],job['end'],job['seats'])
def upcoming(now,cfg,root):
    return [j for j in cfg.get('jobs',[]) if now.timestamp()-j['at'].timestamp()<scheduling.LATE_SECONDS and not blocked(root,j) and j['day'].isoformat() not in cfg.get('skip_dates',())]
def active(now,cfg,root):
    return next((j for j in upcoming(now,cfg,root) if -scheduling.PREP_SECONDS<=now.timestamp()-j['at'].timestamp()<scheduling.LATE_SECONDS),None)
def configuration(cfg,j):
    return {**cfg,'ids':{'seat_id':j['seats'][0]},'manual_day':j['day'],'manual_interval':(j['start'],j['end']),'candidate_seats':j['seats'],'job_id':j['id']}

def state(now,root,job):
    if exists(guard(root,job)):return 'Exécuté — voir rapport'
    if booking_history.satisfies(root,job['day'],job['start'],job['end'],job['seats']):return 'Déjà satisfait'
    if now.timestamp()-job['at'].timestamp()>=scheduling.LATE_SECONDS:return 'Expiré'
    return 'Programmé'
