"""Explicit, bounded, one-off tests with the same booking guard as scheduling."""
from datetime import datetime, date, time, timedelta
import re
import seat_resolver

def parse(form,now):
    if any(len(v)!=1 for v in form.values()) or set(form)-{'csrf','seat','date','start','end','action','confirm'}:
        raise ValueError('invalid_form')
    get=lambda k:form.get(k,[''])[0]
    seat=seat_resolver.seat_id(get('seat'))
    day=date.fromisoformat(get('date'))
    if not now.date()<=day<=now.date()+timedelta(days=4):raise ValueError('invalid_date')
    if not all(re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',get(k)) for k in ('start','end')):raise ValueError('invalid_time')
    start,end=time.fromisoformat(get('start')),time.fromisoformat(get('end'))
    if start>=end or datetime.combine(day,start,tzinfo=now.tzinfo)<=now:raise ValueError('invalid_interval')
    action=get('action')
    if action not in ('diagnostic','real'):raise ValueError('invalid_action')
    if action=='real' and get('confirm')!='RESERVER':raise ValueError('confirmation_required')
    return dict(seat_id=seat,day=day,start=start,end=end,live=action=='real')

def configuration(cfg,request):
    return {**cfg,'ids':{**cfg['ids'],'seat_id':request['seat_id']},'manual_day':request['day'],
            'manual_interval':(request['start'],request['end'])}
