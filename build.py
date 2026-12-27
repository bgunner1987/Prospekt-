"""Build a deterministic release archive; no recognition outputs are packaged."""
import hashlib,json,re,sys,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parent
# Paketversion aus util.py lesen, ohne util zu importieren (der Startblock-Test lädt build und danach das installierte util).
RELEASE=re.search(r"^RELEASE='([^']+)'",(ROOT/'util.py').read_text(),re.M).group(1)

BOOTSTRAP = r"""# Auf dem Server-Pi als user ohne sudo einfügen
python3 -I -B -u - <<'ANGEBOTSFINDER'
import hashlib,io,json,os,runpy,secrets,sys,time,zipfile
from pathlib import Path,PurePosixPath
from http.server import BaseHTTPRequestHandler,HTTPServer
SHA='@SHA@';RELEASE='@RELEASE@'
BASE=Path.home()/'angebotsfinder-mehrseiten-060'
def install(raw):
 if hashlib.sha256(raw).hexdigest()!=SHA:raise ValueError('Bitte Angebotsfinder_'+RELEASE+'.zip auswählen.')
 with zipfile.ZipFile(io.BytesIO(raw)) as z:
  names=z.namelist()
  if len(names)!=len(set(names)) or len(names)>5000 or sum(i.file_size for i in z.infolist())>256*1024**2 or z.testzip():raise ValueError('Ungültiges Paket.')
  if any(PurePosixPath(n).is_absolute() or '..' in PurePosixPath(n).parts or '\\' in n for n in names):raise ValueError('Ungültiger Paketpfad.')
  target=BASE/(RELEASE+'-'+SHA[:10])
  if target.is_symlink():raise ValueError('Verknüpfter Programmordner.')
  target.mkdir(mode=0o700,exist_ok=True)
  for name in names:
   p=target/name;data=z.read(name)
   if any(q.is_symlink() for q in (p,*p.parents)):raise ValueError('Verknüpfter Paketpfad.')
   p.parent.mkdir(parents=True,exist_ok=True)
   if p.exists() and p.read_bytes()!=data:raise ValueError('Programmdatei verändert: '+name)
   if not p.exists():p.write_bytes(data)
 sys.path.insert(0,str(target))
 from util import verify_inputs
 verify_inputs()
 from start import preview
 return target,preview()
try:
 if os.geteuid()==0:raise ValueError('Auf dem Server-Pi als user ohne sudo starten.')
 if BASE.is_symlink():raise ValueError('Verknüpfter Projektpfad.')
 BASE.mkdir(mode=0o700,exist_ok=True);cache=BASE/('paket-'+SHA[:16]+'.zip')
 if cache.is_symlink():raise ValueError('Verknüpfter Paketpfad.')
 if not cache.is_file():
  token='/'+secrets.token_urlsafe(24);ready=[]
  page='''<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Angebotsfinder @RELEASE@ starten</title><body style="font:19px system-ui;padding:24px;background:#f3f6f2;color:#173d30"><h1>Angebotsfinder @RELEASE@ starten</h1><p>ZIP auswählen und hochladen. Die Fortschrittsseite öffnet sich anschließend. Danach entsteht die Angebotstabelle; für die anschließende Bildprüfung auf dem Jetson fragt das Terminal gegebenenfalls das SSH-/sudo-Passwort ab.</p><input id="file" type="file" accept=".zip"><p><button id="go" style="font:inherit;padding:14px">ZIP hochladen und starten</button></p><p id="msg"></p><script>document.getElementById('go').onclick=async()=>{let f=document.getElementById('file').files[0];if(!f)return;let b=document.getElementById('go');b.disabled=true;document.getElementById('msg').textContent='ZIP wird geprüft …';try{let r=await fetch(location.pathname,{method:'POST',body:f}),v=await r.json();if(!r.ok)throw Error(v.error);location.assign(v.url)}catch(e){document.getElementById('msg').textContent=e.message;b.disabled=false}};</script></html>'''.encode()
  class Handler(BaseHTTPRequestHandler):
   def send(self,code,data,kind):
    self.send_response(code);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers()
    try:self.wfile.write(data)
    except (BrokenPipeError,ConnectionResetError):pass
   def do_GET(self):
    if self.path!=token:return self.send_error(404)
    self.send(200,page,'text/html; charset=utf-8')
   def do_POST(self):
    if self.path!=token:return self.send_error(404)
    try:
     size=int(self.headers.get('Content-Length','0'))
     if not 0<size<=128*1024**2:raise ValueError('ZIP fehlt oder ist zu groß.')
     self.connection.settimeout(240);raw=self.rfile.read(size);target,url=install(raw)
     temp=cache.with_suffix('.tmp');temp.write_bytes(raw);temp.replace(cache);ready.append((target,url))
     self.send(200,json.dumps({'url':url}).encode(),'application/json')
    except Exception as exc:self.send(400,json.dumps({'error':str(exc)}).encode(),'application/json')
   def log_message(self,*args):pass
  with HTTPServer(('192.168.178.120',0),Handler) as server:
   server.timeout=1;print('ZIP HIER HOCHLADEN: http://192.168.178.120:'+str(server.server_port)+token,flush=True);deadline=time.monotonic()+1800
   while not ready and time.monotonic()<deadline:server.handle_request()
  if not ready:raise ValueError('Uploadfenster abgelaufen. Den Kopierblock erneut ausführen.')
  target,url=ready[0]
 else:target,url=install(cache.read_bytes())
 print('FORTSCHRITT UND ERGEBNIS: '+url,flush=True)
 print('Terminal bis zur Meldung FERTIG, ERKENNUNG LÄUFT oder ERKENNUNG BEENDET offen lassen.',flush=True)
 sys.argv=[str(target/'start.py')];runpy.run_path(str(target/'start.py'),run_name='__main__')
except Exception as exc:
 print('START ANGEHALTEN: '+str(exc),flush=True);raise SystemExit(2)
ANGEBOTSFINDER
"""


def build():
    previous=json.loads((ROOT/'testplan.json').read_text())
    selection=json.loads((ROOT/'quellenplan.json').read_text())
    plan={'version':'0.6.0','purpose':'Selbstständig abgerufene Prospektseiten: OCR, exklusive Preiszuordnung, Widerspruchsprüfung und getrennte Belege',
          'models':previous['models'], 'pages':[], 'planned_pages':selection['pages'],
          'page_count':9,'selection_frozen_before_inference':True,
          'execution':{'overnight_authorized':True,'paperless_windows':[{'start':'01:55','end':'04:15'}]},
          'protocol':{'recorded_observations_reused':False,'old_assignments_imported':False,
                      'local_ocr_stages':['coverage','context','detail','contrast','post_vision'],
                      'vision_inputs':'original_pixels; declared text masks only for separate object mode',
                      'vision_models':2,'max_vision_rounds':2,'all_measured_articles_audited':True,
                      'previous_full_audits_reused':False,'new_vision_tasks':'coverage_objects_all_articles_and_disputes',
                      'amount_role_owner_separate':True,'expected_amounts_in_model_prompts':False,
                      'manual_offer_approval':False,'automatic_production_import':False,'double_page_matching':False}}
    def packaged(p):
        # Die Home-Assistant-Integration (custom_components, tests_ha, hacs.json) und ihre Prüfung (ha_pruefung) gehören nicht ins Pi-Paket
        return not ({'__pycache__','.git','dist','zustand','custom_components','tests_ha','ha_pruefung'} & set(p.relative_to(ROOT).parts)) \
            and p.name not in ('.gitignore','hacs.json','HOMEASSISTANT.md','test_ha_logik.py','test_ha_abdeckung.py','test_rezepte.py')
    protected=[p for p in ROOT.rglob('*.py') if packaged(p)]
    protected += [ROOT/'ocr/runtime.json',ROOT/'quellenplan.json',ROOT/'selection.json']
    plan['frozen_code_sha256']={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(protected)}
    plan['algorithm_sha256']=hashlib.sha256(json.dumps(plan['frozen_code_sha256'],sort_keys=True).encode()).hexdigest()
    (ROOT/'testplan.json').write_text(json.dumps(plan,ensure_ascii=False,sort_keys=True,indent=2))
    files={str(p.relative_to(ROOT)):p.read_bytes() for p in ROOT.rglob('*') if p.is_file()
           and packaged(p) and p.name!='manifest.json' and p.suffix not in ('.pyc','.tmp','.part')}
    manifest={'version':RELEASE,'files':{n:{'sha256':hashlib.sha256(b).hexdigest(),'bytes':len(b)} for n,b in files.items()}}
    files['manifest.json']=json.dumps(manifest,sort_keys=True,indent=2).encode()
    (ROOT/'manifest.json').write_bytes(files['manifest.json'])
    (ROOT/'dist').mkdir(exist_ok=True)
    target=ROOT/'dist'/f'Angebotsfinder_{RELEASE}.zip'
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for n,b in sorted(files.items()):
            info=zipfile.ZipInfo(n,date_time=(2026,11,26,12,0,0));info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=0o100644<<16;z.writestr(info,b)
    sha=hashlib.sha256(target.read_bytes()).hexdigest()
    print(json.dumps({'version':RELEASE,'file':str(target.resolve()),'sha256':sha,'bytes':target.stat().st_size,'files':len(files)}))
    return target,sha

def startblock(sha):
    return BOOTSTRAP.replace('@SHA@',sha).replace('@RELEASE@',RELEASE)

if __name__=='__main__':
    target,sha=build()
    if '--startblock' in sys.argv:print(startblock(sha))
