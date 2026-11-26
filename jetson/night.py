"""Per-experiment night permission without editing the installed voice schedule.

The original scheduler remains authoritative when restoring Whisper. The proxy
only permits an explicitly authorised flyer run outside protected Paperless
windows and active jobs. Existing production GPU flocks remain mandatory.
"""
import re
import subprocess
import time
from datetime import datetime
from zoneinfo import ZoneInfo

BERLIN=ZoneInfo('Europe/Berlin')
RESERVED=(115,255)  # 01:55 inclusive to 04:15 exclusive.


def minute(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{1,2}:\d{2}',value):raise ValueError('Ungültiges Paperless-Zeitfenster')
    hour,mins=map(int,value.split(':'))
    if hour>23 or mins>59:raise ValueError('Ungültiges Paperless-Zeitfenster')
    return hour*60+mins


def windows_from(value):
    if value is None:return []
    if not isinstance(value,(list,tuple)):raise ValueError('Paperless-Zeitfenster müssen eine Liste sein')
    out=[]
    for item in value:
        if isinstance(item,dict):start,end=item['start'],item['end']
        elif isinstance(item,(list,tuple)) and len(item)==2:start,end=item
        else:raise ValueError('Ungültiges Paperless-Zeitfenster')
        pair=(minute(start),minute(end))
        if pair[0]==pair[1]:raise ValueError('Leeres Paperless-Zeitfenster')
        out.append(pair)
    return out


def is_reserved(value,start,end):
    return start<=value<end if start<end else value>=start or value<end


def running_paperless_jobs():
    """Read job units; never stop them. Always-on API gateways are excluded."""
    p=subprocess.run(['/usr/bin/systemctl','list-units','--type=service',
                      '--state=active,activating,deactivating','--no-legend','--plain','--no-pager'],
                     capture_output=True,text=True,timeout=8)
    if p.returncode:raise RuntimeError('Paperless-Dienststatus ist derzeit nicht lesbar')
    jobs=[]
    for row in p.stdout.splitlines():
        fields=row.split()
        if not fields:continue
        unit=fields[0]
        if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',unit):continue
        if 'paperless' not in unit.casefold():continue
        if any(word in unit.casefold() for word in ('import','classif','klassif','batch','night','nacht','-job','-task')):jobs.append(unit)
    return jobs


class NightSchedule:
    def __init__(self,original,control,execution,now=None,jobs=None):
        self.original=original;self.control=control;self.execution=execution
        self._now=now or (lambda:datetime.now(BERLIN));self._jobs=jobs or running_paperless_jobs
        self._job_check=-100.;self._job_rows=[];self._job_error=None
        self.pause_reason=None
        self.windows=[RESERVED]+windows_from(execution.get('paperless_windows'))
        for attr in ('PAPERLESS_WINDOWS','PAPERLESS_RESERVATIONS'):
            value=getattr(original,attr,None)
            if value is not None:self.windows+=windows_from(value)
        settings=control.settings()
        config=settings.get('paperless',{}) if isinstance(settings,dict) else {}
        if isinstance(config,dict):self.windows+=windows_from(config.get('windows'))
        # Only explicitly named Paperless times, never the broad voice-off
        # window. Each known additional start receives a conservative reserve.
        for attr in ('PAPERLESS_IMPORT_TIME','PAPERLESS_CLASSIFY_TIME','IMPORT_START_TIME','CLASSIFY_START_TIME'):
            value=getattr(original,attr,None)
            if value is not None:
                point=minute(value);self.windows.append(((point-5)%1440,(point+75)%1440))
        if isinstance(config,dict):
            for key in ('import_time','classify_time'):
                if config.get(key):
                    point=minute(config[key]);self.windows.append(((point-5)%1440,(point+75)%1440))
        self.windows=sorted(set(self.windows))

    def __getattr__(self,name):return getattr(self.original,name)

    def voice_allowed(self):
        if not self.control.settings().get('enabled',False):
            self.pause_reason='Gemeinsame KI-Steuerung wurde deaktiviert';return False
        current=self._now()
        if current.tzinfo is None:current=current.replace(tzinfo=BERLIN)
        local=current.astimezone(BERLIN);value=local.hour*60+local.minute
        if any(is_reserved(value,start,end) for start,end in self.windows):
            self.pause_reason='Paperless-Zeitfenster hat Vorrang; automatische Fortsetzung nach der Reservierung';return False
        now=time.monotonic()
        if now-self._job_check>=3:
            self._job_check=now
            try:self._job_rows=list(self._jobs());self._job_error=None
            except (OSError,RuntimeError,subprocess.TimeoutExpired) as exc:self._job_error=str(exc)
        if self._job_error:
            self.pause_reason='Warten auf lesbaren Paperless-Dienststatus: '+self._job_error;return False
        if self._job_rows:
            self.pause_reason='Paperless-Auftrag läuft: '+', '.join(self._job_rows);return False
        self.pause_reason=None
        return True

    def scheduled_voice_off(self):
        return not self.original.voice_allowed() and not self.control.active()


def wrap(schedule,control,plan):
    execution=plan.get('execution',{}) if isinstance(plan,dict) else {}
    if execution.get('overnight_authorized') is not True:return schedule
    if isinstance(schedule,NightSchedule):return schedule
    return NightSchedule(schedule,control,execution)


def original_schedule(schedule):
    return schedule.original if isinstance(schedule,NightSchedule) else schedule


def scheduled_voice_off(schedule):
    return isinstance(schedule,NightSchedule) and schedule.scheduled_voice_off()
