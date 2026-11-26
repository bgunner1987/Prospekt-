import json,sys,unittest
import copy
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_jetson as fixtures
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'jetson'))
import retry_worker as retry
from common import atomic,read,digest


class RetryProtocol(unittest.TestCase):
 def setUp(self):
  fixtures.JetsonProtocol.setUp(self)
  task={'id':'s1-v-'+'a'*20,'page_id':'s1','page_index':1,'original':'seite-1.jpg',
        'source_sha256':digest((self.app/'seite-1.jpg').read_bytes()),'box':[10,20,800,1000],
        'focus_boxes':[[200,300,500,500]],'targets':['synthetic-id'],'description_id':'d1'}
  atomic(self.app/'vision-plan.json',{'tasks':[task]})
  self.extra=[patch.object(retry,'APP',self.app),patch.object(retry,'OUT',self.out)]
  for p in self.extra:p.start()
  self.original_request=retry.h.monitored_request.side_effect
  def request(*args):
   payload=args[5]
   if 'prices' not in payload.get('format',{}).get('properties',{}):return self.original_request(*args)
   self.network.append(payload)
   raw={'prices':[{'raw':'1.29','role':'sale_price','bbox':[200,300,600,600],'description':'Synthetic Test'}],'unclear':False}
   return {'message':{'content':json.dumps(raw)},'done_reason':'stop'},6000,{'size_vram':1}
  retry.h.monitored_request.side_effect=request
 def tearDown(self):
  for p in reversed(self.extra):p.stop()
  fixtures.JetsonProtocol.tearDown(self)
 def test_unmasked_two_model_pass_and_resume(self):
  retry.run();s=read(self.statefile);self.assertEqual(s['status'],'done',s)
  rows=read(self.out/'bericht.json')['observations'];self.assertEqual(len(rows),2)
  self.assertEqual({r['model_family'] for r in rows},{'qwen','gemma'})
  self.assertTrue(all(r['prices'][0]['value_cents']==129 for r in rows))
  self.assertTrue(all('1.29' not in p['messages'][1]['content'] for p in self.network if 'prices' in p.get('format',{}).get('properties',{})))
  before=len(self.network);s['status']='paused';atomic(self.statefile,s);retry.run();self.assertEqual(len(self.network),before)
 def test_no_gpu_during_night(self):
  self.schedule.voice_allowed=lambda:False;retry.run()
  self.assertEqual(read(self.statefile)['status'],'paused');self.assertEqual(self.network,[])
 def test_bad_json_is_not_retried_forever(self):
  original=retry.h.monitored_request.side_effect
  def invalid(*args):
   if 'prices' not in args[5].get('format',{}).get('properties',{}):return original(*args)
   self.network.append(args[5]);return {'message':{'content':'invalid'},'done_reason':'stop'},6000,{}
  retry.h.monitored_request.side_effect=invalid;retry.run()
  rows=read(self.out/'bericht.json')['observations'];self.assertEqual(len(rows),4)
  self.assertTrue(all(r['status']=='invalid_reply' for r in rows))
  before=len(self.network);s=read(self.statefile);s['status']='paused';atomic(self.statefile,s);retry.run()
  self.assertEqual(before,len(self.network))


class DisagreementChecks(unittest.TestCase):
 def rows(self):
  return [{'task_id':'task','round':0,'status':'observed','unclear':False,
           'prices':[{'value_cents':329,'role':'sale_price','box':[10,20,100,100],'description':'Printed Test Article'}]}
          for _ in range(2)]
 def test_same_amount_at_different_positions_needs_new_view(self):
  rows=self.rows();rows[1]['prices'][0]['box']=[200,20,300,100]
  self.assertTrue(retry.disputed({'id':'task','kind':'price'},rows))
 def test_conflicting_article_text_needs_new_view(self):
  rows=self.rows();rows[1]['prices'][0]['description']='Unrelated Other Product'
  self.assertTrue(retry.disputed({'id':'task','kind':'association'},rows))
 def test_missing_article_text_needs_new_view_for_association(self):
  rows=self.rows();rows[0]['prices'][0]['description']=''
  self.assertTrue(retry.disputed({'id':'task','kind':'association'},rows))


if __name__=='__main__':
 import unittest
 unittest.main()
