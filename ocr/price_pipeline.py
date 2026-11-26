"""Price-first page analysis. Retailer names and expected prices are not inputs.

Money candidates -> physical price anchors -> text/quantity/unit-price graph ->
page-local column pattern -> conservative original-resolution offer regions.
All uncertain decisions remain visible; nothing is imported into a catalogue.
"""
import math
import re
import statistics
import unicodedata
from collections import defaultdict


MONEY = re.compile(r'(?<!\d)(\d{1,4}|[-–])\s*[.,]\s*(\d{2})(?!\d)')
UNIT = re.compile(r'(?:(?:(?:1|100)\s*)?(?:kg|g|ml|l|wl)\s*[=:]|\(\s*1\s*(?:kg|g|ml|l|wl))', re.I)
QUANTITY = re.compile(r'(?<![\d.,])(?:(\d+)\s*[x×]\s*)?(\d+(?:[.,]\d+)?)\s*(?:[-–]\s*(\d+(?:[.,]\d+)?))?\s*[-–]?\s*(kg|ml|wl|g|l|st(?:ück)?\.?)\b', re.I)


def area(b):
    return max(0, b[2]-b[0])*max(0, b[3]-b[1])


def intersection(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0]))*max(0, min(a[3], b[3])-max(a[1], b[1]))


def center(b):
    return ((b[0]+b[2])/2, (b[1]+b[3])/2)


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def money_values(text):
    found=[(m.start(),int(m[1].replace('–','-').replace('-','0'))*100+int(m[2]))
           for m in MONEY.finditer(text)]
    found.extend((m.start(),int(m[1])*100) for m in
                 re.finditer(r'(?<!\d)(\d{1,4})\s*[.,]\s*[-–—](?!\d)',text))
    found.extend((m.start(),int(m[1])*100) for m in
                 re.finditer(r'(?<![\d.,])(\d{1,4})\s*(?:€|EUR)(?!\w)',text))
    return [v for _,v in sorted(found)]


def norm(text):
    return re.sub(r'\s+', '', text.casefold()).replace(',', '.')


def deduplicate(lines):
    """Deduplicate the same printed line seen in overlapping source views."""
    groups=[]
    for item in sorted(lines, key=lambda r: (r.get('view',0)!=0, -r['score'], -area(r['box']))):
        b=item['box']; match=None
        for g in groups:
            a=g['box']; overlap=intersection(a,b)
            if overlap/max(1,area(a)+area(b)-overlap)>.55:
                match=g;break
            if norm(g['text'])==norm(item['text']) and overlap/max(1,min(area(a),area(b)))>.75:
                match=g;break
            ah=a[3]-a[1];bh=b[3]-b[1]
            if (.50<ah/max(1,bh)<2 and overlap/max(1,min(area(a),area(b)))>.80 and
                    abs(center(a)[1]-center(b)[1])<min(ah,bh)*.4):
                match=g;break
        if match is None:
            groups.append(dict(item, alternatives=[{'text':item['text'],'score':item['score'],
                                                   'view':item.get('view',0),'box':b}]))
        else:
            match['alternatives'].append({'text':item['text'],'score':item['score'],
                                          'view':item.get('view',0),'box':b})
    for i,g in enumerate(sorted(groups,key=lambda r:(r['box'][1],r['box'][0]))):
        g['id']='t'+str(i+1).zfill(3)
        # A tile can recover a unit clipped/missed in the page overview.
        eligible=[a for a in g['alternatives'] if a['score']>=.80 and
                  (a['box'][2]-a['box'][0])>=.60*(g['box'][2]-g['box'][0])]
        if eligible:
            chosen=max(eligible,key=lambda a:(len(a['text']),a['score']))
            g['text']=chosen['text']
    return sorted(groups,key=lambda r:(r['box'][1],r['box'][0]))


def text_height(lines, width):
    vals=[r['box'][3]-r['box'][1] for r in lines
          if len(re.findall('[A-Za-zÄÖÜäöüß]',r['text']))>=4 and
          r['box'][2]-r['box'][0] < width*.6 and r['score']>=.7]
    return statistics.median(vals) if vals else width/50


def candidate_anchors(lines,width,height,body_h,image):
    proposed=[]
    all_money=[]
    for line in lines:
        if line.get('superscript_part_of'):continue
        text=line['text']; b=line['box']; h=b[3]-b[1]
        values=money_values(text)
        if values:
            all_money.append({'text_id':line['id'],'raw':text,'box':b,'values_cents':values,
                              'role':'unit_price' if UNIT.search(text) else
                              'deposit' if re.search(r'pfand|zzgl',text,re.I) else
                              'reference' if re.search(r'uvp|einzelpreis|gesamtpreis',text,re.I) else
                              'unclassified'})
        if h < 1.75*body_h or '%' in text or UNIT.search(text):
            continue
        if re.search(r'pfand|zzgl|\bbis\b|\bmo\b|\bsa\b|\bvon\b',text,re.I):
            continue
        if h<body_h*2.7 and any(re.fullmatch(r'bonus',t['text'],re.I) and
              abs(center(t['box'])[0]-center(b)[0])<body_h*2.5 and
              abs(center(t['box'])[1]-center(b)[1])<body_h*2.3 for t in lines):
            continue
        explicit=True
        if len(values)!=1:
            compact=re.sub(r'[\s€*¹²³]', '', text)
            # Superscript cents are often read as e.g. 119 or 099.
            # These are retained as inferred monetary candidates, not facts.
            if re.fullmatch(r'\d{3,4}',compact):
                if h<2.2*body_h:continue
                values=[int(compact)];explicit=False
            else:
                continue
        if not 0<values[0]<=100000:
            continue
        if len(re.findall('[A-Za-z]',re.sub(r'\bEUR\b','',text,flags=re.I)))>1:
            continue
        patch=image.crop(tuple(map(round,b))).resize((13,13)).convert('RGB')
        raw=patch.tobytes();pixels=[raw[i:i+3] for i in range(0,len(raw),3)]
        signature=[statistics.median(p[c] for p in pixels) for c in range(3)]
        proposed.append({'box':b,'value_cents':values[0],'explicit_separator':explicit,
                         'score':line['score'],'line_id':line['id'],'raw':text,
                         'background_signature':signature})
    # Distinct OCR readings of one physical price, including contained boxes.
    clusters=[]
    for item in sorted(proposed,key=lambda r:(-area(r['box']),-r['score'])):
        for cluster in clusters:
            b=cluster['box'];overlap=intersection(b,item['box'])
            if overlap/max(1,min(area(b),area(item['box'])))>.7:
                cluster['readings'].append(item);break
        else:
            clusters.append({'box':item['box'],'readings':[item]})
    for j,c in enumerate(sorted(clusters,key=lambda r:(r['box'][1],r['box'][0]))):
        # Prefer explicit decimal readings; preserve every conflicting reading.
        preferred=max(c['readings'],key=lambda r:(r['explicit_separator'],r['score'],area(r['box'])))
        c.update({'id':'p'+str(j+1).zfill(2),'value_cents':preferred['value_cents'],
                  'raw':preferred['raw'],'explicit_separator':preferred['explicit_separator'],
                  'conflicting_values':sorted({v['value_cents'] for v in c['readings']}),
                  'role':'advertised_price_candidate'})
        bx,by=center(c['box']);near=[]
        for t in lines:
            tb=t['box'];tx,ty=center(tb)
            if re.search(r'nur\s*mit\s*app',t['text'],re.I) and abs(ty-by)<body_h*2 and 0<bx-tx<width*.3:
                near.append(t['id'])
        if near:c['role']='app_price';c['condition_text_ids']=near
    for item in all_money:
        if item['role']!='unclassified':continue
        if re.search(r'app|coupon',item['raw'],re.I):item['role']='conditional_price_in_text'
        elif any(re.fullmatch('bonus',t['text'],re.I) and
                 math.dist(center(t['box']),center(item['box']))<body_h*3 for t in lines):
            item['role']='bonus_amount_candidate'
        elif item['box'][3]-item['box'][1]<body_h*1.75 and any(
            abs(center(c['box'])[0]-center(item['box'])[0])<width*.10 and
            abs(center(c['box'])[1]-center(item['box'])[1])<height*.08 for c in clusters):
            item['role']='reference_price_candidate'
    return sorted(clusters,key=lambda r:(r['box'][1],r['box'][0])),all_money


def quantities(text):
    out=[]
    for m in QUANTITY.finditer(text):
        mult=int(m[1] or 1);unit=m[4].lower().rstrip('.')
        if unit.startswith('st'):unit='st'
        vals=[float(m[2].replace(',','.'))]
        if m[3]: vals.append(float(m[3].replace(',','.')))
        factor=.001 if unit in ('g','ml') else 1
        base={'g':'kg','ml':'l'}.get(unit,unit)
        for v in vals:
            if 0<v*mult*factor<=1000:out.append({'quantity':v*mult*factor,'unit':base,'raw':m[0]})
    return out


def reading_rows(members):
    """Reassemble split OCR fragments on the same baseline from left to right.

    A tiny contained reading can be a second observation of one printed glyph.
    It is omitted here only; all observations remain in the page's raw lines.
    """
    clean=[]
    for t in members:
        b=t['box']
        if len(t['text'].strip())<=2 and any(
            other is not t and len(other['text'].strip())>=len(t['text'].strip())+2 and
            area(other['box'])>area(b)*1.6 and
            intersection(b,other['box'])/max(1,area(b))>.82 for other in members):
            continue
        clean.append(t)
    rows=[]
    for t in sorted(clean,key=lambda t:center(t['box'])[1]):
        cy=center(t['box'])[1];h=t['box'][3]-t['box'][1]
        choices=[(abs(cy-statistics.median(center(q['box'])[1] for q in row)),row)
                 for row in rows if abs(cy-statistics.median(center(q['box'])[1] for q in row))<
                 .45*max(h,statistics.median(q['box'][3]-q['box'][1] for q in row))]
        if choices:min(choices,key=lambda v:v[0])[1].append(t)
        else:rows.append([t])
    result=[]
    for row in rows:
        row.sort(key=lambda t:t['box'][0])
        result.append({'text':' '.join(t['text'] for t in row),'box':union([t['box'] for t in row]),
                       'text_ids':[t['id'] for t in row]})
    return result


def unit_prices_from_rows(rows):
    """Associate each ground price with its own printed denominator.

    Mixed expressions such as kg and litre prices must not share one unit.
    Pure numeric continuation rows can extend a printed range.
    """
    prepared=[];i=0
    while i<len(rows):
        row=rows[i];text=row['text'];ids=list(row['text_ids'])
        if UNIT.search(text) and i+1<len(rows) and re.fullmatch(r'\s*[-–]?\d+[.,]\d{2}\s*',rows[i+1]['text']):
            text+=' '+rows[i+1]['text'];ids+=rows[i+1]['text_ids'];i+=1
        prepared.append((text,ids));i+=1
    units=[];qtytexts=[]
    pattern=re.compile(r'(?<!\w)(?:(100|1)\s*)?(kg|ml|wl|g|l)\s*[:=]+',re.I)
    for text,ids in prepared:
        markers=list(pattern.finditer(text))
        if not markers:
            qtytexts.append(text);continue
        for index,m in enumerate(markers):
            segment=text[m.end():markers[index+1].start() if index+1<len(markers) else len(text)]
            denominator=float(m[1] or 1);unit=m[2].lower()
            denominator*=.001 if unit in ('g','ml') else 1
            unit={'g':'kg','ml':'l'}.get(unit,unit)
            for value in money_values(segment):
                units.append({'per_unit_cents':value/denominator,'unit':unit,
                              'text_id':ids[0],'text_ids':ids})
    return units,quantities(' '.join(qtytexts))


def descriptions(lines,anchors,width,body_h):
    small=[]
    for t in lines:
        b=t['box'];txt=t['text'];h=b[3]-b[1]
        if h>body_h*1.9 or b[2]-b[0]>width*.6 or not txt.strip():continue
        if any(intersection(b,a['box'])/max(1,area(b))>.65 for a in anchors):continue
        if re.search(r'uvp|^[-–]?\d+%|nur\s*mit\s*app',txt,re.I):continue
        small.append(t)
    parent=list(range(len(small)))
    def find(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,a in enumerate(small):
        ab=a['box'];ax,ay=center(ab)
        for j in range(i):
            b=small[j];bb=b['box'];bx,by=center(bb)
            gap=max(ab[1]-bb[3],bb[1]-ab[3],0)
            ah=ab[3]-ab[1];bh=bb[3]-bb[1]
            if abs(ay-by)<body_h*.45 and .6<ah/max(1,bh)<1.65:
                # Wörter derselben Zeile (z. B. "Kaffee" | "Crema"), die die OCR
                # getrennt liefert. Spaltenzwischenräume sind deutlich breiter.
                hgap=max(ab[0]-bb[2],bb[0]-ab[2],0)
                if hgap<body_h*.9:parent[find(i)]=find(j)
                continue
            if gap>body_h*.75 or abs(ay-by)<body_h*.30:continue
            overlap=max(0,min(ab[2],bb[2])-max(ab[0],bb[0]))
            align=(abs(ab[0]-bb[0])<body_h*.55 or abs(ab[2]-bb[2])<body_h*.55)
            if overlap/max(1,min(ab[2]-ab[0],bb[2]-bb[0]))>.55 or align:
                parent[find(i)]=find(j)
    grouped=defaultdict(list)
    for i,t in enumerate(small):grouped[find(i)].append(t)
    blocks=[]
    for members in grouped.values():
        rows=reading_rows(members)
        joined=' '.join(t['text'] for t in rows)
        units,qty=unit_prices_from_rows(rows)
        letters=len(re.findall('[A-Za-zÄÖÜäöüß]',joined))
        # Non-Food-Angebote (Gestecke, Pflanzen, Haushaltswaren) haben oft
        # weder Menge noch Grundpreis und nur zwei kurze Zeilen.
        if not units and not qty and not ((len(rows)>=2 and letters>=12) or letters>=25):continue
        if not units and len(re.findall('[A-Za-zÄÖÜäöüß]',joined))<10:continue
        blocks.append({'id':'d'+str(len(blocks)+1).zfill(2),
                       'box':union([t['box'] for t in members]),'text':joined,
                       'reading_rows':rows,
                       'text_ids':[t['id'] for t in members],
                       'quantities':qty,'unit_prices':units})
    return blocks


def arithmetic_match(price,block):
    matches=[]
    for q in block['quantities']:
        for u in block['unit_prices']:
            if q['unit']!=u['unit']:continue
            expected=q['quantity']*u['per_unit_cents']
            error=abs(price-expected)
            # A printed ground price has already been rounded to one cent.
            tolerance=.5*q['quantity']+1.05
            if error<=tolerance:
                matches.append({'quantity':q,'unit_price':u,'expected_cents':expected,
                                'difference_cents':error,'tolerance_cents':tolerance})
    return sorted(matches,key=lambda m:m['difference_cents']/m['tolerance_cents'])


def match_descriptions(anchors,blocks,width,height):
    assigned={a['id']:[] for a in anchors};unused=[]
    for block in blocks:
        bx,by=center(block['box']);matches=[]
        for a in anchors:
            checks=arithmetic_match(a['value_cents'],block)
            if not checks:continue
            ax,ay=center(a['box'])
            xdist=abs(ax-bx)/width;ydist=abs(ay-by)/height
            if xdist>.58 or ydist>.5:continue
            cost=xdist*2+ydist+checks[0]['difference_cents']/checks[0]['tolerance_cents']*.05
            matches.append((cost,a,checks))
        if matches:
            matches.sort(key=lambda m:m[0]);best=matches[0][0]
            # A single description can explain both normal and conditional prices.
            for cost,a,checks in matches:
                if cost>best+.20:continue
                if a['id']!=matches[0][1]['id'] and not (
                    a['value_cents']!=matches[0][1]['value_cents'] and
                    (a['role']=='app_price' or matches[0][1]['role']=='app_price')):continue
                assigned[a['id']].append({'description_id':block['id'],
                    'method':'quantity_times_unit_price','cost':cost,'checks':checks,
                    'alternative_margin':matches[1][0]-best if len(matches)>1 else None})
        else:unused.append(block)
    # Match quantity-only descriptions to remaining anchors; keep them uncertain.
    free=[a for a in anchors if not assigned[a['id']]]
    for block in unused:
        if not block['quantities']:continue
        bx,by=center(block['box']);ranks=[]
        for a in free:
            if assigned[a['id']]:continue
            ax,ay=center(a['box']);xd=abs(ax-bx)/width;yd=abs(ay-by)/height
            if xd>.25 or yd>.50:continue
            ranks.append((xd*3+yd,a))
        if not ranks:continue
        ranks.sort(key=lambda t:t[0]);cost,a=ranks[0]
        assigned[a['id']].append({'description_id':block['id'],
             'method':'spatial_quantity_only','cost':cost,'checks':[],
             'alternative_margin':ranks[1][0]-cost if len(ranks)>1 else None})
    # Non-food paragraphs often have no g/ml/ground price. Preserve a separate,
    # explicitly weaker text-only path instead of silently dropping such offers.
    generic=[]
    for block in unused:
        if block['quantities'] or block['unit_prices']:continue
        bx,by=center(block['box'])
        for a in anchors:
            if assigned[a['id']]:continue
            ax,ay=center(a['box']);xd=abs(ax-bx)/width;yd=abs(ay-by)/height
            if xd<.25 and yd<.30:generic.append((xd*3+yd,a,block))
    generic.sort(key=lambda r:r[0]);used_generic=set()
    for cost,a,block in generic:
        if assigned[a['id']] or block['id'] in used_generic:continue
        assigned[a['id']].append({'description_id':block['id'],'method':'spatial_text_only',
                                 'cost':cost,'checks':[],'alternative_margin':None})
        used_generic.add(block['id'])
    return assigned


def cluster_columns(anchors,width):
    groups=[]
    for a in sorted(anchors,key=lambda r:center(r['box'])[0]):
        x=center(a['box'])[0]
        if groups and abs(x-statistics.median(center(v['box'])[0] for v in groups[-1]))<width*.13:
            groups[-1].append(a)
        else:groups.append([a])
    rights=[max(a['box'][2] for a in group) for group in groups]
    margin=min(width*.07,max(width*.012,width-rights[-1]))
    edges=[0]+[min(width,round(x+margin)) for x in rights[:-1]]+[width]
    return groups,edges


def global_rules(image):
    import cv2
    import numpy as np
    cv2.setNumThreads(2)
    w,h=image.size;scale=min(1,1400/w)
    rgb=np.array(image.resize((round(w*scale),round(h*scale))))
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    lines=cv2.HoughLinesP(cv2.Canny(gray,60,150),1,np.pi/180,threshold=80,
                          minLineLength=round(w*scale*.18),maxLineGap=round(w*scale*.015))
    if lines is None:return []
    rows=[]
    for x1,y1,x2,y2 in lines.reshape(-1,4):
        if abs(y1-y2)>3 or abs(x1-x2)<w*scale*.18:continue
        y=(y1+y2)/(2*scale);span=[min(x1,x2)/scale,max(x1,x2)/scale]
        for r in rows:
            if abs(r['y']-y)<h*.004:r['spans'].append(span);break
        else:rows.append({'y':y,'spans':[span]})
    out=[]
    for r in rows:
        intervals=[]
        for l,rt in sorted(r['spans']):
            if intervals and l<=intervals[-1][1]+w*.02:intervals[-1][1]=max(rt,intervals[-1][1])
            else:intervals.append([l,rt])
        coverage=sum(rt-l for l,rt in intervals)/w
        if coverage>.68:out.append({'y':round(r['y']),'coverage':round(coverage,3)})
    return sorted(out,key=lambda r:r['y'])


def _textnorm():
    try:
        from autonomy import textnorm
    except ImportError:
        import sys
        from pathlib import Path
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        from autonomy import textnorm
    return textnorm


def analyze(image,raw_lines):
    width,height=image.size
    textnorm=_textnorm()
    lines=textnorm.normalize_lines(deduplicate(raw_lines));body_h=text_height(lines,width)
    # Hochgestellte Cent-Ziffern bilden mit der großen Euro-Ziffer einen Betrag.
    lines=sorted(textnorm.assemble_superscripts(lines,body_h),key=lambda r:(r['box'][1],r['box'][0]))
    anchors,money=candidate_anchors(lines,width,height,body_h,image)
    blocks=descriptions(lines,anchors,width,body_h)
    assigned=match_descriptions(anchors,blocks,width,height)
    # Titles can sit next to a description instead of on the same text column.
    # Add only nearby same-baseline title words, not neighboring price/quantity lines.
    for d in blocks:
        first=min((t for t in lines if t['id'] in d['text_ids']),key=lambda t:t['box'][1])
        fb=first['box']
        for t in lines:
            if t['id'] in d['text_ids'] or UNIT.search(t['text']) or quantities(t['text']):continue
            tb=t['box']
            if (len(re.findall('[A-Za-zÄÖÜäöüß]',t['text']))>=4 and
                abs(center(tb)[1]-center(fb)[1])<body_h*.5 and
                0<=fb[0]-tb[2]<body_h):
                d['text_ids'].append(t['id']);d['text']=t['text']+' '+d['text']
                d['box']=union([d['box'],tb])
    byblock={d['id']:d for d in blocks}
    # Normal and app anchors sharing the same checked description form one offer.
    parent={a['id']:a['id'] for a in anchors}
    def find(v):
        while parent[v]!=v:parent[v]=parent[parent[v]];v=parent[v]
        return v
    for i,a in enumerate(anchors):
        descs={d['description_id'] for d in assigned[a['id']] if d['checks']}
        for b in anchors[:i]:
            if not descs.intersection(d['description_id'] for d in assigned[b['id']] if d['checks']):continue
            ax,ay=center(a['box']);bx,by=center(b['box'])
            if abs(ax-bx)<width*.18 and abs(ay-by)<height*.18 and (a['role']=='app_price' or b['role']=='app_price'):
                parent[find(a['id'])]=find(b['id'])
    grouped=defaultdict(list)
    for a in anchors:grouped[find(a['id'])].append(a)
    offers=[]
    for cluster in grouped.values():
        descriptions_by_id={m['description_id']:byblock[m['description_id']] for a in cluster for m in assigned[a['id']]}
        scope=union([a['box'] for a in cluster]+[d['box'] for d in descriptions_by_id.values()])
        offers.append({'id':'angebot-'+str(len(offers)+1).zfill(2),'prices':cluster,
                       'descriptions':list(descriptions_by_id.values()),'content_box':scope,
                       'assignments':[m for a in cluster for m in assigned[a['id']]],
                       'needs_review':True})
    stop={'original','frische','frisch','haltbare','versch','sorten','oder','deutsche','fett',
          'laktosefreie','freilandhaltung','schlagsahne','protein','creme','sorten','kaffee','pack','extra'}
    def words(text):
        ascii_text=unicodedata.normalize('NFKD',text).encode('ascii','ignore').decode().casefold()
        return {w for w in re.findall('[a-z]{4,}',ascii_text) if w not in stop}
    def similar(a,b):
        if a==b:return True
        return len(a)>=6 and len(a)==len(b) and sum(x!=y for x,y in zip(a,b))<=1
    for o in offers:
        tokens=set().union(*(words(d['text']) for d in o['descriptions'])) if o['descriptions'] else set()
        other_tokens=set().union(*(words(d['text']) for other in offers if other is not o
                                    for d in other['descriptions'])) if len(offers)>1 else set()
        tokens-=other_tokens
        support=[];scope=o['content_box'];sx,sy=center(scope)
        for t in lines:
            b=t['box'];tx,ty=center(b)
            if ty>scope[3] or ty<scope[1]-height*.45 or abs(tx-sx)>width*.60:continue
            if any(t['id'] in d['text_ids'] for other in offers for d in other['descriptions']):continue
            if any(similar(a,b) for a in tokens for b in words(t['text'])):
                support.append({'text_id':t['id'],'text':t['text'],'box':b})
        o['visual_text_support']=support
        if support:o['content_box']=union([scope]+[s['box'] for s in support])
    cols,edges=cluster_columns(anchors,width) if anchors else ([],[0,width])
    rules=global_rules(image)
    from panels import visible_panels,select_panel
    panels=visible_panels(image)
    for o in offers:
        ab=union([a['box'] for a in o['prices']]);x,_=center(ab)
        col=min(range(len(edges)-1),key=lambda i:abs(x-(edges[i]+edges[i+1])/2))
        o['column']=col
    for ci in range(len(edges)-1):
        ordered=sorted([o for o in offers if o['column']==ci],key=lambda o:o['content_box'][1])
        previous=0
        for o in ordered:
            scope=o['content_box'];cw=edges[ci+1]-edges[ci]
            start=previous if previous<scope[1] else max(0,scope[1]-cw*1.25)
            nearby_above=[r['y'] for r in rules if 0<=start-r['y']<body_h*2]
            if nearby_above:start=min(nearby_above)
            possible=[r['y'] for r in rules if start<r['y']<scope[1]-body_h*.3]
            if possible:start=max(possible)
            bottom=min(height,scope[3]+body_h*.8)
            left=min(edges[ci],scope[0]);right=max(edges[ci+1],scope[2])
            o['box']=[max(0,math.floor(left)),max(0,math.floor(start)),
                      min(width,math.ceil(right)),min(height,math.ceil(bottom))]
            panel=select_panel(panels,o,anchors)
            o['crop_method']='visible_panel' if panel else 'price_alignment'
            if panel:
                p=panel['box'];pad=max(2,round(body_h*.12))
                o['box']=[max(0,math.floor(min(p[0],scope[0]))-pad),
                          max(0,math.floor(min(p[1],scope[1]))-pad),
                          min(width,math.ceil(max(p[2],scope[2]))+pad),
                          min(height,math.ceil(max(p[3],scope[3]))+pad)]
                o['panel_evidence']=panel
            # Wider visual context is separate from the text/price assignment.
            o['context_box']=[max(0,round(o['box'][0]-cw*(.06 if panel else .50))),o['box'][1],
                              min(width,round(o['box'][2]+cw*(.06 if panel else .12))),o['box'][3]]
            previous=max(previous,o['box'][3])
            o['warnings']=[]
            if not o['assignments']:o['warnings'].append('Keine passende Beschreibung zugeordnet.')
            if any(m['method'].startswith('spatial_') for m in o['assignments']):
                o['warnings'].append('Zuordnung nur räumlich; ohne rechnerische Bestätigung.')
            if any(len(p['conflicting_values'])>1 for p in o['prices']):
                o['warnings'].append('Abweichende OCR-Lesarten für mindestens einen Preis.')
            own={p['id'] for p in o['prices']};b=o['box']
            foreign=[p['id'] for p in anchors if p['id'] not in own and
                     b[0]<center(p['box'])[0]<b[2] and b[1]<center(p['box'])[1]<b[3]]
            o['crop_checks']={'foreign_price_anchors':foreign,
                'foreign_context_price_anchors':[p['id'] for p in anchors if p['id'] not in own and
                    o['context_box'][0]<center(p['box'])[0]<o['context_box'][2] and
                    o['context_box'][1]<center(p['box'])[1]<o['context_box'][3]],
                'photo_completeness_verified':False,
                'all_assigned_text_boxes_contained':all(
                    b[0]<=t['box'][0] and b[1]<=t['box'][1] and b[2]>=t['box'][2] and b[3]>=t['box'][3]
                    for t in o['prices']+o['descriptions'])}
            if foreign:o['warnings'].append('Ausschnitt enthält weitere große Preise von Nachbarangeboten.')
            if not panel:o['warnings'].append('Kein eindeutiger Angebotskasten erkannt; Produktbildgrenze bleibt unsicher.')
    used={d['id'] for o in offers for d in o['descriptions']}
    return {'width':width,'height':height,'text_height':body_h,'lines':lines,
            'money_candidates':money,'price_anchors':anchors,'description_blocks':blocks,
            'offers':offers,'unassigned_description_blocks':[d for d in blocks if d['id'] not in used],
            'page_pattern':{'column_edges':edges,'horizontal_rules':rules,'panel_candidates':panels,
                            'method':'page-local price alignment plus visible separators'},
            'status':'experimental_review_required','production_ready':False}
