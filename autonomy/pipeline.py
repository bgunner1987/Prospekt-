"""Replay all recorded observations, append new evidence, report every gap."""
import copy
import csv
import io
import json
import os
import time
import zipfile
from pathlib import Path
from .common import VERSION, atomic, digest, read
from .ledger import analyse_page


def validated_observations(observations,expected_models,source_hashes):
    unique={};collisions=set();duplicates=0
    for raw in observations:
        if not raw.get('key'):continue
        item=copy.deepcopy(raw);key=item['key']
        identity=digest([item.get('model'),item.get('model_digest'),item.get('source_sha256'),item.get('geometry'),item.get('raw_response'),item.get('purpose','price')])
        if key in unique:
            duplicates+=1
            if unique[key]['_payload_identity']!=identity:collisions.add(key)
            unique[key]['target_ids']=sorted(set(unique[key].get('target_ids',[]))|set(item.get('target_ids',[])))
            continue
        model=item.get('model','');expected=expected_models.get(model)
        family='qwen' if model.startswith('qwen') else 'gemma' if model.startswith('gemma') else None
        revision=str(item.get('model_digest','')).removeprefix('sha256:')
        item['identity_verified']=bool(expected and revision==str(expected).removeprefix('sha256:') and family and item.get('source_sha256') in source_hashes)
        item['model_family']=family;item['_payload_identity']=identity;unique[key]=item
    for key in collisions:unique[key]['identity_verified']=False
    audit={'unique_raw_requests':len(unique),'duplicate_raw_rows':duplicates,'conflicting_raw_keys':sorted(collisions),
           'verified_model_families':sorted({o['model_family'] for o in unique.values() if o['identity_verified']}),
           'unverified_raw_keys':sorted(k for k,o in unique.items() if not o['identity_verified'])}
    return list(unique.values()),audit


def initialize(root, state):
    root=Path(root);state=Path(state);state.mkdir(parents=True,exist_ok=True)
    seed=root/'seed';source=read(seed/'observations.json');baseline=read(seed/'baseline.json')
    if len(source['pages'])!=len(baseline['pages']):raise ValueError('Beobachtungen und OCR-Seitenzahl weichen ab')
    (state/'input').mkdir(exist_ok=True)
    for i,(p,b) in enumerate(zip(source['pages'],baseline['pages']),1):
        image=root/'inputs'/('seite-'+str(i)+'.jpg')
        if digest(image.read_bytes())!=p['image'] or b['sha256']!=p['image']:raise ValueError('Beobachtungen gehören zu einer anderen Originalseite')
        dest=state/'input'/image.name
        if dest.exists():
            if digest(dest.read_bytes())!=p['image']:raise ValueError('Vorhandenes Originalbild passt nicht zum Auftrag')
        else:dest.write_bytes(image.read_bytes())
    source_id=digest([digest((seed/'observations.json').read_bytes()),digest((seed/'baseline.json').read_bytes())])
    previous=read(state/'source.json')
    if previous and previous.get('id')!=source_id:raise ValueError('Anderer Ausgangsbericht im Versionsordner')
    atomic(state/'source.json',{'id':source_id,'version':VERSION,'source_version':source.get('version','fresh_original_pages'),
                              'mode':'fresh_page_evidence_without_old_assignments' if not (root/'recorded056').exists() else 'compatible_recorded_evidence_replay',
                              'seed_sha256':digest((seed/'observations.json').read_bytes())})


def _failed_page(page, baseline, exc):
    import traceback
    frames=traceback.extract_tb(exc.__traceback__)
    where=f'{Path(frames[-1].filename).name}:{frames[-1].lineno}' if frames else '?'
    error={'art':type(exc).__name__,'fehler':str(exc)[:500],'ort':where,'traceback':traceback.format_exc()[-4000:]}
    empty=dict(page,descriptions=[],prices=[],objects=[],container_candidates=[])
    try:
        n=analyse_page(empty,{'lines':[],'text_height':baseline.get('text_height',40)},[],[])
    except Exception:
        # Auch die leere Auswertung scheitert: feste Minimalseite mit derselben Struktur.
        n={k:page.get(k) for k in ('id','image','width','height','retailer','printed_page','metadata') if k in page}
        n.update(objects=[],container_candidates=[],descriptions=[],prices=[],evidence_graph={},global_assignment_changes=[],
                 rows=[],ignored_texts=[],ignored_numeric_texts=[],obligations=[],vision_corrections=[],unlinked_prices=[],
                 coverage={'price_occurrences':0,'sale_occurrences':0,'auto_validated':0,'pending':0,'descriptions':0,
                           'original_anchors':0,'original_anchors_retained':0,'original_anchors_lost':[],'by_role':{},
                           'physical_price_groups':0,'independent_ocr_families':[]})
    n['analysefehler']=error
    n.setdefault('obligations',[]).append({'id':page['id']+'-analysefehler','kind':'analysefehler',
                                           'box':[0,0,page.get('width',0),page.get('height',0)],
                                           'reasons':['Seite nicht ausgewertet: '+error['art']+' in '+where+': '+error['fehler']]})
    return n


def analyse(root, state):
    root=Path(root);state=Path(state)
    original=read(root/'seed/observations.json');baseline=read(root/'seed/baseline.json')
    observations=[dict(o,evidence_version='0.5.6') for o in read(root/'recorded056/vision-observations.json',{}).get('observations',[])]
    observations=observations+read(state/'vision-observations.json',{}).get('observations',[])
    expected=read(root/'testplan.json',{}).get('models') or read(Path(__file__).resolve().parents[1]/'testplan.json',{}).get('models',{})
    observations,evidence_audit=validated_observations(observations,expected,{p['image'] for p in original['pages']})
    report={'version':VERSION,'algorithm':'price-inventory-and-autonomous-constraints-060',
            'created':time.time(),'source':read(state/'source.json'),'pages':[],
            'database_import':False,'production_ready':False,'human_review_required':False,
            'model_evidence':'fresh_originals_060','evidence_audit':evidence_audit,
            'notes':['Offene Fälle werden automatisch mit anderen Ansichten und Verfahren untersucht.',
                     'Automatische Validierung bezeichnet bestandene Belegprüfungen; eine fehlerfreie Vollerkennung wird daraus nicht behauptet.',
                     'Mehrere Ansichten derselben OCR zählen als eine Modellfamilie.']}
    for i,(p,b) in enumerate(zip(original['pages'],baseline['pages']),1):
        seed=read(root/'seed/ocr-merged'/('seite-'+str(i)+'.json'),{})
        if seed and seed.get('source_sha256')!=p['image']:raise ValueError('Detail-OCR passt nicht zum Original')
        extra=list(seed.get('lines',[]))
        # Textebene des Original-PDFs (exakter Text mit Wortpositionen), sofern vorhanden. Sie zählt nicht als
        # unabhängige OCR; ledger.inventory lässt sie erst gelten, wenn die OCR sie auf dieser Seite bestätigt.
        native=read(root/'seed/native-text'/('seite-'+str(i)+'.json'),{})
        if native and native.get('source_sha256')!=p['image']:raise ValueError('Textebene passt nicht zum Original')
        extra+=list(native.get('lines',[]))
        for path in sorted((root/'recorded056/ocr-checkpoints').glob(p['id']+'-*.json'))+sorted((state/'ocr-checkpoints').glob(p['id']+'-*.json')):
            item=read(path)
            if item['job']['source_sha256']!=p['image']:raise ValueError('OCR-Speicherpunkt gehört zu einem anderen Bild')
            extra+=item.get('lines',[])
        from .ledger import expand_lines,line_readings
        literal,_=line_readings(expand_lines(list(b['lines'])+extra),b.get('text_height',40))
        # A new amount can enter the ledger from VLMs only after two different
        # model families agree on amount and original-image location. A single
        # caption is retained as evidence but cannot manufacture an offer.
        from .common import intersection,area
        for obs in observations:
            if obs.get('source_sha256')!=p['image'] or obs.get('status')!='observed' or not obs.get('identity_verified') or obs.get('purpose') in ('objects','amount'):continue
            for value in obs.get('prices',[]):
                corroborated=any(other.get('source_sha256')==p['image'] and other.get('model_family')!=obs.get('model_family') and
                                 other.get('status')=='observed' and other.get('identity_verified') and other.get('purpose') not in ('objects','amount') and any(v['value_cents']==value['value_cents'] and
                                 intersection(v['box'],value['box'])/max(1,min(area(v['box']),area(value['box'])))>.55 for v in other.get('prices',[]))
                                 for other in observations)
                # Older broad crops sometimes placed the same price over a
                # neighbour. Keep every raw response, but require a measured
                # local OCR witness before creating another occurrence.
                witnessed=any(r['value_cents']==value['value_cents'] and
                              intersection(r['box'],value['box'])/max(1,min(area(r['box']),area(value['box'])))>.6 and
                              abs((r['box'][1]+r['box'][3]-value['box'][1]-value['box'][3])/2)<max(1,r['box'][3]-r['box'][1])*.8
                              for r in literal if r['engine'] in ('ppocr','tesseract'))
                fresh_consensus=obs.get('evidence_version')==VERSION and any(
                    other.get('evidence_version')==VERSION and other.get('task_id')==obs.get('task_id') and
                    other.get('source_sha256')==p['image'] and other.get('model_family')!=obs.get('model_family') and
                    other.get('status')=='observed' and other.get('identity_verified') and other.get('purpose') not in ('objects','amount') and any(v['value_cents']==value['value_cents'] and v['role']==value['role'] and
                    intersection(v['box'],value['box'])/max(1,min(area(v['box']),area(value['box'])))>.55 and
                    min(area(v['box']),area(value['box']))/max(1,max(area(v['box']),area(value['box'])))>.35 for v in other.get('prices',[]))
                    for other in observations)
                if corroborated and (witnessed or fresh_consensus):extra.append({'id':obs['key']+'-'+str(len(extra)),'text':value['raw'],'box':value['box'],
                                               'score':.95,'engine':obs['model_family'],'view':300,'source_raw_key':obs['key'],
                                               'origin':'derived_model_projection','counts_as_independent_ocr':False})
        enriched=copy.deepcopy(p)
        enriched['objects']=list(enriched.get('objects') or [])
        enriched['require_model_revision_verification']=True
        from .graph import valid_box
        for obs in observations:
            if obs.get('purpose')!='objects' or obs.get('source_sha256')!=p['image'] or obs.get('status')!='observed':continue
            for index,obj in enumerate(obs.get('objects',[])):
                if not valid_box(obj.get('box')):continue
                enriched['objects'].append(dict(obj,id=p['id']+'-object-'+digest([obs['key'],index])[:16],
                    source_raw_key=obs['key'],model_family=obs.get('model_family'),identity_verified=obs.get('identity_verified',False)))
        # New blocks are only measured OCR text. Existing text blocks are not
        # replaced by a model's paraphrase or a previous association.
        for path in sorted((root/'recorded056/description-checkpoints').glob(p['id']+'-*.json'))+sorted((state/'description-checkpoints').glob(p['id']+'-*.json')):
            for d in read(path,{}).get('descriptions',[]):
                from .common import intersection,area
                if not any(intersection(d['box'],o['box'])/max(1,min(area(d['box']),area(o['box'])))>.5 for o in enriched['descriptions']):
                    enriched['descriptions'].append(d)
        try:
            n=analyse_page(enriched,b,extra,observations)
        except Exception as exc:
            # Ein Programmfehler auf einer Seite hält nicht den ganzen Lauf an: Die Seite bleibt mit einem offenen
            # Befund "analysefehler" (samt Fundstelle) im Bericht, alle anderen Seiten werden normal ausgewertet.
            n=_failed_page(enriched,b,exc)
        # Remove bulky legacy suggestions from the new interface, retaining
        # their raw evidence in the source seed supplied with this release.
        for key in ('candidates','legacy','views','issues'):n.pop(key,None)
        report['pages'].append(n)
    from .variants import attach
    from .assignment import contradictions,apply_contradictions
    from .belege import attach_evidence
    finished=[]
    for page in report['pages']:
        try:
            page=attach(page)
            for group in page['variant_groups']:
                for variant in group['variants']:
                    if variant['status']!='auto_validated':
                        page['obligations'].append({'id':variant['id'],'kind':'variant','box':variant['box'],'reasons':variant['checks']})
            apply_contradictions(page,contradictions(page))
            attach_evidence(page)
        except Exception as exc:
            # Wie oben: eine Seite mit Programmfehler bleibt offen, der Lauf geht weiter.
            page=_failed_page(page,{'lines':[],'text_height':40},exc)
            page.update(attach(page) if 'variant_groups' not in page else {})
            page.setdefault('widersprueche',[])
            try:attach_evidence(page)
            except Exception:pass
        finished.append(page)
    report['pages']=finished
    for page in report['pages']:
        page['coverage']['pending']=len(page['obligations'])
        page['coverage']['auto_validated']=sum(p['status']=='auto_validated' for p in page['prices'])
        page['coverage']['contradictions']=len(page['widersprueche'])
    report['variant_totals']={k:sum(p['variant_coverage'][k] for p in report['pages']) for k in ('groups','variants','validated','pending')}
    report['prior_validation']=read(root/'recorded056/analysis.json',{}).get('validation',{})
    report['model_evidence']='fresh_originals_060' if not (root/'recorded056').exists() else 'compatible_recorded_evidence_replay'
    report['graph_totals']={'containers':sum(len(p.get('container_candidates',[])) for p in report['pages']),
                            'physical_price_groups':sum(len(p.get('evidence_graph',{}).get('physical_price_groups',[])) for p in report['pages']),
                            'object_description_links':sum(len(p.get('evidence_graph',{}).get('object_description_links',[])) for p in report['pages'])}
    report['totals']={k:sum(p['coverage'][k] for p in report['pages']) for k in
                      ('price_occurrences','sale_occurrences','auto_validated','pending','original_anchors','original_anchors_retained','contradictions')}
    report['seiten_mit_analysefehler']=[dict(p['analysefehler'],seite=i,id=p['id']) for i,p in enumerate(report['pages'],1) if p.get('analysefehler')]
    report['all_original_anchors_retained']=all(not p['coverage']['original_anchors_lost'] for p in report['pages'])
    if not report['all_original_anchors_retained']:raise RuntimeError('Rückschritt erkannt: ursprüngliche Preisanker fehlen')
    report['validation']={'state':'known_constraints_satisfied' if report['totals']['pending']==0 else 'automatic_recheck',
                          'known_unresolved':report['totals']['pending'],'accuracy_percentage':None,
                          'completeness_certified':False,'reason':'Unbekannte OCR-Auslassungen erlauben keine 100-Prozent-Zusage.'}
    report['iteration']=read(state/'iteration.json',{})
    report['runtime']=read(state/'runtime.json',{})
    report['gpu']=read(state/'jetson-status.json',{})
    try:
        # Angebotsdatenbank für Suche, Speisepläne und Einkaufslisten (Fehler hier stoppen nie die Erkennung).
        import datenbank
        report['datenbank']={'datensaetze':datenbank.import_analysis(state,report,lauf=(report.get('source') or {}).get('id'))}
    except Exception as exc:
        report['datenbank']={'fehler':str(exc)[:300]}
    atomic(state/'analysis.json',report)
    write_csv(state,report)
    from .ui import write_html
    write_html(state,report)
    return report


def write_legacy_csv(state,report):
    out=io.StringIO(newline='');writer=csv.writer(out,delimiter=';')
    writer.writerow(['Händler','PDF-Seite','Produkttext','Ohne App EUR','App EUR','Referenz EUR','Bonus EUR','Ungeklärt EUR','Status','Beleg-IDs'])
    def literal(value):
        value=str(value)
        return "'"+value if value.lstrip().startswith(('=','+','-','@')) else value
    for page in report['pages']:
        for row in page['rows']:
            values=[' | '.join(format(p['value_cents']/100,'.2f').replace('.',',') for p in row[k]) for k in
                    ('without_app','with_app','reference','bonus','unclear')]
            writer.writerow([page['retailer'],page['printed_page'],literal(row['text']),*values,row['status'],' | '.join(row['price_ids'])])
        for price in page['prices']:
            if price['id'] in page['unlinked_prices']:
                writer.writerow([page['retailer'],page['printed_page'],'Noch ohne eindeutige Beschreibung','','','','',format(price['value_cents']/100,'.2f').replace('.',','),price['status'],price['id']])
    temp=Path(state)/'preisuebersicht.csv.tmp';temp.write_bytes(b'\xef\xbb\xbf'+out.getvalue().encode());temp.replace(Path(state)/'preisuebersicht.csv')


def write_csv(state,report):
    from .variant_export import write_csv as variants_csv
    variants_csv(state,report)


DIAGNOSE_FILE_LIMIT=40*1024**2
DIAGNOSE_LOG_TAIL=512*1024
DIAGNOSE_IMAGE_BUDGET=25*1024**2


def bundle(state,root=None,code_root=None,full=False):
    """Diagnose-ZIP. Standard: kurz (Berichte, Status, Fehler mit Fundstelle, Protokollenden; keine Bilder/PDFs),
    damit sie sich verschicken lässt. full=True: zusätzlich Seitenbilder, Speicherpunkte, Ausschnitte und Quell-PDFs."""
    state=Path(state);code_root=Path(code_root) if code_root else Path(__file__).resolve().parents[1]
    root=Path(root) if root else state/'work' if (state/'work/seed/observations.json').is_file() else code_root
    import tempfile
    fd,name=tempfile.mkstemp(prefix='.export-',suffix='.part',dir=state);os.close(fd)
    temp=Path(name);manifest={};skipped={}
    with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        def add(path,name):
            size=path.stat().st_size
            if not full and size>DIAGNOSE_FILE_LIMIT:
                skipped[name]=size;return
            data=path.read_bytes();z.writestr(name,data);manifest[name]={'bytes':len(data),'sha256':digest(data)}
        def tail(path,name):
            size=path.stat().st_size
            with path.open('rb') as f:
                if size>DIAGNOSE_LOG_TAIL:f.seek(size-DIAGNOSE_LOG_TAIL)
                data=f.read()
            z.writestr(name,data);manifest[name]={'bytes':len(data),'sha256':digest(data),'ende_von':size}
        for n in ('analysis.json','source.json','status.json','iteration.json','runtime.json','vision-observations.json',
                  'jetson-status.json','index.html','preisuebersicht.csv','complete.json','error.json','fehler.json','vision-plan.json','connection-status.json','fresh-status.json','input-manifest.json',
                  'source_inventory.json','selected-sources-plan.json','dataset-ready.json','weekly-error.json','lauf.json','cpu-ready.json',
                  'verwendete-seiten.json','archiv/letzter-abruf.json','archiv/abrufprotokoll.json','archiv/index.json',
                  'angebote.csv','angebotsdichte.json','prospektart.json','quellen-eigene.json',
                  'angebotstabelle.csv','angebotstabelle-alle.csv','angebotstabelle.json','messlauf-plan.json','angebotstabelle-fehler.json','bildpruefung-plan.json','bildpruefung-fehler.json',
                  'auftrag-id.json','vision-evidence/bericht.json','rig/status.json','rig/auswertung.txt','rig/auswertung.json',
                  'rig/modelle.json','rig/gezogen.json','rig/plan.json'):
            p=state/n
            if p.is_file():add(p,n)
        for p in sorted(state.glob('*.log'))+sorted((state/'archiv').glob('*.log')):
            if p.is_file() and not p.is_symlink():tail(p,'protokolle/'+str(p.relative_to(state)))
        for p in sorted((state/'fruehere-laeufe').glob('*/archivierung.json')):add(p,str(p.relative_to(state)))
        for p in sorted((state/'rig'/'woche').glob('*.json*'))+sorted((state/'rig'/'antworten').glob('*.jsonl')):
            if p.is_file() and not p.is_symlink():add(p,str(p.relative_to(state)))
        images=0
        for p in sorted((state/'input').glob('*.jpg'),key=lambda q:(len(q.name),q.name)):
            # Seitenbilder bis zum Budget (kleine Läufe vollständig); alle übrigen nur in der Vollversion.
            if not p.is_file() or p.is_symlink():continue
            if full or images+p.stat().st_size<=DIAGNOSE_IMAGE_BUDGET:
                images+=p.stat().st_size;add(p,str(p.relative_to(state)))
            else:skipped[str(p.relative_to(state))]=p.stat().st_size
        if full:
            for folder in ('ocr-checkpoints','description-checkpoints','vision-evidence'):
                for p in sorted((state/folder).glob('*')):
                    if p.is_file() and not p.is_symlink() and p.suffix in ('.json','.jpg'):add(p,str(p.relative_to(state)))
        for p in sorted((root/'seed').rglob('*.json')):add(p,'seed/'+str(p.relative_to(root/'seed')))
        for p in sorted((root/'recorded056').rglob('*')):
            if p.is_file() and not p.is_symlink():add(p,str(p.relative_to(root)))
        for n in ('testplan.json','selection.json','quellenplan.json','input-manifest.json','fresh-run.json','fresh-input-identity.json'):
            if (root/n).exists():add(root/n,'work/'+n)
        if (root/'inputs/input.json').is_file():add(root/'inputs/input.json','work/inputs/input.json')
        if (code_root/'testplan.json').is_file():add(code_root/'testplan.json','software/testplan.json')
        if (code_root/'quellenplan.json').is_file():add(code_root/'quellenplan.json','software/quellenplan.json')
        if full:
            for p in sorted((root/'inputs').glob('*.pdf')):add(p,'quellen/'+p.name)
        try:
            from util import RELEASE,package_code
            package={'release':RELEASE,'paket':package_code()}
        except ImportError:
            package={}
        z.writestr('manifest.json',json.dumps(dict(package,version=VERSION,umfang='voll' if full else 'kurz',
                                                   files=manifest,ausgelassen_zu_gross=skipped),sort_keys=True))
    dest=state/('Selbstpruefung_Diagnose_voll.zip' if full else 'Selbstpruefung_Diagnose.zip');temp.replace(dest)
    (state/'Selbstpruefung_Diagnose_060.zip').unlink(missing_ok=True)  # große Datei früherer Pakete
    return dest
