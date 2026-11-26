"""Expected amounts are isolated regression oracles, never recogniser inputs."""
import copy,csv,io,json,sys,tempfile,unittest,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from autonomy.variants import attach,build_group,spans,attributes
from autonomy.ledger import analyse_page
from test_autonomy import FIXTURE_SEED
from autonomy.common import atomic,read,digest


def synthetic(rows,name='Generic Article',starting=None):
    desc={'id':'d','text':name,'box':[0,0,500,500],
          'reading_rows':[{'text':name,'box':[10,10,300,35],'text_ids':['title']}]+[
              {'text':text,'box':[10,60+i*60,500,105+i*60],'text_ids':['line'+str(i)]} for i,text in enumerate(rows)]}
    prices=[]
    for i,row in enumerate(desc['reading_rows'][1:]):
        for j,m in enumerate(spans(row['text'])):
            if m['role'] not in ('sale_price','old_price'):continue
            # Independent precise amount positions; source row is kept too.
            box=[200+j*130,row['box'][1]+3,290+j*130,row['box'][3]-3]
            prices.append({'id':f'p{i}-{j}','value_cents':m['value_cents'],'role':m['role'],'box':box,'status':'auto_validated',
                           'readings':[{'line_text':row['text'],'box':row['box'],'score':.99,'engine':'ppocr','line_id':row['text_ids'][0]}]})
    if starting is not None:prices.append({'id':'start','value_cents':starting,'role':'sale_price','qualifier':'ab',
                                         'box':[600,10,800,50],'raw':str(starting),'readings':[],'status':'auto_validated'})
    return desc,prices,{'description_id':'d','price_ids':[p['id'] for p in prices]}


class RealReport(unittest.TestCase):
 """Archived JSON regression only; the runtime package has no old seed."""
 @classmethod
 def setUpClass(cls):
  original=read(FIXTURE_SEED/'observations.json');baseline=read(FIXTURE_SEED/'baseline.json')
  pages=[attach(analyse_page(p,b,read(FIXTURE_SEED/'ocr-merged'/f'seite-{i}.json')['lines']))
         for i,(p,b) in enumerate(zip(original['pages'],baseline['pages']),1)]
  cls.report={'pages':pages};cls.page=pages[1]
 def test_three_pan_sizes_have_own_offer_and_uvp(self):
  g=next(r['variant_group'] for r in self.page['rows'] if r['description_id']=='s2-d06')
  self.assertEqual([(v['attributes'][0]['value'],v['sale_price_cents'],v['reference_price_cents']) for v in g['variants']],
                   [('20',2499,5299),('24',2799,5899),('28',2999,6499)])
  self.assertTrue(all(v['sale_price_ids'] and v['reference_price_ids'] for v in g['variants']))
  for v in g['variants']:
   if v['status']!='auto_validated':self.assertTrue(v['checks'])
 def test_starting_badge_is_not_a_fourth_variant(self):
  g=next(r['variant_group'] for r in self.page['rows'] if r['description_id']=='s2-d06')
  self.assertEqual(len(g['variants']),3);self.assertEqual(g['starting_prices'][0]['value_cents'],2499)
  self.assertFalse(any(p['price_id'] in v['sale_price_ids'] for p in g['starting_prices'] for v in g['variants']))
 def test_three_named_article_types_and_volumes(self):
  g=next(r['variant_group'] for r in self.page['rows'] if r['description_id']=='s2-d07')
  self.assertEqual([v['sale_price_cents'] for v in g['variants']],[999,1299,1499])
  self.assertEqual([v['attributes'][0]['value'] for v in g['variants']],['400','1.3','2.5'])
  for name,v in zip(['Sauciere','Isolierkanne','Thermoschüssel'],g['variants']):self.assertIn(name,v['label'])
 def test_two_499_articles_are_separate(self):
  g=next(r['variant_group'] for r in self.page['rows'] if r['description_id']=='s2-d08')
  self.assertEqual([v['sale_price_cents'] for v in g['variants']],[499,499,999])
  self.assertIn('Deko-Obstschale',g['variants'][0]['label']);self.assertIn('Tablett',g['variants'][1]['label'])
  self.assertNotEqual(g['variants'][0]['id'],g['variants'][1]['id'])
  self.assertIn('Etagere',g['variants'][2]['label'])
 def test_app_and_normal_price_are_not_variants(self):
  self.assertEqual(attach(self.report['pages'][0])['variant_coverage']['variants'],0)
 def test_unit_price_ranges_do_not_create_variants(self):
  self.assertEqual(attach(self.report['pages'][5])['variant_coverage']['variants'],0)
 def test_all_nine_variants_have_line_evidence(self):
  coverage=self.page['variant_coverage']
  self.assertEqual((coverage['groups'],coverage['variants']),(3,9))
  self.assertEqual(coverage['validated']+coverage['pending'],9)
  for g in self.page['variant_groups']:
   for v in g['variants']:
    self.assertTrue(v['evidence']);self.assertTrue(all(e['sale_span'] for e in v['evidence']))


class GenericRules(unittest.TestCase):
 def test_unseen_sizes_and_prices_work_without_product_rule(self):
  d,p,r=synthetic(['Ø ca. 13 cm, je Stück 7.45, UVP 11.95','Ø ca. 31 cm, je Stück 18.70, UVP 40.20'])
  g=build_group(d,p,r);self.assertEqual([(v['sale_price_cents'],v['reference_price_cents']) for v in g['variants']],[(745,1195),(1870,4020)])
 def test_reference_prices_are_not_sorted_and_zipped(self):
  d,p,r=synthetic(['Ø 16 cm, je Stück 10.00, UVP 99.00','Ø 18 cm, je Stück 20.00, UVP 30.00'])
  g=build_group(d,p,r);self.assertEqual([v['reference_price_cents'] for v in g['variants']],[9900,3000])
 def test_same_sale_price_keeps_both_sizes(self):
  d,p,r=synthetic(['Ø 7 cm, je Stück 3.49','Ø 9 cm, je Stück 3.49'])
  self.assertEqual(len(build_group(d,p,r)['variants']),2)
 def test_reference_does_not_cross_into_next_variant_in_same_row(self):
  d,p,r=synthetic(['Ø 13 cm, je Stück 7.45; Ø 31 cm, je Stück 18.70, UVP 40.20'])
  g=build_group(d,p,r)
  self.assertEqual([(v['sale_price_cents'],v['reference_price_cents']) for v in g['variants']],[(745,None),(1870,4020)])
 def test_same_row_same_price_can_have_two_different_sizes(self):
  d,p,r=synthetic(['Ø 13 cm, je Stück 7.45; Ø 31 cm, je Stück 7.45'])
  self.assertEqual(len(build_group(d,p,r)['variants']),2)
 def test_starting_price_mismatch_is_open(self):
  d,p,r=synthetic(['Ø 7 cm, je Stück 3.49','Ø 9 cm, je Stück 4.49'],starting=299)
  g=build_group(d,p,r);self.assertEqual(g['status'],'pending');self.assertIn('starting_price_does_not_match_printed_variant_prices',g['checks'])
 def test_disagreeing_reference_is_not_silently_chosen(self):
  d,p,r=synthetic(['Ø 7 cm, je Stück 3.49, UVP 8.99','Ø 9 cm, je Stück 4.49, UVP 9.99'])
  p.append({'id':'bad-ref','value_cents':899,'role':'old_price','box':[330,63,420,102],'status':'pending','readings':[
      {'line_text':'Ø 7 cm, je Stück 3.49, UVP 7.99','box':[10,60,500,105],'score':.95,'engine':'ppocr','line_id':'wrong'}]})
  g=build_group(d,p,r);self.assertEqual(g['variants'][0]['status'],'pending')
 def test_repeated_ocr_views_do_not_multiply_variants(self):
  d,p,r=synthetic(['Ø 13 cm, je Stück 7.45','Ø 31 cm, je Stück 18.70'])
  for price in p:price['readings']*=8
  self.assertEqual(len(build_group(d,p,r)['variants']),2)
 def test_no_reference_is_invented(self):
  d,p,r=synthetic(['Ø 13 cm, je Stück 7.45','Ø 31 cm, je Stück 18.70'])
  self.assertTrue(all(v['reference_price_cents'] is None for v in build_group(d,p,r)['variants']))
 def test_third_price_without_identity_remains_pending(self):
  d,p,r=synthetic(['Ø 13 cm, je Stück 7.45','Ø 31 cm, je Stück 18.70'])
  p.append({'id':'unexplained','value_cents':999,'role':'sale_price','box':[0,300,100,340],'status':'pending','readings':[]})
  self.assertIn('sale_occurrences_without_variant',build_group(d,p,r)['checks'])
 def test_only_one_printed_variant_is_not_expanded(self):
  d,p,r=synthetic(['Ø 13 cm, je Stück 7.45']);self.assertIsNone(build_group(d,p,r))
 def test_quantity_decimal_is_an_attribute(self):
  self.assertEqual(attributes('Für ca. 1,75 l Inhalt')[0]['value'],'1.75')


