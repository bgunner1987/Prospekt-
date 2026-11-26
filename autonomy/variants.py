"""Bind literal variant clauses to their own sale/reference price occurrences.

Retailers, product names, page IDs, attribute values and expected prices are
never rule inputs. Existing readings are reused; no model is given a target.
"""
import copy
import re
from decimal import Decimal
from .common import area, center, digest, intersection, union
from .ledger import MONEY, money_role, is_date, norm

DIAMETER=re.compile(r'(?<!\w)(?:[Øø⌀∅]|[0Oo])\s*(?:ca\.?\s*)?(\d+(?:[.,]\d+)?)\s*(mm|cm)\b',re.I)
SIZE=re.compile(r'\b(?:größe|grösse|gr\.)\s*[:\-]?\s*([\w/–-]+)',re.I)
QUANTITY=re.compile(r'(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(kg|g|ml|cl|l)\b',re.I)
SELLING=re.compile(r'\bje\s+(?:st(?:ück|ueck|k|\.)?|set|paar|packung|beutel|dose|flasche)|\b(?:preis|angebot)\s*:|\bje\s*$',re.I)
CONDITION=re.compile(r'ohne\s+(?:\w+\s+){0,2}app|app.?preis|nur\s+mit.*app|coupon|pfand|bonus|uvp|statt',re.I)
GENERIC=re.compile(r'^(?:für\s+)?(?:ca\.?\s*)?(?:je\s+)?(?:stück|st\.?|set|preis|angebot|inhalt|nur|für|ca\.?|mit|im|pro|\s|[,;:*•●])+?$',re.I)


def clean(text):
    return re.sub(r'\s+',' ',text).strip(' \t\r\n•●*;,')


def strip_selling(text):
    return clean(re.split(SELLING,text,maxsplit=1)[0])


def meaningful(text):
    return bool(re.search(r'[A-Za-zÄÖÜäöüß]{3,}',text)) and not GENERIC.fullmatch(text) and not CONDITION.search(text)


def attributes(text):
    found=[];used=[]
    for m in DIAMETER.finditer(text):
        found.append({'kind':'diameter','value':str(Decimal(m[1].replace(',','.'))),'unit':m[2].lower(),
                      'raw':m[0], 'display':'Ø '+m[1]+' '+m[2].lower()});used.append(m.span())
    for m in QUANTITY.finditer(text):
        if re.match(r'\s*[=:]',text[m.end():]):continue
        if any(a<=m.start()<b for a,b in used):continue
        found.append({'kind':'quantity','value':str(Decimal(m[1].replace(',','.'))),'unit':m[2].lower(),
                      'raw':m[0],'display':m[1]+' '+m[2].lower()})
    for m in SIZE.finditer(text):
        found.append({'kind':'size','value':m[1],'unit':None,'raw':m[0],'display':'Größe '+m[1]})
    colour=re.search(r'\bfarbe\s*:\s*([^,;]+)',text,re.I)
    if colour:found.append({'kind':'colour','value':clean(colour[1]),'unit':None,'raw':colour[0],'display':clean(colour[0])})
    return found


def spans(text):
    result=[]
    for m in MONEY.finditer(text):
        if is_date(text,m.start(),m.end()):continue
        if re.match(r'\s*[-–]?\s*(?:%|cm\b|mm\b|kg\b|g\b|ml\b|l\b)',text[m.end():],re.I):continue
        val=int(m[1].replace('–','-').replace('-','0'))*100+(0 if m[2] in '-–—' else int(m[2]))
        if val>0:result.append({'start':m.start(),'end':m.end(),'raw':m[0],'value_cents':val,
                                'role':money_role(text,m.start(),m.end())})
    return result


def collect_rows(description,prices):
    result=[];seen=set()
    def add(text,box,score,engine,source_id):
        if not text or '\n' in text or '\t' in text or len(text)>2000 or area(box)<=0:return
        key=digest([norm(text),[round(v,1) for v in box]])
        if key in seen:return
        seen.add(key);result.append({'key':key,'text':text,'box':box,'score':score,'engine':engine,'source_id':source_id})
    for r in description.get('reading_rows',[]):
        add(r['text'],r['box'],1,'recorded_description',' | '.join(r.get('text_ids',[])))
    for p in prices:
        if p.get('duplicate_of'):continue
        for r in p.get('readings',[]):
            if r.get('engine','ppocr') not in ('ppocr','tesseract'):continue
            if r.get('score',0)<.8:continue
            add(r.get('line_text',r.get('raw','')),r['box'],r.get('score',0),r.get('engine','ppocr'),r.get('line_id',p['id']))
    return sorted(result,key=lambda r:(r['box'][1],r['box'][0],r['key']))


def previous_clause(row,rows,description):
    """Get the preceding measured bullet, e.g. Sauciere / Isolierkanne."""
    b=row['box'];height=b[3]-b[1]
    candidates=[]
    for r in description.get('reading_rows',[]):
        rb=r['box']
        if center(rb)[1]>=center(b)[1]:continue
        if b[1]-rb[3]>height*3.5:continue
        if max(0,min(b[2],rb[2])-max(b[0],rb[0]))/max(1,min(b[2]-b[0],rb[2]-rb[0]))<.4:continue
        if re.match(r'\s*[•●▪\-–]',r['text']) and not spans(r['text']):candidates.append(r)
    if not candidates:return None
    # Preserve a wrapped bullet's continuation before this monetary row.
    bullet=max(candidates,key=lambda r:r['box'][1]);parts=[bullet]
    for r in description.get('reading_rows',[]):
        if bullet['box'][1]<r['box'][1]<b[1] and not spans(r['text']) and not re.match(r'\s*[•●]',r['text']):
            parts.append(r)
    return ' '.join(r['text'] for r in sorted(parts,key=lambda r:r['box'][1]))


def matching_prices(parsed,row,prices):
    matches=[]
    for p in prices:
        if p.get('duplicate_of') or p['value_cents']!=parsed['value_cents']:continue
        if parsed['role']=='old_price' and p['role']!='old_price':continue
        if parsed['role']=='sale_price' and p['role'] not in ('sale_price','unknown'):continue
        overlap=intersection(p['box'],row['box'])/max(1,min(area(p['box']),area(row['box'])))
        row_cy=center(row['box'])[1];ph=p['box'][3]-p['box'][1];rh=row['box'][3]-row['box'][1]
        if overlap<.5 or abs(center(p['box'])[1]-row_cy)>max(ph,rh)*.55:continue
        # The large "ab" badge belongs to the family, even when the lowest
        # inline variant has the same amount.
        if p.get('qualifier')=='ab':continue
        matches.append(p)
    return matches


def literal_clauses(row,rows,description,prices):
    text=row['text'];amounts=spans(text)
    candidates=[]
    for index,m in enumerate(amounts):
        if m['role'] not in ('sale_price','unknown'):continue
        prefix=text[:m['start']]
        if index:
            last=amounts[index-1]
            prefix=text[last['end']:m['start']]
        before=strip_selling(prefix)
        attr=attributes(before)
        explicit=SELLING.search(prefix)
        if m['role']=='unknown' and not explicit:continue
        previous=previous_clause(row,rows,description)
        if previous and re.search(r'\b(?:oder|und)\s*$',clean(previous),re.I) and not re.match(r'\s*[•●]',prefix):
            before=clean(previous+' '+before);attr=attributes(before)
        if not attr and not meaningful(before):
            if previous:before=clean(previous+' '+before);attr=attributes(before)
        elif attr and re.match(r'^\s*(?:für\s+)?ca\.?\s*\d',before,re.I):
            if previous:before=clean(previous+' '+before)
        if not attr and not meaningful(before):continue
        # "ohne App 3.99" identifies a condition, not a new article variant.
        if CONDITION.search(before) and not attr:continue
        parsed=dict(m,role='sale_price');sale_matches=matching_prices(parsed,row,prices)
        if not sale_matches:continue
        following=amounts[index+1:]
        next_sale=next((a for a in following if a['role'] in ('sale_price','unknown')),None)
        limit=next_sale['start'] if next_sale else len(text)
        reference=next((a for a in following if a['role']=='old_price' and a['start']<limit),None)
        reference_matches=matching_prices(reference,row,prices) if reference else []
        label=clean(before)
        if DIAMETER.search(before):
            label=' · '.join(a['display'] for a in attr)
        elif not label and attr:label=' · '.join(a['display'] for a in attr)
        label=label.strip('•●* ,;')
        if not label:continue
        candidates.append({'label':label,'attributes':attr,'sale_cents':m['value_cents'],
                           'reference_cents':reference['value_cents'] if reference else None,
                           'sale_price_ids':[p['id'] for p in sale_matches],
                           'reference_price_ids':[p['id'] for p in reference_matches],
                           'sale_verified':any(p.get('status')=='auto_validated' for p in sale_matches),
                           'reference_verified':not reference or any(p.get('status')=='auto_validated' for p in reference_matches),
                           'row':row,'sale_span':[m['start'],m['end']],
                           'reference_span':[reference['start'],reference['end']] if reference else None})
    return candidates


def identity(c):
    attributes_key=[(a['kind'],a['value'],a['unit']) for a in c['attributes']]
    # Diameter alone identifies a size under the shared product heading.
    if any(a['kind']=='diameter' for a in c['attributes']):return digest(attributes_key)
    return digest([norm(re.sub(r'[^\w\s.,/–-]','',c['label'])),attributes_key])


def build_group(description,prices,parent_row):
    rows=collect_rows(description,prices);proposals=[]
    for row in rows:proposals+=literal_clauses(row,rows,description,prices)
    # Prefer complete literal clauses. A shorter OCR crop of "je Stück 4.99"
    # must not become another unnamed variant beside its named bullet.
    proposals.sort(key=lambda c:(-len(c['attributes']),-len(c['label']),-c['row']['score'],c['row']['key']))
    physical=[]
    for c in proposals:
        h=c['row']['box'][3]-c['row']['box'][1]
        same=[old for old in physical if old['sale_cents']==c['sale_cents'] and
              not (old['row']['key']==c['row']['key'] and old['sale_span']!=c['sale_span']) and
              not (old['attributes'] and c['attributes'] and [(a['kind'],a['value'],a['unit']) for a in old['attributes']]!=[(a['kind'],a['value'],a['unit']) for a in c['attributes']]) and
              abs(center(old['row']['box'])[1]-center(c['row']['box'])[1])<min(h,old['row']['box'][3]-old['row']['box'][1])*.65 and
              intersection(old['row']['box'],c['row']['box'])/max(1,min(area(old['row']['box']),area(c['row']['box'])))>.55]
        if same:
            for old in same:
                # Keep conflicting reference readings for validation, not a
                # second variant with a different UVP picked arbitrarily.
                if old['reference_cents']!=c['reference_cents'] and c['reference_cents'] is not None:
                    old.setdefault('conflicting_references',[]).append(c['reference_cents'])
                old.setdefault('duplicate_evidence',[]).append(c['row'])
            continue
        physical.append(c)
    keyed={}
    for c in physical:keyed.setdefault(identity(c),[]).append(c)
    if len(keyed)<2:return None
    first=min(c['row']['box'][1] for c in physical)
    bullets=[r['box'][1] for r in description.get('reading_rows',[]) if re.match(r'\s*[•●]',r['text'])]
    if bullets:first=min(first,min(bullets))
    header=[r['text'] for r in description.get('reading_rows',[]) if center(r['box'])[1]<first and not spans(r['text'])]
    title=clean(' '.join(header)) or description['text']
    starting=[p for p in prices if p.get('qualifier')=='ab' and not p.get('duplicate_of')]
    variants=[]
    for key,options in keyed.items():
        options.sort(key=lambda c:(-len(c['attributes']),-len(c['label']),-c['row']['score']))
        c=options[0];conflicts=[]
        if len({v['sale_cents'] for v in options})>1:conflicts.append('conflicting_sale_amounts_for_variant')
        if len({v['reference_cents'] for v in options if v['reference_cents'] is not None})>1 or c.get('conflicting_references'):
            conflicts.append('conflicting_reference_amounts_for_variant')
        if not c['sale_verified']:conflicts.append('sale_amount_not_validated_in_source')
        if c['reference_cents'] is not None and not c['reference_verified']:conflicts.append('reference_amount_not_validated_in_source')
        evidence=[{'text':v['row']['text'],'box':v['row']['box'],'engine':v['row']['engine'],'line_id':v['row']['source_id'],
                   'sale_span':v['sale_span'],'reference_span':v['reference_span']} for v in options]
        ids_sale=sorted({p for v in options for p in v['sale_price_ids']})
        ids_ref=sorted({p for v in options for p in v['reference_price_ids']})
        variant={'id':description['id']+'-variant-'+key[:16],'parent_description_id':description['id'],
                 'label':c['label'],'product_title':title,'text':title+' · '+c['label'],
                 'attributes':c['attributes'],'sale_price_cents':c['sale_cents'],
                 'reference_price_cents':c['reference_cents'],'currency':'EUR',
                 'sale_price_ids':ids_sale,'reference_price_ids':ids_ref,'evidence':evidence,
                 'box':union([v['row']['box'] for v in options]),
                 'status':'auto_validated' if not conflicts else 'pending','checks':conflicts,
                 'validation_method':'literal_variant_clause_and_owned_price_occurrences'}
        variants.append(variant)
    variants.sort(key=lambda v:(v['box'][1],v['box'][0],v['id']))
    checks=[]
    if starting and min(p['value_cents'] for p in starting)!=min(v['sale_price_cents'] for v in variants):checks.append('starting_price_does_not_match_printed_variant_prices')
    covered={i for v in variants for i in v['sale_price_ids']}
    nonliteral_duplicates=[p['id'] for p in prices if p['role']=='sale_price' and p['id'] not in covered and
                           p['value_cents'] in {v['sale_price_cents'] for v in variants} and
                           p.get('readings') and all(r.get('engine') in ('qwen','gemma') for r in p['readings'])]
    other=[p['id'] for p in prices if p['role']=='sale_price' and not p.get('duplicate_of') and p['id'] not in covered and p not in starting and p['id'] not in nonliteral_duplicates]
    if other:checks.append('sale_occurrences_without_variant')
    if checks:
        for v in variants:v['checks']+=checks;v['status']='pending'
    return {'id':description['id']+'-group','product_title':title,'variants':variants,
            'starting_prices':[{'price_id':p['id'],'value_cents':p['value_cents'],'raw':p['raw'],'qualifier':'ab'} for p in starting],
            'status':'auto_validated' if not checks and all(v['status']=='auto_validated' for v in variants) else 'pending',
            'checks':checks,'unassigned_sale_price_ids':other,
            'nonliteral_duplicate_price_ids':nonliteral_duplicates,
            'source_price_ids':sorted(p['id'] for p in prices if not p.get('duplicate_of'))}


def attach(page):
    page=copy.deepcopy(page);bydesc={d['id']:d for d in page['descriptions']};groups=[]
    for row in page['rows']:
        description=bydesc.get(row['description_id'])
        if not description:continue
        # Select from the price ledger rather than deduplicated table values.
        # Two different 4.99 clauses can be two different variants.
        prices=[p for p in page['prices'] if p.get('description_id')==row['description_id'] and not p.get('duplicate_of')]
        group=build_group(description,prices,row)
        if not group:continue
        row['variant_group_id']=group['id'];row['variant_group']=group;row['variants']=group['variants'];groups.append(group)
    page['variant_groups']=groups
    page['variant_coverage']={'groups':len(groups),'variants':sum(len(g['variants']) for g in groups),
                              'validated':sum(v['status']=='auto_validated' for g in groups for v in g['variants']),
                              'pending':sum(v['status']!='auto_validated' for g in groups for v in g['variants'])}
    return page
