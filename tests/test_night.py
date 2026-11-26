"""Night permissions and restoration; service/GPU operations are simulated."""
import contextlib
import copy
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'jetson'))
import night
import handoff as h
import worker as w
from common import atomic,read,digest


def fake_control(active=False):
    return types.SimpleNamespace(settings=lambda:{'enabled':True},active=lambda:active,
                                 controller_lock=contextlib.nullcontext,reconcile=Mock(),UNIT='voice-test.service')


class NightPolicy(unittest.TestCase):
    def schedule(self,when='2026-11-25T23:00:00+01:00',original=False,jobs=None,execution=None):
        self.original=types.SimpleNamespace(voice_allowed=lambda:original)
        self.control=fake_control()
        return night.NightSchedule(self.original,self.control,execution or {'overnight_authorized':True},
                                   now=lambda:datetime.fromisoformat(when),jobs=jobs or (lambda:[]))
    def test_night_requires_explicit_per_job_authorisation(self):
        original=types.SimpleNamespace(voice_allowed=lambda:False)
        self.assertIs(night.wrap(original,fake_control(),{}),original)
        self.assertIs(night.wrap(original,fake_control(),{'execution':{'overnight_authorized':False}}),original)
    def test_authorised_experiment_can_run_when_daytime_voice_window_is_closed(self):
        schedule=self.schedule();self.assertTrue(schedule.voice_allowed())
        self.assertFalse(schedule.original.voice_allowed())
    def test_default_paperless_reservation_boundaries(self):
        for clock,allowed in [('01:54',True),('01:55',False),('02:00',False),('03:00',False),('04:14',False),('04:15',True)]:
            s=self.schedule('2026-11-26T'+clock+':00+01:00')
            self.assertEqual(s.voice_allowed(),allowed,clock)
    def test_reservation_uses_berlin_timezone_not_host_utc(self):
        self.assertFalse(self.schedule('2026-11-26T01:15:00+00:00').voice_allowed())
    def test_explicit_narrower_window_cannot_shrink_required_reservation(self):
        s=self.schedule('2026-11-26T02:50:00+01:00',execution={'paperless_windows':[{'start':'02:00','end':'02:05'}]})
        self.assertFalse(s.voice_allowed())
    def test_extra_window_crossing_midnight_is_respected(self):
        s=self.schedule('2026-11-26T00:10:00+01:00',execution={'paperless_windows':[{'start':'23:45','end':'00:30'}]})
        self.assertFalse(s.voice_allowed())
    def test_known_actual_paperless_start_adds_its_own_reservation(self):
        s=self.schedule();s.original.PAPERLESS_IMPORT_TIME='05:00'
        s=night.NightSchedule(s.original,s.control,{},now=lambda:datetime.fromisoformat('2026-11-26T05:10:00+01:00'),jobs=lambda:[])
        self.assertFalse(s.voice_allowed())
    def test_running_job_outside_reserved_hours_keeps_priority(self):
        s=self.schedule(jobs=lambda:['paperless-classification.service'])
        self.assertFalse(s.voice_allowed());self.assertIn('paperless-classification.service',s.pause_reason)
    def test_unreadable_job_state_waits_instead_of_assuming_idle(self):
        def failed():raise RuntimeError('unavailable')
        s=self.schedule(jobs=failed);self.assertFalse(s.voice_allowed());self.assertIn('unavailable',s.pause_reason)
    def test_manual_shared_controller_disable_is_respected(self):
        s=self.schedule();s.control.settings=lambda:{'enabled':False}
        self.assertFalse(s.voice_allowed())
    def test_job_discovery_is_read_only_and_excludes_gateway(self):
        output='paperless-guard.service loaded active running API\njetson-paperless-import.service loaded active running import\npaperless-webserver.service loaded active running web\n'
        with patch.object(night.subprocess,'run',return_value=types.SimpleNamespace(returncode=0,stdout=output)) as run:
            self.assertEqual(night.running_paperless_jobs(),['jetson-paperless-import.service'])
        self.assertEqual(run.call_args.args[0][1],'list-units')


class VoiceHandoff(unittest.TestCase):
    def proxy(self,active=False):
        self.control=fake_control(active);self.original=types.SimpleNamespace(voice_allowed=lambda:False)
        return night.NightSchedule(self.original,self.control,{},now=lambda:datetime.fromisoformat('2026-11-25T23:00:00+01:00'),jobs=lambda:[])
    def test_scheduled_off_voice_does_not_need_to_be_started_to_run_night_test(self):
        proxy=self.proxy()
        with patch.object(h,'voice_status',return_value={'ready':False,'active':False}):
            state={};self.assertFalse(h.voice_precondition(state,object(),self.control,proxy))
        self.assertEqual(state['voice_start_condition'],'inactive-under-original-night-schedule')
    def test_active_unready_voice_is_never_treated_as_scheduled_off(self):
        proxy=self.proxy(active=True)
        with patch.object(h,'voice_status',return_value={'ready':False,'active':True}):
            with self.assertRaises(RuntimeError):h.voice_precondition({},object(),self.control,proxy)
    def test_voice_failure_in_normal_day_mode_is_not_bypassed(self):
        schedule=types.SimpleNamespace(voice_allowed=lambda:True)
        with patch.object(h,'voice_status',return_value={'ready':False}):
            with self.assertRaises(RuntimeError):h.voice_precondition({},object(),fake_control(),schedule)
    def test_ready_cuda_verified_voice_keeps_existing_handoff(self):
        proxy=self.proxy(active=True)
        with patch.object(h,'voice_status',return_value={'ready':True,'cuda_verified':True}):
            self.assertTrue(h.voice_precondition({},object(),self.control,proxy))
    def test_gpu_reservation_is_still_acquired_for_scheduled_off_voice(self):
        proxy=self.proxy();reservation=Mock(return_value=contextlib.nullcontext())
        guard=types.SimpleNamespace(reserved=reservation,SERVICES=['ollama.service','paperless-guard.service'],memory_mib=lambda:6000)
        state={'restoration':{}}
        with contextlib.ExitStack() as stack:
            with patch.object(h,'voice_status',return_value={'ready':False}),patch.object(h,'save'),patch.object(h,'event'),patch.object(h,'service') as service,patch.object(h,'production_ready'),patch.object(h,'loaded',return_value=[]),patch.object(h,'active',return_value=True),patch.object(h,'command',return_value=types.SimpleNamespace(stdout='limits')):
                h.acquire_gpu(state,guard,self.control,proxy,stack)
                self.assertTrue(state['restoration']['gpu_owned'])
                self.assertFalse(state['restoration']['voice_was_active'])
                self.assertNotIn(('stop',self.control.UNIT),[c.args for c in service.call_args_list])
                self.assertFalse(any('import' in str(c) or 'classif' in str(c) for c in service.call_args_list))
        reservation.assert_called_once()
    def test_restore_uses_original_voice_policy_not_experiment_permission(self):
        proxy=self.proxy();guard=types.SimpleNamespace(reserved=contextlib.nullcontext)
        state={'restoration':{'needed':True,'voice_stop_intent':True,'voice_was_active':False,'production_active':[]}}
        with patch.object(h,'voice_status',return_value={'ready':False}),patch.object(h,'save'),patch.object(h,'unload_or_stop'),patch.object(h,'clear_vision_override'),patch.object(h,'service'):
            self.assertTrue(h.restore(state,guard,self.control,proxy))
        self.control.reconcile.assert_not_called()
        self.assertFalse(state['restoration']['needed']);self.assertEqual(state['restoration']['outcome'],'night-schedule')
    def test_worker_window_pauses_for_paperless_and_accepts_authorised_night(self):
        proxy=self.proxy()
        with patch.object(w.time,'monotonic',return_value=100):w.window(proxy,0)
        proxy._now=lambda:datetime.fromisoformat('2026-11-26T02:30:00+01:00')
        with self.assertRaises(w.Paused):w.window(proxy,0)
    def test_recovery_timer_resumes_at_night_after_paperless_window(self):
        proxy=self.proxy()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'state.json';atomic(path,{'status':'paused','restoration':{'needed':False}})
            proxy._now=lambda:datetime.fromisoformat('2026-11-26T02:30:00+01:00')
            with patch.object(w.h,'STATE',path),patch.object(w.h,'pilot_lock',return_value=contextlib.nullcontext()),patch.object(w,'recover'),patch.object(w.h,'active',return_value=False),patch.object(w.h,'modules',return_value=(object(),self.control,proxy)),patch.object(w.h,'command') as command,patch.object(w.sys,'argv',['worker.py','tick']):
                w.main();command.assert_not_called()
                proxy._now=lambda:datetime.fromisoformat('2026-11-26T04:16:00+01:00')
                w.main();command.assert_called_once_with('/usr/bin/systemctl','start','--no-block',w.h.UNIT)


class NinePageInputs(unittest.TestCase):
    def test_nine_inputs_follow_frozen_plan_instead_of_fixed_six(self):
        import test_jetson as fixture
        harness=fixture.JetsonProtocol(methodName='test_six_pages_new_calls_then_resume_without_new_calls')
        harness.setUp()
        try:
            baseline=read(harness.app/'baseline.json')
            for index in range(7,10):
                page=copy.deepcopy(baseline['pages'][-1]);page['original']=f'seite-{index}.jpg';page['page']=index
                (harness.app/page['original']).write_bytes((harness.app/'seite-6.jpg').read_bytes())
                baseline['pages'].append(page)
            atomic(harness.app/'baseline.json',baseline)
            atomic(harness.app/'baseline-identity.json',{'sha256':digest((harness.app/'baseline.json').read_bytes())})
            atomic(harness.app/'testplan.json',{'models':w.EXPECTED,'pages':[{} for _ in range(9)]})
            harness.out.mkdir()
            pages,_=w.prepare_inputs();self.assertEqual(len(pages),9)
        finally:harness.tearDown()
