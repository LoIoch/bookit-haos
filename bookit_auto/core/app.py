"""Bookit HTTPS protocol and safe structural metadata."""
from __future__ import annotations

import flow
import re
import sys
from contextvars import ContextVar
from contextlib import contextmanager
from urllib.parse import urlsplit, urljoin, parse_qsl, parse_qs, urlunsplit
from bs4 import BeautifulSoup

BASE='https://bookit.lib.uliege.be'
SEAT=BASE+'/seat/159820'
HOSTS={'bookit.lib.uliege.be','eu.libauth.com','idp.uliege.be','my.uliege.be','idp-fed.uliege.be'}
IDP_HOSTS={'idp.uliege.be','idp-fed.uliege.be'}
IDS={'eid':10407,'seat_id':159820,'gid':2839,'lid':878}

FIXED_PATHS={'/','/accueil/','/mellon/login','/mellon/postResponse','/seat/159820','/spaces/availability/grid','/spaces/availability/booking/add','/ajax/space/times','/spaces/auth','/linker','/login/saml','/ajax/equipment/checkout','/ajax/space/session/end','/logout'}
SAFE_NAMES={'eid','seat_id','gid','lid','start','end','date','dateStart','dateEnd','startDate','endDate','start_date','end_date','id','itemId','seatId','item_id','bookings','gridUpdateData','gridData','limitIssues','options','optionSelected','optionChecksums','checksum','className','cost','redirect','success','status','session','sessionId','returnUrl','logoutUrl','method','patron','patronHash','add','update','removeId','data','resources','items','seats','availability','available','slots','title','name','message','error','text','username','password','SAMLResponse','SAMLRequest','RelayState','sourceChoice','auth_id','target','app','token','page','limit','category','space_id','capacity','q','search','type','zone','locations','isAvailable','accessible','equipment','terms','duration','allDay','bookable','timezone','filter','filters','include','exclude','pageIndex','pageSize','resourceId','startTime','endTime','starttime','endtime','time','booked','isBooked','is_available','isOpen','open','close','csrf','csrf_token','authenticity_token','__RequestVerificationToken','state','execution','lt','_eventId','submit','login','authState','AuthState','code','scope','client_id','redirect_uri','response_type','saml','sso','form','fields','result','results','html','content','label','url','value','options','grid','events','event','class','resource','resource_id','location_id','group_id','date_start','date_end','isSeat','is_seat','availability_id','bookings[0]','bookings','start_date','end_date','dateStart','dateEnd','show','showSeats','show_seats','seat','space','zoneId','categoryId','locationId','groupId','page','pageSize','item','items','seats','data','checksum','available','start','end','all','availability','eventType','filterId','seatIds','itemIds','location','group','window','timezone','offset','pageSize'}
DATE_RE=re.compile(r'^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$')
PUBLIC_NUM={'eid','seat_id','gid','lid','itemId','seatId','item_id','resourceId','resource_id','location_id','group_id','space_id','method','capacity','duration','page','limit','optionSelected','cost','pageIndex','pageSize'}
DATE_KEYS={'start','end','date','dateStart','dateEnd','startDate','endDate','start_date','end_date','date_start','date_end','startTime','endTime','starttime','endtime','time','options'}
FLAG_KEYS={'available','isAvailable','is_available','isOpen','open','close','booked','isBooked','bookable','allDay','accessible','isSeat','is_seat','success'}


class SeatContext:
    """One mutable seat selection scoped to a reservation task."""
    BASE=BASE
    checked=staticmethod(lambda url:checked(url))
    def __init__(self):
        self.IDS=dict(IDS);self.SEAT=SEAT;self.FIXED_PATHS=set(FIXED_PATHS)

_active_context=ContextVar('bookit_seat_context',default=None)

def context():return _active_context.get() or sys.modules[__name__]

@contextmanager
def isolated_seat():
    token=_active_context.set(SeatContext())
    try:yield context()
    finally:_active_context.reset(token)

def select_seat(seat_id):
    ctx=context()
    if type(seat_id) is not int or not 1<=seat_id<=999999999:raise ValueError('invalid_seat_url')
    ctx.IDS={'seat_id':seat_id}
    ctx.SEAT=BASE+'/seat/'+str(seat_id)
    ctx.FIXED_PATHS.add('/seat/'+str(seat_id))

def configure_seat(ids):
    ctx=context()
    if set(ids) != {'eid','seat_id','gid','lid'} or any(type(v) is not int or not 1<=v<=999999999 for v in ids.values()):
        raise ValueError('invalid_seat_ids')
    ctx.IDS=dict(ids)
    ctx.SEAT=BASE+'/seat/'+str(ctx.IDS['seat_id'])
    ctx.FIXED_PATHS.add('/seat/'+str(ctx.IDS['seat_id']))

def leaf(k):
    p=re.findall(r'[^\[\]]+',str(k)); return p[-1] if p else ''

def safe_key(k):
    parts=re.findall(r'[^\[\]]+',str(k))
    if parts and all(x in SAFE_NAMES or x.isdigit() and len(x)<=3 for x in parts):return str(k)
    return '<champ non reconnu>'

def safe_url(url):
    p=urlsplit(url); host=p.hostname or ''
    if host not in HOSTS:return {'host':'<externe>','path':'<masqué>','query_keys':[]}
    path=p.path if p.path in context().FIXED_PATHS or (host=='bookit.lib.uliege.be' and re.fullmatch(r'/(?:ajax|spaces|equipment)/(?:availability|booking|grid|add|space|times|equipment|checkout|session|end|auth|seat|seats|items|locations|groups|resources|search|availability-grid)(?:/(?:availability|booking|grid|add|space|times|equipment|checkout|session|end|auth|seat|seats|items|locations|groups|resources|search|availability-grid)){0,4}',p.path)) else ('/simplesaml/<route>' if 'simplesaml' in p.path.lower() else '/<route non reconnue>')
    return {'host':host,'path':path,'query_keys':[safe_key(k) for k,v in parse_qsl(p.query)],'query_fields':data_shape(parse_qsl(p.query,keep_blank_values=True))}

def safe_value(k,v):
    k=leaf(k)
    if k in DATE_KEYS and isinstance(v,str) and DATE_RE.fullmatch(v):return v
    if k in {'seat','zone'} and (str(v).lower() in {'true','false',''} or re.fullmatch(r'\d{1,5}',str(v))):return v
    if k in PUBLIC_NUM and str(v).isdigit() and len(str(v))<=8:return int(v)
    if k in FLAG_KEYS and isinstance(v,(bool,int)) and v in (0,1):return bool(v)
    if k=='className' and isinstance(v,str) and re.fullmatch(r's-lc-[a-z-]{1,60}',v):return v
    if k=='returnUrl' and v=='/seat/'+str(context().IDS['seat_id']):return v
    if k=='logoutUrl' and v=='logout':return v
    if v is None:return None
    if v=='':return ''
    return '<masqué>'

def shape(obj,k='',depth=0):
    if depth>9:return '<limite>'
    if isinstance(obj,dict):
        return {safe_key(a):shape(b,a,depth+1) for a,b in list(obj.items())[:80]}
    if isinstance(obj,list):return {'count':len(obj),'sample':[shape(v,k,depth+1) for v in obj[:4]]}
    return safe_value(k,obj)

def form_shape(text, base=BASE):
    s=BeautifulSoup(text,'html.parser')
    forms=[]
    for f in s.find_all('form')[:12]:
        a=f.get('action',''); forms.append({'method': 'POST' if f.get('method','').lower()=='post' else 'GET','action':safe_url(urljoin(base,a)), 'fields':[{'name':safe_key(e.get('name','')), 'kind':e.get('type') if e.get('type') in ['text','password','hidden','submit','checkbox','radio','email'] else e.name} for e in f.select('input[name],button[name],select[name],textarea[name]')[:40]]})
    return {'forms':forms,'password_form':bool(s.select_one('input[type=password]')),'saml_form':bool(s.select_one('input[name=SAMLResponse]')),'checkout_form':bool(s.select_one('form[action="/ajax/equipment/checkout"]')),'session_id_present':bool(re.search(r'\bsessionId\s*:\s*\d+',text)), 'submitted':bool(s.select_one('.s-lc-eq-success-title'))}

def data_shape(data):
    if isinstance(data,dict):return shape(data)
    return [{'name':safe_key(k),'value':safe_value(k,v)} for k,v in (data or [])]

class ProtocolError(RuntimeError):
    """Fixed, non-sensitive diagnostic code and message."""
    def __init__(self,code,message,*,status=None,retry_after=False):
        super().__init__(message);self.code=code;self.status=status;self.retry_after=retry_after

def origin_info(url):
    # No raw URL, query, path, userinfo or arbitrary hostname in exported logs.
    try:
        p=urlsplit(url); host=p.hostname or ''; port=p.port
        if host in HOSTS: label=host
        elif host.endswith('.uliege.be') and re.fullmatch(r'(?:[a-z0-9-]{1,63}\.){1,4}uliege\.be',host):label=host
        elif host.endswith('.libauth.com'):label='<autre sous-domaine LibAuth>'
        else:label='<externe>'
        return {'host':label,'scheme':p.scheme if p.scheme in ('http','https') else '<autre>',
                'port':port,'userinfo_present':p.username is not None or p.password is not None,
                'known_host':host in HOSTS,'route':safe_url(url)['path']}
    except (ValueError,TypeError):return {'invalid_url':True}

def checked(url):
    try:p=urlsplit(url);port=p.port
    except (ValueError,TypeError):raise ProtocolError('invalid_url','URL de destination invalide.') from None
    if p.scheme!='https':raise ProtocolError('not_https','Destination non HTTPS refusée.')
    if p.hostname not in HOSTS:raise ProtocolError('unknown_host','Hôte de destination non autorisé.')
    if p.username is not None or p.password is not None:raise ProtocolError('userinfo','Identifiants dans une URL refusés.')
    if port not in (443,None):raise ProtocolError('unexpected_port','Port HTTPS inattendu.')
    return url

def redirect_target(url,location,method,status,log):
    try: dest=urljoin(url,location)
    except (ValueError,TypeError):
        log.write('redirect_blocked',code='invalid_url');raise ProtocolError('invalid_url','Redirection invalide.') from None
    log.write('redirect_target',source=origin_info(url),target=origin_info(dest),status=status,method=method)
    # Only a GET (or a redirect converted to GET), exact trusted host, no HTTP request.
    # Browsers may perform this upgrade implicitly via HSTS. Never upgrade a body-bearing POST.
    try:
        p=urlsplit(dest)
        becomes_get=method=='GET' or status==303 or (status in (301,302) and method=='POST')
        if becomes_get and p.scheme=='http' and p.hostname in HOSTS and p.port in (None,80) and p.username is None and p.password is None:
            dest=urlunsplit(('https',p.hostname,p.path,p.query,p.fragment))
            log.write('redirect_https_upgrade',target=origin_info(dest))
    except ValueError:pass
    try:checked(dest)
    except ProtocolError as e:
        log.write('redirect_blocked',code=e.code,target=origin_info(dest))
        raise
    return dest

def fields(form):
    return [(e['name'],e.get('value','')) for e in form.select('input[name]') if not e.has_attr('disabled') and e.get('type','text').lower() not in ('submit','button','checkbox','radio','file')]

@flow.protocol
def auth(c,r,allow_password=False,consent_handler=None):
    # Only the existing university SSO session is accepted here.
    if allow_password:raise ProtocolError('sso_not_reused','Nouvelle saisie LDAP interdite dans Bookit.')
    for _ in range(14):
        soup=BeautifulSoup(r.text,'html.parser');host=urlsplit(r.url).hostname
        if host=='bookit.lib.uliege.be' and soup.select_one('form[action="/ajax/equipment/checkout"]'):return r
        if host in IDP_HOSTS:
            ldap=next((urljoin(r.url,a['href']) for a in soup.select('a[href]') if parse_qs(urlsplit(urljoin(r.url,a['href'])).query).get('sourceChoice')==['ulg-ldap']),None)
            if ldap:
                if urlsplit(ldap).hostname not in IDP_HOSTS:raise ProtocolError('ldap_choice_host','Lien LDAP inattendu.')
                c.log.write('auth_step',step='ldap_choice');r=(yield flow.call(c.call,'GET',ldap));continue
            f=soup.select_one('form:has(input[type=password])')
            if f:raise ProtocolError('sso_not_reused','Bookit demande une nouvelle connexion LDAP.')
        saml=soup.select_one('form:has(input[name=SAMLResponse])')
        if saml and host in IDP_HOSTS:
            target=urljoin(r.url,saml.get('action') or r.url)
            c.log.write('auth_step',step='saml_form',target=origin_info(target));checked(target)
            allowed = {'idp.uliege.be': {'idp-fed.uliege.be','eu.libauth.com'},
                       'idp-fed.uliege.be': {'eu.libauth.com','bookit.lib.uliege.be'}}.get(host,set())
            payload=fields(saml)
            if (urlsplit(target).hostname not in allowed or saml.get('method','get').lower()!='post'
                or ((not any(k=='SAMLResponse' and v for k,v in payload)
                     or any(k.lower() in {'username','password'} for k,v in payload)))):
                raise ProtocolError('saml_form','Relais SAML inattendu')
            r=(yield flow.call(c.call,'POST',target,payload,form_source=r.url));continue
        if consent_handler and host=='idp-fed.uliege.be':
            next_page=(yield flow.call(consent_handler,r))
            if next_page is not None:r=next_page;continue
        c.log.write('auth_step',step='unrecognized_page',origin=origin_info(r.url),summary=form_shape(r.text,r.url))
        raise ProtocolError('auth_page','Étape non reconnue (MFA, consentement ou flux modifié)')
    raise ProtocolError('auth_limit','Trop d’étapes d’authentification')
