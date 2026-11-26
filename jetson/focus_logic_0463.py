"""A blind label reader; Qwen supplies geometry, never its guessed words."""
import io, json, math, re
from common import digest, decode_reply, iou, overlaps
from vision import caption_reply, masks

REVISION = '0.4.6.3'
PER_PAGE = 4
PROMPT = '''Look at the central product package in the image. Transcribe only words
you can actually read ON that package. Ignore flyer headings, prices and nearby
advertising. Do not complete an unreadable brand or invent words. An empty
label_text is better than a guess. product_type is a short visual description,
not a brand guess. scope is single for one product type (including several packs
of that type), multiple for different products, or none when no product is clear.
Set unclear=true for unreadable labels, cut-off packages or ambiguous products.
Return only JSON: {"label_text":"","product_type":"","scope":"single","unclear":true}.
Do not return coordinates.'''
SCHEMA = {'type':'object', 'properties':{
 'label_text':{'type':'string'}, 'product_type':{'type':'string'},
 'scope':{'type':'string','enum':['single','multiple','none']},
 'unclear':{'type':'boolean'}},
 'required':['label_text','product_type','scope','unclear'],
 'additionalProperties':False}
OPTIONS = {'num_ctx':6144,'num_predict':384,'temperature':0,
            'top_p':.9,'repeat_penalty':1.05}
USER_TEXT = 'Read the visible central package. Return the four requested JSON fields.'


def parse_label(raw):
    row = decode_reply(raw)
    if set(row) != set(SCHEMA['required']):
        raise ValueError('Vier vereinbarte Felder erwartet; keine Rahmen oder Zusatzfelder.')
    for key, limit in (('label_text',400), ('product_type',160)):
        if not isinstance(row[key],str) or len(row[key]) > limit:
            raise ValueError('Ungültiger Verpackungstext.')
    if row['scope'] not in ('single','multiple','none') or type(row['unclear']) is not bool:
        raise ValueError('Ungültige Bild- oder Lesbarkeitsangabe.')
    # Never silently turn an empty reading or a collage into a confirmed reading.
    if (row['scope'] != 'single' or not row['label_text'].strip()) and not row['unclear']:
        raise ValueError('Leeres oder mehrdeutiges Bild muss als unklar markiert sein.')
    return row


def key_for(model, image_sha, prompt=PROMPT, schema=SCHEMA, user_text=USER_TEXT):
    return digest(json.dumps({'revision':REVISION,'model_digest':model['digest'],
        'image_sha256':image_sha,'prompt':prompt,'schema':schema,
        'user_text':user_text,'options':OPTIONS},sort_keys=True,ensure_ascii=False).encode())


def words(value):
    return set(re.findall(r'[^\W\d_]{3,}',value.casefold()))


def comparison(reference, reading):
    # Only literal word overlap. This is not a correctness or confidence score.
    if not reading or reading['unclear'] or reading['scope'] != 'single':
        return {'state':'unclear','shared_literal_tokens':[],'verified':False}
    shared=sorted(words(reference) & words(reading['label_text']))
    return {'state':'shared_words_unverified' if shared else 'different_or_no_shared_words',
            'shared_literal_tokens':shared,'verified':False}


def mask_fraction(b, mask_boxes):
    area=(b[2]-b[0])*(b[3]-b[1])
    covered=sum(max(0,min(b[2],m[2])-max(b[0],m[0]))*
                max(0,min(b[3],m[3])-max(b[1],m[1])) for m in mask_boxes)
    return min(1,covered/area)


def near_duplicate(a,b):
    aa=(a[2]-a[0])*(a[3]-a[1]);bb=(b[2]-b[0])*(b[3]-b[1])
    inter=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
    return iou(a,b) >= .48 or (inter/min(aa,bb) >= .82 and min(aa,bb)/max(aa,bb) >= .48)


def candidates(page, qwen_digest):
    """Validate old raw answers, then pick by geometry and resolution only."""
    model=next((m for m in page['models'] if m['name']=='qwen3.5:4b-q4_K_M'),None)
    if not model or model['digest'] != qwen_digest:
        raise ValueError('Qwen-Vergleichsdaten gehören nicht zum gespeicherten Modell.')
    views={v['id']:v for v in page['views']}; rows=[]
    for record in model['captions']:
        if record.get('status') != 'observed':continue
        view=views[record['view_id']]
        checked=caption_reply(record['raw_response'],view)
        if checked != record['reading'] or record['image_sha256'] != view['blind_sha256']:
            raise ValueError('Qwen-Bildbeleg oder Rohantwort wurde verändert.')
        for p in checked['products']:
            b=p['source_box'];w=b[2]-b[0];h=b[3]-b[1]
            if p['cut_off'] or min(w,h)<75 or max(w,h)<180:continue
            if min(b)<0 or b[2]>page['width'] or b[3]>page['height']:continue
            if w*h > .32*page['width']*page['height']:continue
            hidden=mask_fraction(b,page['hidden_advertisement_boxes'])
            if hidden>.28:continue
            # A tighter input generally has more pixels per package. No brand,
            # merchant name, OCR description or expected label is used here.
            scale=min(view['geometry']['scale_xy'])
            quality=min(1,min(w,h)/400)*.35+min(1,scale)*.5+(1-hidden)*.15
            rows.append({'box':b,'qwen':p,'qwen_key':record['key'],
                         'quality':round(quality,5),'mask_fraction':round(hidden,4),
                         'view_id':view['id'],'kind':view['kind']})
    rows.sort(key=lambda x:(-x['quality'],x['qwen']['id']))
    unique=[]
    for row in rows:
        if not any(near_duplicate(row['box'],r['box']) for r in unique):unique.append(row)
    picked=[]
    while unique and len(picked)<PER_PAGE:
        def rank(r):
            x=(r['box'][0]+r['box'][2])/2/page['width']
            y=(r['box'][1]+r['box'][3])/2/page['height']
            distances=[math.hypot(x-(p['box'][0]+p['box'][2])/2/page['width'],
                                  y-(p['box'][1]+p['box'][3])/2/page['height']) for p in picked]
            return r['quality']+(min(distances) if distances else 0)*.55
        best=max(unique,key=rank);picked.append(best);unique.remove(best)
    if len(picked)<PER_PAGE:
        raise ValueError('Weniger als vier vollständige Qwen-Bildvorschläge auf einer Vergleichsseite.')
    return picked


def crop_bytes(original, chosen, hidden):
    from PIL import Image, ImageDraw
    b=chosen['box'];dx=max(10,round((b[2]-b[0])*.06));dy=max(10,round((b[3]-b[1])*.06))
    crop=[max(0,math.floor(b[0])-dx),max(0,math.floor(b[1])-dy),
          min(original.width,math.ceil(b[2])+dx),min(original.height,math.ceil(b[3])+dy)]
    im=original.crop(crop).convert('RGB'); original_size=list(im.size)
    def encode(image):
        # Preserve aspect ratio. Never enlarge and never add a black border.
        scale=min(1,896/max(image.size))
        if scale<1:image=image.resize((max(1,round(image.width*scale)),max(1,round(image.height*scale))),Image.Resampling.LANCZOS)
        stream=io.BytesIO();image.save(stream,'JPEG',quality=96)
        return stream.getvalue(),list(image.size)
    unmasked,size=encode(im)
    draw=ImageDraw.Draw(im)
    for m in hidden:
        if overlaps(crop,m):
            draw.rectangle((max(0,m[0]-crop[0]-3),max(0,m[1]-crop[1]-3),
                min(im.width-1,m[2]-crop[0]+3),min(im.height-1,m[3]-crop[1]+3)),fill='white')
    blind,_=encode(im)
    return unmasked,blind,{'source_box':crop,'source_crop_size':original_size,
                         'model_image_size':size,'upscaled':False,'padding':False}
