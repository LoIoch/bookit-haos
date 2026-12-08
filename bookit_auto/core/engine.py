"""HTTP only, one requested seat, no final POST without explicit confirmation."""
import datetime as dt
import re
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup

class Stop(RuntimeError): pass
class LimitStop(Stop): pass
class CartRefused(Stop): pass

def require(ok,message):
    if not ok: raise Stop(message)

def day_fields(a,date):
    return {'lid':a.IDS['lid'],'gid':a.IDS['gid'],'start':date.isoformat(),'end':(date+dt.timedelta(days=1)).isoformat()}

def grid_fields(a,date,seat='1',zone='0'):
    # These values were verified in real reservations in multiple zones and libraries.
    return {**day_fields(a,date),'eid':a.IDS['eid'],'seatId':a.IDS['seat_id'],'seat':seat,'zone':zone,'pageIndex':0,'pageSize':18}

def grid_params(a,date,log):
    log.write('grid_parameters',source='validated_defaults')
    return grid_fields(a,date)

def timestamp(v):
    try: return dt.datetime.fromisoformat(v)
    except (ValueError,TypeError): raise Stop('Horodatage serveur inattendu') from None

def short(v):return timestamp(v).strftime('%Y-%m-%d %H:%M')

def post_json(a,c,path,data):
    r=c.call('POST',a.BASE+path,list(data.items()),ajax=True)
    try: j=r.json()
    except ValueError: raise Stop('Réponse JSON attendue, absente') from None
    require(isinstance(j,dict),'Structure JSON inattendue')
    return j

def slot_state(s):
    # LibCal checkout = already booked, NOT a clickable free slot.
    cls=s.get('className')
    if isinstance(cls,str):
        classes=cls.split()
        if 's-lc-eq-checkout' in classes:return 'reserved'
        if 's-lc-eq-pending' in classes:return 'pending'
        if classes:return 'unknown'
    elif cls is not None:return 'unknown'
    if any(s.get(k) in (True,1,'1','true') for k in ('booked','isBooked')):return 'reserved'
    if any(k in s and s[k] in (False,0,'0','false') for k in ('available','isAvailable','is_available','bookable','isOpen','open')):return 'unknown'
    checksum=s.get('checksum')
    return 'free' if isinstance(checksum,str) and checksum.strip() else 'unknown'

def classify_slots(a,j,date):
    require(isinstance(j.get('slots'),list),'La réponse ne contient pas de grille reconnue')
    entries=[]
    for s in j['slots']:
        if not isinstance(s,dict) or str(s.get('itemId'))!=str(a.IDS['seat_id']):continue
        start=timestamp(s.get('start'));end=timestamp(s.get('end'))
        if start.date()!=date:continue
        require(start.tzinfo is None and end.tzinfo is None and start<end,'Créneau mal formé')
        entries.append((start,end,slot_state(s),s.get('checksum')))
    return entries

def available(a,j,date):
    entries=classify_slots(a,j,date)
    out={}
    for start,end,state,checksum in entries:
        if state!='free':continue
        # Any overlap with a non-free row, or contradictory free row, is unsafe.
        if any(start<y and x<end and (t!='free' or (x,y,c)!=(start,end,checksum)) for x,y,t,c in entries):continue
        out[start]=(end,checksum)
    return out

def grid_diagnostics(a,j,date):
    entries=classify_slots(a,j,date)
    return [{'start':x.isoformat(),'end':y.isoformat(),'state':state,'checksum_present':bool(c)} for x,y,state,c in entries]

def ensure_interval(slots,start,end):
    require(start<end,'Fin antérieure ou égale au début')
    x=start
    while x<end:
        require(x in slots,'Créneau absent ou indisponible : '+x.strftime('%H:%M'))
        y=slots[x][0];require(x<y<=end,'Durée non alignée sur la grille');x=y

def booking_fields(b):
    keys=('id','eid','seat_id','gid','lid','start','end','checksum')
    require(all(k in b and b[k] is not None and b[k]!='' for k in keys),'Panier incomplet')
    return {f'bookings[0][{k}]':short(b[k]) if k in ('start','end') else b[k] for k in keys}

def one_booking(a,j,start,end=None):
    if j.get('limitIssues'):raise LimitStop('Le serveur signale une limite de réservation')
    if j.get('error'):raise CartRefused('Bookit a refusé la demande de panier')
    b=j.get('bookings');require(isinstance(b,list) and len(b)==1 and isinstance(b[0],dict),'Panier inattendu')
    b=b[0]
    require(all(str(b.get(k))==str(v) for k,v in a.IDS.items()),'Le panier concerne une autre place')
    require(timestamp(b.get('start'))==start,'Début modifié par le serveur')
    if end is not None:require(timestamp(b.get('end'))==end,'Fin modifiée par le serveur')
    booking_fields(b);return b

def prepare(a,c,date,slots,start,end):
    ensure_interval(slots,start,end)
    common=day_fields(a,date)
    b=one_booking(a,post_json(a,c,'/spaces/availability/booking/add',{**common,**{f'add[{k}]':v for k,v in a.IDS.items()},'add[start]':short(start.isoformat()),'add[checksum]':slots[start][1]}),start)
    if timestamp(b['end'])!=end:
        opts=b.get('options',[]);checks=b.get('optionChecksums',[])
        require(isinstance(opts,list) and isinstance(checks,list) and len(opts)==len(checks),'Options de durée inconnues')
        matches=[i for i,v in enumerate(opts) if timestamp(v)==end]
        require(len(matches)==1 and checks[matches[0]],'Fin non autorisée par le serveur')
        b=one_booking(a,post_json(a,c,'/spaces/availability/booking/add',{**common,**booking_fields(b),'update[id]':b['id'],'update[checksum]':checks[matches[0]],'update[end]':end.strftime('%Y-%m-%d %H:%M:%S')}),start,end)
    else:one_booking(a,{'bookings':[b]},start,end)
    c.log.write('cart_validated',start=short(b['start']),end=short(b['end']),seat=a.IDS['seat_id'])
    return b

def auth_start(a,c,b):
    j=post_json(a,c,'/ajax/space/times',{'patron':'','patronHash':'','returnUrl':'/seat/'+str(a.IDS['seat_id']),**booking_fields(b),'method':12})
    redirect=j.get('redirect');require(isinstance(redirect,str),'Redirection de connexion absente')
    u=a.checked(urljoin(a.BASE,redirect));p=urlsplit(u)
    require(p.hostname=='bookit.lib.uliege.be' and p.path=='/spaces/auth','Redirection Bookit inattendue')
    return c.call('GET',u)

def checkout_data(a,r):
    require(urlsplit(r.url).hostname=='bookit.lib.uliege.be' and urlsplit(r.url).path=='/spaces/auth','Retour authentifié inattendu')
    soup=BeautifulSoup(r.text,'html.parser');f=soup.select_one('form[action="/ajax/equipment/checkout"]')
    require(f is not None and f.get('method','').lower()=='post','Formulaire final absent')
    require(not f.select('input[name]:not([type=hidden]),select[name],textarea[name]'),'Formulaire final exige une saisie non prévue')
    require(not f.select('input[name][type=hidden]'),'Formulaire final contient des champs nouveaux')
    ids=re.findall(r'\bsessionId\s*:\s*[\"\']?(\d+)[\"\']?\s*[,}]',r.text)
    require(len(set(ids))==1,'Identifiant de session absent ou ambigu')
    path='/seat/'+str(a.IDS['seat_id'])
    require(re.search(r"returnUrl\s*:\s*['\"]"+re.escape(path)+r"['\"]",r.text),'Place de retour non confirmée')
    return [('returnUrl',path),('logoutUrl','logout'),('session',ids[0])]
