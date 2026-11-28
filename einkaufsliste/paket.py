"""Baut das Installationspaket Einkaufsliste_<Version>.zip (deterministisch) und den Startblock für den Pi.

  python3 paket.py               -> dist/Einkaufsliste_<Version>.zip + Prüfsumme
  python3 paket.py --startblock  -> zusätzlich den Startblock zum Einfügen ins Terminal
  python3 paket.py --nur-startblock > startblock.txt   (für das GitHub-Release)

Der Startblock läuft auf dem Server-Pi als user ohne sudo: Upload-Link öffnen, ZIP auswählen; das Paket wird
geprüft (Prüfsumme, Pfade, Manifest), nach ~/einkaufsliste-angebote/<Version>-<Prüfsumme> entpackt und
~/einkaufsliste-angebote/aktuell darauf gesetzt. Danach startet die Einrichtung (beim ersten Mal) bzw. werden
Zeitplan und ein Lauf mit den vorhandenen Einstellungen ausgeführt (Aktualisierung).
"""
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

HIER = Path(__file__).resolve().parent
VERSION = re.search(r"^VERSION = '([^']+)'", (HIER / 'einkauf.py').read_text(), re.M).group(1)
ZEIT = (2026, 11, 28, 12, 0, 0)

STARTBLOCK = r"""# Einkaufsliste mit Angeboten @VERSION@ – auf dem Server-Pi als user ohne sudo einfügen
python3 -I -B -u - <<'EINKAUFSLISTE'
import hashlib,io,json,os,secrets,subprocess,sys,time,zipfile
from pathlib import Path,PurePosixPath
from http.server import BaseHTTPRequestHandler,HTTPServer
SHA='@SHA@';VERSION='@VERSION@'
BASIS=Path.home()/'einkaufsliste-angebote';BIND=os.environ.get('EK_BIND','192.168.178.120')
def install(raw):
 if hashlib.sha256(raw).hexdigest()!=SHA:raise ValueError('Bitte Einkaufsliste_'+VERSION+'.zip auswählen.')
 with zipfile.ZipFile(io.BytesIO(raw)) as z:
  names=z.namelist()
  if len(names)!=len(set(names)) or len(names)>500 or sum(i.file_size for i in z.infolist())>32*1024**2 or z.testzip():raise ValueError('Ungültiges Paket.')
  if any(PurePosixPath(n).is_absolute() or '..' in PurePosixPath(n).parts or '\\' in n for n in names):raise ValueError('Ungültiger Paketpfad.')
  target=BASIS/(VERSION+'-'+SHA[:10])
  if target.is_symlink():raise ValueError('Verknüpfter Programmordner.')
  target.mkdir(mode=0o700,exist_ok=True)
  for name in names:
   if name.endswith('/'):continue
   p=target/name;data=z.read(name)
   if any(q.is_symlink() for q in (p,*p.parents)):raise ValueError('Verknüpfter Paketpfad.')
   p.parent.mkdir(parents=True,exist_ok=True)
   if p.exists() and p.read_bytes()!=data:raise ValueError('Programmdatei verändert: '+name)
   if not p.exists():p.write_bytes(data)
 manifest=json.loads((target/'manifest.json').read_text())
 if manifest.get('version')!=VERSION:raise ValueError('Manifest gehört zu einer anderen Version.')
 for name,item in manifest['files'].items():
  if hashlib.sha256((target/name).read_bytes()).hexdigest()!=item['sha256']:raise ValueError('Programmdatei verändert: '+name)
 link=BASIS/'aktuell';temp=BASIS/'.aktuell.neu'
 if temp.is_symlink() or temp.exists():temp.unlink()
 temp.symlink_to(target.name);os.replace(temp,link)
 return target
try:
 if os.geteuid()==0:raise ValueError('Auf dem Server-Pi als user ohne sudo starten.')
 if BASIS.is_symlink():raise ValueError('Verknüpfter Projektpfad.')
 BASIS.mkdir(mode=0o700,exist_ok=True);cache=BASIS/('paket-'+SHA[:16]+'.zip')
 if cache.is_symlink():raise ValueError('Verknüpfter Paketpfad.')
 if not cache.is_file():
  token='/'+secrets.token_urlsafe(24);ready=[]
  page='''<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Einkaufsliste @VERSION@ installieren</title><body style="font:19px system-ui;padding:24px;background:#f3f6f2;color:#173d30"><h1>Einkaufsliste mit Angeboten @VERSION@</h1><p>ZIP auswählen und hochladen. Danach geht es im Terminal weiter (Home Assistant verbinden).</p><input id="file" type="file" accept=".zip"><p><button id="go" style="font:inherit;padding:14px">ZIP hochladen und installieren</button></p><p id="msg"></p><script>document.getElementById('go').onclick=async()=>{let f=document.getElementById('file').files[0];if(!f)return;let b=document.getElementById('go');b.disabled=true;document.getElementById('msg').textContent='ZIP wird geprüft …';try{let r=await fetch(location.pathname,{method:'POST',body:f}),v=await r.json();if(!r.ok)throw Error(v.error);document.getElementById('msg').textContent='Installiert. Weiter im Terminal.'}catch(e){document.getElementById('msg').textContent=e.message;b.disabled=false}};</script></html>'''.encode()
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
     if not 0<size<=32*1024**2:raise ValueError('ZIP fehlt oder ist zu groß.')
     self.connection.settimeout(120);raw=self.rfile.read(size);target=install(raw)
     temp=cache.with_suffix('.tmp');temp.write_bytes(raw);temp.replace(cache);ready.append(target)
     self.send(200,json.dumps({'ok':True}).encode(),'application/json')
    except Exception as exc:self.send(400,json.dumps({'error':str(exc)}).encode(),'application/json')
   def log_message(self,*args):pass
  with HTTPServer((BIND,0),Handler) as server:
   server.timeout=1;print('ZIP HIER HOCHLADEN: http://'+BIND+':'+str(server.server_port)+token,flush=True);deadline=time.monotonic()+1800
   while not ready and time.monotonic()<deadline:server.handle_request()
  if not ready:raise ValueError('Uploadfenster abgelaufen. Den Kopierblock erneut ausführen.')
  target=ready[0]
 else:target=install(cache.read_bytes())
 print('INSTALLIERT: '+str(target),flush=True)
 programm=[sys.executable,'-I','-B',str(BASIS/'aktuell'/'einkauf.py')]
 einst=BASIS/'zustand'/'einstellungen.json'
 if einst.is_file() and json.loads(einst.read_text()).get('homeassistant',{}).get('token'):
  print('Vorhandene Einstellungen werden übernommen.',flush=True)
  for befehl in (['zeitplan','einrichten'],['lauf'],['status']):subprocess.run(programm+befehl,check=befehl!=['status'])
  print('FERTIG. Einstellungen ändern: '+' '.join(programm[3:])+' einrichten',flush=True)
 else:
  try:tty=open('/dev/tty')
  except OSError:raise ValueError('Kein Terminal für die Einrichtung. Bitte ausführen: python3 -I -B '+str(BASIS/'aktuell'/'einkauf.py')+' einrichten')
  with tty:subprocess.run(programm+['einrichten'],stdin=tty,check=True)
except Exception as exc:
 print('START ANGEHALTEN: '+str(exc),flush=True);raise SystemExit(2)
EINKAUFSLISTE
"""


def dateien():
    """Alle Programmdateien (ohne Zwischenspeicher)."""
    out = {}
    for p in sorted(HIER.rglob('*')):
        rel = p.relative_to(HIER)
        if (not p.is_file() or '__pycache__' in rel.parts or rel.parts[0] == 'dist' or any(x.startswith('.') for x in rel.parts)
                or p.suffix in ('.pyc', '.tmp') or rel.name == 'manifest.json'):
            continue
        out[str(rel).replace('\\', '/')] = p.read_bytes()
    return out


def bauen(ziel_ordner=None):
    files = dateien()
    manifest = {'version': VERSION, 'files': {n: {'sha256': hashlib.sha256(b).hexdigest(), 'bytes': len(b)} for n, b in files.items()}}
    files['manifest.json'] = json.dumps(manifest, sort_keys=True, indent=1).encode()
    ziel_ordner = Path(ziel_ordner or HIER / 'dist')
    ziel_ordner.mkdir(exist_ok=True)
    ziel = ziel_ordner / f'Einkaufsliste_{VERSION}.zip'
    with zipfile.ZipFile(ziel, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, daten in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=ZEIT)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            z.writestr(info, daten)
    sha = hashlib.sha256(ziel.read_bytes()).hexdigest()
    return ziel, sha, len(files)


def startblock(sha):
    return STARTBLOCK.replace('@SHA@', sha).replace('@VERSION@', VERSION)


if __name__ == '__main__':
    ziel, sha, anzahl = bauen()
    if '--nur-startblock' in sys.argv:
        print('```\n' + startblock(sha).rstrip() + '\n```')
    else:
        print(json.dumps({'version': VERSION, 'datei': str(ziel), 'sha256': sha, 'bytes': ziel.stat().st_size, 'dateien': anzahl}))
        if '--startblock' in sys.argv:
            print(startblock(sha))
