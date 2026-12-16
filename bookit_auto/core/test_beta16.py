"""Unique configured main seats, primary-first booking and shared backups."""
from datetime import datetime,timedelta
from pathlib import Path
import tempfile,unittest,threading,re,requests
from unittest.mock import patch,MagicMock
from http.server import ThreadingHTTPServer
import accounts,coordinator,dashboard_v1,configuration,haos,engine,app,job_plan,recovery
from test_v1 import raw,FakePool,guard,NOW,DAY

class PrimarySeatTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.store=accounts.Store(self.root);self.pool=FakePool()
        self.c=coordinator.Coordinator(self.store,self.pool)
    def tearDown(self):self.temp.cleanup()
    def owner(self,**kw):
        self.store.save('owner','Moi','',raw(**kw))
    def friend(self,who,seat,**kw):
        return self.store.save('',who,'',raw(who,seat,**kw))
    def test_reject_duplicate_primary_by_id_or_url_before_saving(self):
        self.owner()
        with self.assertRaisesRegex(ValueError,'duplicate_primary'):
            self.friend('Ami',159820)
        self.assertEqual(len(self.store.list()),1)
        friend=self.friend('Ami',159821)
        with self.assertRaisesRegex(ValueError,'duplicate_primary'):
            self.store.save(friend,'Ami','',raw('Ami',seat_url='https://bookit.lib.uliege.be/seat/159820'))
        self.assertEqual(next(a for a in self.store.list() if a['id']==friend)['raw']['seat_url'],'159821')
        with self.assertRaisesRegex(ValueError,'duplicate_primary'):
            self.store.save('owner','Moi','',raw(seat=159821))
    def test_four_accounts_same_backup_pool_distinct_primary_all_parallel(self):
        primaries=list(range(159820,159824));backups=list(range(159824,159855))
        self.owner(favorites=[str(s) for s in primaries[1:]+backups])
        for seat,label in zip(primaries[1:],('Ami A','Ami B','Ami C')):
            self.friend(label,seat,favorites=[str(s) for s in primaries+backups if s!=seat])
        self.c.tick(NOW)
        calls=[args for args,_ in self.pool.calls if args[1]=='booking']
        self.assertEqual(len(calls),4)
        self.assertEqual([x[2]['ids']['seat_id'] for x in calls],primaries)
        self.assertEqual(calls[0][2]['candidate_seats'],(primaries[0],*backups))
        for args,seat in zip(calls[1:],primaries[1:]):
            self.assertEqual(args[2]['candidate_seats'],(seat,))
        self.assertEqual(len(self.c.active),4)
    def test_shared_backup_reconsidered_if_principal_occupied(self):
        self.owner(favorites=['159822'])
        friend=self.friend('Ami',159821,favorites=['159822'])
        self.c.tick(NOW)
        args,f=self.pool.calls[1];cfg=args[2]
        self.assertEqual(cfg['candidate_seats'],(159821,))
        self.assertEqual(cfg['dispatch_diagnostic']['excluded_local_seats'],[159822])
        journal=recovery.read(Path(cfg['recovery_path']))
        self.assertEqual(journal['intent']['seats'],[159821,159822])
        events=[{'test':'candidate_result','seat_id':159821,'result':'occupied'},{'test':'booking','result':'requested_interval_unavailable'}]
        outcome=haos.cycle_outcome(events,self.store.root_for(friend),datetime.fromisoformat(DAY).date(),journal['intent']['seats'])
        self.assertEqual(outcome,'availability_unverified')
        self.assertEqual(haos.cycle_outcome(events,self.store.root_for(friend),datetime.fromisoformat(DAY).date(),[159821]),'occupied')
        guard(self.root,state='confirmed',seat=159820)
        self.pool.calls[0][1].set_result('confirmed');f.set_result(outcome)
        self.c.tick(NOW+timedelta(seconds=1))
        self.c.tick(NOW+timedelta(seconds=31))
        self.assertEqual(len(self.pool.calls),3)
        self.assertEqual(self.pool.calls[2][0][2]['candidate_seats'],(159821,159822))
    def test_backup_main_of_friend_not_due_is_available(self):
        self.owner(favorites=['159821'])
        self.friend('Ami',159821,mode='idle')
        self.c.tick(NOW)
        self.assertEqual(self.pool.calls[0][0][2]['candidate_seats'],(159820,159821))
    def test_non_overlapping_intervals_do_not_exclude_others_primaries(self):
        self.owner(start='08:00',end='12:00',favorites=['159821'])
        self.friend('Ami',159821,start='12:00',end='16:00',favorites=['159820'])
        self.c.tick(NOW)
        self.assertEqual(self.pool.calls[0][0][2]['candidate_seats'],(159820,159821))
        self.assertEqual(self.pool.calls[1][0][2]['candidate_seats'],(159821,159820))
    def test_legacy_duplicate_warns_and_lower_priority_automatic_is_blocked(self):
        self.owner();friend=self.friend('Ami',159821)
        # Reproduce an existing encrypted row created before uniqueness enforcement.
        with self.store.connect() as c:
            c.execute('UPDATE accounts SET config=? WHERE id=?',(self.store.encrypt(raw('Ami',159820,favorites=['159821'])),friend))
        self.c.tick(NOW)
        self.assertEqual(len(self.pool.calls),1)
        self.assertEqual(self.c.results[friend],'duplicate_primary')
        self.assertFalse(list((self.store.root_for(friend)/'attempts').glob('*.lock')))
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            html=dashboard_v1.render(self.store,self.c,friend,'home','csrf').decode()
        self.assertIn('Place principale en double : 159820',html)
        self.assertIn('Planning automatique bloqué pour : Ami',html)
        self.store.save(friend,'Ami','',raw('Ami',159821))
        self.c.tick(NOW+timedelta(seconds=1))
        self.assertEqual(len(self.pool.calls),2)
        self.assertEqual(self.pool.calls[1][0][2]['ids']['seat_id'],159821)
    def test_duplicate_primary_visible_http_validation_and_new_account_field(self):
        self.owner()
        server=ThreadingHTTPServer(('127.0.0.1',0),dashboard_v1.handler(self.store,self.c,'127.0.0.1'))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        base=f'http://127.0.0.1:{server.server_port}/'
        try:
            html=requests.get(base,params={'tab':'accounts'},timeout=3).text
            self.assertIn('Place principale (ID ou lien, unique)',html)
            csrf=re.search('name="csrf" value="([^"]+)"',html)[1]
            form=dict(action='identity',account='',username='ami',password='dummy',label='Ami',email='',seat_url='159820',csrf=csrf)
            reply=requests.post(base,data=form,allow_redirects=False,timeout=3)
            self.assertEqual(reply.status_code,303);self.assertIn('notice=duplicate_primary',reply.headers['Location'])
            self.assertEqual(len(self.store.list()),1)
            reply=requests.get(base,params={'tab':'accounts','notice':'duplicate_primary'},timeout=3)
            self.assertIn('Cette place principale est déjà affectée',reply.text)
            form['seat_url']='159821'
            self.assertEqual(requests.post(base,data=form,allow_redirects=False,timeout=3).status_code,303)
            self.assertEqual(len(self.store.list()),2)
        finally:server.shutdown();server.server_close()
    def test_opening_only_discovers_primary_when_available_even_with_many_favorites(self):
        cfg=accounts.validate(raw(favorites=[str(s) for s in range(159821,159852)]))
        opening=NOW.replace(hour=21,minute=0,second=0)
        start=datetime.fromisoformat(DAY+'T08:00');end=datetime.fromisoformat(DAY+'T22:00')
        events=[];seat={'seat_id':159820,'eid':10407,'gid':2839,'lid':878}
        # Fixed simulated opening and a full available primary, no Bookit network.
        with patch.object(haos.diag,'MemoryClient'),patch.object(haos.diag,'attach_trace'),patch.object(haos,'prepare_login',return_value=(MagicMock(),None)),patch.object(haos,'is_signed_in',return_value=True),patch.object(haos.diag,'BookitDryRun'),patch.object(haos.Cache,'save',return_value=0),patch.object(haos,'discover_seat',return_value=seat) as discover,patch.object(haos.scheduling,'wait_open',return_value=True),patch.object(haos,'choose_interval',return_value=({},start,end)) as grid,patch.object(engine,'prepare'),patch.object(engine,'auth_start'),patch.object(app,'auth'),patch.object(engine,'checkout_data'),patch.object(haos.reservation,'submit_once') as submit,patch.object(haos,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW
            haos.perform(cfg,self.root,events,NOW,True,opening)
        self.assertEqual(discover.call_count,1);self.assertEqual(discover.call_args.args[0],159820)
        self.assertEqual(grid.call_count,1);self.assertEqual(grid.call_args.args[0]['ids']['seat_id'],159820)
        self.assertEqual(grid.call_args.args[-1],opening)
        submit.assert_called_once()

if __name__=='__main__':unittest.main()
