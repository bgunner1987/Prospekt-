#!/usr/bin/env python3
"""Fresh six-page run using the existing Qwen and Gemma inference protocols."""
import contextlib,io,json,os,signal,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import read,atomic,atomic_bytes,digest,decode_reply
import handoff as h
import base_worker as base
import focus_request as focus
import focus_logic_0463 as logic
from vision import view_plan,render,masks,caption_reply
from prompts import BLIND,CONTROL
APP=Path(__file__).resolve().parent
OUT=h.VAR/'results'
EXPECTED=read(APP/'testplan.json',{}).get('models',{})
class Paused(RuntimeError):pass

def prepare_inputs():
    from PIL import Image
    baseline=read(APP/'baseline.json');identity=read(APP/'baseline-identity.json')
    if not baseline or baseline.get('version')!='0.4.5' or digest((APP/'baseline.json').read_bytes())!=identity['sha256']:
        raise ValueError('Neue OCR-Basis fehlt oder wurde verändert.')
    expected=read(APP/'testplan.json',{}).get('pages')
    if not 1<=len(baseline['pages'])<=h.MAX_PAGES or (expected and len(baseline['pages'])!=len(expected)):
        raise ValueError('OCR-Seitenzahl passt nicht zum eingefrorenen Prüfplan.')
    pages=[]
    for i,src in enumerate(baseline['pages'],1):
        raw=(APP/src['original']).read_bytes()
        if digest(raw)!=src['sha256']:raise ValueError('Originalbild verändert.')
        atomic_bytes(OUT/src['original'],raw)
        with Image.open(io.BytesIO(raw)) as original:
            im=original.convert('RGB')
            if im.size!=(src['width'],src['height']):raise ValueError('Originalauflösung verändert.')
            views=view_plan(src)
            for v in views:
                for blind in (False,True):
                    image,geo=render(im,v,masked=blind,mask_boxes=masks(src))
                    name=f's{i}-{v["id"]}-'+('blind' if blind else 'original')+'.jpg'
                    atomic_bytes(OUT/name,image)
                    v['blind_file' if blind else 'file']=name
                    v['blind_sha256' if blind else 'sha256']=digest(image)
                v['geometry']=geo
        pages.append({'retailer':src['retailer'],'page':src['page'],'original':src['original'],
            'source_sha256':src['sha256'],'width':src['width'],'height':src['height'],
            'source_metadata':{k:src.get(k) for k in ('brochure_id','source_url','valid_from','valid_to')},
            'views':views,'hidden_advertisement_boxes':masks(src),'models':[],
            'ocr_descriptions':src['description_blocks'],'ocr_price_anchors':src['price_anchors'],
            'baseline_045_offers':src['offers'],'focus_checks':[]})
    return pages,identity

def publish(state,pages,identity):
    report={'version':'0.5.9','schema_version':'0.4.6.3','id':state['id'],
        'method':'fresh-six-pages-qwen-gemma-and-local-offer-units-054',
        'testplan_sha256':digest((APP/'testplan.json').read_bytes()),
        'status':state['status'],'phase':state.get('phase'),'progress':state.get('progress',{}),
        'baseline':identity,'models':state.get('models',[]),'pages':pages,
        'restoration':state.get('restoration',{}),'requests_by_model':state.get('requests_by_model',{}),
        'controls':state.get('controls',{}),'production_ready':False,'database_import':False,
        'focus_protocol':{'prompt':logic.PROMPT,'schema':logic.SCHEMA,'options':logic.OPTIONS,
            'selection':'unchanged 0463 geometry selection, up to four per page',
            'geometry_source':'Qwen proposals from this run; no independent Gemma positions',
            'text_source':'Gemma input contains no OCR or Qwen guesses'},
        'limitations':['Bis zu vier Gemma-Einzelbilder pro Seite; kein zweiter vollständiger Detektionslauf.',
            'Ungeprüfte Vorschläge; Fehler und Lücken bleiben sichtbar.',
            'Unveränderte Regeln werden an sechs anderen historischen Seiten geprüft.',
            'Kein automatischer Doppelseitenabgleich in diesem Test.']}
    atomic(OUT/'bericht.json',report)

def qwen_call(state,guard,model,view,prompt,parser):
    # The same pixel crop can occur at different page positions. Keep checkpoint
    # namespaces separate so a source-coordinate transform cannot be borrowed.
    namespace=digest(json.dumps({'view_id':view.get('id','control'),'geometry':view.get('geometry')},sort_keys=True).encode())
    parent=base.CACHE;base.CACHE=parent/namespace;base.CACHE.mkdir(exist_ok=True)
    try:
        result=_qwen_call(state,guard,model,view,prompt,parser)
        return dict(result,cache_key=result['key'],key=digest((result['key']+namespace).encode()))
    finally:base.CACHE=parent

def _qwen_call(state,guard,model,view,prompt,parser):
    key=base.checkpoint_key(model,'blind',view['blind_sha256'],prompt,None)
    cached=read(base.CACHE/(key+'.json'))
    if cached and cached.get('status')=='invalid_reply':
        if cached.get('key')!=key or cached.get('model_digest')!=model['digest']:raise ValueError('Ungültiger Speicherpunkt.')
        return cached
    result=base.call(state,guard,model,'blind',view,prompt,None,parser)
    # Also persist invalid replies, so resuming cannot silently add extra attempts.
    if result['status']=='invalid_reply':atomic(base.CACHE/(key+'.json'),result)
    return result

def select_focus(page,qwen):
    from PIL import Image
    chosen=[];reason=None
    # Same filters, ranking and greedy order. Fewer eligible objects are a result,
    # not a reason to abort all other pages or loosen the selection thresholds.
    for count in (4,3,2,1):
        logic.PER_PAGE=count
        try:chosen=logic.candidates(page,qwen['digest']);break
        except ValueError as exc:
            if not str(exc).startswith('Weniger als vier'):raise
            reason=str(exc)
    logic.PER_PAGE=4
    page['focus_selection']={'eligible_selected':len(chosen),'requested':4,'incomplete_reason':reason if len(chosen)<4 else None}
    i=int(page['original'].split('-')[1].split('.')[0])
    with Image.open(APP/page['original']) as image:
        for j,proposal in enumerate(chosen,1):
            full,blind,geo=logic.crop_bytes(image,proposal,page['hidden_advertisement_boxes'])
            ident=f's{i}-v{500+j:03d}'
            files=[ident+'-original.jpg',ident+'-blind.jpg']
            atomic_bytes(OUT/files[0],full);atomic_bytes(OUT/files[1],blind)
            page['focus_checks'].append({'id':ident,'file':files[0],'blind_file':files[1],
                'sha256':digest(full),'blind_sha256':digest(blind),'geometry':geo,'proposal':proposal,'observation':None})

def window(schedule,started):
    if not schedule.voice_allowed():raise Paused(getattr(schedule,'pause_reason',None) or 'Reservierter Betrieb hat Vorrang; automatische Fortsetzung im freien Zeitfenster.')
    if time.monotonic()-started>23*3600:raise Paused('Dienstzeit erreicht; automatische Fortsetzung aus Speicherpunkten.')

def run():
    state=read(h.STATE,{})
    if state.get('status')=='done':return
    guard,control,schedule=h.modules()
    h.CAN_CONTINUE=lambda:schedule.voice_allowed()
    if state.get('restoration',{}).get('needed'):h.restore(state,guard,control,schedule)
    stack=contextlib.ExitStack();started=time.monotonic();pages=[];identity={}
    base.OUT=OUT;base.CACHE=h.VAR/'checkpoints-qwen';focus.OUT=OUT;focus.CACHE=h.VAR/'checkpoints-gemma'
    for p in (OUT,base.CACHE,focus.CACHE):p.mkdir(exist_ok=True)
    original_request=h.monitored_request
    def counted(st,gd,key,phase,path,payload,seconds):
        name=payload['model'];counts=st.setdefault('requests_by_model',{});counts[name]=counts.get(name,0)+1
        h.save(st)
        return original_request(st,gd,key,phase,path,payload,seconds)
    h.monitored_request=counted
    try:
        state.update(status='running',finished=None,error=None,restoration={'needed':False})
        h.save(state,'Sechs neue Originalseiten und Eingabebilder vorbereiten')
        pages,identity=prepare_inputs();publish(state,pages,identity)
        if not schedule.voice_allowed() or not control.settings()['enabled']:
            raise Paused(getattr(schedule,'pause_reason',None) or 'Warten auf freigegebenes Zeitfenster.')
        h.voice_precondition(state,guard,control,schedule)
        models=base.prepare_models(state,guard,control,schedule)
        for m in models:
            if m['digest'].removeprefix('sha256:')!=EXPECTED.get(m['name']):raise ValueError('Modellrevision weicht vom festgelegten Test ab.')
        h.acquire_gpu(state,guard,control,schedule,stack);h.enable_vision_override(state,cpu_encoder=True)
        state.setdefault('compatibility_profile',{}).update(num_ctx=6144,max_output_tokens=1800,
            qwen_max_output_tokens=1800,gemma_max_output_tokens=384,vision_encoder_verified=False,
            effective_visual_tokens='unknown')
        qwen=next(m for m in models if m['name'].startswith('qwen'))
        gemma=next(m for m in models if m['name'].startswith('gemma'))
        total=2+sum(len(p['views']) for p in pages)+4*len(pages);done=0
        state['progress']={'done':done,'total':total,'total_is_upper_bound':True}
        base.unload_between(state);h.MODEL=qwen['name']
        ctl=base.control_image()
        test=qwen_call(state,guard,qwen,ctl,CONTROL,decode_reply)
        state.setdefault('controls',{})[qwen['name']]=test
        if test.get('reading',{}).get('digits')!=ctl['expected']:raise RuntimeError('Qwen-Bildkontrolle nicht bestanden.')
        done+=1
        for p in pages:
            entry={'name':qwen['name'],'digest':qwen['digest'],'captions':[],'links':[]};p['models'].append(entry)
            for view in p['views']:
                window(schedule,started)
                h.save(state,'Qwen · '+p['retailer']+' · PDF-Seite '+str(p['page'])+' · '+view['id'])
                row=qwen_call(state,guard,qwen,view,BLIND,lambda raw,v=view:caption_reply(raw,v))
                entry['captions'].append(dict(row,view_id=view['id']))
                done+=1;state['progress'].update(done=done);h.save(state);publish(state,pages,identity)
        for p in pages:select_focus(p,qwen)
        total=2+sum(len(p['views'])+len(p['focus_checks']) for p in pages)
        state['progress'].update(total=total,total_is_upper_bound=False)
        base.unload_between(state);h.MODEL=gemma['name'];window(schedule,started)
        schema={'type':'object','properties':{'digits':{'type':'string'}},'required':['digits'],'additionalProperties':False}
        ctl['id']='Bildkontrolle'
        def parse_control(raw):
            value=decode_reply(raw)
            if set(value)!= {'digits'} or value['digits']!=ctl['expected']:raise ValueError('Gemma-Ziffernkontrolle nicht bestanden.')
            return value
        test=focus.request(state,guard,gemma,ctl,'Read the six digits in this image. Return only JSON with the field digits as a string.',schema,parse_control,user_text='Read the six digits shown in the image.')
        state.setdefault('controls',{})[gemma['name']]=test
        if test['status']!='observed':raise RuntimeError('Gemma-Bild-/JSON-Kontrolle nicht bestanden.')
        done+=1
        for p in pages:
            for case in p['focus_checks']:
                window(schedule,started)
                h.save(state,'Gemma · '+p['retailer']+' · PDF-Seite '+str(p['page'])+' · '+case['id'])
                case['observation']=focus.request(state,guard,gemma,case,logic.PROMPT,logic.SCHEMA,logic.parse_label)
                case['comparison']=logic.comparison(case['proposal']['qwen']['label_text'],case['observation'].get('reading'))
                done+=1;state['progress'].update(done=done);h.save(state);publish(state,pages,identity)
        base.unload_between(state);state['status']='observations_complete'
    except (Paused,h.SchedulePause) as exc:state.update(status='paused',error=None,pause_reason=str(exc))
    except Exception as exc:
        state.update(status='error',error=str(exc)[:1800]);h.event(state,'Angehalten: '+str(exc)[:700])
    finally:
        try:h.restore(state,guard,control,schedule,stack)
        except Exception as exc:state['restore_error']=str(exc)[:1500]
        stack.close();h.monitored_request=original_request;state['finished']=h.now()
        if state.get('restoration',{}).get('needed'):
            state['after_restoration_status']=state['status'];state['status']='restoration_pending'
        elif state['status']=='observations_complete':state['status']='done'
        h.save(state,'Sechs neue Seiten ausgewertet' if state['status']=='done' else state.get('pause_reason') or 'Zwischenstand / Fehlerdiagnose verfügbar')
        if pages:publish(state,pages,identity)

def recover():
    state=read(h.STATE,{})
    if not state:return
    if state.get('restoration',{}).get('needed'):
        guard,control,schedule=h.modules()
        try:
            h.restore(state,guard,control,schedule);state.pop('restore_error',None)
            status=state.pop('after_restoration_status',state.get('status'))
            state['status']='done' if status=='observations_complete' else 'interrupted' if status in ('running','restoration_pending') else status
            h.save(state,'Sprachwiederherstellung abgeschlossen')
        except Exception as exc:
            state['restore_error']=str(exc)[:1500];h.save(state,'Sprachwiederherstellung wartet')
    elif state.get('status')=='running' and not h.active(h.UNIT):
        state['status']='interrupted';h.save(state,'Unterbrochen · wird aus Speicherpunkten fortgesetzt')

def main():
    action=sys.argv[1]
    try:
        with h.pilot_lock(wait=action=='run'):
            if action=='run':
                signal.signal(signal.SIGTERM,lambda s,f:(_ for _ in ()).throw(Paused('Dienstlauf unterbrochen; Speicherpunkte bleiben erhalten.')))
                run()
            elif action in ('recover','tick'):
                recover()
                state=read(h.STATE,{})
                if action=='tick' and state.get('status') in ('queued','paused','interrupted') and not state.get('restoration',{}).get('needed') and not h.active(h.UNIT):
                    _,control,schedule=h.modules()
                    if schedule.voice_allowed() and control.settings()['enabled']:
                        h.command('/usr/bin/systemctl','start','--no-block',h.UNIT)
    except BlockingIOError:
        if action=='run':
            state=read(h.STATE,{});state.update(status='paused',pause_reason='Ein anderer Bildlauf hat die gemeinsame Sperre.')
            h.save(state,state['pause_reason'])
    except Exception as exc:
        state=read(h.STATE,{})
        if state:
            state.update(status='error',error=str(exc)[:1800],finished=h.now())
            h.save(state,'Start-/Wiederherstellungsdiagnose verfügbar')
        raise

if __name__=='__main__':
    if os.geteuid()!=0:raise SystemExit('Nur über die installierte Jetson-Einheit starten.')
    main()
