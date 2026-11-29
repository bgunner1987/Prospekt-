#!/usr/bin/env python3
"""Bildprüfung der Zuordnung Preis <-> Artikel: Auswahlfragen an Qwen und Gemma (lokal über Ollama).

Der Pi schickt fertige Ausschnitte (Preis oder Beschreibung magenta umrahmt) und je Frage die Antworten aus der
Textebene. Hier wird nur gefragt und protokolliert; entschieden wird auf dem Pi (angebote/bildpruefung.py).
Runde 0: Frage p1 an beide Modelle. Runde 1 (p2 mit verschobener Reihenfolge, n1 Gegenfrage) nur, wo sie das
Ergebnis noch ändern kann: Aufgabe 'einig' -> wenn alle Antworten der Runde 0 der Textebene entsprechen,
'uneinig' -> wenn mindestens eine widerspricht, 'nie' -> nie.
"""
import base64
import contextlib
import json
import time
from pathlib import Path

import handoff as h
import base_worker as base
import worker as lifecycle
from common import atomic, read, digest, decode_reply

APP = Path(__file__).resolve().parent
OUT = h.VAR / 'results'
CACHE = h.VAR / 'checkpoints-zuordnung'
VERSION = '0.9.3'

SYSTEM = {
    'preis': ('You check one advertisement in a German supermarket flyer. In the image, exactly one PRICE is marked '
              'with a thick MAGENTA frame. Decide which of the listed product descriptions this price belongs to. '
              'In flyers a price belongs to the product description in the same box or tile, usually directly beside, '
              'above or below it, and not to a neighbouring product in another box. Picture labels and slogans are not '
              'product descriptions. Answer X if none of the listed descriptions belongs to the marked price or if you '
              'cannot tell. Return JSON only: {"answer": "<letter>"}'),
    'name': ('You check one advertisement in a German supermarket flyer. In the image, exactly one PRODUCT DESCRIPTION '
             'is marked with a thick MAGENTA frame. Decide which of the listed prices is the selling price of this '
             'product: the main price in the same box or tile. Crossed-out old prices, unit prices (per kg or litre) and '
             'prices of neighbouring products are not the answer. Answer X if none of the listed prices belongs to the '
             'marked product or if you cannot tell. Return JSON only: {"answer": "<letter>"}'),
    # Messlauf (0.9.3): freie Antworten, ausgewertet erst auf dem Pi bzw. offline
    'foto': ('Du siehst einen Ausschnitt aus einem deutschen Supermarkt-Prospekt. Aller gedruckte Werbetext ist weiß '
             'abgedeckt. Beschreibe das abgebildete Produkt: Marke, wenn sie auf der Verpackung lesbar ist, und die Art '
             'des Produkts (z. B. "Lindt Schokoladen-Weihnachtsmann", "Rindergulasch, rohes Fleisch", "Duftkerze im Glas"). '
             'Höchstens 10 Wörter, auf Deutsch. Erfinde nichts, was nicht zu sehen ist. Nur JSON: {"antwort": "..."}'),
    'lesen': ('Du siehst einen Ausschnitt aus einem deutschen Supermarkt-Prospekt. Genau ein Preis ist dick MAGENTA '
              'umrahmt. Lies den gedruckten Produktnamen, der zu diesem Preis gehört (die Artikelbeschreibung in derselben '
              'Kachel, meist direkt neben, über oder unter dem Preis, nicht die eines Nachbarprodukts). Gib Marke und '
              'Produktname genau so wieder, wie sie gedruckt sind, höchstens 12 Wörter. Nur JSON: {"antwort": "..."}'),
}
FREE = ('foto', 'lesen')


def question(q):
    if q.get('art') in FREE:
        return 'Was zeigt das Foto?' if q['art'] == 'foto' else 'Welcher Produktname gehört zum magenta umrahmten Preis?'
    head = 'Which description belongs to the price in the magenta frame?' if q['art'] == 'preis' else \
        'Which price belongs to the product in the magenta frame?'
    lines = [f"{o['key']}: {o['text']}" for o in q['optionen']] + ['X: none of these / cannot tell']
    return head + '\nOptions:\n' + '\n'.join(lines) + '\nAnswer with the letter only.'


def schema(q):
    if q.get('art') in FREE:
        return {'type': 'object', 'properties': {'antwort': {'type': 'string', 'maxLength': 160}}, 'required': ['antwort'],
                'additionalProperties': False}
    return {'type': 'object', 'properties': {'answer': {'type': 'string', 'enum': [o['key'] for o in q['optionen']] + ['X']}},
            'required': ['answer'], 'additionalProperties': False}


def parse(raw, q):
    value = decode_reply(raw)
    if q.get('art') in FREE:
        text = value.get('antwort')
        if set(value) != {'antwort'} or not isinstance(text, str) or not text.strip() or len(text) > 300:
            raise ValueError('Ungültige freie Antwort')
        return text.strip()
    answer = value.get('answer')
    if set(value) != {'answer'} or answer not in [o['key'] for o in q['optionen']] + ['X']:
        raise ValueError('Ungültige Auswahlantwort')
    return answer


def ask(state, guard, model, task, q):
    raw_image = (APP / q['bild']).read_bytes()
    if digest(raw_image) != q['sha256']:
        raise ValueError('Ausschnitt verändert')
    system, user = SYSTEM[q['art']], question(q)
    key = digest(json.dumps([VERSION, model['digest'], task['id'], q['id'], q['sha256'], system, user], sort_keys=True).encode())
    path = CACHE / (key + '.json')
    cached = read(path)
    if cached and cached.get('key') == key and cached.get('model_digest') == model['digest']:
        return cached
    base_record = {'key': key, 'aufgabe': task['id'], 'frage': q['id'], 'modell': model['name'], 'model_digest': model['digest'],
                   'bild_sha256': q['sha256'], 'version': VERSION}
    attempts = state.setdefault('attempts_by_key', {})
    if attempts.get(key, 0) >= 2:
        record = dict(base_record, status='invalid_reply', antwort=None, fehler='Zwei unterbrochene Anfragen')
        atomic(path, record)
        return record
    attempts[key] = attempts.get(key, 0) + 1
    h.save(state)
    payload = {'model': model['name'], 'stream': False, 'think': False, 'keep_alive': '5m', 'format': schema(q),
               'messages': [{'role': 'system', 'content': system},
                            {'role': 'user', 'content': user, 'images': [base64.b64encode(raw_image).decode()]}],
               'options': {'num_ctx': 4096, 'num_predict': 80 if q['art'] in FREE else 24, 'temperature': 0, 'top_p': .9}}
    state['current_request'] = {}
    reply, minimum, proof = h.monitored_request(state, guard, 'current_request',
                                                'Bildprüfung · ' + model['name'] + ' · ' + task['id'] + '/' + q['id'], '/api/chat', payload, 900)
    counts = state.setdefault('requests_by_model', {})
    counts[model['name']] = counts.get(model['name'], 0) + 1
    raw = reply.get('message', {}).get('content', '')
    record = dict(base_record, raw_response=raw[:2000], min_available_mib=minimum,
                  stats={k: reply.get(k) for k in ('done_reason', 'total_duration', 'load_duration', 'prompt_eval_count', 'eval_count')})
    try:
        record.update(status='observed', antwort=parse(raw, q))
    except (ValueError, TypeError, KeyError) as exc:
        record.update(status='invalid_reply', antwort=None, fehler=str(exc)[:300])
    atomic(path, record)
    return record


def agreed(task, answers, models):
    """Alle bisherigen Antworten der Runde 0 dieser Zeile (der genannten Modelle) entsprechen der Textebene."""
    expected = {q['id']: q.get('erwartet') for q in task['fragen'] if q['runde'] == 0}
    got = [a for a in answers if a['aufgabe'] == task['id'] and a['frage'] in expected and a['modell'] in models]
    return len(got) == len(expected) * len(models) and all(a['status'] == 'observed' and a['antwort'] == expected[a['frage']] for a in got)


def second_round(task, answers, models):
    expected = {q['id']: q.get('erwartet') for q in task['fragen']}
    first = [q['id'] for q in task['fragen'] if q['runde'] == 0]
    got = [a for a in answers if a['aufgabe'] == task['id'] and a['frage'] in first]
    agree = len(got) == len(first) * len(models) and all(a['status'] == 'observed' and a['antwort'] == expected[a['frage']] for a in got)
    if task['weiter'] == 'einig':
        return agree
    if task['weiter'] == 'uneinig':
        return not agree
    return False


def phase(state, answers):
    """Fortschritt mit gemessener Dauer je Antwort und grober Restzeit (der Bildteil rechnet auf der CPU)."""
    done, total = state['progress']['done'], state['progress']['total']
    times = [a['stats']['total_duration'] / 1e9 for a in answers if (a.get('stats') or {}).get('total_duration')]
    text = f'Bildprüfung · {done}/{total} Antworten'
    if times:
        mean = sum(times[-20:]) / len(times[-20:])
        rest = max(0, total - done) * mean
        state['progress'].update(sekunden_je_antwort=round(mean, 1), restzeit_minuten=round(rest / 60))
        text += f' · {mean:.0f} s je Antwort · noch etwa {rest / 3600:.1f} h (bis zu, Runde 2 nur bei Einigkeit)'
    return text


def publish(state, answers, plan):
    atomic(OUT / 'bericht.json', {'version': VERSION, 'art': 'zuordnung', 'id': state['id'], 'status': state['status'],
                                  'antworten': [{k: a.get(k) for k in ('aufgabe', 'frage', 'modell', 'antwort', 'status', 'fehler', 'stats')}
                                                for a in answers],
                                  'aufgaben': len(plan['tasks']), 'models': state.get('models', []),
                                  'controls': {k: {'status': v.get('status'), 'reading': v.get('reading')} for k, v in state.get('controls', {}).items()},
                                  'requests_by_model': state.get('requests_by_model', {}), 'restoration': state.get('restoration', {})})


def run():
    state = read(h.STATE, {})
    if state.get('status') == 'done':
        return
    guard, control, schedule = h.modules()
    h.CAN_CONTINUE = lambda: schedule.voice_allowed()
    if state.get('restoration', {}).get('needed'):
        h.restore(state, guard, control, schedule)
    stack = contextlib.ExitStack()
    started = time.monotonic()
    plan = read(APP / 'vision-plan.json')
    answers = []
    for path in (OUT, CACHE, h.VAR / 'checkpoints-gemma'):
        path.mkdir(exist_ok=True)
    base.OUT = OUT
    try:
        state.update(status='running', finished=None, error=None, restoration={'needed': False})
        h.save(state, 'Bildprüfung der Zuordnungen vorbereiten')
        if not schedule.voice_allowed() or not control.settings()['enabled']:
            raise lifecycle.Paused(getattr(schedule, 'pause_reason', None) or 'Warten auf freigegebenes Zeitfenster')
        h.voice_precondition(state, guard, control, schedule)
        models = base.prepare_models(state, guard, control, schedule)
        expected = read(APP / 'testplan.json').get('models', {})
        if any(m['digest'].removeprefix('sha256:') != expected.get(m['name']) for m in models):
            raise ValueError('Modellrevision weicht ab')
        h.acquire_gpu(state, guard, control, schedule, stack)
        h.enable_vision_override(state, cpu_encoder=True)
        # Gemma zuerst: doppelt so schnell (gemessen 39 s gegenüber 84 s je Antwort); Qwen fragt dann nur noch Zeilen,
        # denen Gemma zugestimmt hat.
        models = sorted(models, key=lambda m: not m['name'].startswith('gemma'))
        names = [m['name'] for m in models]
        first = [(t, q) for t in plan['tasks'] for q in t['fragen'] if q['runde'] == 0]
        state['progress'] = {'done': 0, 'total': len(first) * len(models), 'total_is_upper_bound': False}
        for rnd in (0, 1):
            later = [(t, q) for t in plan['tasks'] if second_round(t, answers, names) for q in t['fragen'] if q['runde'] == 1]
            if rnd:
                state['progress']['total'] += len(later) * len(models)
            for mi, model in enumerate(models):
                # Runde 0: Das zweite Modell fragt eine hochstufbare Zeile nur, wenn das erste der Textebene zugestimmt hat
                # (sonst ist keine Hochstufung mehr möglich) – spart Jetson-Zeit.
                todo = later if rnd else [(t, q) for t, q in first if mi == 0 or t['weiter'] != 'einig' or agreed(t, answers, names[:mi])]
                if rnd == 0 and mi:
                    state['progress']['total'] -= len(first) - len(todo)
                base.unload_between(state)
                h.MODEL = model['name']
                if rnd == 0:
                    base.CACHE = h.VAR / 'checkpoints-gemma'
                    control_image = base.control_image()
                    checked = base.call(state, guard, model, 'blind', control_image, lifecycle.CONTROL, None, decode_reply)
                    if checked.get('reading', {}).get('digits') != control_image['expected']:
                        raise RuntimeError('Bildkontrolle nicht bestanden: ' + model['name'])
                    state.setdefault('controls', {})[model['name']] = checked
                for t, q in todo:
                    lifecycle.window(schedule, started)
                    record = ask(state, guard, model, t, q)
                    if not any(a['key'] == record['key'] for a in answers):
                        answers.append(record)
                    state['progress']['done'] += 1
                    h.save(state, phase(state, answers))
                    if state['progress']['done'] % 10 == 0:
                        publish(state, answers, plan)
        base.unload_between(state)
        state['status'] = 'observations_complete'
    except (lifecycle.Paused, h.SchedulePause) as exc:
        state.update(status='paused', error=None, pause_reason=str(exc))
    except Exception as exc:
        state.update(status='error', error=str(exc)[:1800])
        h.event(state, 'Angehalten: ' + str(exc)[:700])
    finally:
        try:
            h.restore(state, guard, control, schedule, stack)
        except Exception as exc:
            state['restore_error'] = str(exc)[:1500]
        stack.close()
        state['finished'] = h.now()
        if state.get('restoration', {}).get('needed'):
            state['after_restoration_status'] = state['status']
            state['status'] = 'restoration_pending'
        elif state.get('status') == 'observations_complete':
            state['status'] = 'done'
        h.save(state, 'Bildprüfung abgeschlossen' if state['status'] == 'done' else state.get('pause_reason') or 'Zwischenstand verfügbar')
        publish(state, answers, plan)
