"""Detached CPU stages and final reconciliation; no manual offer approvals."""
import fcntl
import os
import sys
import time
import traceback
from pathlib import Path
if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    __package__='autonomy'
from .common import VERSION,atomic,digest,read
from .pipeline import analyse,bundle,initialize
from .refine import local_loop,vision_plan
from .activity import register


def cpu(root,state,only_tesseract=False):
    root=Path(root);state=Path(state);initialize(root,state)
    register(state,'cpu')
    with (state/'cpu.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        if read(state/'cpu-ready.json',{}).get('version')==VERSION:return
        try:
            try:os.nice(10)
            except OSError:pass
            local_loop(root,state,only_tesseract=only_tesseract)
            report=analyse(root,state)
            scope=read(root/'testplan.json',{}).get('execution',{}).get('pruefumfang')
            plan=vision_plan(report,scope);atomic(state/'vision-plan.json',plan)
            atomic(state/'cpu-ready.json',{'version':VERSION,'plan_sha256':digest((state/'vision-plan.json').read_bytes())})
            atomic(state/'status.json',{'version':VERSION,'state':'cpu_ready','text':'Lokale Nachprüfung abgeschlossen · Bildmodelle werden vorbereitet',
                                        'known_unresolved':report['totals']['pending'],'updated':time.time()})
        except Exception as exc:
            atomic(state/'error.json',{'phase':'cpu','error':str(exc),'traceback':traceback.format_exc(),'time':time.time()})
            atomic(state/'status.json',{'version':VERSION,'state':'resource_wait' if isinstance(exc,MemoryError) else 'error',
                                        'text':str(exc),'updated':time.time()})
            raise


def finish(root,state,skip_vision=False):
    root=Path(root);state=Path(state)
    register(state,'finish')
    if skip_vision:
        raw={'observations':[],'plan_sha256':digest((state/'vision-plan.json').read_bytes())}
        status={'status':'done','restoration':{'needed':False}}
    else:
        raw=read(state/'vision-evidence/bericht.json');status=read(state/'jetson-status.json')
    if status.get('status')!='done' or status.get('restoration',{}).get('needed'):
        raise ValueError('Bildlesung oder Wiederherstellung noch offen')
    if raw['plan_sha256']!=digest((state/'vision-plan.json').read_bytes()):raise ValueError('Bildbericht gehört zu einem anderen Prüfplan')
    expected=read(root/'testplan.json')['models'];sources={p['image'] for p in read(root/'seed/observations.json')['pages']}
    for o in raw['observations']:
        if o['model'] not in expected or o['model_digest'].removeprefix('sha256:')!=expected[o['model']] or o['source_sha256'] not in sources:
            raise ValueError('Unbekannte Bildmodell-Belege')
    if not skip_vision:atomic(state/'vision-observations.json',raw)
    report=analyse(root,state)
    # One final CPU pass for contradictions newly discovered by the two VLMs.
    # It has its own checkpoint namespace and is not re-entered on resume.
    iteration=read(state/'iteration.json',{'completed_stages':[],'history':[]})
    if 'post_vision' not in iteration['completed_stages'] and report['totals']['pending']:
        from .refine import plans,perform,make_runtime,snapshot
        engine=None
        for job in plans(report,'post_vision'):
            dest=state/'ocr-checkpoints'/(job['id']+'.json')
            if dest.exists():continue
            atomic(state/'status.json',{'version':VERSION,'state':'running','text':'Abschließende lokale Nachprüfung · '+job['id'],'updated':time.time()})
            if engine is None:engine=make_runtime(__import__('util').ROOT,state)
            from PIL import Image
            with Image.open(root/'inputs'/('seite-'+str(job['page_index'])+'.jpg')) as im:
                atomic(dest,perform(job,im.convert('RGB'),engine))
        iteration['completed_stages'].append('post_vision');atomic(state/'iteration.json',iteration)
        report=analyse(root,state)
    pending=report['totals']['pending']
    outcome='complete' if not pending else 'exhausted'
    text='Alle bekannten Preisaufgaben automatisch geprüft.' if not pending else f'Nachprüfung beendet: {pending} Befunde nach allen Verfahren noch offen; Ergebnisse bleiben erhalten.'
    atomic(state/'complete.json',{'version':VERSION,'outcome':outcome,'known_unresolved':pending,
                                 'accuracy_percentage':None,'human_review_required':False,'finished':time.time(),
                                 'original_anchors_retained':report['all_original_anchors_retained']})
    report['validation']['state']='known_constraints_satisfied' if not pending else 'strategies_exhausted'
    if pending:
        for p in report['pages']:
            for price in p['prices']:
                if price['status']=='pending':price['status']='exhausted'
            for row in p['rows']:
                if row['status']=='pending':row['status']='exhausted'
    atomic(state/'analysis.json',report)
    from .pipeline import write_csv
    from .ui import write_html
    write_csv(state,report);write_html(state,report)
    atomic(state/'status.json',{'version':VERSION,'state':outcome,'text':text,'known_unresolved':pending,'updated':time.time()})
    bundle(state,root)
    return report


if __name__=='__main__':
    from util import ROOT,STATE,WORK
    if sys.argv[1:]==['cpu']:cpu(WORK,STATE)
    elif sys.argv[1:]==['finish']:finish(WORK,STATE)
    else:raise SystemExit('cpu oder finish erwartet')
