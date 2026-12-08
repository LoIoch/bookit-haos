"""Serialize only allowed, unexpired SSO cookies. Encryption is handled by HAOS."""
import json
from http.cookiejar import Cookie

HOSTS = {'my.unicast.uliege.be', 'idp.uliege.be', 'idp-fed.uliege.be'}
MAX_AGE = 24 * 3600
FIELDS = ('version','name','value','port','port_specified','domain','domain_specified',
          'domain_initial_dot','path','path_specified','secure','expires','discard','comment','comment_url','rfc2109')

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
