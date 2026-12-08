"""One verified MyUniCast login, then a Bookit dry run using the SAME session."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
import sys
import requests
import app
import engine
from bookit_legacy_diagnostic import filter_event
from diagnostic import report
from diagnostic_login import credentials, trace_response
from local_credentials import Credentials
import consent_page
from myunicast.auth import prepare_login, complete_login, is_signed_in, fields
from myunicast.http import checked_url
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import session_store
from myunicast.extract import parse_courses
from myunicast.http import Client, BASE, HTML_ACCEPT, UnicastError

PUBLIC_API = {'/spaces/availability/grid', '/spaces/availability/booking/add', '/ajax/space/times'}
SAML_PAIRS = {('idp.uliege.be','idp-fed.uliege.be'), ('idp.uliege.be','eu.libauth.com'), ('idp-fed.uliege.be','eu.libauth.com'), ('idp-fed.uliege.be','bookit.lib.uliege.be')}

class MetadataLog:
    def __init__(self, events): self.events = events
    def write(self, kind, **data):
        item = filter_event({'kind':kind, **data})
        if item: self.events.append(item)

class BookitDryRun:
    def __init__(self, session, events):
        self.s = session
        self.log = MetadataLog(events)

    def call(self, method, url, data=None, ajax=False, multipart=False, form_source=None):
        # The diagnostic cannot invoke the final confirmation, even through redirects.
        for _ in range(15):
            app.checked(url)
            p=urlsplit(url)
            if 'checkout' in p.path.lower() or multipart:
                raise app.ProtocolError('final_forbidden', 'Confirmation interdite dans ce diagnostic')
            if method == 'POST':
                if ajax:
                    if p.hostname != 'bookit.lib.uliege.be' or p.path not in PUBLIC_API:
                        raise app.ProtocolError('post_forbidden','API inconnue')
                else:
                    keys={k for k,v in (data or [])}
                    if (not form_source or (urlsplit(app.checked(form_source)).hostname, p.hostname) not in SAML_PAIRS
                        or not any(k=='SAMLResponse' and v for k,v in (data or []))
                        or {k.lower() for k in keys} & {'username','password'}):
                        raise app.ProtocolError('post_forbidden','Seul le relais SAML est autorisé')
            elif method != 'GET':
                raise app.ProtocolError('method_forbidden','Méthode interdite')
            headers={'Accept': HTML_ACCEPT}
            if ajax:
                headers.update({'Accept':'application/json, text/javascript, */*; q=0.01','X-Requested-With':'XMLHttpRequest','Origin':app.BASE,'Referer':app.SEAT})
            # Keep the successful toolkit's session and navigation headers unchanged.
            r=self.s.request(method,url,data=data,headers=headers,timeout=(15,45),allow_redirects=False)
            if r.status_code in (301,302,303,307,308) and r.headers.get('Location'):
                dest=app.redirect_target(url,r.headers['Location'],method,r.status_code,self.log)
                if method=='POST' and r.status_code in (307,308):
                    raise app.ProtocolError('post_redirect','Redirection POST non rejouée')
                if r.status_code==303 or (method=='POST' and r.status_code in (301,302)):
                    method,data,form_source='GET',None,None
                url=dest;ajax=False;continue
            if r.status_code>=400: raise app.ProtocolError('http_error','Erreur HTTP')
            return r
        raise app.ProtocolError('redirect_limit','Trop de redirections')

def attach_trace(session, events):
    def hook(r,*args,**kwargs):
        try:
            row=trace_response(r)
            host=urlsplit(r.url).hostname
            row['host']=host if host in app.HOSTS else 'other'
            row['http_elapsed_ms']=round(r.elapsed.total_seconds()*1000)
            events.append(row)
        except Exception:
            events.append({'test':'trace','result':'metadata_unavailable'})
        return r
    session.hooks['response'].append(hook)

class MemoryClient(Client):
    def save(self):
        # Original auth code calls save(); avoid plaintext cookie files.
        pass

    def get(self, url, **kwargs):
        response=super().get(url,**kwargs)
        # An existing IdP session can return a SAML form instead of LDAP.
        if url == BASE+'/mes_cours' and urlsplit(response.url).hostname=='idp.uliege.be':
            form=BeautifulSoup(response.text,'html.parser').select_one('form:has(input[name="SAMLResponse"])')
            if form is not None:
                target=checked_url(urljoin(response.url,form.get('action') or response.url))
                pairs=fields(form)
                if (urlsplit(target).hostname!='my.unicast.uliege.be' or form.get('method','get').lower()!='post'
                    or not any(k=='SAMLResponse' and v for k,v in pairs)
                    or any(k.lower() in ('username','password') for k,v in pairs)):
                    raise UnicastError('Relais SAML inattendu.')
                return self.request('POST',target,data=pairs)
        return response

def bookit_test(session, events, today=None):
    c=BookitDryRun(session,events)
    today=today or date.today()
    c.call('GET',app.SEAT)
    for offset in (1,2,3):
        day=today+timedelta(days=offset)
        j=engine.post_json(app,c,'/spaces/availability/grid',engine.grid_params(app,day,c.log))
        slots=engine.available(app,j,day)
        events.append({'test':'bookit_grid','date':day.isoformat(),'available_count':len(slots)})
        if slots: break
    else:
        events.append({'test':'bookit','result':'no_availability'});return
    start=min(slots);end=slots[start][0]
    events.append({'test':'selected_test_slot','date':day.isoformat(),'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M'),'seat_id':159820})
    print(f'Panier temporaire de test : {day} {start:%H:%M}–{end:%H:%M}',flush=True)
    b=engine.prepare(app,c,day,slots,start,end)
    r=engine.auth_start(app,c,b)
    # No second password submission; detect a new LDAP prompt explicitly.
    r=app.auth(c,r,allow_password=False, consent_handler=lambda page: handle_consent(c,page,events))
    engine.checkout_data(app,r)
    events.append({'test':'bookit_checkout_ready','result':'success','sso_reused':True,'confirmation_sent':False})
    print('Formulaire final atteint : SSO réutilisé. Aucune confirmation envoyée.',flush=True)

def handle_consent(c,page,events):
    if urlsplit(page.url).hostname != consent_page.HOST:return None
    events.append({"test":"federated_consent_metadata",**consent_page.metadata(page)})
    found=consent_page.classify(page)
    if found is not None:
        events.append({'test':'consent_remember_control','present':bool(found[1][4])})
    result=consent_page.advance(c,page)
    if result is not None:events.append({"test":"federated_consent","result":"accepted_locally"})
    return result

def run(events, ask=credentials, consent=input, booking=None):
    print('Connexion MyUniCast puis Bookit avec la même session HTTP.',flush=True)
    print('Une tentative LDAP. Aucune confirmation sans action explicite.',flush=True)
    if consent('Autoriser ce test ? [o/N] ').strip().lower()!='o':
        events.append({'test':'consent','result':'cancelled'});return
    with TemporaryDirectory() as d:
        c=MemoryClient(Path(d)/'session.cookies.txt',load=False)
        if isinstance(ask,Credentials):
            try:
                restored=session_store.load(c.session.cookies)
                events.append({'test':'session_cache_load','cookie_count':restored})
            except (OSError,ValueError,TypeError,KeyError):
                c.session.cookies.clear()
                events.append({'test':'session_cache_load','result':'unavailable'})
        attach_trace(c.session,events)
        try:
            r,f=prepare_login(c)
            if f is not None:
                creds=ask()
                if not creds: events.append({'test':'login','result':'cancelled'});return
                try: complete_login(c,r,f,*creds)
                finally: creds=None
            page=c.get(BASE+'/mes_cours')
            signed=is_signed_in(page)
            count=len(parse_courses(page.text,page.url)) if signed else 0
            events.append({'test':'authenticated_courses','signed_in_marker':signed,'course_count':count,'status':page.status_code,'result':'success' if signed and count else 'not_confirmed'})
            if not (signed and count):return
            if isinstance(ask,Credentials):
                try: stored=ask.verified()
                except OSError: stored=False
                events.append({"test":"credential_storage","saved":stored})
            print(f'MyUniCast authentifié ({count} cours). Test Bookit...',flush=True)
            (booking or bookit_test)(c.session,events)
            if isinstance(ask,Credentials) and any(e.get('test')=='bookit_checkout_ready' and e.get('result')=='success' for e in events):
                try:
                    count=session_store.save(c.session.cookies)
                    events.append({'test':'session_cache_save','cookie_count':count})
                except (OSError,ValueError,TypeError):
                    events.append({'test':'session_cache_save','result':'unavailable'})
        except app.ProtocolError as e:
            code=e.code if e.code in {'unknown_host','not_https','userinfo','unexpected_port','invalid_url','http_error','post_redirect','redirect_limit','sso_not_reused','saml_form','auth_page','auth_limit','ldap_choice_host','final_forbidden','post_forbidden','method_forbidden','consent_declined'} else 'other'
            events.append({'test':'bookit_stop','code':code})
            if code=='sso_not_reused' and isinstance(ask,Credentials):
                try:session_store.reset()
                except OSError:pass
                events.append({'test':'session_cache','result':'fresh_login_next_run'})
        except UnicastError as e:
            events.append({'test':'unicast_stop','code':'ldap_not_accepted' if str(e).startswith('Connexion non acceptée') else 'unicast_error'})
            if isinstance(ask,Credentials):
                try:session_store.reset()
                except OSError:pass
        except engine.Stop:
            events.append({'test':'bookit_stop','code':'unexpected_booking_or_checkout_structure'})
        except requests.RequestException:
            events.append({'test':'network','result':'error'})
        finally:c.session.close()

def main():
    events=[{'test':'bookit_sso_started'}]
    store=Credentials()
    try: run(events,ask=store,consent=lambda _: "o")
    except KeyboardInterrupt:events.append({'result':'interrupted'})
    except Exception:events.append({'result':'unexpected_local_error'})
    finally:
        store.clear()
        report(events,mode='MyUniCast original corrigé puis Bookit, session commune; aucun checkout; secrets exclus')

if __name__=='__main__':main()
