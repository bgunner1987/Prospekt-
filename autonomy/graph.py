"""Measured relation proposals, separated amount/role/owner evidence, no price gate."""
from .common import area,center,digest,distance,intersection,union


def valid_box(b):
    import math
    return isinstance(b,(tuple,list)) and len(b)==4 and all(type(v) in (int,float) and math.isfinite(v) for v in b) and b[0]<b[2] and b[1]<b[3]


def contained(outer,inner,threshold=.8):
    return valid_box(outer) and valid_box(inner) and intersection(outer,inner)/max(1,area(inner))>=threshold


def prepare_containers(page,baseline,prices,descriptions):
    raw=list(page.get('panels') or [])+list(page.get('page_pattern',{}).get('panel_candidates',[]))+list(baseline.get('page_pattern',{}).get('panel_candidates',[]))
    cards={}
    for proposal in raw:
        b=proposal.get('box')
        if not valid_box(b):continue
        owners=[d['id'] for d in descriptions if contained(b,d['box'],.85)]
        members=[p['id'] for p in prices if contained(b,p['box'],.7)]
        ident=page['id']+'-container-'+digest([round(v,1) for v in b])[:14]
        usable=len(owners)==1 and bool(members) and area(b)<page['width']*page['height']*.8 and proposal.get('rectangularity',1)>=.8
        cards[ident]={'id':ident,'box':list(b),'description_ids':owners,'price_ids':members,'constraint_usable':usable,'source':'cv_panel_proposal','verified_offer_boundary':False}
    page['container_candidates']=list(cards.values())
    for item in list(prices)+list(descriptions)+list(page.get('objects') or []):
        if not valid_box(item.get('box')):continue
        options=[c for c in cards.values() if c['constraint_usable'] and contained(c['box'],item['box'],.75)]
        item['container_id']=min(options,key=lambda c:area(c['box']))['id'] if options else None


def container_relation(price,description,page):
    a=price.get('container_id');b=description.get('container_id')
    if a and a==b:return 'same_container'
    cards={c['id']:c for c in page.get('container_candidates',[])}
    if a in cards and b in cards and intersection(cards[a]['box'],cards[b]['box'])/max(1,min(area(cards[a]['box']),area(cards[b]['box'])))<.08:return 'different_containers'
    return 'unmeasured'


def different_inline_tokens(a,b):
    for x in a.get('readings',[]):
        for y in b.get('readings',[]):
            same=(x.get('line_key') and x.get('line_key')==y.get('line_key')) or (x.get('line_text') and x.get('line_text')==y.get('line_text'))
            if same and x.get('span')!=y.get('span') and max(x.get('amount_count',1),y.get('amount_count',1))>1:return True
    return False


def same_glyph(a,b):
    if a['value_cents']!=b['value_cents'] or different_inline_tokens(a,b):return False
    if a.get('role_confirmed') and b.get('role_confirmed') and a['role']!=b['role']:return False
    if a.get('container_id') and b.get('container_id') and a['container_id']!=b['container_id']:return False
    aa,bb=a['box'],b['box'];overlap=intersection(aa,bb)/max(1,min(area(aa),area(bb)))
    if overlap<.82:return False
    nested=overlap>.95 and max(area(aa),area(bb))/max(1,min(area(aa),area(bb)))>1.8
    return nested or abs(center(aa)[1]-center(bb)[1])<max(min(aa[3]-aa[1],bb[3]-bb[1])*.65,5)


def establish_roles(prices,body):
    for p in prices:
        literal=[r for r in p.get('readings',[]) if r.get('role')==p['role'] and r.get('role') not in ('unknown',None) and r.get('engine') in ('ppocr','tesseract','pdf_text') and r.get('score',0)>=.8]
        labels=[e for e in p.get('role_evidence',[]) if e.get('text') and e.get('line_id')]
        main=p['role']=='sale_price' and (bool(p.get('original_anchor_ids')) or p.get('pure') and p['box'][3]-p['box'][1]>=body*1.7)
        p['role_confirmed']=bool(literal or labels or p.get('explicit_without_app') or main)
        p['role_basis']='literal_price_qualifier' if literal or labels else 'explicit_without_app' if p.get('explicit_without_app') else 'measured_dominant_price_badge' if main else 'unverified_role_proposal'


def physical_groups(prices,page):
    groups=[]
    ranked=sorted([p for p in prices if not p.get('duplicate_of')],key=lambda p:(not bool(p.get('original_anchor_ids')),not any(r.get('engine') in ('ppocr','tesseract','pdf_text') for r in p.get('readings',[])),p['id']))
    for p in ranked:
        # Complete-link avoids transitive merging through a spanning model box.
        compatible=[g for g in groups if all(same_glyph(p,q) for q in g)]
        if compatible:
            g=compatible[0];p['duplicate_of']=g[0]['id'];p['duplicate_basis']='same_physical_glyph_complete_link';g.append(p)
        else:groups.append([p])
    byid={p['id']:p for p in prices}
    for p in prices:
        parent=byid.get(p.get('duplicate_of'));seen=set()
        while parent and parent.get('duplicate_of') in byid and parent['id'] not in seen:
            seen.add(parent['id']);parent=byid[parent['duplicate_of']]
        if parent:
            g=next((g for g in groups if g[0]['id']==parent['id']),None)
            if g is not None and p not in g:g.append(p)
    output=[]
    for g in groups:
        lineage={}
        for p in g:
            for r in p.get('readings',[]):
                engine=r.get('engine','unknown');raw=r.get('source_raw_key')
                kind='model_projection' if raw or engine in ('qwen','gemma') else 'pdf_literal' if engine=='pdf_text' else 'ocr'
                key=raw or r.get('line_key') or r.get('line_id') or digest(r)
                lineage[(kind,key)]={'kind':kind,'key':key,'family':engine,'counts_as_independent_ocr':kind=='ocr' and engine in ('ppocr','tesseract') and r.get('counts_as_independent_ocr',True)}
        ident=page['id']+'-glyph-'+digest(sorted(p['id'] for p in g))[:14]
        for p in g:p['physical_group_id']=ident
        output.append({'id':ident,'representative_id':g[0]['id'],'member_price_ids':[p['id'] for p in g],'box':g[0]['box'],'value_cents':g[0]['value_cents'],'lineage':list(lineage.values())})
    return output


def bind_slots(prices,descriptions,page,body):
    slots=[];bydesc={d['id']:d for d in descriptions}
    mains=[p for p in prices if not p.get('duplicate_of') and p['role'] in ('sale_price','app_price') and p.get('role_confirmed') and p.get('association_confirmed') and p.get('association_basis') not in ('local_price_stack','same_measured_price_stack')]
    for p in prices:
        if p.get('duplicate_of') or not p.get('role_confirmed') or p['role'] not in ('old_price','app_price','sale_price'):continue
        options=[]
        for q in mains:
            if p is q or not q.get('description_id'):continue
            a,b=p['box'],q['box'];overlap=max(0,min(a[2],b[2])-max(a[0],b[0]))/max(1,min(a[2]-a[0],b[2]-b[0]))
            d=bydesc.get(q['description_id'])
            if d is None or distance(a,b)>=body*1.6 or overlap<=.45 or container_relation(p,d,page)=='different_containers':continue
            if p['role']=='sale_price' and q['role']!='app_price':continue
            if p['role']=='old_price' and (p['value_cents']<=q['value_cents'] or a[3]-a[1]>(b[3]-b[1])*.8):continue
            options.append(q)
        if len({q['description_id'] for q in options})==1:
            q=min(options,key=lambda q:distance(p['box'],q['box']))
            p['description_id']=q['description_id'];p['association_confirmed']=True;p['association_basis']='literal_role_and_measured_local_price_slot'
            slots.append({'main_price_id':q['id'],'slot_price_id':p['id'],'role':p['role'],'description_id':q['description_id'],'owner_confirmed':True,'basis':'literal_role_plus_local_slot_geometry'})
    return slots


def finish_graph(page,prices,descriptions,physical,slots):
    from .ledger import words
    objects=page.get('objects') or [];links=[]
    for obj in objects:
        if not valid_box(obj.get('box')):continue
        literal=words(obj.get('label_text',''));options=[]
        for d in descriptions:
            common=literal&words(d['text'])
            if len(common)>=2 and distance(obj['box'],d['box'])<page['height']*.22 and container_relation(obj,d,page)!='different_containers':options.append((len(common)/max(1,len(literal)),d,common))
        options.sort(key=lambda x:(-x[0],x[1]['id']))
        for index,(score,d,common) in enumerate(options):
            unique=index==0 and (len(options)==1 or score>options[1][0])
            peers=[o for o in objects if valid_box(o.get('box')) and intersection(obj['box'],o['box'])/max(1,min(area(obj['box']),area(o['box'])))>.5 and len(words(o.get('label_text',''))&common)>=2 and o.get('identity_verified') and not o.get('unclear',False)]
            fams={o.get('model_family') for o in peers if o.get('model_family')} if obj.get('identity_verified') and not obj.get('unclear',False) else set()
            links.append({'object_id':obj['id'],'description_id':d['id'],'status':'supported' if unique and len(fams)>=2 else 'proposed','shared_literal_words':sorted(common),'source_raw_keys':sorted({o['source_raw_key'] for o in peers if o.get('source_raw_key')}),'model_families':sorted(fams),'amount_confirmed':False,'role_confirmed':False})
    from .assignment import spatial_object_links
    links+=spatial_object_links(dict(page,descriptions=descriptions),links)
    for p in prices:
        d=next((d for d in descriptions if d['id']==p.get('description_id')),None)
        if d and container_relation(p,d,page)=='different_containers':
            p['association_confirmed']=False
            if 'cross_container_association' not in p['flags']:p['flags'].append('cross_container_association')
        if d and not p.get('association_confirmed') and container_relation(p,d,page)=='same_container' and any(l['description_id']==d['id'] and l['status']=='supported' for l in links):
            p['association_confirmed']=True;p['association_basis']='two_object_readings_literal_text_and_same_container'
    page['evidence_graph']={'schema':'amount-role-owner-graph-060','containers':page.get('container_candidates',[]),'physical_price_groups':physical,'price_slots':slots,'object_description_links':links,
        'price_states':[{'price_id':p['id'],'amount':{'value_cents':p['value_cents'],'confirmed':p.get('amount_confirmed',False),'conflict':p.get('amount_conflict',False),'source_raw_keys':p.get('vision_support',[])},'role':{'value':p['role'],'confirmed':p.get('role_confirmed',False),'basis':p.get('role_basis')},'owner':{'description_id':p.get('description_id'),'confirmed':p.get('association_confirmed',False),'basis':p.get('association_basis')},'physical_group_id':p.get('physical_group_id'),'duplicate_of':p.get('duplicate_of')} for p in prices],
        'limitations':['Container sind Vorschläge, keine Ausschlussfilter für Beträge.','Betragsprüfung bestätigt weder Preisrolle noch Besitzer.','Ohne rohe Objektbelege keine bestätigten Bildlinks.']}
    return links
