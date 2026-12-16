"""Non-destructive persistent alert acknowledgement and useful outcome labels."""
import json,tempfile,unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import accounts,coordinator,dashboard_v1,recovery,report_web,scheduling
from persistence import atomic
from test_v1 import raw,FakePool,NOW,DAY,guard

def doc(reason='occupied',manual=False,incident=False):
    events=[{'test':'run_started','target_date':DAY},{'test':'recovery_cycle','cycle':1}]
    if manual:events.append({'test':'immediate_booking','source':'manual'})
    if incident:events.append({'test':'preparation_incident','code':'network_timeout'})
    events.append({'test':'cycle_result','state':'finished','reason':reason})
    return {'mode':'schedule','complete':True,'time':NOW.isoformat(),'events':events}

class AlertTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.store=accounts.Store(self.root);self.store.save('owner','Moi','',raw())
        self.friend=self.store.save('','Ami','',raw('friend',159821))
        self.other=self.store.root_for(self.friend)
        self.coord=coordinator.Coordinator(self.store,FakePool())
        self.name='20261211T210001-abcdef12.json'
        self.new='20261211T210002-abcdef12.json'
    def tearDown(self):self.temp.cleanup()
    def report(self,root,name,d):
        atomic(root/'reports'/name,json.dumps(d).encode())
        report_web.record_incident(root,name,d)
    def alerts(self,root):
        return list(report_web.read_incidents(root,'20261204'))
    def action(self,action,**kw):
        return dashboard_v1.mutate(self.store,self.coord,{'action':action,'account':'owner',**kw})
    def page(self,tab):
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            return dashboard_v1.render(self.store,self.coord,'owner',tab,'token').decode()
    def test_manual_unavailability_is_not_error(self):
        d=doc(manual=True)
        for source in ('manual',None):
            d['events'][2]['source']=source
            s=report_web.summarize(d)
            self.assertEqual(s['kind'],'neutral');self.assertEqual(s['incidents'],[])
            self.assertIn('Créneau demandé indisponible',s['label'])
        self.assertTrue(report_web.summarize(doc())['incidents'])
        self.assertTrue(report_web.summarize(doc(manual=True,incident=True))['incidents'])
        self.assertTrue(report_web.summarize(doc('confirmed',incident=True))['incidents'])
    def test_migration_removes_only_obsolete_summary(self):
        d=doc(manual=True)
        self.report(self.root,self.name,d)
        payload=(self.root/'reports'/self.name).read_bytes()
        atomic(self.root/'incidents'/self.name,b'{"incidents":["Ancienne alerte"]}')
        atomic(self.root/'incidents'/'.indexed-v1',b'1')
        report_web.initialize_incidents(self.root)
        self.assertFalse((self.root/'incidents'/self.name).exists())
        self.assertEqual((self.root/'reports'/self.name).read_bytes(),payload)
    def test_dismiss_one_and_all_accounts_preserves_reports_and_guard(self):
        for root in (self.root,self.other):self.report(root,self.name,doc('confirmed',incident=True))
        guard(self.root)
        guard_path=self.root/'bookings'/(DAY+'.json')
        payload=guard_path.read_bytes()
        report_payload=(self.other/'reports'/self.name).read_bytes()
        self.assertIn('Effacer toutes les alertes',self.page('home'))
        self.assertIn('incident_dismiss',self.page('diagnostics'))
        self.assertEqual(self.action('incident_dismiss',incident_account=self.friend,report=self.name),('owner','diagnostics'))
        self.assertEqual(self.alerts(self.other),[]);self.assertEqual(len(self.alerts(self.root)),1)
        self.assertEqual(self.action('incidents_dismiss_all',return_tab='home'),('owner','home'))
        self.assertEqual(self.alerts(self.root),[])
        for root in (self.root,self.other):report_web.initialize_incidents(root)
        self.assertEqual(self.alerts(self.other),[])
        self.assertEqual(self.alerts(self.root),[])
        self.assertEqual(guard_path.read_bytes(),payload)
        self.assertEqual((self.other/'reports'/self.name).read_bytes(),report_payload)
        self.assertNotIn('Incidents récents',self.page('diagnostics'))
        self.assertIn(self.name,self.page('diagnostics'))
        self.assertNotIn('Effacer toutes les alertes',self.page('home'))
        self.report(self.other,self.new,doc('confirmed',incident=True))
        self.assertEqual([x[0] for x in self.alerts(self.other)],[self.new])
        self.assertIn('Effacer toutes les alertes',self.page('home'))
    def test_complete_recovery_not_repeated_but_waiting_visible(self):
        cfg=accounts.validate(self.store.list()[0]['raw'])
        opening=NOW.replace(hour=21,minute=0,second=0)
        path=scheduling.guard(self.root,opening)
        recovery.initial(path,cfg,opening,NOW)
        recovery.finish(path,self.root,'occupied',opening)
        self.assertEqual(dashboard_v1.recovery_panel(self.root,opening),'')
        path.unlink()
        recovery.initial(path,cfg,opening,NOW)
        recovery.finish(path,self.root,'temporary_error',opening)
        panel=dashboard_v1.recovery_panel(self.root,opening)
        self.assertIn('Nouvelle tentative prévue',panel)
        self.assertNotIn('cycle 1/3',panel)
    def test_invalid_report_path_and_account_rejected(self):
        with self.assertRaises(ValueError):self.action('incident_dismiss',incident_account='../../',report=self.name)
        with self.assertRaises(ValueError):self.action('incident_dismiss',incident_account='owner',report='../secret')
