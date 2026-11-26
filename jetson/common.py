"""Shared contracts, with no model outputs or retailer-specific rules."""
import hashlib,json,math,os,tempfile
from pathlib import Path
VERSION='0.4.6'
MODELS=[
 {'name':'qwen3.5:4b-q4_K_M','architecture':'qwen35','digest_prefix':'d8b0f5e9760c','max_download_bytes':3600000000},
 {'name':'gemma4:e2b-it-qat','architecture':'gemma4','digest_prefix':'07ea59a47401','max_download_bytes':4700000000},
]

def digest(raw):return hashlib.sha256(raw).hexdigest()
def atomic_bytes(path,raw):
 path=Path(path);tmp=path.with_suffix(path.suffix+'.tmp')
 if path.is_symlink() or tmp.is_symlink():raise ValueError('Verknüpfte Bilddatei.')
 tmp.write_bytes(raw);tmp.replace(path)
def read(path,fallback=None):
 try:return json.loads(Path(path).read_text())
 except (OSError,ValueError):return fallback

def atomic(path,data):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
 fd,name=tempfile.mkstemp(dir=path.parent,prefix='.'+path.name)
 try:
  with os.fdopen(fd,'w') as f:
   os.fchmod(f.fileno(),0o644);json.dump(data,f,ensure_ascii=False,allow_nan=False);f.flush();os.fsync(f.fileno())
  os.replace(name,path)
 finally:Path(name).unlink(missing_ok=True)

def box(value):
 if not isinstance(value,list) or len(value)!=4 or not all(type(x) in (int,float) and math.isfinite(x) for x in value):raise ValueError('Ungültiger Bildrahmen.')
 if not (value[0]<value[2] and value[1]<value[3]):raise ValueError('Leerer Bildrahmen.')
 return [float(x) for x in value]
def overlaps(a,b):return max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])
def contains(a,b):return a[0]<=b[0] and a[1]<=b[1] and a[2]>=b[2] and a[3]>=b[3]
def union(boxes):return [min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]
def iou(a,b):
 inter=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
 return inter/max(1,(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-inter)
def decode_reply(text):
 if not isinstance(text,str) or len(text)>100000:raise ValueError('Antwort fehlt oder ist zu groß.')
 clean=text.strip()
 if clean.startswith('```'):clean=clean.split('\n',1)[-1].rsplit('```',1)[0].strip()
 result=json.loads(clean,parse_constant=lambda x:(_ for _ in ()).throw(ValueError('Keine endlichen Zahlen.')))
 if not isinstance(result,dict):raise ValueError('JSON-Objekt erwartet.')
 return result

def text(value,limit=300):
 if not isinstance(value,str) or len(value)>limit:raise ValueError('Ungültiger Beobachtungstext.')
 return value
