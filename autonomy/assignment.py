"""Exklusive, seitenweite Preis-Angebots-Zuordnung (Rückwärtsprüfung eingeschlossen).

0.5.9 entschied für jeden Preis einzeln. Dadurch konnte eine Beschreibung ihren
eigenen und den Nachbarpreis erhalten, während die Nachbarbeschreibung leer blieb
(Kartoffel-/Rote-Bete-Fall). Hier werden alle großen Preisschilder einer Seite
gemeinsam zugeordnet:

* jedes Preisschild höchstens einer Beschreibung, jede Beschreibung höchstens
  einem Hauptpreis und höchstens einem App-Preis,
* "nicht zuordnen" ist eine eigene Möglichkeit mit Mindestpunktwert,
* bestätigt wird ein Paar nur, wenn die beste Gesamtlösung ohne dieses Paar
  deutlich schlechter ist (globaler Abstand statt lokaler Abstand).

Textlich verankerte Preise ("je Stück 4.99" in der Beschreibung), Preisstapel
(UVP/ohne App) und Varianten bleiben unverändert und nehmen nicht teil.
"""
from .common import center, distance

UNASSIGNED_SCORE = 1.45
CONFIRM_SCORE = 2.5
CONFIRM_MARGIN = .75
INFEASIBLE = 1e6


def hungarian(cost):
    """Minimale Zuordnung für eine quadratische Kostenmatrix (Kuhn-Munkres, O(n^3))."""
    n = len(cost)
    u, v = [0.0] * (n + 1), [0.0] * (n + 1)
    p, way = [0] * (n + 1), [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [float('inf')] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], float('inf'), 0
            row = cost[i0 - 1]
            for j in range(1, n + 1):
                if not used[j]:
                    cur = row[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    result = [None] * n
    for j in range(1, n + 1):
        if p[j]:
            result[p[j] - 1] = j - 1
    return result


def solve(scores, rows, cols, forbidden=None):
    """Maximiert die Summe der Punktwerte; Zeilen dürfen unzugeordnet bleiben.

    scores: {(row, col): punktwert}. Liefert ({row: col|None}, gesamtpunktwert).
    """
    m, n = len(rows), len(cols)
    size = m + n
    cost = [[0.0] * size for _ in range(size)]
    for i, r in enumerate(rows):
        for j, c in enumerate(cols):
            s = scores.get((r, c))
            cost[i][j] = INFEASIBLE if s is None or (forbidden and (r, c) in forbidden) else -s
        for k in range(m):
            cost[i][n + k] = -UNASSIGNED_SCORE if k == i else INFEASIBLE
    choice = hungarian(cost)
    out, total = {}, 0.0
    for i, r in enumerate(rows):
        j = choice[i]
        if j is not None and j < n and cost[i][j] < INFEASIBLE:
            out[r] = cols[j]
            total += scores[(r, cols[j])]
        else:
            out[r] = None
            total += UNASSIGNED_SCORE
    return out, total


def _participates(p):
    if p.get('duplicate_of') or p['role'] not in ('sale_price', 'app_price', 'unknown'):
        return False
    if not p.get('pure') or p.get('explicit_without_app') or p.get('stack_owner_proposal'):
        return False
    if p.get('association_basis') in ('literal_description_token', 'printed_from_price_and_inline_variant',
                                      'mutually_unique_bonus_and_printed_article_column'):
        return False
    return True


def global_assign(prices, descriptions, page, body):
    from .ledger import relationship_score
    byid = {p['id']: p for p in prices}
    events = []
    for klass in (('sale_price', 'unknown'), ('app_price',)):
        members = [p for p in prices if _participates(p) and p['role'] in klass]
        if not members:
            continue
        # Mehrere Lesungen derselben gedruckten Stelle sind EIN Preisschild. Sie
        # dürfen nicht als zwei Preise um zwei Beschreibungen konkurrieren.
        glyphs = []
        for p in sorted(members, key=lambda p: -(p['box'][2] - p['box'][0]) * (p['box'][3] - p['box'][1])):
            for g in glyphs:
                q = g[0]
                if q['value_cents'] == p['value_cents'] and _overlap_small(q['box'], p['box']) > .5:
                    g.append(p)
                    break
            else:
                glyphs.append([p])
        group_of = {g[0]['id']: g for g in glyphs}
        rows = [g[0]['id'] for g in glyphs]
        cols = [d['id'] for d in descriptions]
        details, scores = {}, {}
        for pid in rows:
            for d in descriptions:
                best_member = None
                for member in group_of[pid]:
                    r = relationship_score(member, d, descriptions, page, body)
                    if r is not None and (best_member is None or r['score'] > best_member['score']):
                        best_member = r
                if best_member is not None:
                    details[(pid, d['id'])] = best_member
                    scores[(pid, d['id'])] = best_member['score']
        best, total = solve(scores, rows, cols)
        margins = {}
        expanded = []
        for pid in rows:
            for member in group_of[pid]:
                expanded.append((member['id'], pid))
        for mid, pid in expanded:
            p = byid[mid]
            chosen = best[pid]
            previous = p.get('description_id')
            if chosen is None:
                if previous:
                    events.append({'price_id': mid, 'from': previous, 'to': None, 'basis': 'global_exclusive_assignment'})
                p['description_id'] = None
                p['association_confirmed'] = False
                p['association_basis'] = 'global_assignment_left_open'
                options = sorted((sc, c) for (r, c), sc in scores.items() if r == pid)
                p['global_assignment'] = {'chosen': None, 'margin': None,
                                          'best_rejected': [{'description_id': c, 'score': round(s, 3)} for s, c in options[-2:]]}
                continue
            if (pid, chosen) not in margins:
                margins[(pid, chosen)] = total - solve(scores, rows, cols, forbidden={(pid, chosen)})[1]
            alt_total = total - margins[(pid, chosen)]
            margin = round(total - alt_total, 4)
            info = details[(pid, chosen)]
            p['description_id'] = chosen
            p['unit_checks'] = info['unit_checks']
            confirmed = ((info['inline_text'] or (info['score'] >= CONFIRM_SCORE and margin >= CONFIRM_MARGIN))
                         and not info['blocking_description_ids'] and info.get('container_relation') != 'different_containers'
                         and not info['arithmetic_conflict'])
            p['association_confirmed'] = confirmed
            p['association_basis'] = 'global_exclusive_assignment'
            p['association_margin'] = margin
            p['global_assignment'] = {'chosen': chosen, 'score': info['score'], 'margin': margin, 'confirmed': confirmed}
            if p['role'] == 'unknown':
                p['role'] = 'sale_price'
            if info['arithmetic_match']:
                p['amount_confirmed'] = True
            if info['arithmetic_conflict'] and 'quantity_unit_price_disagreement' not in p['flags']:
                p['flags'].append('quantity_unit_price_disagreement')
            if len(group_of[pid]) > 1:
                p['same_glyph_readings'] = [m['id'] for m in group_of[pid]]
            if previous != chosen:
                events.append({'price_id': mid, 'from': previous, 'to': chosen, 'basis': 'global_exclusive_assignment', 'margin': margin})
    # Stapelpreise (UVP, "ohne App") folgen ihrem Hauptpreis.
    for p in prices:
        owner = byid.get(p.get('stack_owner_proposal'))
        if owner is not None and p.get('description_id') != owner.get('description_id'):
            p['description_id'] = owner.get('description_id')
            p['association_confirmed'] = False
    return events


# ---------------------------------------------------------------------------
# Widersprüche: jede Art mit Erklärung und den Verfahren, die sie klären können.

STRATEGIES = {
    'mehrere_verkaufspreise': ['association', 'variant'],
    'preis_mehrfach_zugeordnet': ['amount', 'association'],
    'streichpreis_nicht_hoeher': ['association'],
    'app_preis_nicht_niedriger': ['association'],
    'freier_preis_neben_freier_beschreibung': ['association'],
    'preis_ohne_objekt': ['object_scan', 'association'],
    'objekt_ohne_preis': ['object_scan', 'coverage'],
    'grundpreis_widerspricht_betrag': ['amount', 'detail_ocr'],
    'mehrere_app_preise': ['association'],
    'ueberzaehlige_preise_neben_leerer_beschreibung': ['association', 'object_scan'],
}
TEXTS = {
    'mehrere_verkaufspreise': 'Eine Beschreibung besitzt mehrere verschiedene Verkaufspreise ohne erkannte Variantenstruktur.',
    'preis_mehrfach_zugeordnet': 'Dieselbe gedruckte Preisstelle ist mehreren Beschreibungen zugeordnet.',
    'streichpreis_nicht_hoeher': 'Ein Streich-/UVP-Preis ist nicht höher als der Verkaufspreis derselben Beschreibung.',
    'app_preis_nicht_niedriger': 'Ein App-Preis ist nicht niedriger als der Normalpreis derselben Beschreibung.',
    'freier_preis_neben_freier_beschreibung': 'Ein Preis ohne Beschreibung liegt neben einer Beschreibung ohne Preis.',
    'preis_ohne_objekt': 'Im Angebotsbereich stehen mehr Verkaufspreise als erkannte Produkte.',
    'objekt_ohne_preis': 'Im Angebotsbereich stehen mehr unterscheidbare Produkte als Preise, ohne Sorten-/je-Hinweis.',
    'grundpreis_widerspricht_betrag': 'Menge × Grundpreis passt nicht zum zugeordneten Verkaufspreis.',
    'mehrere_app_preise': 'Eine Beschreibung besitzt mehrere verschiedene App-Preise ohne erkannte Variantenstruktur.',
    'ueberzaehlige_preise_neben_leerer_beschreibung': 'Eine Beschreibung ohne Preis liegt neben einer Beschreibung mit überzähligen Preisen (Rückwärtsprüfung).',
}
GROUP_WORDS = ('versch', 'sorten', 'sorte', ' oder ', 'je ', 'auswahl', 'farben', 'motive', 'größen')


def _overlap_small(a, b):
    inter = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    small = max(1, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))
    return inter / small


def _union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def contradictions(page):
    """Prüft die fertige Seite; liefert Widerspruchsliste (wird nicht still aufgelöst)."""
    from .common import digest
    prices = [p for p in page['prices'] if not p.get('duplicate_of')]
    descs = {d['id']: d for d in page['descriptions']}
    variant_ids = {i for g in page.get('variant_groups', []) for v in g['variants'] for i in v['sale_price_ids'] + v['reference_price_ids']}
    starting = {s['price_id'] for g in page.get('variant_groups', []) for s in g.get('starting_prices', [])}
    found = []

    def add(kind, price_ids=(), description_ids=(), object_ids=(), boxes=()):
        ident = page['id'] + '-w-' + digest([kind, sorted(price_ids), sorted(description_ids), sorted(object_ids)])[:12]
        found.append({'id': ident, 'kind': kind, 'text': TEXTS[kind], 'strategies': STRATEGIES[kind],
                      'price_ids': sorted(price_ids), 'description_ids': sorted(description_ids),
                      'object_ids': sorted(object_ids), 'box': _union(list(boxes)) if boxes else None})

    by_desc = {}
    for p in prices:
        if p.get('description_id'):
            by_desc.setdefault(p['description_id'], []).append(p)
    for did, own in by_desc.items():
        sale = [p for p in own if p['role'] == 'sale_price' and p['id'] not in variant_ids and p['id'] not in starting]
        if len({p['value_cents'] for p in sale}) > 1:
            add('mehrere_verkaufspreise', [p['id'] for p in sale], [did], boxes=[p['box'] for p in sale] + ([descs[did]['box']] if did in descs else []))
        app_own = [p for p in own if p['role'] == 'app_price' and p['id'] not in variant_ids]
        if len({p['value_cents'] for p in app_own}) > 1:
            add('mehrere_app_preise', [p['id'] for p in app_own], [did], boxes=[p['box'] for p in app_own] + ([descs[did]['box']] if did in descs else []))
        sale_all = [p for p in own if p['role'] == 'sale_price' and p['id'] not in variant_ids]
        olds = [p for p in own if p['role'] == 'old_price' and p['id'] not in variant_ids]
        apps = [p for p in own if p['role'] == 'app_price']
        if sale_all and olds:
            low = min(p['value_cents'] for p in sale_all)
            bad = [p for p in olds if p['value_cents'] <= low]
            if bad:
                add('streichpreis_nicht_hoeher', [p['id'] for p in bad + sale_all], [did], boxes=[p['box'] for p in bad + sale_all])
        if apps and sale_all:
            normal = max(p['value_cents'] for p in sale_all)
            bad = [p for p in apps if p['value_cents'] >= normal]
            if bad:
                add('app_preis_nicht_niedriger', [p['id'] for p in bad + sale_all], [did], boxes=[p['box'] for p in bad + sale_all])
        for p in own:
            if 'quantity_unit_price_disagreement' in p.get('flags', []):
                add('grundpreis_widerspricht_betrag', [p['id']], [did], boxes=[p['box']])
    # Dieselbe Stelle, gleicher Betrag, verschiedene Besitzer.
    for i, a in enumerate(prices):
        for b in prices[:i]:
            if (a['value_cents'] == b['value_cents'] and a.get('description_id') and b.get('description_id')
                    and a['description_id'] != b['description_id'] and _overlap_small(a['box'], b['box']) > .5):
                add('preis_mehrfach_zugeordnet', [a['id'], b['id']], [a['description_id'], b['description_id']], boxes=[a['box'], b['box']])
    # Rückwärtsprüfung: freier Verkaufspreis neben Beschreibung ohne Preis.
    free_prices = [p for p in prices if p['role'] in ('sale_price', 'app_price', 'unknown') and not p.get('description_id')]
    empty = [d for d in page['descriptions'] if d['id'] not in by_desc]
    h = page['height']
    for p in free_prices:
        near = [d for d in empty if distance(p['box'], d['box']) < h * .18]
        if near:
            d = min(near, key=lambda d: distance(p['box'], d['box']))
            add('freier_preis_neben_freier_beschreibung', [p['id']], [d['id']], boxes=[p['box'], d['box']])
    # Rückwärtsprüfung: leere Beschreibung neben einer Beschreibung mit überzähligen Preisen
    # (zwei verschiedene Verkaufs- oder App-Preise) - typischer Fall "Nachbarpreis übernommen".
    surplus = {}
    for did, own in by_desc.items():
        for role in ('sale_price', 'app_price'):
            vals = [p for p in own if p['role'] == role and p['id'] not in variant_ids and p['id'] not in starting]
            if len({p['value_cents'] for p in vals}) > 1:
                surplus.setdefault(did, []).extend(vals)
    for d in empty:
        near = [did for did in surplus if did in descs and distance(descs[did]['box'], d['box']) < h * .25]
        for did in near:
            add('ueberzaehlige_preise_neben_leerer_beschreibung', [p['id'] for p in surplus[did]], [did, d['id']],
                boxes=[d['box'], descs[did]['box']] + [p['box'] for p in surplus[did]])
    # Mengenabgleich Produkte <-> Preise je Beschreibung (nur mit Objektbelegen).
    links = page.get('evidence_graph', {}).get('object_description_links', [])
    objects = {o['id']: o for o in page.get('objects', [])}
    for did, d in descs.items():
        objs = sorted({l['object_id'] for l in links if l['description_id'] == did and l['status'] in ('supported', 'spatial')})
        if not objs:
            continue
        sale = [p for p in by_desc.get(did, []) if p['role'] in ('sale_price', 'app_price') and p['id'] not in starting]
        values = {p['value_cents'] for p in sale if p['role'] == 'sale_price'}
        grouped = any(w in (' ' + d['text'].casefold() + ' ') for w in GROUP_WORDS) or bool(page.get('variant_groups') and any(g['id'].startswith(did) for g in page['variant_groups']))
        distinct = _distinct_objects([objects[o] for o in objs if o in objects])
        if len(values) > max(1, distinct):
            add('preis_ohne_objekt', [p['id'] for p in sale], [did], objs, boxes=[d['box']] + [p['box'] for p in sale])
        elif distinct > max(1, len(values)) and not grouped:
            add('objekt_ohne_preis', [p['id'] for p in sale], [did], objs, boxes=[d['box']] + [objects[o]['box'] for o in objs if o in objects])
    unique = {}
    for c in found:
        unique.setdefault(c['id'], c)
    return list(unique.values())


def _distinct_objects(objs):
    """Zählt räumlich getrennte Produkte (Doppelmeldungen beider Modelle zählen einmal)."""
    groups = []
    for o in objs:
        for g in groups:
            if _overlap_small(o['box'], g['box']) > .5:
                break
        else:
            groups.append(o)
    return len(groups)


def spatial_object_links(page, links):
    """Ergänzt Objekt-Beschreibungs-Vorschläge aus der Geometrie (Bild über/neben Text).

    0.5.9 verknüpfte Objekte nur bei >= 2 gemeinsamen Wörtern mit dem Werbetext. Die
    Objektabfrage liest aber bewusst nur Verpackungsaufdrucke, die selten zwei Wörter
    mit dem Werbetext teilen. Räumlich: Objekt liegt im selben Angebotskasten oder
    direkt über/neben genau einer Beschreibung, ohne fremde Beschreibung dazwischen.
    Ergebnisstatus 'spatial' (Vorschlag mit Geometriebeleg, kein Wortbeleg).
    """
    from .graph import container_relation, valid_box
    descriptions = page['descriptions']
    existing = {(l['object_id'], l['description_id']) for l in links}
    width, height = page['width'], page['height']
    added = []
    for obj in page.get('objects') or []:
        b = obj.get('box')
        if not valid_box(b) or obj.get('unclear'):
            continue
        options = []
        for d in descriptions:
            rel = container_relation(obj, d, page)
            if rel == 'different_containers':
                continue
            db = d['box']
            xover = max(0, min(b[2], db[2]) - max(b[0], db[0])) / max(1, min(b[2] - b[0], db[2] - db[0]))
            gap = distance(b, db)
            if rel != 'same_container' and (gap > height * .12 or xover < .25):
                continue
            between = [o for o in descriptions if o is not d and center(b)[1] < center(o['box'])[1] < center(db)[1]
                       and max(0, min(b[2], o['box'][2]) - max(b[0], o['box'][0])) > 0]
            if between:
                continue
            cost = gap / height - .5 * xover - (1 if rel == 'same_container' else 0)
            options.append((cost, d['id']))
        options.sort()
        if not options or (len(options) > 1 and options[1][0] - options[0][0] < .03):
            continue
        did = options[0][1]
        if (obj['id'], did) in existing:
            continue
        link = {'object_id': obj['id'], 'description_id': did, 'status': 'spatial', 'shared_literal_words': [],
                'source_raw_keys': [obj['source_raw_key']] if obj.get('source_raw_key') else [],
                'model_families': [obj['model_family']] if obj.get('model_family') else [],
                'amount_confirmed': False, 'role_confirmed': False, 'basis': 'object_above_or_beside_single_description'}
        added.append(link)
        existing.add((obj['id'], did))
    return added


def apply_contradictions(page, found):
    """Widersprüche werden offene Befunde; betroffene Freigaben werden zurückgenommen."""
    page['widersprueche'] = found
    involved = {}
    for c in found:
        for pid in c['price_ids']:
            involved.setdefault(pid, []).append(c['id'])
        page['obligations'].append({'id': c['id'], 'kind': 'contradiction', 'box': c['box'],
                                    'reasons': [c['kind']], 'price_ids': c['price_ids'],
                                    'description_ids': c['description_ids'], 'strategies': c['strategies']})
    for p in page['prices']:
        if p['id'] in involved:
            p['contradiction_ids'] = involved[p['id']]
            if p.get('status') == 'auto_validated':
                p['status'] = 'pending'
    for row in page['rows']:
        changed = False
        for key in ('without_app', 'with_app', 'reference', 'bonus', 'unclear'):
            for item in row.get(key, []):
                ids = item.get('occurrence_ids') or [item.get('price_id')]
                if any(i in involved for i in ids):
                    item['status'] = 'pending'
                    item['verified'] = False
                    changed = True
        if changed:
            row['status'] = 'pending'
            row.setdefault('checks', []).append('contradiction')
