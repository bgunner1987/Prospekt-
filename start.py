"""Private LAN preview plus reusable start; package uploader calls this entry."""
import json,os,subprocess,sys,time
from pathlib import Path
from urllib.request import urlopen,build_opener,ProxyHandler
sys.path.insert(0,str(Path(__file__).resolve().parent))
from util import ROOT,STATE,read,verify_inputs
BIND=os.environ.get('AF059_BIND','192.168.178.120')
def preview():
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    def alive():
        try:
            cfg=read(STATE/'preview-059.json',{})
            from urllib.parse import urlsplit
            u=urlsplit(cfg['url'])
            if u.scheme!='http' or u.hostname!=BIND or not u.port:return
            with build_opener(ProxyHandler({})).open(cfg['url']+'health',timeout=1) as response:value=json.load(response)
            if value.get('version')=='0.5.9':return cfg['url']
        except (ValueError,OSError,KeyError):return
    url=alive()
    if url:return url
    with (STATE/'server.log').open('ab',buffering=0) as log:
        subprocess.Popen([sys.executable,'-I','-B','-u',str(ROOT/'core/server.py'),str(STATE),BIND],stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True,close_fds=True)
    for _ in range(100):
        time.sleep(.1);url=alive()
        if url:return url
    raise RuntimeError('Vorschau startet nicht. Protokoll: '+str(STATE/'server.log'))
if __name__=='__main__':
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True);verify_inputs()
    # Child remains interactive for the established SSH/sudo prompts.
    raise SystemExit(subprocess.call([sys.executable,'-I','-B','-u',str(ROOT/'client.py')]))
