"""Direct-only mail migration, multi-account ingestion and wake-up tests."""
import json,tempfile,threading,unittest
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
import accounts,booking_history,configuration,coordinator,dashboard_v1,mail_sync,mail_v1,libraries,mail_import
from persistence import atomic
from test_v1 import raw,guard,FakePool
from test_beta19 import FakeIMAP,eml

NOW=datetime(2026,12,22,18,0,tzinfo=configuration.TZ)
DAY='2026-12-23'
class DirectOnlyTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name);self.store=accounts.Store(self.root)
        self.store.save('owner','Moi','owner@example.invalid',raw(mode='idle'))
        self.coord=coordinator.Coordinator(self.store,FakePool())
    def config(self):
        self.store.set_mail_sync(True,'example@gmail.com','abcdefghijklmnop','Bookit',True)
        return self.store.mail_sync_config()
    def test_existing_database_migration_is_selective(self):
        cfg=self.config();self.store.set_setting('mail_forwarded','off')
        self.store.set_setting('imap_forwarded','on');self.store.set_setting('imap_entry','old')
        self.store.set_setting('imap_enabled','on');self.store.set_setting('legacy_mail_entry','old')
        self.store.set_setting('mail_sync_cursor','{"uid":42}')
        self.store.set_setting('mail_sync_last_success',NOW.isoformat());self.store.set_setting('mqtt','on')
        with self.store.connect() as c:
            r=c.execute("SELECT config FROM accounts WHERE id='owner'").fetchone()
            original=self.store.decrypt(r['config']);original.update(mail_import_enabled=True,mail_entry_id='old')
            c.execute("UPDATE accounts SET config=? WHERE id='owner'",(self.store.encrypt(original),))
        guard(self.root,day=DAY,state='confirmed')
        atomic(self.root/'checkin_codes'/(DAY+'.txt'),b'OLD1')
        p,_=mail_sync.parse_mime(eml(),False,libraries.DEFAULT,None)
        self.store.enqueue('owner',p,source='ha_event')
        before=self.store.counts()
        self.store=accounts.Store(self.root)
        for key in ('imap_entry','imap_enabled','legacy_mail_entry','imap_forwarded'):self.assertEqual(self.store.setting(key),'')
        self.assertEqual(self.store.setting('mail_forwarded'),'off') # explicit new choice wins
        self.assertEqual(self.store.mail_sync_config(),cfg)
        self.assertEqual(self.store.setting('mail_sync_cursor'),'{"uid":42}')
        self.assertEqual(self.store.setting('mail_sync_last_success'),NOW.isoformat())
        self.assertEqual(self.store.setting('mqtt'),'on');self.assertEqual(self.store.counts(),before)
        self.assertNotIn('mail_entry_id',self.store.list()[0]['raw'])
        self.assertEqual(self.store.list()[0]['email'],'owner@example.invalid')
        self.assertEqual(booking_history.read_code(self.root,DAY),'OLD1')
        self.assertEqual(accounts.Store(self.root).counts(),before)
    def test_forwarding_migrated_without_existing_new_value(self):
        self.store.set_setting('imap_forwarded','on')
        self.assertEqual(accounts.Store(self.root).setting('mail_forwarded'),'on')
    def test_old_ha_settings_do_not_enable_unconfigured_mailbox(self):
        self.store.set_setting('imap_enabled','on');self.store.set_setting('imap_entry','legacy')
        store=accounts.Store(self.root)
        self.assertEqual(store.mail_sync_config(),{})
        self.assertIn('Configurez et activez',dashboard_v1.render(store,self.coord,'owner','settings','csrf').decode())
    def test_two_simultaneous_mails_route_to_distinct_accounts(self):
        friend=self.store.save('','Ami','',raw('friend',159821,mode='idle'))
        guard(self.root,day=DAY,state='confirmed',seat=159820,start='08:30',end='13:00')
        guard(self.store.root_for(friend),day=DAY,state='confirmed',seat=159821,start='08:30',end='13:00')
        class Mailbox(FakeIMAP):
            messages={1:eml('ROUGE-060','BUD2'),2:eml('ROUGE-059','MAIN1')}
        cfg=self.config()
        self.assertEqual(mail_sync.sync_once(self.store,cfg,Mailbox,NOW),2)
        mail_v1.Router(self.store).route_pending()
        for ident,code in [('owner','MAIN1'),(friend,'BUD2')]:
            mid,msg=self.store.pending(ident)[0];self.assertEqual(msg['code'],code)
            self.assertEqual(mail_v1.reconcile(self.store.root_for(ident),msg),'applied')
            self.store.finish_mail(mid,'applied')
            self.assertEqual(booking_history.read_code(self.store.root_for(ident),DAY),code)
        self.assertEqual(mail_sync.sync_once(accounts.Store(self.root),cfg,Mailbox,NOW),0)
        self.assertEqual(self.store.counts(),{'applied':2})
    def test_legacy_pending_router_independent_of_ingestion(self):
        friend=self.store.save('','Ami','',raw('friend',159821,mode='idle'))
        guard(self.store.root_for(friend),day=DAY,state='confirmed',seat=159821,start='08:30',end='13:00')
        p,_=mail_sync.parse_mime(eml('ROUGE-060'),False,libraries.DEFAULT,None)
        self.store.enqueue(None,p,source='ha_event') # pre-migration accepted message
        mail_v1.Router(self.store).route_pending()
        self.assertEqual(len(self.store.pending(friend)),1)
    def test_only_direct_controls_and_no_app_password_echo(self):
        self.config();self.coord.mail_sync=Mock(phase='ready')
        settings=dashboard_v1.render(self.store,self.coord,'owner','settings','csrf').decode()
        diag=dashboard_v1.render(self.store,self.coord,'owner','diagnostics','csrf').decode()
        for text in (settings,diag):
            self.assertNotIn('abcdefghijklmnop',text)
            self.assertNotIn('name="imap_enabled"',text)
            self.assertNotIn('name="entry"',text)
            self.assertIn('Synchroniser les mails',text)
        self.assertIn('Lecture IMAP opérationnelle',diag)
        self.assertEqual(dashboard_v1.mutate(self.store,self.coord,{'action':'mail_sync_now','account':'owner'}),('owner','diagnostics'))
        self.coord.mail_sync.request.assert_called_once()
    def test_manual_sync_disabled_rejected(self):
        self.coord.mail_sync=Mock()
        with self.assertRaisesRegex(ValueError,'mail_sync_disabled'):dashboard_v1.mutate(self.store,self.coord,{'action':'mail_sync_now','account':'owner'})
        self.coord.mail_sync.request.assert_not_called()
    def test_update_mail_settings_preserves_password(self):
        self.config();self.coord.mail_sync=Mock()
        dashboard_v1.mutate(self.store,self.coord,dict(action='mail_sync',account='owner',enabled='1',email='example@gmail.com',folder='Bookit',password=''))
        self.assertEqual(self.store.mail_sync_config()['password'],'abcdefghijklmnop')
        self.assertEqual(self.store.setting('mail_forwarded'),'off')
        self.coord.mail_sync.request.assert_called_once()
    def test_configured_opening_quiet_window(self):
        for hh,mm,ss,expected in [(21,26,59,False),(21,27,0,True),(21,30,0,True),(21,31,0,False)]:
            now=NOW.replace(hour=hh,minute=mm,second=ss)
            self.assertEqual(mail_sync.quiet(now,'21:30:00'),expected)
    def test_successful_booking_wakes_direct_mail(self):
        service=Mock();self.coord.mail_sync=service
        self.coord.launch('owner','booking',accounts.validate(self.store.list()[0]['raw']),NOW)
        self.coord.pool.calls[0][1].set_result('confirmed')
        self.coord.tick(NOW)
        service.request.assert_called_once()
    def test_read_only_form_select_and_no_legacy_listener(self):
        self.assertFalse(hasattr(mail_import,'Listener'))
        self.assertFalse(hasattr(mail_v1,'Listener'))
        self.assertFalse(hasattr(mail_import,'subscribe'))
        self.assertNotIn('websocket-client',(Path(__file__).parent.parent/'requirements.txt').read_text())
