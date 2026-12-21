"""Management of cancelled and pending watches, never clearing booking guards."""
from datetime import datetime,timedelta
from pathlib import Path
import tempfile,unittest,re,threading,requests
from http.server import ThreadingHTTPServer
from unittest.mock import patch
import accounts,configuration,coordinator,dashboard_v1,recovery,watch_v1,report_web
from persistence import atomic
from test_v1 import raw,FakePool,guard

NOW=datetime(2026,12,16,12,27,tzinfo=configuration.TZ)
DAY='2026-12-18'
WAVE=datetime(2026,12,18,8,30,tzinfo=configuration.TZ)

class WatchManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.store=accounts.Store(self.root);self.store.save('owner','Moi','',raw(mode='idle'))
        self.pool=FakePool();self.c=coordinator.Coordinator(self.store,self.pool)
    def tearDown(self):self.temp.cleanup()
    def cfg(self):return accounts.validate(self.store.list()[0]['raw'])
    def create(self):
        return self.c.start_watch('owner',DAY,'08:30','13:00','22:00','159821 159822',NOW)
    def render(self,tab='planning'):
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            return dashboard_v1.render(self.store,self.c,'owner',tab,'csrf',selected_day=DAY).decode()
    def old_stopped(self):
        row=self.create();row.pop('opening')
        row.update(state='finished',reason='cancelled',last_at=NOW.isoformat(),scans=1,next_at=NOW.isoformat())
        return watch_v1.write(self.root,row)
    def test_screenshot_old_stopped_watch_can_be_reactivated_or_deleted(self):
        row=self.old_stopped();html=self.render()
        self.assertIn('Surveillance arrêtée',html)
        self.assertIn('Modifier et réactiver',html)
        self.assertIn('Supprimer la surveillance',html)
        self.assertIn('159821, 159822',html)
        self.assertIn('Ancien contrôle avant le jour demandé',html)
        self.assertNotIn('Surveiller une place libre',html)
        self.assertLess(html.index('Modifier et réactiver'),html.index('Réserver maintenant'))
        self.assertIn(f'name="watch_id" value="{row["id"]}"',html)
    def test_restart_explicitly_creates_new_intent_with_old_form_values(self):
        row=self.old_stopped()
        with patch.object(coordinator,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            dashboard_v1.mutate(self.store,self.c,dict(account='owner',action='watch_restart',date=DAY,earliest='09:00',latest='13:00',end='22:00',seats='159821, 159822 159823',opening='08:00',watch_id=row['id']))
        new=watch_v1.read(self.root)
        self.assertNotEqual(row['id'],new['id'])
        self.assertEqual(new['state'],'waiting');self.assertEqual(new['scans'],0)
        self.assertEqual(new['next_at'],WAVE.isoformat())
        self.assertEqual(new['seats'],[159821,159822,159823])
        self.assertIsNone(new['last_at'])
        self.c.tick(NOW)
        self.assertEqual(len(self.pool.calls),0)
    def test_delete_stopped_removes_only_watch_and_keeps_guards_and_reports(self):
        row=self.old_stopped()
        guard(self.root,day=DAY,state='confirmed',seat=159821)
        booking=self.root/'bookings'/(DAY+'.json')
        before=booking.read_bytes()
        reports=set((self.root/'reports').glob('*.json'))
        with patch.object(coordinator,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            dashboard_v1.mutate(self.store,self.c,dict(account='owner',action='watch_delete',date=DAY,watch_id=row['id']))
        self.assertIsNone(watch_v1.read(self.root));self.assertFalse(watch_v1.path(self.root).exists())
        self.assertEqual(booking.read_bytes(),before)
        self.assertTrue(reports.issubset(set((self.root/'reports').glob('*.json'))))
        self.assertIn('supprimée du calendrier',self.render('diagnostics'))
        self.assertIn('Aucune surveillance enregistrée',self.render('diagnostics'))
    def test_delete_active_waiting_watch_and_stale_action_blocked(self):
        row=self.create()
        self.assertIn('Modifier la surveillance',self.render())
        self.assertIn('Supprimer la surveillance',self.render())
        self.c.delete_watch('owner',DAY,row['id'],NOW)
        self.assertNotIn('Supprimer la surveillance',self.render())
        self.assertIn('Surveiller une place libre',self.render())
        new=self.create()
        with self.assertRaisesRegex(ValueError,'watch_stale'):self.c.delete_watch('owner',DAY,row['id'],NOW)
        with self.assertRaisesRegex(ValueError,'watch_stale'):self.c.stop_watch('owner',DAY,NOW,watch_id=row['id'])
        with self.assertRaisesRegex(ValueError,'watch_stale'):self.c.update_watch('owner',DAY,'09:00','13:00','22:00','159821','08:00',NOW,watch_id=row['id'])
        self.assertEqual(watch_v1.read(self.root),new)
    def test_delete_waiting_linked_booking_cancels_queue_not_guard(self):
        row=watch_v1.begin(self.root,self.create(),WAVE)
        result={'id':row['id'],'scan':row['scans'],'reason':'found','seat':159821,'start':'09:00','states':[]}
        current=watch_v1.accept(self.root,self.cfg(),row,result,WAVE)
        self.assertEqual(current['state'],'booking')
        self.c.delete_watch('owner',DAY,row['id'],WAVE)
        self.assertIsNone(watch_v1.read(self.root))
        j=recovery.read(self.root/'attempts'/'instant.lock')
        self.assertEqual(j['state'],'finished');self.assertEqual(j['reason'],'cancelled')
        self.assertTrue((self.root/'attempts'/'instant.lock').exists())
    def test_restart_allowed_with_existing_booking_history(self):
        row=self.old_stopped();guard(self.root,day=DAY,state='confirmed',seat=159821)
        self.assertIn('Modifier et réactiver',self.render())
        self.assertIn('Supprimer la surveillance',self.render())
        self.c.restart_watch('owner',DAY,'09:00','13:00','22:00','159821','08:00',row['id'],NOW)
        self.assertNotEqual(watch_v1.read(self.root),row)
        self.assertTrue((self.root/'bookings'/(DAY+'.json')).exists())
    def test_http_restart_delete_and_redirect_to_same_date(self):
        row=self.old_stopped()
        server=ThreadingHTTPServer(('127.0.0.1',0),dashboard_v1.handler(self.store,self.c,'127.0.0.1'))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        base=f'http://127.0.0.1:{server.server_port}/'
        try:
            with patch.object(dashboard_v1,'datetime',wraps=datetime) as ui_clock,patch.object(coordinator,'datetime',wraps=datetime) as coord_clock:
                ui_clock.now.return_value=coord_clock.now.return_value=NOW
                html=requests.get(base,params={'tab':'planning','day':DAY},timeout=3).text
                csrf=re.search('name="csrf" value="([^"]+)"',html)[1]
                f=dict(account='owner',action='watch_restart',date=DAY,earliest='09:00',latest='13:00',end='22:00',seats='159821 159822',opening='08:00',watch_id=row['id'],csrf='wrong')
                self.assertEqual(requests.post(base,data=f,timeout=3).status_code,403)
                f['csrf']=csrf
                reply=requests.post(base,data=f,allow_redirects=False,timeout=3)
                self.assertEqual(reply.status_code,303);self.assertIn('notice=watch_restarted',reply.headers['Location']);self.assertIn('day='+DAY,reply.headers['Location'])
                new=watch_v1.read(self.root)
                f.update(action='watch_delete',watch_id=new['id'])
                reply=requests.post(base,data=f,allow_redirects=False,timeout=3)
                self.assertEqual(reply.status_code,303);self.assertIn('notice=watch_deleted',reply.headers['Location']);self.assertIn('day='+DAY,reply.headers['Location'])
                self.assertIsNone(watch_v1.read(self.root))
        finally:server.shutdown();server.server_close()
    def test_active_worker_prevents_delete_and_restart(self):
        row=self.create();self.c.tick(WAVE)
        self.assertEqual(len(self.pool.calls),1)
        self.assertNotIn('Supprimer la surveillance',self.render())
        with self.assertRaisesRegex(ValueError,'account_busy'):self.c.delete_watch('owner',DAY,row['id'],WAVE)
        self.c.stop_watch('owner',DAY,WAVE,watch_id=row['id'])
        with self.assertRaisesRegex(ValueError,'account_busy'):self.c.restart_watch('owner',DAY,'09:00','13:00','22:00','159821','08:00',row['id'],WAVE)
        self.pool.calls[0][1].set_result({'id':row['id'],'scan':1,'reason':'found','seat':159821,'start':'09:00','states':[]})
        self.c.tick(WAVE+timedelta(seconds=1))
        self.assertEqual(len(self.pool.calls),1)
        self.c.delete_watch('owner',DAY,row['id'],WAVE+timedelta(seconds=2))
        self.assertIsNone(watch_v1.read(self.root))

if __name__=='__main__':unittest.main()
