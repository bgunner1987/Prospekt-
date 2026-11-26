#!/usr/bin/env python3
"""Two independent VLM passes, checkpointed before evidence association."""
import base64,contextlib,fcntl,io,json,os,secrets,signal,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import MODELS,VERSION,atomic,atomic_bytes,read,digest,decode_reply
import handoff as h
from vision import view_plan,render,masks,caption_reply,subset,linked_reply,summarize,EDGE
from prompts import BLIND,LINK,CONTROL
APP=Path(__file__).resolve().parent
VAR=h.VAR
OUT=VAR/'results'
CACHE=VAR/'checkpoints'




def checkpoint_key(model,stage,view_sha,prompt,context):
 return digest(json.dumps({'model_digest':model['digest'],'model':model['name'],'stage':stage,'image_sha256':view_sha,'prompt':digest(prompt.encode()),'context':context,'version':VERSION},sort_keys=True,ensure_ascii=False).encode())


def call(state,guard,model,stage,view,prompt,context,parser):
 name=view['blind_file'] if stage=='blind' else view['file'];sha=view['blind_sha256'] if stage=='blind' else view['sha256']
 raw=(OUT/name).read_bytes()
 if digest(raw)!=sha:raise ValueError('Modelleingabe verändert.')
 key=checkpoint_key(model,stage,sha,prompt,context);file=CACHE/(key+'.json')
 cached=read(file)
 if cached:
  if cached.get('key')!=key or cached.get('model_digest')!=model['digest']:raise ValueError('Ungültiger Speicherpunkt.')
  checked=parser(cached['raw_response'])
  if checked!=cached.get('reading'):raise ValueError('Speicherpunkt passt nicht zur aktuellen Auswertung.')
  return cached
 content='Inspect the image. Output JSON only.' if not context else json.dumps(context,ensure_ascii=False,separators=(',',':'))
 if len(content)>15000:raise ValueError('Kontext überschreitet das begrenzte Bildfenster.')
 payload={'model':model['name'],'stream':False,'think':False,'keep_alive':'3m',
  'messages':[{'role':'system','content':prompt},{'role':'user','content':content,'images':[base64.b64encode(raw).decode()]}],
  'options':{'num_ctx':6144,'num_predict':1800,'temperature':.1,'top_p':.9,'repeat_penalty':1.05}}
 errors=[]
 for attempt in range(2):
  reply,minimum,proof=h.monitored_request(state,guard,'current_request',f'{stage} · {model["name"]} · {name}', '/api/chat',payload,1800)
  raw_response=reply.get('message',{}).get('content','')
  try:reading=parser(raw_response)
  except (ValueError,TypeError,KeyError) as exc:
   errors.append({'error':str(exc)[:700],'raw_response':raw_response[:100000]})
   atomic(CACHE/(key+'.failed.json'),{'key':key,'model':model['name'],'stage':stage,'image':name,'attempts':errors})
   if attempt==0:
    payload['messages'][1]['content']=content+'\nYour last reply failed validation: '+str(exc)[:300]+'. Return the requested JSON; do not invent missing IDs or text.'
    continue
   return {'key':key,'status':'invalid_reply','model':model['name'],'model_digest':model['digest'],'stage':stage,'image':name,'image_sha256':sha,'errors':errors}
  row={'key':key,'status':'observed','model':model['name'],'model_digest':model['digest'],'stage':stage,'image':name,'image_sha256':sha,
   'prompt_sha256':digest(prompt.encode()),'context_sha256':digest(content.encode()),'raw_response':raw_response,'reading':reading,
   'stats':{k:reply.get(k) for k in ('done_reason','total_duration','load_duration','prompt_eval_count','eval_count','eval_duration')},'min_available_mib':minimum,'gpu':proof}
  if reply.get('done_reason')=='length':row['truncated']=True
  atomic(file,row);return row


def prepare_models(state,guard,control,schedule):
 r=state['restoration']
 with control.controller_lock():
  if not schedule.voice_allowed() or not control.settings()['enabled']:raise h.SchedulePause(getattr(schedule,'pause_reason',None) or 'Reservierter Betrieb hat Vorrang; automatische Fortsetzung.')
  voice_was_active=h.voice_precondition(state,guard,control,schedule)
  r.update(needed=True,voice_was_active=voice_was_active,voice_before=h.voice_status(guard,control),pull_started_ollama=not h.active('ollama.service'))
  h.save(state,'Beide Bildmodelle bereitstellen; Whisper läuft noch')
  if r['pull_started_ollama']:
   h.service('reset-failed','ollama.service',check=False);h.service('start','ollama.service')
 for _ in range(40):
  try:state['ollama_version']=h.api('/api/version')['version'];break
  except OSError:time.sleep(1)
 else:raise RuntimeError('Vorhandener Ollama-Dienst nicht erreichbar.')
 if h.loaded():raise RuntimeError('Ein anderes Modell ist geladen; es wird nicht unterbrochen.')
 models=[]
 for spec in MODELS:
  h.save(state,'Modell bereitstellen: '+spec['name'])
  tags=h.api('/api/tags').get('models',[])
  row=next((x for x in tags if x.get('name')==spec['name']),None)
  if row is None:
   # Pull weights without allocating either inference model. The installed engine is never upgraded.
   try:
    reply=h.api('/api/pull',{'model':spec['name'],'stream':False},timeout=14400)
    if reply.get('status')!='success':raise RuntimeError(str(reply)[:500])
   except Exception as exc:raise RuntimeError('Modell konnte mit dem vorhandenen Ollama nicht bereitgestellt werden: '+spec['name']+' · '+str(exc)[:500]+'. Kein automatisches Ollama-Update.') from None
   row=next((x for x in h.api('/api/tags')['models'] if x.get('name')==spec['name']),None)
  if not row or not str(row.get('digest','')).removeprefix('sha256:').startswith(spec['digest_prefix']):raise RuntimeError('Modellrevision weicht vom festgelegten Test ab: '+spec['name'])
  if not 0<row.get('size',0)<=spec['max_download_bytes']:raise RuntimeError('Unerwartete Modellgröße: '+spec['name'])
  show=h.api('/api/show',{'model':spec['name']},timeout=40)
  if 'vision' not in show.get('capabilities',[]) or show.get('model_info',{}).get('general.architecture')!=spec['architecture']:raise RuntimeError('Bildfähigkeit oder Modellarchitektur wird vom installierten Ollama nicht bestätigt: '+spec['name'])
  details=show.get('details',{})
  if not str(details.get('quantization_level','')).upper().startswith('Q4'):raise RuntimeError('Für den 8-GB-Jetson wird die festgelegte 4-Bit-Variante benötigt.')
  record={**spec,'digest':row['digest'],'size':row['size'],'details':details,'capabilities':show['capabilities'],
   'vision_metadata':{k:v for sec in ('model_info','projector_info') for k,v in show.get(sec,{}).items() if any(s in k for s in ('architecture','vision.image_size','vision.patch_size','projector_type'))}}
  models.append(record);state['models']=models;h.save(state)
 return models


def unload_between(state):
 rows=h.loaded()
 if not h.owned_models(rows):raise RuntimeError('Fremdes Modell geladen; keine automatische Entladung.')
 for row in rows:h.api('/api/generate',{'model':row.get('name',row.get('model')),'keep_alive':0,'stream':False},timeout=60)
 deadline=time.monotonic()+60
 while h.loaded():
  if time.monotonic()>deadline:raise RuntimeError('Vor dem Modellwechsel ist das vorige Modell nicht vollständig entladen.')
  time.sleep(1)
 state.setdefault('model_switches',[]).append({'time':h.now(),'empty_model_list_verified':True});h.save(state)


def control_image():
 from PIL import Image,ImageDraw,ImageFont
 meta=read(OUT/'control.json')
 if meta and (OUT/'control.jpg').exists():return meta
 digits=str(secrets.randbelow(900000)+100000);im=Image.new('RGB',(EDGE,EDGE),'white')
 draw=ImageDraw.Draw(im);font=ImageFont.truetype(str(APP/'DejaVuSans.ttf'),145);draw.text((140,340),digits,font=font,fill='black')
 bio=io.BytesIO();im.save(bio,'JPEG',quality=96);raw=bio.getvalue();(OUT/'control.jpg').write_bytes(raw)
 meta={'expected':digits,'file':'control.jpg','blind_file':'control.jpg','sha256':digest(raw),'blind_sha256':digest(raw)};atomic(OUT/'control.json',meta);return meta








