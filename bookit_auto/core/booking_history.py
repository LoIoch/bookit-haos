"""Persistent local history. Check-in codes are local, never included in reports."""
from datetime import date
import json, os, re, secrets

def read(root):
    out=[]
    for p in sorted((root/'bookings').glob('????-??-??.json'),reverse=True):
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

def read_code(root,day):
    try:
        p=root/'checkin_codes'/(day+'.txt')
        if p.is_symlink() or p.stat().st_size>128:return ''
        v=p.read_text(encoding='utf-8').strip()
        return v if re.fullmatch(r'[A-Za-z0-9-]{1,32}',v) else ''
    except OSError:return ''

def set_code(root,form):
    if set(form)!={'csrf','date','code'} or any(len(v)!=1 for v in form.values()):raise ValueError('invalid_form')
    day=form['date'][0];code=form['code'][0].strip()
    if date.fromisoformat(day).isoformat()!=day or code and not re.fullmatch(r'[A-Za-z0-9-]{1,32}',code):raise ValueError('invalid_code')
    if not any(r['date']==day and r['state']=='confirmed' for r in read(root)):raise ValueError('not_confirmed')
    folder=root/'checkin_codes';folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    p=folder/(day+'.txt')
    if not code:p.unlink(missing_ok=True);return 'code_saved'
    tmp=folder/(day+'-'+secrets.token_hex(8)+'.tmp')
    try:
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w',encoding='utf-8') as f:f.write(code);f.flush();os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)
    return 'code_saved'
