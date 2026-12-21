import io,json,tempfile,unittest,zipfile
from pathlib import Path
from datetime import datetime
from email.message import EmailMessage
from unittest.mock import patch
import requests
import accounts,mail_sync,mail_v1,libraries,http_audit,haos,report_web,diagnostic_bookit

def eml(label='BLEU-002', code='ABC',kind='confirmation'):
    msg=EmailMessage();msg['From']='alerts@mail.libcal.com';msg['Subject']='ULiège Library - '+{'confirmation':'Réservation effectuée','no_show':'Réservation annulée','cancellation':"Annulation d'une réservation"}[kind]
    if kind=='confirmation':
        body=f'Code de check-in/check-out: <strong>{code}</strong><p>Lieu : Santé - CHU, Zone bleue {label} Heure et jour : 08:30 - 13:00 mercredi 23 décembre 2026</p><a href="https://bookit.lib.uliege.be/equipment/cancel?id=private-token-123">Annuler</a>'
    elif kind=='no_show':body=f'Lieu : Santé - CHU, Zone bleue Place : {label} Heure et jour : 08:30 - 13:00 mercredi 23 décembre 2026'
    else:body=f'{label} : 08:30 - 13:00 mercredi 23 décembre 2026. implantation Santé – CHU.'
    msg.set_content('<html>'+body+'</html>',subtype='html');return msg.as_bytes()

class FakeIMAP:
    messages={1:eml(),2:eml('ROUGE-059','XYZ')}
    calls=[]
    def __init__(self,*args,**kwargs):pass
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def login(self,*_):return 'OK',[b'']
    def select(self,name,readonly=False):
        assert readonly and name=='"Bookit"';return 'OK',[b'2']
    def response(self,name):return 'UIDVALIDITY',[b'77']
    def uid(self,cmd,*args):
        self.calls.append((cmd,args))
        if cmd=='SEARCH':return 'OK',[b'1 2']
        uid=int(args[0]);data=self.messages[uid]
        if args[1]=='(RFC822.SIZE)':return 'OK',[f'{uid} (RFC822.SIZE {len(data)})'.encode()]
        assert args[1]=='(BODY.PEEK[])'
        return 'OK',[(b'header',data),b')']

class Beta19(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.store=accounts.Store(self.root)
    def test_all_message_types(self):
        for kind in ('confirmation','no_show','cancellation'):
            p,fp=mail_sync.parse_mime(eml(kind=kind),False,libraries.DEFAULT,http_audit.installation_key(self.root))
            self.assertEqual(p['kind'],kind);self.assertEqual(p['label'],'BLEU-002')
            self.assertEqual(bool(fp),kind=='confirmation')
    def test_two_simultaneous_and_restart_no_duplicate(self):
        self.store.set_mail_sync(True,'example@gmail.com','abcdefghijklmnop','Bookit')
        cfg=self.store.mail_sync_config();now=datetime(2026,12,21,21,1,tzinfo=haos.TZ)
        p,_=mail_sync.parse_mime(eml(),False,libraries.DEFAULT,None)
        self.store.enqueue('owner',p,source='ha_event')
        self.assertEqual(mail_sync.sync_once(self.store,cfg,FakeIMAP,now),2)
        self.assertEqual(len(self.store.pending('owner')),2)
        self.assertEqual(mail_sync.sync_once(accounts.Store(self.root),cfg,FakeIMAP,now),0)
        rows=self.store.mail_audit_rows();self.assertIn('duplicate',[x['stage'] for x in rows]);self.assertEqual(len([x for x in rows if x['stage']=='queued']),2)
        self.assertNotIn('abcdefghijklmnop',self.store.setting('mail_sync_config'))
        out=io.BytesIO();report_web.write_all_reports(self.store,out);archive=zipfile.ZipFile(out);data=archive.read('mail-audit.json')
        for secret in (b'private-token-123',b'"code"',b'abcdefghijklmnop',b'example@gmail.com'):self.assertNotIn(secret,data)
    def test_failed_fetch_does_not_skip_second_message(self):
        class Failing(FakeIMAP):
            def uid(self,cmd,*args):
                if cmd=='FETCH' and args[0]=='2' and args[1]=='(BODY.PEEK[])':return 'NO',[b'failed']
                return super().uid(cmd,*args)
        self.store.set_mail_sync(True,'example@gmail.com','abcdefghijklmnop','Bookit')
        cfg=self.store.mail_sync_config();now=datetime(2026,12,21,21,1,tzinfo=haos.TZ)
        with self.assertRaises(mail_sync.imaplib.IMAP4.error):mail_sync.sync_once(self.store,cfg,Failing,now)
        self.assertEqual(json.loads(self.store.setting('mail_sync_cursor'))['uid'],1)
        self.assertEqual(mail_sync.sync_once(self.store,cfg,FakeIMAP,now),1)
        self.assertEqual(len(self.store.pending('owner')),2)
    def test_mail_ambiguous_and_unknown_sender(self):
        raw=eml().replace(b'alerts@mail.libcal.com',b'other@example.com')
        with self.assertRaisesRegex(ValueError,'wrong_sender'):mail_sync.parse_mime(raw,False,libraries.DEFAULT,None)
        self.assertEqual(mail_sync.parse_mime(raw,True,libraries.DEFAULT,None)[0]['label'],'BLEU-002')
        with self.assertRaisesRegex(ValueError,'ambiguous_content'):mail_sync.parse_mime(eml().replace(b'BLEU-002',b'BLEU-002 ROUGE-059'),False,libraries.DEFAULT,None)
    def test_dedup_normalized_and_transition(self):
        p,_=mail_sync.parse_mime(eml(),False,libraries.DEFAULT,None)
        self.assertTrue(self.store.enqueue(None,p,source='ha_event'));mid=self.store.pending(None)[0][0]
        self.assertTrue(self.store.assign_mail(mid,'owner'));self.store.finish_mail(mid,'applied')
        self.assertFalse(self.store.enqueue(None,{**p,'library':'Santé - CHU'},source='gmail_sync'))
        self.assertEqual([x['stage'] for x in reversed(self.store.mail_audit_rows())],['queued','assigned','applied','duplicate'])
    def test_http_redaction_reference(self):
        key=http_audit.installation_key(self.root);r=requests.Response();r.status_code=200;r.url='https://bookit.lib.uliege.be/ajax/equipment/checkout'
        r.request=requests.Request('POST',r.url,data={'password':'sensitive-pass','session':'12345678'},headers={'Authorization':'Bearer secret-token'}).prepare()
        r.headers['Content-Type']='application/json';r.headers['Set-Cookie']='unguessable-cookie'
        r._content=json.dumps('<div class="s-lc-eq-success-title">Private person</div><a href="https://bookit.lib.uliege.be/equipment/cancel?id=private-token-123">Annuler</a>').encode()
        evidence=http_audit.response_evidence(r,key,True);assert evidence['html']['confirmation_marker']
        _,fp=mail_sync.parse_mime(eml(),False,libraries.DEFAULT,key)
        self.assertEqual(evidence['html']['links'][0]['target']['reservation_reference_fingerprint'],fp)
        data=json.dumps(evidence)
        for secret in ('private-token-123','sensitive-pass','12345678','secret-token','unguessable-cookie','Private person'):self.assertNotIn(secret,data)
    def test_deferred_http_evidence(self):
        now=datetime(2026,12,21,21,tzinfo=haos.TZ);events=haos.PersistentEvents(self.root,now,True,10)
        r=requests.Response();r.status_code=200;r.url='https://bookit.lib.uliege.be/ajax/equipment/checkout';r.request=requests.Request('POST',r.url).prepare();r.headers['Content-Type']='text/html';r._content=b'<div>secret</div>';r.history=[]
        with requests.Session() as session:
            with patch.object(session,'request',return_value=r):
                diagnostic_bookit.attach_trace(session,events);self.assertIs(session.request('POST',r.url),r)
                self.assertTrue(events[-1]['pending']);events.finish()
        result=json.loads(events.path.read_text());self.assertEqual(result['events'][-1]['kind'],'http_exchange');self.assertNotIn('secret',events.path.read_text())
if __name__=='__main__':unittest.main()
