"""One interactive installation, then detached autonomous local processing."""
import fcntl,importlib.util,io,json,os,re,shlex,subprocess,sys,time,zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from util import ROOT,STATE,WORK,RELEASE,package_code,verify_inputs,verify_dataset
from autonomy.common import VERSION,atomic,digest,read
from autonomy.pipeline import analyse,initialize,bundle
from autonomy.activity import register
HOST='user@192.168.178.210'
REMOTE='/home/user/.angebotsfinder-mehrseiten-060-stage'
VAR='/var/lib/angebotsfinder-mehrseiten-060';APP='/opt/angebotsfinder-mehrseiten-060'


def progress(text,state='running',**extra):
    atomic(STATE/'status.json',dict(version=VERSION,release=RELEASE,state=state,text=text,updated=time.time(),**extra))


def transport():
    path=Path.home()/'jetson-whisper/deploy.py'
    if not path.is_file():raise RuntimeError('Die vorhandene Jetson-Verbindung fehlt')
    spec=importlib.util.spec_from_file_location('af_existing_ssh',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    if module.HOST!=HOST or not hasattr(module,'Admin'):raise RuntimeError('Unbekannte bestehende SSH-Verbindung')
    return module,module.Admin()


JOB_LIMIT=1200*1024**2  # muss unter der Grenze in jetson/install.py liegen


def _file_digest(path):
    h=__import__('hashlib').sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def package():
    """Jetson-Auftrag als Datei (nicht im RAM): bei allen Angebotsseiten einer Woche mehrere hundert MB Seitenbilder."""
    small={p.name:p.read_bytes() for p in (ROOT/'jetson').iterdir() if p.is_file() and p.suffix in ('.py','.ttf','.txt')}
    small['testplan.json']=(WORK/'testplan.json').read_bytes()
    small['vision-plan.json']=(STATE/'vision-plan.json').read_bytes()
    meta=read(STATE/'cpu-ready.json')
    if digest(small['vision-plan.json'])!=meta['plan_sha256']:raise ValueError('Automatischer Prüfplan wurde verändert')
    # Nur Seiten mit Bildmodell-Aufgaben zum Jetson.
    needed={t['original'] for t in read(STATE/'vision-plan.json',{}).get('tasks',[])}
    pages={p['file']:WORK/'inputs'/p['file'] for p in read(WORK/'inputs/input.json') if p['file'] in needed}
    total=sum(map(len,small.values()))+sum(path.stat().st_size for path in pages.values())
    if total>JOB_LIMIT:
        raise ValueError(f'Jetson-Auftrag zu groß ({total//1024**2} MB, Grenze {JOB_LIMIT//1024**2} MB); Seitenauswahl verkleinern (quellen.json → auswahl)')
    hashes={n:digest(b) for n,b in small.items()}
    hashes.update({n:_file_digest(path) for n,path in pages.items()})
    jobid=digest(json.dumps(hashes,sort_keys=True).encode())
    path=STATE/'auftrag.zip';temp=path.with_name('auftrag.zip.part')
    fixed=(2026,1,1,0,0,0)
    with zipfile.ZipFile(temp,'w') as z:
        for n,b in small.items():
            info=zipfile.ZipInfo(n,date_time=fixed);info.compress_type=zipfile.ZIP_DEFLATED;z.writestr(info,b,compresslevel=3)
        for n,source in pages.items():
            info=zipfile.ZipInfo(n,date_time=fixed);info.compress_type=zipfile.ZIP_STORED;info.file_size=source.stat().st_size
            with source.open('rb') as src,z.open(info,'w',force_zip64=True) as dst:
                for block in iter(lambda:src.read(1024*1024),b''):dst.write(block)
        info=zipfile.ZipInfo('manifest.json',date_time=fixed);info.compress_type=zipfile.ZIP_DEFLATED
        z.writestr(info,json.dumps(hashes,sort_keys=True).encode())
    temp.replace(path);atomic(STATE/'auftrag-id.json',{'id':jobid})
    return path,_file_digest(path)


def collected(raw,jobid):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=z.namelist()
        if len(names)!=len(set(names)) or len(names)>8000 or sum(i.file_size for i in z.infolist())>512*1024**2 or z.testzip():raise ValueError('Ungültiger Ergebnisumfang')
        if any(not(n in ('bericht.json','status.json','control.json','Pruefsummen.json','control.jpg') or
                   re.fullmatch(r's\d+-v-[a-f0-9]{20}-r[01]\.jpg',n)) for n in names):raise ValueError('Ungültiger Ergebnisdateiname')
        hashes=json.loads(z.read('Pruefsummen.json'))
        if set(hashes)!=set(names)-{'Pruefsummen.json'} or any(digest(z.read(n))!=sha for n,sha in hashes.items()):raise ValueError('Ergebnisprüfsumme falsch')
        status=json.loads(z.read('status.json'))
        if status.get('id')!=jobid:raise ValueError('Export gehört zu einem anderen Auftrag')
        if 'bericht.json' in names and json.loads(z.read('bericht.json')).get('id')!=jobid:raise ValueError('Bericht gehört zu einem anderen Auftrag')
        directory=STATE/'vision-evidence';directory.mkdir(exist_ok=True)
        for name in names:
            dest=directory/name
            if dest.is_symlink():raise ValueError('Verknüpfter Ergebnispfad')
            temp=dest.with_suffix('.tmp');temp.write_bytes(z.read(name));temp.replace(dest)
    return status


def jetson_password():
    """Jetson-Passwort nur aus der Umgebung des Startblocks (AF_JETSON_PASSWORT). Es steht in keiner Datei des Pakets,
    in keinem Protokoll und in keiner Diagnose; ohne die Variable gilt die bisherige Anmeldung im Terminal."""
    return os.environ.get('AF_JETSON_PASSWORT') or None


def _askpass_env():
    """ssh/scp holen das Passwort über SSH_ASKPASS aus der Umgebungsvariable (nicht aus der Befehlszeile)."""
    helper=STATE/'.jetson-askpass'
    script='#!/bin/sh\nprintf \'%s\\n\' "$AF_JETSON_PASSWORT"\n'
    if helper.is_symlink():raise ValueError('Verknüpfte Hilfsdatei')
    if not helper.is_file() or helper.read_text()!=script:helper.write_text(script)
    os.chmod(helper,0o700)
    return dict(os.environ,SSH_ASKPASS=str(helper),SSH_ASKPASS_REQUIRE='force',DISPLAY=os.environ.get('DISPLAY') or ':0')


def _login_options(options):
    """Vorhandene SSH-Optionen ohne BatchMode (BatchMode verbietet die Anmeldung mit Passwort)."""
    out,i=[],0
    while i<len(options):
        if options[i]=='-o' and i+1<len(options) and options[i+1].lower().startswith('batchmode'):i+=2;continue
        if str(options[i]).lower().startswith('-obatchmode'):i+=1;continue
        out.append(options[i]);i+=1
    return out


def remote(options,command,stdin=None,timeout=300):
    """Befehl auf dem Jetson mit Passwort-Anmeldung (ohne Terminal)."""
    p=subprocess.run(['ssh',*_login_options(options),'-o','ConnectTimeout=10','-o','NumberOfPasswordPrompts=1',HOST,command],
                     input=stdin,capture_output=True,text=True,timeout=timeout,env=_askpass_env())
    if p.returncode:raise RuntimeError(f'Jetson-Befehl fehlgeschlagen (Code {p.returncode}): '+(p.stderr or p.stdout).strip()[-300:])
    return p.stdout


def start_jetson(module,admin,path,sha):
    """Auftrag übertragen und mit sudo installieren (einmal im Terminal), dann die Abholung im Hintergrund starten."""
    prepare='from pathlib import Path;p=Path('+repr(REMOTE)+');assert not p.is_symlink();p.mkdir(mode=0o700,exist_ok=True)'
    code='from pathlib import Path;import hashlib,zipfile;p=Path('+repr(REMOTE)+');z=zipfile.ZipFile(p/"auftrag.zip");b=z.read("install.py");assert hashlib.sha256(b).hexdigest()=='+repr(digest((ROOT/'jetson/install.py').read_bytes()))+';(p/"install.py").write_bytes(b)'
    install='/usr/bin/python3 -I -B -u '+shlex.quote(REMOTE+'/install.py')+' '+shlex.quote(REMOTE+'/auftrag.zip')+' '+sha
    if jetson_password():
        # Ohne Terminal: SSH über SSH_ASKPASS, sudo liest das Passwort über -S von der Standardeingabe.
        options=list(admin.options)
        remote(options,'python3 -I -B -c '+shlex.quote(prepare))
        p=subprocess.run(['scp',*_login_options(options),'-o','ConnectTimeout=10','-o','NumberOfPasswordPrompts=1',str(path),HOST+':'+REMOTE+'/auftrag.zip'],
                         capture_output=True,text=True,timeout=1800,env=_askpass_env())
        if p.returncode:raise RuntimeError('Übertragung zum Jetson fehlgeschlagen: '+(p.stderr or p.stdout).strip()[-300:])
        remote(options,'python3 -I -B -c '+shlex.quote(code))
        print(remote(options,"sudo -S -p '' "+install,stdin=jetson_password()+'\n',timeout=1800).strip()[-600:],flush=True)
    else:
        admin.ssh('python3 -I -B -c '+shlex.quote(prepare))
        module.call(['scp',*admin.options,str(path),HOST+':'+REMOTE+'/auftrag.zip'],tty=True)
        admin.ssh('python3 -I -B -c '+shlex.quote(code))
        print('Jetzt gegebenenfalls das Jetson-sudo-Passwort eingeben.',flush=True)
        admin.ssh('sudo '+install)
    atomic(STATE/'ssh.json',{'options':list(admin.options),'updated':time.time()});os.chmod(STATE/'ssh.json',0o600)
    launch('collect')


def package_image_check(job,files,art='zuordnung'):
    """Jetson-Auftrag der Bildprüfung: Programm, Modellfestlegung, Fragen und fertige Ausschnitte (kein ganzes Seitenbild)."""
    data={p.name:p.read_bytes() for p in (ROOT/'jetson').iterdir() if p.is_file() and p.suffix in ('.py','.ttf','.txt')}
    data['testplan.json']=(ROOT/'testplan.json').read_bytes()
    data['vision-plan.json']=json.dumps(job,ensure_ascii=False,sort_keys=True).encode()
    data.update(files)
    if sum(map(len,data.values()))>JOB_LIMIT:raise ValueError('Bildprüfauftrag zu groß')
    hashes={n:digest(b) for n,b in data.items()}
    jobid=digest(json.dumps(hashes,sort_keys=True).encode())
    path=STATE/'auftrag.zip';temp=path.with_name('auftrag.zip.part');fixed=(2026,1,1,0,0,0)
    with zipfile.ZipFile(temp,'w') as z:
        for n,b in [*data.items(),('manifest.json',json.dumps(hashes,sort_keys=True).encode())]:
            info=zipfile.ZipInfo(n,date_time=fixed);info.compress_type=zipfile.ZIP_STORED if n.endswith('.jpg') else zipfile.ZIP_DEFLATED
            z.writestr(info,b)
    temp.replace(path);atomic(STATE/'auftrag-id.json',{'id':jobid,'art':art})
    return path,_file_digest(path)


def image_check():
    """Zeilen der fertigen Angebotstabelle auf dem Jetson von Qwen und Gemma nachprüfen lassen.
    True, wenn der Jetson-Auftrag läuft. Die Tabelle bleibt in jedem Fall gültig. 0.9.2: Scheitert die Anmeldung
    (z. B. niemand am Terminal), steht das samt Schritt auf der Webseite; erneutes Ausführen des Startblocks holt
    die Bildprüfung nach."""
    if os.environ.get('AF_OHNE_RIG')!='1' and os.environ.get('AF_MESSLAUF')!='1':
        # 0.9.5: Ist das Rig mit den großen Modellen erreichbar, prüft es die Tabelle (statt des Jetson).
        try:
            from angebote import rig
            url=rig.known_rig(STATE)
        except Exception as exc:
            url=None;print('Rig-Suche fehlgeschlagen: '+str(exc)[:160],flush=True)
        if url:
            stop_old_rig()
            launch('rigcheck')
            atomic(STATE/'bildpruefung-start.json',{'status':'gestartet','art':'rig','rig':url,'zeit':time.time()})
            progress('Bildprüfung auf dem Rig startet ('+url+') · Ergebnis erscheint automatisch in der Angebotstabelle',stage='rig')
            print('BILDPRÜFUNG AUF DEM RIG ('+url+'): große Bildmodelle prüfen die offenen Zeilen; das Ergebnis erscheint '
                  'automatisch in der Angebotstabelle. Läuft im Hintergrund weiter.',flush=True)
            return True
        print('Kein Rig erreichbar – Bildprüfung wie bisher auf dem Jetson.',flush=True)
    if os.environ.get('AF_OHNE_JETSON')=='1':
        print('Bildprüfung übersprungen (AF_OHNE_JETSON=1).',flush=True);return False
    if not (Path.home()/'jetson-whisper/deploy.py').is_file():
        print('Bildprüfung übersprungen: keine Jetson-Verbindung eingerichtet (~/jetson-whisper/deploy.py fehlt).',flush=True);return False
    step='Prüfplan erstellen'
    try:
        from quellen import _fitz
        from angebote import bildpruefung
        measure=os.environ.get('AF_MESSLAUF')=='1'
        if measure:
            # Messlauf: Fragearten der Bildmodelle auf von Hand geprüften Seiten messen (ändert die Tabelle nicht)
            from angebote import messlauf
            job,files=messlauf.plan(STATE,_fitz(ROOT,STATE,progress))
            if not job:
                print('Messlauf: keine der Referenzseiten im Archiv gefunden.',flush=True);return False
        else:
            job,files=bildpruefung.plan(STATE,_fitz(ROOT,STATE,progress))
        if not job:
            print('Bildprüfung: keine Zeile, die sie noch hochstufen könnte.',flush=True);return False
        line='='*72
        how=('Anmeldung am Jetson automatisch (Passwort aus dem Startblock).' if jetson_password() else
             'JETZT im Terminal anmelden: gegebenenfalls zuerst das SSH-Passwort des Jetson, danach das sudo-Passwort.')
        what=(f"MESSLAUF: {len(job['tasks'])} Angebote auf von Hand geprüften Seiten beantworten Qwen und Gemma (lokal, etwa 15 Stunden)."
              if measure else f"BILDPRÜFUNG: {len(job['tasks'])} Zeilen prüfen Qwen und Gemma auf dem Jetson (lokal, ohne Internet).")
        print(f"\a\n{line}\n{what}\n{how}\n{line}",flush=True)
        progress('Bildprüfung wartet auf die Anmeldung am Jetson im Terminal (SSH-/sudo-Passwort).',state='waiting_for_terminal')
        step='Anmeldung am Jetson (SSH)'
        module,admin=transport()
        for attempt in range(3):
            try:
                if jetson_password():remote(list(admin.options),'true',timeout=60)
                else:admin.ssh('true')
                break
            except Exception as exc:
                if attempt==2:raise
                print(f'\aAnmeldung am Jetson fehlgeschlagen ({str(exc)[:120]}). Neuer Versuch {attempt+2}/3'+
                      ('.' if jetson_password() else ' – bitte das Passwort eingeben.'),flush=True)
                time.sleep(5 if jetson_password() else 0)
        step='Auftrag packen'
        path,sha=package_image_check(job,files,art='messlauf' if measure else 'zuordnung')
        step='Auftrag übertragen und mit sudo installieren'
        start_jetson(module,admin,path,sha)
    except Exception as exc:
        record={'status':'fehlgeschlagen','schritt':step,'fehler':str(exc)[:1500],'zeit':time.time()}
        atomic(STATE/'bildpruefung-start.json',record);atomic(STATE/'bildpruefung-fehler.json',record)
        text=(f'Angebotstabelle fertig, Bildprüfung nicht gestartet ({step}: {str(exc)[:160]}). '
              'Zum Nachholen den Startblock erneut ausführen und das Jetson-Passwort eingeben.')
        print(text,flush=True);progress(text,state='complete')
        return False
    atomic(STATE/'bildpruefung-start.json',{'status':'gestartet','aufgaben':len(job['tasks']),'zeit':time.time()})
    progress('Bildprüfung läuft auf dem Jetson · Ergebnis erscheint automatisch in der Angebotstabelle',stage='vision')
    return True


def finish_image_check(jobid):
    from angebote import bildpruefung
    report=read(STATE/'vision-evidence/bericht.json',{})
    if report.get('id')!=jobid or report.get('art')!='zuordnung':raise ValueError('Bildprüfbericht gehört zu einem anderen Auftrag')
    summary=bildpruefung.apply(STATE,report)
    b=summary['bildpruefung']
    text=(f"Angebotstabelle mit Bildprüfung: {summary['artikel']} Artikel, {summary['bestaetigt']} bestätigt "
          f"(davon {b['hochgestuft']} durch die Bildprüfung), {summary['wahrscheinlich']} wahrscheinlich, "
          f"{summary.get('bitte_pruefen',0)} mit „bitte prüfen“, {summary.get('ausgeblendet',summary['unsicher'])} vermutlich falsch ausgeblendet.")
    done=read(STATE/'complete.json',{}) or {'version':VERSION,'outcome':'complete','modus':'pdf_textebene'}
    done.update(tabelle=summary,bildpruefung=b,zeit=time.time())
    atomic(STATE/'complete.json',done)
    progress(text,state='complete')


def launch(kind):
    file=ROOT/'client.py' if kind in ('collect','rig','rigcheck') else ROOT/'autonomy/controller.py'
    with (STATE/(kind+'.log')).open('ab',buffering=0) as log:
        child=subprocess.Popen([sys.executable,'-I','-B','-u',str(file),kind],stdin=subprocess.DEVNULL,
                               stdout=log,stderr=log,start_new_session=True,close_fds=True)
        register(STATE,kind,child.pid)
        return child


def collect():
    register(STATE,'collect')
    with (STATE/'collector.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        jobid=read(STATE/'auftrag-id.json')['id'];last_export=0;last_terminal=None
        while True:
            try:
                options=read(STATE/'ssh.json')['options'];base=['ssh',*options,'-o','BatchMode=yes','-o','ConnectTimeout=8',HOST]
                if jetson_password():  # Anmeldung mit Passwort statt BatchMode (funktioniert auch ohne Schlüssel/Mastersitzung)
                    base=['ssh',*_login_options(options),'-o','ConnectTimeout=8','-o','NumberOfPasswordPrompts=1',HOST]
                env=_askpass_env() if jetson_password() else None
                code='from pathlib import Path;print(Path('+repr(VAR+'/report.json')+').read_text())'
                p=subprocess.run(base+['python3 -I -B -c '+shlex.quote(code)],capture_output=True,text=True,timeout=25,env=env)
                if p.returncode:raise ConnectionError('Jetson vorübergehend nicht erreichbar; automatischer nächster Versuch')
                status=json.loads(p.stdout)
                if status.get('id')!=jobid:raise ValueError('Jetson meldet einen anderen Auftrag')
                atomic(STATE/'jetson-status.json',status)
                atomic(STATE/'connection-status.json',{'connected':True,'checked':time.time()})
                progress(status.get('phase','Bildmodelle laufen'),stage='vision',jetson_state=status['status'],progress=status.get('progress',{}))
                terminal=status['status'] in ('done','error','paused','restoration_pending','interrupted')
                signature=[status['status'],status.get('finished')]
                if time.monotonic()-last_export>120 or (terminal and signature!=last_terminal):
                    p=subprocess.run(base+['python3 -I -B '+shlex.quote(APP+'/export.py')+' '+shlex.quote(REMOTE+'/diagnose.zip')],capture_output=True,text=True,timeout=90,env=env)
                    if p.returncode:raise ConnectionError('Bildzwischenstand noch nicht abrufbar')
                    local=STATE/'download.part'
                    scp=['scp',*_login_options(options),'-o','NumberOfPasswordPrompts=1'] if jetson_password() else ['scp',*options,'-o','BatchMode=yes']
                    p=subprocess.run(scp+['-o','ConnectTimeout=8',HOST+':'+REMOTE+'/diagnose.zip',str(local)],capture_output=True,text=True,timeout=120,env=env)
                    if p.returncode:raise ConnectionError('Abholung wird automatisch wiederholt')
                    snap=collected(local.read_bytes(),jobid);local.unlink(missing_ok=True)
                    last_export=time.monotonic();last_terminal=signature
                    if snap.get('status')=='done' and not snap.get('restoration',{}).get('needed') and read(STATE/'auftrag-id.json',{}).get('art')=='messlauf':
                        atomic(STATE/'jetson-status.json',snap)
                        done=read(STATE/'complete.json',{}) or {'version':VERSION,'outcome':'complete','modus':'pdf_textebene'}
                        done.update(bildpruefung={'messlauf':True,'zeit':time.time()});atomic(STATE/'complete.json',done)
                        progress('Messlauf der Bildmodelle fertig. Bitte die Kurzdiagnose (Zwischenstand / Diagnose-ZIP) schicken.',state='complete')
                        return
                    if snap.get('status')=='done' and not snap.get('restoration',{}).get('needed') and read(STATE/'auftrag-id.json',{}).get('art')=='zuordnung':
                        atomic(STATE/'jetson-status.json',snap)
                        finish_image_check(jobid);return
                    if snap.get('status')=='done' and not snap.get('restoration',{}).get('needed'):
                        atomic(STATE/'jetson-status.json',snap)
                        progress('Bildmodelle fertig · Widersprüche abgleichen und abschließend nachlesen')
                        subprocess.run([sys.executable,'-I','-B','-u',str(ROOT/'autonomy/controller.py'),'finish'],check=True)
                        return
                if status['status']=='error' and not status.get('restoration',{}).get('needed'):
                    if read(STATE/'auftrag-id.json',{}).get('art') in ('zuordnung','messlauf'):
                        progress('Bildprüfung angehalten: '+str(status.get('error'))[:300]+'. Die Angebotstabelle ohne Bildprüfung bleibt gültig.',state='complete');return
                    progress('Bildnachprüfung angehalten: '+str(status.get('error')),state='error');bundle(STATE,WORK,code_root=ROOT);return
            except (ConnectionError,subprocess.TimeoutExpired,OSError) as exc:
                atomic(STATE/'connection-status.json',{'connected':False,'message':str(exc),'checked':time.time()})
            except Exception as exc:
                progress('Auswertung angehalten: '+str(exc),state='error');bundle(STATE,WORK,code_root=ROOT);return
            time.sleep(8)


def rig_measurement():
    """Messung der großen Bildmodelle auf dem Rig (angebote/rig.py), unabhängig vom Wochenlauf und vom Terminal.
    0.9.21: Ist das Rig aus, lässt der Pi es über Home Assistant einschalten (wie im Wochenlauf, mit Stromzyklus), hält
    die Anforderung gültig und fährt es nach der Messung wieder herunter (AF_RIG_STROM=0 schaltet das ab)."""
    import threading
    with (STATE/'rig.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return  # läuft schon
        register(STATE,'rig')
        info=read(STATE/'process-rig.json',{});info['release']=RELEASE;atomic(STATE/'process-rig.json',info)
        from angebote import rig,rigstrom
        from quellen import _fitz
        stop=threading.Event()
        def wach_halten():
            while not stop.wait(300):
                try:rigstrom.verlaengern(STATE)
                except Exception:pass
        threading.Thread(target=wach_halten,daemon=True).start()
        try:
            _messung_strom(rig,rigstrom)
            rig.main(STATE,lambda:_fitz(ROOT,STATE,lambda text,**k:rig.status(STATE,'vorbereiten',str(text))))
        except Exception as exc:
            rig.status(STATE,'fehler','Rig-Messung angehalten: '+str(exc)[:300]+' ('+type(exc).__name__+'). Startblock erneut ausführen setzt fort.')
            raise
        finally:
            stop.set()
            last=rig._read(rig.rig_dir(STATE)/'status.json',{}) or {}
            text=_rig_freigeben(lambda t:rig.status(STATE,last.get('zustand') or 'fertig',t),messung=True)
            if text:rig.status(STATE,last.get('zustand') or 'fertig',(last.get('text') or 'Rig-Messung beendet.')+text)


def _messung_strom(rig,rigstrom):
    """Rig für die Messung einschalten lassen (Steckdose über Home Assistant), wenn es nicht schon läuft."""
    if os.environ.get('AF_RIG_STROM')=='0':return
    try:
        if rig.known_rig(STATE):return
    except Exception:pass
    rig.status(STATE,'suche','Rig wird eingeschaltet (Steckdose über Home Assistant) …')
    # 0.9.25: eigener Zähler je Start. Bisher je Tag (höchstens zwei Anforderungen): am 20.12. waren die nach zwei
    # Messungen verbraucht, und die dritte wartete auf ein Rig, das niemand einschaltete. Messungen startet nur der
    # Startblock von Hand; das Ein-Aus-Pendeln, gegen das die Grenze schützt, gibt es hier nicht.
    url,text=rigstrom.bereitstellen(STATE,'Messung '+time.strftime('%Y-%m-%d %H:%M:%S'),lambda:rig.known_rig(STATE),grund='Rig-Messung')
    if not url:rig.status(STATE,'suche',text.split(' – ')[0]+' – suche alle 2 Minuten weiter.')


def stop_old_rig():
    """Eine Messung aus einem früheren Programmpaket beenden (sie kennt den Vorrang der Wochenprüfung nicht und würde
    sonst Modelle auf dem Rig hin- und herladen). Gespeicherte Antworten bleiben erhalten."""
    from autonomy.activity import process_identity
    info=read(STATE/'process-rig.json',{})
    if not(info.get('start') and process_identity(info.get('pid'))==info['start']):return False
    if info.get('release')==RELEASE:return False
    import signal
    try:os.kill(info['pid'],signal.SIGTERM)
    except OSError:return False
    for _ in range(60):
        if process_identity(info['pid'])!=info['start']:break
        time.sleep(.5)
    print('Rig-Messung des vorherigen Pakets beendet; sie setzt mit diesem Paket fort.',flush=True)
    return True


def rig_check_process():
    """Bildprüfung der Wochentabelle auf dem Rig (Hintergrundprozess, unabhängig vom Terminal)."""
    with (STATE/'rigcheck.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        register(STATE,'rigcheck')
        from angebote import rig,rigstrom
        from quellen import _fitz

        def say(text):
            progress(text,stage='rig')
            rigstrom.verlaengern(STATE)  # Anforderung bleibt gültig, solange das Rig arbeitet
        try:
            fitz=_fitz(ROOT,STATE,lambda text,**k:say(str(text)))
            summary=rig.weekly_check(STATE,fitz,say=say)
            if summary is not None:summary=_seitenblick_woche(summary,fitz,say)
        except Exception as exc:
            record={'status':'fehlgeschlagen','art':'rig','fehler':str(exc)[:1500],'zeit':time.time()}
            atomic(STATE/'bildpruefung-fehler.json',record)
            # 0.9.37: Suchbegriffe trotzdem vergeben (Text, ohne Bild); ohne sie findet Home Assistant neue Artikel schlecht
            tags='' if isinstance(exc,rig.RigGone) else _suchbegriffe(rig,say)
            text=('Angebotstabelle fertig, Bildprüfung auf dem Rig angehalten: '+str(exc)[:200]+'. Der nächste Wochenlauf (sonntags stündlich) oder der Startblock setzt fort.'
                  +tags+_rig_freigeben(say))
            progress(text,state='complete');print(text,flush=True);return
        tags=_suchbegriffe(rig,say)
        tags+=_rig_freigeben(say)
        done=read(STATE/'complete.json',{}) or {'version':VERSION,'outcome':'complete','modus':'pdf_textebene'}
        if summary is None:
            done.update(bildpruefung={'rig':True,'geprueft':0,'zeit':time.time()});atomic(STATE/'complete.json',done)
            progress('Angebotstabelle fertig · keine offene Zeile für die Bildprüfung.'+tags,state='complete');return
        b=summary['bildpruefung']
        done.update(tabelle=summary,bildpruefung=b,zeit=time.time());atomic(STATE/'complete.json',done)
        check=summary.get('bitte_pruefen',0);gone=summary.get('ausgeblendet',summary['unsicher'])
        shown=summary['bestaetigt']+summary['wahrscheinlich']+check
        rule={'gegenfrage_einer':'; Gegenfrage bei einem Modell','zwei_von_drei':'; zwei von drei Modellen'}.get(b.get('pruefregel'),'')
        sb=b.get('seitenblick') or {}
        page=(f", {sb.get('gesamt',0)} durch den Seitenblick ({' + '.join(sb.get('modelle',[]))}, {sb.get('seiten',0)} Seiten)" if sb else '')
        text=(f"Angebotstabelle mit Bildprüfung auf dem Rig ({', '.join(b.get('modelle',[]))}{rule}): {shown} von {summary['artikel']} Artikeln angezeigt · "
              f"{summary['bestaetigt']} bestätigt (davon {b['hochgestuft']} durch die Bildprüfung{page}), {summary['wahrscheinlich']} wahrscheinlich, "
              f"{check} mit „bitte prüfen“, {gone} vermutlich falsch ausgeblendet."+tags)
        progress(text,state='complete');print(text,flush=True)


def _seitenblick_woche(summary,fitz,say):
    """0.9.33: Seitenblick nach der Bildprüfung (angebote/seitenblick.weekly), wenn die Messung ihn freigegeben hat.
    Fällt das Rig aus, setzt der nächste Wochenlauf fort (wie bei der Bildprüfung); jeder andere Fehler lässt die Tabelle
    so, wie die Bildprüfung sie geschrieben hat."""
    from angebote import rig,seitenblick
    try:
        return seitenblick.weekly(STATE,fitz,say=say) or summary
    except (rig.RigGone,rig.RigCrash):
        raise
    except Exception as exc:
        say('Seitenblick übersprungen: '+str(exc)[:200])
        atomic(STATE/'seitenblick-fehler.json',{'fehler':str(exc)[:1500],'zeit':time.time()})
        return summary


def _suchbegriffe(rig,say):
    """Suchbegriffe je Angebot vom Rig (für den Abgleich mit Einkaufs- und Wunschliste). Fehler halten nichts auf."""
    try:
        neu=rig.suchbegriffe_ergaenzen(STATE,say=say)
        return f' Suchbegriffe ergänzt ({neu} neue Artikel).'
    except Exception as exc:
        atomic(STATE/'suchbegriffe-fehler.json',{'fehler':str(exc)[:800],'zeit':time.time()})
        return ' Suchbegriffe nicht ergänzt: '+str(exc)[:120]


def target_monday(today):
    """Stichtag des Wochenlaufs: samstags und sonntags der kommende Montag (Prospekte der nächsten Woche), sonst heute."""
    import datetime
    return today+datetime.timedelta(days=7-today.weekday()) if today.weekday()>=5 else today


def weekly_run():
    """Wochenlauf (crontab, Standard sonntags stündlich 07:30–21:30): die Prospekte der kommenden Woche abrufen, alle Seiten
    auswerten, Bildprüfung und Suchbegriffe auf dem Rig. Ohne Terminal und ohne Jetson (tagsüber Spracherkennung).
    Ist die Woche ausgewertet und vom Rig geprüft, tut ein weiterer Versuch nichts; fehlt nur die Bildprüfung (Rig war
    aus), wird sie nachgeholt; erscheint später noch ein Prospekt für die Woche (Nachzügler), wird neu ausgewertet –
    gespeicherte Rig-Antworten und Suchbegriffe werden dabei wiederverwendet."""
    import datetime
    monday=target_monday(datetime.date.today());week=monday.strftime('%G-KW%V')
    os.environ.update(AF_ALLE_SEITEN='1',AF_OHNE_JETSON='1',AF_WOCHENLAUF='1',AF_HEUTE=monday.isoformat())
    now=time.strftime('%d.%m. %H:%M')
    try:
        from beschaffung import woche
        from quellen import _fitz,zielprospekte
        report=woche.run(STATE,log=lambda text:None)  # bekannte Prospekte werden erkannt, nicht neu ausgewertet
        os.environ['AF_ABRUF_ERLEDIGT']='1'
        pdfs=zielprospekte(STATE,monday.isoformat(),_fitz(ROOT,STATE,progress))
        print(now+' Wochenlauf '+week+': Abruf '+str(report.get('neue_seiten',0))+' neue Seiten, '+str(len(pdfs))+
              ' Prospekte gelten ab '+monday.strftime('%d.%m.'),flush=True)
    except Exception as exc:
        print(now+' Wochenlauf '+week+': Abruf fehlgeschlagen ('+str(exc)[:200]+'), neuer Versuch in einer Stunde.',flush=True)
        return 'abruf_fehler'
    if not pdfs:
        print(now+' Wochenlauf '+week+': noch kein Prospekt für diese Woche, neuer Versuch in einer Stunde.',flush=True)
        return 'warten'
    state=weekly_state(STATE,week,pdfs)
    if state=='fertig':
        print(now+' Wochenlauf: '+week+' ist ausgewertet und vom Rig geprüft.',flush=True)
        if not _rigcheck_laeuft():  # z. B. Pi neu gestartet, bevor das Rig freigegeben war
            text=_rig_freigeben(lambda t:print(time.strftime('%d.%m. %H:%M')+' '+t,flush=True))
            if text:print(now+text,flush=True)
        return state
    print(now+' '+rig_bereitstellen(week),flush=True)
    if state=='neu':
        known=set((read(STATE/'wochenlauf.json',{}) or {}).get('pdfs') or []) if (read(STATE/'wochenlauf.json',{}) or {}).get('woche')==week else set()
        print(now+' Wochenlauf '+week+': '+('weitere Prospekte erschienen, Woche neu auswerten' if known else 'ganze Woche auswerten')+
              ' (gespeicherte Rig-Antworten werden wiederverwendet).',flush=True)
        atomic(STATE/'wochenlauf.json',{'woche':week,'stichtag':monday.isoformat(),'pdfs':pdfs,'zeit':time.time()})
        atomic(STATE/'neue-auswahl-angefordert',{'angefordert':time.time(),'grund':'Wochenlauf '+week})
    else:
        print(now+' Wochenlauf '+week+': Tabelle steht, Bildprüfung auf dem Rig nachholen.',flush=True)
    main()
    return state


def _rigcheck_laeuft():
    """Läuft die Bildprüfung der Wochentabelle? 0.9.21: an der Sperre erkannt. Die Prozessdatei kann ein zweiter
    Start überschrieben haben, der sofort wieder endet (20.12.: stündlicher Wochenlauf während der Prüfung)."""
    with (STATE/'rigcheck.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:return True
        fcntl.flock(lock,fcntl.LOCK_UN)
        return False


def rig_bereitstellen(week):
    """Rig für den Wochenlauf anfordern (Steckdose über Home Assistant, rigstrom.py) und warten; kommt es nicht hoch,
    Stromzyklus (Steckdose aus, 10 Minuten, wieder an). Läuft es schon (von Hand eingeschaltet), wird nichts angefordert –
    und hinterher auch nicht ausgeschaltet, außer der Wochenlauf hatte es vorher schon angefordert."""
    from angebote import rig,rigstrom
    try:
        url=rig.known_rig(STATE)
        if url and rigstrom.angefordert(STATE):
            rigstrom.melden(STATE,phase='laeuft',text='Rig läuft ('+url+') · Wochenlauf')
            return 'Rig erreichbar ('+url+'); vom Wochenlauf angefordert, wird danach heruntergefahren.'
        if url:return 'Rig läuft schon (nicht vom Wochenlauf eingeschaltet, bleibt an).'
    except Exception:pass
    return rigstrom.bereitstellen(STATE,week,lambda:rig.known_rig(STATE))[1]


def _rig_freigeben(say,messung=False):
    """Nach der Arbeit auf dem Rig: hat der Pi es angefordert (Wochenlauf oder Rig-Messung), per SSH herunterfahren und
    Home Assistant melden, dass der Strom weg darf. Läuft noch die jeweils andere Arbeit, bleibt es an."""
    from angebote import rig,rigstrom
    if not rigstrom.angefordert(STATE):return ''
    if messung:
        if _rigcheck_laeuft():return ' Rig bleibt an (Bildprüfung der Wochentabelle läuft und fährt es danach herunter).'
    else:
        info=read(STATE/'process-rig.json',{})
        from autonomy.activity import process_identity
        if info.get('start') and process_identity(info.get('pid'))==info['start']:
            rigstrom.melden(STATE,phase='messung',text='Rig-Messung läuft – Rig bleibt an');return ' Rig bleibt an (Rig-Messung läuft).'
    url=None
    try:url=rig.known_rig(STATE)
    except Exception:pass
    url=url or (rig._read(rig.rig_dir(STATE)/'adresse.json',{}) or {}).get('rig')
    if not url:
        rigstrom.melden(STATE,bedarf=False,heruntergefahren=False,phase='fehler',text='Rig-Adresse unbekannt – Strom bleibt an')
        return ' Rig-Adresse unbekannt, Strom bleibt an.'
    rigstrom.melden(STATE,phase='herunterfahren',text='Rig fährt herunter')
    say('Rig fährt herunter …')
    ok,text=rigstrom.herunterfahren(STATE,url)
    rigstrom.melden(STATE,bedarf=False,heruntergefahren=ok,phase='aus' if ok else 'fehler',text=text)
    return ' '+text+('; Home Assistant schaltet die Steckdose aus.' if ok else '.')


def weekly_state(state,week,pdfs):
    """'fertig' (Woche ganz ausgewertet und geprüft), 'pruefen' (ausgewertet, Bildprüfung fehlt) oder 'neu' (noch nicht
    ausgewertet, oder seitdem ist ein weiterer Prospekt für die Woche erschienen)."""
    plan=read(state/'selected-sources-plan.json',{}) or {}
    done=read(state/'complete.json',{}) or {}
    last=read(state/'wochenlauf.json',{}) or {}
    if not done or last.get('woche')!=week or plan.get('selection_method')!='alle' or done.get('version')!=VERSION:
        return 'neu'
    if set(pdfs)-set(last.get('pdfs') or []):
        return 'neu'
    return 'fertig' if done.get('bildpruefung') else 'pruefen'


def refresh_rig_evaluation():
    """0.9.22: Rig-Auswertung (zustand/rig/auswertung.*, Grundlage der Modellwahl am Sonntag) bei jedem Paketstart mit
    dem aktuellen Programm neu rechnen, auch ohne Rig. Ohne frühere Messung: nichts."""
    if not (STATE/'rig'/'plan.json').is_file():return None
    try:
        from angebote import rig
        result=rig.evaluate(STATE)
        if result and result.get('kurz'):print('RIG-AUSWERTUNG ERNEUERT: '+result['kurz'],flush=True)
        return result
    except Exception as exc:
        print('Rig-Auswertung nicht erneuert: '+str(exc)[:200],flush=True)
        return None


def refresh_page_evaluation():
    """0.9.33: Seitenblick-Auswertung (zustand/rig/seitenblick/auswertung.*) bei jedem Paketstart neu rechnen – nach der
    Rig-Auswertung, deren Urteil je Zeile sie braucht. Sie entscheidet, ob der Seitenblick sonntags mitprüft."""
    if not (STATE/'rig'/'seitenblick'/'plan.json').is_file():return None
    try:
        from angebote import seitenblick
        result=seitenblick.evaluate(STATE)
        if result and result.get('kurz'):print('SEITENBLICK-AUSWERTUNG ERNEUERT: '+result['kurz'],flush=True)
        return result
    except Exception as exc:
        print('Seitenblick-Auswertung nicht erneuert: '+str(exc)[:200],flush=True)
        return None


def start_rig():
    if os.environ.get('AF_RIG_MESSUNG')!='1':return
    from autonomy.activity import process_identity
    stop_old_rig()
    info=read(STATE/'process-rig.json',{})
    if info.get('start') and process_identity(info.get('pid'))==info['start']:
        print('RIG-MESSUNG LÄUFT BEREITS im Hintergrund (Stand auf der Fortschrittsseite).',flush=True);return
    launch('rig')
    print('RIG-MESSUNG GESTARTET: Der Pi sucht das Rig im Heimnetz, lädt die Bildmodelle dort und misst sie an den von Hand '
          'geprüften Seiten. Läuft im Hintergrund weiter (auch bei geschlossenem Terminal); Stand auf der Fortschrittsseite.',flush=True)


def week_table(url):
    """Angebotstabelle direkt aus der PDF-Textebene (Sekunden). True: alle Seiten haben Text, Lauf ist fertig."""
    try:
        from quellen import _fitz
        from angebote.wochentabelle import build
        progress('Angebotstabelle aus der Textebene der Prospekte erstellen')
        summary=build(STATE,_fitz(ROOT,STATE,progress),progress)
    except Exception as exc:
        print('Angebotstabelle nicht erstellt: '+str(exc)[:300],flush=True)
        atomic(STATE/'angebotstabelle-fehler.json',{'fehler':str(exc)[:1500],'zeit':time.time()})
        return False
    if not summary:return False
    print(f"ANGEBOTSTABELLE: {summary['artikel']} Artikel · {summary['bestaetigt']} bestätigt · {summary['wahrscheinlich']} wahrscheinlich · {summary.get('bitte_pruefen',0)} bitte prüfen · {summary.get('ausgeblendet',summary['unsicher'])} ausgeblendet · "
          f"{summary['offen_fuer_bildpruefung']} Grafikpreise offen\nTABELLE: {url}angebotstabelle.html",flush=True)
    if not summary.get('artikel') or os.environ.get('AF_BILDPRUEFUNG')=='1':
        # Nur reine Bildprospekte (kein Artikel aus einer Textebene): der bisherige Bildweg (OCR, Jetson) läuft weiter.
        # 0.9.1: Einzelne Bildseiten neben Textseiten schicken nicht mehr den ganzen Lauf in den langsamen OCR-Weg;
        # sie stehen in der Tabelle unter "offen".
        return False
    text=(f"Angebotstabelle fertig: {summary['artikel']} Artikel, {summary['bestaetigt']} bestätigt, {summary['wahrscheinlich']} wahrscheinlich, {summary.get('bitte_pruefen',0)} mit „bitte prüfen“, {summary.get('ausgeblendet',summary['unsicher'])} ausgeblendet. "
          'Link „Angebotstabelle der Woche“ öffnen.')
    progress(text,state='complete')
    atomic(STATE/'complete.json',{'version':VERSION,'outcome':'complete','modus':'pdf_textebene','tabelle':summary,'zeit':time.time()})
    if image_check() and read(STATE/'bildpruefung-start.json',{}).get('art')!='rig':
        print('BILDPRÜFUNG LÄUFT: Qwen und Gemma prüfen die Zuordnungen auf dem Jetson; das Ergebnis erscheint automatisch in der '
              'Angebotstabelle (Spalte Bildprüfung). Nachtjobs und Whisper behalten Vorrang.',flush=True)
    print('FERTIG: '+text,flush=True)
    return True


def keep_checked_week():
    """0.9.18: Ist die Woche fertig ausgewertet UND vom Rig geprüft, behält ein neues Paket sie und schreibt nur die
    Ausgaben neu (Tabelle, CSV, Datenbank, Preisverlauf, Preisliste) – ohne das Rig, das sonst aus ist. Neu auswerten
    erzwingt AF_NEU_AUSWERTEN=1 im Startblock. True, wenn behalten."""
    done=read(STATE/'complete.json',{}) or {}
    tabelle=read(STATE/'angebotstabelle.json',{}) or {}
    if os.environ.get('AF_NEU_AUSWERTEN')=='1' or done.get('modus')!='pdf_textebene' or not done.get('bildpruefung') \
            or not tabelle.get('angebote'):
        return False
    from angebote.wochentabelle import write_outputs
    write_outputs(STATE,tabelle)
    done.update(version=VERSION,neu_geschrieben_von=RELEASE);atomic(STATE/'complete.json',done)
    return True


def new_package_run():
    """Ein neues Programmpaket setzt nie den Lauf eines anderen fort (sonst zeigt es alte Ergebnisse). 0.9.14: War die
    Woche fertig aus der Textebene ausgewertet, wertet es aber dieselben Seiten neu aus (Sekunden) statt neu abzurufen
    und auszuwählen; Rig-Antworten und Suchbegriffe kommen aus dem Speicher. Liefert (Archivordner, wiederverwendet)."""
    from laufwechsel import archive_run
    same=(read(STATE/'complete.json',{}) or {}).get('modus')=='pdf_textebene' and \
        (read(STATE/'selected-sources-plan.json',{}) or {}).get('mode')=='weekly_download'
    moved=archive_run(STATE,reason='Neues Programmpaket '+RELEASE,force=True,mark_used=(STATE/'complete.json').is_file(),
                      release_unfinished=True)
    if same and (moved/'selected-sources-plan.json').is_file() and not (STATE/'selected-sources-plan.json').exists():
        import shutil
        shutil.copy2(moved/'selected-sources-plan.json',STATE/'selected-sources-plan.json')
        return moved,True
    return moved,False


def main():
    if os.geteuid()==0:raise RuntimeError('Auf dem Server-Pi als user ohne sudo starten')
    register(STATE,'client')
    from laufwechsel import archive_run,claim_run,foreign_run
    code=package_code()
    moved=archive_run(STATE)
    if moved:
        print('NEUE SEITENAUSWAHL: Bisheriger Lauf archiviert unter '+str(moved),flush=True)
        progress('Neue Seitenauswahl · bisheriger Lauf archiviert, andere Angebotsseiten werden gesucht',state='starting')
    elif foreign_run(STATE,RELEASE,code):
        # Ein neues Programmpaket setzt nie den Lauf eines anderen Pakets fort (sonst zeigt es alte Seiten und Ergebnisse).
        # Abgeschlossene Läufe sperren ihre Seiten (Ergebnis steht in der Datenbank); abgebrochene geben sie frei.
        if keep_checked_week():
            moved,reused=None,None
            print('NEUES PROGRAMMPAKET '+RELEASE+': die fertig geprüfte Woche bleibt; Tabelle, Preisverlauf und Preisliste wurden '
                  'neu geschrieben (Rig nicht nötig).',flush=True)
        else:
            moved,reused=new_package_run()
        if reused is None:pass
        elif reused:
            print('NEUES PROGRAMMPAKET '+RELEASE+': dieselben Prospektseiten werden mit dem neuen Programm ausgewertet (kein neuer '
                  'Abruf, gespeicherte Rig-Antworten werden wiederverwendet). Vorheriger Lauf: '+str(moved),flush=True)
            progress('Neues Programmpaket '+RELEASE+' · dieselben Seiten werden neu ausgewertet',state='starting')
        else:
            print('NEUES PROGRAMMPAKET '+RELEASE+': Lauf des vorherigen Pakets archiviert unter '+str(moved),flush=True)
            progress('Neues Programmpaket '+RELEASE+' · Prospekte werden neu abgerufen und ausgewählt',state='starting')
    claim_run(STATE,RELEASE,code)
    (STATE/'fehler.json').unlink(missing_ok=True)  # Fehler eines früheren Startversuchs (steckt in dessen Kurzdiagnose)
    if not read(STATE/'complete.json'):
        progress('Start läuft · Originalbelege prüfen und Webansicht vorbereiten',state='starting')
    verify_inputs()
    from start import preview
    url=preview()
    print('\nANGEBOTSFINDER '+RELEASE+' · Paket '+code[:8]+' · AUTOMATISCHE SELBSTPRÜFUNG',flush=True)
    print('FORTSCHRITT UND ERGEBNIS: '+url,flush=True)
    refresh_rig_evaluation()
    refresh_page_evaluation()
    try:start_rig()
    except Exception as exc:print('Rig-Messung nicht gestartet: '+str(exc)[:200],flush=True)
    try:
        # Wiederkehrender Prospektabruf (Mo–Sa, morgens und abends) ohne sudo.
        from beschaffung import zeitplan
        plan=read(ROOT/'beschaffung/quellen.json',{}).get('zeitplan',{})
        if os.environ.get('AF_OHNE_ABRUF')!='1':
            zeitplan.install(ROOT,STATE,plan)
            print('PROSPEKTABRUF EINGERICHTET: '+plan.get('tage','Mo-Sa')+' um '+', '.join(plan.get('uhrzeiten',[]))+' Uhr (crontab).'+
                  (' WOCHENLAUF: '+plan['wochenlauf']+' Uhr (ganze Woche auswerten, Bildprüfung und Suchbegriffe auf dem Rig, '
                   'sobald es eingeschaltet ist).' if plan.get('wochenlauf') else ''),flush=True)
    except Exception as exc:
        print('Zeitplan für den Prospektabruf nicht eingerichtet: '+str(exc)[:200],flush=True)
    done=read(STATE/'complete.json',{})
    if done.get('version')==VERSION:
        started=read(STATE/'bildpruefung-start.json',{})
        if done.get('modus')=='pdf_textebene' and not done.get('bildpruefung'):
            if started.get('status')=='gestartet' and started.get('art')=='rig':
                launch('rigcheck');print('BILDPRÜFUNG AUF DEM RIG LÄUFT: wird fortgesetzt.',flush=True)
            elif started.get('status')=='gestartet' and read(STATE/'auftrag-id.json',{}).get('art') in ('zuordnung','messlauf') and (STATE/'ssh.json').is_file():
                launch('collect');print('BILDPRÜFUNG LÄUFT: Abholung der Jetson-Ergebnisse wird fortgesetzt.',flush=True)
            else:
                print('BILDPRÜFUNG NACHHOLEN: Die Angebotstabelle steht; die Bildprüfung wird jetzt gestartet.',flush=True)
                if image_check():
                    print('BILDPRÜFUNG LÄUFT: Das Ergebnis erscheint automatisch in der Angebotstabelle (Spalte Bildprüfung).',flush=True)
                print('FERTIG',flush=True);return
        print('ERKENNUNG BEENDET: Der gespeicherte Bericht zeigt verbleibende Befunde oder bestandene Belegprüfungen.',flush=True);return
    from quellen import prepare_sources,prepare_weekly_sources,SourceUnavailable
    from fresh import prepare_observations
    while not read(STATE/'dataset-ready.json'):
        try:
            # 0.6.0: zuerst selbstständiger Abruf aktueller Prospekte; nur wenn dieser
            # keine verwendbare neue Seite liefert, greift der bisherige Archivweg.
            sources=None
            weekly=os.environ.get('AF_WOCHENLAUF')=='1'
            try:sources=prepare_weekly_sources(ROOT,STATE,progress,render=False)
            except Exception as exc:
                atomic(STATE/'weekly-error.json',{'error':str(exc)[:1500],'time':time.time()})
                print('Wochenabruf nicht möglich: '+str(exc)[:300],flush=True)
            if sources is None and weekly:
                # Wochenlauf aus der crontab: nie auf Uploads warten (niemand am Terminal); nächster Versuch in einer Stunde
                progress('Wochenlauf: keine Prospekte für die Woche gefunden · neuer Versuch in einer Stunde',state='complete')
                print('WOCHENLAUF: keine auswertbaren Prospekte für die Woche, neuer Versuch in einer Stunde.',flush=True);return
            if sources is None:sources=prepare_sources(ROOT,STATE,progress)
            # 0.8.0: Angebotstabelle zuerst aus der exakten Textebene. Haben alle Seiten Text, ist der Lauf damit fertig;
            # die langsame Bild-OCR läuft nur noch für reine Bildprospekte. 0.9.14: Seitenbilder erst rendern, wenn
            # dieser Weg wirklich gebraucht wird.
            if sources.get('mode')=='weekly_download' and week_table(url):return
            if weekly:
                print('WOCHENLAUF: Angebotstabelle nicht erstellt (Einzelheiten auf der Fortschrittsseite).',flush=True);return
            if sources.get('unrendered'):sources=prepare_weekly_sources(ROOT,STATE,progress)
            prepare_observations(ROOT,STATE,sources['pages'],progress)
            plan=dict(read(ROOT/'testplan.json'),pages=sources['pages'],execution={'overnight_authorized':True,'paperless_windows':[{'start':'01:55','end':'04:15'}]})
            plan['source_selection']={'mode':sources.get('mode','fixed_original_sources'),'plan_id':sources['plan_id']}
            if sources.get('mode') in ('uploaded_new_sources','weekly_download'):
                plan['source_selection']['selected_plan_sha256']=digest((STATE/'selected-sources-plan.json').read_bytes())
            atomic(WORK/'testplan.json',plan)
            verify_dataset();atomic(STATE/'dataset-ready.json',{'version':VERSION,'pages':len(sources['pages']),'mode':sources.get('mode')})
            # Seiten gelten erst als verwendet, wenn der Lauf abgeschlossen oder eine Neuauswahl angefordert ist
            # (laufwechsel.archive_run). Ein abgebrochener Lauf sperrt seine Seiten nicht.
        except SourceUnavailable as exc:
            if os.environ.get('AF_WOCHENLAUF')=='1':raise  # crontab: niemand lädt etwas hoch, nicht ewig warten
            progress('Vollständige Originalprospekte noch nicht gefunden. Die Webansicht zeigt fehlende Quellen und nimmt PDF/ZIP-Uploads an.',state='waiting_for_sources',details=exc.details)
            print('QUELLEN FEHLEN: '+str(exc)+'. Fortschrittsseite öffnen; Quellen können dort hochgeladen werden.',flush=True)
            while not (STATE/'sources-changed').exists():time.sleep(2)
            (STATE/'sources-changed').unlink(missing_ok=True)
    verify_dataset();initialize(WORK,STATE)
    analyse(WORK,STATE)
    if not read(STATE/'cpu-ready.json'):
        print('Lokale Nachprüfung läuft. Bis zum einmaligen Jetson-Start Terminal offen lassen.',flush=True)
        child=launch('cpu')
        while not read(STATE/'cpu-ready.json'):
            if child.poll() is not None:
                status=read(STATE/'status.json',{})
                if status.get('state')=='resource_wait':
                    print('Freier RAM wird erneut geprüft; gespeicherte Ausschnitte bleiben erhalten.',flush=True)
                    time.sleep(20);child=launch('cpu');continue
                with (STATE/'cpu.lock').open('a') as probe:
                    try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError:pass
                    else:raise RuntimeError(status.get('text','Lokale Nachprüfung unerwartet beendet'))
            time.sleep(1)
    plan=read(STATE/'vision-plan.json',{})
    if not plan.get('tasks'):
        from autonomy.controller import finish
        finish(WORK,STATE,skip_vision=True)
        print('ERKENNUNG BEENDET: Alle bekannten Aufgaben sind lokal geprüft. Ergebnis im Weblink.',flush=True);return
    progress('Lokale Nachprüfung beendet. Der einmalige Jetson-Start läuft im Terminal; dieses bis zur Startbestätigung offen lassen.',state='waiting_for_terminal')
    print('JETSON-START: Gegebenenfalls SSH-/sudo-Passwort eingeben. Das Terminal bis zur Startbestätigung offen lassen.',flush=True)
    module,admin=transport()
    if jetson_password():remote(list(admin.options),'true',timeout=60)
    else:admin.ssh('true')
    path,sha=package()
    start_jetson(module,admin,path,sha)
    progress('Jetson gestartet · Fortschritt wird automatisch abgeholt',stage='vision')
    print('ERKENNUNG LÄUFT: Selbstprüfung und Abholung laufen nun unabhängig vom Terminal weiter.',flush=True)
    print('Offene Zuordnungen werden automatisch untersucht. Nachtjobs behalten Vorrang; Whisper wird danach wiederhergestellt.',flush=True)


if __name__=='__main__':
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    try:
        if sys.argv[1:]==['collect']:collect()
        elif sys.argv[1:]==['rig']:rig_measurement()
        elif sys.argv[1:]==['rigcheck']:rig_check_process()
        elif sys.argv[1:]==['wochenlauf']:
            with (STATE/'client.lock').open('a') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:print('Wochenlauf: ein Start läuft gerade, nichts zu tun.',flush=True);raise SystemExit(0)
                weekly_run()
        else:
            with (STATE/'client.lock').open('a') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise RuntimeError('Der Start läuft bereits in einem anderen Terminal') from None
                main()
    except Exception as exc:
        import traceback
        frames=traceback.extract_tb(exc.__traceback__)
        where=f'{Path(frames[-1].filename).name}:{frames[-1].lineno}' if frames else '?'
        atomic(STATE/'fehler.json',{'fehler':str(exc),'art':type(exc).__name__,'ort':where,'traceback':traceback.format_exc(),
                                    'release':RELEASE,'zeit':time.time()})
        progress('Start angehalten: '+str(exc)+' ('+type(exc).__name__+' in '+where+'). Kurzdiagnose auf der Webseite enthält die Einzelheiten.',state='error')
        print('START ANGEHALTEN: '+str(exc)+' ('+type(exc).__name__+' in '+where+')',flush=True)
        try:
            from autonomy.pipeline import bundle
            print('KURZDIAGNOSE: '+str(bundle(STATE,WORK,code_root=ROOT)),flush=True)
        except Exception:pass
        raise SystemExit(2)
