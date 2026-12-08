"""Fresh anonymous GETs only; logs are exclusively allowlisted structural data."""
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urljoin, urlsplit, parse_qs
import json, os, subprocess, sys
import requests
from bs4 import BeautifulSoup
from myunicast.http import BASE, HTML_ACCEPT, checked_url, Client, UnicastError
from myunicast.auth import prepare_login

VERSION = '0.4.5'
COURSES = BASE + '/mes_cours'
UA = 'MyUniCastToolkit/0.1 (+local Python HTTP client)'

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

def probe(label, accept, url=COURSES):
    rows=[]
    with requests.Session() as s:
        s.headers.update({'User-Agent':UA,'Accept':accept})
        for _ in range(12):
            try:
                checked_url(url)
                r=s.get(url,timeout=(8,15),allow_redirects=False)
                rows.append(shape(r))
                if r.status_code not in (301,302,303,307,308) or not r.headers.get('Location'):break
                url=urljoin(r.url,r.headers['Location'])
            except (UnicastError,requests.RequestException,ValueError):
                rows.append({'error':'network_or_unexpected_destination'});break
    return {'test':label,'steps':rows}

def patched_check():
    with TemporaryDirectory() as d:
        c=Client(Path(d)/'session',load=False)
        try:
            r,f=prepare_login(c)
            return {'test':'patched_original','status':r.status_code,'ldap_form_reached':f is not None,'signed_in_marker':f is None}
        except UnicastError as e:
            # Exception message is fixed by original source, but never export free text.
            import re
            m=re.fullmatch(r'Le serveur a répondu HTTP (\d{3})\.',str(e))
            return {'test':'patched_original','status':int(m[1]) if m else None,'ldap_form_reached':False,'result':'stopped'}
        finally:c.session.close()

def report(events, mode="GET anonymes seulement, aucun secret"):
    out=Path(__file__).parent/'logs';out.mkdir(exist_ok=True)
    run_id=uuid4().hex[:12]
    file=out/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+run_id+'-diagnostic.txt')
    file.write_text(json.dumps({'version':VERSION,'mode':mode,'run_id':run_id,'created_utc':datetime.now(timezone.utc).isoformat(),'events':events},ensure_ascii=False,indent=2),encoding='utf-8')
    print('Rapport du test :',run_id,flush=True)
    if sys.platform=='win32':
        try:
            p=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command','Set-Clipboard -Value ([System.IO.File]::ReadAllText($env:DIAG_REPORT, [System.Text.Encoding]::UTF8))'],env={**os.environ,'DIAG_REPORT':str(file.resolve())},capture_output=True,timeout=10)
            if p.returncode==0:print('Rapport copie. Ctrl+V dans ChatGPT.');return
        except (OSError,subprocess.TimeoutExpired):pass
    print('Copie automatique non confirmee. Ouvre ce fichier :',file)

def main():
    events=[]
    try:
        for label,accept in [('original_wildcard','*/*'),('html_explicit',HTML_ACCEPT),('json_explicit','application/json')]:
            print('Test:',label,flush=True);events.append(probe(label,accept))
        print('Test du code corrige:',flush=True);events.append(patched_check())
    except KeyboardInterrupt:events.append({'result':'interrupted'})
    except Exception:events.append({'result':'unexpected'})
    finally:report(events)
if __name__=='__main__':main()
