"""Synthetic fixtures derived from the observed protocol. No real reference or account data."""
import io,json,tempfile,unittest,zipfile
from pathlib import Path
from datetime import datetime
from email.message import EmailMessage
from unittest.mock import Mock,patch
import requests
import accounts,booking_history as history,mail_sync,mail_v1,reservation_actions as actions,libraries,report_web,dashboard_v1
from persistence import atomic
from test_v1 import FakePool,raw
import coordinator

DAY='2026-12-23'
NOW=datetime(2026,12,21,19,0,tzinfo=mail_v1.mail_import.TZ)
TOKEN='abcdef123456'
ID='12345678'
CODE='Z9AB'
def payload(**kw):
    return {'kind':'confirmation','day':DAY,'start':'08:30','end':'13:00','label':'ROUGE-060','library':'Santé – CHU','code':CODE,'cancel_ref':TOKEN,'official_id':ID,**kw}
def confirmation(with_ics=True,other_id=ID):
    msg=EmailMessage();msg['From']='alerts@mail.libcal.com';msg['Subject']='ULiège Library - Réservation effectuée'
    msg.set_content(f'<html>Code de check-in/check-out: <strong>{CODE}</strong><p>Lieu : Santé - CHU, Zone rouge ROUGE-060 Heure et jour : 08:30 - 13:00 mercredi 23 décembre 2026</p><a href="https://bookit.lib.uliege.be/equipment/cancel?id={TOKEN}">Annuler</a></html>',subtype='html')
    if with_ics:
        msg.add_attachment(f'BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:LibCal-Equipment-{other_id}\nDTSTART:20261223T073000Z\nDTEND:20261223T120000Z\nDESCRIPTION:https://bookit.lib.uliege.be/equipment/cancel?id={TOKEN}\nEND:VEVENT\nEND:VCALENDAR\n',subtype='calendar',filename='booking.ics')
    return msg.as_bytes()
def card(bid=ID,end='13:00',label='ROUGE-060'):
    return f'<div class="s-lc-eq-cancel-booking" id="booking_{bid}"><h2>{label}</h2><div class="s-lc-eq-cancel-booking-times">08:30 - {end}, mercredi 23 décembre 2026</div><button class="s-lc-cancel-single" data-id="{bid}">Annuler</button></div>'
def page(*cards):return '<div id="s-lc-eq-cancel-items">'+''.join(cards)+'</div>'
def response(text,status=200):
    r=requests.Response();r.status_code=status;r._content=text.encode();r.encoding='utf-8';return r

class Beta21(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.store=accounts.Store(self.root)
        self.store.save('owner','Moi','',raw(mode='idle'))
        self.write_row()
    def write_row(self,identity=DAY):
        atomic(self.root/'bookings'/(identity+'.json'),json.dumps(dict(date=DAY,start='08:30',end='13:00',seat_id=159821,state='confirmed',lid=878)).encode())
    def row(self):return actions.find(self.root,DAY)
    def import_reference(self):
        self.assertEqual(mail_v1.reconcile(self.root,payload()),'applied')
        return self.row()
    def test_calendar_id_and_token_extraction(self):
        p,fp=mail_sync.parse_mime(confirmation(),False,libraries.DEFAULT,b'a'*32)
        self.assertEqual(p,payload());self.assertTrue(fp)
        p,_=mail_sync.parse_mime(confirmation(False),False,libraries.DEFAULT,b'a'*32)
        self.assertEqual(p['cancel_ref'],TOKEN);self.assertNotIn('official_id',p)
        self.assertIsNone(actions.token_from_url('https://evil.invalid/equipment/cancel?id='+TOKEN))
        self.assertIsNone(actions.token_from_url('https://bookit.lib.uliege.be/equipment/cancel?id='+TOKEN+'&extra=1'))
    def test_duplicate_ha_mail_enrichment_and_no_leak(self):
        old={k:v for k,v in payload().items() if k not in ('cancel_ref','official_id')}
        self.assertTrue(self.store.enqueue('owner',old,source='ha_event'))
        mid,_=self.store.pending('owner')[0]
        self.store.finish_mail(mid,'applied')
        self.assertTrue(self.store.enqueue('owner',payload(),source='gmail_sync'))
        rows=self.store.pending('owner')
        self.assertEqual(rows,[(mid,payload())])
        self.assertFalse(self.store.enqueue('owner',payload(),source='gmail_sync'))
        self.assertFalse(self.store.enqueue('owner',payload(cancel_ref='fedcba654321'),source='gmail_sync'))
        row=self.import_reference()
        self.assertEqual(actions.read_reference(self.root,row)['official_id'],ID)
        self.assertNotIn(TOKEN.encode(),actions.reference_path(self.root,row).read_bytes())
        out=io.BytesIO();report_web.write_all_reports(self.store,out)
        with zipfile.ZipFile(out) as z:
            self.assertNotIn(TOKEN.encode(),z.read('mail-audit.json'))
            self.assertNotIn(ID.encode(),z.read('mail-audit.json'))
    def test_correct_single_cancellation_even_when_other_booking_present(self):
        row=self.import_reference();session=Mock()
        session.get.return_value=response(page(card('87654321',end='13:00'),card()))
        session.post.return_value=response('{"success":true,"moreRemaining":true,"refundAmount":0,"transactionId":""}')
        events=[]
        self.assertEqual(actions.cancel(self.root,row,NOW,events,session),'confirmed')
        self.assertTrue(history.cancelled(self.root,row))
        self.assertEqual(session.get.call_count,1);self.assertEqual(session.post.call_count,1)
        self.assertTrue(session.post.call_args.args[0].endswith('/'+TOKEN+'/'+ID))
        self.assertNotIn(TOKEN,json.dumps(events));self.assertNotIn(ID,json.dumps(events))
        self.assertEqual(actions.cancel(self.root,row,NOW,[],session),'preflight_failed')
        self.assertEqual(session.post.call_count,1)
    def test_missing_or_wrong_booking_never_posts(self):
        row=self.import_reference()
        for text in (page(card('87654321')),page(card(end='12:30')),page(card(label='ROUGE-059')),page(card(),card()),'<html>réservation annulée</html>'):
            s=Mock();s.get.return_value=response(text)
            self.assertEqual(actions.cancel(self.root,row,NOW,[],s),'preflight_failed');s.post.assert_not_called()
    def test_refusal_and_unknown_never_mark_cancelled(self):
        row=self.import_reference()
        for reply,expected in [(response('{"success":false}'),'refused'),(response('<html>ok</html>'),'unknown'),(response('{"success":true}',500),'unknown')]:
            s=Mock();s.get.return_value=response(page(card()));s.post.return_value=reply
            self.assertEqual(actions.cancel(self.root,row,NOW,[],s),expected);self.assertFalse(history.cancelled(self.root,row));s.post.assert_called_once()
        s=Mock();s.get.return_value=response(page(card()));s.post.side_effect=requests.ReadTimeout()
        self.assertEqual(actions.cancel(self.root,row,NOW,[],s),'unknown')
        self.assertFalse(history.cancelled(self.root,row));s.post.assert_called_once()
    def test_without_ics_uses_unique_card_only(self):
        msg=payload();msg.pop('official_id');self.assertEqual(mail_v1.reconcile(self.root,msg),'applied')
        ref=actions.read_reference(self.root,self.row());self.assertIsNone(ref['official_id'])
        self.assertIsNone(actions.select_booking(page(card(),card('99887766')),self.row(),ref))
        self.assertEqual(actions.select_booking(page(card()),self.row(),ref),ID)
    def test_new_same_slot_reference_does_not_overwrite_old(self):
        old=self.import_reference();identity=DAY+'--'+'a'*24;self.write_row(identity)
        new=payload(cancel_ref='098765fedcba',official_id='87654321',code='NEW1')
        self.assertEqual(mail_v1.reconcile(self.root,new),'applied')
        self.assertEqual(actions.read_reference(self.root,old)['token'],TOKEN)
        self.assertEqual(actions.read_reference(self.root,actions.find(self.root,identity))['token'],new['cancel_ref'])
    def test_calendar_button_requires_confirmation_and_dispatches_no_secret(self):
        self.import_reference();pool=FakePool();coord=coordinator.Coordinator(self.store,pool)
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,coord,'owner','planning','csrf',selected_day=DAY).decode()
        self.assertIn('Annuler cette réservation',html);self.assertNotIn(TOKEN,html);self.assertNotIn(ID,html)
        form={'action':'cancel_booking','account':'owner','date':DAY,'booking_id':DAY,'csrf':'csrf'}
        with self.assertRaises(ValueError):dashboard_v1.mutate(self.store,coord,form)
        coord.cancel_booking('owner',DAY,NOW)
        self.assertEqual(len(pool.calls),1)
        self.assertEqual(pool.calls[0][0][1],'cancellation')
        self.assertNotIn(TOKEN,str(pool.calls[0][0]))
        with self.assertRaisesRegex(ValueError,'account_busy'):coord.cancel_booking('owner',DAY,NOW)

if __name__=='__main__':unittest.main()
