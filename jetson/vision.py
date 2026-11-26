"""Evidence extraction and association; never modifies the 0.4.5 algorithm."""
import io,json,re
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
from common import box,contains,overlaps,union,digest,decode_reply,text,iou
EDGE=896

def masks(page):
 descriptions={d['id']:d for o in page['offers'] for d in o['descriptions']}
 return [box(d['box']) for d in descriptions.values()]+[box(p['box']) for p in page['price_anchors']]

def view_plan(page):
 w,h=page['width'],page['height'];rows=[('overview',[0,0,w,h])]
 for y in (0,.29,.58):
  for x in (0,.4):rows.append(('grid',[int(x*w),int(y*h),min(w,int((x+.60)*w)),min(h,int((y+.42)*h))]))
 for o in page['offers']:rows.append(('price_context',o['context_box']))
 result=[];seen=set()
 for kind,b in rows:
  b=[max(0,round(b[0])),max(0,round(b[1])),min(w,round(b[2])),min(h,round(b[3]))]
  if b[0]>=b[2] or b[1]>=b[3]:raise ValueError('Leerer Ausschnitt.')
  if tuple(b) in seen:continue
  seen.add(tuple(b));result.append({'id':f'v{len(result)+1:03d}','kind':kind,'source_box':b})
 return result

def render(original,view,masked=False,mask_boxes=()):
 b=box(view['source_box']);im=original.crop(tuple(map(round,b))).convert('RGB')
 if masked:
  draw=ImageDraw.Draw(im)
  for m in mask_boxes:
   if overlaps(b,m):draw.rectangle((max(0,m[0]-b[0]-3),max(0,m[1]-b[1]-3),min(im.width,m[2]-b[0]+3),min(im.height,m[3]-b[1]+3)),fill='white')
 scale=min(EDGE/im.width,EDGE/im.height,1.0)
 nw=max(1,round(im.width*scale));nh=max(1,round(im.height*scale));im=im.resize((nw,nh),Image.Resampling.LANCZOS)
 left=(EDGE-nw)//2;top=(EDGE-nh)//2;canvas=Image.new('RGB',(EDGE,EDGE),'black');canvas.paste(im,(left,top))
 stream=io.BytesIO();canvas.save(stream,'JPEG',quality=94)
 return stream.getvalue(),{'source_box':b,'render_box':[left,top,left+nw,top+nh],'scale_xy':[nw/(b[2]-b[0]),nh/(b[3]-b[1])],'edge':EDGE}

def source_box(normalized,geometry):
 n=box(normalized)
 if min(n)<0 or max(n)>1000:raise ValueError('Modellrahmen außerhalb der Bildkoordinaten.')
 r=geometry['render_box'];p=[v*EDGE/1000 for v in n]
 # Allow at most 5 image pixels of rounding into the padded edge; no clamping outside that.
 if p[0]<r[0]-5 or p[1]<r[1]-5 or p[2]>r[2]+5 or p[3]>r[3]+5:raise ValueError('Modellrahmen liegt im schwarzen Rand.')
 p=[max(r[0],p[0]),max(r[1],p[1]),min(r[2],p[2]),min(r[3],p[3])];b=geometry['source_box'];sx,sy=geometry['scale_xy']
 return [round(b[0]+(p[0]-r[0])/sx,2),round(b[1]+(p[1]-r[1])/sy,2),round(b[0]+(p[2]-r[0])/sx,2),round(b[1]+(p[3]-r[1])/sy,2)]

def caption_reply(raw,view):
 reply=decode_reply(raw);rows=reply.get('products')
 if not isinstance(rows,list) or len(rows)>12:raise ValueError('Ungültige Produktliste.')
 products=[];seen=set()
 for p in rows:
  if not isinstance(p,dict) or not re.fullmatch(r'o[1-9][0-9]?',p.get('id','')) or p['id'] in seen:raise ValueError('Ungültige oder doppelte Produktkennung.')
  seen.add(p['id'])
  if type(p.get('cut_off'))is not bool:raise ValueError('Anschnittangabe fehlt.')
  products.append({'id':view['id']+':'+p['id'],'source_box':source_box(p.get('bbox'),view['geometry']),
   **{k:text(p.get(k)) for k in ('appearance','category','label_text','uncertainty')},'cut_off':p['cut_off'],'view_id':view['id']})
 return {'products':products,'unresolved':text(reply.get('unresolved',''),1000)}

def subset(page,view,caption_results):
 b=view['source_box'];products=[]
 for c in caption_results:
  for p in c.get('products',[]):
   if overlaps(b,p['source_box']):products.append(p)
 # Keep same-view observations first. Retain duplicates as evidence IDs, not product counts.
 products.sort(key=lambda p:(p['view_id']!=view['id'],-iou(b,p['source_box']),p['id']))
 products=[{k:(v[:160] if isinstance(v,str) and k not in ('id','view_id') else v) for k,v in p.items()} for p in products[:12]]
 ds={d['id']:d for d in page['description_blocks'] if contains(b,d['box'])}
 ps={p['id']:p for p in page['price_anchors'] if contains(b,p['box'])}
 # No 0.4.5 assignments are supplied. Packaging OCR and descriptive OCR remain separate candidates.
 return {'source_box':b,'products':products,
  'descriptions':[{'id':d['id'],'source_box':d['box'],'text':d['text']} for d in ds.values()],
  'prices':[{'id':p['id'],'source_box':p['box'],'value_cents':p['value_cents'],'role':p['role']} for p in ps.values()]}

def linked_reply(raw,context):
 v=decode_reply(raw);rows=v.get('links')
 if not isinstance(rows,list) or len(rows)>24:raise ValueError('Ungültige Verknüpfungsliste.')
 allowed={name:{p['id'] for p in context[key]} for name,key in [('product_ids','products'),('description_ids','descriptions'),('price_ids','prices')]}
 links=[];used={k:set() for k in allowed}
 def ids(vals,k):
  if not isinstance(vals,list) or len(vals)>24 or not all(isinstance(x,str) for x in vals) or len(vals)!=len(set(vals)) or not set(vals)<=allowed[k]:raise ValueError('Erfundene oder doppelte Kennung im Abgleich.')
  return vals
 for row in rows:
  if not isinstance(row,dict):raise ValueError('Verknüpfung muss ein Objekt sein.')
  link={k:ids(row.get(k),k) for k in allowed}
  if not all(link.values()):raise ValueError('Unvollständige Verknüpfung; stattdessen offenlassen.')
  link.update(evidence=text(row.get('evidence'),900),uncertainty=text(row.get('uncertainty',''),600))
  if not link['evidence'].strip():raise ValueError('Bildbeleg fehlt.')
  for k in allowed:used[k].update(link[k])
  links.append(link)
 unmatched={};warnings=[]
 for k in allowed:
  missing=allowed[k]-used[k];given=ids(v.get('unmatched_'+k,[]),k)
  if set(given)!=missing:warnings.append('Nicht zugeordnete '+k+' aus den gültigen Verknüpfungen neu berechnet.')
  unmatched['unmatched_'+k]=sorted(missing)
 return {'links':links,**unmatched,'validation_warnings':warnings}

def summarize(page,model_rows):
 # Agreement about candidate IDs is not a correctness or confidence score.
 by_model={m['name']:[link for r in m.get('links',[]) for link in r.get('reading',{}).get('links',[])] for m in model_rows}
 results=[]
 for price in page['price_anchors']:
  proposed={name:[] for name in by_model}
  for name,links in by_model.items():
   for link in links:
    if price['id'] in link['price_ids']:
     signature=tuple(sorted(link['description_ids']))
     if signature not in proposed[name]:proposed[name].append(signature)
  votes=list(proposed.values());shared=set(votes[0]) if votes else set()
  for v in votes[1:]:shared&=set(v)
  all_sets={x for vals in votes for x in vals}
  if len(votes)==2 and all(len(v)==1 for v in votes) and len(shared)==1:state='two_models_agree_unverified'
  elif len(all_sets)>1:state='conflicting_candidates'
  elif all_sets:state='single_model_or_incomplete_support'
  else:state='unassigned'
  products_by_model={m['name']:{p['id']:p for c in m.get('captions',[]) for p in c.get('reading',{}).get('products',[])} for m in model_rows}
  observations=[];regions=[];related_prices={price['id']};related_desc=set()
  for name,links in by_model.items():
   ids={p for link in links if price['id'] in link['price_ids'] for p in link['product_ids']}
   for link in links:
    if price['id'] in link['price_ids']:
     related_prices.update(link['price_ids']);related_desc.update(link['description_ids'])
   selected=[products_by_model[name][p] for p in sorted(ids) if p in products_by_model[name]]
   regions.extend(p['source_box'] for p in selected);observations.append(selected)
  matches=[]
  if len(observations)==2:
   for left in observations[0]:
    for right in observations[1]:
     shared_words=set(re.findall(r'[^\W\d_]{3,}',left['label_text'].lower()))&set(re.findall(r'[^\W\d_]{3,}',right['label_text'].lower()))
     overlap=iou(left['source_box'],right['source_box'])
     if overlap>=.4 and shared_words:matches.append({'left':left['id'],'right':right['id'],'box_iou':round(overlap,3),'shared_literal_tokens':sorted(shared_words),'verified':False})
  if state=='two_models_agree_unverified' and not matches:state='description_agreement_photo_pending'
  regions.extend(p['box'] for p in page['price_anchors'] if p['id'] in related_prices)
  regions.extend(d['box'] for d in page['description_blocks'] if d['id'] in related_desc)
  region=union(regions) if len(regions)>1 else None
  if region:
   region=[max(0,int(region[0])-18),max(0,int(region[1])-18),min(page['width'],int(region[2])+18),min(page['height'],int(region[3])+18)]
  foreign=[p['id'] for p in page['price_anchors'] if region and p['id'] not in related_prices and overlaps(region,p['box'])]
  results.append({'price_id':price['id'],'value_cents':price['value_cents'],'role':price['role'],'status':state,'candidates':{k:[list(t) for t in v] for k,v in proposed.items()},'photo_correspondence_candidates':matches,'candidate_crop_box':region,'other_price_anchors_in_crop':foreign,'approved':False})
 return {'price_assignments':results,'production_ready':False,'database_import':False,'all_prices_have_model_links':all(x['status']!='unassigned' for x in results)}
