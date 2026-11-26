"""Reuse measured OCR observations from the preceding local pilot, read only.

No old offer boxes, classifications, prices or page templates are used.
Only original-image identity, model identity and OCR text observations transfer.
"""
import hashlib
import json
import math
from pathlib import Path

PREVIOUS='249bca7ee842710b'


def previous_root(home=None):
    return (Path.home() if home is None else Path(home))/'angebotsfinder-preisanker-044'/PREVIOUS


def compatible_runtime(identity,home=None):
    candidate=previous_root(home)/'zustand/python-pakete'
    ready=candidate/'READY'
    if ready.is_file() and ready.read_text()==identity:return candidate
    return None


def previous_observations(source,image_size,model_hashes,home=None):
    reportfile=previous_root(home)/'zustand/ergebnis/bericht.json'
    try:
        if not reportfile.is_file() or reportfile.stat().st_size>32*1024*1024:return None
        raw=reportfile.read_bytes();report=json.loads(raw)
        if report.get('version')!='0.4.4' or report.get('model_sha256')!=model_hashes:return None
        for page in report.get('pages',[]):
            if page.get('sha256')!=source['sha256']:continue
            if (page.get('width'),page.get('height'))!=tuple(image_size):continue
            lines=[]
            for line in page.get('lines',[]):
                for item in line.get('alternatives',[]):
                    box=item['box'];score=float(item['score']);view=int(item['view']);text=item['text']
                    if not (isinstance(text,str) and 0<len(text)<=4096 and len(box)==4 and
                            all(isinstance(v,(int,float)) and math.isfinite(v) for v in box) and
                            box[0]<box[2] and box[1]<box[3] and 0<=score<=1 and 0<=view<7):
                        return None
                    if box[0]<-5 or box[1]<-5 or box[2]>image_size[0]+5 or box[3]>image_size[1]+5:return None
                    lines.append({'box':box,'text':text,'score':score,'view':view})
                    if len(lines)>10000:return None
            if not lines:return None
            return lines,{'mode':'reused_local_ocr_observations','source_version':'0.4.4',
                          'source_report_sha256':hashlib.sha256(raw).hexdigest(),
                          'original_sha256':source['sha256'],'observations':len(lines)}
    except (OSError,ValueError,TypeError,KeyError):return None
    return None
