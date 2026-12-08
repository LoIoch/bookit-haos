"""Bookit Windows lab. No raw HAR, headers, cookies, or password in exported logs."""
from __future__ import annotations
import datetime as dt
import getpass
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, urljoin, parse_qsl, parse_qs, urlunsplit
import requests
from bs4 import BeautifulSoup

BASE='https://bookit.lib.uliege.be'
SEAT=BASE+'/seat/159820'
UNICAST='https://my.unicast.uliege.be'
HOSTS={'bookit.lib.uliege.be','eu.libauth.com','idp.uliege.be','my.unicast.uliege.be','my.uliege.be','idp-fed.uliege.be'}
IDP_HOSTS={'idp.uliege.be','idp-fed.uliege.be'}
MYULIEGE='https://my.uliege.be'
IDS={'eid':10407,'seat_id':159820,'gid':2839,'lid':878}

def configure_seat(ids):
    global SEAT, IDS
    if set(ids) != {'eid','seat_id','gid','lid'} or any(type(v) is not int or not 1<=v<=999999999 for v in ids.values()):
        raise ValueError('invalid_seat_ids')
    IDS=dict(ids)
    SEAT=BASE+'/seat/'+str(IDS['seat_id'])
    FIXED_PATHS.add('/seat/'+str(IDS['seat_id']))

ROOT=Path(__file__).resolve().parent
LOGS=ROOT/'logs'
LOGS.mkdir(exist_ok=True)
FIXED_PATHS={'/','/mes_cours','/seat/159820','/spaces/availability/grid','/spaces/availability/booking/add','/ajax/space/times','/spaces/auth','/linker','/login/saml','/ajax/equipment/checkout','/ajax/space/session/end','/logout'}
SAFE_NAMES={'eid','seat_id','gid','lid','start','end','date','dateStart','dateEnd','startDate','endDate','start_date','end_date','id','itemId','seatId','item_id','bookings','gridUpdateData','gridData','limitIssues','options','optionSelected','optionChecksums','checksum','className','cost','redirect','success','status','session','sessionId','returnUrl','logoutUrl','method','patron','patronHash','add','update','removeId','data','resources','items','seats','availability','available','slots','title','name','message','error','text','username','password','SAMLResponse','SAMLRequest','RelayState','sourceChoice','auth_id','target','app','token','page','limit','category','space_id','capacity','q','search','type','zone','locations','isAvailable','accessible','equipment','terms','duration','allDay','bookable','timezone','filter','filters','include','exclude','pageIndex','pageSize','resourceId','startTime','endTime','starttime','endtime','time','booked','isBooked','is_available','isOpen','open','close','csrf','csrf_token','authenticity_token','__RequestVerificationToken','state','execution','lt','_eventId','submit','login','authState','AuthState','code','scope','client_id','redirect_uri','response_type','saml','sso','form','fields','result','results','html','content','label','url','value','options','grid','events','event','class','resource','resource_id','location_id','group_id','date_start','date_end','isSeat','is_seat','availability_id','bookings[0]','bookings','start_date','end_date','dateStart','dateEnd','show','showSeats','show_seats','seat','space','zoneId','categoryId','locationId','groupId','page','pageSize','item','items','seats','data','checksum','available','start','end','all','availability','eventType','filterId','seatIds','itemIds','location','group','window','timezone','offset','pageSize'}
DATE_RE=re.compile(r'^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$')
PUBLIC_NUM={'eid','seat_id','gid','lid','itemId','seatId','item_id','resourceId','resource_id','location_id','group_id','space_id','method','capacity','duration','page','limit','optionSelected','cost','pageIndex','pageSize'}
DATE_KEYS={'start','end','date','dateStart','dateEnd','startDate','endDate','start_date','end_date','date_start','date_end','startTime','endTime','starttime','endtime','time','options'}
FLAG_KEYS={'available','isAvailable','is_available','isOpen','open','close','booked','isBooked','bookable','allDay','accessible','isSeat','is_seat','success'}

def leaf(k):
    p=re.findall(r'[^\[\]]+',str(k)); return p[-1] if p else ''
def safe_key(k):
    parts=re.findall(r'[^\[\]]+',str(k))
    if parts and all(x in SAFE_NAMES or x.isdigit() and len(x)<=3 for x in parts):return str(k)
    return '<champ non reconnu>'
def safe_url(url):
    p=urlsplit(url); host=p.hostname or ''
    if host not in HOSTS:return {'host':'<externe>','path':'<masqué>','query_keys':[]}
    path=p.path if p.path in FIXED_PATHS or (host=='bookit.lib.uliege.be' and re.fullmatch(r'/(?:ajax|spaces|equipment)/(?:availability|booking|grid|add|space|times|equipment|checkout|session|end|auth|seat|seats|items|locations|groups|resources|search|availability-grid)(?:/(?:availability|booking|grid|add|space|times|equipment|checkout|session|end|auth|seat|seats|items|locations|groups|resources|search|availability-grid)){0,4}',p.path)) else ('/simplesaml/<route>' if 'simplesaml' in p.path.lower() else '/<route non reconnue>')
    return {'host':host,'path':path,'query_keys':[safe_key(k) for k,v in parse_qsl(p.query)],'query_fields':data_shape(parse_qsl(p.query,keep_blank_values=True))}
def safe_value(k,v):
    k=leaf(k)
    if k in DATE_KEYS and isinstance(v,str) and DATE_RE.fullmatch(v):return v
    if k in {'seat','zone'} and (str(v).lower() in {'true','false',''} or re.fullmatch(r'\d{1,5}',str(v))):return v
    if k in PUBLIC_NUM and str(v).isdigit() and len(str(v))<=8:return int(v)
    if k in FLAG_KEYS and isinstance(v,(bool,int)) and v in (0,1):return bool(v)
    if k=='className' and isinstance(v,str) and re.fullmatch(r's-lc-[a-z-]{1,60}',v):return v
    if k=='returnUrl' and v=='/seat/'+str(IDS['seat_id']):return v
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
class Log:
    def __init__(self,mode):
        self.path=LOGS/(dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+mode+'.jsonl')
    def write(self,kind,**data):
        with self.path.open('a',encoding='utf-8') as f:f.write(json.dumps({'at':dt.datetime.now().isoformat(timespec='seconds'),'kind':kind,**data},ensure_ascii=False)+'\n')

class ProtocolError(RuntimeError):
    """Fixed, non-sensitive diagnostic code and message."""
    def __init__(self,code,message):
        super().__init__(message);self.code=code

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
class Client:
    def __init__(self,log):
        self.log=log; self.s=requests.Session(); self.s.trust_env=False; self.s.headers['User-Agent']='BookitLocalLab/0.3.7 (Python requests)'
    def call(self,method,url,data=None,ajax=False,multipart=False,form_source=None):
        for _ in range(15):
            checked(url); headers={'Accept':'application/json, text/javascript, */*; q=0.01','X-Requested-With':'XMLHttpRequest','Origin':BASE,'Referer':SEAT} if ajax else {}
            if form_source and method=='POST':
                source=checked(form_source); p=urlsplit(source)
                headers.update({'Origin':f'{p.scheme}://{p.hostname}','Referer':source if p.hostname==urlsplit(url).hostname else f'{p.scheme}://{p.hostname}/','Accept':'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'})
            self.log.write('http_request',method=method,url=safe_url(url),fields=([{'name':safe_key(k),'value':'<masqué>'} for k,v in (data or [])] if urlsplit(url).hostname!='bookit.lib.uliege.be' else data_shape(data)))
            kw={'files':[(k,(None,str(v))) for k,v in data]} if multipart else {'data':data}
            r=self.s.request(method,url,headers=headers,timeout=(10,30),allow_redirects=False,**kw)
            ct=r.headers.get('Content-Type','').split(';')[0]; summary={}
            if 'json' in ct:
                try:
                    j=r.json();summary=shape(j) if not isinstance(j,str) else form_shape(j)
                except ValueError:summary={'invalid_json':True}
            elif 'html' in ct:summary=form_shape(r.text,r.url)
            challenge=r.headers.get('WWW-Authenticate','').split(None,1)
            scheme=challenge[0].lower() if challenge and challenge[0].lower() in {'basic','bearer','digest','negotiate','ntlm'} else ('other' if challenge else None)
            self.log.write('http_response',method=method,url=safe_url(url),status=r.status_code,summary=summary,auth_challenge=scheme)
            if r.status_code in (301,302,303,307,308) and r.headers.get('Location'):
                dest=redirect_target(url,r.headers['Location'],method,r.status_code,self.log)
                if r.status_code in (307,308) and method=='POST' and (form_source or urlsplit(dest).hostname!=urlsplit(url).hostname or urlsplit(url).path=='/ajax/equipment/checkout'):raise ProtocolError('post_redirect','Redirection POST inter-hôtes refusée')
                if r.status_code==303 or r.status_code in (301,302) and method=='POST':method='GET';data=None;multipart=False;form_source=None
                url=dest;ajax=False;continue
            if r.status_code>=400:raise ProtocolError('http_error','Réponse HTTP '+str(r.status_code))
            return r
        raise ProtocolError('redirect_limit','Trop de redirections')

def save_grid_template(method,url,pairs):
    # Only public values are retained. Unknown or secret parameters make the template unusable.
    if urlsplit(url).hostname!='bookit.lib.uliege.be' or urlsplit(url).path!='/spaces/availability/grid':return
    query=parse_qsl(urlsplit(url).query,keep_blank_values=True)
    if any(safe_key(k)!=k or safe_value(k,v)=='<masqué>' for k,v in query+pairs):return
    if method not in ('GET','POST'):return
    (ROOT/'grid_template.json').write_text(json.dumps({'method':method,'query':query,'fields':pairs},indent=2),encoding='utf-8')

def capture():
    from playwright.sync_api import sync_playwright
    log=Log('capture');print('Journal :',log.path.name)
    print('Edge va ouvrir une session neuve. Connecte-toi toi-même. Termine une réservation seulement si tu en as besoin. Ferme la fenêtre ou utilise Ctrl+C pour terminer.')
    with sync_playwright() as p:
        browser=None
        for channel in ('msedge','chrome'):
            try:browser=p.chromium.launch(channel=channel,headless=False);break
            except Exception:continue
        if browser is None:raise RuntimeError('Edge ou Chrome introuvable')
        ctx=browser.new_context()
        def req(r):
            if urlsplit(r.url).hostname not in HOSTS:return
            if r.resource_type not in ('document','xhr','fetch'):return
            ct=r.headers.get('content-type',''); fields=[]
            if 'urlencoded' in ct:fields=data_shape(parse_qsl(r.post_data or '',keep_blank_values=True))
            elif 'json' in ct:
                try:fields=shape(json.loads(r.post_data or '{}'))
                except ValueError:pass
            elif 'multipart' in ct:fields=[{'name':safe_key(x),'value':'<masqué>'} for x in re.findall(r'Content-Disposition: form-data; name="([^"\r\n]+)"',r.post_data or '')]
            log.write('browser_request',method=r.method,url=safe_url(r.url),fields=fields)
            if r.method=='GET' or 'urlencoded' in ct:
                save_grid_template(r.method,r.url,parse_qsl(r.post_data or '',keep_blank_values=True))
        def resp(r):
            if urlsplit(r.url).hostname not in HOSTS or r.request.resource_type not in ('document','xhr','fetch'):return
            info={};ct=r.headers.get('content-type','')
            if 'json' in ct or 'html' in ct:
                try:
                    if 'json' in ct:
                        j=r.json();info=shape(j) if not isinstance(j,str) else form_shape(j)
                    elif r.status==200:info=form_shape(r.text(),r.url)
                except Exception:info={'body_unavailable':True}
            log.write('browser_response',method=r.request.method,url=safe_url(r.url),status=r.status,summary=info)
            if r.status in (301,302,303,307,308) and r.headers.get('location'):
                log.write('browser_redirect',source=origin_info(r.url),target=origin_info(urljoin(r.url,r.headers['location'])),status=r.status)
        ctx.on('request',req);ctx.on('requestfinished',lambda r: resp(r.response()) if r.response() else None)
        page=ctx.new_page()
        try:
            page.goto(SEAT,wait_until='domcontentloaded',timeout=45000)
            while browser.is_connected() and ctx.pages:ctx.pages[0].wait_for_timeout(500)
        except KeyboardInterrupt:pass
        except Exception:log.write('capture_end',reason='window_closed_or_navigation_failed')
        finally:
            if browser.is_connected():browser.close()
    print('Capture terminée. Envoie seulement le JSONL du dossier logs.')

def probe():
    log=Log('http');c=Client(log);print('Journal :',log.path.name)
    r=c.call('GET',SEAT); s=BeautifulSoup(r.text,'html.parser')
    print('HTTP',r.status_code,'| formulaire de connexion :',bool(s.select_one('input[type=password]')))
    print('Indices de calendrier :',any(x in r.text for x in ('availability','grid','159820')))
    log.write('probe_summary',seat_present='159820' in r.text,grid_hint='availability' in r.text)
    print('Aucune réservation envoyée.')

def grid_probe():
    from urllib.parse import urlencode
    path=ROOT/'grid_template.json'
    if not path.exists():raise RuntimeError('Aucun modèle de grille sûr capturé. Lance d’abord la capture complète.')
    t=json.loads(path.read_text(encoding='utf-8')); method=t['method']; query=t['query']; pairs=t['fields']
    if method not in ('GET','POST') or any(safe_key(k)!=k or safe_value(k,v)=='<masqué>' for k,v in query+pairs):raise RuntimeError('Modèle de grille non reconnu')
    log=Log('grid');c=Client(log);c.call('GET',SEAT)
    r=c.call(method,BASE+'/spaces/availability/grid'+('?' + urlencode(query) if query else ''),pairs if method=='POST' else None,ajax=True)
    print('Grille : HTTP',r.status_code,'| Journal :',log.path.name,'| aucune réservation envoyée.')

def fields(form):
    return [(e['name'],e.get('value','')) for e in form.select('input[name]') if not e.has_attr('disabled') and e.get('type','text').lower() not in ('submit','button','checkbox','radio','file')]
def unicast_signed_in(r):
    if urlsplit(r.url).hostname!='my.unicast.uliege.be':return False
    soup=BeautifulSoup(r.text,'html.parser')
    courses=soup.select_one('a[href="/mes_cours"], a[href="https://my.unicast.uliege.be/mes_cours"], app-root[data-api-url]')
    logout=any(urlsplit(urljoin(r.url,a['href'])).hostname in {'idp.uliege.be','my.unicast.uliege.be'} and 'logout' in urlsplit(urljoin(r.url,a['href'])).path.lower() for a in soup.select('a[href]'))
    return bool(courses and logout and not soup.select_one('input[type=password]'))

def myuliege_signed_in(r):
    if urlsplit(r.url).hostname!='my.uliege.be':return False
    soup=BeautifulSoup(r.text,'html.parser')
    return not soup.select_one('input[type=password],input[name=SAMLResponse]') and any(
        urlsplit(urljoin(r.url,a['href'])).hostname in IDP_HOSTS|{'my.uliege.be'}
        and re.search(r'logout|deconnexion|déconnexion|signout',urlsplit(urljoin(r.url,a['href'])).path,re.I)
        for a in soup.select('a[href]'))

def ldap_outcome(soup):
    # Only fixed categories. Never log text, HTML, username or other values.
    nodes=soup.select('[role=alert], .error, .error-message, .alert, .alert-danger, #error, #error-message, .login-error, .errormessage, .invalid-feedback, .message-error')
    text=' '.join(n.get_text(' ',strip=True) for n in nodes).casefold()
    patterns={
        'credentials_hint':r'wronguserpass|invalid credentials|incorrect (?:user|password|credentials)|identifiants? (?:incorrects?|invalides?)|mot de passe (?:incorrect|invalide)|nom d.utilisateur ou mot de passe|authentication failed|échec de l.authentification',
        'locked_hint':r'account.{0,30}lock|compte.{0,30}(?:bloqu|verrouill)|too many attempts|trop de tentatives',
        'expired_hint':r'password.{0,30}expir|mot de passe.{0,30}expir',
        'state_hint':r'csrf|invalid state|state.{0,20}lost|session.{0,30}expir|état.{0,20}invalide',
        'mfa_hint':r'multi.factor|two.factor|double authentification|authentification.{0,20}facteurs|code de vérification',
    }
    return {'alert_present':bool(nodes),'password_form':bool(soup.select_one('input[type=password]')),**{k:bool(re.search(v,text,re.I)) for k,v in patterns.items()}}

def fresh_password():
    print('Diagnostic : saisie neuve, sans lecture ni écriture du coffre Windows.')
    user=input('Identifiant ULiège (comme dans le navigateur) : ').strip()
    if not user:raise ProtocolError('empty_username','Identifiant vide.')
    pwd=getpass.getpass('Mot de passe ULiège (masqué) : ')
    if not pwd:raise ProtocolError('empty_password','Mot de passe vide.')
    return user,pwd

def native_credentials():
    # Native masked text entry avoids potential console paste quirks. No clipboard
    # access in our code; the user can paste normally into the native widget.
    if sys.platform != 'win32':
        return fresh_password()
    try:
        import tkinter as tk
        from tkinter import simpledialog
        root=tk.Tk();root.withdraw()
    except Exception:
        # Do not silently submit any credentials; explicit fallback.
        print('Fenêtre de saisie indisponible. Saisie console.')
        return fresh_password()
    try:
        user=simpledialog.askstring('Bookit – connexion ULiège','Identifiant ULiège (comme dans le navigateur) :',parent=root)
        if not user or not user.strip():raise ProtocolError('empty_username','Identifiant vide ou annulation.')
        pwd=simpledialog.askstring('Bookit – connexion ULiège','Mot de passe ULiège (Ctrl+V possible) :',show='*',parent=root)
        if not pwd:raise ProtocolError('empty_password','Mot de passe vide ou annulation.')
        return user.strip(),pwd
    finally:root.destroy()

def auth(c,r,credentials=None,purpose='bookit',allow_password=True,consent_handler=None):
    # Adaptation de myunicast/auth.py : formulaires réels, hôtes stricts, un seul essai LDAP.
    sent=False
    for _ in range(14):
        soup=BeautifulSoup(r.text,'html.parser');host=urlsplit(r.url).hostname
        if purpose=='bookit' and host=='bookit.lib.uliege.be' and soup.select_one('form[action="/ajax/equipment/checkout"]'):return r
        if purpose=='unicast' and unicast_signed_in(r):return r
        if purpose=='myuliege' and myuliege_signed_in(r):return r
        if host in IDP_HOSTS:
            ldap=next((urljoin(r.url,a['href']) for a in soup.select('a[href]') if parse_qs(urlsplit(urljoin(r.url,a['href'])).query).get('sourceChoice')==['ulg-ldap']),None)
            if ldap and not sent:
                if urlsplit(ldap).hostname not in IDP_HOSTS:raise ProtocolError('ldap_choice_host','Lien LDAP inattendu.')
                c.log.write('auth_step',step='ldap_choice');r=c.call('GET',ldap);continue
            f=soup.select_one('form:has(input[type=password])')
            if f:
                if not allow_password:raise ProtocolError('sso_not_reused','Bookit demande encore une connexion LDAP ; aucun mot de passe envoyé pendant ce test SSO.')
                if sent:
                    c.log.write('ldap_outcome', **ldap_outcome(soup))
                    raise ProtocolError('ldap_rejected','Connexion non confirmée. Aucun nouvel essai automatique.')
                target=checked(urljoin(r.url,f.get('action') or r.url))
                if urlsplit(target).hostname not in IDP_HOSTS or f.get('method','get').lower()!='post' or not {'username','password'}<={k for k,v in fields(f)}:raise ProtocolError('ldap_form','Formulaire LDAP inattendu')
                c.log.write('auth_step',step='ldap_form_validated')
                username,pwd=(credentials or password)()
                d=[(k,v) for k,v in fields(f) if k not in ('username','password')]+[('username',username),('password',pwd)]
                submit=f.select_one('button[name],input[type=submit][name]')
                if submit:d.append((submit['name'],submit.get('value','')))
                sent=True;c.log.write('auth_step',step='ldap_submit');c.log.write('ldap_payload',field_count=len(d),auth_state_present=bool(parse_qs(urlsplit(target).query).get('AuthState')),same_host=urlsplit(target).hostname==host,hidden_count=sum(e.get('type','').lower()=='hidden' for e in f.select('input[name]') if not e.has_attr('disabled')),submit_present=bool(submit));r=c.call('POST',target,d,form_source=r.url);del pwd,d;continue
        saml=soup.select_one('form:has(input[name=SAMLResponse])')
        if saml and host in IDP_HOSTS:
            target=urljoin(r.url,saml.get('action') or r.url)
            c.log.write('auth_step',step='saml_form',target=origin_info(target));checked(target)
            if purpose=='bookit':
                allowed = {'idp.uliege.be': {'idp-fed.uliege.be','eu.libauth.com'},
                           'idp-fed.uliege.be': {'eu.libauth.com','bookit.lib.uliege.be'}}.get(host,set())
            else:
                allowed = {'my.unicast.uliege.be'} if purpose=='unicast' else {'my.uliege.be'}
            payload=fields(saml)
            if (urlsplit(target).hostname not in allowed or saml.get('method','get').lower()!='post'
                or (purpose=='bookit' and (not any(k=='SAMLResponse' and v for k,v in payload)
                     or any(k.lower() in {'username','password'} for k,v in payload)))):
                raise ProtocolError('saml_form','Relais SAML inattendu')
            r=c.call('POST',target,payload,form_source=r.url);continue
        if purpose=='bookit' and consent_handler and host=='idp-fed.uliege.be':
            next_page=consent_handler(r)
            if next_page is not None:r=next_page;continue
        c.log.write('auth_step',step='unrecognized_page',origin=origin_info(r.url),summary=form_shape(r.text,r.url))
        raise ProtocolError('auth_page','Étape non reconnue (MFA, consentement ou flux modifié)')
    raise ProtocolError('auth_limit','Trop d’étapes d’authentification')

def password():
    user=input('Identifiant ULiège : ').strip()
    if not user:raise RuntimeError('Identifiant vide')
    import keyring
    if sys.platform=='win32':
        from keyring.backends.Windows import WinVaultKeyring
        keyring.set_keyring(WinVaultKeyring())
    else:raise RuntimeError('Stockage Windows uniquement')
    pwd=keyring.get_password('BookitLocalLab',user)
    if pwd:print('Mot de passe retrouvé dans le Gestionnaire d’identifiants Windows.')
    if not pwd:
        pwd=getpass.getpass('Mot de passe (masqué) : ')
        if not pwd:raise ProtocolError('empty_password','Mot de passe vide.')
        if input('Conserver dans le Gestionnaire d’identifiants Windows ? [o/N] ').lower()=='o':keyring.set_password('BookitLocalLab',user,pwd)
    return user,pwd

def preauth_test():
    from engine import run
    log=Log('sso');c=Client(log);print('Journal :',log.path.name)
    try:
        log.write('sso_test',step='unicast_start')
        r=c.call('GET',UNICAST+'/mes_cours')
        r=auth(c,r,purpose='unicast')
        log.write('sso_test',step='unicast_authenticated')
        print('Session MyUniCast reconnue. Vérification avec la même session HTTP…')
        r=c.call('GET',UNICAST+'/mes_cours')
        if not unicast_signed_in(r):raise ProtocolError('sso_check','Session MyUniCast non confirmée au second accès.')
        log.write('sso_test',step='unicast_recheck_ok')
        print('Second accès réussi. Aucun cookie exporté ou conservé sur disque.')
        if input('Tester maintenant le panier Bookit sans nouvelle saisie LDAP ni confirmation ? [o/N] ').strip().lower()=='o':
            run('5',sys.modules[__name__],client=c,preauthenticated=True)
    except Exception as e:
        log.write('sso_stop',error_type=type(e).__name__,code=e.code if isinstance(e,ProtocolError) else None)
        raise
    finally:c.s.close()

def menu():
    print('BOOKIT LOCAL LAB 0.3.7 — ROUGE-059\n1. Capture réseau complète (Edge/Chrome)\n2. Test HTTP sans navigateur (lecture seule)\n3. Effacer un mot de passe mémorisé\n4. Disponibilités HTTP (lecture seule)\n5. Tester panier + connexion, sans confirmation\n6. Réserver réellement (confirmation manuelle)\n7. Configurer / vérifier les identifiants localement\n8. Connexion MyUniCast préalable + test SSO Bookit\n0. Quitter')
    while True:
        v=input('\nChoix : ').strip()
        try:
            if v=='1':capture()
            elif v=='2':probe()
            elif v in ('4','5','6'):
                from engine import run
                run(v,sys.modules[__name__])
            elif v=='3':
                import keyring
                from keyring.backends.Windows import WinVaultKeyring
                keyring.set_keyring(WinVaultKeyring());keyring.delete_password('BookitLocalLab',input('Identifiant : ').strip());print('Identifiant mémorisé supprimé.')
            elif v=='7':
                user,pwd=password();del user,pwd;print('Identifiants saisis ou récupérés. Aucune connexion au site effectuée.')
            elif v=='8':preauth_test()
            elif v=='0':break
            else:print('Choix inconnu.')
        except KeyboardInterrupt:print('\nInterrompu.')
        except Exception as e:
            from engine import Stop
            print('Échec :',str(e) if isinstance(e,(Stop,ProtocolError)) else type(e).__name__, 'Consulte le journal (détails sensibles non affichés).')
if __name__=='__main__':menu()
