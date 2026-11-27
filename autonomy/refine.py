"""Finite, resumable exploration. Repeated inputs are never retried as progress."""
import csv
import io
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from .common import VERSION, atomic, center, digest, pad, read, union, intersection, area

STAGES=('coverage','context','detail','contrast')
MAX_JOBS_PER_PAGE_STAGE=96


def snapshot():
    mem={}
    for line in Path('/proc/meminfo').read_text().splitlines():
        fields=line.replace(':','').split()
        if fields[0] in ('MemAvailable','MemTotal','SwapFree'):mem[fields[0]+'_mib']=int(fields[1])//1024
    status=Path('/proc/self/status').read_text().splitlines()
    for line in status:
        if line.startswith(('VmRSS:','VmHWM:')):mem[line.split(':')[0]+'_mib']=int(line.split()[1])//1024
    mem.update(time=time.time(),filesystem_free_mib=shutil.disk_usage(Path(__file__).resolve()).free//1024**2)
    return mem


def plans(report,stage,completed=()):
    completed=set(completed);jobs=[]
    for index,p in enumerate(report['pages'],1):
        w,h=p['width'],p['height'];spec=[]
        if stage=='coverage':
            # Different crop geometry from the preceding seven-view run. This
            # covers pixels without requiring an already detected price/text.
            for y in (0,.4):
                for x in (0,.35):spec.append(('coverage',[round(x*w),round(y*h),min(w,round((x+.65)*w)),min(h,round((y+.6)*h))],[]))
        else:
            byprice={x['id']:x for x in p['prices']}
            for o in p['obligations']:
                b=o['box']
                if stage=='context':
                    extras=[]
                    if o['kind']=='price':
                        price=byprice[o['id']]
                        ids=[x['description_id'] for x in price.get('association_options',[])[:2]]
                        extras=[d['box'] for d in p['descriptions'] if d['id'] in ids]
                    box=pad(union([b]+extras),w,h,x=w*.05,y=h*.035)
                elif stage=='detail':
                    box=pad(b,w,h,x=max((b[2]-b[0])*.65,60),y=max((b[3]-b[1])*.5,30))
                else:
                    box=pad(b,w,h,x=max((b[2]-b[0])*.85,85),y=max((b[3]-b[1])*.7,40))
                spec.append((stage,box,[o['id']]))
        seen=set()
        for kind,box,targets in spec[:MAX_JOBS_PER_PAGE_STAGE]:
            key=digest([VERSION,p['image'],stage,box])[:24]
            if key in seen or key in completed:continue
            seen.add(key)
            jobs.append({'id':p['id']+'-'+key,'key':key,'stage':stage,'kind':kind,'box':box,
                         'page_id':p['id'],'page_index':index,'source_sha256':p['image'],'targets':targets})
    return jobs


def make_runtime(root,state):
    """Reuse pinned OCR wheels; install only into this version's user directory."""
    root=Path(root);state=Path(state);ocr=root/'ocr'
    identity=digest((ocr/'runtime.json').read_bytes())+sys.implementation.cache_tag
    candidates=[state/'python-pakete',Path.home()/'angebotsfinder-mehrseiten-058/zustand/python-pakete',Path.home()/'angebotsfinder-mehrseiten-055/zustand/python-pakete',
                Path.home()/'angebotsfinder-mehrseiten-056/zustand/python-pakete',
                Path.home()/'angebotsfinder-mehrseiten-052/zustand/python-pakete',
                Path.home()/'angebotsfinder-preisanker-044/249bca7ee842710b/zustand/python-pakete']
    ready=next((p for p in candidates if (p/'READY').is_file() and (p/'READY').read_text()==identity),None)
    if ready is None:
        target=state/'python-pakete';partial=state/'python-pakete-neu'
        if target.is_symlink() or partial.is_symlink():raise ValueError('Verknüpfter Laufzeitpfad')
        if partial.exists():shutil.rmtree(partial)
        partial.mkdir(mode=0o700)
        subprocess.run([sys.executable,'-I',str(ocr/'pip.pyz'),'--isolated','install','--disable-pip-version-check',
                        '--index-url','https://pypi.org/simple','--only-binary=:all:','--no-deps','--no-compile','--ignore-installed',
                        '--cache-dir',str(state/'download-cache'),'--target',str(partial),*read(ocr/'runtime.json')],check=True)
        if target.exists():shutil.rmtree(target)
        partial.rename(target);(target/'READY').write_text(identity);ready=target
    sys.path[:0]=[str(ocr),str(ready)]
    from ocr_engine import make_engine
    return make_engine(ocr)


def tesseract_read(image,job):
    """Optional independent engine, using locally installed language data only."""
    if not shutil.which('tesseract'):return []
    import re
    raw=io.BytesIO();image.save(raw,'PNG')
    psm='6' if job['stage'] in ('detail','contrast') else '11'
    env=dict(os.environ,OMP_THREAD_LIMIT='2')
    process=subprocess.run(['tesseract','stdin','stdout','-l','eng','--psm',psm,'tsv'],input=raw.getvalue(),
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=55,env=env)
    if process.returncode:raise RuntimeError('Lokale Tesseract-Lesung fehlgeschlagen: '+process.stderr.decode(errors='replace')[-250:])
    # Tesseract TSV is not CSV-quoted. A literal quotation mark in flyer text
    # must not consume subsequent rows and turn the TSV into product text.
    rows=csv.DictReader(io.StringIO(process.stdout.decode(errors='replace')),delimiter='\t',quoting=csv.QUOTE_NONE);groups={};lines=[]
    sx,sy=job.get('scale_xy',[1,1]);bx,by=job['box'][:2]
    def append(text,box,score,kind):
        lines.append({'id':job['id']+'-tess-'+str(len(lines)),'text':text,'box':box,'score':score,
                      'engine':'tesseract','job_id':job['id'],'view':200,'variant':kind})
    for row in rows:
        if row['level']!='5' or not row['text'].strip():continue
        conf=max(0,float(row['conf']))/100
        x,y,w,h=[int(row[k]) for k in ('left','top','width','height')]
        box=[bx+x/sx,by+y/sy,bx+(x+w)/sx,by+(y+h)/sy]
        text=row['text'].strip();append(text,box,conf,'word')
        key=tuple(row[k] for k in ('page_num','block_num','par_num','line_num'))
        groups.setdefault(key,[]).append((text,box,conf))
    for row in groups.values():
        if len(row)<2:continue
        text=' '.join(r[0] for r in row)
        append(text,union([r[1] for r in row]),sum(r[2] for r in row)/len(row),'line')
    return lines


def perform(job,image,engine=None,tesseract=True):
    from PIL import Image,ImageOps
    b=job['box'];patch=image.crop(tuple(b));w,h=patch.size
    scale=min(2,1800/max(w,h));scale=max(1,scale)
    view=patch.resize((round(w*scale),round(h*scale)),Image.Resampling.LANCZOS)
    sx,sy=view.width/w,view.height/h
    if job['stage']=='contrast':view=ImageOps.autocontrast(ImageOps.grayscale(view)).convert('RGB')
    lines=[]
    if engine is not None:
        import numpy as np
        result=engine(np.asarray(view),use_cls=False,text_score=.35,box_thresh=.4)
        if result.boxes is not None:
            for poly,text,score in zip(result.boxes,result.txts,result.scores):
                points=poly.tolist()
                box=[b[0]+min(p[0] for p in points)/sx,b[1]+min(p[1] for p in points)/sy,
                     b[0]+max(p[0] for p in points)/sx,b[1]+max(p[1] for p in points)/sy]
                lines.append({'id':job['id']+'-ppocr-'+str(len(lines)),'text':str(text),'box':box,'score':float(score),
                              'engine':'ppocr','job_id':job['id'],'view':100,'variant':job['stage']})
    errors=[]
    if tesseract:
        try:lines+=tesseract_read(view,dict(job,scale_xy=[sx,sy]))
        except (RuntimeError,subprocess.TimeoutExpired) as exc:errors.append(str(exc))
    if engine is None and not shutil.which('tesseract'):raise RuntimeError('Kein OCR-Verfahren verfügbar')
    return {'job':job,'lines':lines,'scale_xy':[sx,sy],'input_size':list(view.size),
            'errors':errors,'finished':time.time(),'resources':snapshot()}


def fingerprint(report):
    return digest([[(p['id'],p['value_cents'],p['role'],p.get('description_id'),p['status'])
                    for p in page['prices'] if not p.get('duplicate_of')] for page in report['pages']])


REFRESH_SECONDS=600


def local_loop(root,state,engine_factory=None,only_tesseract=False):
    from .pipeline import analyse
    root=Path(root);state=Path(state);iteration=read(state/'iteration.json',{'version':VERSION,'completed_stages':[],'history':[]})
    report=analyse(root,state);engine=None
    if not only_tesseract:
        if snapshot().get('MemAvailable_mib',9999)<512:raise MemoryError('OCR wartet auf freien Arbeitsspeicher')
        engine=(engine_factory or make_runtime)(__import__('util').ROOT,state)
    from PIL import Image
    for stage in STAGES:
        if stage in iteration['completed_stages']:continue
        done={r['job']['key'] for path in (state/'ocr-checkpoints').glob('*.json') if (r:=read(path))}
        jobs=plans(report,stage,done)
        before=fingerprint(report);started=time.monotonic();refreshed=started
        for i,job in enumerate(jobs,1):
            resource=snapshot()
            if resource.get('MemAvailable_mib',9999)<384:
                # Resource pressure is retried by the controller's detached
                # monitor. Completed crops are never submitted again.
                raise MemoryError('OCR wartet auf freien Arbeitsspeicher')
            atomic(state/'status.json',{'version':VERSION,'state':'running','text':f'Automatische OCR · {stage} · {i}/{len(jobs)}',
                                        'done':i-1,'total':len(jobs),'updated':time.time()})
            if not only_tesseract and engine is None:engine=(engine_factory or make_runtime)(__import__('util').ROOT,state)
            with Image.open(root/'inputs'/('seite-'+str(job['page_index'])+'.jpg')) as source:
                record=perform(job,source.convert('RGB'),engine=engine)
            atomic(state/'ocr-checkpoints'/(job['id']+'.json'),record)
            # New descriptions are reconstructed from fresh local OCR, not from
            # a previous chosen price/text relation.
            if engine is not None and job['stage'] in ('coverage','context'):
                try:
                    import price_pipeline as parser
                    lines=parser.deduplicate(record['lines'])
                    for line in lines:line['id']=job['id']+'-'+line['id']
                    blocks=parser.descriptions(lines,[],report['pages'][job['page_index']-1]['width'],
                                               read(root/'seed/baseline.json')['pages'][job['page_index']-1]['text_height'])
                    for d in blocks:
                        d['id']=job['page_id']+'-new-'+digest([d['box'],d['text']])[:16]
                        d['source_job_id']=job['id']
                    atomic(state/'description-checkpoints'/(job['id']+'.json'),{'descriptions':blocks})
                except (ValueError,KeyError) as exc:
                    record['errors'].append('Textgruppierung: '+str(exc));atomic(state/'ocr-checkpoints'/(job['id']+'.json'),record)
            # Zwischenstand für Webseite/Datenbank höchstens alle 10 Minuten: Die Ausschnitte dieser Stufe stehen fest;
            # eine Neuberechnung aller Seiten nach je 4 Ausschnitten kostete bei ~280 Seiten viele Stunden.
            if time.monotonic()-refreshed>=REFRESH_SECONDS:report=analyse(root,state);refreshed=time.monotonic()
        report=analyse(root,state);after=fingerprint(report)
        iteration['completed_stages'].append(stage)
        iteration['history'].append({'stage':stage,'jobs':len(jobs),'changed':before!=after,'pending':report['totals']['pending'],
                                     'fingerprint':after,'seconds':round(time.monotonic()-started,2)})
        atomic(state/'iteration.json',iteration)
        atomic(state/'runtime.json',{'latest':snapshot(),'local_history':iteration['history'],
                                    'independent_cpu_engine_available':bool(shutil.which('tesseract')),
                                    'previous_power_observation':{'source':'HA-Screenshot vom Nutzer, 25.11.2026',
                                                                  'approx_idle_w':7.6,'approx_active_w':[10,14],'approx_peaks_w':20,
                                                                  'energy_kwh':None,'five_minute_aggregation':True}})
        # Finite strategy exhaustion is distinct from a successful validation.
        # Even no-progress stages advance to a different crop/contrast strategy.
    return analyse(root,state)


def vision_plan(report,scope=None):
    """Bildmodell-Aufgaben: Abdeckung immer, sonst Vollprüfung oder nur Unklares.

    scope='voll'     : jede Zeile und 4 Objektansichten je Seite (Bewertungsläufe, wenige Seiten)
    scope='gezielt'  : nur Zeilen mit offenen Befunden/Widersprüchen und Objektansichten genau dort
    Ohne Angabe: 'voll' bis 12 Seiten, sonst 'gezielt' (Wochenlauf mit allen Seiten).
    """
    scope=scope or ('voll' if len(report['pages'])<=12 else 'gezielt')
    grouped={}
    for index,p in enumerate(report['pages'],1):
        w,h=p['width'],p['height'];byid={v['id']:v for v in p['prices']}
        def add(kind,box,targets=(),focus=None,description=None,**extra):
            box=[max(0,round(box[0])),max(0,round(box[1])),min(w,round(box[2])),min(h,round(box[3]))]
            if box[0]>=box[2] or box[1]>=box[3]:return
            key=digest([VERSION,p['image'],kind,box,extra])[:20]
            ident=p['id']+'-v-'+key
            if ident in grouped:
                grouped[ident]['targets']=sorted(set(grouped[ident]['targets'])|set(targets));return
            grouped[ident]=dict(id=ident,kind=kind,box=box,targets=sorted(set(targets)),focus_boxes=focus or [box],description_id=description,
                               page_id=p['id'],page_index=index,source_sha256=p['image'],original='seite-'+str(index)+'.jpg',**extra)
        # Price coverage does not require any pre-detected article or price.
        for y in (0,.43):add('coverage',[0,y*h,w,min(h,(y+.57)*h)])
        masks=[v['box'] for v in p['prices']]+[d['box'] for d in p['descriptions']]
        open_ids={i for o in p['obligations'] for i in [o['id']]+o.get('price_ids',[])+o.get('description_ids',[])}
        if scope=='voll':
            for y in (0,.42):
                for x in (0,.42):add('object_scan',[x*w,y*h,min(w,(x+.58)*w),min(h,(y+.58)*h)],mask_boxes=masks)
        for row in p['rows']:
            if scope!='voll' and row['id'] not in open_ids and not open_ids.intersection(row['price_ids']):continue
            add('association',pad(row['box'],w,h,x=w*.045,y=h*.025),row['price_ids'] or [row['id']],
                focus=[row['box']],description=row['description_id'])
        for c in p.get('widersprueche',[]):
            if not c.get('box'):continue
            if 'object_scan' in c['strategies'] or (scope!='voll' and c['kind']=='freier_preis_neben_freier_beschreibung'):
                add('object_scan',pad(c['box'],w,h,x=w*.08,y=h*.06),c['price_ids']+c['description_ids'],mask_boxes=masks)
            if 'association' in c['strategies']:
                add('association',pad(c['box'],w,h,x=w*.05,y=h*.03),c['price_ids'] or c['description_ids'],focus=[c['box']])
        for o in p['obligations']:
            b=o['box'];price=byid.get(o['id'])
            # A measured isolated numeric component supplies the location. The
            # numeric reader is never asked to establish role or ownership.
            others=[v for v in p['prices'] if v['id']!=o['id'] and not v.get('duplicate_of') and
                    intersection(v['box'],b)/max(1,min(area(v['box']),area(b)))>.3]
            if price and price.get('pure') and price.get('form') in ('decimal','compact') and not others and set(o['reasons'])&{'amount_reading','conflicting_readings'}:
                add('amount',b,[o['id']],roi_kind='single_currency_token',roi_verified=True,token_count=1,
                    verification_method='isolated_measured_ocr_numeric_component')
            elif price and not price.get('description_id'):
                add('association',pad(b,w,h,x=w*.22,y=h*.16),[o['id']])
            elif o['kind']=='variant':add('variant',pad(b,w,h,x=w*.08,y=h*.06),[o['id']])
    tasks=list(grouped.values())
    return {'version':VERSION,'tasks':tasks,'scope':scope,'inference_inputs':'original_pixels_with_declared_text_masks_for_object_mode',
            'max_refinement_rounds':2,'models_required':2,'no_expected_amounts_or_product_words_in_prompts':True,
            'deduplicated':True,'unique_tasks':len(tasks),'page_count':len(report['pages'])}
