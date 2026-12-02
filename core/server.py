"""LAN progress, fresh-source upload, nine-page previews and diagnosis download."""
import fcntl,hashlib,json,re,secrets,sys,threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit,unquote
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from autonomy.common import atomic
from util import RELEASE,package_code
CODE=package_code()
PENDING=r'''<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Angebotsfinder · @RELEASE@</title><style>body{font:18px/1.55 system-ui;max-width:960px;margin:auto;padding:22px;background:#f2f5f0;color:#173d30}section{padding:20px;background:white;border:1px solid #b6cbbd;border-radius:12px;margin:18px 0}a,button{font:inherit;color:inherit;padding:12px;border:1px solid #9db6a6;border-radius:8px;background:white;display:inline-block;margin:6px 0}progress{width:100%}input{font:inherit;max-width:100%}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><h1>Angebotsfinder · Prospekterkennung · @RELEASE@</h1><p>Die aktuellen Prospekte werden selbstständig von den Händlerseiten abgerufen. Nur wenn kein Abruf gelingt, sucht die Software vorhandene Original-PDFs oder nimmt Uploads an (Rückfallweg, z. B. neun Archivseiten).</p><section aria-live="polite"><strong id="state">Start wird vorbereitet</strong><p id="status"></p><progress id="progress" hidden></progress><p id="hint">Terminal bis ERKENNUNG LÄUFT offen lassen.</p><pre id="details"></pre></section><section><h2>Originalprospekte</h2><p>Abrufprotokoll je Händler: Diagnose-ZIP, Datei archiv/letzter-abruf.json. Rückfallweg: Die Software sucht vollständige Original-PDFs in vorhandenen Projektordnern. Fehlende Quellen können als vollständige PDF oder ZIP ergänzt werden. Für neue Prospekte drei vollständige PDFs mit PENNY, REWE beziehungsweise EDEKA im Dateinamen hochladen. Die Auswahl von je drei Seiten erfolgt automatisch vor der Erkennung.</p><input id="source" type="file" accept=".pdf,.zip" multiple><p><button id="upload">Quellen hochladen</button></p><p id="upload_status"></p></section><a href="angebotstabelle.html">Angebotstabelle der Woche</a> · <a href="download.zip" download="Selbstpruefung_Diagnose.zip">Zwischenstand / Diagnose-ZIP</a> <button id="reselect">Andere Seiten auswählen</button><p id="reselect_status"></p><p>Bildmodelle dürfen bei diesem Versuch auch nachts laufen. Das reservierte Paperless-Fenster bleibt frei; danach automatische Fortsetzung.</p><script>
const $=id=>document.getElementById(id),labels={starting:'Start läuft',running:'Verarbeitung arbeitet',waiting_for_sources:'Warten auf vollständige Originalprospekte',waiting_for_terminal:'Einmaliger Jetson-Start im Terminal',cpu_ready:'Bildprüfung wird vorbereitet',waiting:'Automatisches Warten',connection_wait:'Warten auf Jetson-Verbindung',error:'Technischer Fehler',interrupted:'Verarbeitung unterbrochen',exhausted:'Prüfung beendet · Befunde offen',complete:'Prüfung beendet'};
async function poll(){try{const r=await fetch('status.json',{cache:'no-store'});if(!r.ok)throw Error();const s=await r.json();$('state').textContent=labels[s.state]||s.state;$('status').textContent=s.text||'';const p=s.progress||{},valid=Number.isFinite(p.done)&&Number.isFinite(p.total)&&p.total>0;$('progress').hidden=!valid;if(valid){$('progress').max=p.total;$('progress').value=p.done}$('hint').textContent=s.terminal_required?'Terminal bis ERKENNUNG LÄUFT offen lassen; gegebenenfalls erscheint dort eine Passwortabfrage.':'Die Verarbeitung und Abholung laufen selbstständig weiter.';$('details').textContent=(s.details?.missing_sources||[]).map(x=>(x.retailer||'Quelle')+': vollständiges Original-PDF fehlt').join('\n');const a=await fetch('analysis.json',{cache:'no-store'});if(a.ok)location.reload()}catch(e){$('state').textContent='Webverbindung unterbrochen';$('status').textContent='Aktueller Rechenstatus nicht abrufbar. Automatischer neuer Versuch folgt.'}}setInterval(poll,5000);poll();
$('reselect').onclick=async()=>{if(!confirm('Den aktuellen Lauf archivieren und andere, noch nicht verwendete Angebotsseiten auswählen?'))return;const r=await fetch('neue-auswahl',{method:'POST'});$('reselect_status').textContent=r.ok?'Vorgemerkt. Jetzt den Startblock auf dem Server-Pi erneut ausführen.':'Vormerken fehlgeschlagen.'};
$('upload').onclick=async()=>{const files=Array.from($('source').files);if(!files.length)return;$('upload').disabled=true;try{for(const f of files){$('upload_status').textContent='Übertrage '+f.name+' …';const r=await fetch('upload-source',{method:'POST',headers:{'X-File-Name':encodeURIComponent(f.name)},body:f});if(!r.ok)throw Error(await r.text())}$('upload_status').textContent='Quellen gespeichert; automatische Prüfung setzt fort.'}catch(e){$('upload_status').textContent=e.message}finally{$('upload').disabled=false}};
</script></html>'''

def _saved_address(state,host):
 try:
  u=urlsplit(json.loads((Path(state)/'preview-060.json').read_text())['url'])
  if u.hostname==host and u.port and re.fullmatch(r'/[A-Za-z0-9_-]{20,64}/',u.path):return u.port,u.path
 except (OSError,ValueError,KeyError,TypeError):pass
 return None
def serve(state,host):
 state=Path(state);state.mkdir(mode=0o700,parents=True,exist_ok=True)
 # 0.9.11: Adresse (Port und Zugangsteil) bleibt über Neustarts und neue Pakete gleich, damit Home Assistant die
 # Angebotstabelle immer unter derselben URL findet. Neu gewürfelt wird nur, wenn noch keine gespeichert ist.
 saved=_saved_address(state,host)
 prefix=saved[1] if saved else '/'+secrets.token_urlsafe(24)+'/';export_lock=threading.Lock()
 class Handler(BaseHTTPRequestHandler):
  def send(self,code,body,kind='text/plain; charset=utf-8',attachment=None):
   self.send_response(code);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(body)))
   self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
   if attachment:self.send_header('Content-Disposition','attachment; filename="'+attachment+'"')
   self.end_headers()
   try:self.wfile.write(body)
   except (BrokenPipeError,ConnectionResetError):pass
  def do_GET(self):
   path=urlsplit(self.path).path
   if not path.startswith(prefix):return self.send_error(404)
   name=path[len(prefix):]
   if name=='health':return self.send(200,json.dumps({'version':RELEASE,'ready':True,'code':CODE}).encode(),'application/json')
   if name=='status.json':
    from autonomy.activity import snapshot
    return self.send(200,json.dumps(snapshot(state),ensure_ascii=False).encode(),'application/json')
   if name=='quellenplan.json':
    p=state/'selected-sources-plan.json'
    return self.send(200,(p if p.is_file() else ROOT/name).read_bytes(),'application/json')
   if name in ('download.zip','download-voll.zip'):
    # download.zip: Kurzdiagnose zum Verschicken; download-voll.zip: mit allen Bildern und PDFs (groß).
    try:
     from autonomy.pipeline import bundle
     full=name=='download-voll.zip'
     with export_lock:data=bundle(state,state/'work',code_root=ROOT,full=full).read_bytes()
     return self.send(200,data,'application/zip','Selbstpruefung_Diagnose_'+RELEASE+('_voll' if full else '')+'.zip')
    except Exception as exc:return self.send(503,str(exc).encode())
   if name in ('','index.html'):
    p=state/'index.html';return self.send(200,p.read_bytes() if p.is_file() else PENDING.replace('@RELEASE@',RELEASE+' · Paket '+CODE[:8]).encode(),'text/html; charset=utf-8')
   allowed={'analysis.json':'application/json','preisuebersicht.csv':'text/csv; charset=utf-8',
            'angebotstabelle.html':'text/html; charset=utf-8','angebotstabelle.csv':'text/csv; charset=utf-8','angebotstabelle.json':'application/json',
            'angebote.csv':'text/csv; charset=utf-8','angebote.db':'application/vnd.sqlite3','preisverlauf.html':'text/html; charset=utf-8','preisliste.csv':'text/csv; charset=utf-8','rig-strom.json':'application/json'}
   if re.fullmatch(r'input/seite-[1-9][0-9]*\.jpg',name):allowed[name]='image/jpeg'
   if name not in allowed:return self.send_error(404)
   p=state/name
   if not p.is_file():return self.send_error(404)
   return self.send(200,p.read_bytes(),allowed[name],name if name in ('preisuebersicht.csv','angebote.csv','angebote.db','angebotstabelle.csv') else None)
  def do_POST(self):
   if urlsplit(self.path).path==prefix+'neue-auswahl':
    # Nur vormerken; ausgeführt wird beim nächsten Start (Prozesse beenden, Lauf archivieren).
    atomic(state/'neue-auswahl-angefordert',{'angefordert':__import__('time').time()})
    return self.send(200,'{"vorgemerkt":true}'.encode(),'application/json')
   if urlsplit(self.path).path!=prefix+'upload-source':return self.send_error(404)
   try:
    n=int(self.headers.get('Content-Length','0'))
    if not 0<n<=256*1024**2:raise ValueError('PDF/ZIP fehlt oder ist zu groß')
    self.connection.settimeout(240);raw=self.rfile.read(n)
    if len(raw)!=n:raise ValueError('Übertragung unvollständig')
    suffix='.pdf' if raw.startswith(b'%PDF-') else '.zip' if raw.startswith(b'PK\x03\x04') else None
    if suffix is None:raise ValueError('Eine vollständige PDF oder ZIP auswählen')
    folder=state/'uploads';folder.mkdir(mode=0o700,exist_ok=True)
    p=folder/('quelle-'+hashlib.sha256(raw).hexdigest()[:24]+suffix)
    if p.is_symlink():raise ValueError('Ungültiger Uploadpfad')
    if not p.exists():p.write_bytes(raw)
    original=Path(unquote(self.headers.get('X-File-Name',''))).name[:240]
    if original:atomic(p.with_suffix('.meta.json'),{'original_name':original,'sha256':hashlib.sha256(raw).hexdigest()})
    (state/'sources-changed').touch();return self.send(200,b'{"saved":true}','application/json')
   except Exception as exc:return self.send(400,str(exc).encode())
  def log_message(self,*args):pass
 with (state/'preview-server.lock').open('a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:return
  try:server=ThreadingHTTPServer((host,saved[0] if saved else 0),Handler)
  except OSError:server=ThreadingHTTPServer((host,0),Handler)  # gespeicherter Port belegt: neuer Port, gleicher Zugangsteil
  with server:
   server.daemon_threads=True;atomic(state/'preview-060.json',{'url':f'http://{host}:{server.server_port}'+prefix,'version':RELEASE,'pid':__import__('os').getpid(),'code':CODE})
   server.serve_forever(poll_interval=.5)
if __name__=='__main__':serve(Path(sys.argv[1]),sys.argv[2])
