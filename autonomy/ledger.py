"""Price occurrence inventory and bidirectional constraints, without panel gates.

No retailer, page number, product name, target amount or expected article count
is used as a recognition rule. Prior assignments never become observations.
Repeated OCR views remain one engine family, not independent votes.
"""
import copy
import math
import re
import unicodedata
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from .common import area, center, digest, distance, intersection, union

MONEY = re.compile(r'(?<![\w.,])(\d{1,4}|[-–])\s*[.,]\s*(\d{2}|[-–—])(?=$|[^\d])')
EURO = re.compile(r'(?<![\w.,])(\d{1,4})\s*(?:€|EUR)(?!\w)', re.I)
DASHES = '-–—'


def money_cents(m):
    """Cent-Betrag eines MONEY-Treffers. Strich statt Euro- oder Cent-Ziffern bedeutet 0 („-.89“, „2.-“)."""
    euros = 0 if m[1] in DASHES else int(m[1])
    return euros * 100 + (0 if m[2] in DASHES else int(m[2]))
UNIT = re.compile(r'(?<!\w)(?:(100|1)\s*)?(kg|g|ml|l|wl)\s*[=:]', re.I)
DATE = re.compile(r'(?<!\d)\d{1,2}\.\d{1,2}(?:\.\d{2,4})?\.?')
QUANTITY = re.compile(r'(?<![\w.,])(?:(\d+)\s*[x×]\s*)?(\d+(?:[.,]\d+)?)\s*(?:[-–]\s*(\d+(?:[.,]\d+)?))?\s*[-–]?\s*(kg|g|ml|cl|l|wl)\b', re.I)
PIECE = re.compile(r'\bje\s+(?:st(?:ück|\.)?|set|paar|packung|beutel)|größen|onesize|antihaft', re.I)
FOOTER = re.compile(r'niedrigster.*(?:gesamt)?preis|letzten\s*30\s*tage|druckfehler|ausgenommen|treuepunkt|so funktioniert|punkte einlösen|haftung|registriert\w*.*app|vorratsmengen|haushaltsüblich|ohne\s+deko\w*|ersparnis\s+gegenüber|teilnehmend\w*|anmeldung\s+zu|kundenkonto|die\s+abgabe|alle\s+(?:artikel|preise)', re.I)
PACKAGE = re.compile(r'flüssig\s*gewür|zum\s*(?:er)?neuten\s*gar|fein\s*zerkleinert|nutri.?score', re.I)
FEATURE = re.compile(r'herdart|induktion|spülmaschin|backofen|geeignet|ultrakompakt|kratzfest|bpa.?frei|frostsicher|wasserdicht', re.I)
ROLE_NAMES = {'sale_price','app_price','old_price','unit_price','deposit','bonus','unknown','other'}
STOP = set('der die das und oder mit ohne je pro für aus von eine ein einer versch verschiedene verschiedenen sorten sorte stück set kg ml gramm penny rewe edeka app preis'.split())


def words(text):
    t = unicodedata.normalize('NFKD', text).casefold()
    return {w for w in re.findall(r'[^\W\d_]{3,}', t) if w not in STOP}


def norm(text):
    return re.sub(r'\s+', '', text.casefold()).replace(',', '.')


def quantities(text):
    # Thousands grouping in German pack sizes; never strip a decimal in money.
    text = re.sub(r'(\d)\.(\d{3})(?=\s*[-–]?\s*(?:kg|g|ml|l)\b)', r'\1\2', text)
    out = []
    for m in QUANTITY.finditer(text):
        if re.match(r'\s*[=:]', text[m.end():]):
            continue
        for amount in [m[2]] + ([m[3]] if m[3] else []):
            value = Decimal(amount.replace(',', '.')) * int(m[1] or 1)
            unit = m[4].lower()
            if unit in ('g','ml','cl'):
                value /= {'g':1000, 'ml':1000, 'cl':100}[unit]
                unit = 'kg' if unit == 'g' else 'l'
            if value > 0 and (str(value), unit) not in [(q['amount'],q['unit']) for q in out]:
                out.append({'amount':str(value), 'unit':unit, 'raw':m[0]})
    return out


def money_role(text, start, end):
    """Scope qualifiers to their own amount and honour explicit negation."""
    before = text[:start].casefold()
    segment = before[max(before.rfind(';'), before.rfind('•'))+1:]
    if FOOTER.search(text):
        return 'other'
    # The nearest denomination controls a range of unit prices.
    markers = list(UNIT.finditer(segment))
    if markers and ')' not in segment[markers[-1].end():]:
        return 'unit_price'
    if re.search(r'(?:pfand|zzgl\.?)[^\d]{0,22}$', segment):
        return 'deposit'
    if re.search(r'(?:uvp|statt|bisher|alter preis)[^\d]{0,24}$', segment):
        return 'old_price'
    if re.search(r'(?:ohne|ohne\s+die)\s+(?:\w+\s+){0,2}(?:app|(?:kunden)?karte|card)[^\d]{0,16}$', segment):
        return 'sale_price'
    if re.search(r'(?:nur\s+mit|mit|app.?preis|coupon|kundenkarte)[^\d]{0,24}$', segment) or re.search(r'\bapp\s*$', segment):
        return 'app_price'
    if re.search(r'bonus[^\d]{0,15}$', segment) or re.match(r'\s*(?:€\s*)?bonus\b', text[end:], re.I):
        return 'bonus'
    if re.search(r'je\s+(?:st(?:ück|\.)?|set|paar|packung)\s*$', segment) or re.search(r'\bje\s*$', segment):
        return 'sale_price'
    return 'unknown'


def is_date(text, start, end):
    for d in DATE.finditer(text):
        if d.start() <= start and end <= d.end():
            fields=d[0].rstrip('.').split('.')
            if not (1<=int(fields[0])<=31 and 1<=int(fields[1])<=12):continue
            if re.match(r'\s*(?:€|EUR)',text[end:],re.I):continue
            if re.search(r'\.\d{4}', d[0]) or re.search(r'\b(?:mo|di|mi|do|fr|sa|so|ab|bis|vom|gültig|neu)\b', text, re.I) or d[0].endswith('.'):
                return True
    return False


def expand_lines(lines):
    from .textnorm import normalize_text
    out = []
    seen = set()
    for i, line in enumerate(lines):
        candidates = [line] + line.get('alternatives', [])
        for j, item in enumerate(candidates):
            if not item.get('text') or len(item.get('box', [])) != 4 or area(item['box']) <= 0:
                continue
            fixed = normalize_text(item['text'])
            if fixed != item['text']:
                item = dict(item, text=fixed, ocr_text=item.get('ocr_text', item['text']))
            if line.get('superscript_part_of') and not item.get('superscript_part_of'):
                item = dict(item, superscript_part_of=line['superscript_part_of'])
            family = item.get('engine', line.get('engine', 'ppocr'))
            key = digest([item['text'], [round(x,1) for x in item['box']], family])
            if key in seen:
                continue
            seen.add(key)
            out.append({**item, 'id':item.get('id', line.get('id',str(i))+'-a'+str(j)),
                        'engine':family, 'score':float(item.get('score',.8)),
                        'key':key, 'parent_line_id':line.get('id')})
    return out


def line_readings(lines, body):
    from .textnorm import row_neighbours
    out = []
    ignored = []
    left = row_neighbours([l for l in lines if l.get('engine') != 'pdf_text' or True])
    for line in lines:
        text = line['text']
        if line.get('superscript_part_of'):
            ignored.append({'line_id':line['id'],'text':text[:300],'reason':'superscript_part','box':line['box'],'part_of':line['superscript_part_of']});continue
        if '\t' in text or '\n' in text or len(text)>4096:
            ignored.append({'line_id':line['id'],'text':text[:300],'reason':'invalid_ocr_row','box':line['box']});continue
        if line['score']<.7 and line['box'][3]-line['box'][1]<body*.65:
            ignored.append({'line_id':line['id'],'text':text,'reason':'low_confidence_small_package_text','box':line['box']})
            continue
        matches = list(MONEY.finditer(text))
        euro = [m for m in EURO.finditer(text) if not any(a.start() <= m.start() < a.end() for a in matches)]
        for m in matches + euro:
            if is_date(text, m.start(), m.end()):
                ignored.append({'line_id':line['id'], 'text':text, 'reason':'date', 'box':line['box']})
                continue
            tail = text[m.end():]
            if re.search(r'(?:ca|circa)\.?\s*$',text[:m.start()],re.I) and not re.match(r'\s*(?:€|EUR)',tail,re.I):
                ignored.append({'line_id':line['id'],'text':text,'reason':'approximate_quantity','box':line['box']});continue
            if re.match(r'\s*[-–]?\s*(?:%|kg\b|g\b|ml\b|cl\b|l\b|wl\b|cm\b)', tail, re.I):
                ignored.append({'line_id':line['id'], 'text':text, 'reason':'quantity_or_percentage','box':line['box']})
                continue
            if m.re == MONEY:
                value = money_cents(m)
                form = 'decimal'
            else:
                value = int(m[1])*100
                form = 'whole_euro'
            if not 0 < value < 1000000:
                continue
            role = money_role(text, m.start(), m.end())
            context = ' '.join(n['text'] for n in reversed(left.get(line['id'], [])))
            if context:
                # Rollenhinweis aus getrennt gelesenen Nachbarwörtern derselben Zeile.
                joined = context + ' ' + text
                shifted = money_role(joined, m.start() + len(context) + 1, m.end() + len(context) + 1)
                if shifted != 'unknown' and shifted != role:
                    role = shifted
            pure = not re.sub(r'[\s€*¹²³.,\d–—-]|\bab\b|EUR', '', text, flags=re.I)
            out.append({'raw':m[0], 'line_text':text, 'box':line['box'], 'value_cents':value,
                        'form':form,'role':role, 'score':line['score'], 'engine':line['engine'],
                        'line_id':line['id'], 'line_key':line['key'], 'span':[m.start(),m.end()],
                        'precision':'whole_text_row', 'pure':pure,'amount_count':len(matches)+len(euro),
                        'source_raw_key':line.get('source_raw_key'),'origin':line.get('origin','literal_ocr'),
                        'counts_as_independent_ocr':line.get('counts_as_independent_ocr',line['engine'] in ('ppocr','tesseract'))})
        if not matches and not euro and re.fullmatch(r'\s*\d{2,4}\s*[€*¹²³]?\s*', text):
            b = line['box']
            digits = re.sub(r'\D','',text)
            if b[3]-b[1] >= body*1.7 and int(digits)>0:
                out.append({'raw':text, 'line_text':text,'box':b, 'value_cents':int(digits),
                            'form':'compact', 'role':'unknown','score':line['score'],
                            'engine':line['engine'],'line_id':line['id'], 'line_key':line['key'],
                            'span':[0,len(text)], 'precision':'whole_text_row','pure':True,
                            'source_raw_key':line.get('source_raw_key'),'origin':line.get('origin','literal_ocr'),
                            'counts_as_independent_ocr':line.get('counts_as_independent_ocr',line['engine'] in ('ppocr','tesseract'))})
    return out, ignored


def same_occurrence(a, b):
    aa, bb = a['box'], b['box']
    small = max(1, min(area(aa),area(bb)))
    overlap = intersection(aa,bb)/small
    if overlap < .6:
        return False
    ah, bh = aa[3]-aa[1], bb[3]-bb[1]
    if abs(center(aa)[1]-center(bb)[1]) > max(ah,bh)*.45:
        return False
    # Two prices in the same OCR sentence are distinct printed occurrences.
    if a['line_key'] == b['line_key']:
        return a['span'] == b['span']
    if a['line_text'] == b['line_text'] and a['span'] != b['span']:
        return False
    if a['role'] == b['role'] == 'unit_price' and a['value_cents'] != b['value_cents']:
        return False
    if not a['pure'] or not b['pure']:
        # Whole OCR rows do not provide the individual character boxes. They
        # may corroborate an amount already read at a precise position, but
        # may NEVER bridge neighbouring sale and reference-price glyphs.
        single=a.get('amount_count',1)==b.get('amount_count',1)==1
        if a['value_cents'] != b['value_cents'] and not single:
            return False
        if a['value_cents']!=b['value_cents'] and any(not r['pure'] and
                (r['span'][1]-r['span'][0])/max(1,len(r['line_text']))<.5 for r in (a,b)):
            # A wide sentence can contain a missed/unparseable second price.
            # Its sole parsed amount must not vote against a precise neighbour.
            return False
        if a['role']!='unknown' and b['role']!='unknown' and a['role']!=b['role']:
            return False
    if min(ah,bh)/max(ah,bh) < .44:
        return False
    if a['pure'] and b['pure'] and a['value_cents']!=b['value_cents'] and min(ah,bh)/max(ah,bh)<.68:
        return False
    return True


def inventory(lines, old_prices, page_id, body, image_sha):
    readings, ignored = line_readings(lines,body)
    # Recover every original large anchor, even if a later grouping lost it.
    for old in old_prices:
        if old.get('origin') != 'large_anchor':
            continue
        for i, r in enumerate(old.get('readings') or [old]):
            raw = r.get('raw',old['raw'])
            form = 'decimal' if MONEY.fullmatch(raw.strip().rstrip('*')) else 'whole_euro' if EURO.fullmatch(raw.strip()) else 'compact'
            b = r.get('box',old['box'])
            readings.append({'raw':raw,'line_text':raw,'box':b,'value_cents':r.get('value_cents',old['value_cents']),
                             'score':r.get('score',.8),'engine':'ppocr','form':form,'role':'unknown',
                             'line_id':r.get('line_id',old['id']+str(i)), 'line_key':digest([raw,b]),
                             'span':[0,len(raw)],'precision':'whole_text_row','pure':True,'original_anchor_id':old['id'],'amount_count':1})
    groups = []
    for r in sorted(readings,key=lambda x:(not x['pure'],-area(x['box']),x['line_key'],x['span'])):
        choices = [g for g in groups if same_occurrence(r,g[0])]
        if choices:
            # Never collapse two endpoints simply via a third spanning read.
            best = max(choices,key=lambda g:intersection(g[0]['box'],r['box'])/max(1,area(r['box'])))
            best.append(r)
        else:
            groups.append([r])
    prices = []
    for g in groups:
        votes = defaultdict(list)
        for r in g:
            votes[r['value_cents']].append(r)
        ranked = []
        maxarea = max(area(r['box']) for r in g)
        for val, rr in votes.items():
            # Number of repeated transformations gives at most a small bonus.
            by_engine = defaultdict(list)
            for r in rr:by_engine[r['engine']].append(r)
            strength = sum(max((2 if r['form']=='decimal' else 1+.4*(len(re.sub(r'\D','',r['raw']))>=3) if r['form']=='compact' else .6) +
                               r['score'] + min(1,area(r['box'])/maxarea)*.25 for r in rows)
                           + min(.18,(len(rows)-1)*.03) for rows in by_engine.values())
            ranked.append((strength,val,rr))
        ranked.sort(reverse=True,key=lambda x:(x[0],-x[1]))
        strength,val,rr = ranked[0]
        best = max(rr,key=lambda r:(r['form']=='decimal',r['score'],area(r['box'])))
        roles = [r['role'] for r in rr if r['role']!='unknown']
        role = Counter(roles).most_common(1)[0][0] if roles else 'unknown'
        boxes = [r['box'] for r in rr if r['pure']]
        b = union(boxes) if boxes else best['box']
        # Physical location identifies a price. The amount is deliberately absent
        # from the ID, so later corrections cannot lose its retry history.
        ident = page_id+'-amount-'+digest([image_sha,[round(x/5)*5 for x in b],best['span'] if not best['pure'] else None])[:16]
        full = any(r['form']=='decimal' and r['score']>=.85 and r['engine'] in ('ppocr','pdf_text') for r in rr)
        independent=len({r['engine'] for r in rr if r['score']>=.8 and r['engine'] in ('ppocr','tesseract') and r.get('counts_as_independent_ocr',True) and not r.get('source_raw_key')})>=2
        conflict = len(ranked)>1 and ranked[0][0]-ranked[1][0]<.35
        prices.append({'id':ident,'box':b,'raw':best['raw'],'value_cents':val,'role':role,
                       'role_evidence':[],'readings':g,'alternatives':[{'value_cents':v,'strength':round(s,3)} for s,v,_ in ranked],
                       'form':best['form'],'score':best['score'],'amount_confirmed':(full or independent) and not conflict,
                       'amount_conflict':conflict,'pure':bool(boxes), 'source_sha256':image_sha,
                       'box_precision':'whole_text_row','flags':[],
                       'original_anchor_ids':sorted({r['original_anchor_id'] for r in g if r.get('original_anchor_id')})})
    # Stable ordering also makes repeated offline replays byte-comparable.
    prices.sort(key=lambda p:(p['box'][1],p['box'][0],p['value_cents'],p['id']))
    # OCR may detect only the euros or only the superscript cents of a full
    # amount. Keep those observations as fragments of the enclosing glyphs.
    for p in prices:
        if p.get('duplicate_of') or p['form']!='compact':continue
        pb=p['box'];digits=re.sub(r'\D','',p['raw'])
        def subsequence(short,long):
            chars=iter(long)
            return all(any(c==s for c in chars) for s in short)
        containers=[q for q in prices if q is not p and q['pure'] and not q.get('duplicate_of') and
                    area(q['box'])>area(pb)*1.15 and intersection(pb,q['box'])/max(1,area(pb))>.8 and
                    len(str(q['value_cents']))>len(digits) and subsequence(digits,str(q['value_cents'])) and
                    (not p['original_anchor_ids'] or set(q['original_anchor_ids'])&set(p['original_anchor_ids']))]
        if containers:
            q=min(containers,key=lambda q:area(q['box']));p['duplicate_of']=q['id'];p['fragment_of']=q['id']
    # A larger contextual UVP row and a tighter numeric reading can describe
    # the same reference amount; keep the tighter occurrence as representative.
    return prices,ignored


def select_descriptions(original, raw, lines):
    """Retain ads with no quantity and avoid packaging words becoming products."""
    descriptions=[];ignored=[]
    for source in original:
        d=copy.deepcopy(source);text=d['text'];q=quantities(text)
        unit=bool(UNIT.search(text))
        tokens=re.findall(r'[A-Za-zÄÖÜäöüß]{3,}',text.casefold())
        if len(tokens)>=4 and len(set(tokens))==1 and not q and not unit:
            ignored.append({'id':d['id'],'text':text,'reason':'repeated_logo_text','box':d['box']});continue
        if FOOTER.search(text) or re.search(r'payback|coupons nutzen|°punkte',text,re.I) or (not q and not unit and re.search(r'\breisen\b|aktionscode|bonus.guthaben',text,re.I)):
            ignored.append({'id':d['id'],'text':text,'reason':'advertisement_or_conditions','box':d['box']});continue
        # Kurze Merkmals-/Piktogrammhinweise ("Für alle Herdarten inkl. Induktion")
        # sind keine Angebotsbeschreibung. Lange Produkttexte mit denselben Wörtern
        # ("Pfanne, antihaftbeschichtet, induktionsgeeignet ...") bleiben erhalten.
        terms=re.findall(r'[A-Za-zÄÖÜäöüß]{3,}',text)
        if not q and not unit and not re.search(r'\bje\b',text,re.I) and len(terms)<=6 and (FEATURE.search(text) or d['box'][2]-d['box'][0]<raw.get('width',10**6)*.07):
            ignored.append({'id':d['id'],'text':text,'reason':'feature_badge','box':d['box']});continue
        if PACKAGE.search(text) and not unit and not re.search(r'\bje\b',text,re.I):
            ignored.append({'id':d['id'],'text':text,'reason':'package_label','box':d['box']});continue
        inside = [o for o in raw.get('objects',[]) if intersection(d['box'],o['box'])/max(1,area(d['box']))>.8]
        if inside and not unit and not re.search(r'\bje\b',text,re.I) and not PIECE.search(text):
            ignored.append({'id':d['id'],'text':text,'reason':'inside_package_image','box':d['box']});continue
        if len(re.findall(r'[A-Za-zÄÖÜäöüß]',text))<12:
            ignored.append({'id':d['id'],'text':text,'reason':'insufficient_description','box':d['box']});continue
        d['quantities']=q
        d['unit_prices']=list(d.get('unit_prices',[]))
        # Reassemble denominators split onto the previous OCR row. Keep source
        # row IDs; no arithmetic-derived number enters the observation list.
        markers=list(UNIT.finditer(text))
        for j,m in enumerate(markers):
            segment=text[m.end():markers[j+1].start() if j+1<len(markers) else len(text)].split(')')[0]
            denominator=Decimal(m[1] or 1);u=m[2].lower()
            denominator*=Decimal('.001') if u in ('g','ml') else 1
            u={'g':'kg','ml':'l'}.get(u,u)
            for money in MONEY.finditer(segment):
                val=Decimal(money_cents(money))/denominator
                if not any(x.get('unit')==u and Decimal(str(x['per_unit_cents']))==val for x in d['unit_prices']):
                    d['unit_prices'].append({'unit':u,'per_unit_cents':float(val),'text_ids':d.get('text_ids',[]),'source':'literal_reassembled_description'})
        d['ad_strength']=2*bool(q)+2*unit+bool(PIECE.search(text))+bool(re.search(r'\bje\b',text))
        descriptions.append(d)
    return descriptions,ignored


def local_labels(prices, lines, width, body):
    from .textnorm import row_neighbours
    labels=[l for l in lines if re.search(r'bonus|app|uvp|statt|pfand',l['text'],re.I)]
    # Getrennt gelesene Hinweiswörter ("nur" | "mit" | "App") als eine Zeile prüfen.
    left=row_neighbours([l for l in lines if len(l['text'])<=24])
    for l in list(labels):
        chain=left.get(l['id'],[])
        if chain:
            merged=list(reversed(chain))+[l]
            labels.append(dict(l,id=l['id']+'+row',text=' '.join(x['text'] for x in merged),box=union([x['box'] for x in merged])))
    for p in prices:
        p['qualifier']='ab' if any(re.fullmatch(r'\s*ab\s*',l['text'],re.I) and distance(l['box'],p['box'])<body*2
                                     and abs(center(l['box'])[0]-center(p['box'])[0])<body*3 for l in lines) else None
        if p['role'] not in ('unknown','sale_price'):
            continue
        b=p['box'];near=[]
        for l in labels:
            lb=l['box']
            if distance(lb,b)>body*3.5 or abs(center(lb)[0]-center(b)[0])>max(body*7,(b[2]-b[0])*.7):continue
            t=l['text']
            if re.search(r'ohne\s+(?:\w+\s+){0,2}app',t,re.I):continue
            app_label=bool(re.search(r'nur\s*mit.*app|app.?preis|coupon|kundenkarte',t,re.I))
            if re.fullmatch(r'(?:der\s+)?app',t,re.I) and any(re.fullmatch(r'nur\s+mit',u['text'],re.I) and distance(u['box'],lb)<body and abs(center(u['box'])[0]-center(lb)[0])<body for u in lines):
                app_label=True
            role='bonus' if re.fullmatch(r'\s*bonus[-*]?\s*',t,re.I) else 'app_price' if app_label else 'old_price' if re.search(r'\buvp\b|\bstatt\b',t,re.I) else None
            if not role:continue
            if role=='old_price' and re.search(r'\d',t):
                # A UVP sentence labels its own amount, never the larger sale
                # badge underneath it.
                vals=[money_cents(m) for m in MONEY.finditer(t) if money_role(t,m.start(),m.end())=='old_price']
                if p['value_cents'] not in vals or intersection(lb,b)/max(1,min(area(lb),area(b)))<.55:continue
            elif role=='old_price' and abs(center(lb)[1]-center(b)[1])>body*.65:
                continue
            elif role=='old_price' and lb[0]>b[2]-body*.2:
                # Inline UVP follows the sale amount and precedes the reference
                # amount. It cannot label a number to its left.
                continue
            # A label owns its nearest amount, not every badge in its panel.
            contenders=[q for q in prices if q['role'] not in ('unit_price','deposit')]
            cost=lambda q:distance(lb,q['box'])+abs(center(lb)[0]-center(q['box'])[0])*.3
            if contenders and cost(p)>min(cost(q) for q in contenders)+body*.25:continue
            near.append((cost(p),role,l))
        if near:
            _,role,label=min(near,key=lambda t:t[0])
            p['role']=role;p['role_evidence'].append({'text':label['text'],'line_id':label['id'],'box':label['box']})


def context_roles(prices, descriptions, ignored, lines, body):
    # A clipped OCR read ("=6.98)") inherits its denomination only from an
    # overlapping source row containing the same amount, never a neighbour.
    contextual=[p for p in prices if p['role'] in ('unit_price','old_price','other')]
    for p in prices:
        if p['role']!='unknown':continue
        for q in contextual:
            if q is p or q['value_cents']!=p['value_cents']:continue
            overlap=intersection(q['box'],p['box'])/max(1,min(area(q['box']),area(p['box'])))
            if overlap>.6 and abs(center(q['box'])[1]-center(p['box'])[1])<body*.7:
                p['role']=q['role'];p['duplicate_of']=q['id'];break
    for p in prices:
        if p['role'] not in ('unknown','sale_price'):continue
        for d in descriptions:
            for row in d.get('reading_rows',[]):
                if not any(abs(Decimal(str(u['per_unit_cents']))-p['value_cents'])<1 for u in d.get('unit_prices',[])):continue
                if abs(center(row['box'])[1]-center(p['box'])[1])>body*.7:continue
                overlap=intersection(p['box'],row['box'])/max(1,min(area(p['box']),area(row['box'])))
                if overlap>.6 and (UNIT.search(row['text']) or re.fullmatch(r'[\s\d.,)/–-]+',row['text'])):
                    p['role']='unit_price';break
    for d in descriptions:
        rows=d.get('reading_rows',[])
        for ri,row in enumerate(rows):
            if not MONEY.search(row['text']):continue
            previous=' '.join(r['text'] for r in rows[max(0,ri-2):ri])
            for p in prices:
                if intersection(p['box'],row['box'])/max(1,area(p['box']))<.55:continue
                for m in MONEY.finditer(row['text']):
                    val=money_cents(m)
                    if val!=p['value_cents']:continue
                    own=money_role(row['text'],m.start(),m.end())
                    if own=='unit_price' or (own=='unknown' and any(abs(Decimal(str(u['per_unit_cents']))-val)<1 for u in d.get('unit_prices',[]))):p['role']='unit_price'
                    elif re.search(r'ohne\s+(?:\w+\s+){0,2}app',previous+' '+row['text'][:m.start()],re.I):
                        p['role']='sale_price';p['explicit_without_app']=True
                    elif own!='unknown':p['role']=own
    # Source footnotes/conditions stay in the ledger without creating offers.
    for p in prices:
        if any(d['reason']=='advertisement_or_conditions' and
               intersection(p['box'],d['box'])/max(1,area(p['box']))>.75 for d in ignored):
            p['role']='other'
        if any(FOOTER.search(l['text']) and intersection(p['box'],l['box'])/max(1,area(p['box']))>.75 for l in lines):
            p['role']='other'
    # Small higher amounts printed beneath a larger badge are reference-price
    # proposals. App/ordinary pairs keep the ordinary amount as a sale price.
    for p in prices:
        if p['role'] not in ('unknown','sale_price') or p.get('explicit_without_app') or not p['pure']:continue
        b=p['box'];ph=b[3]-b[1]
        mains=[q for q in prices if q is not p and q['pure'] and q['role'] not in ('unit_price','old_price','other')
               and q['value_cents']<p['value_cents'] and ph<(q['box'][3]-q['box'][1])*.65
               and abs(center(b)[0]-center(q['box'])[0])<body*3
               and 0<=b[1]-q['box'][1]<body*5 and distance(b,q['box'])<body*1.5]
        if mains:
            q=min(mains,key=lambda q:distance(b,q['box']))
            p['role']='sale_price' if q['role']=='app_price' else 'old_price'
            p['role_evidence'].append({'method':'local_smaller_higher_badge','price_id':q['id']})


def unit_checks(price, desc):
    checks=[]
    for q in desc['quantities']:
        for u in desc.get('unit_prices',[]):
            if q['unit']!=u.get('unit'):continue
            observed=Decimal(str(u['per_unit_cents']))
            value=Decimal(price['value_cents'])/Decimal(q['amount'])
            rounded=value.quantize(Decimal('1'),rounding=ROUND_HALF_UP)
            checks.append({'quantity':q,'unit_price':u,'calculated_cents':str(rounded),
                           'matches':abs(rounded-observed)<=Decimal('1')})
    return checks


def relationship_score(price, desc, descriptions, page, body):
    b=price['box'];db=desc['box'];w=page['width'];h=page['height']
    dx=max(db[0]-b[2],b[0]-db[2],0)/w
    dy=max(db[1]-b[3],b[1]-db[3],0)/h
    same_column=max(0,min(b[2],db[2])-max(b[0],db[0]))/max(1,min(b[2]-b[0],db[2]-db[0]))
    below=b[1]>=db[1]-body
    # Exact printed text is strongest, including normal and App prices in prose.
    owner=any(r['line_id'] in desc.get('text_ids',[]) or
              (r.get('parent_line_id') in desc.get('text_ids',[])) for r in price['readings'])
    contained=intersection(b,db)/max(1,area(b))>.6
    same_row=[d for d in descriptions if abs(center(d['box'])[1]-center(b)[1])<h*.08]
    sole_row=len(same_row)==1 and same_row[0] is desc
    if sole_row:
        aligned_elsewhere=any(d is not desc and abs(center(d['box'])[1]-center(b)[1])<h*.20 and
                              max(0,min(b[2],d['box'][2])-max(b[0],d['box'][0]))/max(1,min(b[2]-b[0],d['box'][2]-d['box'][0]))>.5
                              for d in descriptions)
        sole_row=not aligned_elsewhere
    if dx>(.62 if sole_row else .43) or dy>.26:
        return None
    checks=unit_checks(price,desc)
    arith=any(c['matches'] for c in checks)
    conflict=bool(checks) and not arith and price['role'] not in ('old_price','bonus','unit_price','app_price')
    score=2.2 - dx*(1 if sole_row else 7) - dy*9 + min(1,desc['ad_strength']*.18) + 2*sole_row
    score+=.7*same_column + .35*below
    if owner or contained:score+=4
    if arith and price['role'] not in ('old_price','bonus'):score+=2.8
    if conflict:score-=1.7
    # Never leap over a different printed ad in the same column.
    between=[]
    for other in descriptions:
        if other is desc:continue
        ob=other['box'];oy=center(ob)[1]
        if min(center(db)[1],center(b)[1])+body<oy<max(center(db)[1],center(b)[1])-body:
            overlap=max(0,min(db[2],ob[2])-max(db[0],ob[0]))/max(1,min(db[2]-db[0],ob[2]-ob[0]))
            if overlap>.55 and other['ad_strength']>=desc['ad_strength']:
                between.append(other['id'])
    score-=2*bool(between)
    # Product words support associations, never count as additional prices.
    shared=[]
    for o in page.get('objects',[]):
        if distance(o['box'],db)<body*2 and distance(o['box'],b)<w*.2:
            common=words(desc['text']) & words(o.get('label_text',''))
            if len(common)>=2:shared+=sorted(common)
    score+=min(.6,len(set(shared))*.15)
    from .graph import container_relation
    container=container_relation(price,desc,page)
    score+=2.5 if container=='same_container' else -9 if container=='different_containers' else 0
    return {'description_id':desc['id'],'score':round(score,4),'unit_checks':checks,
            'inline_text':bool(owner or contained),'same_column':round(same_column,3),
            'blocking_description_ids':between,'arithmetic_match':arith,'arithmetic_conflict':conflict,
            'shared_image_words':sorted(set(shared)),'container_relation':container}


def resolve(prices, descriptions, page, body):
    # Select only already observed numeric alternatives. The local geometry has
    # to identify one ad before its printed arithmetic may resolve missing euros.
    for p in prices:
        if p['role'] in ('unit_price','old_price','other') or len(p['alternatives'])<2:continue
        b=p['box']
        from .graph import container_relation
        local=[d for d in descriptions if container_relation(p,d,page)!='different_containers' and distance(b,d['box'])<page['height']*.20 and
               max(0,min(b[2],d['box'][2])-max(b[0],d['box'][0]))/max(1,min(b[2]-b[0],d['box'][2]-d['box'][0]))>.65]
        above=[d for d in local if d['box'][1]<b[1]]
        if not above:continue
        d=min(above,key=lambda d:distance(b,d['box']))
        valid=[a['value_cents'] for a in p['alternatives'] if any(c['matches'] for c in unit_checks(dict(p,value_cents=a['value_cents']),d))]
        if len(set(valid))==1 and valid[0]!=p['value_cents']:
            p['correction']={'from_cents':p['value_cents'],'to_cents':valid[0],'basis':'recorded_alternative_and_local_unit_price'}
            p['value_cents']=valid[0];p['amount_confirmed']=True;p['amount_conflict']=False
    for p in prices:
        if p['role'] in ('unit_price','deposit','other') or p.get('duplicate_of'):
            continue
        options=[s for d in descriptions if (s:=relationship_score(p,d,descriptions,page,body)) is not None]
        options.sort(key=lambda x:(-x['score'],x['description_id']))
        p['association_options']=options[:4]
        if not options:continue
        best=options[0];margin=best['score']-options[1]['score'] if len(options)>1 else 10
        p['association_margin']=round(margin,4)
        if best['score']>=1.45 and (margin>=.55 or best['inline_text']):
            p['description_id']=best['description_id'];p['unit_checks']=best['unit_checks']
            p['association_confirmed']=(best['inline_text'] or (best['score']>=2.5 and margin>=.75)) and not best['blocking_description_ids'] and best.get('container_relation')!='different_containers'
            p['association_basis']='literal_description_token' if best['inline_text'] else 'page_local_geometry_and_constraints'
            if p['role']=='unknown':p['role']='sale_price'
            if best['arithmetic_match']:
                p['amount_confirmed']=True
            if best['arithmetic_conflict']:
                p['flags'].append('quantity_unit_price_disagreement');p['association_confirmed']=False
    # Reference amounts inherit the measured stack's ad; they must not jump
    # toward an unrelated product whose unit-price arithmetic happens to match.
    byid={p['id']:p for p in prices}
    for p in prices:
        stacks=[e['price_id'] for e in p['role_evidence'] if e.get('method')=='local_smaller_higher_badge']
        if stacks and byid[stacks[0]].get('description_id'):
            q=byid[stacks[0]]
            p['description_id']=q['description_id'];p['association_confirmed']=False;p['stack_owner_proposal']=q['id']
            p['association_basis']='same_measured_price_stack';p['unit_checks']=[]
        if p.get('qualifier')=='ab':
            siblings=[q for q in prices if q is not p and q.get('description_id') and q['role']=='sale_price'
                      and any(o['description_id']==q['description_id'] and o['inline_text'] for o in q.get('association_options',[]))
                      and q['value_cents']==p['value_cents'] and abs(center(q['box'])[1]-center(p['box'])[1])<page['height']*.15]
            owners={q['description_id'] for q in siblings}
            if len(owners)==1:
                p['description_id']=next(iter(owners));p['association_confirmed']=True;p['association_basis']='printed_from_price_and_inline_variant'
    # UVPs and App badges can be far across a photo from their description.
    # Use only an already linked sibling in the same local price stack.
    for p in prices:
        if p.get('description_id') or p['role'] in ('unit_price','deposit','other') or p.get('duplicate_of'):continue
        linked=[q for q in prices if q.get('description_id') and distance(p['box'],q['box'])<body*2.5
                and abs(center(p['box'])[0]-center(q['box'])[0])<body*2]
        owners={q['description_id'] for q in linked}
        if len(owners)==1:
            q=min(linked,key=lambda x:distance(p['box'],x['box']))
            p['description_id']=q['description_id'];p['association_confirmed']=False;p['stack_owner_proposal']=q['id']
            p['association_basis']='local_price_stack';p['unit_checks']=[]
            if p['role']=='unknown':p['role']='sale_price'
    # Repair cents fragments only with local arithmetic and matching printed
    # cents. Arithmetic alone never invents an unobserved badge.
    for p in prices:
        if not p.get('description_id') or p['form']!='whole_euro':continue
        d=next(d for d in descriptions if d['id']==p['description_id'])
        euros=EURO.fullmatch(p['raw'].strip())
        if not euros or int(euros[1])>=100:continue
        candidates=[]
        for q in d['quantities']:
            for u in d.get('unit_prices',[]):
                if q['unit']!=u.get('unit'):continue
                val=int((Decimal(q['amount'])*Decimal(str(u['per_unit_cents']))).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
                if val%100==int(euros[1]) and val!=p['value_cents']:candidates.append(val)
        if len(set(candidates))==1:
            p['arithmetic_proposal_cents']=candidates[0]
            # A proposal stays unresolved until original-image reading agrees.
            p['flags'].append('euro_digits_need_visual_reading')
    for p in prices:
        if p['role']!='sale_price' or not p.get('description_id') or p['form']=='decimal':continue
        # Compact digits are common with superscript cents. Local arithmetic
        # or a second OCR engine is needed before automatic acceptance.
        if any(c['matches'] for c in p.get('unit_checks',[])):
            p['amount_confirmed']=True
    # A row of bonus badges above product photographs has a long vertical gap
    # to the descriptions. Use mutually unique printed columns, rather than
    # letting the nearest legal paragraph collect every bonus amount.
    assignments=[]
    for p in prices:
        if p['role']!='bonus' or p.get('duplicate_of'):continue
        b=p['box'];candidates=[]
        peers=[q for q in prices if q['role']=='bonus' and not q.get('duplicate_of') and abs(center(q['box'])[1]-center(b)[1])<body*2]
        if len(peers)<2:continue
        for d in descriptions:
            db=d['box']
            overlap=max(0,min(b[2],db[2])-max(b[0],db[0]))/max(1,min(b[2]-b[0],db[2]-db[0]))
            if db[1]>b[3] and db[1]-b[3]<page['height']*.26 and overlap>.25 and d['ad_strength']>=2:
                if not any(o is not d and o['box'][1]>b[3] and o['box'][3]<db[1] and
                           max(0,min(b[2],o['box'][2])-max(b[0],o['box'][0]))/max(1,min(b[2]-b[0],o['box'][2]-o['box'][0]))>.5 for o in descriptions):
                    candidates.append(d)
        if len(candidates)==1:assignments.append((p,candidates[0]))
    for p,d in assignments:
        if sum(other['id']==d['id'] for _,other in assignments)==1:
            p['description_id']=d['id'];p['association_confirmed']=True
            p['association_basis']='mutually_unique_bonus_and_printed_article_column'


def validate_vision(prices, descriptions, observations, page):
    """Amount, role and owner each require their own raw evidence."""
    from .graph import container_relation
    events=[];raw={}
    for o in observations:
        if o.get('purpose')=='objects' or o.get('source_sha256')!=page['image'] or o.get('status','observed')!='observed':continue
        if page.get('require_model_revision_verification') and not o.get('identity_verified'):continue
        if o.get('key'):raw.setdefault(o['key'],o)
    for p in prices:
        located=[];token=[]
        for o in raw.values():
            if o.get('purpose')=='amount':
                declared=o.get('roi_kind')=='single_currency_token' and o.get('roi_verified') is True and o.get('token_count')==1
                if p['id'] in o.get('target_ids',[]) and declared:
                    if len(o.get('prices',[]))==1 and not o.get('unclear',False):token.append((o,o['prices'][0]))
                    else:p.setdefault('numeric_contract_warnings',[]).append('ambiguous_or_multi_token_response')
                continue
            for v in o.get('prices',[]):
                b=v.get('box')
                if not b or len(b)!=4:continue
                overlap=intersection(b,p['box'])/max(1,min(area(b),area(p['box'])))
                if overlap<.45 or abs(center(b)[1]-center(p['box'])[1])>max(b[3]-b[1],p['box'][3]-p['box'][1])*.65:continue
                located.append((o,v))
        chosen=token or located
        if not chosen:continue
        def revision(o):
            try:version=tuple(int(n) for n in o.get('evidence_version','0.0.0').split('.'))
            except (TypeError,ValueError):version=(0,0,0)
            return version,o.get('round',0)
        latest={f:max(revision(o) for o,v in chosen if o.get('model_family')==f) for f in {o.get('model_family') for o,v in chosen}}
        chosen=[(o,v) for o,v in chosen if revision(o)==latest[o.get('model_family')]]
        groups=defaultdict(list)
        for o,v in chosen:groups[v['value_cents']].append((o,v))
        val,group=sorted(groups.items(),key=lambda item:(-len({o.get('model_family') for o,v in item[1]}),item[0]))[0]
        fams={o.get('model_family') for o,v in group}-{None}
        dissent={o.get('model_family') for o,v in chosen if v['value_cents']!=val}
        if len(fams)<2 or dissent:
            if dissent:p['amount_conflict']=True
            continue
        if not token and not p['pure'] and val!=p['value_cents']:continue
        literal_fams={r.get('engine') for r in p.get('readings',[]) if r.get('engine') in ('ppocr','tesseract') and r.get('score',0)>=.85 and r.get('form')=='decimal' and r['value_cents']==p['value_cents'] and r.get('counts_as_independent_ocr',True)}
        if val!=p['value_cents'] and len(literal_fams)>=2 and val not in {a['value_cents'] for a in p.get('alternatives',[])}:
            p.setdefault('rejected_vision_conflicts',[]).append({'value_cents':val,'support':[o['key'] for o,v in group],'reason':'conflict_with_two_literal_ocr_families'})
            p['amount_conflict']=True;continue
        if val!=p['value_cents']:events.append({'price_id':p['id'],'old_cents':p['value_cents'],'new_cents':val,'basis':'two_raw_model_families_numeric_only' if token else 'two_raw_model_families_at_location'})
        p['value_cents']=val;p['amount_confirmed']=True;p['amount_conflict']=False
        p['vision_support']=sorted({o['key'] for o,v in group})
        p['amount_basis']='requested_single_token_roi' if token else 'located_two_model_numeric_consensus'
        if token:continue
        roles={v.get('role','unknown') for o,v in group}
        if len(roles)==1 and next(iter(roles)) not in ('unknown','other'):
            role=next(iter(roles))
            if p.get('role_confirmed') and p.get('role')!=role:p['role_conflict']=True
            else:
                p['role']=role;p['role_confirmed']=True;p['role_basis']='two_raw_model_role_readings';p['role_support']=sorted({o['key'] for o,v in group})
        owners=defaultdict(set)
        for o,v in group:
            literal=words(v.get('description',''));options=[]
            for d in descriptions:
                common=literal&words(d['text'])
                if len(common)>=2 and container_relation(p,d,page)!='different_containers':options.append((len(common)/max(1,len(literal)),d['id']))
            options.sort(reverse=True)
            if options and options[0][0]>=.4 and (len(options)==1 or options[0][0]>options[1][0]):owners[options[0][1]].add(o.get('model_family'))
        confirmed=[d for d,f in owners.items() if len(f-{None})>=2]
        if len(confirmed)==1:p['description_id']=confirmed[0];p['association_confirmed']=True;p['association_basis']='two_raw_model_descriptions_and_literal_text'
    return events


def classify_status(p):
    if p.get('duplicate_of'):return 'duplicate'
    if p['role'] in ('unit_price','deposit','other'):
        return 'classified'
    if p['amount_confirmed'] and p.get('description_id') and p.get('association_confirmed') and p['role']!='unknown' and not p['amount_conflict'] and p.get('role_confirmed',False) and not p.get('role_conflict',False):
        return 'auto_validated'
    return 'pending'


def analyse_page(page, baseline, extra_lines=(), vision=()):
    page=copy.deepcopy(page)
    page['objects']=page.get('objects') or []
    body=baseline.get('text_height',40)
    from .textnorm import normalize_lines,assemble_superscripts
    lines=expand_lines(list(baseline['lines'])+assemble_superscripts(normalize_lines(list(extra_lines)),body))
    prices,ignored=inventory(lines,page.get('prices',[]),page['id'],body,page['image'])
    from .textebene import apply_prices,apply_descriptions
    textlayer=apply_prices(prices,lines)
    descriptions,rejected=select_descriptions(page['descriptions'],page,lines)
    descriptions=apply_descriptions(descriptions,rejected,lines,textlayer)
    from .graph import prepare_containers,establish_roles,physical_groups,bind_slots,finish_graph
    prepare_containers(page,baseline,prices,descriptions)
    local_labels(prices,lines,page['width'],body)
    context_roles(prices,descriptions,rejected,lines,body)
    resolve(prices,descriptions,page,body)
    from .assignment import global_assign
    assignment_changes=global_assign(prices,descriptions,page,body)
    establish_roles(prices,body)
    changes=validate_vision(prices,descriptions,vision,page)
    physical=physical_groups(prices,page)
    slots=bind_slots(prices,descriptions,page,body)
    links=finish_graph(page,prices,descriptions,physical,slots)
    rows=[]
    for d in descriptions:
        own=[p for p in prices if p.get('description_id')==d['id'] and not p.get('duplicate_of')]
        row={'id':d['id'],'description_id':d['id'],'text':d['text'],'box':union([d['box']]+[p['box'] for p in own]),
             'without_app':[],'with_app':[],'reference':[],'bonus':[],'unclear':[], 'checks':[],
             'price_ids':[p['id'] for p in own], 'status':'pending','object_ids':[],'possible_object_ids':[],'boundary':'price_text_constraints'}
        for p in own:
            p['status']=classify_status(p)
            key={'sale_price':'without_app','app_price':'with_app','old_price':'reference','bonus':'bonus'}.get(p['role'],'unclear')
            if p['status']!='auto_validated' and not p['original_anchor_ids'] and p['role']!='bonus':key='unclear'
            row[key].append({'price_id':p['id'],'value_cents':p['value_cents'],'raw':p['raw'],'box':p['box'],
                             'role':p['role'],'status':p['status'],'verified':p['status']=='auto_validated',
                             'source':'recorded_ocr_and_constraints','qualifier':None})
        if own and all(p['status']=='auto_validated' for p in own):row['status']='auto_validated'
        if not own:row['checks'].append('description_without_amount')
        row['object_ids']=sorted({link['object_id'] for link in links if link['description_id']==d['id'] and link['status'] in ('supported','spatial')})
        row['possible_object_ids']=sorted({link['object_id'] for link in links if link['description_id']==d['id'] and link['status'] not in ('supported','spatial')})
        boxes=[o['box'] for o in page.get('objects',[]) if o['id'] in row['object_ids']]
        # Zugehöriges Produktbild: Fläche der verknüpften Produktobjekte im Original.
        row['image_box']=union(boxes) if boxes else None
        rows.append(row)
    for row in rows:
        # One purchasing price may be printed twice. Keep both physical
        # occurrences in the ledger while avoiding repeated table values.
        for key in ('without_app','with_app','reference','bonus','unclear'):
            unique={}
            for item in row[key]:
                value=item['value_cents']
                if value not in unique:unique[value]=dict(item,occurrence_ids=[])
                unique[value]['occurrence_ids'].append(item['price_id'])
                if item['status']!='auto_validated':unique[value]['status']=item['status'];unique[value]['verified']=False
            row[key]=list(unique.values())
    for p in prices:p['status']=classify_status(p)
    obligations=[]
    for p in prices:
        reasons=[]
        if p['role'] not in ('unit_price','deposit','other') and not p.get('duplicate_of'):
            if not p['amount_confirmed']:reasons.append('amount_reading')
            if not p.get('description_id'):reasons.append('price_without_description')
            elif not p.get('association_confirmed'):reasons.append('ambiguous_association')
            if p['role']=='unknown' or not p.get('role_confirmed') or p.get('role_conflict'):reasons.append('price_role')
            if p.get('amount_conflict'):reasons.append('conflicting_readings')
        if reasons:obligations.append({'id':p['id'],'kind':'price','box':p['box'],'reasons':reasons})
    for row in rows:
        if not row['price_ids']:obligations.append({'id':row['id'],'kind':'description','box':row['box'],'reasons':['description_without_price']})
    anchors={a['id'] for a in page.get('prices',[]) if a.get('origin')=='large_anchor'}
    retained={x for p in prices for x in p['original_anchor_ids']}
    page['global_assignment_changes']=assignment_changes
    page['textebene']=textlayer
    page.update(prices=prices,descriptions=descriptions,rows=rows,ignored_texts=rejected,
                ignored_numeric_texts=ignored,obligations=obligations,vision_corrections=changes,
                unlinked_prices=[p['id'] for p in prices if p['role'] not in ('unit_price','deposit','other') and not p.get('description_id') and not p.get('duplicate_of')],
                coverage={'price_occurrences':len(prices),'sale_occurrences':sum(p['role'] in ('sale_price','app_price') for p in prices),
                          'auto_validated':sum(p['status']=='auto_validated' for p in prices),
                          'pending':len(obligations),'descriptions':len(descriptions),
                          'original_anchors':len(anchors),'original_anchors_retained':len(anchors & retained),
                          'original_anchors_lost':sorted(anchors-retained),
                          'by_role':dict(Counter(p['role'] for p in prices)),
                          'physical_price_groups':len(physical),'independent_ocr_families':sorted({r['engine'] for p in prices for r in p['readings'] if r['engine'] in ('ppocr','tesseract') and r.get('counts_as_independent_ocr',True) and not r.get('source_raw_key')})})
    return page
