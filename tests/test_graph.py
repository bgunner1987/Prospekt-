"""Meaningful regressions for separate amount/role/owner and physical identity."""
import json,sys,tempfile,unittest,zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from autonomy.graph import prepare_containers,container_relation,physical_groups,bind_slots,finish_graph
from autonomy.ledger import inventory,expand_lines,validate_vision,relationship_score
from autonomy.pipeline import initialize,analyse,bundle,validated_observations
from autonomy.common import atomic,digest


def price(ident='p',value=199,box=None,role='sale_price',**more):
    item={'id':ident,'value_cents':value,'box':box or [300,400,400,500],'role':role,'raw':str(value),'role_confirmed':True,'amount_confirmed':True,'amount_conflict':False,'original_anchor_ids':[],'readings':[],'flags':[],'pure':True,'form':'decimal','association_confirmed':False,'role_evidence':[],'alternatives':[{'value_cents':value}]}
    item.update(more);return item


def desc(ident='d',box=None):return {'id':ident,'box':box or [50,100,300,180],'text':'Generic product family je 500 g','ad_strength':3,'quantities':[],'unit_prices':[],'reading_rows':[],'text_ids':[]}

def page():return {'id':'s1','image':'a'*64,'width':1000,'height':1000,'objects':[],'container_candidates':[]}

def observation(p,family,val=8500,purpose='amount',**extra):
    row={'key':family+'-raw','source_sha256':'a'*64,'model_family':family,'identity_verified':True,'status':'observed','purpose':purpose,'target_ids':[p['id']],'roi_kind':'single_currency_token','roi_verified':True,'token_count':1,'prices':[{'value_cents':val,'raw':str(val/100),'role':'sale_price','box':[900,900,990,990],'description':''}]}
    row.update(extra);return row


class GraphGuards(unittest.TestCase):
    def test_nested_same_glyph_preserves_lineage(self):
        a=price('main',original_anchor_ids=['anchor']);b=price('small',box=[320,420,380,480],readings=[{'engine':'qwen','source_raw_key':'raw-q','line_key':'derived'}])
        groups=physical_groups([a,b],page());self.assertEqual(len(groups),1);self.assertEqual(b['duplicate_of'],'main')
        self.assertEqual(groups[0]['lineage'][0]['kind'],'model_projection');self.assertFalse(groups[0]['lineage'][0]['counts_as_independent_ocr'])

    def test_equal_inline_variant_prices_remain_separate(self):
        reading={'line_key':'same-row','line_text':'size A 7.45; size B 7.45','amount_count':2,'engine':'ppocr'}
        a=price('a',745,readings=[dict(reading,span=[7,11])]);b=price('b',745,readings=[dict(reading,span=[20,24])])
        self.assertEqual(len(physical_groups([a,b],page())),2);self.assertNotIn('duplicate_of',b)

    def test_equal_glyph_values_in_distinct_cards_remain_separate(self):
        a=price('a',container_id='left');b=price('b',container_id='right')
        self.assertEqual(len(physical_groups([a,b],page())),2)

    def test_pdf_and_derived_model_lines_are_not_extra_ocr_families(self):
        rows=[{'id':'pp','text':'1999','box':[0,0,100,100],'engine':'ppocr','score':.99},{'id':'pdf','text':'1999','box':[0,0,100,100],'engine':'pdf_text','score':1,'counts_as_independent_ocr':False},{'id':'model','text':'1999','box':[0,0,100,100],'engine':'qwen','score':.99,'source_raw_key':'q','counts_as_independent_ocr':False}]
        prices,_=inventory(expand_lines(rows),[],'s1',20,'a'*64);self.assertFalse(prices[0]['amount_confirmed'])

    def test_unverified_stack_never_inherits_owner_confirmation(self):
        main=price('main',description_id='d',association_confirmed=True,association_basis='literal_description_token')
        other=price('old',499,[330,505,395,525],'old_price',role_confirmed=False,description_id='d')
        self.assertEqual(bind_slots([main,other],[desc()],page(),20),[]);self.assertFalse(other['association_confirmed'])

    def test_literal_reference_has_independently_measured_local_slot(self):
        main=price('main',description_id='d',association_confirmed=True,association_basis='literal_description_token');other=price('old',499,[330,505,395,525],'old_price')
        slots=bind_slots([main,other],[desc()],page(),20);self.assertTrue(other['association_confirmed']);self.assertEqual(other['description_id'],'d');self.assertEqual(slots[0]['basis'],'literal_role_plus_local_slot_geometry')

    def test_app_and_normal_slots_keep_their_roles(self):
        main=price('app',299,role='app_price',description_id='d',association_confirmed=True,association_basis='literal_description_token');normal=price('normal',399,[330,505,395,525])
        bind_slots([main,normal],[desc()],page(),20);self.assertTrue(normal['association_confirmed']);self.assertEqual((main['role'],normal['role']),('app_price','sale_price'))

    def test_cross_card_owner_is_blocked_without_dropping_price(self):
        pg=page();pg['panels']=[{'box':[0,0,450,480],'rectangularity':.99},{'box':[0,500,450,990],'rectangularity':.99}]
        upper=desc('upper');lower=desc('lower',[50,600,300,680]);a=price('a',499,role='old_price',description_id='lower',association_confirmed=True);b=price('b',box=[300,800,400,900])
        prepare_containers(pg,{},[a,b],[upper,lower]);self.assertEqual(container_relation(a,lower,pg),'different_containers')
        finish_graph(pg,[a,b],[upper,lower],physical_groups([a,b],pg),[]);self.assertFalse(a['association_confirmed']);self.assertEqual(len(pg['evidence_graph']['price_states']),2)
        self.assertGreater(relationship_score(a,upper,[upper,lower],pg,20)['score'],relationship_score(a,lower,[upper,lower],pg,20)['score'])

    def test_numeric_roi_does_not_confirm_role_or_owner(self):
        p=price(value=8509,role='unknown',role_confirmed=False,amount_confirmed=False);pg=page();pg['require_model_revision_verification']=True
        validate_vision([p],[],[observation(p,'qwen'),observation(p,'gemma')],pg)
        self.assertEqual(p['value_cents'],8500);self.assertTrue(p['amount_confirmed']);self.assertFalse(p['role_confirmed']);self.assertFalse(p['association_confirmed']);self.assertEqual(p['role'],'unknown')

    def test_conflicting_or_unverified_numeric_evidence_remains_open(self):
        for mode in ('conflict','unverified'):
            p=price(role='unknown',role_confirmed=False,amount_confirmed=False);a=observation(p,'qwen');b=observation(p,'gemma',8509 if mode=='conflict' else 8500)
            if mode=='unverified':b['identity_verified']=False
            pg=page();pg['require_model_revision_verification']=True;validate_vision([p],[],[a,b],pg);self.assertFalse(p['amount_confirmed'])

    def test_broad_number_agreement_does_not_invent_role_agreement(self):
        p=price(value=8500,role='unknown',role_confirmed=False,amount_confirmed=False);rows=[observation(p,'qwen',purpose='price'),observation(p,'gemma',purpose='price')]
        for o in rows:o['prices'][0]['box']=p['box']
        rows[0]['prices'][0]['role']='old_price';validate_vision([p],[],rows,page());self.assertTrue(p['amount_confirmed']);self.assertFalse(p['role_confirmed'])

    def test_two_raw_object_families_and_literal_words_are_required(self):
        pg=page();d=desc();obj={'id':'q','box':[50,200,300,400],'label_text':'Generic product family','identity_verified':True,'model_family':'qwen','source_raw_key':'raw-q','unclear':False};pg['objects']=[obj]
        self.assertEqual(finish_graph(pg,[],[d],[],[])[0]['status'],'proposed')
        pg['objects'].append(dict(obj,id='g',model_family='gemma',source_raw_key='raw-g'))
        links=finish_graph(pg,[],[d],[],[]);self.assertTrue(all(l['status']=='supported' for l in links));self.assertFalse(any(l['amount_confirmed'] or l['role_confirmed'] for l in links))

    def test_raw_key_duplicates_and_spoofed_family_are_not_new_votes(self):
        row={'key':'raw','model':'qwen-test','model_digest':'1'*64,'model_family':'gemma','source_sha256':'a'*64,'status':'observed','raw_response':'literal'}
        obs,audit=validated_observations([row,row],{'qwen-test':'1'*64},{'a'*64});self.assertEqual(audit['unique_raw_requests'],1);self.assertEqual(audit['duplicate_raw_rows'],1);self.assertEqual(obs[0]['model_family'],'qwen')

    def test_nine_fresh_pages_bundle_uses_data_root_and_separate_code_root(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory)/'state';work=state/'work';code=Path(directory)/'code';(work/'inputs').mkdir(parents=True);(work/'seed').mkdir();code.mkdir();pages=[];base=[]
            for index in range(1,10):
                path=work/'inputs'/f'seite-{index}.jpg';Image.new('RGB',(1000,1000),'white').save(path);sha=digest(path.read_bytes());p=page();p.update(id='s'+str(index),image=sha,retailer='TEST',printed_page=index,prices=[],descriptions=[desc('s'+str(index)+'-d')]);pages.append(p);base.append({'sha256':sha,'text_height':20,'lines':[{'id':'amount','text':'1.99','box':[300,400,400,500],'score':.99,'engine':'ppocr'}]})
            atomic(work/'seed/observations.json',{'version':'fresh','pages':pages});atomic(work/'seed/baseline.json',{'pages':base});atomic(code/'testplan.json',{'models':{}})
            initialize(work,state);report=analyse(work,state);self.assertEqual(len(report['pages']),9);self.assertTrue(all('evidence_graph' in p for p in report['pages']));self.assertFalse(report['validation']['completeness_certified'])
            with zipfile.ZipFile(bundle(state,code_root=code)) as z:
                self.assertIn('seed/observations.json',z.namelist());self.assertIn('input/seite-9.jpg',z.namelist());self.assertIn('software/testplan.json',z.namelist());self.assertEqual(len(json.loads(z.read('analysis.json'))['pages']),9)

if __name__=='__main__':unittest.main()
