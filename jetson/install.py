"""Own service and recovery timer. Does not replace previous experiment units."""
import fcntl,hashlib,io,json,os,shutil,subprocess,sys,zipfile
from pathlib import Path
APP=Path('/opt/angebotsfinder-mehrseiten-060');VAR=Path('/var/lib/angebotsfinder-mehrseiten-060')
UNIT='angebotsfinder-mehrseiten-060.service';RECOVER='angebotsfinder-mehrseiten-060-recover.service';TIMER='angebotsfinder-mehrseiten-060-recover.timer'
def command(*args,check=True):
    p=subprocess.run(args,capture_output=True,text=True,timeout=90)
    if check and p.returncode:raise RuntimeError(p.stderr[-1000:] or 'Dienstaktion fehlgeschlagen.')
    return p.stdout.strip()
def active(unit):return command('systemctl','show',unit,'-p','ActiveState','--value',check=False) in ('active','activating','deactivating')
def secure(path):
    if path.is_symlink():raise ValueError('Verknüpfter Projektpfad.')
    path.mkdir(mode=0o755,parents=True,exist_ok=True)
    if path.stat().st_uid!=0 or path.stat().st_mode&0o022:raise ValueError('Projektpfad ist nicht root-geschützt.')
def retire(previous):
    """Neuer Auftrag (z. B. neue Seitenauswahl): eigenen vorherigen Auftrag beenden und ablegen.

    Ein laufender eigener Bildlauf wird geordnet gestoppt (SIGTERM -> Speicherpunkte bleiben,
    Whisper wird im Dienst wiederhergestellt). Steht die Wiederherstellung noch aus, wird
    nichts überschrieben. Modell-Speicherpunkte bleiben für spätere Aufträge erhalten.
    """
    if active(UNIT):
        print('Vorheriger eigener Bildlauf wird für den neuen Auftrag angehalten …',flush=True)
        subprocess.run(['systemctl','stop',UNIT],capture_output=True,text=True,timeout=360)
        previous=json.loads((VAR/'report.json').read_text()) if (VAR/'report.json').is_file() else {}
    if active(UNIT) or previous.get('restoration',{}).get('needed'):
        raise ValueError('Der vorherige Bildlauf stellt Whisper noch wieder her; in einigen Minuten den Startblock erneut ausführen.')
    target=VAR/'fruehere'/(str(previous.get('id') or 'unbekannt')[:16]+'-'+str(int(__import__('time').time())))
    target.mkdir(parents=True,exist_ok=True)
    for name in ('report.json','results'):
        if (VAR/name).exists():shutil.move(str(VAR/name),str(target/name))
    print('Vorheriger Auftrag abgelegt unter '+str(target),flush=True)
    return {}


MAX_FILES=3000;MAX_BYTES=1300*1024**2


def _sha_file(handle):
    h=hashlib.sha256()
    for block in iter(lambda:handle.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def unpack(handle,staging):
    """Auftrag Datei für Datei entpacken und gegen das Manifest prüfen. Nicht im RAM: Bei allen Angebotsseiten
    einer Woche sind es mehrere hundert MB Seitenbilder, der Jetson-Speicher gehört den Modellen."""
    with zipfile.ZipFile(handle) as z:
        infos=z.infolist();names=[i.filename for i in infos];size=sum(i.file_size for i in infos)
        if len(names)!=len(set(names)) or len(names)>MAX_FILES or any(Path(n).name!=n or n in ('.','..') for n in names) or size>MAX_BYTES or 'manifest.json' not in names:raise ValueError('Ungültiger Auftrag.')
        manifest=json.loads(z.read('manifest.json'))
        if set(names)-{'manifest.json'}!=set(manifest):raise ValueError('Auftragsdateien verändert.')
        if staging.exists():shutil.rmtree(staging)
        staging.mkdir(mode=0o700,parents=True)
        free=shutil.disk_usage(staging).free
        if free<2*size+256*1024**2:raise ValueError(f'Zu wenig freier Speicher auf dem Jetson ({free//1024**2} MB frei, {2*size//1024**2+256} MB nötig).')
        for info in infos:
            if info.filename=='manifest.json':continue
            h=hashlib.sha256()
            with z.open(info) as src,(staging/info.filename).open('wb') as dst:
                for block in iter(lambda:src.read(1024*1024),b''):h.update(block);dst.write(block)
            if h.hexdigest()!=manifest[info.filename]:raise ValueError('Auftragsdateien verändert.')
    return manifest


def main(archive,sha):
    if os.geteuid()!=0:raise RuntimeError('Installation benötigt sudo.')
    secure(VAR);staging=VAR/'.auftrag-neu'
    try:
        with open(archive,'rb') as handle:
            if _sha_file(handle)!=sha:raise ValueError('Übertragenes Paket verändert.')
            handle.seek(0);manifest=unpack(handle,staging)
        install_job(manifest,staging)
    finally:
        if staging.exists():shutil.rmtree(staging,ignore_errors=True)


def install_job(manifest,staging):
    jobid=hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()
    previous=json.loads((VAR/'report.json').read_text()) if (VAR/'report.json').is_file() else {}
    if previous and previous.get('id')!=jobid:
        previous=retire(previous)
    if previous.get('status')=='done' or active(UNIT):print('Vorhandener Lauf wird abgeholt.',flush=True);return
    if previous.get('restoration',{}).get('needed'):
        print('Wiederherstellung läuft; vorhandener Timer bleibt aktiv.',flush=True);return
    lockpath=Path('/run/angebotsfinder-jetson.lock')
    if lockpath.is_symlink():raise ValueError('Verknüpfte gemeinsame Sperre.')
    with lockpath.open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print('Ein anderer Bildlauf ist aktiv. Der eigene neue Dienst wartet automatisch auf die gemeinsame Sperre.',flush=True)
        secure(APP);secure(VAR)
        if subprocess.run(['/usr/bin/python3','-I','-B','-c','from PIL import Image'],capture_output=True).returncode:
            raise RuntimeError('Das für frühere Bildtests benötigte python3-pil fehlt.')
        for name in manifest:
            dest=APP/name
            if dest.is_symlink():raise ValueError('Verknüpfte Programmdatei.')
            shutil.copyfile(staging/name,dest);dest.chmod(0o644)
        # Seitenbilder früherer Aufträge, die dieser Auftrag nicht enthält, entfernen (Speicherplatz).
        for old in [*APP.glob('seite-*.jpg'),*APP.glob('z*-*.jpg'),*APP.glob('m*-*.jpg')]:
            if old.name not in manifest and not old.is_symlink() and __import__('re').fullmatch(r'seite-\d+\.jpg|[zm]\d{4}-[pnfl]\.jpg',old.name):old.unlink()
        sys.path.insert(0,str(APP));import handoff as h
        h.modules()
        for unit in ('jetson-whisper.service','ollama.service','paperless-guard.service'):
            if command('systemctl','show',unit,'-p','LoadState','--value')!='loaded':raise RuntimeError('Benötigter vorhandener Dienst fehlt: '+unit)
        from common import atomic
        previous.update(version='0.6.0',id=jobid,status='queued',phase='Automatische Selbstprüfung · bereit',error=None,finished=None,restoration={'needed':False})
        atomic(VAR/'report.json',previous)
        for name in ('results','checkpoints-qwen','checkpoints-gemma','checkpoints-zuordnung'):secure(VAR/name)
        service=f'''[Unit]
Description=Angebotsfinder automatische Selbstprüfung 0.6.0
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=root
ExecStart=/usr/bin/python3 -I -B -u {APP}/retry_worker.py run
ExecStopPost=/usr/bin/python3 -I -B -u {APP}/retry_worker.py recover
TimeoutStopSec=300
RuntimeMaxSec=90000
MemoryMax=768M
TasksMax=48
OOMPolicy=stop
UMask=0022
NoNewPrivileges=yes
ProtectHome=yes
PrivateTmp=yes
'''
        recovery=f'''[Unit]
Description=Angebotsfinder 0.6.0 Wiederherstellung und Fortsetzung
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -B -u {APP}/retry_worker.py tick
TimeoutStartSec=300
MemoryMax=256M
NoNewPrivileges=yes
ProtectHome=yes
PrivateTmp=yes
'''
        timer=f'''[Unit]
Description=Angebotsfinder 0.6.0 Fortsetzung pruefen
[Timer]
OnBootSec=2min
OnUnitInactiveSec=2min
Unit={RECOVER}
[Install]
WantedBy=timers.target
'''
        for name,data in ((UNIT,service),(RECOVER,recovery),(TIMER,timer)):
            dest=Path('/etc/systemd/system')/name
            if dest.is_symlink():raise ValueError('Verknüpfte Systemeinheit.')
            dest.write_text(data);dest.chmod(0o644)
    # Release the shared lock before scheduling the worker. First-run reset-failed
    # is optional: a new unit has no failed state.
    command('systemctl','daemon-reload')
    command('systemctl','enable','--now',TIMER)
    command('systemctl','reset-failed',UNIT,check=False)
    command('systemctl','start','--no-block',UNIT)
    print('Automatische Selbstprüfung gestartet. Speicherpunkte überstehen SSH-Abbrüche.',flush=True)
if __name__=='__main__':main(*sys.argv[1:])
