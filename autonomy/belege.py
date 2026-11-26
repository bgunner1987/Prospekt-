"""Einheitliche, nachvollziehbare Belegstruktur für jede Erkennungsentscheidung.

Jede Entscheidung (Betrag, Preisrolle, Besitzer, Variante, Produktbild) wird als
ein Beleg mit derselben Form gespeichert. Beschrieben in docs/DATENMODELL.md.

  {"id", "art", "subjekt", "wert", "status", "grundlage", "quellen", "widersprueche"}

status: "bestaetigt" (Prüfregeln erfüllt), "vorschlag" (Hinweis ohne ausreichende
Bestätigung), "widerspruch" (Teil eines offenen Widerspruchs). Quellen verweisen auf
OCR-Zeilen-IDs, Bildmodell-Rohantworten (source_raw_key) oder Geometrie-Objekte.
"""

SCHEMA = 'af-belege-1'


def _sources(price):
    out = []
    for r in price.get('readings', []):
        ref = r.get('source_raw_key') or r.get('line_id')
        if ref and ref not in out:
            out.append(ref)
    return out[:12]


def attach_evidence(page):
    contradicted = {pid for c in page.get('widersprueche', []) for pid in c['price_ids']}
    by_price = {}
    for c in page.get('widersprueche', []):
        for pid in c['price_ids']:
            by_price.setdefault(pid, []).append(c['id'])
    records = []

    def add(kind, subject, value, confirmed, basis, sources, contradictions=()):
        status = 'widerspruch' if contradictions else 'bestaetigt' if confirmed else 'vorschlag'
        records.append({'id': f'{subject}:{kind}', 'art': kind, 'subjekt': subject, 'wert': value, 'status': status,
                        'grundlage': basis, 'quellen': list(sources), 'widersprueche': list(contradictions)})

    for p in page['prices']:
        if p.get('duplicate_of'):
            continue
        own = by_price.get(p['id'], [])
        add('betrag', p['id'], p['value_cents'], p.get('amount_confirmed', False),
            p.get('amount_basis') or ('ocr_' + p.get('form', 'unknown')), _sources(p) + p.get('vision_support', []), own)
        add('rolle', p['id'], p['role'], p.get('role_confirmed', False), p.get('role_basis') or 'unverified_role_proposal',
            [e.get('line_id') for e in p.get('role_evidence', []) if e.get('line_id')], own)
        if p['role'] in ('unit_price', 'deposit', 'other'):
            continue
        add('besitzer', p['id'], p.get('description_id'), bool(p.get('association_confirmed')) and bool(p.get('description_id')),
            p.get('association_basis') or 'unassigned', [p['description_id']] if p.get('description_id') else [], own)
    for g in page.get('variant_groups', []):
        for v in g['variants']:
            add('variante', v['id'], {'label': v['label'], 'sale_cents': v['sale_price_cents'], 'reference_cents': v['reference_price_cents']},
                v['status'] == 'auto_validated', v.get('validation_method'), v['sale_price_ids'] + v['reference_price_ids'],
                sorted({c for i in v['sale_price_ids'] for c in by_price.get(i, [])}))
    for link in page.get('evidence_graph', {}).get('object_description_links', []):
        add('produktbild', link['object_id'], link['description_id'], link['status'] == 'supported',
            link.get('basis') or ('literal_words_' + link['status']), link.get('source_raw_keys', []))
    page['belege'] = records
    page['belege_schema'] = SCHEMA
    page['belege_summe'] = {s: sum(r['status'] == s for r in records) for s in ('bestaetigt', 'vorschlag', 'widerspruch')}
    page['unresolved_contradicted_prices'] = sorted(contradicted)
    return page
