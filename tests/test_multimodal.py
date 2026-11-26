"""Protocol contracts with actual crops and transforms; only inference is mocked."""
import base64
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'jetson'));sys.path.insert(0,str(ROOT/'tests'))
from PIL import Image,ImageDraw
import retry_worker as retry
from common import digest,read,atomic
from autonomy.refine import vision_plan
import test_jetson as fixtures


class ActualProtocolCrops(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name)
        self.app=self.folder/'app';self.app.mkdir();self.var=self.folder/'var';self.var.mkdir()
        self.out=self.var/'results';self.out.mkdir()
        im=Image.new('RGB',(600,800),(30,80,180));draw=ImageDraw.Draw(im)
        draw.rectangle((100,100,200,180),fill=(220,35,25))
        draw.rectangle((220,210,300,300),fill=(20,175,60))
        draw.text((110,120),'PRICE',fill='white')
        self.original=self.app/'seite-1.jpg';im.save(self.original,quality=98)
        self.sha=digest(self.original.read_bytes())
        self.state={'id':'synthetic-multimodal','restoration':{'needed':False}}
        self.model={'name':'qwen-test','digest':'sha256:synthetic-revision'}
        self.response={'tokens':['7.83'],'unclear':False};self.payloads=[]
        def request(*args):
            self.payloads.append(copy.deepcopy(args[5]))
            return {'message':{'content':json.dumps(self.response)},'done_reason':'stop',
                    'eval_count':4},4096,{'size_vram':1,'name':'synthetic'}
        self.patches=[patch.object(retry,'APP',self.app),patch.object(retry,'OUT',self.out),
                      patch.object(retry.h,'VAR',self.var),patch.object(retry.h,'save'),
                      patch.object(retry.h,'monitored_request',side_effect=request)]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()
    def task(self,kind):
        return {'id':'s1-v-'+'a'*20,'kind':kind,'original':'seite-1.jpg','source_sha256':self.sha,
                'targets':['slot-X'],'box':[50,50,350,350],'focus_boxes':[[100,100,200,180]],
                'mask_boxes':[[100,100,200,180]],'roi_kind':'single_currency_token',
                'roi_verified':True,'token_count':1,'description_id':'DO_NOT_INJECT_PRODUCT',
                'expected_value_cents':987654}
    def invoke(self,kind,round_number=0):
        task=self.task(kind);view=retry.render(task,task['box'],round_number)
        return retry.call(self.state,object(),self.model,task,view,round_number),view
    def test_object_mask_is_white_and_unmasked_product_pixels_remain(self):
        task=self.task('object_scan');view=retry.render(task,task['box'],0)
        with Image.open(self.out/view['file']) as image:
            self.assertEqual(image.size,(300,300))
            self.assertTrue(all(v>245 for v in image.getpixel((100,90))))
            r,g,b=image.getpixel((200,200));self.assertGreater(g,r+70);self.assertGreater(g,b+60)
        with Image.open(self.original) as source:
            self.assertLess(source.getpixel((150,140))[1],100,'Original pixels must not be overwritten by masking')
    def test_object_bbox_maps_to_original_pixels_and_retains_raw_provenance(self):
        self.response={'objects':[{'id':'visible-1','bbox':[100,200,700,800],'appearance':'green rounded package',
                                  'category':'package','label_text':'VISIBLE LABEL','unclear':False}],'unclear':False}
        record,view=self.invoke('object_scan')
        self.assertEqual(record['status'],'observed');self.assertEqual(record['purpose'],'objects')
        self.assertEqual(record['prices'],[]);self.assertEqual(record['objects'][0]['box'],[80,110,260,290])
        self.assertEqual(record['objects'][0]['label_text'],'VISIBLE LABEL')
        self.assertEqual(record['geometry']['sha256'],digest((self.out/view['file']).read_bytes()))
        self.assertEqual(record['prompt_sha256'],digest(retry.OBJECT_PROMPT.encode()))
        self.assertEqual(record['model_digest'],self.model['digest']);self.assertEqual(record['source_sha256'],self.sha)
        self.assertEqual(json.loads(record['raw_response']),self.response)
        transmitted=base64.b64decode(self.payloads[-1]['messages'][1]['images'][0])
        self.assertEqual(transmitted,(self.out/view['file']).read_bytes())
        self.assertEqual(read(self.var/'checkpoints-qwen'/(record['key']+'.json')),record)
    def test_amount_uses_exact_measured_roi_and_has_no_role_or_owner_invention(self):
        record,view=self.invoke('amount')
        self.assertEqual(record['purpose'],'amount');self.assertEqual(record['token_count'],1)
        self.assertFalse(record['unclear']);self.assertEqual(record['prices'][0]['value_cents'],783)
        self.assertEqual(record['prices'][0]['box'],[50,50,350,350])
        self.assertEqual(record['prices'][0]['role'],'unknown');self.assertEqual(record['prices'][0]['description'],'')
        self.assertTrue(record['roi_verified']);self.assertEqual(record['roi_kind'],'single_currency_token')
        messages=' '.join(m['content'] for m in self.payloads[-1]['messages'])
        self.assertNotIn('987654',messages);self.assertNotIn('DO_NOT_INJECT_PRODUCT',messages)
        self.assertNotIn('7.83',messages)
        fields=self.payloads[-1]['format']['properties'];self.assertEqual(set(fields),{'tokens','unclear'})
    def test_empty_unreadable_or_multiple_tokens_stay_unclear(self):
        for index,tokens in enumerate(([],['unlesbar'],['7.83','9.26'],['7.83','unlesbar'])):
            with self.subTest(tokens=tokens):
                self.response={'tokens':tokens,'unclear':False}
                task=self.task('amount');task['id']='s1-v-'+format(index,'020x')
                view=retry.render(task,task['box'],0)
                record=retry.call(self.state,object(),self.model,task,view,0)
                self.assertTrue(record['unclear'])
                self.assertEqual(record['token_count'],len(tokens))
    def test_extra_role_field_in_numeric_reply_is_rejected(self):
        self.response={'tokens':['7.83'],'unclear':False,'role':'sale_price'}
        record,_=self.invoke('amount');self.assertEqual(record['status'],'invalid_reply');self.assertTrue(record['unclear'])
    def test_compact_digits_without_decimal_are_not_guessed_into_money(self):
        self.response={'tokens':['783'],'unclear':False}
        record,_=self.invoke('amount');self.assertEqual(record['prices'],[]);self.assertTrue(record['unclear'])
    def test_same_task_resume_reuses_raw_answer_and_task_identity_separates_keys(self):
        first,view=self.invoke('amount')
        task=self.task('amount');again=retry.call(self.state,object(),self.model,task,view,0)
        self.assertEqual(first,again);self.assertEqual(len(self.payloads),1)
        task['id']='s1-v-'+'b'*20
        other=retry.call(self.state,object(),self.model,task,view,0)
        self.assertNotEqual(first['key'],other['key']);self.assertEqual(len(self.payloads),2)


class NinePagePlan(unittest.TestCase):
    def report(self):
        pages=[]
        for i in range(1,10):
            ident='s'+str(i)
            prices=[{'id':ident+'-p1','box':[600,900,680,950],'pure':True,'form':'decimal',
                     'value_cents':98765,'role':'unknown'},
                    {'id':ident+'-p2','box':[200,1100,290,1180],'pure':True,'form':'decimal',
                     'value_cents':54321,'role':'sale_price'}]
            rows=[{'id':ident+'-d1','description_id':ident+'-d1','box':[100,100,700,1000],
                   'price_ids':[ident+'-p1'],'text':'DO_NOT_INJECT_ARTICLE'},
                  {'id':ident+'-d2','description_id':ident+'-d2','box':[100,1000,500,1250],
                   'price_ids':[ident+'-p2'],'text':'ALREADY RESOLVED ARTICLE','status':'auto_validated'}]
            pages.append({'id':ident,'image':'original-sha-'+str(i),'width':1000,'height':1400,
                          'prices':prices,'rows':rows,'descriptions':[{'id':r['id'],'box':r['box'],'text':r['text']} for r in rows],
                          'obligations':[{'id':ident+'-p1','kind':'price','box':prices[0]['box'],'reasons':['amount_reading']}]})
        return {'pages':pages}
    def test_each_of_nine_pages_has_coverage_object_scans_and_all_article_contexts(self):
        report=self.report();plan=vision_plan(report)
        self.assertEqual(plan['page_count'],9);self.assertEqual(len({t['id'] for t in plan['tasks']}),len(plan['tasks']))
        for page in report['pages']:
            tasks=[t for t in plan['tasks'] if t['page_id']==page['id']]
            self.assertEqual(sum(t['kind']=='coverage' for t in tasks),2)
            objects=[t for t in tasks if t['kind']=='object_scan'];self.assertEqual(len(objects),4)
            self.assertEqual({t['description_id'] for t in tasks if t['kind']=='association'},{r['description_id'] for r in page['rows']})
            for t in objects:self.assertEqual(t['mask_boxes'],[v['box'] for v in page['prices']]+[d['box'] for d in page['descriptions']])
            for x,y in ((0,0),(999,0),(0,1399),(999,1399),(500,700)):
                self.assertTrue(any(t['kind']=='coverage' and t['box'][0]<=x<t['box'][2] and t['box'][1]<=y<t['box'][3] for t in tasks))
        serialized=json.dumps(plan)
        self.assertNotIn('DO_NOT_INJECT_ARTICLE',serialized);self.assertNotIn('value_cents',serialized)
        self.assertNotIn('98765',serialized);self.assertNotIn('54321',serialized)
    def test_isolated_amount_plan_contains_measured_roi_evidence(self):
        report=self.report();plan=vision_plan(report)
        numeric=[t for t in plan['tasks'] if t['kind']=='amount'];self.assertEqual(len(numeric),9)
        for task in numeric:
            self.assertEqual(task['box'],[600,900,680,950]);self.assertTrue(task['roi_verified'])
            self.assertEqual(task['roi_kind'],'single_currency_token');self.assertEqual(task['token_count'],1)


class NumericSecondRound(unittest.TestCase):
    def setUp(self):
        fixtures.JetsonProtocol.setUp(self)
        task={'id':'s1-v-'+'c'*20,'kind':'amount','page_id':'s1','page_index':1,'original':'seite-1.jpg',
              'source_sha256':digest((self.app/'seite-1.jpg').read_bytes()),'box':[200,300,500,500],
              'focus_boxes':[[200,300,500,500]],'targets':['numeric-slot'],'roi_kind':'single_currency_token',
              'roi_verified':True,'token_count':1,'description_id':None}
        atomic(self.app/'vision-plan.json',{'tasks':[task]})
        self.extra=[patch.object(retry,'APP',self.app),patch.object(retry,'OUT',self.out)]
        for p in self.extra:p.start()
        original=retry.h.monitored_request.side_effect;counts={}
        def request(*args):
            payload=args[5]
            if 'tokens' not in payload.get('format',{}).get('properties',{}):return original(*args)
            name=payload['model'];counts[name]=counts.get(name,0)+1
            token='1.39' if name.startswith('gemma') and counts[name]==1 else '1.29'
            return {'message':{'content':json.dumps({'tokens':[token],'unclear':False})},'done_reason':'stop'},4096,{'size_vram':1}
        retry.h.monitored_request.side_effect=request
    def tearDown(self):
        for p in reversed(self.extra):p.stop()
        fixtures.JetsonProtocol.tearDown(self)
    def test_disputed_amount_second_round_keeps_original_roi_and_raw_images(self):
        retry.run();state=read(self.statefile);self.assertEqual(state['status'],'done',state)
        rows=read(self.out/'bericht.json')['observations']
        self.assertEqual(len(rows),4);self.assertEqual({r['round'] for r in rows},{0,1})
        self.assertTrue(all(r['geometry']['box']==[200,300,500,500] for r in rows))
        self.assertTrue(all(r['purpose']=='amount' and r['roi_verified'] for r in rows))
        self.assertTrue(all(p['role']=='unknown' and p['description']=='' for r in rows for p in r['prices']))
        for r in rows:self.assertEqual(r['geometry']['sha256'],digest((self.out/r['geometry']['file']).read_bytes()))


if __name__=='__main__':unittest.main()
