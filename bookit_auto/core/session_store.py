"""Local, DPAPI-protected session cache; never export cookie values or cart state."""
import json, os, sys, time, tempfile
from pathlib import Path
from http.cookiejar import Cookie
from local_credentials import crypt

HOSTS = {'my.unicast.uliege.be', 'idp.uliege.be', 'idp-fed.uliege.be'}
MAX_AGE = 24 * 3600
FIELDS = ('version','name','value','port','port_specified','domain','domain_specified',
          'domain_initial_dot','path','path_specified','secure','expires','discard','comment','comment_url','rfc2109')

def location():
    return Path(os.environ['LOCALAPPDATA'])/'MyUniCastToolkit'/'bookit-session.dpapi'

def allowed(c, now):
    return c.domain.lstrip('.').lower() in HOSTS and not c.is_expired(now)

def encode(jar, now):
    rows=[]
    for c in jar:
        if allowed(c,now):
            row={k:getattr(c,k) for k in FIELDS}
            row['rest']=dict(c._rest)
            rows.append(row)
    return json.dumps({'version':1,'created':now,'cookies':rows}).encode('utf-8'),len(rows)

def decode(blob, now):
    payload=json.loads(blob)
    if payload['version']!=1 or not 0 <= now-payload['created'] <= MAX_AGE:
        return []
    result=[]
    for row in payload['cookies']:
        c=Cookie(**row)
        if allowed(c,now):result.append(c)
    return result

def load(jar):
    if sys.platform!='win32' or not location().is_file(): return 0
    rows=decode(crypt(location().read_bytes(),True),time.time())
    for c in rows:jar.set_cookie(c)
    return len(rows)

def save(jar):
    if sys.platform!='win32':return 0
    p=location();p.parent.mkdir(parents=True,exist_ok=True)
    blob,count=encode(jar,time.time())
    fd,temp=tempfile.mkstemp(dir=p.parent,prefix='bookit-session-',suffix='.tmp')
    try:
        with os.fdopen(fd,'wb') as f:f.write(crypt(blob))
        os.replace(temp,p)
    finally:Path(temp).unlink(missing_ok=True)
    return count

def reset():
    if sys.platform=='win32':location().unlink(missing_ok=True)

if __name__=='__main__':
    if sys.argv[1:]==['reset']:reset();print('Session locale effacee.')
