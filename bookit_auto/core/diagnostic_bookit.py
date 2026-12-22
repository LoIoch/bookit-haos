"""Bookit transport: only the verified API and SAML relay; no final checkout."""

import flow
from urllib.parse import urlsplit, urljoin
import json
from bs4 import BeautifulSoup
import app
import http_audit
import requests
from telemetry import filter_event, trace_response
from university_auth import fields, Client, BASE, HTML_ACCEPT, AuthError, checked_url

PUBLIC_API = {'/spaces/availability/grid', '/spaces/availability/booking/add', '/ajax/space/times'}
SAML_PAIRS = {('idp.uliege.be','idp-fed.uliege.be'), ('idp.uliege.be','eu.libauth.com'), ('idp-fed.uliege.be','eu.libauth.com'), ('idp-fed.uliege.be','bookit.lib.uliege.be')}

class MetadataLog:
    def __init__(self, events):
        self.events=events
        self.api_budget={'/spaces/availability/grid':512*1024,'/spaces/availability/booking/add':1024*1024,'/ajax/space/times':512*1024}
        # Bound retained raw public-API data separately; no SSO or cookies are captured.
        self.raw_budget={'/spaces/availability/grid':2*1024*1024,'/spaces/availability/booking/add':2*1024*1024,'/ajax/space/times':1024*1024}
    def prepare_item(self,kind,data):
        item=filter_event({'kind':kind, **data})
        if item and kind=='api_exchange':
            path=item['path'];size=len(json.dumps(item,ensure_ascii=False,indent=2).encode())
            if size>self.api_budget[path]:
                item={k:item[k] for k in ('kind','path','status','format','response_bytes') if k in item}
                item['capture_limit']='per_run_budget'
            else:self.api_budget[path]-=size
        return item
    def write(self,kind,**data):
        if kind=='api_exchange' and callable(getattr(self.events,'defer_api_exchange',None)):
            path=data.get('path')
            if path not in self.raw_budget:return
            size=data.get('response_bytes')
            if type(size) is not int or size<0:size=64*1024
            if size>self.raw_budget[path]:
                data={k:v for k,v in data.items() if k!='response'}
                data['capture_limit']='raw_memory_budget'
            else:self.raw_budget[path]-=size
            # Only timestamp and retain the already parsed public payload here.
            # Redaction and JSON encoding are deferred until the operation ends.
            self.events.defer_api_exchange(lambda:self.prepare_item(kind,data))
            return
        item=self.prepare_item(kind,data)
        if item:self.events.append(item)

def response_bytes(response):
    body=getattr(response,'content',None)
    return len(body) if isinstance(body,bytes) else None

class BookitDryRun:
    def __init__(self, session, events):
        self.s = session
        self.log = MetadataLog(events)

    @flow.protocol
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
                headers.update({'Accept':'application/json, text/javascript, */*; q=0.01','X-Requested-With':'XMLHttpRequest','Origin':app.BASE,'Referer':app.context().SEAT})
            # Keep the successful toolkit's session and navigation headers unchanged.
            short_call=(ajax and p.path in ('/spaces/availability/grid','/spaces/availability/booking/add')) or (method=='GET' and p.hostname=='bookit.lib.uliege.be' and url==app.context().SEAT)
            timeout=(5,10) if short_call else (15,45)
            r=(yield flow.call(self.s.request,method,url,data=data,headers=headers,timeout=timeout,allow_redirects=False))
            if r.status_code in (301,302,303,307,308) and r.headers.get('Location'):
                dest=app.redirect_target(url,r.headers['Location'],method,r.status_code,self.log)
                if method=='POST' and r.status_code in (307,308):
                    raise app.ProtocolError('post_redirect','Redirection POST non rejouée')
                if r.status_code==303 or (method=='POST' and r.status_code in (301,302)):
                    method,data,form_source='GET',None,None
                url=dest;ajax=False;continue
            if r.status_code>=400:
                if ajax and p.path in PUBLIC_API:
                    try:body=r.json();kind='json'
                    except ValueError:body=r.text[:32768];kind='non_json'
                    self.log.write('api_exchange',path=p.path,request=dict(data or []),response=body,status=r.status_code,format=kind,response_bytes=response_bytes(r))
                raise app.ProtocolError('http_error','Erreur HTTP',status=r.status_code,retry_after=bool(r.headers.get('Retry-After')))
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
    original=session.request
    budget=http_audit.MAX_RUN-http_audit.MAX_BODY
    final_budget=http_audit.MAX_BODY
    @flow.protocol
    def request(method,url,*args,**kwargs):
        nonlocal budget,final_budget
        try:r=(yield flow.call(original,method,url,*args,**kwargs))
        except requests.RequestException as exc:
            try:events.append({'kind':'http_failure','method':method,'url':http_audit.url_evidence(url),'exception_type':type(exc).__name__})
            except Exception:pass
            raise
        # The response is already downloaded. Keep references bounded in RAM;
        # parsing/redaction only occurs after the critical operation.
        try:
            for exchange in [*r.history,r]:
                if callable(getattr(events,'defer_api_exchange',None)):
                    size=len(exchange.content) if not kwargs.get('stream') else None
                    is_final=urlsplit(exchange.url).path=='/ajax/equipment/checkout'
                    include=size is not None and size<=(final_budget if is_final else budget) and size<=http_audit.MAX_BODY
                    if include:
                        if is_final:final_budget-=size
                        else:budget-=size
                        events.defer_api_exchange(lambda r=exchange:http_audit.response_evidence(r,events.audit_key,True),'http_exchange')
                    else:
                        events.append({'kind':'http_exchange','method':exchange.request.method,'url':http_audit.url_evidence(exchange.url),'status':exchange.status_code,'response_bytes':size,'capture_limit':'raw_memory_budget'})
                else:
                    events.append(http_audit.response_evidence(exchange,None,not kwargs.get('stream')))
        except Exception:
            events.append({'kind':'http_exchange','capture_limit':'metadata_unavailable'})
        return r
    session.request=request

class MemoryClient(Client):
    def save(self):
        # Original auth code calls save(); avoid plaintext cookie files.
        pass

    @flow.protocol
    def get(self, url, **kwargs):
        response=(yield flow.call(super().get,url,**kwargs))
        # An existing IdP session can return a SAML form instead of LDAP.
        if url == BASE+'/accueil/' and urlsplit(response.url).hostname=='idp.uliege.be':
            form=BeautifulSoup(response.text,'html.parser').select_one('form:has(input[name="SAMLResponse"])')
            if form is not None:
                target=checked_url(urljoin(response.url,form.get('action') or response.url))
                pairs=fields(form)
                if (urlsplit(target).hostname!='my.uliege.be' or form.get('method','get').lower()!='post'
                    or not any(k=='SAMLResponse' and v for k,v in pairs)
                    or any(k.lower() in ('username','password') for k,v in pairs)):
                    raise AuthError('Relais SAML inattendu.')
                return (yield flow.call(self.request,'POST',target,data=pairs))
        return response


def async_memory_client():
    from async_transport import AsyncSession
    return MemoryClient(session=AsyncSession())
