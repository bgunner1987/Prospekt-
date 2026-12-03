"""Separate immutable executable code from the fresh nine-page dataset."""
import hashlib,json,os,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
# VERSION: Protokoll- und Datenstand (Pi-Jetson-Belege, Zustands- und Jetson-Ordner). Bleibt, damit Archiv,
# Angebotsdatenbank, verwendete Seiten und gespeicherte Bildmodell-Belege weiter gelten.
VERSION='0.6.0'
# RELEASE: Paketversion (ZIP-Name, Startseite, Webansicht, Terminal). Wird mit jedem ausgelieferten Paket erhöht.
RELEASE='0.9.17'
STATE=Path(os.environ.get('AF060_STATE',str(Path.home()/'angebotsfinder-mehrseiten-060/zustand'))).resolve()
WORK=STATE/'work'
def digest(data):return hashlib.sha256(data).hexdigest()
def read(path,default=None):
 try:return json.loads(Path(path).read_text())
 except FileNotFoundError:return default
def atomic(path,data):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
 temp=path.with_name(path.name+'.'+str(os.getpid())+'.tmp')
 temp.write_text(json.dumps(data,ensure_ascii=False,indent=2));temp.replace(path)
def progress(text,state='running',**extra):
 atomic(STATE/'status.json',dict(version=VERSION,release=RELEASE,state=state,text=text,updated=time.time(),**extra))
def package_code():
 """Fingerabdruck des Programmpakets (über das SHA-Manifest aller Dateien)."""
 try:return digest((ROOT/'manifest.json').read_bytes())[:16]
 except FileNotFoundError:return digest((ROOT/'core/server.py').read_bytes())[:16]
def verify_inputs():
 manifest=read(ROOT/'manifest.json',{})
 if manifest.get('version')!=RELEASE:raise ValueError('Programmmanifest fehlt oder gehört zu einer anderen Version')
 for name,item in manifest['files'].items():
  p=ROOT/name
  if not p.is_file() or digest(p.read_bytes())!=item['sha256']:raise ValueError('Programmdatei verändert: '+name)
 return read(ROOT/'testplan.json')
def verify_dataset():
 plan=read(WORK/'testplan.json',{})
 if not plan.get('pages'):raise ValueError('Die neuen Seiten sind noch nicht vollständig vorbereitet')
 selection=plan.get('source_selection',{})
 if selection.get('mode')=='weekly_download':
  selected=STATE/'selected-sources-plan.json'
  if not selected.is_file() or digest(selected.read_bytes())!=selection.get('selected_plan_sha256'):
   raise ValueError('Gespeicherte Wochenauswahl stimmt nicht')
  fixed=read(selected)
  identity=digest(json.dumps({k:v for k,v in fixed.items() if k!='plan_id'},ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())
  if fixed.get('plan_id')!=identity or fixed.get('plan_id')!=selection.get('plan_id') or not fixed.get('selection_frozen_before_inference'):
   raise ValueError('Wochenauswahl wurde nicht vor der Erkennung festgelegt oder verändert')
  wanted={(p['retailer'],p['pdf_sha256'],p['pdf_page_1based']) for p in fixed['pages']}
  actual={(p['retailer'],p['original_pdf_sha256'],p['page']) for p in plan['pages']}
  if actual!=wanted or len(actual)!=len(plan['pages']):raise ValueError('Andere Seiten als in der eingefrorenen Wochenauswahl')
  if len({p['sha256'] for p in plan['pages']})!=len(plan['pages']):raise ValueError('Seitenbilder sind nicht eindeutig')
  for p in plan['pages']:
   for k,s in [('file','sha256'),('pdf_file','pdf_sha256')]:
    if digest((WORK/'inputs'/p[k]).read_bytes())!=p[s]:raise ValueError('Neue Seite verändert: '+p[k])
  if plan['models']!=read(ROOT/'testplan.json')['models']:raise ValueError('Modellrevisionen stimmen nicht')
  return plan
 if len(plan.get('pages',[]))!=9:raise ValueError('Die neun neuen Seiten sind noch nicht vollständig vorbereitet')
 fixed=read(ROOT/'quellenplan.json')
 if selection.get('mode')=='uploaded_new_sources':
  selected=STATE/'selected-sources-plan.json'
  if not selected.is_file() or digest(selected.read_bytes())!=selection.get('selected_plan_sha256'):
   raise ValueError('Gespeicherte Auswahl der neuen Uploadquellen stimmt nicht')
  fixed=read(selected)
  identity=digest(json.dumps({k:v for k,v in fixed.items() if k!='plan_id'},ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())
  if fixed.get('plan_id')!=identity:raise ValueError('Prüfsumme der neuen Quellenauswahl ist falsch')
  if fixed.get('mode')!='uploaded_new_sources' or not fixed.get('selection_frozen_before_inference'):
   raise ValueError('Neue Quellenauswahl wurde nicht vor der Erkennung festgelegt')
  if fixed.get('plan_id')!=selection.get('plan_id') or len(fixed.get('sources',[]))!=3:
   raise ValueError('Quellenmanifest gehört zu einem anderen Versuch')
 wanted={(p['retailer'],p['pdf_sha256'],p['pdf_page_1based']) for p in fixed['pages']}
 actual={(p['retailer'],p['original_pdf_sha256'],p['page']) for p in plan['pages']}
 if actual!=wanted or len(actual)!=9:raise ValueError('Andere Seiten als im neuen Versuchsplan')
 if {brand:sum(p['retailer']==brand for p in plan['pages']) for brand in ('PENNY','REWE','EDEKA')}!={'PENNY':3,'REWE':3,'EDEKA':3}:
  raise ValueError('Der Versuch benötigt drei verschiedene Seiten je Händler')
 if len({p['sha256'] for p in plan['pages']})!=9:raise ValueError('Seitenbilder sind keine neun unterschiedlichen Originale')
 for p in plan['pages']:
  for k,s in [('file','sha256'),('pdf_file','pdf_sha256')]:
   if digest((WORK/'inputs'/p[k]).read_bytes())!=p[s]:raise ValueError('Neue Testseite verändert: '+p[k])
 if plan['models']!=read(ROOT/'testplan.json')['models']:raise ValueError('Modellrevisionen stimmen nicht')
 return plan
