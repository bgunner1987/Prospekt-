"""Ausgabe im Terminal und ein HTML-Bericht je Lauf zum Nachsehen am Handy."""
import html
import json

ACTIONS = {'behalten': '=', 'setzen': '→', 'neu': '+ neu', 'offen': '?'}


def field_line(label, field, before=''):
    action = field['aktion']
    value = field.get('name') or field.get('wert') or '–'
    mark = ACTIONS.get(action, action)
    text = f'   {label:<14} {mark} {value}'
    if action in ('offen',) or (action == 'behalten' and field.get('ok') is False):
        text += f'   [{field["grund"]}]'
    elif action in ('setzen', 'neu') and field.get('grund'):
        text += f'   ({field["grund"]})'
    return text


def console_plan(doc, plan):
    lines = [f'#{doc["id"]} "{doc.get("title", "")}"']
    lines.append(field_line('Korrespondent', plan['korrespondent']))
    lines.append(field_line('Dokumenttyp', plan['dokumenttyp']))
    date = plan['datum']
    if date['aktion'] == 'setzen':
        lines.append(f'   {"Datum":<14} → {date["wert"]}   ({date["grund"]})')
    elif date['grund'] and 'richtig' not in date['grund']:
        lines.append(f'   {"Datum":<14} = {date["wert"] or "–"}   [{date["grund"]}]')
    if plan['titel']['aktion'] == 'setzen':
        lines.append(f'   {"Titel":<14} → {plan["titel"]["wert"]}')
    tags = plan['tags']
    if tags['hinzu']:
        lines.append(f'   {"Tags":<14} + ' + ', '.join(t['name'] + (' (neu)' if t['neu'] else '') for t in tags['hinzu']))
    for name, reason in tags['verworfen']:
        lines.append(f'   {"":<14} – {name}: {reason}')
    print('\n'.join(lines), flush=True)


OUTCOMES = {'abgelegt': 'abgelegt, Posteingang erledigt', 'pruefen': 'zur Prüfung markiert, bleibt im Posteingang',
            'unveraendert': 'nichts zu ändern', 'uebersprungen': 'zwischenzeitlich geändert, nicht angefasst'}


def console_outcome(plan, outcome, stats):
    text = OUTCOMES.get(outcome) or ('Vorschau: ' + ('würde abgelegt' if plan['vollstaendig'] else 'würde zur Prüfung markiert'))
    extra = f'   ({stats["sekunden"]} s' + (', mit Seitenbild' if stats.get('bild') else '') + ')' if stats else ''
    print(f'   ⇒ {text}{extra}', flush=True)


def _cell(field):
    value = field.get('name') or field.get('wert') or '–'
    cls = {'setzen': 'chg', 'neu': 'new', 'offen': 'open'}.get(field['aktion'], '')
    if field['aktion'] == 'behalten' and field.get('ok') is False:
        cls = 'open'
    tip = html.escape(field.get('grund') or '')
    return f'<td class="{cls}" title="{tip}">{html.escape(str(value))}<small>{tip}</small></td>'


def write(folder, rows, summary, link_base):
    (folder / 'bericht.json').write_text(json.dumps({'zusammenfassung': summary, 'dokumente': rows},
                                                    ensure_ascii=False, indent=2), encoding='utf-8')
    body = []
    for row in rows:
        plan = row.get('plan')
        url = f'{link_base.rstrip("/")}/documents/{row["id"]}/details'
        head = f'<td><a href="{html.escape(url)}">#{row["id"]}</a><small>{html.escape(row.get("titel_vorher", ""))}</small></td>'
        if not plan:
            body.append(f'<tr>{head}<td colspan="6" class="open">{html.escape(row.get("fehler", "Fehler"))}</td></tr>')
            continue
        tags = ', '.join(('+' if t['neu'] else '') + t['name'] for t in plan['tags']['hinzu']) or '–'
        state = html.escape(row['ergebnis'])
        body.append('<tr>' + head + _cell(plan['korrespondent']) + _cell(plan['dokumenttyp'])
                    + _cell(plan['datum']) + _cell(plan['titel'])
                    + f'<td>{html.escape(tags)}</td><td class="{state}">{state}'
                    + f'<small>{html.escape(plan.get("analyse", ""))}</small></td></tr>')
    stats = ' · '.join(f'{k}: {v}' for k, v in summary.items() if not isinstance(v, (dict, list)))
    page = f'''<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Paperless-KI Bericht</title>
<style>
body{{font:14px -apple-system,system-ui,sans-serif;margin:16px;color:#1d1d1f;background:#fff}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ddd;padding:6px;vertical-align:top;text-align:left}}
small{{display:block;color:#777;font-size:11px}}.chg{{background:#eef6ff}}.new{{background:#eefbea}}
.open,.pruefen{{background:#fff4e5}}.abgelegt{{color:#1a7f37}}.uebersprungen{{color:#888}}
.wrap{{overflow-x:auto}}@media (prefers-color-scheme:dark){{body{{background:#111;color:#eee}}
td,th{{border-color:#333}}.chg{{background:#0d2238}}.new{{background:#0f2a12}}.open,.pruefen{{background:#33240a}}}}
</style></head><body><h1>Paperless-KI</h1><p>{html.escape(stats)}</p><div class="wrap"><table>
<tr><th>Dokument</th><th>Korrespondent</th><th>Dokumenttyp</th><th>Datum</th><th>Titel</th><th>Tags</th><th>Ergebnis</th></tr>
{''.join(body)}</table></div></body></html>'''
    (folder / 'bericht.html').write_text(page, encoding='utf-8')
