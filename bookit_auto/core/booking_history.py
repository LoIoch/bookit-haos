"""Persistent local history. Check-in codes are local, never included in reports."""
from datetime import date
import json, re
from persistence import atomic, sync_directory, ensure_directory

def read(root,since=None,limit=None):
    out=[]
    for p in sorted((root/'bookings').glob('????-??-??.json'),reverse=True):
        if since and p.stem<since:continue
        if limit is not None and len(out)>=limit:break
        try:
            if p.is_symlink() or p.stat().st_size>16384:continue
            row=json.loads(p.read_text(encoding='utf-8'))
            if date.fromisoformat(p.stem).isoformat()!=row.get('date'):continue
            if row.get('state') not in ('confirmed','submitted_or_unknown'):continue
            if type(row.get('seat_id')) is not int:continue
            code=read_code(root,p.stem)
            out.append({**{k:row.get(k) for k in ('date','start','end','seat_id','state','lid')},'checkin_code':code})
        except (OSError,ValueError,TypeError,AttributeError):continue
    return out

def invalid_guards(root, history):
    """Existing date guards that could not be decoded are still safety locks."""
    known={row['date'] for row in history}
    dates=[]
    for path in (root/'bookings').glob('????-??-??.json'):
        try:day=date.fromisoformat(path.stem).isoformat()
        except ValueError:continue
        if day==path.stem and day not in known:dates.append(day)
    return sorted(dates,reverse=True)


def read_code(root,day):
    try:
        p=root/'checkin_codes'/(day+'.txt')
        if p.is_symlink() or p.stat().st_size>128:return ''
        v=p.read_text(encoding='utf-8').strip()
        return v if re.fullmatch(r'[A-Za-z0-9-]{1,32}',v) else ''
    except (OSError, UnicodeError):return ''

def set_code(root,form):
    if set(form)!={'csrf','date','code'} or any(len(v)!=1 for v in form.values()):raise ValueError('invalid_form')
    day=form['date'][0];code=form['code'][0].strip()
    if date.fromisoformat(day).isoformat()!=day or code and not re.fullmatch(r'[A-Za-z0-9-]{1,32}',code):raise ValueError('invalid_code')
    if not any(r['date']==day and r['state']=='confirmed' for r in read(root)):raise ValueError('not_confirmed')
    folder=root/'checkin_codes';ensure_directory(folder)
    p=folder/(day+'.txt')
    if not code:
        p.unlink(missing_ok=True)
        sync_directory(folder)
        return 'code_saved'
    atomic(p, code.encode('utf-8'))
    return 'code_saved'
