"""Read-only snapshot export, called as the regular SSH user."""
import hashlib,json,re,sys,zipfile
from pathlib import Path
VAR=Path('/var/lib/angebotsfinder-mehrseiten-059')
def main(target):
    data={'status.json':(VAR/'report.json').read_bytes()}
    for p in (VAR/'results').iterdir():
        if p.is_file() and not p.is_symlink() and (p.name=='bericht.json' or re.fullmatch(r's\d+-v-[a-f0-9]{20}-r[01]\.jpg|control\.(?:json|jpg)',p.name)):
            data[p.name]=p.read_bytes()
    if sum(map(len,data.values()))>128*1024**2:raise ValueError('Ergebnisumfang überschritten.')
    data['Pruefsummen.json']=json.dumps({n:hashlib.sha256(b).hexdigest() for n,b in data.items()},sort_keys=True).encode()
    target=Path(target);temp=target.with_suffix('.part')
    with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        for n,b in data.items():z.writestr(n,b)
    with zipfile.ZipFile(temp) as z:
        if z.testzip():raise ValueError('Unvollständiges Archiv.')
    temp.replace(target)
if __name__=='__main__':main(sys.argv[1])
