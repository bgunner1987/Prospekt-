# Operational GPU handoff derived from the previous flyer pilot, MIT.
import contextlib,fcntl,importlib,json,os,re,socket,subprocess,sys,tempfile,threading,time
from pathlib import Path
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError
from common import atomic,read,MODELS
VAR=Path('/var/lib/angebotsfinder-mehrseiten-060')
STATE=VAR/'report.json'
UNIT='angebotsfinder-mehrseiten-060.service'
TIMER='angebotsfinder-mehrseiten-060-recover.timer'
WHISPER=Path('/opt/jetson-whisper')
VISION_DROP=Path('/run/systemd/system/ollama.service.d/zz-angebotsfinder-mehrseiten-060.conf')
VISION_CONFIG='[Service]\nEnvironment="OLLAMA_FLASH_ATTENTION=0"\nEnvironment="LLAMA_ARG_IMAGE_MAX_TOKENS=768"\nEnvironment="LLAMA_ARG_CACHE_RAM=0"\nEnvironment="GGML_CUDA_DISABLE_GRAPHS=1"\nEnvironment="LLAMA_ARG_MMPROJ_OFFLOAD=0"\nEnvironment="LLAMA_ARG_CTX_CHECKPOINTS=0"\nMemoryHigh=6G\nMemoryMax=6G\n'
CPU_VISION_CONFIG=VISION_CONFIG
VISION_MEMORY_BYTES=6*1024**3
IMAGE_MAX_PIXELS=896*896
START_SECONDS=1800
MAX_PAGES=400
MAX_TILES=256
CGROUP=Path('/sys/fs/cgroup/system.slice/ollama.service')
PROC=Path('/proc')
OPENER=build_opener(ProxyHandler({}))
TEST_ENV=('GGML_CUDA_DISABLE_GRAPHS','LLAMA_ARG_IMAGE_MAX_TOKENS','LLAMA_ARG_CACHE_RAM','OLLAMA_FLASH_ATTENTION','LLAMA_ARG_MMPROJ_OFFLOAD','LLAMA_ARG_CTX_CHECKPOINTS')
MODEL=MODELS[0]['name']
class EngineRepeatError(RuntimeError):pass
class SchedulePause(RuntimeError):pass
CAN_CONTINUE=None

def save(state,phase=None):
 if phase:state['phase']=phase
 state['updated']=time.time()
 atomic(STATE,state)

def event(state,message):
 state.setdefault('events',[]).append({'time':now(),'message':message})
 save(state)

def owned_models(rows):
 return all(row.get('name',row.get('model')) in {m['name'] for m in MODELS} for row in rows)

def now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def command(*args, check=True, timeout=180):
    result = subprocess.run(list(args), capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError('Dienstaktion fehlgeschlagen ' + ' '.join(args[:3]) + ' ' + result.stderr[-400:])
    return result

def service(action, unit, check=True):
    return command('/usr/bin/systemctl', action, unit, check=check)

def active(unit):
    return command('/usr/bin/systemctl', 'is-active', '--quiet', unit, check=False).returncode == 0

def service_memory_limits():
    text = command('/usr/bin/systemctl', 'show', 'ollama.service', '-p',
                   'MemoryHigh,MemoryMax,MemorySwapMax').stdout
    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition('=')
        if sep and key in ('MemoryHigh', 'MemoryMax', 'MemorySwapMax'):
            values[key] = int(value) if value.isdigit() else value
    if set(values) != {'MemoryHigh', 'MemoryMax', 'MemorySwapMax'}:
        raise RuntimeError('Die Speichergrenzen des Ollama-Dienstes konnten nicht vollständig gelesen werden.')
    return values

def api(path, body=None, timeout=8):
    req = Request('http://127.0.0.1:11434' + path,
                  data=None if body is None else json.dumps(body).encode(),
                  headers={'Content-Type': 'application/json'})
    try:
        with OPENER.open(req, timeout=timeout) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
    except HTTPError as exc:
        try:
            detail = json.loads(exc.read(4096)).get('error', str(exc))
        except (ValueError, OSError):
            detail = str(exc)
        error = EngineRepeatError if path == '/api/chat' and 'token repeat limit reached' in str(detail) else RuntimeError
        raise error('Ollama ' + path + ' meldet ' + str(detail)[:900]) from None
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError('KI-Antwort überschreitet die Prüfgrenze.')
    result = json.loads(raw)
    if result.get('error'):
        error = EngineRepeatError if path == '/api/chat' and 'token repeat limit reached' in str(result['error']) else RuntimeError
        raise error('Ollama meldet ' + str(result['error'])[:700])
    return result

def loaded():
    value = api('/api/ps')
    if not isinstance(value.get('models'), list):
        raise ValueError('Ungültiger Modellstatus.')
    return value['models']

def modules():
    # These are the same root-owned modules used by the installed voice scheduler.
    for name in ('guard', 'control', 'schedule'):
        path = WHISPER / (name + '.py')
        if path.is_symlink() or path.stat().st_uid != 0 or path.stat().st_mode & 0o022:
            raise RuntimeError('Sprachsteuerung ist nicht sicher installiert.')
    sys.path.insert(0, str(WHISPER))
    guard = importlib.import_module('guard')
    control = importlib.import_module('control')
    schedule = importlib.import_module('schedule')
    for module in (guard, control, schedule):
        if Path(module.__file__).resolve().parent != WHISPER:
            raise RuntimeError('Falscher Pfad der gemeinsamen GPU-Steuerung.')
    if not all(hasattr(guard, key) for key in ('reserved', 'STATE', 'memory_mib')) or not all(hasattr(control, key) for key in ('controller_lock', 'reconcile', 'settings')) or not hasattr(schedule, 'voice_allowed'):
        raise RuntimeError('Die installierte Whisper-Steuerung bietet noch keine gemeinsame GPU-Übergabe.')
    from night import wrap
    schedule=wrap(schedule,control,read(Path(__file__).resolve().parent/'testplan.json',{}))
    return guard, control, schedule

@contextlib.contextmanager
def pilot_lock(wait=False):
    path = Path('/run/angebotsfinder-jetson.lock')
    if path.is_symlink():
        raise RuntimeError('Verknüpfte Auftragsperre.')
    with path.open('a') as out:
        deadline = time.monotonic() + 20
        while True:
            try:
                fcntl.flock(out, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait or time.monotonic() >= deadline:
                    raise
                # systemctl start returns before the installer closes this same
                # flock. The worker must wait for that handoff, without taking
                # any GPU locks or stopping voice during the wait.
                time.sleep(0.1)
        yield

def voice_status(guard, control):
    voice = read(guard.STATE, {})
    ready = bool(control.active() and voice.get('ready') and voice.get('cuda_verified'))
    if ready:
        try:
            with socket.create_connection(('192.168.178.210', 10300), timeout=2):
                pass
        except OSError:
            ready = False
    return {'active': control.active(), 'ready': ready,
            'cuda_verified': bool(voice.get('cuda_verified')), 'ready_at': voice.get('ready_at')}

def voice_precondition(state,guard,control,schedule):
    """Ready/CUDA-verified voice, or explicitly scheduled-off voice at night."""
    status=voice_status(guard,control)
    if status['ready']:
        state['voice_start_condition']='ready-and-cuda-verified'
        return True
    from night import scheduled_voice_off
    if scheduled_voice_off(schedule):
        state['voice_start_condition']='inactive-under-original-night-schedule'
        return False
    raise RuntimeError('Spracherkennung vor Übergabe nicht nachweislich bereit; kein Modellstart.')

def voice_diagnostics(state,guard,control,schedule):
    """Keep the reason for a failed restart, not only a readiness timeout."""
    row={'checked':now(),'status':voice_status(guard,control),'available_mib':guard.memory_mib(),
        'voice_state':{k:v for k,v in read(guard.STATE,{}).items() if k in ('ready','cuda_verified','ready_at','started_at','ended_at','restored','restore_errors','model','min_available_mib')}}
    try:row.update(enabled=control.settings()['enabled'],voice_allowed=schedule.voice_allowed())
    except Exception as exc:row['settings_error']=str(exc)[:300]
    try:
        row['service']=command('/usr/bin/systemctl','show',control.UNIT,'-p','ActiveState,SubState,Result,ExecMainStatus,NRestarts',timeout=15,check=False).stdout[-3000:]
        row['journal']=command('/usr/bin/journalctl','-u',control.UNIT,'--no-pager','-n','100','-o','short-iso',timeout=15,check=False).stdout[-24000:]
    except Exception as exc:row['log_error']=str(exc)[:300]
    state['voice_recovery_diagnostics']=row
    state['restoration']['voice_after']=row['status'];save(state)

def clear_vision_override(state, stop_allowed=True):
    r = state['restoration']
    if not r.get('vision_override_intent'):
        return
    if VISION_DROP.is_symlink():
        raise RuntimeError('Verknüpfte Bildtest-Konfiguration. Wiederherstellung wartet.')
    if VISION_DROP.exists() and VISION_DROP.read_text() not in (VISION_CONFIG, CPU_VISION_CONFIG):
        raise RuntimeError('Die Bildtest-Konfiguration wurde verändert. Wiederherstellung wartet.')
    if active('ollama.service'):
        if not stop_allowed:
            raise RuntimeError('Bildtest-Konfiguration noch aktiv; Whisper-Rückkehr wird geprüft.')
        if not owned_models(loaded()):
            raise RuntimeError('Fremdes Modell verhindert die Rücknahme der Bildtest-Konfiguration.')
        service('stop', 'ollama.service')
    VISION_DROP.unlink(missing_ok=True)
    command('/usr/bin/systemctl', 'daemon-reload')
    limits = state.setdefault('memory_limits', {})
    limits['restored'] = service_memory_limits()
    baseline = limits.get('before')
    limits['restored_verified'] = bool(baseline and limits['restored'] == baseline)
    save(state)
    if baseline and not limits['restored_verified']:
        raise RuntimeError('Die ursprünglichen Ollama-Speichergrenzen sind noch nicht bestätigt. Wiederherstellung wird erneut geprüft.')
    r['vision_override_intent'] = False
    save(state)

def enable_vision_override(state, cpu_encoder=False):
    r = state['restoration']
    if not r.get('gpu_owned') or not r.get('voice_stop_intent'):
        raise RuntimeError('CUDA-Test benötigt die gemeinsame GPU-Reservierung.')
    if VISION_DROP.is_symlink() or VISION_DROP.exists():
        raise RuntimeError('Eine Bildtest-Konfiguration existiert bereits.')
    if VISION_DROP.parent.is_symlink():
        raise RuntimeError('Verknüpfter Systemordner.')
    # Read the real effective configuration before recording intent or stopping anything.
    # Removing our single runtime drop-in restores this configuration after the test.
    baseline = service_memory_limits()
    state['memory_limits'] = {'before': baseline, 'requested': {
        'MemoryHigh': VISION_MEMORY_BYTES, 'MemoryMax': VISION_MEMORY_BYTES,
        'MemorySwapMax': baseline['MemorySwapMax']}}
    VISION_DROP.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    r['vision_override_intent'] = True
    save(state, 'Begrenzten CUDA-Starttest vorbereiten')
    service('stop', 'ollama.service')
    fd, temporary = tempfile.mkstemp(prefix='.af-bildtest-', dir=VISION_DROP.parent)
    try:
        with os.fdopen(fd, 'w') as out:
            os.fchmod(out.fileno(), 0o644)
            out.write(CPU_VISION_CONFIG if cpu_encoder else VISION_CONFIG)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, VISION_DROP)
    finally:
        Path(temporary).unlink(missing_ok=True)
    command('/usr/bin/systemctl', 'daemon-reload')
    limits = state['memory_limits']
    limits['active'] = service_memory_limits()
    limits['active_verified'] = limits['active'] == limits['requested']
    save(state)
    if not limits['active_verified']:
        raise RuntimeError('Die temporären 6-GiB-Dienstgrenzen wurden nicht übernommen. Kein Modellstart.')
    service('reset-failed', 'ollama.service')
    service('start', 'ollama.service')
    deadline = time.monotonic() + 40
    while True:
        try:
            api('/api/version')
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)
    state['compatibility_profile'] = {'flash_attention': 'explicitly-disabled', 'max_pages': MAX_PAGES, 'image_max_tokens_requested': 768,
                                      'max_image_edge': 896, 'encoder_max_pixels': IMAGE_MAX_PIXELS,
                                      'encoder_resampling_possible': True, 'max_output_tokens': 1536, 'max_tiles': MAX_TILES,
                                      'cuda_graphs': 'disabled-for-test', 'model_start_seconds': START_SECONDS,
                                      'temporary_memory_high_bytes': VISION_MEMORY_BYTES,
                                      'temporary_memory_max_bytes': VISION_MEMORY_BYTES}
    state['compatibility_profile']['vision_encoder_requested'] = 'cpu' if cpu_encoder else 'gpu'
    if MODEL=='gemma3:4b':
        state['compatibility_profile'].update(image_max_tokens=None,encoder_max_pixels=896*896,
            encoder_resampling_possible=False,encoder_resolution_kind='fixed-896-model-metadata',max_output_tokens=1024)
    event(state, 'Dienstgrenzen für diesen Bildtest auf 6 GiB gesetzt und geprüft. Nach dem Test werden die ursprünglichen Grenzen wiederhergestellt.')

def unload_or_stop(state):
    """Only touch the model/server after exclusive ownership was durably recorded."""
    restoration = state['restoration']
    if not restoration.get('gpu_owned'):
        return
    try:
        rows = loaded()
    except (OSError, ValueError, RuntimeError):
        # We still hold both production locks and recorded exclusive ownership
        # before the first model request. Cancel an unresponsive owned runner.
        if active('ollama.service'):
            service('stop', 'ollama.service')
        restoration.update(gpu_owned=False, request_inflight=False)
        save(state)
        return
    if not owned_models(rows):
        raise RuntimeError('Ein fremdes Modell ist geladen. Wiederherstellung wartet auf dessen Ende.')
    if restoration.get('request_inflight'):
        # /api/ps may still be empty while a timed-out vision model is loading.
        # Stop the owned server before releasing the shared production locks.
        service('stop', 'ollama.service')
        restoration.update(gpu_owned=False, request_inflight=False)
        save(state)
        return
    try:
        for row in rows:
            api('/api/generate', {'model': row.get('name',row.get('model')), 'keep_alive': 0, 'stream': False}, timeout=35)
        deadline = time.monotonic() + 20
        while loaded() and time.monotonic() < deadline:
            time.sleep(1)
        if loaded():
            raise RuntimeError('Modell wurde noch nicht entladen.')
    except Exception:
        # With our two production locks and no foreign model, stopping our
        # inference server also cancels a stuck HTTP inference thread.
        if active('ollama.service'):
            try:
                if not owned_models(loaded()):
                    raise RuntimeError('Fremdes Modell verhindert Server-Neustart.')
            except OSError:
                pass
            service('stop', 'ollama.service')
    restoration['gpu_owned'] = False
    save(state)

def restore(state, guard, control, schedule, locks=None):
    from night import original_schedule
    schedule=original_schedule(schedule)
    r = state['restoration']
    if not r.get('needed'):
        return True
    save(state, 'Spracherkennung wiederherstellen')
    with control.controller_lock():
        # Download cleanup does not acquire production GPU locks held by voice.
        if not r.get('voice_stop_intent'):
            if r.get('pull_started_ollama') and ((control.active() and schedule.voice_allowed()) or not r.get('voice_was_active')):
                if not active('ollama.service'):
                    r['pull_started_ollama'] = False
                else:
                    try:
                        empty = not loaded()
                    except OSError:
                        # This daemon was started solely for a non-GPU pull.
                        # The still-running voice process owns both GPU locks.
                        empty = voice_status(guard, control)['ready']
                    if empty:
                        service('stop', 'ollama.service')
                        r['pull_started_ollama'] = False
                save(state)
        else:
            # A crash may have been followed by a successful scheduler restart.
            after = voice_status(guard, control)
            if after['ready']:
                clear_vision_override(state, stop_allowed=False)
                r.update(needed=False, gpu_owned=False, voice_after=after, outcome='voice-ready')
                save(state)
                return True
            owned = locks is not None and getattr(locks, 'gpu_reserved', False)
            with contextlib.ExitStack() as temporary:
                if not owned:
                    temporary.enter_context(guard.reserved())
                unload_or_stop(state)
                clear_vision_override(state)
                for unit in r.get('production_active', []):
                    service('reset-failed', unit, check=False)
                    service('start', unit)
                if locks is not None:
                    locks.close()
                # reconcile() tests these same flocks. Release before calling it.
                temporary.close()
        after = voice_status(guard, control)
        if after['ready']:
            r.update(needed=False, voice_after=after,
                     outcome='voice-ready' if r.get('voice_stop_intent') else 'voice-kept-ready')
            save(state)
            return True
        if r.get('voice_was_active') and control.settings()['enabled'] and schedule.voice_allowed():
            service('reset-failed', control.UNIT, check=False)
            control.reconcile()
        elif not schedule.voice_allowed():
            r.update(needed=False, outcome='night-schedule', voice_after=after)
            save(state)
            return True
        else:
            r.update(needed=False, outcome='voice-was-inactive', voice_after=after)
            save(state)
            return True
    # Check the actual warmed model, CUDA verification and the LAN-bound port.
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        after = voice_status(guard, control)
        if after['ready']:
            r.update(needed=False, outcome='voice-ready', voice_after=after, finished=now())
            save(state)
            return True
        if not schedule.voice_allowed():
            r.update(needed=False, outcome='night-schedule', voice_after=after)
            save(state)
            return True
        time.sleep(2)
    voice_diagnostics(state,guard,control,schedule)
    raise RuntimeError('Whisper ist nach dem Modelllauf noch nicht nachweislich bereit. Sprachstatus und Dienstprotokoll sind im Bericht gespeichert.')

def production_ready(guard):
    if hasattr(guard, 'wait_for_production_apis'):
        return guard.wait_for_production_apis(timeout=75)
    deadline = time.monotonic() + 75
    while time.monotonic() < deadline:
        try:
            models = loaded()
            with OPENER.open(Request('http://127.0.0.1:11435/health'), timeout=3) as response:
                health = json.loads(response.read(65536))
            if health.get('paused') is False:
                return {'ollama': {'models': models}, 'guard': health}
        except (OSError, ValueError, RuntimeError):
            pass
        time.sleep(1)
    raise RuntimeError('Die produktiven KI-APIs wurden nach dem Sprachstopp nicht bereit.')

def acquire_gpu(state, guard, control, schedule, stack):
    r = state['restoration']
    with control.controller_lock():
        if not schedule.voice_allowed() or not control.settings()['enabled']:
            raise SchedulePause(getattr(schedule,'pause_reason',None) or 'Reservierter Betrieb hat Vorrang. Kein Prospektstart.')
        was_active=voice_precondition(state,guard,control,schedule)
        # Write intent first so ExecStopPost can also recover an interrupted stop.
        r.update(voice_stop_intent=True, needed=True, voice_was_active=was_active,
                 production_active=list(guard.SERVICES))
        save(state, 'Whisper pausieren und GPU reservieren')
        if was_active:service('stop', control.UNIT)
        stack.enter_context(guard.reserved())
        stack.gpu_reserved = True
        production_ready(guard)
        if loaded():
            raise RuntimeError('Die GPU ist noch durch einen anderen Modelllauf belegt.')
        if guard.memory_mib() < 5200:
            raise RuntimeError('Für den Bildtest sind noch keine 5,2 GiB Arbeitsspeicher frei.')
        if not all(active(unit) for unit in guard.SERVICES):
            raise RuntimeError('Die produktiven KI-Dienste wurden nach dem Sprachstopp nicht bereit.')
        # The production guard intentionally rejects foreign model names. Keep
        # its gateway stopped while our own native API request holds both locks.
        service('stop', 'paperless-guard.service')
        state['ollama_service_limits'] = command('/usr/bin/systemctl', 'show', 'ollama.service', '-p', 'MemoryHigh,MemoryMax,MemorySwapMax,ControlGroup').stdout.strip()
        r['gpu_owned'] = True
        r['paused_at'] = now()
        save(state, 'Prospektseiten auf dem Jetson erkennen')
        event(state, 'GPU reserviert. Whisper pausiert für den begrenzten Bildtest.')

def runtime_sample(state, phase, elapsed):
    """Read only the owned service cgroup; never collect arbitrary environment values."""
    def small(path, limit=4096):
        try:
            with path.open() as source:
                return source.read(limit).strip()
        except (OSError, ValueError):
            return ''
    sample = {'time': now(), 'phase': phase, 'seconds': round(elapsed, 1)}
    for name in ('memory.current', 'memory.peak', 'memory.high', 'memory.max', 'memory.swap.max'):
        value = small(CGROUP / name)
        if value:
            sample[name] = int(value) if value.isdigit() else value
    for name in ('memory.events', 'cpu.stat'):
        rows = [line.split() for line in small(CGROUP / name).splitlines()]
        sample[name] = {p[0]: int(p[1]) for p in rows if len(p) == 2 and p[1].isdigit()}
    sample['memory.pressure'] = small(CGROUP / 'memory.pressure', 1024)
    processes = []
    for pid in small(CGROUP / 'cgroup.procs').split()[:16]:
        if not pid.isdigit():
            continue
        root = PROC / pid
        name = small(root / 'comm', 64)
        if name not in ('ollama', 'llama-server'):
            continue
        process = {'pid': int(pid), 'name': name, 'wchan': small(root / 'wchan', 128)}
        for line in small(root / 'status').splitlines():
            key, sep, value = line.partition(':')
            if sep and key in ('State', 'VmRSS', 'VmSwap', 'Threads'):
                process[key] = value.strip()
        # Allowlist before saving. Other server environment variables can contain secrets.
        env = {}
        try:
            with (root / 'environ').open('rb') as source:
                for item in source.read(1024 * 1024).split(b'\0'):
                    key, sep, value = item.partition(b'=')
                    if sep and key.decode(errors='replace') in TEST_ENV:
                        env[key.decode()] = value.decode(errors='replace')[:64]
        except OSError:
            pass
        process['test_environment'] = env
        if name == 'llama-server' and env.get('GGML_CUDA_DISABLE_GRAPHS') == '1':
            state['cuda_graphs_env_observed'] = True
        processes.append(process)
    sample['processes'] = processes
    diagnostics = state.setdefault('runtime_diagnostics', {'samples': []})
    samples = diagnostics['samples']
    samples.append(sample)
    if len(samples) > 150:
        del samples[1]
    events = sample.get('memory.events', {})
    if events:
        baseline = diagnostics.setdefault('memory_events_baseline', dict(events))
        diagnostics['memory_events_delta'] = {k: max(0, v - baseline.get(k, v)) for k, v in events.items()}
    current = sample.get('memory.current')
    if isinstance(current, int):
        diagnostics['max_memory_current_bytes'] = max(diagnostics.get('max_memory_current_bytes', 0), current)
    return sample

def monitored_request(state, guard, key, phase, path, payload, seconds):
    result, errors = [], []
    def request():
        try:
            result.append(api(path, payload, timeout=seconds))
        except Exception as exc:
            errors.append(exc)
    started = time.monotonic()
    thread = threading.Thread(target=request, daemon=True)
    state['restoration']['request_inflight'] = True
    attempt = state.setdefault(key, {})
    attempt.update(started=now(), phase=phase, timeout_seconds=seconds)
    save(state)
    minimum = guard.memory_mib()
    proof = None
    sampled = -10
    try:
        # Capture a pre-allocation baseline, including service OOM/throttle counters.
        runtime_sample(state, phase, 0)
        thread.start()
        while thread.is_alive():
            elapsed = time.monotonic() - started
            if CAN_CONTINUE is not None and not CAN_CONTINUE():
                raise SchedulePause('Nachtbetrieb hat Vorrang; laufende Bildanfrage wird vor Freigabe der GPU beendet.')
            minimum = min(minimum, guard.memory_mib())
            state['min_available_mib'] = min(state.get('min_available_mib', minimum), minimum)
            attempt['seconds'] = round(elapsed, 1)
            if elapsed - sampled >= 5:
                runtime_sample(state, phase, elapsed)
                sampled = elapsed
                save(state)
            if minimum < 512:
                raise RuntimeError('Speicherreserve unter 512 MiB. Bildlauf wird beendet und Whisper wieder gestartet.')
            if elapsed > seconds:
                raise TimeoutError(phase + ' nach ' + str(seconds) + ' Sekunden noch nicht fertig.')
            try:
                rows = loaded()
                if not owned_models(rows):
                    raise RuntimeError('Unerwartetes anderes Modell während der Reservierung.')
                if rows and elapsed > 30 and not any(row.get('size_vram', 0) > 0 for row in rows):
                    raise RuntimeError('Das Bildmodell läuft ohne nachgewiesene GPU-Belegung. Test wird abgebrochen.')
                for row in rows:
                    if row.get('size_vram', 0) > 0:
                        proof = {k: row.get(k) for k in ('name', 'digest', 'size', 'size_vram', 'context_length')}
                        if attempt.get('gpu') != proof:
                            attempt['gpu'] = proof
                            save(state)
            except OSError:
                pass
            thread.join(timeout=1)
        if errors:
            # A repeat-limit HTTP reply is finished; timeouts/network failures
            # may still have an outstanding native request and remain fatal.
            if isinstance(errors[0], EngineRepeatError):
                state['restoration']['request_inflight'] = False
            if isinstance(errors[0], TimeoutError):
                raise TimeoutError(phase + ' erreicht das Zeitlimit von ' + str(seconds) + ' Sekunden.') from None
            raise errors[0]
        state['restoration']['request_inflight'] = False
        if not proof:
            rows = loaded()
            if not owned_models(rows):
                raise RuntimeError('Unerwartetes anderes Modell während der Reservierung.')
            for row in rows:
                if row.get('name', row.get('model')) == MODEL and row.get('size_vram', 0) > 0:
                    proof = {k: row.get(k) for k in ('name', 'digest', 'size', 'size_vram', 'context_length')}
        if not proof:
            raise RuntimeError('Keine GPU-Belegung nachgewiesen. CPU-Betrieb wird nicht als Jetson-Erfolg gewertet.')
        attempt.update(outcome='completed', gpu=proof)
        return result[0], minimum, proof
    except Exception as exc:
        attempt.update(outcome='error', error=str(exc)[:900])
        raise
    finally:
        attempt['seconds'] = round(time.monotonic() - started, 2)
        # Take this before the caller stops the service and destroys its cgroup.
        runtime_sample(state, phase, attempt['seconds'])
        save(state)
