"""One fresh login with the actual toolkit. Only structural telemetry is exported."""
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
import sys
import getpass
from bs4 import BeautifulSoup
from myunicast.auth import prepare_login, complete_login, is_signed_in
from myunicast.extract import parse_courses
from myunicast.http import Client, BASE, UnicastError
from diagnostic import report, shape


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


def credentials():
    if sys.platform == 'win32':
        import tkinter as tk
        from tkinter import ttk
        root=tk.Tk(); root.title('MyUniCast - connexion de test')
        root.resizable(False,False)
        panel=ttk.Frame(root,padding=16);panel.grid()
        ttk.Label(panel,text='Une seule tentative sur le serveur officiel ULiège.').grid(row=0,column=0,columnspan=2,sticky='w',pady=(0,8))
        ttk.Label(panel,text='Identifiant').grid(row=1,column=0,sticky='w')
        user=ttk.Entry(panel,width=34);user.grid(row=1,column=1,pady=4)
        ttk.Label(panel,text='Mot de passe').grid(row=2,column=0,sticky='w')
        pw=ttk.Entry(panel,width=34,show='*');pw.grid(row=2,column=1,pady=4)
        result=[]
        def submit():
            if user.get().strip() and pw.get():
                result.extend([user.get().strip(),pw.get()]);pw.delete(0,tk.END);root.destroy()
        ttk.Button(panel,text='Annuler',command=root.destroy).grid(row=3,column=0,pady=8)
        ttk.Button(panel,text='Tester la connexion',command=submit).grid(row=3,column=1,pady=8)
        root.bind('<Return>',lambda _:submit());user.focus_set();root.mainloop()
        return tuple(result) if result else None
    if not sys.stdin.isatty(): return None
    user=input('Identifiant ULiège : ').strip();pw=getpass.getpass('Mot de passe : ')
    return (user,pw) if user and pw else None


def run(events, ask=credentials):
    # Do not read or overwrite the user's existing saved session.
    with TemporaryDirectory() as d:
        c=Client(Path(d)/'session.cookies.txt',load=False)
        def hook(r,*args,**kwargs):
            try: events.append(trace_response(r))
            except Exception: events.append({'test':'trace','result':'metadata_unavailable'})
            return r
        c.session.hooks['response'].append(hook)
        try:
            print('Recherche du formulaire LDAP...',flush=True)
            r,f=prepare_login(c)
            events.append({'test':'prepare_login','ldap_form_reached':f is not None,'signed_in_marker':is_signed_in(r)})
            if f is not None:
                print('Formulaire atteint : ouverture de la fenetre de connexion.',flush=True)
                creds=ask()
                if not creds:
                    events.append({'test':'login','result':'cancelled'});return
                try:
                    complete_login(c,r,f,*creds)
                finally:
                    creds=None
            # Independent read-only verification through actual toolkit parser.
            page=c.get(BASE+'/mes_cours')
            signed=is_signed_in(page)
            count=len(parse_courses(page.text,page.url)) if signed else 0
            events.append({'test':'authenticated_courses','signed_in_marker':signed,'course_count':count,'status':page.status_code,'result':'success' if signed and count else 'not_confirmed'})
        except UnicastError as e:
            msg=str(e)
            result='ldap_not_accepted' if msg.startswith('Connexion non acceptée') else 'saml_or_session_not_established' if msg.startswith(('Session non établie','Le relais SAML')) else 'toolkit_stopped'
            events.append({'test':'login','result':result})
        finally:
            c.session.close()


def main():
    events=[{'test':'login_diagnostic_started'}]
    print('TEST CONNEXION COMPLETE 0.1.3 - une seule soumission LDAP',flush=True)
    try: run(events)
    except KeyboardInterrupt: events.append({'result':'interrupted'})
    except Exception: events.append({'result':'unexpected_local_error'})
    finally: report(events,mode='connexion originale; une seule soumission LDAP; session temporaire; secrets exclus')

if __name__=='__main__':main()
