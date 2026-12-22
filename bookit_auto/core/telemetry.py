"""Allowlisted HTTP metadata and bounded, redacted public Bookit API exchanges."""
from urllib.parse import urlsplit, urljoin, parse_qs
import json,re
from bs4 import BeautifulSoup
import app

HOSTS=set(app.HOSTS)
EVENTS={'redirect_target','redirect_blocked','redirect_https_upgrade','auth_step','grid_parameters','cart_validated','cart_response','api_exchange'}
CODES={'unknown_host','not_https','userinfo','unexpected_port','invalid_url'}

def origin(value):
    if not isinstance(value,dict):return None
    h=value.get('host',''); h=h if isinstance(h,str) and (h in HOSTS or h.endswith('.uliege.be') and all(x.isascii() and x.replace('-','').isalnum() and len(x)<=63 for x in h.split('.'))) else '<masqué>'
    p=value.get('path',value.get('route','')); p=p if p in app.context().FIXED_PATHS or p=='/simplesaml/<route>' else '<masqué>'
    return {'host':h,'route':p,'scheme':value.get('scheme') if value.get('scheme') in ('http','https') else None}

PUBLIC_DIAGNOSTIC_PATHS={'/spaces/availability/grid','/spaces/availability/booking/add','/ajax/space/times'}
# No raw login/SSO traffic, cookies, authorization headers, hidden tokens or ID values.
_PRIVATE_FIELD=re.compile(r'password|passwd|credential|secret|token|checksum|cookie|authorization|csrf|saml|relaystate|session|patron|username|user[_-]?id|login|first[_-]?name|last[_-]?name|full[_-]?name|display[_-]?name|phone|email|e-mail|api[_-]?key|access[_-]?key|private[_-]?key|booking[_-]?id|authstate|auth_id|returnurl|logouturl|redirect|(?:^|\[)id(?:$|\])|(?:^|\[)code(?:$|\])',re.I)
_EMAIL=re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_LONG_TOKEN=re.compile(r'[A-Za-z0-9_+/=-]{24,}')
_URL=re.compile(r'https?://[^\s<>"\']+',re.I)
_INLINE_PRIVATE=re.compile(r'(?i)\b(password|passwd|credential|secret|token|checksum|cookie|authorization|csrf|samlresponse|samlrequest|relaystate|session[_ -]?id|patronhash|username|email|code)\s*[:=]\s*[^\s,;]+')

def diagnostic_text(value):
    text=value[:8192]
    # JSON sometimes embeds HTML messages; record visible text, not markup or forms.
    if '<' in text and '>' in text:
        soup=BeautifulSoup(text,'html.parser')
        for node in soup.select('script,style,form,input,textarea,select,iframe,object,meta,link,head,[hidden]'):node.decompose()
        text=soup.get_text(' ',strip=True)
    text=_EMAIL.sub('<email masqué>',text)
    text=_URL.sub('<url masquée>',text)
    text=_INLINE_PRIVATE.sub(lambda m:m[1]+'=<masqué>',text)
    text=_LONG_TOKEN.sub('<valeur masquée>',text)
    return text+(' … [texte tronqué]' if len(value)>8192 else '')

def redact_api(value, key='', depth=0, budget=None):
    if budget is None:budget=[16000]
    budget[0]-=1
    if budget[0]<0 or depth>14:return '<structure tronquée>'
    if _PRIVATE_FIELD.search(key):return '<présent, masqué>' if value not in (None,'',[],{}) else '<vide>'
    if isinstance(value,dict):
        result={}
        for i,(k,v) in enumerate(value.items()):
            if budget[0]<0 or i>=10000:result['<champs supplémentaires>']='<tronqué>';break
            # Keep unfamiliar field names, but never arbitrary identifiers used as keys.
            name=k if isinstance(k,str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_ .\[\]-]{0,80}',k) and not _LONG_TOKEN.search(k) else '<champ masqué '+str(i)+'>'
            result[name]=redact_api(v,k if isinstance(k,str) else '',depth+1,budget)
        return result
    if isinstance(value,list):
        result=[]
        for i,v in enumerate(value):
            if budget[0]<0 or i>=10000:result.append('<éléments supplémentaires tronqués>');break
            result.append(redact_api(v,key,depth+1,budget))
        return result
    if isinstance(value,str):return diagnostic_text(value)
    if value is None or type(value) in (bool,int,float):return value
    return '<type non reconnu>'

def api_exchange(d):
    path=d.get('path')
    if path not in PUBLIC_DIAGNOSTIC_PATHS:return None
    item={'kind':'api_exchange','path':path}
    status=d.get('status')
    if type(status) is int and 100<=status<=599:item['status']=status
    # Distinguish invalid JSON from JSON null, and keep the error body (visible, redacted text).
    item['format']='json' if d.get('format')=='json' else 'non_json'
    size=d.get('response_bytes')
    if type(size) is int and size>=0:item['response_bytes']=size
    try:
        item['request']=redact_api(d.get('request'))
        if d.get('capture_limit')=='raw_memory_budget':
            item['capture_limit']='raw_memory_budget';return item
        item['response']=redact_api(d.get('response'))
        if len(json.dumps(item,ensure_ascii=False,indent=2).encode())>512*1024:
            # Large grids are already separately recorded for the requested seat.
            item.pop('response');item['capture_limit']='response_over_512KiB'
    except (ValueError,TypeError,RecursionError,OverflowError):
        item.pop('response',None);item['capture_limit']='metadata_unavailable'
    return item

def filter_event(d):
    kind=d.get('kind')
    if kind not in EVENTS:return None
    if kind=='api_exchange':return api_exchange(d)
    o={'kind':kind}
    for key in ('url','source','target','origin'):
        if key in d:o[key]=origin(d[key])
    for key in ('status','available_count','slot_count','field_count','hidden_count'):
        v=d.get(key)
        if type(v) is int and 0<=v<=10000:o[key]=v
    for key in ('password_form','saml_form','checkout_form','session_id_present','authenticated','ldap_choice','confirmed','success','sso_reused','session_present','auth_state_present','same_host','submit_present','alert_present','credentials_hint','locked_hint','expired_hint','state_hint','mfa_hint'):
        v=d.get(key)
        if type(v) is bool:o[key]=v
    for key,allowed in [('method',{'GET','POST'}),('code',CODES),('step',{'ldap_choice','saml_form','unrecognized_page'} )]:
        v=d.get(key)
        if isinstance(v,str) and v in allowed:o[key]=v
    s=d.get('summary')
    if isinstance(s,dict):
        o['summary']={k:s[k] for k in ('password_form','saml_form','checkout_form','session_id_present') if type(s.get(k)) is bool}
        fs=s.get('forms')
        if isinstance(fs,list):
            o['summary']['forms']=[{'method':f.get('method') if f.get('method') in ('GET','POST') else None,'action':origin(f.get('action')),'fields':[{'name':e['name'] if e.get('name') in app.SAFE_NAMES else '<masqué>','kind':e.get('kind') if e.get('kind') in ('text','password','hidden','submit','checkbox','radio','email','input','button','select','textarea') else '<masqué>'} for e in f.get('fields',[]) if isinstance(e,dict)]} for f in fs if isinstance(f,dict)]
    if kind=='grid_parameters':
        o['source']='validated_defaults'
    if kind=='cart_response':
        if d.get('cart_step') in ('add','update'):o['cart_step']=d['cart_step']
        for k in ('bookings_is_list','error_present','limit_present'):
            if type(d.get(k)) is bool:o[k]=d[k]
        for k in ('booking_count','option_count','option_checksum_count'):
            v=d.get(k)
            if type(v) is int and 0<=v<=10000:o[k]=v
        fields=d.get('booking_fields_present')
        if isinstance(fields,list):
            o['booking_fields_present']=[k for k in ('id','eid','seat_id','gid','lid','start','end','checksum') if k in fields]
        for k in ('start','end'):
            v=app.safe_value(k,d.get(k))
            if isinstance(v,str) and app.DATE_RE.fullmatch(v):o[k]=v
    if kind=='cart_validated':
        for k in ('start','end'):
            v=app.safe_value(k,d.get(k))
            if v not in (None,'','<masqué>'):o[k]=v
        seat=d.get('seat')
        if type(seat) is int and 1<=seat<=999999999:o['seat']=seat
    return o

def trace_response(r):
    # Do not download or parse HTML in the response hook. The protocol parser
    # already validates the actual forms. Timing here measures headers only.
    req=r.request
    url=app.safe_url(r.url)
    ct=r.headers.get('Content-Type','').lower()
    return {'test':'http_step','status':r.status_code,'host':url['host'],
            'route':url['path'],'method':req.method if req.method in ('GET','POST') else 'other',
            'kind':'html' if 'html' in ct else 'json' if 'json' in ct else 'other',
            'redirect':bool(r.headers.get('Location')),'cookie_header_present':bool(r.headers.get('Set-Cookie')),
            'cookie_sent':bool(req.headers.get('Cookie'))}
