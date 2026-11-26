"""Vergleicht analysis.json mit einer Referenz und ordnet jede Abweichung einer Ursache zu.

Aufruf: python3 pruefstand/auswerten.py <analysis.json> <referenz.json> [--json ausgabe.json]

Die Referenz kann synthetisch (Prüfstand) oder für echte Seiten erstellt sein
(gleiches Format: Seiten -> Angebote mit Region, Preisen samt Rolle und Box).
Gemessen werden die in der Projektübergabe geforderten Größen:
  * Vollständigkeit der sichtbaren Verkaufspreise (inkl. App-Preise)
  * Korrektheit der Produktzuordnungen
  * Korrektheit der Preisrollen und Varianten
  * fehlende Angebote, falsche und doppelte Zuordnungen, Scheinpreise
  * verbleibende offene Befunde und "stille Fehler" (falsch, aber als geprüft markiert)
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

SALE = ('sale_price', 'app_price')
ASSIGNABLE = ('sale_price', 'app_price', 'old_price', 'bonus')


def center(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def inside(point, box, margin=0):
    return box[0] - margin <= point[0] <= box[2] + margin and box[1] - margin <= point[1] <= box[3] + margin


def overlap_small(a, b):
    inter = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    small = max(1, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))
    return inter / small


def match_price(pred, refs):
    """Referenzpreis derselben gedruckten Stelle und desselben Betrags."""
    best = None
    for r in refs:
        if r['value_cents'] != pred['value_cents']:
            continue
        ov = overlap_small(pred['box'], r['box'])
        if ov >= .5 or inside(center(pred['box']), r['box'], 12):
            score = ov
            if best is None or score > best[0]:
                best = (score, r)
    return best[1] if best else None


def offer_of_box(box, offers):
    c = center(box)
    hits = [o for o in offers if inside(c, o['region'])]
    return hits[0] if len(hits) == 1 else None


def evaluate_page(page, ref):
    offers = ref['offers']
    refs = []
    for o in offers:
        for i, p in enumerate(o['prices']):
            refs.append(dict(p, offer_id=o['id'], ref_id=f"{o['id']}-p{i}"))
    preds = [p for p in page['prices'] if not p.get('duplicate_of')]
    desc_offer = {}
    for d in page.get('descriptions', []):
        o = offer_of_box(d['box'], offers)
        desc_offer[d['id']] = o['id'] if o else None
    matched = defaultdict(list)
    errors = []
    phantom = []
    for p in preds:
        r = match_price(p, refs)
        if r is None:
            if p['role'] in SALE + ('unknown',):
                phantom.append(p)
                errors.append({'cause': 'scheinpreis', 'price_id': p['id'], 'value_cents': p['value_cents'],
                               'role': p['role'], 'status': p.get('status'), 'detail': 'Betrag ohne Entsprechung in der Referenz'})
            continue
        matched[r['ref_id']].append((p, r))
    stats = defaultdict(int)
    for r in refs:
        stats['ref_' + r['role']] += 1
        hits = matched.get(r['ref_id'], [])
        if r['role'] in SALE:
            stats['ref_sale_total'] += 1
            if hits:
                stats['ref_sale_found'] += 1
            else:
                errors.append({'cause': 'preis_nicht_erkannt', 'ref_id': r['ref_id'], 'value_cents': r['value_cents'], 'role': r['role'],
                               'offer_id': r['offer_id']})
        if not hits:
            continue
        stats['ref_found_any_role'] += 1
        p = hits[0][0]
        role_ok = bool(p['role'] == r['role'])
        stats['role_checked'] += 1
        stats['role_ok'] += role_ok
        if not role_ok:
            silent = p.get('status') == 'auto_validated'
            stats['role_wrong_validated'] += silent
            errors.append({'cause': 'preisrolle_falsch', 'ref_id': r['ref_id'], 'expected': r['role'], 'got': p['role'],
                           'value_cents': r['value_cents'], 'status': p.get('status'), 'still': silent})
        if len(hits) > 1:
            assigned = [h for h, _ in hits if h.get('description_id')]
            if len(assigned) > 1:
                stats['double_counted'] += 1
                errors.append({'cause': 'doppelt_gezaehlt', 'ref_id': r['ref_id'], 'price_ids': [h['id'] for h, _ in hits]})
        if r['role'] not in ASSIGNABLE:
            continue
        stats['assign_total'] += 1
        desc = p.get('description_id')
        validated = p.get('status') == 'auto_validated'
        if not desc:
            stats['assign_missing'] += 1
            errors.append({'cause': 'ohne_zuordnung', 'ref_id': r['ref_id'], 'value_cents': r['value_cents'], 'offer_id': r['offer_id']})
            continue
        owner = desc_offer.get(desc)
        if owner == r['offer_id']:
            stats['assign_ok'] += 1
            stats['assign_ok_validated'] += validated
        else:
            stats['assign_wrong'] += 1
            stats['assign_wrong_validated'] += validated
            errors.append({'cause': 'falsche_zuordnung', 'ref_id': r['ref_id'], 'value_cents': r['value_cents'],
                           'expected_offer': r['offer_id'], 'got_description': desc, 'got_offer': owner,
                           'validated': validated, 'still': validated})
    # Angebote: Hauptpreis gefunden und richtig zugeordnet.
    for o in offers:
        stats['offers_total'] += 1
        main = [f"{o['id']}-p{i}" for i, p in enumerate(o['prices']) if p['role'] in SALE and not p.get('inline')]
        main = main or [f"{o['id']}-p{i}" for i, p in enumerate(o['prices']) if p['role'] in SALE]
        ok = False
        for ref_id in main:
            for p, r in matched.get(ref_id, []):
                if p.get('description_id') and desc_offer.get(p['description_id']) == o['id']:
                    ok = True
        stats['offers_found'] += ok
        if not ok:
            errors.append({'cause': 'angebot_fehlt', 'offer_id': o['id'], 'title': o['title']})
    # Eine Beschreibung mit Verkaufspreisen mehrerer Referenzangebote.
    by_desc = defaultdict(set)
    for ref_id, hits in matched.items():
        for p, r in hits:
            if p.get('description_id') and r['role'] in SALE:
                by_desc[p['description_id']].add(r['offer_id'])
    for d, owners in by_desc.items():
        if len(owners) > 1:
            stats['description_mixes_offers'] += 1
            errors.append({'cause': 'beschreibung_mischt_angebote', 'description_id': d, 'offers': sorted(owners)})
    # Varianten.
    ref_variants = [(o['id'], v) for o in offers for v in o.get('variants', [])]
    stats['variants_total'] = len(ref_variants)
    pred_variants = [v for g in page.get('variant_groups', []) for v in g['variants']]
    for oid, v in ref_variants:
        key = ''.join(ch for ch in v['label'] if ch.isdigit())
        hit = [pv for pv in pred_variants if pv['sale_price_cents'] == v['sale_cents'] and key and key in ''.join(ch for ch in pv['label'] if ch.isdigit())
               and pv.get('reference_price_cents') == v.get('old_cents')]
        stats['variants_found'] += bool(hit)
        if not hit:
            errors.append({'cause': 'variante_fehlt', 'offer_id': oid, 'label': v['label'], 'sale_cents': v['sale_cents']})
    used = defaultdict(list)
    for v in pred_variants:
        for pid in v.get('sale_price_ids', []):
            used[pid].append(v['id'])
    stats['variant_price_reused'] = sum(len(v) > 1 for v in used.values())
    stats['phantom_prices'] = len(phantom)
    stats['phantom_validated'] = sum(p.get('status') == 'auto_validated' for p in phantom)
    stats['open_findings'] = len(page.get('obligations', []))
    return dict(stats), errors


def summarize(stats):
    s = defaultdict(int)
    for st in stats:
        for k, v in st.items():
            s[k] += v
    pct = lambda a, b: round(100 * a / b, 1) if b else None
    return {
        'sichtbare_verkaufspreise_erkannt': f"{s['ref_sale_found']}/{s['ref_sale_total']}",
        'vollstaendigkeit_verkaufspreise_pct': pct(s['ref_sale_found'], s['ref_sale_total']),
        'angebote_korrekt_gefunden': f"{s['offers_found']}/{s['offers_total']}",
        'angebote_korrekt_pct': pct(s['offers_found'], s['offers_total']),
        'fehlende_angebote': s['offers_total'] - s['offers_found'],
        'zuordnungen_richtig': s['assign_ok'],
        'zuordnungen_falsch': s['assign_wrong'],
        'zuordnungen_fehlend': s['assign_missing'],
        'zuordnung_praezision_pct': pct(s['assign_ok'], s['assign_ok'] + s['assign_wrong']),
        'preisrollen_richtig': f"{s['role_ok']}/{s['role_checked']}",
        'preisrollen_pct': pct(s['role_ok'], s['role_checked']),
        'varianten_erkannt': f"{s['variants_found']}/{s['variants_total']}",
        'doppelt_gezaehlte_preise': s['double_counted'],
        'beschreibungen_mit_fremdpreisen': s['description_mixes_offers'],
        'variantenpreis_mehrfach_genutzt': s['variant_price_reused'],
        'scheinpreise': s['phantom_prices'],
        'offene_befunde': s['open_findings'],
        'automatisch_freigegeben_und_richtig': s['assign_ok_validated'],
        'stille_fehler': s['assign_wrong_validated'] + s['phantom_validated'] + s['role_wrong_validated'],
        'stille_fehler_rolle': s['role_wrong_validated'],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('analysis')
    ap.add_argument('reference')
    ap.add_argument('--json')
    args = ap.parse_args()
    report = json.loads(Path(args.analysis).read_text())
    reference = json.loads(Path(args.reference).read_text())
    all_stats, per_page = [], []
    for page, ref in zip(report['pages'], reference['pages']):
        stats, errors = evaluate_page(page, ref)
        all_stats.append(stats)
        per_page.append({'page': ref['id'], 'retailer': ref['retailer'], 'summary': summarize([stats]), 'errors': errors})
    result = {'synthetic_reference': reference.get('synthetic', False), 'summary': summarize(all_stats), 'pages': per_page,
              'error_causes': dict(sorted(defaultdict(int, {}).items()))}
    causes = defaultdict(int)
    for p in per_page:
        for e in p['errors']:
            causes[e['cause']] += 1
    result['error_causes'] = dict(sorted(causes.items(), key=lambda x: -x[1]))
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(json.dumps({'summary': result['summary'], 'error_causes': result['error_causes']}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
