"""Live status combines saved progress with real process and connection state."""
import os
import time
from pathlib import Path
from .common import VERSION,atomic,read


def process_identity(pid):
    try:
        # The comm field may contain spaces and parentheses.
        parts=Path(f'/proc/{int(pid)}/stat').read_text().rsplit(')',1)[1].split()
        if parts[0]=='Z':return None
        return parts[19]
    except (OSError,ValueError,IndexError):return None


def register(state,role,pid=None):
    pid=os.getpid() if pid is None else pid
    start=process_identity(pid)
    atomic(Path(state)/('process-'+role+'.json'),{'pid':pid,'start':start,'registered':time.time()})


def snapshot(state,now=None):
    result=_snapshot(state,now)
    rig=read(Path(state)/'rig'/'status.json',{})
    if rig.get('text'):
        result['rig']=rig
        result['text']=(result.get('text') or '')+' · Rig-Messung: '+rig['text']
    return result


def _snapshot(state,now=None):
    now=time.time() if now is None else now
    state=Path(state);saved=read(state/'status.json',{})
    result=dict(saved,version=VERSION,checked=now)
    roles={}
    for role in ('client','cpu','collect','finish'):
        p=read(state/('process-'+role+'.json'),{})
        roles[role]=bool(p.get('start') and process_identity(p.get('pid'))==p['start'])
    result['processes']=roles
    result['last_progress_age_seconds']=max(0,round(now-saved.get('updated',now)))
    result['terminal_required']=saved.get('state') in ('starting','waiting_for_terminal','cpu_ready') or (
        (roles['client'] or roles['cpu']) and not roles['collect'] and not roles['finish'] and saved.get('stage')!='vision')
    remote=read(state/'jetson-status.json',{})
    result['remote']=dict(status=remote.get('status'),phase=remote.get('phase'),
                          progress=remote.get('progress'),request=remote.get('current_request'),
                          request_running=bool(remote.get('restoration',{}).get('request_inflight')),
                          min_available_mib=remote.get('min_available_mib'),restoration=remote.get('restoration'))
    result['progress']=remote.get('progress') if saved.get('stage')=='vision' else {'done':saved.get('done'),'total':saved.get('total')}
    connection=read(state/'connection-status.json',{})
    result['connection']=connection
    complete=read(state/'complete.json',{})
    if complete.get('version')==VERSION:
        result.update(state=complete['outcome'],terminal_required=False,active=False,
                      text=saved.get('text') or 'Erkennung beendet; Ergebnis verfügbar.')
        return result
    if saved.get('state')=='error':
        result.update(active=False,terminal_required=False);return result
    active=any(roles.values());result['active']=active
    if not active:
        result.update(state='interrupted',terminal_required=True,
                      text='Verarbeitung läuft derzeit nicht. Den Startblock erneut ausführen; gespeicherte Arbeit wird fortgesetzt.')
    elif saved.get('stage')=='vision' and connection.get('connected') is False:
        result.update(state='connection_wait',terminal_required=False,text='Jetson-Verbindung unterbrochen. Abholung versucht es automatisch erneut.')
    elif saved.get('stage')=='vision' and remote.get('status') in ('queued','paused','restoration_pending','interrupted'):
        result.update(state='waiting',terminal_required=False,text=remote.get('pause_reason') or remote.get('phase') or 'Jetson wartet auf das freie Zeitfenster.')
    return result
