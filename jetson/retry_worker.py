#!/usr/bin/env python3
"""Unmasked price/description audits using the established GPU handoff."""
import base64
import contextlib
import io
import json
import math
import os
import re
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import worker as lifecycle
import handoff as h
import base_worker as base
from common import atomic,atomic_bytes,read,digest,decode_reply

APP=Path(__file__).resolve().parent
OUT=h.VAR/'results'
PROMPT='''Read the ORIGINAL supermarket flyer crop. Report every printed monetary
amount, including small amounts in article text, App prices, previous prices,
unit prices, deposits and bonus credit. Keep sale prices and bonus credit separate.
"ohne App" means an ordinary sale price; "nur mit App" means an App price.
Dates, pack quantities, percentages and product codes are not prices.
Do not calculate or invent a missing price. Transcribe the raw amount exactly.
For each amount give its tight printed bbox as [left,top,right,bottom] on a
0..1000 scale in THIS image. description is only the literal printed article
description that owns that amount, not words guessed from a package. Leave it
empty if the relation is unclear. Several products can share a starting price.
Return JSON with prices (array) and unclear (boolean). Each price has raw,
role (sale_price, app_price, old_price, unit_price, deposit, bonus, other, unknown),
bbox, description. Do not repeat the same printed price occurrence. Don't
complete unreadable digits. An empty list and unclear=true are valid.'''
SCHEMA={'type':'object','properties':{'prices':{'type':'array','items':{'type':'object','properties':{
    'raw':{'type':'string'},'role':{'type':'string','enum':['sale_price','app_price','old_price','unit_price','deposit','bonus','other','unknown']},
    'bbox':{'type':'array','items':{'type':'number'},'minItems':4,'maxItems':4},'description':{'type':'string'}},
    'required':['raw','role','bbox','description'],'additionalProperties':False}},'unclear':{'type':'boolean'}},
    'required':['prices','unclear'],'additionalProperties':False}


OBJECT_PROMPT="""Inspect physical products and packages in this flyer crop. Advertisement text and price badges may be blanked. Report visible products with tight bbox [left,top,right,bottom] on 0..1000 in this image. Read label_text only from letters visibly ON a product or package, not advertising captions. Never reconstruct hidden words or prices. Use empty label_text if unreadable. Distinguish appearance from a guessed category. Return JSON objects array and unclear boolean. Every object has id, bbox, appearance, category, label_text, unclear. Decorative icons are not products."""
OBJECT_SCHEMA={'type':'object','properties':{'objects':{'type':'array','items':{'type':'object','properties':{'id':{'type':'string'},'bbox':{'type':'array','items':{'type':'number'},'minItems':4,'maxItems':4},'appearance':{'type':'string'},'category':{'type':'string'},'label_text':{'type':'string'},'unclear':{'type':'boolean'}},'required':['id','bbox','appearance','category','label_text','unclear'],'additionalProperties':False}},'unclear':{'type':'boolean'}},'required':['objects','unclear'],'additionalProperties':False}
AMOUNT_PROMPT="""Read the single printed monetary token in this original crop. Transcribe only visible digits and decimal punctuation. Superscript cents belong to the same monetary token. Do not infer a product, price role, missing digits, or bounding box. Return JSON with tokens (array of literal strings) and unclear (boolean). If there are multiple monetary tokens, report them separately and set unclear=true. An empty list with unclear=true is valid."""
AMOUNT_SCHEMA={'type':'object','properties':{'tokens':{'type':'array','items':{'type':'string'}},'unclear':{'type':'boolean'}},'required':['tokens','unclear'],'additionalProperties':False}

def protocol(task):
    return (OBJECT_PROMPT,OBJECT_SCHEMA,900,'objects') if task.get('kind')=='object_scan' else (AMOUNT_PROMPT,AMOUNT_SCHEMA,160,'amount') if task.get('kind')=='amount' else (PROMPT,SCHEMA,1400,'prices')

def parse_objects(raw):
    value=decode_reply(raw)
    if set(value)!={'objects','unclear'} or type(value['unclear']) is not bool or not isinstance(value['objects'],list) or len(value['objects'])>24:raise ValueError('Ungültige Objektantwort')
    for o in value['objects']:
        if set(o)!={'id','bbox','appearance','category','label_text','unclear'} or type(o['unclear']) is not bool:raise ValueError('Ungültige Objektfelder')
        b=o['bbox']
        if len(b)!=4 or not all(type(v) in (int,float) and math.isfinite(v) and 0<=v<=1000 for v in b) or b[0]>=b[2] or b[1]>=b[3]:raise ValueError('Ungültiger Objektort')
        if any(not isinstance(o[k],str) or len(o[k])>700 for k in ('id','appearance','category','label_text')):raise ValueError('Ungültiger Objekttext')
    return value

def parse_tokens(raw):
    value=decode_reply(raw)
    if set(value)!={'tokens','unclear'} or type(value['unclear']) is not bool or not isinstance(value['tokens'],list) or len(value['tokens'])>8:raise ValueError('Ungültige Ziffernantwort')
    if any(not isinstance(v,str) or len(v)>40 for v in value['tokens']):raise ValueError('Ungültiger Zifferntext')
    return value


def parse(raw):
    value=decode_reply(raw)
    if set(value)!={'prices','unclear'} or type(value['unclear']) is not bool or not isinstance(value['prices'],list) or len(value['prices'])>40:
        raise ValueError('Ungültige Preis-Antwort')
    out=[]
    for p in value['prices']:
        if set(p)!={'raw','role','bbox','description'} or p['role'] not in SCHEMA['properties']['prices']['items']['properties']['role']['enum']:
            raise ValueError('Ungültige Preisfelder')
        if not isinstance(p['raw'],str) or len(p['raw'])>40 or not isinstance(p['description'],str) or len(p['description'])>700:
            raise ValueError('Ungültiger Originaltext')
        b=p['bbox']
        if not isinstance(b,list) or len(b)!=4 or not all(type(x) in (int,float) and math.isfinite(x) and 0<=x<=1000 for x in b) or b[0]>=b[2] or b[1]>=b[3]:
            raise ValueError('Ungültige Originalposition')
        text=p['raw'].strip().replace(' ','')
        m=re.fullmatch(r'(?:ab)?(\d{1,4}|[-–])[.,](\d{2}|[-–—])(?:€|EUR)?[*¹²³]?',text,re.I)
        if m:amount=int(m[1].replace('–','-').replace('-','0'))*100+(0 if m[2] in '-–—' else int(m[2]))
        elif re.fullmatch(r'\d{1,4}(?:€|EUR)',text,re.I):amount=int(re.sub(r'\D','',text))*100
        elif re.fullmatch(r'\d{2,4}',text):amount=int(text)
        else:continue  # Unreadable/partial text is retained in raw_response.
        if 0<amount<1000000:out.append(dict(p,value_cents=amount))
    return {'prices':out,'unclear':value['unclear']}


def render(task,box,round_number):
    from PIL import Image,ImageDraw,ImageOps
    original=APP/task['original']
    if digest(original.read_bytes())!=task['source_sha256']:raise ValueError('Originalseite verändert')
    with Image.open(original) as src:
        image=src.convert('RGB')
        if task.get('kind')=='object_scan':
            draw=ImageDraw.Draw(image)
            for mask in task.get('mask_boxes',[]):draw.rectangle(tuple(mask),fill='white')
        patch=image.crop(tuple(box));w,h=patch.size
        if task.get('kind')=='amount' and round_number:patch=ImageOps.autocontrast(ImageOps.grayscale(patch)).convert('RGB')
        scale=min(4 if task.get('kind')=='amount' else 1,896/max(w,h));patch=patch.resize((max(1,round(w*scale)),max(1,round(h*scale))),Image.Resampling.LANCZOS)
        data=io.BytesIO();patch.save(data,'JPEG',quality=96)
    name=task['id']+'-r'+str(round_number)+'.jpg';raw=data.getvalue();atomic_bytes(OUT/name,raw)
    return {'id':task['id'],'file':name,'sha256':digest(raw),'box':box,'input_size':list(patch.size)}


def call(state,guard,model,task,view,round_number):
    prompt,schema,predict,purpose=protocol(task)
    key=digest(json.dumps([model['digest'],view['sha256'],view['box'],task['source_sha256'],prompt,schema,task['id'],'0.6.0'],sort_keys=True).encode())
    path=h.VAR/'checkpoints-qwen'/(key+'.json');cached=read(path)
    if cached:
        if cached.get('key')!=key or cached.get('model_digest')!=model['digest']:raise ValueError('Bild-Speicherpunkt passt nicht')
        return cached
    payload={'model':model['name'],'stream':False,'think':False,'keep_alive':'3m','format':schema,
             'messages':[{'role':'system','content':prompt},{'role':'user','content':'Read the original image. Return JSON only.',
                          'images':[base64.b64encode((OUT/view['file']).read_bytes()).decode()]}],
             'options':{'num_ctx':6144,'num_predict':predict,'temperature':0,'top_p':.9,'repeat_penalty':1.05}}
    attempts=state.setdefault('attempts_by_key',{})
    if attempts.get(key,0)>=2:
        record={'evidence_version':'0.6.0','key':key,'task_id':task['id'],'round':round_number,'model':model['name'],
                'model_family':'qwen' if model['name'].startswith('qwen') else 'gemma',
                'model_digest':model['digest'],'source_sha256':task['source_sha256'],'geometry':view,
                'status':'invalid_reply','prices':[],'unclear':True,'error':'Zwei unterbrochene Anfragen; Budget ausgeschöpft'}
        atomic(path,record);return record
    attempts[key]=attempts.get(key,0)+1;h.save(state)
    state['current_request']={}
    reply,minimum,proof=h.monitored_request(state,guard,'current_request','Selbstprüfung · '+model['name']+' · '+task['id'],
                                           '/api/chat',payload,1800)
    counts=state.setdefault('requests_by_model',{});counts[model['name']]=counts.get(model['name'],0)+1
    record={'evidence_version':'0.6.0','key':key,'task_id':task['id'],'round':round_number,'model':model['name'],
            'model_family':'qwen' if model['name'].startswith('qwen') else 'gemma',
            'model_digest':model['digest'],'source_sha256':task['source_sha256'],'geometry':view,
            'purpose':purpose,'target_ids':task.get('targets',[]),'roi_kind':task.get('roi_kind'),'roi_verified':task.get('roi_verified',False),'token_count':task.get('token_count'),'prompt_sha256':digest(prompt.encode()),'raw_response':reply.get('message',{}).get('content',''),
            'min_available_mib':minimum,'gpu':proof,
            'stats':{k:reply.get(k) for k in ('done_reason','total_duration','load_duration','prompt_eval_count','eval_count','eval_duration')}}
    try:
        if reply.get('done_reason')=='length':raise ValueError('Preis-Antwort am Tokenlimit abgeschnitten')
        x,y,x1,y1=view['box'];w=x1-x;hh=y1-y
        if purpose=='objects':
            parsed=parse_objects(record['raw_response']);objects=[]
            for i,o in enumerate(parsed['objects']):
                b=o['bbox'];objects.append(dict(o,id=task['id']+'-o'+str(i),box=[x+b[0]*w/1000,y+b[1]*hh/1000,x+b[2]*w/1000,y+b[3]*hh/1000]))
            record.update(status='observed',prices=[],objects=objects,unclear=parsed['unclear'])
        elif purpose=='amount':
            parsed=parse_tokens(record['raw_response']);prices=[]
            for text in parsed['tokens']:
                m=re.fullmatch(r'(?:€)?(\d{1,4})[.,](\d{2}|[-–—])(?:€|EUR)?[*¹²³]?',text.replace(' ',''),re.I)
                if m:prices.append({'raw':text,'value_cents':int(m[1])*100+(0 if m[2] in '-–—' else int(m[2])),'role':'unknown','description':'','box':list(view['box'])})
            record.update(status='observed',prices=prices,token_count=len(parsed['tokens']),unclear=parsed['unclear'] or len(parsed['tokens'])!=1 or len(prices)!=1)
        else:
            parsed=parse(record['raw_response']);prices=[]
            for p in parsed['prices']:
                b=p['bbox'];prices.append(dict(p,box=[x+b[0]*w/1000,y+b[1]*hh/1000,x+b[2]*w/1000,y+b[3]*hh/1000]))
            record.update(status='observed',prices=prices,unclear=parsed['unclear'])
    except (ValueError,TypeError,KeyError) as exc:
        record.update(status='invalid_reply',prices=[],unclear=True,error=str(exc))
    atomic(path,record);h.save(state);return record


def disputed(task,results):
    rows=[r for r in results if r['task_id']==task['id'] and r['round']==0]
    if len(rows)<2 or any(r['status']!='observed' or r['unclear'] for r in rows):return True
    if task.get('kind')=='object_scan':return not all(r.get('objects') for r in rows) or len(rows[0].get('objects',[]))!=len(rows[1].get('objects',[]))
    def sig(r):return sorted((p['value_cents'],p['role']) for p in r['prices'] if p['role'] not in ('unit_price','other'))
    if not sig(rows[0]) or sig(rows[0])!=sig(rows[1]):return True
    right=[p for p in rows[1]['prices'] if p['role'] not in ('unit_price','other')]
    for p in (p for p in rows[0]['prices'] if p['role'] not in ('unit_price','other')):
        matches=[]
        a=p['box'];aa=max(1,(a[2]-a[0])*(a[3]-a[1]))
        for q in right:
            if (q['value_cents'],q['role'])!=(p['value_cents'],p['role']):continue
            b=q['box'];bb=max(1,(b[2]-b[0])*(b[3]-b[1]))
            inter=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
            if inter/min(aa,bb)>.45:matches.append((inter/min(aa,bb),q))
        if not matches:return True
        q=max(matches,key=lambda item:item[0])[1];right.remove(q)
        if task.get('kind') in ('association','description','variant'):
            left_words=set(re.findall(r'[^\W\d_]{3,}',p.get('description','').casefold()))
            right_words=set(re.findall(r'[^\W\d_]{3,}',q.get('description','').casefold()))
            if not left_words or not right_words or len(left_words&right_words)/max(1,len(left_words|right_words))<.5:return True
    return False


def publish(state,results,plan):
    atomic(OUT/'bericht.json',{'version':'0.6.0','id':state['id'],'status':state['status'],
                              'observations':results,'plan_sha256':digest((APP/'vision-plan.json').read_bytes()),
                              'requests_by_model':state.get('requests_by_model',{}),'restoration':state.get('restoration',{}),
                              'tasks':len(plan['tasks']),'production_ready':False,'database_import':False})


def run():
    if (read(APP/'vision-plan.json',{}) or {}).get('art')=='zuordnung':
        import zuordnung
        return zuordnung.run()  # 0.9.0: Bildprüfung der Zuordnungen (Auswahlfragen) statt freier Bildlesung
    state=read(h.STATE,{})
    if state.get('status')=='done':return
    guard,control,schedule=h.modules();h.CAN_CONTINUE=lambda:schedule.voice_allowed()
    if state.get('restoration',{}).get('needed'):h.restore(state,guard,control,schedule)
    stack=contextlib.ExitStack();started=time.monotonic();results=[];plan=read(APP/'vision-plan.json')
    for path in (OUT,h.VAR/'checkpoints-qwen',h.VAR/'checkpoints-gemma'):path.mkdir(exist_ok=True)
    base.OUT=OUT
    try:
        state.update(status='running',finished=None,error=None,restoration={'needed':False})
        h.save(state,'Automatische Bildnachprüfung vorbereiten')
        if not schedule.voice_allowed() or not control.settings()['enabled']:
            raise lifecycle.Paused(getattr(schedule,'pause_reason',None) or 'Warten auf freigegebenes Zeitfenster')
        h.voice_precondition(state,guard,control,schedule)
        models=base.prepare_models(state,guard,control,schedule)
        expected=read(APP/'testplan.json').get('models',{})
        if any(m['digest'].removeprefix('sha256:')!=expected.get(m['name']) for m in models):raise ValueError('Modellrevision weicht ab')
        h.acquire_gpu(state,guard,control,schedule,stack);h.enable_vision_override(state,cpu_encoder=True)
        state['progress']={'done':0,'total':len(plan['tasks'])*len(models),'total_is_upper_bound':False}
        for round_number in (0,1):
            tasks=plan['tasks'] if round_number==0 else [t for t in plan['tasks'] if disputed(t,results)]
            # In the second round, enlarge the relative digits within each
            # original-image crop rather than repeating an identical request.
            views={}
            for task in tasks:
                if round_number==0 or task.get('kind')=='amount':box=task['box']
                else:
                    from PIL import Image
                    boxes=task['focus_boxes'];b=[min(x[0] for x in boxes),min(x[1] for x in boxes),max(x[2] for x in boxes),max(x[3] for x in boxes)]
                    with Image.open(APP/task['original']) as im:w,hh=im.size
                    margin_x=w*(.012 if task.get('kind')=='price' else .035)
                    margin_y=hh*(.010 if task.get('kind')=='price' else .025)
                    box=[max(0,round(b[0]-margin_x)),max(0,round(b[1]-margin_y)),min(w,round(b[2]+margin_x)),min(hh,round(b[3]+margin_y))]
                    if box==task['box']:continue
                views[task['id']]=render(task,box,round_number)
            if round_number:state['progress']['total']+=len(views)*len(models)
            for model in models:
                base.unload_between(state);h.MODEL=model['name']
                if round_number==0:
                    base.CACHE=h.VAR/'checkpoints-gemma'
                    control_image=base.control_image()
                    checked=base.call(state,guard,model,'blind',control_image,lifecycle.CONTROL,None,decode_reply)
                    if checked.get('reading',{}).get('digits')!=control_image['expected']:
                        raise RuntimeError('Bildkontrolle nicht bestanden: '+model['name'])
                    state.setdefault('controls',{})[model['name']]=checked
                for task in tasks:
                    if task['id'] not in views:continue
                    lifecycle.window(schedule,started)
                    result=call(state,guard,model,task,views[task['id']],round_number)
                    if not any(r['key']==result['key'] for r in results):results.append(result)
                    state['progress']['done']+=1
                    h.save(state,'Automatische Bildnachprüfung · '+str(state['progress']['done'])+'/'+str(state['progress']['total']))
                    publish(state,results,plan)
        base.unload_between(state);state['status']='observations_complete'
    except (lifecycle.Paused,h.SchedulePause) as exc:state.update(status='paused',error=None,pause_reason=str(exc))
    except Exception as exc:
        state.update(status='error',error=str(exc)[:1800]);h.event(state,'Angehalten: '+str(exc)[:700])
    finally:
        try:h.restore(state,guard,control,schedule,stack)
        except Exception as exc:state['restore_error']=str(exc)[:1500]
        stack.close();state['finished']=h.now()
        if state.get('restoration',{}).get('needed'):
            state['after_restoration_status']=state['status'];state['status']='restoration_pending'
        elif state.get('status')=='observations_complete':state['status']='done'
        h.save(state,'Automatische Bildlesung abgeschlossen' if state['status']=='done' else state.get('pause_reason') or 'Zwischenstand verfügbar')
        publish(state,results,plan)


if __name__=='__main__':
    if os.geteuid()!=0:raise SystemExit('Nur über die installierte Jetson-Einheit starten')
    lifecycle.run=run
    lifecycle.main()
