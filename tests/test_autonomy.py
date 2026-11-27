"""Regression oracles are tests only; the recogniser never imports this file."""
import copy,io,json,sys,tempfile,unittest,zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
FIXTURE_SEED=Path(__file__).resolve().parent/'fixtures/seed'
sys.path.insert(0,str(ROOT))
from autonomy.common import read,atomic,digest
from autonomy.ledger import analyse_page,money_role,line_readings,expand_lines,validate_vision
from autonomy.pipeline import initialize,analyse,bundle,write_csv
from autonomy.refine import plans,tesseract_read,vision_plan
from PIL import Image

# Independently read from the supplied original images. These values never
# enter a prompt, package input, cache or recognition-module configuration.
ANCHOR_ORACLE=[
 [(349,'d01'),(699,'d03'),(279,'d07'),(375,'d08'),(399,'d12'),(549,'d14')],
 [(4999,'d02'),(2499,'d06'),(3499,'d05'),(999,'d07'),(499,'d08'),(299,'d09')],
 [],[(899,'d02'),(1999,'d01'),(1499,'d03'),(399,'d04'),(999,'d06'),(999,'d05')],
 [(149,'d01'),(99,'d04'),(169,'d02'),(149,'d03'),(99,'d08'),(399,'d06'),(399,'d07'),(169,'d13'),(249,'d12'),(249,'d14')],
 [(149,'d01'),(179,'d03'),(79,'d05'),(149,'d04'),(99,'d09'),(79,'d08'),(199,'d07')]]


class RecordedRegression(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  original=read(FIXTURE_SEED/'observations.json');baseline=read(FIXTURE_SEED/'baseline.json')
  cls.pages=[analyse_page(p,b,read(FIXTURE_SEED/'ocr-merged'/f'seite-{i}.json')['lines'])
             for i,(p,b) in enumerate(zip(original['pages'],baseline['pages']),1)]
 def test_all_35_original_anchors_keep_correct_amount_and_article(self):
  self.assertEqual(sum(len(p) for p in ANCHOR_ORACLE),35)
  for page,expected in zip(self.pages,ANCHOR_ORACLE):
   for index,(value,desc) in enumerate(expected,1):
    anchor=f'{page["id"]}-p{index:02d}'
    candidates=[p for p in page['prices'] if anchor in p['original_anchor_ids'] and not p.get('duplicate_of')]
    self.assertTrue(any(p['value_cents']==value and p.get('description_id')==page['id']+'-'+desc for p in candidates),
                    (anchor,value,desc,[(p['value_cents'],p.get('description_id')) for p in candidates]))
   self.assertFalse(page['coverage']['original_anchors_lost'])
 def test_three_app_prices_and_three_without_app_prices(self):
  rows={r['description_id']:r for r in self.pages[0]['rows']}
  for ident,app,normal in [('s1-d01',349,399),('s1-d07',279,329),('s1-d12',399,499)]:
   self.assertEqual([p['value_cents'] for p in rows[ident]['with_app']],[app])
   self.assertEqual([p['value_cents'] for p in rows[ident]['without_app']],[normal])
 def test_four_bonus_amounts_and_no_invented_purchase_price(self):
  p=self.pages[2]
  self.assertEqual(sorted(v['value_cents'] for r in p['rows'] for v in r['bonus']),[60,70,80,120])
  self.assertFalse([v for r in p['rows'] for v in r['without_app']+r['with_app']])
 def test_small_inline_prices_and_variants_are_preserved_with_honest_status(self):
  page=self.pages[1]
  for ident,expected in [('s2-d06',{2499,2799,2999}),('s2-d07',{999,1299,1499}),('s2-d08',{499,999}),('s2-d10',{499})]:
   own=[p for p in page['prices'] if p.get('description_id')==ident and p['role']=='sale_price' and not p.get('duplicate_of')]
   self.assertEqual({p['value_cents'] for p in own},expected)
   # The new guards may withhold a role/owner confirmation. Such an observed
   # amount remains visible and queued rather than being forced into approval.
   for p in own:
    if p['status']=='pending':self.assertTrue(any(o['id']==p['id'] for o in page['obligations']))
 def test_dates_not_treated_as_prices(self):
  self.assertFalse(any(p['value_cents'] in (1611,2109,301,1701) for pg in (self.pages[2],self.pages[5]) for p in pg['prices'] if p['role'] in ('sale_price','app_price')))
 def test_unit_prices_never_become_sale_prices(self):
  self.assertTrue(all(p['role']=='unit_price' for p in self.pages[0]['prices'] if p['value_cents']==1373))
  self.assertTrue(all(p['role']=='unit_price' for p in self.pages[5]['prices'] if p['value_cents']==1436))
 def test_no_quantity_required_for_a_description(self):
  self.assertIn('s4-d01',{d['id'] for d in self.pages[3]['descriptions']})
 def test_no_price_depends_on_an_object_count(self):
  original=read(FIXTURE_SEED/'observations.json')['pages'][0];base=read(FIXTURE_SEED/'baseline.json')['pages'][0]
  original['objects']=[]
  result=analyse_page(original,base,read(FIXTURE_SEED/'ocr-merged/seite-1.json')['lines'])
  self.assertEqual(result['coverage']['original_anchors_retained'],6)


class NumericContracts(unittest.TestCase):
 def test_negated_app_qualifier(self):
  s='ohne PENNY App 3.99';self.assertEqual(money_role(s,s.index('3.99'),len(s)),'sale_price')
 def test_currency_integer_not_cent_fragment(self):
  readings,_=line_readings(expand_lines([{'id':'x','text':'12€','box':[0,0,100,100],'score':.99}]),20)
  self.assertEqual(readings[0]['value_cents'],1200)
 def test_unit_price_role_is_scoped_to_own_clause(self):
  s='1 kg = 6.98) ohne PENNY App 3.99';i=s.index('3.99')
  self.assertEqual(money_role(s,i,i+4),'sale_price')
 def test_tesseract_literal_quote_does_not_consume_tsv(self):
  tsv='level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
  tsv+='5\t1\t1\t1\t1\t1\t1\t2\t10\t20\t90\t"\n'
  tsv+='5\t1\t1\t1\t2\t1\t20\t30\t80\t50\t99\t0.99\n'
  with patch('autonomy.refine.shutil.which',return_value='/usr/bin/tesseract'),patch('autonomy.refine.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=tsv.encode(),stderr=b'')):
   rows=tesseract_read(Image.new('RGB',(200,200)),{'id':'test','stage':'context','box':[0,0,200,200]})
  self.assertEqual([r['text'] for r in rows],['"','0.99'])
 def test_single_vision_guess_cannot_change_amount(self):
  p={'id':'p','box':[0,0,100,100],'value_cents':99,'pure':True}
  v={'source_sha256':'x','key':'a','model_family':'qwen','round':0,'prices':[{'box':[0,0,100,100],'value_cents':299,'role':'sale_price','description':''}]}
  validate_vision([p],[],[v],{'image':'x'});self.assertEqual(p['value_cents'],99)
 def test_verified_single_token_roi_can_resolve_amount_without_role_or_owner(self):
  p={'id':'p','box':[0,0,100,100],'value_cents':99,'pure':True,'role':'unknown','role_confirmed':False,'association_confirmed':False,'amount_confirmed':False}
  observations=[]
  for model,round_number,val in [('qwen',0,129),('gemma',0,139),('qwen',1,129),('gemma',1,129)]:
   observations.append({'source_sha256':'x','key':model+str(round_number),'model_family':model,'round':round_number,'identity_verified':True,
                        'purpose':'amount','roi_kind':'single_currency_token','roi_verified':True,'token_count':1,'target_ids':['p'],
                        'prices':[{'box':[900,900,1000,1000],'value_cents':val,'role':'unknown','description':''}]})
  validate_vision([p],[],observations,{'image':'x','require_model_revision_verification':True})
  self.assertEqual(p['value_cents'],129);self.assertTrue(p['amount_confirmed'])
  self.assertFalse(p['role_confirmed']);self.assertFalse(p['association_confirmed'])



def synthetic_work(state,page_count=9):
 state=Path(state);root=state/'work';(root/'inputs').mkdir(parents=True);(root/'seed').mkdir()
 pages=[];baseline=[]
 for index in range(1,page_count+1):
  image=root/'inputs'/f'seite-{index}.jpg';Image.new('RGB',(1000,1000),(240+index,245,250)).save(image)
  sha=digest(image.read_bytes());ident='s'+str(index)
  descriptions=[{'id':ident+'-d','text':'Generic product family je 500 g','box':[50,100,300,180],'text_ids':[],'reading_rows':[],'unit_prices':[]}]
  if index==1:descriptions.append({'id':ident+'-unpriced','text':'Other independent article je Stück','box':[650,650,850,720],'text_ids':[],'reading_rows':[],'unit_prices':[]})
  pages.append({'id':ident,'image':sha,'width':1000,'height':1000,'retailer':'TEST','printed_page':index,'objects':[],'prices':[],'descriptions':descriptions})
  baseline.append({'sha256':sha,'text_height':20,'lines':[{'id':ident+'-amount','text':'1.99','box':[300,400,400,500],'score':.99,'engine':'ppocr'}]})
 atomic(root/'seed/observations.json',{'version':'synthetic test only','pages':pages})
 atomic(root/'seed/baseline.json',{'pages':baseline})
 atomic(root/'testplan.json',{'models':{}})
 return root


class Workflow(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.state=Path(self.temp.name)/'state'
  self.root=synthetic_work(self.state);initialize(self.root,self.state)
 def tearDown(self):self.temp.cleanup()
 def test_resume_skips_completed_crop_and_uses_different_strategies(self):
  report=analyse(self.root,self.state);jobs=plans(report,'coverage');self.assertEqual(len(jobs),36)
  self.assertEqual(plans(report,'coverage',[j['key'] for j in jobs]),[])
  context=plans(report,'context');self.assertTrue(context)
  self.assertFalse({j['key'] for j in jobs}&{j['key'] for j in context})
 def test_each_unresolved_task_gets_new_model_audit(self):
  report=analyse(self.root,self.state);plan=vision_plan(report)
  ids={target for t in plan['tasks'] for target in t['targets']}
  self.assertTrue({o['id'] for p in report['pages'] for o in p['obligations']}<=ids)
  self.assertEqual(plan['max_refinement_rounds'],2)
  self.assertEqual(plan['page_count'],9)
  self.assertTrue(any(t['kind']=='object_scan' for t in plan['tasks']))
 def test_export_has_real_csv_and_all_nine_synthetic_images(self):
  analyse(self.root,self.state);dest=bundle(self.state,self.root)
  with zipfile.ZipFile(dest) as z:
   self.assertIsNone(z.testzip());self.assertIn('preisuebersicht.csv',z.namelist())
   self.assertEqual(len([n for n in z.namelist() if n.startswith('input/') and n.endswith('.jpg')]),9)
   self.assertFalse(any('ssh' in n or n.endswith('.log') for n in z.namelist()))
 def test_unknown_completeness_is_never_reported_as_100_percent(self):
  report=analyse(self.root,self.state);self.assertIsNone(report['validation']['accuracy_percentage'])
  self.assertFalse(report['validation']['completeness_certified']);self.assertFalse(report['human_review_required'])
 def test_fresh_runtime_does_not_import_archived_regression_fixture(self):
  report=analyse(self.root,self.state)
  self.assertEqual(report['source']['mode'],'fresh_page_evidence_without_old_assignments')
  self.assertEqual(report['source']['source_version'],'synthetic test only')
  self.assertEqual(report['model_evidence'],'fresh_originals_060')
  self.assertNotEqual(report['source']['seed_sha256'],digest((FIXTURE_SEED/'observations.json').read_bytes()))
 def test_csv_formula_text_is_literal(self):
  report=analyse(self.root,self.state);report['pages'][0]['rows'][0]['text']='=2+2';write_csv(self.state,report)
  self.assertIn("'=2+2",(self.state/'preisuebersicht.csv').read_text())


if __name__=='__main__':unittest.main()


class PageFailureIsolation(unittest.TestCase):
 """0.7.1: Ein Programmfehler auf einer Seite hält nicht den ganzen Lauf an."""
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.state=Path(self.temp.name)/'state'
  self.root=synthetic_work(self.state);initialize(self.root,self.state)
 def tearDown(self):self.temp.cleanup()
 def run_with(self,module,name,target_page):
  import importlib
  from unittest.mock import patch
  mod=importlib.import_module(module);original=getattr(mod,name)
  def flaky(page,*a,**k):
   if page.get('id')==target_page:raise ValueError("invalid literal for int() with base 10: '-'")
   return original(page,*a,**k)
  with patch.object(mod,name,flaky):return analyse(self.root,self.state)
 def test_failure_in_page_analysis(self):
  first=read(self.root/'seed/observations.json')['pages'][0]['id']
  report=self.run_with('autonomy.pipeline','analyse_page',first)
  self.assertEqual(len(report['pages']),9)
  self.assertEqual([e['id'] for e in report['seiten_mit_analysefehler']],[first])
  self.assertIn('analysefehler',[o['kind'] for o in report['pages'][0]['obligations']])
  self.assertTrue(any(p['prices'] for p in report['pages'][1:]),'andere Seiten normal ausgewertet')
 def test_failure_in_page_postprocessing(self):
  first=read(self.root/'seed/observations.json')['pages'][1]['id']
  report=self.run_with('autonomy.assignment','contradictions',first)
  self.assertEqual(len(report['pages']),9)
  self.assertEqual([e['id'] for e in report['seiten_mit_analysefehler']],[first])
  self.assertGreater(report['totals']['pending'],0)
