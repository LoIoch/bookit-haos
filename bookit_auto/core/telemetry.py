"""Allowlisted HTTP metadata only; no response body or credential values."""
from urllib.parse import urlsplit, urljoin, parse_qs
from bs4 import BeautifulSoup
from myunicast.auth import is_signed_in
import app

HOSTS=set(app.HOSTS)
EVENTS={'redirect_target','redirect_blocked','redirect_https_upgrade','auth_step','grid_parameters','cart_validated'}
CODES={'unknown_host','not_https','userinfo','unexpected_port','invalid_url'}

def origin(value):
    if not isinstance(value,dict):return None
    h=value.get('host',''); h=h if isinstance(h,str) and (h in HOSTS or h.endswith('.uliege.be') and all(x.isascii() and x.replace('-','').isalnum() and len(x)<=63 for x in h.split('.'))) else '<masqué>'
    p=value.get('path',value.get('route','')); p=p if p in app.FIXED_PATHS or p=='/simplesaml/<route>' else '<masqué>'
    return {'host':h,'route':p,'scheme':value.get('scheme') if value.get('scheme') in ('http','https') else None}

def filter_event(d):
    kind=d.get('kind')
    if kind not in EVENTS:return None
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
    if kind=='cart_validated':
        for k in ('start','end'):
            v=app.safe_value(k,d.get(k))
            if v not in (None,'','<masqué>'):o[k]=v
        seat=d.get('seat')
        if type(seat) is int and 1<=seat<=999999999:o['seat']=seat
    return o

def shape(r):
    p = urlsplit(r.url)
    ct = r.headers.get('Content-Type', '').lower()
    body = r.content[:65536]
    result = {'status':r.status_code, 'host':p.hostname if p.hostname in ('my.unicast.uliege.be','idp.uliege.be') else 'other',
              'kind':'html' if 'html' in ct else 'json' if 'json' in ct else 'text' if 'text/plain' in ct else 'other',
              'length':len(r.content), 'redirect':bool(r.headers.get('Location')), 'challenge_present':bool(r.headers.get('WWW-Authenticate')),
              'cookie_header_present':bool(r.headers.get('Set-Cookie'))}
    # Never include arbitrary server headers, values, URL queries, text, or tokens.
    low = body.lower()
    result['body_hints'] = {key: any(x in low for x in needles) for key,needles in {
        'unauthorized':(b'unauthorized',b'non autoris'), 'forbidden':(b'forbidden',b'access denied'),
        'login':(b'login',b'connexion'), 'json_error':(b'"error"',b'"message"'),
        'captcha':(b'captcha',), 'javascript_required':(b'enable javascript',b'javascript is required'),
    }.items()}
    if result['kind']=='html':
        s=BeautifulSoup(body,'html.parser')
        result['password_form']=bool(s.select_one('input[type=password]'))
        result['ldap_choice']=any(parse_qs(urlsplit(urljoin(r.url,a['href'])).query).get('sourceChoice')==['ulg-ldap'] for a in s.select('a[href]'))
    return result

def trace_response(r):
    row = shape(r)
    row['test'] = 'http_step'
    req = r.request
    row['method'] = req.method if req.method in ('GET','POST') else 'other'
    row['html_accept'] = 'text/html' in req.headers.get('Accept','')
    row['cookie_sent'] = bool(req.headers.get('Cookie'))
    row['auth_state_in_url'] = 'AuthState' in parse_qs(urlsplit(req.url).query)
    # Only booleans. Never export request body, raw URLs, cookie names/values or response text.
    if row['method'] == 'POST':
        body = req.body or ''
        if isinstance(body, bytes):
            body = body.decode('ascii', errors='replace')
        keys = parse_qs(body, keep_blank_values=True) if isinstance(body,str) else {}
        row['ldap_fields_present'] = {'username','password'} <= keys.keys()
        row['saml_response_present'] = 'SAMLResponse' in keys
        row['form_encoded'] = 'application/x-www-form-urlencoded' in req.headers.get('Content-Type','')
    if row['kind'] == 'html':
        soup = BeautifulSoup(r.text,'html.parser')
        row['saml_form'] = bool(soup.select_one('form input[name="SAMLResponse"]'))
        row['signed_in_marker'] = is_signed_in(r)
        # Categories only, not text, which could contain account details.
        text = soup.get_text(' ',strip=True).casefold()
        row['hints'] = {k:any(w in text for w in words) for k,words in {
            'invalid_credentials': ('incorrect password','invalid credentials','wrong password','mot de passe incorrect','identifiant incorrect','identifiants incorrects','authentication failed','échec de l’authentification',"échec de l'authentification"),
            'state_error':('invalid state','state expired','session expirée','session expired'),
            'account_locked':('account locked','compte bloqué','too many attempts'),
            'additional_auth':('authentification multifacteur','multi-factor authentication','code de vérification','verification code'),
        }.items()}
    return row
