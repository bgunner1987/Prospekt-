"""Namen vergleichen: Korrespondenten, Dokumenttypen und Tags gegen den Paperless-Katalog.

Alles hier ist reine Textlogik ohne Modellaufruf. Sie entscheidet, ob ein vom Modell
genannter Name einem vorhandenen Eintrag entspricht, und ob ein Name im OCR-Text steht.
"""
import difflib
import re
import unicodedata

# Rechtsformen und Fuellwoerter tragen nichts zur Identitaet bei.
LEGAL = {
    'gmbh', 'mbh', 'ag', 'kg', 'ohg', 'gbr', 'ug', 'ev', 'eg', 'se', 'kgaa', 'co', 'cokg',
    'ltd', 'inc', 'llc', 'plc', 'sa', 'sas', 'srl', 'bv', 'nv', 'ab', 'as', 'aps', 'oy',
    'haftungsbeschraenkt', 'mbb', 'partg', 'partgmbb', 'gesellschaft', 'eingetragener',
    'verein', 'stiftung', 'kdoer', 'aoer',
}
FILLER = {'und', 'der', 'die', 'das', 'des', 'dem', 'den', 'fuer', 'von', 'vom', 'zu', 'zum',
          'zur', 'im', 'in', 'am', 'an', 'auf', 'the', 'of', 'and', 'e', 'v', 'u'}
UMLAUTS = str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'ß': 'ss'})


def fold(text):
    """Kleinschreibung, Umlaute ausgeschrieben, sonstige Akzente entfernt."""
    value = unicodedata.normalize('NFKC', str(text)).casefold().translate(UMLAUTS)
    value = unicodedata.normalize('NFKD', value)
    return ''.join(c for c in value if not unicodedata.combining(c))


def tokens(text):
    return re.findall(r'[a-z0-9]+', fold(text))


def core_tokens(text):
    """Woerter ohne Rechtsform. 'e.V.' und 'GmbH & Co. KG' fallen weg."""
    words = tokens(text)
    joined = ' '.join(words)
    joined = re.sub(r'\bgmbh co kg\b', ' ', joined)
    joined = re.sub(r'\be v\b', ' ', joined)
    return [w for w in joined.split() if w not in LEGAL and w not in FILLER]


def key(text):
    return ''.join(core_tokens(text)) or ''.join(tokens(text))


def plain(text):
    """Vergleichsform fuer exakte Namensgleichheit (Gross/Klein, Leerzeichen, Unicode)."""
    return ' '.join(unicodedata.normalize('NFKC', str(text)).casefold().split())


def _token_close(a, b):
    if a == b:
        return True
    if min(len(a), len(b)) < 5:
        return False
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.85


def _subset(small, large):
    """Jedes Wort aus small kommt (OCR-tolerant) in large vor."""
    return bool(small) and all(any(_token_close(s, l) for l in large) for s in small)


def similarity(a, b):
    """0..1: wie sicher meinen zwei Namen dieselbe Organisation oder Person."""
    ka, kb = key(a), key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    ta, tb = core_tokens(a), core_tokens(b)
    score = difflib.SequenceMatcher(None, ka, kb, autojunk=False).ratio()
    if ta and tb:
        small, large = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        if _subset(small, large):
            # 'Telekom' ~ 'Deutsche Telekom', 'AOK' ~ 'AOK Niedersachsen'.
            # Ein einzelnes sehr kurzes Wort zaehlt nur als Namensanfang.
            prefix = large[:len(small)] == small
            if sum(len(t) for t in small) >= 4 or prefix:
                score = max(score, 0.9)
    return round(score, 3)


def rank(name, rows, minimum=0.6):
    """Katalogeintraege nach Aehnlichkeit, bester zuerst: [(score, row)]."""
    result = []
    for row in rows:
        score = similarity(name, row['name'])
        if score >= minimum:
            result.append((score, row))
    result.sort(key=lambda item: (-item[0], item[1]['name'].casefold(), item[1]['id']))
    return result


MATCH = 0.88
MARGIN = 0.04


def resolve(name, rows):
    """Ergebnis: ('exact'|'match'|'ambiguous'|'none', row_or_None, kandidaten)."""
    if not name or not name.strip():
        return 'none', None, []
    exact = [r for r in rows if plain(r['name']) == plain(name)]
    if len(exact) == 1:
        return 'exact', exact[0], []
    if len(exact) > 1:
        return 'ambiguous', None, exact
    ranked = rank(name, rows)
    strong = [(s, r) for s, r in ranked if s >= MATCH]
    if not strong:
        return 'none', None, [r for s, r in ranked[:5]]
    best = strong[0][0]
    close = [r for s, r in strong if s >= best - MARGIN]
    if len(close) == 1:
        return 'match', close[0], []
    return 'ambiguous', None, close[:6]


class TextIndex:
    """Woerter eines OCR-Textes fuer schnelle, OCR-tolerante Namenssuche."""

    def __init__(self, text):
        self.words = set(tokens(text))
        self.by_prefix = {}
        for word in self.words:
            if len(word) >= 5:
                self.by_prefix.setdefault(word[:2], []).append(word)

    def has(self, word):
        if word in self.words:
            return True
        if len(word) < 5:
            return False
        return any(_token_close(word, other) for other in self.by_prefix.get(word[:2], ()))

    def contains_name(self, name):
        """Steht der Name (ohne Rechtsform) erkennbar im Text?"""
        words = [w for w in core_tokens(name) if len(w) >= 2] or tokens(name)
        if not words:
            return False
        found = sum(1 for w in words if self.has(w))
        if len(words) <= 2:
            return found == len(words)
        return found / len(words) >= 0.7


def mentioned(rows, index, limit=12):
    """Katalogeintraege, deren Name im Text vorkommt (Kandidaten fuer das Modell)."""
    hits = []
    for row in rows:
        words = [w for w in core_tokens(row['name']) if len(w) >= 3]
        if words and all(index.has(w) for w in words):
            hits.append((sum(len(w) for w in words), row))
    hits.sort(key=lambda item: (-item[0], item[1]['name'].casefold()))
    return [row for _, row in hits[:limit]]


def _stem(word):
    word = word.replace('ae', 'a').replace('oe', 'o').replace('ue', 'u')
    for suffix in ('en', 'er', 'e', 'n', 's'):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)]
    return word


def stem_key(text):
    """Grobe Grundform fuer Begriffe: 'Kontoauszuege' = 'Kontoauszug', 'Rechnungen' = 'Rechnung'."""
    return ' '.join(_stem(w) for w in core_tokens(text))


def resolve_term(name, rows, compound=False):
    """Wie resolve, zusaetzlich Plural/Umlaut und optional deutsches Grundwort am Wortende.

    Nur fuer Begriffe (Dokumenttypen, Tags), nicht fuer Namen von Personen oder Firmen.
    """
    status, row, candidates = resolve(name, rows)
    if status != 'none':
        return status, row, candidates
    stem = stem_key(name)
    same = [r for r in rows if stem and stem_key(r['name']) == stem]
    if len(same) == 1:
        return 'match', same[0], []
    if compound:
        # 'Stromrechnung' ist eine 'Rechnung' (das Grundwort steht im Deutschen hinten).
        flat = stem.replace(' ', '')
        tails = [r for r in rows if len(stem_key(r['name']).replace(' ', '')) >= 5
                 and flat.endswith(stem_key(r['name']).replace(' ', ''))]
        if len(tails) == 1:
            return 'match', tails[0], []
    return status, None, candidates


def related(name, rows, limit=6):
    """Eintraege, die womoeglich dieselbe Organisation meinen (vor einer Neuanlage nachfragen)."""
    mine = {w for w in core_tokens(name) if len(w) >= 5}
    hits = []
    for row in rows:
        score = similarity(name, row['name'])
        shared = mine & {w for w in core_tokens(row['name']) if len(w) >= 5}
        if score >= 0.6 or shared:
            hits.append((max(score, 0.5 if shared else 0), row))
    hits.sort(key=lambda item: (-item[0], item[1]['name'].casefold()))
    return [row for _, row in hits[:limit]]
