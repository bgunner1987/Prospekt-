"""Read-only snapshot export, called as the regular SSH user."""
import hashlib,json,re,sys,zipfile
from pathlib import Path
VAR=Path('/var/lib/angebotsfinder-mehrseiten-060')
CROP_BUDGET=48*1024**2  # Ausschnittbilder nur zur Diagnose; Bericht und Status immer vollständig.
def main(target,crop_budget=CROP_BUDGET):
    data={'status.json':(VAR/'report.json').read_bytes()}
    crops=[]
    for p in (VAR/'results').iterdir():
        if not p.is_file() or p.is_symlink():continue
        if p.name=='bericht.json' or re.fullmatch(r'control\.(?:json|jpg)',p.name):data[p.name]=p.read_bytes()
        elif re.fullmatch(r's\d+-v-[a-f0-9]{20}-r[01]\.jpg',p.name):crops.append(p)
    # Neueste Ausschnitte zuerst, bis zum festen Budget: begrenzt den RAM-Bedarf auf dem
    # Jetson auch bei Wochenläufen mit vielen Seiten.
    used=0
    for p in sorted(crops,key=lambda p:(-p.stat().st_mtime,p.name)):
        size=p.stat().st_size
        if used+size>crop_budget:continue
        data[p.name]=p.read_bytes();used+=size
    if sum(map(len,data.values()))>128*1024**2:raise ValueError('Ergebnisumfang überschritten.')
    data['Pruefsummen.json']=json.dumps({n:hashlib.sha256(b).hexdigest() for n,b in data.items()},sort_keys=True).encode()
    target=Path(target);temp=target.with_suffix('.part')
    with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        for n,b in data.items():z.writestr(n,b)
    with zipfile.ZipFile(temp) as z:
        if z.testzip():raise ValueError('Unvollständiges Archiv.')
    temp.replace(target)
if __name__=='__main__':main(sys.argv[1])
