"""Calendar projection and date-level scheduling exceptions, no client-side scripts."""
import calendar
from datetime import date, datetime, timedelta
import configuration, scheduling, job_plan
from persistence import exists

def opening_for(day,cfg):
    return scheduling.opening_on(day-timedelta(days=cfg['offset']),cfg['trigger'],configuration.TZ)

def editable(day,cfg,root,now):
    if cfg is None or day<now.date():return False
    opening=opening_for(day,cfg)
    return opening is not None and opening.timestamp()-now.timestamp()>scheduling.PREP_SECONDS and not scheduling.blocked(root,opening,cfg)

def editable_job(job,root,now):
    return job['at'].timestamp()-now.timestamp()>scheduling.PREP_SECONDS and not job_plan.blocked(root,job)

def month_cells(day):
    return calendar.Calendar(firstweekday=0).monthdatescalendar(day.year,day.month)

def interval(day,cfg):
    if cfg is None:return None
    if day.isoformat() in cfg.get('date_intervals',{}) or day.isoweekday() in cfg['days']:
        return configuration.interval_for(day,cfg)
    return None

def selected_date(value,today):
    try:d=date.fromisoformat(value)
    except (ValueError,TypeError):return today
    return d if abs((d-today).days)<=366 else today


def seats_editable(day,cfg,now):
    if cfg is None or not 0<=(day-now.date()).days<=366:return False
    opening=opening_for(day,cfg)
    # Do not change the intent during the scheduled dispatch/recovery window.
    if cfg['mode']=='schedule' and opening and scheduling.eligible(opening,cfg):
        import recovery
        if -scheduling.PREP_SECONDS<=now.timestamp()-opening.timestamp()<recovery.WINDOW:return False
    return True
