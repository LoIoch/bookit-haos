"""Validate Supervisor options without network access or side effects."""
from datetime import time, date
from zoneinfo import ZoneInfo
import re
import job_plan, seat_resolver, ha_location

TZ = ZoneInfo('Europe/Brussels')
DAY_KEYS=('monday','tuesday','wednesday','thursday','friday','saturday','sunday')

def hm(s):
    if not isinstance(s,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',s):
        raise ValueError('invalid_time')
    return time.fromisoformat(s)

def trigger_time(s):
    if not isinstance(s,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?',s):
        raise ValueError('invalid_time')
    return time.fromisoformat(s)

def options(raw, *, library_fixed=False):
    if not isinstance(raw,dict):raise ValueError('invalid_options')
    mode=raw.get('mode','idle')
    if mode not in ('idle','diagnostic','schedule'):raise ValueError('invalid_mode')
    u=raw.get('username','');p=raw.get('password','')
    if not isinstance(u,str) or not isinstance(p,str) or (mode!='idle' and (not u.strip() or not p)):raise ValueError('credentials_required')
    offset=raw.get('booking_days_ahead',4)
    if type(offset) is not int or offset not in (1,2,3,4):raise ValueError('invalid_days_ahead')
    # Compatibility for an old raw configuration; new HAOS switches take priority.
    if any(k in raw for k in DAY_KEYS):
        flags=[raw.get(k,False) for k in DAY_KEYS]
        if any(type(x) is not bool for x in flags):raise ValueError('invalid_weekdays')
        days={i for i,x in enumerate(flags,1) if x}
    else:
        legacy=raw.get('weekdays',[])
        if not isinstance(legacy,list) or any(type(d) is not int or not 1<=d<=7 for d in legacy):raise ValueError('invalid_weekdays')
        days=set(legacy)
    jobs=job_plan.parse(raw.get('scheduled_jobs',[]),TZ)
    overrides=raw.get('date_overrides',{})
    if not isinstance(overrides,dict) or len(overrides)>366:raise ValueError('invalid_overrides')
    date_intervals={}
    for day,interval in overrides.items():
        if not isinstance(day,str) or date.fromisoformat(day).isoformat()!=day or not isinstance(interval,dict) or set(interval)!={'start','end'}:raise ValueError('invalid_overrides')
        start,end=hm(interval['start']),hm(interval['end'])
        if start>=end:raise ValueError('invalid_interval')
        date_intervals[day]=(start,end)
    if mode=='schedule' and not days and not jobs and not date_intervals:raise ValueError('select_days')
    trigger=trigger_time(raw.get('trigger','21:00'))
    def interval(first,last,defaults,required):
        start,end=raw.get(first,defaults[0]),raw.get(last,defaults[1])
        if not start and not end and not required:return (None,None)
        start,end=hm(start),hm(end)
        if start>=end:raise ValueError('invalid_interval')
        return start,end
    profiles={
        'week':interval('start','end',('',''),mode=='schedule' and bool(days & {1,2,3,4,5})),
        'saturday':interval('saturday_start','saturday_end',('09:00','18:00'),mode=='schedule' and 6 in days),
        'sunday':interval('sunday_start','sunday_end',('09:00','18:00'),mode=='schedule' and 7 in days),
    }
    ids={'seat_id':seat_resolver.seat_id(raw.get('seat_url','https://bookit.lib.uliege.be/seat/159820'))}
    consent=raw.get('consent_reviewed',False)
    if type(consent) is not bool:raise ValueError('invalid_consent')
    retention=raw.get('log_retention',100)
    if type(retention) is not int or not 10<=retention<=365:raise ValueError('invalid_log_retention')
    mail_enabled=raw.get('mail_import_enabled',False)
    mail_entry=raw.get('mail_entry_id','')
    if type(mail_enabled) is not bool or not isinstance(mail_entry,str) or (mail_entry and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',mail_entry)):raise ValueError('invalid_mail_configuration')
    auto=raw.get('auto_checkin',False);entity=raw.get('location_entity','')
    location_mode=raw.get('location_mode','gps')
    if location_mode not in ('gps','fixed') or type(auto) is not bool or not isinstance(entity,str):
        raise ValueError('invalid_location_configuration')
    if location_mode=='gps' and ((entity and not ha_location.ENTITY.fullmatch(entity)) or (auto and not entity)):
        raise ValueError('invalid_location_configuration')
    fixed_latitude=ha_location.number(raw.get('fixed_latitude',0.0),-90,90)
    fixed_longitude=ha_location.number(raw.get('fixed_longitude',0.0),-180,180)
    if location_mode=='fixed' and auto and not library_fixed and ha_location.distance(fixed_latitude,fixed_longitude)>ha_location.RADIUS:
        raise ValueError('invalid_location_configuration')
    return dict(mail_import_enabled=mail_enabled,mail_entry_id=mail_entry,auto_checkin=auto,location_entity=entity,location_mode=location_mode,fixed_latitude=fixed_latitude,fixed_longitude=fixed_longitude,mode=mode,username=u,password=p,trigger=trigger,offset=offset,days=days,profiles=profiles,ids=ids,consent=consent,retention=retention,jobs=jobs,date_intervals=date_intervals)

def interval_for(day,cfg):
    return cfg.get('manual_interval') or cfg.get('date_intervals',{}).get(day.isoformat()) or cfg['profiles'][{6:'saturday',7:'sunday'}.get(day.isoweekday(),'week')]


def seats_for(day,cfg):
    """Date-specific order is a recurring default, never a rewrite of an explicit intent."""
    base=cfg.get('candidate_seats',(cfg['ids']['seat_id'],))
    if cfg.get('manual_day') or cfg.get('job_id') or cfg.get('date_seats_applied'):return base
    return cfg.get('date_seats',{}).get(day.isoformat(),base)

def for_day(day,cfg):
    if cfg.get('manual_day') or cfg.get('job_id') or cfg.get('date_seats_applied'):return cfg
    seats=seats_for(day,cfg)
    return {**cfg,'ids':{**cfg['ids'],'seat_id':seats[0]},'candidate_seats':seats,'date_seats_applied':True}
