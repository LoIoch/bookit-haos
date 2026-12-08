"""Handle only a recognizable official consent form; explicit decision, no exported values."""
from urllib.parse import urlsplit,urljoin,urlunsplit,urlencode
import re
from bs4 import BeautifulSoup

HOST='idp-fed.uliege.be'
REMEMBER_NAMES={'remember','saveconsent','save_consent','save','rememberconsent','remember_consent','rememberchoice','remember_choice'}
KEYS={'StateId','stateId','state','yes','no','remember','consent','submit','accept','deny'}

def remember_box(e,soup):
    if e.name!='input' or e.get('type','').lower()!='checkbox' or e.has_attr('disabled'):return False
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}',e.get('name','')):return False
    if e['name'].lower() in REMEMBER_NAMES:return True
    labels=[]
    if e.get('id'):labels.extend(soup.find_all('label',attrs={'for':e['id']}))
    parent=e.find_parent('label')
    if parent:labels.append(parent)
    text=' '.join([e.get('aria-label',''),e.get('title','')]+[x.get_text(' ',strip=True) for x in labels]).casefold()
    return any(x in text for x in ('remember','se souvenir','souvenir de','mémoriser','memoriser','enregistrer mon choix','conserver mon choix','retenir mon choix','enregistrer ce consentement'))

def official(url):
    try:
        p=urlsplit(url)
        return p.scheme=='https' and p.hostname==HOST and p.port in (None,443) and p.username is None and p.password is None and bool(re.fullmatch(r'/simplesaml/(?:module\.php/)?consent/[A-Za-z0-9_./-]+',p.path)) and '..' not in p.path
    except ValueError:return False

def classify(response):
    if not official(response.url):return None
    soup=BeautifulSoup(response.text,'html.parser')
    candidates=[]
    for f in soup.find_all('form'):
        target=urljoin(response.url,f.get('action') or response.url)
        if not official(target) or f.get('method','get').lower()!='get':continue
        controls=f.select('input[name],button[name],select[name],textarea[name]')
        if any((e.get('name') not in KEYS and not remember_box(e,soup)) or e.name not in ('input','button') or e.get('type','submit' if e.name=='button' else 'text').lower() not in ('hidden','checkbox','submit') for e in controls):continue
        submits=[e for e in controls if e.get('type','submit' if e.name=='button' else 'text').lower()=='submit']
        if len(submits)!=1:continue
        button=submits[0];name=button['name'].lower()
        if name not in ('yes','accept','no','deny'):continue
        hidden=[(e['name'],e.get('value','')) for e in controls if e.get('type','').lower()=='hidden' and not e.has_attr('disabled')]
        if not any(k in ('StateId','stateId','state') and v for k,v in hidden):continue
        boxes=[e for e in controls if remember_box(e,soup)]
        if len(boxes)>1 or (boxes and name in ('no','deny')):continue
        if any(e.get('type','').lower()=='checkbox' and not remember_box(e,soup) for e in controls):continue
        candidates.append((name,target,hidden,button,boxes))
    yes=[x for x in candidates if x[0] in ('yes','accept')];no=[x for x in candidates if x[0] in ('no','deny')]
    if len(yes)!=1 or len(no)!=1:return None
    return soup,yes[0]

def metadata(response):
    soup=BeautifulSoup(response.text,'html.parser')
    path=urlsplit(response.url).path.lower()
    txt=soup.get_text(' ',strip=True).casefold()
    return {'consent_route':official(response.url),'consent_words':any(x in txt for x in ('consentement','consent','attributs','attributes')), 'forms':[{'fields':[{'known_name':e['name'] if e['name'] in KEYS else ('remember_checkbox' if remember_box(e,soup) else 'other'),'kind':e.get('type') if e.get('type') in ('hidden','submit','checkbox','password','text') else 'other'} for e in f.select('input[name],button[name]')]} for f in soup.find_all('form')[:4]]}

def advance(c,response,ask=input):
    found=classify(response)
    if found is None:return None
    soup,(_,target,hidden,button,boxes)=found
    print('\nPage de consentement officielle ULiège (affichage local uniquement) :',flush=True)
    # Never export this content to the diagnostic report or clipboard.
    print(soup.get_text(' ',strip=True)[:12000],flush=True)
    answer=ask('Accepter le partage indique ci-dessus ? [o/N] ').strip().lower()
    if answer!='o':
        import app
        raise app.ProtocolError('consent_declined','Consentement non donne.')
    pairs=hidden+[(button['name'],button.get('value',''))]
    if boxes:
        print('Se souvenir du choix : coche automatiquement.',flush=True)
        pairs.extend((e['name'],e.get('value','on')) for e in boxes)
    p=urlsplit(target);url=urlunsplit((p.scheme,p.netloc,p.path,urlencode(pairs),''))
    return c.call('GET',url)
