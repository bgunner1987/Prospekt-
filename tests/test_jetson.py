import contextlib,hashlib,io,json,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'jetson'))
import worker as w
from common import atomic,read,digest
from PIL import Image,ImageDraw

class JetsonProtocol(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.app=self.root/'app';self.app.mkdir();self.var=self.root/'var';self.var.mkdir();self.out=self.var/'results'
  pages=[]
  for i in range(1,7):
   im=Image.new('RGB',(1000,1400),(220+i,230,240));ImageDraw.Draw(im).text((300,500),'SYNTHETIC TEST '+str(i),fill='black')
   p=self.app/f'seite-{i}.jpg';im.save(p,'JPEG');pages.append({'retailer':'TEST','page':i,'original':p.name,'sha256':digest(p.read_bytes()),'width':1000,'height':1400,'description_blocks':[],'price_anchors':[],'offers':[]})
  atomic(self.app/'baseline.json',{'version':'0.4.5','pages':pages});atomic(self.app/'baseline-identity.json',{'sha256':digest((self.app/'baseline.json').read_bytes())})
  atomic(self.app/'testplan.json',{'models':w.EXPECTED})
  self.statefile=self.var/'report.json';atomic(self.statefile,{'id':'synthetic-052','restoration':{'needed':False},'status':'queued'})
  self.schedule=types.SimpleNamespace(voice_allowed=lambda:True);self.control=types.SimpleNamespace(settings=lambda:{'enabled':True})
  expected=read(Path(__file__).resolve().parents[1]/'testplan.json')['models']
  self.models=[{'name':n,'digest':d} for n,d in expected.items()]
  atomic(self.app/'testplan.json',{'models':expected})
  self.network=[]
  def modelprep(state,*a):state['models']=self.models;return self.models
  def acquire(state,guard,control,schedule,stack):state['restoration'].update(needed=True,gpu_owned=True,voice_stop_intent=True)
  def restore(state,*a):state['restoration'].update(needed=False,outcome='voice-ready');return True
  def request(state,guard,key,phase,path,payload,seconds):
   self.network.append(payload)
   if 'digits' in payload.get('format',{}).get('properties',{}) or payload['messages'][0]['content']==w.CONTROL:
    response={'digits':read(self.out/'control.json')['expected']}
   elif payload['model'].startswith('gemma'):
    response={'label_text':'SYNTHETIC TEST','product_type':'test package','scope':'single','unclear':False}
   else:
    response={'products':[{'id':'o1','bbox':[300,400,700,600],'appearance':'test package','category':'test','label_text':'SYNTHETIC TEST','uncertainty':'','cut_off':False}],'unresolved':''}
   return {'message':{'content':json.dumps(response)},'done_reason':'stop','eval_count':1},6000,{'size_vram':1,'name':payload['model']}
  self.patches=[patch.object(w,'EXPECTED',expected),patch.object(w,'APP',self.app),patch.object(w,'OUT',self.out),patch.object(w.h,'VAR',self.var),patch.object(w.h,'STATE',self.statefile),patch.object(w.h,'modules',return_value=(object(),self.control,self.schedule)),patch.object(w.h,'voice_status',return_value={'ready':True}),patch.object(w.base,'prepare_models',side_effect=modelprep),patch.object(w.h,'acquire_gpu',side_effect=acquire),patch.object(w.h,'enable_vision_override'),patch.object(w.base,'unload_between'),patch.object(w.h,'restore',side_effect=restore),patch.object(w.h,'monitored_request',side_effect=request)]
  for p in self.patches:p.start()
 def tearDown(self):
  for p in reversed(self.patches):p.stop()
  self.tmp.cleanup()
 def test_six_pages_new_calls_then_resume_without_new_calls(self):
  w.run();state=read(self.statefile);self.assertEqual(state['status'],'done',state)
  report=read(self.out/'bericht.json');self.assertEqual(len(report['pages']),6)
  self.assertTrue(all(len(p['models'][0]['captions'])==len(p['views']) for p in report['pages']))
  self.assertEqual(sum(state['requests_by_model'].values()),len(self.network))
  self.assertGreater(state['requests_by_model']['gemma4:e2b-it-qat'],1)
  self.assertTrue(all(0<len(p['focus_checks'])<=4 for p in report['pages']))
  before=len(self.network)
  state['status']='paused';atomic(self.statefile,state);w.run()
  state=read(self.statefile);self.assertEqual(state['status'],'done',state)
  self.assertEqual(before,len(self.network),'Resume must use per-view raw checkpoints')
  for req in self.network:
   if req['model'].startswith('gemma') and 'label_text' in req.get('format',{}).get('properties',{}):
    self.assertEqual(req['messages'][1]['content'],w.logic.USER_TEXT)
    self.assertEqual(req['messages'][0]['content'],w.logic.PROMPT)
 def test_night_yields_before_models_and_gpu(self):
  self.schedule.voice_allowed=lambda:False;w.run()
  state=read(self.statefile);self.assertEqual(state['status'],'paused');self.assertEqual(self.network,[])
  w.h.acquire_gpu.assert_not_called();w.base.prepare_models.assert_not_called()
 def test_empty_product_detection_is_not_filled_in(self):
  qwen=next(m for m in self.models if m['name'].startswith('qwen'))
  self.out.mkdir();page={'width':1000,'height':1400,'original':'seite-1.jpg','models':[{'name':qwen['name'],'digest':qwen['digest'],'captions':[]}],'views':[],'hidden_advertisement_boxes':[],'focus_checks':[]}
  w.select_focus(page,qwen);self.assertEqual(page['focus_checks'],[]);self.assertEqual(page['focus_selection']['eligible_selected'],0)
 def test_invalid_qwen_is_cached_not_retried_on_resume(self):
  self.out.mkdir();w.base.CACHE=self.var/'cache';w.base.CACHE.mkdir()
  model=self.models[0];v={'id':'v001','blind_file':'bad.jpg','blind_sha256':digest(b'not-a-real-test-image')}
  (self.out/'bad.jpg').write_bytes(b'not-a-real-test-image');w.base.OUT=self.out
  state=read(self.statefile)
  def invalid(raw):raise ValueError('synthetic invalid JSON')
  a=w.qwen_call(state,object(),model,v,w.BLIND,invalid);self.assertEqual(a['status'],'invalid_reply')
  count=len(self.network);b=w.qwen_call(state,object(),model,v,w.BLIND,invalid);self.assertEqual(a,b);self.assertEqual(count,len(self.network))
 def test_fixed_lock_is_context_manager(self):
  self.assertTrue(hasattr(w.h.pilot_lock,'__wrapped__'))
 def test_night_pause_mid_run_preserves_observations_and_resumes(self):
  original=w.h.monitored_request.side_effect
  def crossing(*args):
   result=original(*args)
   if len(self.network)>=3:self.schedule.voice_allowed=lambda:False
   return result
  w.h.monitored_request.side_effect=crossing
  w.run();state=read(self.statefile)
  self.assertEqual(state['status'],'paused');self.assertFalse(state['restoration']['needed'])
  self.assertTrue(read(self.out/'bericht.json')['pages'][0]['models'][0]['captions'])
  before=len(self.network);self.schedule.voice_allowed=lambda:True;w.h.monitored_request.side_effect=original
  w.run();self.assertEqual(read(self.statefile)['status'],'done');self.assertGreater(len(self.network),before)
 def test_failed_restore_prevents_done_state(self):
  w.h.restore.side_effect=RuntimeError('synthetic recovery pending')
  w.run();state=read(self.statefile)
  self.assertEqual(state['status'],'restoration_pending');self.assertTrue(state['restoration']['needed'])
  self.assertIn('synthetic recovery pending',state['restore_error'])

class InstallerTests(unittest.TestCase):
 def test_first_install_reset_optional_and_start_after_unlock(self):
  import fcntl,zipfile,install
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);app=root/'app';var=root/'var';lockpath=root/'shared.lock'
   content={'testplan.json':b'{}'};manifest={n:digest(b) for n,b in content.items()}
   archive=root/'job.zip'
   with zipfile.ZipFile(archive,'w') as z:
    for n,b in content.items():z.writestr(n,b)
    z.writestr('manifest.json',json.dumps(manifest))
   calls=[]
   def command(*args,check=True):
    calls.append((args,check))
    if args[:2]==('systemctl','start'):
     with lockpath.open('a') as probe:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
    if args[1]=='show' and 'LoadState' in args:return 'loaded'
    if args[1]=='show':return 'inactive'
    if args[1]=='reset-failed':self.assertFalse(check)
    return ''
   path=Path
   def remap(value):
    value=str(value)
    if value=='/run/angebotsfinder-jetson.lock':return lockpath
    if value=='/etc/systemd/system':
     d=root/'systemd';d.mkdir(exist_ok=True);return d
    return path(value)
   with patch.object(install,'APP',app),patch.object(install,'VAR',var),patch.object(install,'Path',side_effect=remap),patch.object(install,'command',side_effect=command),patch.object(install,'secure',side_effect=lambda p:p.mkdir(parents=True,exist_ok=True)),patch.object(install.os,'geteuid',return_value=0),patch.object(install.subprocess,'run',return_value=types.SimpleNamespace(returncode=0)),patch.object(w.h,'modules'):
    install.main(str(archive),digest(archive.read_bytes()))
    self.assertTrue((root/'systemd'/install.UNIT).exists())
    data=read(var/'report.json');data['status']='done';atomic(var/'report.json',data)
    before=len(calls);install.main(str(archive),digest(archive.read_bytes()))
    self.assertFalse(any(args[1]=='start' for args,check in calls[before:]))
 def test_wrong_archive_hash_rejected(self):
  import install
  with tempfile.TemporaryDirectory() as folder:
   p=Path(folder)/'bad.zip';p.write_bytes(b'bad')
   with patch.object(install.os,'geteuid',return_value=0):
    with self.assertRaises(ValueError):install.main(str(p),'0'*64)

if __name__=='__main__':unittest.main()
