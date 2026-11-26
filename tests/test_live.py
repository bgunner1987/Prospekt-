"""Synthetic state/model metadata tests; no new OCR or inference is executed."""
import copy
import sys
import os
import tempfile
import unittest
import shutil
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from autonomy.activity import register,snapshot,process_identity
from autonomy.common import atomic,read
from autonomy.ledger import validate_vision
from autonomy.pipeline import initialize,analyse


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.state=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_old_running_text_without_worker_is_interrupted(self):
        atomic(self.state/'status.json',{'state':'running','text':'Alte Meldung','updated':100})
        self.assertEqual(snapshot(self.state,200)['state'],'interrupted')
    def test_active_process_is_verified_by_pid_and_start_time(self):
        register(self.state,'cpu')
        atomic(self.state/'status.json',{'state':'running','text':'OCR','updated':100})
        self.assertTrue(snapshot(self.state,200)['active'])
        self.assertTrue(snapshot(self.state,200)['terminal_required'])
        row=read(self.state/'process-cpu.json');row['start']='different-start-time'
        atomic(self.state/'process-cpu.json',row)
        self.assertFalse(snapshot(self.state,200)['active'])
    def test_completed_run_is_done_even_if_start_process_still_exists(self):
        register(self.state,'client')
        atomic(self.state/'complete.json',{'version':'0.6.0','outcome':'exhausted'})
        s=snapshot(self.state);self.assertEqual(s['state'],'exhausted');self.assertFalse(s['active'])
    def test_waiting_for_terminal_is_visible(self):
        register(self.state,'client')
        atomic(self.state/'status.json',{'state':'waiting_for_terminal'})
        self.assertTrue(snapshot(self.state)['terminal_required'])
    def test_disconnected_collector_waits_and_does_not_claim_inference(self):
        register(self.state,'collect')
        atomic(self.state/'status.json',{'state':'running','stage':'vision'})
        atomic(self.state/'connection-status.json',{'connected':False})
        self.assertEqual(snapshot(self.state)['state'],'connection_wait')
    def test_night_window_pause_is_waiting(self):
        register(self.state,'collect')
        atomic(self.state/'status.json',{'state':'running','stage':'vision'})
        atomic(self.state/'jetson-status.json',{'status':'paused','pause_reason':'Nachtfenster'})
        s=snapshot(self.state);self.assertEqual(s['state'],'waiting');self.assertEqual(s['text'],'Nachtfenster')
    def test_explicit_start_error_has_priority(self):
        atomic(self.state/'status.json',{'state':'error','text':'SSH fehlt'})
        self.assertEqual(snapshot(self.state)['text'],'SSH fehlt')


class VisionSafeguards(unittest.TestCase):
    def test_unverified_sale_guesses_cannot_overwrite_literal_reference(self):
        p={'id':'p','role':'old_price','box':[0,0,100,100],'value_cents':2499,'pure':True}
        observations=[{'source_sha256':'x','key':family,'model_family':family,'round':1,
                       'prices':[{'box':[0,0,100,100],'value_cents':999,'role':'sale_price','description':''}]}
                      for family in ('qwen','gemma')]
        validate_vision([p],[],observations,{'image':'x','require_model_revision_verification':True})
        self.assertEqual(p['value_cents'],2499);self.assertEqual(p['role'],'old_price')
    def test_new_release_round_zero_can_supersede_old_round_one(self):
        p={'id':'p','box':[0,0,100,100],'value_cents':99,'pure':True,'role':'unknown','role_confirmed':False,'association_confirmed':False,'amount_confirmed':False}
        observations=[]
        for ver,rnd,val in [('0.5.6',1,199),('0.6.0',0,129)]:
            for family in ('qwen','gemma'):
                observations.append({'source_sha256':'x','key':ver+family,'model_family':family,'round':rnd,'evidence_version':ver,'identity_verified':True,'purpose':'amount','roi_kind':'single_currency_token','roi_verified':True,'token_count':1,'target_ids':['p'],
                                     'prices':[{'box':[0,0,100,100],'value_cents':val,'role':'sale_price','description':''}]})
        validate_vision([p],[],observations,{'image':'x','require_model_revision_verification':True})
        self.assertEqual(p['value_cents'],129)
        self.assertFalse(p['role_confirmed']);self.assertFalse(p['association_confirmed'])


class NovelNumericEvidence(unittest.TestCase):
    def evaluate(self,families):
        from PIL import Image,ImageDraw
        from autonomy.common import digest
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'app';state=Path(folder)/'state'
            (root/'inputs').mkdir(parents=True);(root/'seed').mkdir()
            im=Image.new('RGB',(500,700),'white');draw=ImageDraw.Draw(im)
            draw.text((50,80),'Generic bottle 500 ml',fill='black');draw.text((80,200),'7.83',fill='black')
            image=root/'inputs/seite-1.jpg';im.save(image);sha=digest(image.read_bytes())
            page={'id':'s1','image':sha,'width':500,'height':700,'retailer':'TEST','printed_page':1,'objects':[],'prices':[],
                  'descriptions':[{'id':'s1-d1','text':'Generic bottle je 500 ml','box':[40,60,280,120],'text_ids':['title'],'reading_rows':[],'unit_prices':[]}]}
            atomic(root/'seed/observations.json',{'pages':[page]})
            expected={'qwen-test':'1'*64,'gemma-test':'2'*64}
            atomic(root/'testplan.json',{'models':expected})
            atomic(root/'seed/baseline.json',{'pages':[{'sha256':sha,'lines':[],'text_height':20}]})
            initialize(root,state)
            atomic(state/'vision-observations.json',{'observations':[
                {'key':family,'model_family':family,'task_id':'test-task','evidence_version':'0.6.0','round':0,'source_sha256':sha,
                 'status':'observed','model':family+'-test','model_digest':expected[family+'-test'],
                 'raw_response':'Synthetic test response '+family,'prices':[{'value_cents':783,'role':'sale_price','raw':'7.83','box':[75,180,140,225],'description':'Generic bottle'}]}
                for family in families]})
            return analyse(root,state)
    def test_one_model_does_not_invent_an_ocr_missing_price(self):
        self.assertFalse(self.evaluate(['qwen'])['pages'][0]['prices'])
    def test_two_models_on_same_new_crop_can_recover_price_missing_from_ocr(self):
        prices=self.evaluate(['qwen','gemma'])['pages'][0]['prices']
        self.assertEqual([p['value_cents'] for p in prices],[783])
