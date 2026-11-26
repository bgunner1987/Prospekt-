# Datenmodell der Zwischenergebnisse (0.6.0)

Alle Zwischenergebnisse einer Seite stehen in `zustand/analysis.json` unter `pages[i]`.
Jede Entscheidung bleibt auf ihre Rohbelege rückführbar. Neu in 0.6.0 sind `belege`,
`widersprueche`, `global_assignment_changes` und `rows[].image_box`.

## Ebenen

| Ebene | Feld | Inhalt |
| --- | --- | --- |
| Rohlesungen | `prices[].readings[]` | jede OCR-/PDF-/Modelllesung mit Text, Box, Engine, Zeilen-ID, `source_raw_key` bei Bildmodellen |
| Normalisierung | `readings[].ocr_text`, `origin` | Originaltext vor Normalisierung; `assembled_superscript` = aus Euro- und Cent-Glyphen zusammengesetzt |
| Preisstelle | `prices[]` | ein physisches Preisvorkommen: Betrag, Rolle, Box, Besitzer, Status |
| Beschreibung | `descriptions[]` | OCR-Textblock eines Angebots mit Mengen/Grundpreisen |
| Angebotszeile | `rows[]` | Beschreibung + zugeordnete Preise nach Rolle, Objekt-IDs, `image_box` (Produktbildfläche) |
| Varianten | `variant_groups[].variants[]` | eigene Zeile je Variante mit eigenem Verkaufs-/Referenzpreis |
| Objekte | `objects[]` | Produkte/Verpackungen aus den Bildmodellen (Box, Verpackungsaufdruck, Modellfamilie) |
| Belegraph | `evidence_graph` | Container, physische Preisgruppen, Preis-Slots, Objekt-Beschreibungs-Links |
| **Belege** | `belege[]` | einheitliche Entscheidungsdatensätze (siehe unten) |
| **Widersprüche** | `widersprueche[]` | erkannte Unstimmigkeiten mit Erklärung und Nachprüfstrategie |
| Offene Befunde | `obligations[]` | alles, was nicht automatisch bestätigt ist; Grundlage der gezielten Nachprüfung |

## Beleg (`af-belege-1`)

```json
{
  "id": "s3-amount-4cbed119622a6cf7:besitzer",
  "art": "betrag | rolle | besitzer | variante | produktbild",
  "subjekt": "s3-amount-4cbed119622a6cf7",
  "wert": "s3-d06",
  "status": "bestaetigt | vorschlag | widerspruch",
  "grundlage": "global_exclusive_assignment",
  "quellen": ["s3-ppocr-00042", "…"],
  "widersprueche": ["s3-w-1a2b3c4d5e6f"]
}
```

* **betrag**: Wert in Cent. Bestätigt durch eindeutige Dezimallesung, zwei OCR-Familien,
  Rechenprüfung Menge × Grundpreis oder zwei Bildmodellfamilien an derselben Stelle.
* **rolle**: `sale_price`, `app_price`, `old_price`, `unit_price`, `deposit`, `bonus`, `other`, `unknown`.
  Bestätigt durch wörtlichen Hinweis (auch aus getrennt gelesenen Nachbarwörtern), dominantes Preisschild oder zwei Modellfamilien.
* **besitzer**: Beschreibungs-ID. Grundlagen u. a. `literal_description_token` (Preis steht im Beschreibungstext),
  `global_exclusive_assignment` (seitenweit exklusive Zuordnung), `literal_role_and_measured_local_price_slot` (UVP/App-Slot).
  Bestätigt nur bei klarem globalem Abstand (`association_margin` ≥ 0,75) bzw. wörtlicher Verankerung.
* **variante**: Merkmal (z. B. Ø 24 cm) mit eigenem Verkaufs- und Referenzpreis.
* **produktbild**: Objekt ↔ Beschreibung. `supported` = Wortbeleg und zwei Modellfamilien;
  `spatial` (Grundlage `object_above_or_beside_single_description`) = Geometriebeleg.

## Widerspruch

```json
{
  "id": "s8-w-…", "kind": "mehrere_verkaufspreise",
  "text": "Eine Beschreibung besitzt mehrere verschiedene Verkaufspreise ohne erkannte Variantenstruktur.",
  "strategies": ["association", "variant"],
  "price_ids": ["…"], "description_ids": ["…"], "object_ids": [], "box": [x0, y0, x1, y1]
}
```

| Art | Prüft | Nachprüfung |
| --- | --- | --- |
| `mehrere_verkaufspreise` | Beschreibung mit ≥ 2 verschiedenen Verkaufspreisen ohne Varianten/ab-Preis | Zuordnungs-/Variantenansicht |
| `preis_mehrfach_zugeordnet` | gleiche Preisstelle bei zwei Beschreibungen | Ziffernlesung + Zuordnung |
| `streichpreis_nicht_hoeher` | UVP/Streichpreis ≤ Verkaufspreis | Zuordnungsansicht (Rolle) |
| `app_preis_nicht_niedriger` | App-Preis ≥ Normalpreis | Zuordnungsansicht (Rolle) |
| `freier_preis_neben_freier_beschreibung` | Rückwärtsprüfung: Preis ohne Besitzer neben Beschreibung ohne Preis | Zuordnungs- und Objektansicht |
| `preis_ohne_objekt` / `objekt_ohne_preis` | Mengenabgleich Produkte ↔ Preise je Beschreibung (nur mit Objektbelegen) | Objektansicht + Abdeckung |
| `grundpreis_widerspricht_betrag` | Menge × Grundpreis ≠ Verkaufspreis | Ziffernlesung, Detail-OCR |

Ein Widerspruch hebt die automatische Freigabe aller beteiligten Preise auf (`status: pending`).
Er wird nie still aufgelöst. Bleibt er nach allen Verfahren bestehen, wird er als offener Befund exportiert.

## Archiv der Wochenbeschaffung (`zustand/archiv/`)

| Datei | Inhalt |
| --- | --- |
| `index.json` | alle Prospekt-PDFs (SHA-256, Händler, Woche, Seiten, Gültigkeit, Quelle) und Seiten-Fingerabdrücke |
| `<Jahr>-KW<nn>/<HÄNDLER>/<sha16>.pdf` | Originalprospekt unverändert |
| `bilder/<HÄNDLER>/…` | Originalseitenbilder, falls ein Händler nur Bilder anbietet |
| `letzter-abruf.json` | letzter Abruf: jede Anfrage mit Status, Fehler, abgelehnte PDFs mit Grund |
| `abrufprotokoll.json` | Verlauf der Abrufe (max. 200) |
| `../auftraege/<id>.json` | neue, noch nicht erkannte Seiten |
| `../verwendete-seiten.json` | bereits in einem Erkennungslauf verwendete Seiten |
