"""Fresh dataset and transport boundaries; no live SSH or GPU needed."""
import io,json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
import client,util
from autonomy.common import atomic,digest


class DatasetBoundaries(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'code';self.state=Path(self.tmp.name)/'state';self.work=self.state/'work'
  self.root.mkdir();(self.work/'inputs').mkdir(parents=True)
  self.pages=[];self.fixed=[]
  for i in range(1,10):
   brand=('PENNY','REWE','EDEKA')[(i-1)//3];original=digest(brand.encode())
   image=('distinct original page '+str(i)).encode();pdf=('distinct pdf page '+str(i)).encode()
   (self.work/'inputs'/f'seite-{i}.jpg').write_bytes(image);(self.work/'inputs'/f'seite-{i}.pdf').write_bytes(pdf)
   self.pages.append({'retailer':brand,'original_pdf_sha256':original,'page':i,'file':f'seite-{i}.jpg','sha256':digest(image),'pdf_file':f'seite-{i}.pdf','pdf_sha256':digest(pdf)})
   self.fixed.append({'retailer':brand,'pdf_sha256':original,'pdf_page_1based':i})
  atomic(self.root/'quellenplan.json',{'pages':self.fixed});atomic(self.root/'testplan.json',{'models':{'a':'pinned'}})
  self.plan={'models':{'a':'pinned'},'pages':self.pages};atomic(self.work/'testplan.json',self.plan)
  self.context=patch.multiple(util,ROOT=self.root,STATE=self.state,WORK=self.work);self.context.start()
 def tearDown(self):self.context.stop();self.tmp.cleanup()
 def test_fixed_nine_pages_pass_but_changed_bytes_and_missing_page_fail(self):
  self.assertEqual(len(util.verify_dataset()['pages']),9)
  p=self.work/'inputs/seite-9.jpg';original=p.read_bytes();p.write_bytes(b'changed')
  with self.assertRaises(ValueError):util.verify_dataset()
  p.write_bytes(original);self.plan['pages']=self.pages[:-1];atomic(self.work/'testplan.json',self.plan)
  with self.assertRaises(ValueError):util.verify_dataset()
 def test_custom_uploaded_plan_is_bound_to_its_frozen_bytes(self):
  selected={'mode':'uploaded_new_sources','selection_frozen_before_inference':True,'sources':[{'retailer':b} for b in ('PENNY','REWE','EDEKA')],'pages':self.fixed}
  selected['plan_id']=digest(json.dumps(selected,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())
  path=self.state/'selected-sources-plan.json';atomic(path,selected)
  self.plan['source_selection']={'mode':'uploaded_new_sources','plan_id':selected['plan_id'],'selected_plan_sha256':digest(path.read_bytes())};atomic(self.work/'testplan.json',self.plan)
  self.assertEqual(len(util.verify_dataset()['pages']),9)
  selected['pages'][0]['pdf_page_1based']=999;atomic(path,selected)
  with self.assertRaises(ValueError):util.verify_dataset()
 def test_repeated_images_cannot_masquerade_as_nine_new_pages(self):
  self.pages[-1]['sha256']=self.pages[-2]['sha256'];atomic(self.work/'testplan.json',self.plan)
  with self.assertRaises(ValueError):util.verify_dataset()


class TransportBoundaries(unittest.TestCase):
 def test_package_carries_only_pages_with_tasks_and_binds_the_exact_plan(self):
  with tempfile.TemporaryDirectory() as folder:
   state=Path(folder);work=state/'work';(work/'inputs').mkdir(parents=True)
   pages=[]
   for i in range(1,10):
    name=f'seite-{i}.jpg';(work/'inputs'/name).write_bytes(str(i).encode());pages.append({'file':name})
   atomic(work/'inputs/input.json',pages);atomic(work/'testplan.json',{'pages':pages,'models':{}})
   tasks=[{'id':'s2-v-1','original':'seite-2.jpg'},{'id':'s9-v-1','original':'seite-9.jpg'}]
   atomic(state/'vision-plan.json',{'tasks':tasks});atomic(state/'cpu-ready.json',{'plan_sha256':digest((state/'vision-plan.json').read_bytes())})
   with patch.multiple(client,STATE=state,WORK=work):
    path,sha=client.package()
    self.assertEqual(digest(path.read_bytes()),sha)
    with zipfile.ZipFile(path) as z:
     manifest=json.loads(z.read('manifest.json'));self.assertIn('seite-9.jpg',manifest);self.assertIn('night.py',manifest)
     # 0.6.0: nur Seiten mit Bildmodell-Aufgaben gehen zum Jetson (RAM beim Entpacken dort).
     self.assertEqual(sorted(n for n in manifest if n.startswith('seite-')),['seite-2.jpg','seite-9.jpg'])
     self.assertEqual(len(json.loads(z.read('testplan.json'))['pages']),9)
     self.assertTrue(all(digest(z.read(n))==v for n,v in manifest.items()))
    atomic(state/'vision-plan.json',{'tasks':['changed']})
    with self.assertRaises(ValueError):client.package()
 def test_result_import_requires_job_and_all_payload_checksums(self):
  def archive(job,corrupt=False):
   payload={'status.json':json.dumps({'id':job,'status':'done'}).encode(),'bericht.json':json.dumps({'id':job,'observations':[]}).encode()}
   hashes={n:digest(b) for n,b in payload.items()}
   if corrupt:payload['bericht.json']=b'{}'
   out=io.BytesIO()
   with zipfile.ZipFile(out,'w') as z:
    for n,b in payload.items():z.writestr(n,b)
    z.writestr('Pruefsummen.json',json.dumps(hashes))
   return out.getvalue()
  with tempfile.TemporaryDirectory() as folder,patch.object(client,'STATE',Path(folder)):
   self.assertEqual(client.collected(archive('correct'),'correct')['status'],'done')
   with self.assertRaises(ValueError):client.collected(archive('other'),'correct')
   with self.assertRaises(ValueError):client.collected(archive('correct',True),'correct')
