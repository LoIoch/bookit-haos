"""One-click local diagnostics; never confirms a booking; one explicit LDAP attempt in SSO mode."""
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urljoin, parse_qs
import app
import engine
from bs4 import BeautifulSoup

VERSION='0.3.7'
PROBES=[('unicast_courses',app.UNICAST+'/mes_cours'),('unicast_home',app.UNICAST+'/'),('myuliege_home','https://my.uliege.be/'),('bookit_seat',app.SEAT)]

# Build a new report from constrained metadata rather than copying the original log.
# No query values, form values, arbitrary exception messages, response bodies or headers.
HOSTS=set(app.HOSTS)
EVENTS={'probe_start','probe_result','probe_stop','http_request','http_response','redirect_target','redirect_blocked','redirect_https_upgrade','grid_result','cart_result','cart_stop','diagnostic_start','diagnostic_end','auth_step','grid_parameters','cart_validated','sso_result','sso_stop','checkout_ready','ldap_payload','ldap_outcome'}
CODES={'unknown_host','not_https','userinfo','unexpected_port','invalid_url','http_error','post_redirect','redirect_limit','ldap_form','ldap_choice_host','sso_not_reused','ldap_rejected','saml_form','auth_page','auth_limit','network','unexpected','stop','interrupted','sso_check','empty_password','empty_username'}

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
    for key,allowed in [('method',{'GET','POST'}),('probe',{x[0] for x in PROBES}|{'bookit_grid','bookit_cart','myuliege_login','myuliege_recheck','bookit_direct'}),('code',CODES),('auth_challenge',{'basic','bearer','digest','negotiate','ntlm','other'}),('step',{'ldap_choice','ldap_form_validated','ldap_submit','saml_form','unrecognized_page'} )]:
        v=d.get(key)
        if isinstance(v,str) and v in allowed:o[key]=v
    s=d.get('summary')
    if isinstance(s,dict):
        o['summary']={k:s[k] for k in ('password_form','saml_form','checkout_form','session_id_present') if type(s.get(k)) is bool}
        fs=s.get('forms')
        if isinstance(fs,list):
            o['summary']['forms']=[{'method':f.get('method') if f.get('method') in ('GET','POST') else None,'action':origin(f.get('action')),'fields':[{'name':e['name'] if e.get('name') in app.SAFE_NAMES else '<masqué>','kind':e.get('kind') if e.get('kind') in ('text','password','hidden','submit','checkbox','radio','email','input','button','select','textarea') else '<masqué>'} for e in f.get('fields',[]) if isinstance(e,dict)]} for f in fs if isinstance(f,dict)]
    return o

def error_code(e):
    if isinstance(e,app.ProtocolError):return e.code
    if isinstance(e,engine.Stop):return 'stop'
    if isinstance(e,app.requests.RequestException):return 'network'
    return 'unexpected'

def probe(log,name,url):
    print('Test :',name,flush=True);log.write('probe_start',probe=name)
    c=app.Client(log)
    try:
        r=c.call('GET',url)
        soup=BeautifulSoup(r.text,'html.parser')
        ldap=any(parse_qs(urlsplit(urljoin(r.url,a['href'])).query).get('sourceChoice')==['ulg-ldap'] for a in soup.select('a[href]'))
        log.write('probe_result',probe=name,status=r.status_code,origin=app.origin_info(r.url),password_form=bool(soup.select_one('input[type=password]')),saml_form=bool(soup.select_one('input[name=SAMLResponse]')),ldap_choice=ldap,authenticated=app.unicast_signed_in(r))
    except Exception as e:log.write('probe_stop',probe=name,code=error_code(e))
    finally:c.s.close()

def grid_test(log,cart=False):
    c=app.Client(log)
    try:
        log.write('probe_start',probe='bookit_grid')
        date=dt.date.today()+dt.timedelta(days=1)
        c.call('GET',app.SEAT)
        j=engine.post_json(app,c,'/spaces/availability/grid',engine.grid_params(app,date,log)); slots=engine.available(app,j,date)
        log.write('grid_result',available_count=len(slots),slot_count=len(engine.grid_diagnostics(app,j,date)))
        engine.show_slots(slots)
        if not cart or not slots:return
        start=min(slots);end=slots[start][0]
        print(f'Test panier temporaire : {date} {start:%H:%M}–{end:%H:%M}. Aucun checkout ni mot de passe.')
        if input('Autoriser ce panier temporaire ? [o/N] ').strip().lower()!='o':return
        log.write('probe_start',probe='bookit_cart')
        b=engine.prepare(app,c,date,slots,start,end)
        r=engine.auth_start(app,c,b)
        log.write('cart_result',status=r.status_code,origin=app.origin_info(r.url),**{k:v for k,v in app.form_shape(r.text,r.url).items() if type(v) is bool})
    except Exception as e:log.write('cart_stop' if cart else 'probe_stop',probe='bookit_cart' if cart else 'bookit_grid',code=error_code(e))
    finally:c.s.close()

def authenticated_test(log):
    print('Test SSO myULiège puis Bookit, avec la même session HTTP.')
    print('Un panier temporaire peut être créé. Aucune réservation finale ne sera envoyée.')
    if input('Autoriser ce test et la connexion à ton compte ? [o/N] ').strip().lower()!='o':return
    c=app.Client(log)
    try:
        log.write('probe_start',probe='myuliege_login')
        r=app.auth(c,c.call('GET',app.MYULIEGE+'/'),credentials=app.fresh_password,purpose='myuliege')
        log.write('sso_result',probe='myuliege_login',authenticated=True,origin=app.origin_info(r.url))
        r=c.call('GET',app.MYULIEGE+'/')
        ok=app.myuliege_signed_in(r)
        log.write('sso_result',probe='myuliege_recheck',authenticated=ok,origin=app.origin_info(r.url))
        if not ok:raise app.ProtocolError('sso_check','Session myULiège non confirmée au second accès.')
        date=dt.date.today()+dt.timedelta(days=1)
        c.call('GET',app.SEAT)
        j=engine.post_json(app,c,'/spaces/availability/grid',engine.grid_params(app,date,log));slots=engine.available(app,j,date)
        log.write('grid_result',available_count=len(slots),slot_count=len(engine.grid_diagnostics(app,j,date)))
        engine.show_slots(slots)
        if not slots:return
        start=min(slots);end=slots[start][0]
        print(f'Panier de test : {date} {start:%H:%M}–{end:%H:%M}.')
        log.write('probe_start',probe='bookit_cart')
        b=engine.prepare(app,c,date,slots,start,end)
        r=engine.auth_start(app,c,b)
        # Do not silently submit the password twice. Observe whether SSO was reused.
        r=app.auth(c,r,allow_password=False)
        engine.checkout_data(app,r)
        log.write('checkout_ready',session_present=True,sso_reused=True)
        print('SSO réutilisé : formulaire final atteint. Aucune confirmation envoyée.')
    except Exception as e:
        log.write('sso_stop',code=error_code(e))
        print('Test interrompu :',error_code(e))
    finally:c.s.close()

def direct_test(log):
    print('Test direct Bookit : un seul panier, une seule tentative LDAP, aucune confirmation.')
    if input('Autoriser ce panier temporaire et la connexion ? [o/N] ').strip().lower()!='o':return
    c=app.Client(log)
    try:
        log.write('probe_start',probe='bookit_direct')
        date=dt.date.today()+dt.timedelta(days=1)
        c.call('GET',app.SEAT)
        j=engine.post_json(app,c,'/spaces/availability/grid',engine.grid_params(app,date,log))
        slots=engine.available(app,j,date)
        log.write('grid_result',available_count=len(slots),slot_count=len(engine.grid_diagnostics(app,j,date)))
        engine.show_slots(slots)
        if not slots:
            print('Aucun créneau disponible demain. Aucun panier ni connexion.');return
        start=min(slots);end=slots[start][0]
        print(f'Panier temporaire : {date} {start:%H:%M}–{end:%H:%M}.')
        b=engine.prepare(app,c,date,slots,start,end)
        r=engine.auth_start(app,c,b)
        r=app.auth(c,r,credentials=app.native_credentials,purpose='bookit')
        engine.checkout_data(app,r)
        log.write('checkout_ready',session_present=True)
        print('Formulaire final atteint. Aucune confirmation envoyée.')
    except Exception as e:
        log.write('sso_stop',code=error_code(e));print('Test interrompu :',error_code(e))
    finally:c.s.close()

def make_report(log):
    records=[]
    for line in log.path.read_text(encoding='utf-8').splitlines():
        obj=filter_event(json.loads(line))
        if obj:records.append(obj)
    return json.dumps({'version':VERSION,'mode':'diagnostic local sans confirmation; secrets exclus du rapport','events':records},ensure_ascii=False,indent=2)

def clipboard(report_path):
    # Use PowerShell with a literal path passed by environment, no shell interpolation.
    import os
    if sys.platform!='win32':return False
    try:
        cmd=['powershell.exe','-NoProfile','-NonInteractive','-Command',"Set-Clipboard -Value ([System.IO.File]::ReadAllText($env:BOOKIT_REPORT, [System.Text.Encoding]::UTF8))"]
        p=subprocess.run(cmd,env={**os.environ,'BOOKIT_REPORT':str(report_path.resolve())},capture_output=True,timeout=10)
        return p.returncode==0
    except (OSError,subprocess.TimeoutExpired):return False

def main():
    log=app.Log('auto');log.write('diagnostic_start')
    print('Bookit diagnostic automatique '+VERSION+' — aucune réservation définitive.',flush=True)
    try:
        if '--direct' in sys.argv:direct_test(log)
        elif '--sso' in sys.argv:authenticated_test(log)
        else:
            for name,url in PROBES:probe(log,name,url)
            grid_test(log,cart='--cart' in sys.argv)
    except KeyboardInterrupt:log.write('probe_stop',code='interrupted')
    finally:
        log.write('diagnostic_end')
        report=log.path.with_suffix('.rapport.txt');report.write_text(make_report(log),encoding='utf-8')
        print('Rapport filtré :',report)
        print('Rapport copié. Fais Ctrl+V dans ChatGPT.' if clipboard(report) else 'Copie automatique indisponible : ouvre le rapport TXT et copie son contenu.')
if __name__=='__main__':main()
