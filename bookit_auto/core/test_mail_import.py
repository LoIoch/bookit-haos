import json, unittest, threading
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import mail_import as m

TODAY=date(2026,12,10)

def event(**kw):
    d={'folder':'bookit','initial':True,'subject':'FW: ULiège Library - Réservation effectuée','custom':{'type':'bookit_reservation','code':['AB12'],'lieu':['Santé - CHU Zone rouge ROUGE-060'],'horaire':['9:00 - 18:00 dimanche 13 décembre 2026']}}
    d.update(kw); return d

def row(root,**kw):
    d={'date':'2026-12-13','start':'09:00','end':'18:00','seat_id':159821,'lid':878,'state':'confirmed'}; d.update(kw)
    (root/'bookings').mkdir(exist_ok=True); (root/'bookings'/'2026-12-13.json').write_text(json.dumps(d))

class MailTests(unittest.TestCase):
    def test_parse(self):
        x=m.parse_event(event(),TODAY); self.assertEqual((x.day,x.start,x.end,x.label,x.code),('2026-12-13','09:00','18:00','ROUGE-060','AB12'))
    def test_json_and_three_chars(self):
        d=event();d['custom']['code']=['ABC'];d['custom']=json.dumps(d['custom']);self.assertEqual(m.parse_event(d,TODAY).code,'ABC')
    def test_filter(self):
        for d in (event(folder='INBOX'),event(initial=False),event(subject='Annulation'),event(custom='{}'),event(custom=[])):
            self.assertIsNone(m.parse_event(d,TODAY))
    def test_ambiguous(self):
        d=event();d['custom']['code']=['ABC','DEF'];self.assertIsNone(m.parse_event(d,TODAY))
        d=event();d['custom']['lieu']=['Santé - CHU ROUGE-060 ROUGE-059'];self.assertIsNone(m.parse_event(d,TODAY))
    def test_dates(self):
        self.assertIsNone(m.parse_event(event(),date(2026,12,14)))
        d=event();d['custom']['horaire']=['18:00 - 9:00 dimanche 13 décembre 2026'];self.assertIsNone(m.parse_event(d,TODAY))
    def test_save_duplicate_conflict(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root);x=m.parse_event(event(),TODAY)
            self.assertEqual(m.store(root,x),'imported');self.assertEqual(m.store(root,x),'duplicate')
            self.assertEqual(m.store(root,m.Confirmation(x.day,x.start,x.end,x.label,'XYZ')),'conflict')
            self.assertEqual((root/'checkin_codes'/'2026-12-13.txt').read_text(),'AB12')
            self.assertEqual((root/'checkin_codes'/'2026-12-13.txt').stat().st_mode & 0o777,0o600)
    def test_wrong_place_and_time(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root,seat_id=159820);x=m.parse_event(event(),TODAY)
            self.assertEqual(m.store(root,x),'no_match');row(root,start='10:00');self.assertEqual(m.store(root,x),'no_match');self.assertFalse((root/'checkin_codes').exists())
    def test_unknown_not_promoted(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root,state='submitted_or_unknown');self.assertEqual(m.store(root,m.parse_event(event(),TODAY)),'no_match')
    def test_unverified_seat(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root,seat_id=999);self.assertEqual(m.store(root,m.parse_event(event(),TODAY),resolve=lambda _:None),'seat_unverified')
    def test_subscription(self):
        ws=Mock();ws.recv.side_effect=map(json.dumps,[{'type':'auth_required'},{'type':'auth_ok'},{'type':'result','id':1,'success':True}]);m.subscribe(ws,'FAKE');self.assertEqual(json.loads(ws.send.call_args_list[1].args[0]),{'id':1,'type':'subscribe_events','event_type':'imap_content'})
    def test_auth_failure(self):
        ws=Mock();ws.recv.side_effect=map(json.dumps,[{'type':'auth_required'},{'type':'auth_invalid'}]);self.assertRaises(ValueError,m.subscribe,ws,'FAKE');self.assertEqual(ws.send.call_count,1)
    def test_listener(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root);l=m.Listener(root,threading.Lock())
            with patch('mail_import.datetime') as t:
                from datetime import datetime
                t.now.return_value=datetime(2026,12,10,tzinfo=m.TZ)
                l.handle({'type':'event','id':1,'event':{'event_type':'imap_content','data':event()}})
            self.assertEqual(l.status()['mail_result'],'imported');self.assertEqual(l.count,1);self.assertNotIn('AB12',str(l.status()))

    def test_actual_folder_and_payload(self):
        d=event(folder='Bookit',entry_id='TEST_ENTRY',subject='Fw: ULiège Library - Réservation effectuée')
        d['custom']={'type':'bookit_reservation','code':['ZZ99'],'lieu':['Santé - CHU<https://lib.uliege.be/fr/implantations/sante-chu>, Zone rouge (fenêtres) , Zone rouge ROUGE-060 (Place dans la salle d’étude)'],'horaire':['11:00 - 22:00 lundi 14 décembre 2026']}
        with TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'bookings').mkdir()
            (root/'bookings'/'2026-12-14.json').write_text(json.dumps({'date':'2026-12-14','start':'11:00','end':'22:00','seat_id':159821,'lid':878,'state':'confirmed'}))
            listener=m.Listener(root,threading.Lock(),'TEST_ENTRY')
            with patch('mail_import.datetime') as t:
                from datetime import datetime
                t.now.return_value=datetime(2026,12,10,tzinfo=m.TZ)
                listener.handle({'type':'event','id':1,'event':{'event_type':'imap_content','data':d}})
            self.assertEqual(listener.status()['mail_result'],'imported')
            self.assertEqual(listener.status()['mail_received'],1)
            self.assertIsNone(listener.status()['mail_reason'])
            self.assertEqual((root/'checkin_codes'/'2026-12-14.txt').read_text(),'ZZ99')
            self.assertNotIn('ZZ99',str(listener.status()))

    def test_filter_diagnostics(self):
        with TemporaryDirectory() as tmp:
            listener=m.Listener(Path(tmp),threading.Lock(),'TEST_ENTRY')
            for d,reason in [(event(folder='INBOX'),'wrong_folder'),(event(folder='BOOKIT',entry_id='OTHER'),'wrong_entry'),(event(entry_id='TEST_ENTRY',initial=False),'not_initial'),(event(entry_id='TEST_ENTRY',subject='Annulation'),'wrong_subject'),(event(entry_id='TEST_ENTRY',custom={}),'invalid_confirmation')]:
                listener.handle({'type':'event','id':1,'event':{'event_type':'imap_content','data':d}})
                self.assertEqual(listener.status()['mail_reason'],reason)
                self.assertEqual(listener.status()['mail_result'],'ignored')
            self.assertEqual(listener.status()['mail_received'],5)
            self.assertEqual(listener.count,0)

    def test_folder_case_variants(self):
        for folder in ('bookit','Bookit','BOOKIT'):
            self.assertIsNotNone(m.parse_event(event(folder=folder),TODAY))
