"""Offline regression tests for per-day seat preferences and observed refusal semantics."""
import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime,date,time,timedelta
from unittest.mock import patch, Mock
import requests
import accounts, app, booking_history, calendar_v1, configuration, coordinator, dashboard_v1, haos, job_plan, recovery, report_web, reservation, scheduling, watch_v1
from test_v1 import FakePool,raw,guard
from test_beta21 import response

NOW=datetime(2026,12,21,20,59,40,tzinfo=configuration.TZ)
DAY=NOW.date()+timedelta(days=4)
DS=DAY.isoformat()
SEATS=(159822,159824,159823)
NORMAL=(159820,159825)

class DateSeats(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=accounts.Store(self.root)
        self.raw=raw(favorites=[NORMAL[1]],friday=True,date_seats={DS:list(SEATS)})
        self.store.save('owner','Moi','',self.raw)
        self.coord=coordinator.Coordinator(self.store,FakePool())
    def cfg(self):
        return accounts.validate(self.store.list()[0]['raw'])
    def test_persistence_order_and_no_mutation(self):
        self.store=accounts.Store(self.root)
        cfg=self.cfg();derived=configuration.for_day(DAY,cfg)
        self.assertEqual(configuration.seats_for(DAY,cfg),SEATS)
        self.assertEqual(configuration.seats_for(DAY+timedelta(days=7),cfg),NORMAL)
        self.assertEqual(derived['ids']['seat_id'],SEATS[0])
        self.assertEqual(cfg['ids']['seat_id'],NORMAL[0])
        self.assertEqual(configuration.interval_for(DAY,derived),configuration.interval_for(DAY,cfg))
    def test_dispatch_and_recovery(self):
        cfg=self.cfg()
        self.coord.tick(NOW)
        args,_=self.coord.pool.calls[0]
        self.assertEqual(args[2]['candidate_seats'],SEATS)
        opening=args[5]
        path=scheduling.guard(self.root,opening)
        journal=recovery.read(path)
        self.assertEqual(journal['intent']['seats'],list(SEATS))
        recovery.finish(path,self.root,'temporary_error',NOW)
        planned,_,_,_=recovery.pending(cfg,self.root,NOW+timedelta(seconds=30))
        self.assertEqual(configuration.seats_for(DAY,planned),SEATS)
        filtered=coordinator.candidate_filter(planned,opening,[(DS,'08:00','22:00',{SEATS[0]})])
        self.assertEqual(configuration.for_day(DAY,filtered)['candidate_seats'],SEATS[1:])
    def test_previous_booking_of_unrelated_seat(self):
        cfg=self.cfg();opening=scheduling.opening_on(NOW.date(),cfg['trigger'],configuration.TZ)
        guard(self.root,day=DS,state='confirmed',seat=NORMAL[0])
        self.assertFalse(scheduling.blocked(self.root,opening,cfg))
        guard(self.root,day=DS,state='confirmed',seat=SEATS[0])
        self.assertTrue(scheduling.blocked(self.root,opening,cfg))
    def test_manual_and_watch_defaults_and_explicit(self):
        cfg=self.cfg();now=NOW+timedelta(minutes=1)
        row=recovery.queue_instant(cfg,self.root,now,DS,'08:00','12:00','')
        self.assertEqual(row['intent']['seats'],list(SEATS))
        recovery.cancel_instant(self.root,now,DS)
        row=recovery.queue_instant(cfg,self.root,now,DS,'08:00','12:00','159826')
        self.assertEqual(row['intent']['seats'],[159826])
        self.assertEqual(configuration.for_day(DAY,recovery.instant_configuration(cfg,row['intent']))['candidate_seats'],(159826,))
        params=watch_v1.validate_parameters(self.root,cfg,now,DS,'08:30','09:00','12:00','','08:00')
        self.assertEqual(params['seats'],list(SEATS))
        params=watch_v1.validate_parameters(self.root,cfg,now,DS,'08:30','09:00','12:00','159826','08:00')
        self.assertEqual(params['seats'],[159826])
    def test_legacy_job_explicit_seats(self):
        cfg=accounts.validate({**self.raw,'scheduled_jobs':[dict(at='2026-12-21T21:00:00',date=DS,start='08:00',end='12:00',seats='159826 159827')]})
        self.assertEqual(configuration.seats_for(DAY,job_plan.configuration(cfg,cfg['jobs'][0])),(159826,159827))
    def test_duplicate_primary_conflict_only_overlapping(self):
        today=datetime.now(configuration.TZ).date()
        day=today+timedelta(days=7-today.weekday()+4)
        ds=day.isoformat()
        a=raw(date_seats={ds:[159822]},date_overrides={ds:{'start':'08:00','end':'12:00'}})
        b=raw('friend',159822,date_overrides={ds:{'start':'10:00','end':'14:00'}})
        self.store.save('owner','Moi','',a)
        with self.assertRaisesRegex(ValueError,'duplicate_day_primary'):self.store.save('','Ami','',b)
        b['date_overrides'][ds]['start']='12:00'
        self.store.save('','Ami','',b)
    def test_invalid_override_values(self):
        for value in ([],[159822,159822],['159822 159823'],['https://evil.invalid/seat/123'],list(range(1,102))):
            with self.subTest(value=value),self.assertRaises(ValueError):accounts.validate({**self.raw,'date_seats':{DS:value}})
    def test_calendar_edit_and_reset(self):
        with patch.object(dashboard_v1,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW-timedelta(days=1)
            html=dashboard_v1.render(self.store,self.coord,'owner','planning','csrf',selected_day=DS).decode()
            self.assertIn('Places pour ce jour',html)
            self.assertIn('159822, 159824, 159823',html)
            f=dict(action='calendar_seats_save',account='owner',date=DS,seats='159826, 159827')
            self.assertEqual(dashboard_v1.mutate(self.store,self.coord,f),('owner','planning'))
            self.assertEqual(configuration.seats_for(DAY,self.cfg()),(159826,159827))
            dashboard_v1.mutate(self.store,self.coord,{**f,'action':'calendar_seats_reset'})
            self.assertEqual(configuration.seats_for(DAY,self.cfg()),NORMAL)
        self.assertFalse(calendar_v1.seats_editable(DAY,self.cfg(),NOW))
    def test_status_projects_date_preference(self):
        with patch.object(haos,'datetime',wraps=datetime) as clk:
            clk.now.return_value=NOW-timedelta(minutes=1)
            plan=next(p for p in haos.public_status(self.cfg(),self.root)['plans'] if p['target']==DS)
        self.assertEqual(plan['seats'],list(SEATS))

class RefusalTests(unittest.TestCase):
    def setUp(self):
        for name,value in (('IDS',dict(app.IDS)),('SEAT',app.SEAT),('FIXED_PATHS',set(app.FIXED_PATHS))):
            ctx=patch.object(app,name,value);ctx.start();self.addCleanup(ctx.stop)
    def test_server_overlap_business_refusal(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);app.select_seat(159820)
            s=Mock();s.request.return_value=response('<p>ROUGE-062: Les réservations simultanées ne sont pas autorisées :  vous avez déjà une autre réservation en parallèle à ce créneau.</p>',500)
            events=[]
            reservation.submit_once(s,DAY,time(9),time(12),[('session','1'),('returnUrl','/seat/159820'),('logoutUrl','logout')],events,ask=lambda _: 'RESERVER',directory=root/'bookings')
            self.assertEqual(events[-1]['reason'],'overlapping_reservation')
            self.assertEqual(haos.cycle_outcome(events,root,DAY),'refused')
            row=json.loads(next((root/'bookings').glob('*.json')).read_text())
            self.assertEqual(row['state'],'refused')
            self.assertEqual(row['refusal_reason'],'overlapping_reservation')
            self.assertIn('créneau chevauchant',report_web.summarize({'events':events+[{'test':'cycle_result','state':'finished','reason':'refused'}],'complete':True})['label'])
            self.assertEqual(s.request.call_count,1)
    def test_other_http_500_remains_unknown(self):
        self.assertFalse(reservation.overlap_refusal(response('<p>Internal error</p>',500)))
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);app.select_seat(159820)
            s=Mock();s.request.return_value=response('<p>Internal error</p>',500)
            events=[]
            reservation.submit_once(s,DAY,time(9),time(12),[('session','1'),('returnUrl','/seat/159820'),('logoutUrl','logout')],events,ask=lambda _: 'RESERVER',directory=root/'bookings')
            self.assertEqual(haos.cycle_outcome(events,root,DAY),'submission_unknown')
            self.assertEqual(s.request.call_count,1)
