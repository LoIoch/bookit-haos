"""Private account configuration and durable mail inbox. One database per installation.
Legacy submission guards stay authoritative; do not copy or delete them on migration.
"""
import json, sqlite3, re, hashlib, uuid
from contextlib import contextmanager
from pathlib import Path
from cryptography.fernet import Fernet
from persistence import atomic, ensure_directory
import configuration, seat_resolver, libraries
from datetime import date,time,datetime

MAX_ACCOUNTS=12
GLOBAL_TRIGGER_KEY='booking_trigger'
DEFAULT_CONCURRENCY=4
MAX_CONCURRENCY=MAX_ACCOUNTS

def global_trigger(value):
    t=configuration.trigger_time(value)
    if t<time(21):raise ValueError('before_opening')
    return t.isoformat()

EMAIL=re.compile(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+')
DEFAULT={'mode':'idle','username':'','password':'','seat_url':'159820','trigger':'21:00','booking_days_ahead':4,
         'start':'08:00','end':'22:00','saturday_start':'09:00','saturday_end':'18:00','sunday_start':'09:00','sunday_end':'18:00',
         'consent_reviewed':False,'auto_checkin':False,'location_mode':'gps','location_entity':'','log_retention':100,'scheduled_jobs':[],
         **{d:False for d in configuration.DAY_KEYS}}

def validate(raw):
    cfg=configuration.options(raw,library_fixed=True)
    if cfg['mode']!='idle' and not cfg['consent']:raise ValueError('consent_required')
    seats=raw.get('favorites',[])
    if not isinstance(seats,list) or len(seats)>=seat_resolver.MAX_SEATS:raise ValueError('invalid_favorites')
    ids=[cfg['ids']['seat_id']]+[seat_resolver.seat_id(str(v)) for v in seats]
    if len(set(ids))!=len(ids):raise ValueError('duplicate_seats')
    cfg['candidate_seats']=tuple(ids)
    overrides=raw.get('date_seats',{})
    if not isinstance(overrides,dict) or len(overrides)>366:raise ValueError('invalid_favorites')
    cfg['date_seats']={}
    for day,values in overrides.items():
        if not isinstance(day,str) or date.fromisoformat(day).isoformat()!=day or not isinstance(values,list) or not 1<=len(values)<=seat_resolver.MAX_SEATS:raise ValueError('invalid_favorites')
        ordered=tuple(seat_resolver.seat_id(str(v)) for v in values)
        if len(set(ordered))!=len(ordered):raise ValueError('duplicate_seats')
        cfg['date_seats'][day]=ordered
    dates=raw.get('skip_dates',[])
    if not isinstance(dates,list) or len(dates)>366 or any(not isinstance(d,str) or date.fromisoformat(d).isoformat()!=d for d in dates):raise ValueError('invalid_exceptions')
    cfg['skip_dates']=set(dates)
    if cfg['mode']=='schedule' and cfg['offset']==4 and cfg['trigger']<time(21):raise ValueError('before_opening')
    if cfg['mode']=='schedule' and not cfg['username'].strip():raise ValueError('missing_user')
    return cfg

def day_primary_conflict(a,b,today):
    if a['mode']!='schedule' or b['mode']!='schedule':return False
    for ds in a.get('date_seats',{}).keys() | b.get('date_seats',{}).keys():
        day=date.fromisoformat(ds)
        if day<today or any(ds in c.get('skip_dates',()) or (ds not in c['date_intervals'] and day.isoweekday() not in c['days']) for c in (a,b)):continue
        if configuration.seats_for(day,a)[0]!=configuration.seats_for(day,b)[0]:continue
        start,end=configuration.interval_for(day,a);other_start,other_end=configuration.interval_for(day,b)
        if all((start,end,other_start,other_end)) and start<other_end and other_start<end:return True
    return False

def primary_seat(raw):
    return seat_resolver.seat_id(str(raw.get('seat_url',DEFAULT['seat_url'])))

def primary_conflicts(items):
    """Existing installations may contain duplicates: do not rewrite their data."""
    groups={}
    for item in items:
        try:seat=primary_seat(item['raw'])
        except (ValueError,TypeError,KeyError):continue
        groups.setdefault(seat,[]).append(item)
    return {seat:group for seat,group in groups.items() if len(group)>1}


class Store:
    def __init__(self,root,legacy=None):
        self.root=Path(root);ensure_directory(self.root)
        key=self.root/'accounts.key'; db=self.root/'accounts.sqlite3'
        if not key.exists():
            if db.exists():raise ValueError('missing_database_key')
            atomic(key,Fernet.generate_key(),exclusive=True)
        self.digest_key=hashlib.sha256(key.read_bytes()+b'inbox-digest').digest();self.cipher=Fernet(key.read_bytes());self.db=db
        with self.connect() as c:
            c.execute('PRAGMA journal_mode=WAL')
            c.executescript('''CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, label TEXT NOT NULL, owner INTEGER NOT NULL, login TEXT NOT NULL UNIQUE, email TEXT UNIQUE, config BLOB NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS one_owner ON accounts(owner) WHERE owner=1;
            CREATE TABLE IF NOT EXISTS inbox(id TEXT PRIMARY KEY, account TEXT REFERENCES accounts(id), payload BLOB NOT NULL, state TEXT NOT NULL DEFAULT 'pending', received TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS mail_audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL DEFAULT (STRFTIME('%Y-%m-%dT%H:%M:%fZ','now')), source TEXT NOT NULL, stage TEXT NOT NULL, ref TEXT, account TEXT, detail TEXT NOT NULL);''')
            if not c.execute('SELECT 1 FROM accounts WHERE owner=1').fetchone():
                raw={**DEFAULT,**(legacy or {})}
                if legacy and 'weekdays' in legacy and not any(k in legacy for k in configuration.DAY_KEYS):
                    for i,k in enumerate(configuration.DAY_KEYS,1):raw[k]=i in legacy['weekdays']
                # Preserve the selected source; require explicit reactivation after migration.
                if raw.get('location_mode')=='fixed':raw['auto_checkin']=False;raw['migration_notice']='fixed_review'
                # Migration never silently starts an invalid configuration.
                try:validate(raw)
                except ValueError:raw['mode']='idle';raw['auto_checkin']=False;raw['migration_notice']='review_required'
                raw['previous_mode']=raw.get('mode','idle');raw['mode']='idle'
                if legacy and not raw.get('migration_notice'):raw['migration_notice']='review_required'
                login=raw.get('username','').strip().casefold()
                c.execute('INSERT INTO accounts VALUES (?,?,?,?,?,?)',('owner','Mon compte',1,login,None,self.encrypt(raw)))
            if not c.execute('SELECT 1 FROM settings WHERE key=?',(GLOBAL_TRIGGER_KEY,)).fetchone():
                owner=c.execute('SELECT config FROM accounts WHERE owner=1').fetchone()
                try:trigger=global_trigger(self.decrypt(owner['config']).get('trigger','21:00'))
                except ValueError:trigger='21:00:00'
                c.execute('INSERT OR IGNORE INTO settings VALUES(?,?)',(GLOBAL_TRIGGER_KEY,trigger))
            # Retire only old HA event settings; preserve the encrypted direct-mail
            # configuration, forwarding preference, cursor, journal and inbox.
            c.execute("INSERT OR IGNORE INTO settings(key,value) SELECT 'mail_forwarded',value FROM settings WHERE key='imap_forwarded'")
            c.execute("DELETE FROM settings WHERE key IN ('imap_enabled','imap_entry','legacy_mail_entry','imap_forwarded')")
            for row in c.execute('SELECT id,config FROM accounts').fetchall():
                raw=self.decrypt(row['config'])
                if 'mail_import_enabled' in raw or 'mail_entry_id' in raw:
                    raw.pop('mail_import_enabled',None);raw.pop('mail_entry_id',None)
                    c.execute('UPDATE accounts SET config=? WHERE id=?',(self.encrypt(raw),row['id']))
    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.db,timeout=5);c.row_factory=sqlite3.Row
        try:
            c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA synchronous=FULL')
            with c:yield c
        finally:c.close()
    def encrypt(self,obj):return self.cipher.encrypt(json.dumps(obj,ensure_ascii=False).encode())
    def decrypt(self,blob):return json.loads(self.cipher.decrypt(blob))
    def root_for(self,ident):
        if ident=='owner':return self.root
        if not re.fullmatch(r'[0-9a-f]{32}',ident):raise ValueError('invalid_account')
        return self.root/'accounts'/ident
    def list(self):
        with self.connect() as c:
            rows=c.execute('SELECT * FROM accounts ORDER BY owner DESC,label,id').fetchall()
            trigger=c.execute('SELECT value FROM settings WHERE key=?',(GLOBAL_TRIGGER_KEY,)).fetchone()[0]
        return [{**{k:r[k] for k in ('id','label','owner','email')},'raw':{**self.decrypt(r['config']),'trigger':trigger}} for r in rows]
    def booking_trigger(self):return self.setting(GLOBAL_TRIGGER_KEY,'21:00:00')
    def set_booking_trigger(self,value):self.set_setting(GLOBAL_TRIGGER_KEY,global_trigger(value))
    def booking_concurrency(self):
        try:return self.validate_concurrency(self.setting('booking_concurrency',str(DEFAULT_CONCURRENCY)))
        except ValueError:return DEFAULT_CONCURRENCY
    @staticmethod
    def validate_concurrency(value):
        if not isinstance(value,(int,str)) or isinstance(value,bool) or not re.fullmatch(r'[0-9]{1,2}',str(value)):raise ValueError('invalid_concurrency')
        n=int(value)
        if not 1<=n<=MAX_CONCURRENCY:raise ValueError('invalid_concurrency')
        return n
    def set_booking_concurrency(self,value):
        self.set_setting('booking_concurrency',str(self.validate_concurrency(value)))

    def save(self,ident,label,email,raw):
        # Per-account writes cannot change the installation-wide trigger.
        raw={**raw,'trigger':self.booking_trigger()}
        raw.pop('mail_import_enabled',None);raw.pop('mail_entry_id',None)
        cfg=validate(raw)
        primary=cfg['ids']['seat_id']
        label=label.strip();email=email.strip().casefold() or None
        if not 1<=len(label)<=60 or (email and (len(email)>254 or not EMAIL.fullmatch(email))):raise ValueError('invalid_identity')
        login=raw['username'].strip().casefold()
        if not login and ident!='owner':raise ValueError('missing_login')
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            for other in c.execute('SELECT id,config FROM accounts').fetchall():
                if other['id']==ident:continue
                try:other_raw=self.decrypt(other['config']);seat=primary_seat(other_raw)
                except (ValueError,TypeError,KeyError):continue
                if seat==primary:raise ValueError('duplicate_primary')
                try:other_cfg=validate({**other_raw,'trigger':raw['trigger']})
                except (ValueError,TypeError,KeyError):continue
                if day_primary_conflict(cfg,other_cfg,datetime.now(configuration.TZ).date()):raise ValueError('duplicate_day_primary')
            if ident:
                old=c.execute('SELECT login FROM accounts WHERE id=?',(ident,)).fetchone()
                if old is None:raise ValueError('unknown_account')
                if old['login'] and old['login']!=login:raise ValueError('login_immutable')
                c.execute('UPDATE accounts SET label=?,email=?,login=?,config=? WHERE id=?',(label,email,login,self.encrypt(raw),ident))
            else:
                if c.execute('SELECT count(*) FROM accounts').fetchone()[0]>=MAX_ACCOUNTS:raise ValueError('account_limit')
                ident=uuid.uuid4().hex;c.execute('INSERT INTO accounts VALUES (?,?,?,?,?,?)',(ident,label,0,login,email,self.encrypt(raw)))
        return ident
    def _audit(self,c,source,stage,ref=None,account=None,detail=None):
        c.execute('INSERT INTO mail_audit(source,stage,ref,account,detail) VALUES(?,?,?,?,?)',(source,stage,ref,account,json.dumps(detail or {},ensure_ascii=False)))
        c.execute('DELETE FROM mail_audit WHERE seq <= (SELECT max(seq)-3000 FROM mail_audit)')
    def mail_audit(self,source,stage,ref=None,account=None,detail=None):
        with self.connect() as c:self._audit(c,source,stage,ref,account,detail)
    def mail_audit_rows(self,limit=3000):
        with self.connect() as c:rows=c.execute('SELECT * FROM mail_audit ORDER BY seq DESC LIMIT ?',(limit,)).fetchall()
        return [{**dict(r),'detail':json.loads(r['detail'])} for r in rows]
    def enqueue(self,account,payload,source='unknown',reference=None,source_uid=None):
        # Dedup across sources while preserving the original routing context and old IDs.
        import hmac
        def digest(a,p):return hmac.new(self.digest_key,json.dumps([a,p],sort_keys=True,ensure_ascii=False).encode(),hashlib.sha256).hexdigest()
        canonical={k:v for k,v in payload.items() if k not in ('cancel_ref','official_id')}
        if isinstance(canonical.get('library'),str):canonical['library']=' '.join(canonical['library'].casefold().replace('–','-').split())
        key=digest(account,canonical)
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            candidates={key,digest(account,{k:v for k,v in payload.items() if k not in ('cancel_ref','official_id')})}
            # Legacy exact payloads remain deduplicated.
            found=c.execute('SELECT id,account,payload,state FROM inbox WHERE id IN ('+','.join('?' for _ in candidates)+')',tuple(candidates)).fetchone()
            if found:
                detail={'reference_fingerprint':reference} if reference else {}
                if source_uid is not None:detail['uid']=source_uid
                stored=self.decrypt(found['payload'])
                token=payload.get('cancel_ref')
                identity=payload.get('official_id')
                if token and stored.get('cancel_ref') and token!=stored['cancel_ref'] or identity and stored.get('official_id') and identity!=stored['official_id']:
                    self._audit(c,source,'reference_conflict',found['id'],found['account'],detail)
                    return False
                if token and not stored.get('cancel_ref') or identity and not stored.get('official_id'):
                    if token:stored['cancel_ref']=token
                    if identity:stored['official_id']=identity
                    c.execute("UPDATE inbox SET payload=?,state='pending' WHERE id=?",(self.encrypt(stored),found['id']))
                    self._audit(c,source,'reference_enriched',found['id'],found['account'],detail)
                    return True
                self._audit(c,source,'duplicate',found['id'],found['account'],detail)
                return False
            if c.execute("SELECT count(*) FROM inbox WHERE state='pending'").fetchone()[0]>=500:raise ValueError('inbox_full')
            c.execute("INSERT INTO inbox(id,account,payload,received) VALUES(?,?,?,STRFTIME('%Y-%m-%d %H:%M:%f','now'))",(key,account,self.encrypt(payload)))
            detail={k:payload[k] for k in ('kind','day','start','end','label','library') if k in payload}
            if reference:detail['reference_fingerprint']=reference
            if source_uid is not None:detail['uid']=source_uid
            self._audit(c,source,'queued',key,account,detail)
            return True
    def pending(self,account):
        with self.connect() as c:
            rows=c.execute("SELECT id,payload FROM inbox WHERE account IS ? AND state='pending' ORDER BY received,id LIMIT 10",(account,)).fetchall()
        return [(r['id'],self.decrypt(r['payload'])) for r in rows]
    def unresolved(self,account):
        with self.connect() as c:rows=c.execute("SELECT payload FROM inbox WHERE account IS ? AND state IN ('pending','review')",(account,)).fetchall()
        return [self.decrypt(r['payload']) for r in rows]
    def assign_mail(self,ident,account):
        with self.connect() as c:
            changed=c.execute("UPDATE inbox SET account=? WHERE id=? AND account IS NULL AND state='pending'",(account,ident)).rowcount==1
            if changed:self._audit(c,'router','assigned',ident,account)
            return changed
    def unassigned_counts(self):
        with self.connect() as c:return dict(c.execute('SELECT state,count(*) FROM inbox WHERE account IS NULL GROUP BY state').fetchall())
    def finish_mail(self,ident,state):
        with self.connect() as c:
            row=c.execute('SELECT account,state FROM inbox WHERE id=?',(ident,)).fetchone()
            c.execute("UPDATE inbox SET state=?,received=STRFTIME('%Y-%m-%d %H:%M:%f','now') WHERE id=?",(state,ident))
            if row and row['state']!=state:self._audit(c,'reconcile',state,ident,row['account'])
            elif row and state=='pending' and not c.execute("SELECT 1 FROM mail_audit WHERE ref=? AND stage='pending'",(ident,)).fetchone():
                self._audit(c,'router' if row['account'] is None else 'reconcile','pending',ident,row['account'],{'reason':'exact_match_not_yet_verified'})
    def counts(self,account=None):
        with self.connect() as c:
            if account is None:return dict(c.execute('SELECT state,count(*) FROM inbox GROUP BY state').fetchall())
            return dict(c.execute('SELECT state,count(*) FROM inbox WHERE account=? GROUP BY state',(account,)).fetchall())
    def catalogue(self):return libraries.validate(json.loads(self.setting('libraries',json.dumps(libraries.DEFAULT))))
    def setting(self,key,default=''):
        with self.connect() as c:r=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return r[0] if r else default
    def set_setting(self,key,value):
        with self.connect() as c:c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,value))

    def mail_sync_config(self):
        value=self.setting('mail_sync_config')
        return self.decrypt(value.encode()) if value else {}
    def set_mail_sync(self,enabled,email,password,folder,forwarded=None):
        old=self.mail_sync_config()
        email=email.strip().casefold();folder=folder.strip()
        password=password.replace(' ','') if password else (old.get('password','') if old.get('email')==email else '')
        if enabled and (not EMAIL.fullmatch(email) or not email.endswith('@gmail.com') or not re.fullmatch(r'[A-Za-z0-9]{16}',password) or not re.fullmatch(r'[A-Za-z0-9 _/-]{1,80}',folder)):raise ValueError('invalid_mail_sync')
        new={'enabled':enabled,'email':email,'password':password,'folder':folder}
        with self.connect() as c:
            c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('mail_sync_config',self.encrypt(new).decode()))
            if forwarded is not None:c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('mail_forwarded','on' if forwarded else 'off'))
            if any(old.get(k)!=new[k] for k in ('email','folder')):
                c.execute("DELETE FROM settings WHERE key IN ('mail_sync_cursor','mail_sync_last_success','mail_sync_last_error')")
