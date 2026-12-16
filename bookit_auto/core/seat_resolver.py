"""Conservative seat metadata detection from the official public seat page.
No enumeration of IDs or additional network requests. Validate against the grid/cart.
"""
import re
from urllib.parse import urlsplit
from bs4 import BeautifulSoup

ALIASES={'seat_id':('seat_id','seatId','seat-id'), 'eid':('eid','equipmentId','equipment_id','equipment-id'),
         'gid':('gid','groupId','group_id','group-id'), 'lid':('lid','locationId','location_id','location-id')}

def seat_id(value):
    m=re.fullmatch(r'(?:https://bookit\.lib\.uliege\.be/seat/)?([1-9]\d{0,8})/?',value.strip()) if isinstance(value,str) else None
    if not m:raise ValueError('invalid_seat_url')
    return int(m.group(1))

MAX_SEATS=100

def tokens(value):
    return [v for v in re.split(r'[,;\s]+',value.strip()) if v]

def parse_seats(value,default=()):
    ids=[seat_id(v) for v in tokens(value)] if value.strip() else list(default)
    if not 1<=len(ids)<=MAX_SEATS:raise ValueError('invalid_favorites')
    if len(set(ids))!=len(ids):raise ValueError('duplicate_seats')
    return ids

def number(v):
    return int(v) if isinstance(v,(str,int)) and not isinstance(v,bool) and re.fullmatch(r'[1-9]\d{0,8}',str(v)) else None

def detect(page,requested):
    if not isinstance(getattr(page,'url',None),str):return None,{'page_verified':False}
    try:p=urlsplit(page.url);port=p.port
    except (ValueError,TypeError):return None,{'page_verified':False}
    if p.scheme!='https' or p.hostname!='bookit.lib.uliege.be' or port not in (None,443) or p.username or p.password or p.path.rstrip('/')!='/seat/'+str(requested):
        return None,{'page_verified':False}
    soup=BeautifulSoup(page.text,'html.parser')
    candidates=set();counts={k:set() for k in ALIASES}
    def add(values):
        for k,vals in values.items():counts[k].update(vals)
        if values['seat_id']=={requested} and all(len(values[k])==1 for k in ('eid','gid','lid')):
            candidates.add(tuple(next(iter(values[k])) for k in ('eid','gid','lid')))
    for tag in soup.find_all(True):
        values={k:{number(tag.get('data-'+a.lower())) for a in aliases}-{None} for k,aliases in ALIASES.items()}
        add(values)
    # Only literal numeric fields; do not execute JavaScript. Require all four in
    # one small object, or unique explicit declarations within one script.
    for script in soup.find_all('script',src=False):
        source=script.string or script.get_text()
        if not source or len(source)>500000:continue
        def scan(chunk):
            return {k:{int(v) for a in aliases for v in re.findall(r'(?<![\w$-])[\"\']?'+re.escape(a)+r'[\"\']?\s*[:=]\s*[\"\']?([1-9]\d{0,8})(?![\w.])',chunk)} for k,aliases in ALIASES.items()}
        for obj in re.findall(r'\{[^{}]{0,1800}\}',source):add(scan(obj))
        add(scan(source))
    info={'page_verified':True,'candidate_count':len(candidates),'field_counts':{k:len(v) for k,v in counts.items()}}
    if len(candidates)!=1:return None,info
    eid,gid,lid=next(iter(candidates));return {'seat_id':requested,'eid':eid,'gid':gid,'lid':lid},info
