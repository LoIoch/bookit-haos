"""Bounded deferred HTTPS evidence. Never persist credentials, cookies or usable action links."""
import hashlib
import hmac
import json
import re
from urllib.parse import urlsplit, urljoin, parse_qsl
from bs4 import BeautifulSoup
import app

MAX_BODY = 512 * 1024
MAX_RUN = 4 * 1024 * 1024
PUBLIC = {'/spaces/availability/grid','/spaces/availability/booking/add','/ajax/space/times'}
NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_.\[\]-]{0,80}')
REF = re.compile(r'[A-Za-z0-9_-]{6,128}')
REFERENCE_NAMES={'reservationid','bookingid','reservation_id','booking_id','data-reservation-id','data-booking-id'}


def installation_key(root):
    # The same installation key is shared by isolated account workers.
    for path in (root/'accounts.key', root.parent.parent/'accounts.key') if root.parent.name=='accounts' and re.fullmatch(r'[0-9a-f]{32}',root.name) else (root/'accounts.key',):
        if path.is_file() and not path.is_symlink():
            try:
                raw=path.read_bytes()
                if len(raw)==44:return hashlib.sha256(raw+b'booking-reference-audit-v1').digest()
            except OSError:pass
    return None


def reference_fingerprint(value,key):
    if key and isinstance(value,str) and REF.fullmatch(value):
        return hmac.new(key,value.encode(),hashlib.sha256).hexdigest()[:32]
    return None


def safe_name(name):
    return name if isinstance(name,str) and NAME.fullmatch(name) and len(name)<81 and not re.search(r'[A-Za-z0-9_]{24,}',name) else '<champ masqué>'


def url_evidence(url,key=None):
    try:
        p=urlsplit(url)
        out=app.safe_url(url)
        if p.hostname=='bookit.lib.uliege.be' and p.scheme=='https' and p.port in (None,443) and p.username is None and p.password is None and p.path=='/equipment/cancel':
            vals=[v for k,v in parse_qsl(p.query) if k=='id']
            out['path']='/equipment/cancel'
            if len(vals)==1 and REF.fullmatch(vals[0]):
                out['reservation_reference_present']=True
                fp=reference_fingerprint(vals[0],key)
                if fp:out['reservation_reference_fingerprint']=fp
        return {k:v for k,v in out.items() if k!='query_fields'}
    except (ValueError,TypeError):return {'invalid_url':True}


def headers(headers,base,key):
    result={}
    for name,value in headers.items():
        name=name.lower()
        info={'length':len(str(value))}
        if name=='content-type':info['media_type']=str(value).split(';',1)[0].lower() if re.fullmatch(r'[a-zA-Z0-9.+/-]{1,100}',str(value).split(';',1)[0]) else '<masqué>'
        if name in ('content-length','retry-after') and re.fullmatch(r'\d{1,12}',str(value)):info['number']=int(value)
        if name=='location':info['target']=url_evidence(urljoin(base,str(value)),key)
        result[safe_name(name)]=info
    return result


def fields(body,content_type,key=None):
    if not isinstance(body,(str,bytes)):return {'present':body is not None}
    size=len(body)
    if size>MAX_BODY:return {'bytes':size,'capture_limit':'body_over_budget'}
    text=body.decode('utf-8','replace') if isinstance(body,bytes) else body
    out={'bytes':size}
    if 'application/x-www-form-urlencoded' in content_type:
        out['fields']=[{'name':safe_name(k),'length':len(v),**reference_field(k,v,key)} for k,v in parse_qsl(text,keep_blank_values=True)[:1000]]
    elif 'multipart/form-data' in content_type:
        out['fields']=[{'name':safe_name(k)} for k in re.findall(r'(?im)^Content-Disposition: form-data; name="([^"\r\n]+)"',text)[:1000]]
    elif 'json' in content_type:
        try:out['structure']=json_shape(json.loads(text),key=key)
        except (ValueError,TypeError):out['format']='invalid_json'
    return out


def reference_field(name,value,key):
    if isinstance(name,str) and name.casefold() in REFERENCE_NAMES:
        fp=reference_fingerprint(str(value),key)
        if fp:return {'reference_fingerprint':fp}
    return {}


def json_shape(value,depth=0,budget=None,key=None):
    if budget is None:budget=[3000]
    budget[0]-=1
    if budget[0]<0 or depth>12:return {'truncated':True}
    if isinstance(value,dict):
        return {'type':'object','fields':[{'name':safe_name(k),'value':json_shape(v,depth+1,budget,key),**reference_field(k,v,key)} for k,v in list(value.items())[:min(500,max(0,budget[0]))]],'count':len(value)}
    if isinstance(value,list):
        return {'type':'array','count':len(value),'items':[json_shape(v,depth+1,budget,key) for v in value[:min(100,max(0,budget[0]))]]}
    if isinstance(value,str):return {'type':'string','length':len(value)}
    return {'type':type(value).__name__}


def html_shape(html,url,key):
    soup=BeautifulSoup(html,'html.parser')
    # Preserve structural evidence without retaining arbitrary personal text,
    # scripts, form values or even unknown short bearer tokens.
    tags=soup.find_all(True)
    nodes=[];links=[]
    for node in tags[:1500]:
        item={'tag':safe_name(node.name),'attributes':[safe_name(n) for n in node.attrs]}
        if node.name in ('input','button','select','textarea') and node.get('name'):
            item['field']=safe_name(node['name'])
            item.update(reference_field(node['name'],node.get('value',''),key))
        references=[{'name':safe_name(name),**reference_field(name,value,key)} for name,value in node.attrs.items() if isinstance(value,str) and reference_field(name,value,key)]
        if references:item['references']=references
        classes=[v for v in node.get('class',[]) if isinstance(v,str) and re.fullmatch(r's-lc-[a-zA-Z0-9-]{1,60}',v)]
        if classes:item['classes']=classes[:10]
        for attr in ('href','action'):
            if isinstance(node.get(attr),str):
                target=url_evidence(urljoin(url,node[attr]),key)
                # Only routes, never actual URL query values.
                if len(links)<200:links.append({'tag':item['tag'],'attribute':attr,'target':target})
        nodes.append(item)
    return {'nodes':nodes,'node_count':len(tags),'truncated':len(tags)>1500,'links':links,
            'confirmation_marker':bool(soup.select_one('.s-lc-eq-success-title'))}


def response_evidence(r,key,include_body):
    req=r.request;url=r.url;path=urlsplit(url).path
    body=r.content if include_body else None
    content_type=r.headers.get('Content-Type','').lower()
    result={'kind':'http_exchange','method':req.method,'url':url_evidence(url,key),'status':r.status_code,
            'request_headers':headers(req.headers,url,key),'response_headers':headers(r.headers,url,key),
            'request':fields(req.body,req.headers.get('Content-Type','').lower(),key),
            'response_bytes':len(body) if isinstance(body,bytes) else None}
    if not include_body:result['capture_limit']='raw_memory_budget';return result
    if path in PUBLIC:result['body_details']='api_exchange';return result
    if not isinstance(body,bytes):result['capture_limit']='body_unavailable';return result
    if len(body)>MAX_BODY:result['capture_limit']='body_over_budget';return result
    text=r.text
    if 'json' in content_type or path=='/ajax/equipment/checkout':
        try:data=r.json()
        except ValueError:
            if text.lstrip().startswith('<'):
                result['format']='html';result['html']=html_shape(text,url,key)
            else:result['format']='invalid_json'
            return result
        result['format']='json';result['response_structure']=json_shape(data,key=key)
        if isinstance(data,str) and '<' in data and '>' in data:
            result['html']=html_shape(data,url,key)
        elif isinstance(data,dict):
            for field in ('html','content'):
                if isinstance(data.get(field),str) and '<' in data[field]:
                    result['html']=html_shape(data[field],url,key);break
    elif 'html' in content_type or text.lstrip().startswith('<'):
        result['format']='html';result['html']=html_shape(text,url,key)
    else:result['format']='other'
    # Prevent giant exported reports while preserving explicit capture limits.
    if len(json.dumps(result,ensure_ascii=False).encode())>300*1024:
        result.pop('html',None);result.pop('response_structure',None);result['capture_limit']='structure_over_budget'
    return result
