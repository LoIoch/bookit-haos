"""Offline MIME parsing and persistent reconciliation (no HA event path)."""
import json,unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from email.message import EmailMessage
import mail_sync,mail_v1,libraries,booking_history

def message(code='AB12',label='ROUGE-060',hours='9:00 - 18:00 dimanche 13 décembre 2026',sender='alerts@mail.libcal.com',subject='FW: ULiège Library - Réservation effectuée'):
    msg=EmailMessage();msg['From']=sender;msg['Subject']=subject
    msg.set_content(f'<html>Code de check-in/check-out: <strong>{code}</strong><p>Lieu : Santé - CHU, Zone rouge {label} Heure et jour : {hours}</p></html>',subtype='html')
    return msg.as_bytes()

def parsed(**kw):return mail_sync.parse_mime(message(**kw),False,libraries.DEFAULT,None)[0]

def row(root,**kw):
    d={'date':'2026-12-13','start':'09:00','end':'18:00','seat_id':159821,'lid':878,'state':'confirmed'};d.update(kw)
    (root/'bookings').mkdir(exist_ok=True);(root/'bookings'/'2026-12-13.json').write_text(json.dumps(d))

class MailTests(unittest.TestCase):
    def test_parse(self):
        x=parsed()
        self.assertEqual((x['day'],x['start'],x['end'],x['label'],x['code']),('2026-12-13','09:00','18:00','ROUGE-060','AB12'))
    def test_three_chars(self):self.assertEqual(parsed(code='ABC')['code'],'ABC')
    def test_filter(self):
        for kw in ({'sender':'unknown@example.invalid'},{'subject':'Not Bookit'},{'code':'invalid'}):
            with self.assertRaises(ValueError):parsed(**kw)
    def test_ambiguous(self):
        with self.assertRaises(ValueError):parsed(label='ROUGE-060 ROUGE-059')
    def test_dates(self):
        with self.assertRaises(ValueError):parsed(hours='18:00 - 9:00 dimanche 13 décembre 2026')
    def test_save_duplicate_conflict(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root);msg=parsed()
            self.assertEqual(mail_v1.reconcile(root,msg),'applied');self.assertEqual(mail_v1.reconcile(root,msg),'applied')
            self.assertEqual(mail_v1.reconcile(root,{**msg,'code':'XYZ'}),'review')
            self.assertEqual(booking_history.read_code(root,'2026-12-13'),'AB12')
            self.assertEqual((root/'checkin_codes'/'2026-12-13.txt').stat().st_mode & 0o777,0o600)
    def test_wrong_place_and_time(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root,seat_id=159820);self.assertNotEqual(mail_v1.reconcile(root,parsed()),'applied')
            row(root,start='10:00');self.assertNotEqual(mail_v1.reconcile(root,parsed()),'applied')
            self.assertFalse((root/'checkin_codes').exists())
    def test_exact_confirmation_promotes_unknown(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root,state='submitted_or_unknown')
            self.assertEqual(mail_v1.reconcile(root,parsed()),'applied')
            self.assertEqual(booking_history.read(root)[0]['state'],'confirmed')
    def test_unverified_seat(self):
        with TemporaryDirectory() as d:
            root=Path(d);row(root,seat_id=999)
            self.assertEqual(mail_v1.reconcile(root,parsed(),resolve=lambda _:None),'pending')
