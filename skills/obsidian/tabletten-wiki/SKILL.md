---
name: tabletten-wiki
description: Medikamenten-Katalog im Obsidian-Vault (IDs, MHD, Bestand, To-Go, Archiv). Load before adding or changing any medication note.
license: MIT
---

# Tabletten-Wiki — Medikamenten-Katalog

Bestandskatalog aller Medikamente mit eindeutiger ID, MHD und Bestandsstatus.
Ersetzt die alte Ordnerlogik (`Vorhanden/`, `Nicht-Vorhanden/`) durch Eigenschaften.

## Ort

- Vault: `https://opencloud.mueller-nas.de`, Space **Obsidian**
- `space_id`:
  `a0ca6a90-a365-4782-871e-d44447bbc668$a0ca6a90-a365-4782-871e-d44447bbc668!8da8246b-f611-47ef-a8c7-492c9da42ec6:f9768933-2aea-4be1-8c7d-a8503720ff8f:96000317-21eb-4d83-a194-eb4be145af45`
- Ordner: `/01-Gesundheit/Tabletten-Wiki/` — **alle** Notizen flach darin
- Base: `Tabletten-Wiki.base` (Ansichten: Bestand, To Go, Bald abgelaufen,
  Abgelaufen, Archiv, Katalog, Alles)
- Vorlage: `_Vorlage Medikament.md`
- Werkzeuge: Skill `obsidian` (MCP-Server `ocis`)

## Datenmodell (Frontmatter)

```yaml
id: "Kw"              # 2 Zeichen, eindeutig, nie wiederverwenden
name: "Paracetamol"   # Präparat / Wirkstoff
kategorie: "Tablette" # Tablette | Kapsel | Tropfen | Spray | Salbe/Creme/Gel | Verband
beschwerde: "Kopfschmerzen"
vorhanden: true       # true = im Bestand, false = Archiv
ablaufdatum: 2030-07-01   # immer YYYY-MM-DD, sonst weglassen
tags: [medikament]        # zusätzlich "reise" = erscheint in To Go
id_alt: "M9"              # nur wenn der Code früher anders war
```

- Dateiname: **`<ID> - <Beschwerde>.md`** — der Code steht immer vorne.
- `ablaufdatum` fehlt ganz, wenn kein MHD bekannt ist (nicht als leeren String).
- Beschwerde klein schreiben, keine Umlaut-Ersatzschreibung nötig.

## ID-System

Zwei Zeichen. **Erstes Zeichen = Beschwerde-Kategorie**, zweites Zeichen frei
wählbar (Buchstabe oder Ziffer), solange der Code noch nicht vergeben ist.

| Zeichen | Bedeutung | Beispiele |
|---|---|---|
| `A` | Allergie / Aufstoßen | `Ac` Cetirizin, `Ap` Fenistil, `As` Simeticon |
| `B` | Bauch | `Bm`/`Bk` Buscopan |
| `D` | Durchfall | `Da`, `Df` Loperamid |
| `E` | Erkältung | `Es` Soledum, `Ed` |
| `H` | Husten, Hals, Haut | `H8` Dolo-Dobendan, `Hc` ACC, `Hb` Bromuc |
| `K` | Kopfschmerzen | `K0`/`K7` Ibuprofen, `Kr`/`Ku`/`Kw` Paracetamol |
| `M` | Migräne | `M9` Naratriptan, `Mr`, `Ms` ASS/Aspirin Migräne |
| `N` | Nase | `Nl` Nasenspray AL, `N9`, `Nr` |
| `O` | Ohren (auch Omega 3) | `Os` Otalgan |
| `P` | Pilz, Pflaster, Puder | `Po` Bifon, `Pc` Canesten, `P8` Pflaster |
| `R` | Reizhusten | `R3` Silomat |
| `S` | Schnupfen / Sodbrennen | `Sh` Rennie |
| `V` | Vitamine | `Vy` Mivolis A-Z |
| `W` | Wunden | `W0` octenisept Spray, `Wg` Gel |
| `Z` | Zink, Zugsalbe | `Z9` Zinksalbe, `Zz` Zugsalbe |
| `Ü` | Übelkeit / Reise | `Ü5` Dimenhydrinat |

### Regeln

1. **Ein Code gehört genau einem Präparat — für immer.** Nie wiederverwenden,
   auch nicht nach dem Archivieren.
2. Zwei Packungen desselben Präparats dürfen denselben Code haben (der Code
   identifiziert das Präparat, nicht die Packung). Unterschiedliche Präparate
   mit gleichem Wirkstoff bekommen **verschiedene** Codes.
3. Vor jeder Vergabe: Ansicht `Alles` bzw. alle Dateinamen nach dem Code
   durchsuchen. Doppelte Codes sind der schlimmste Fehler hier, weil die
   Etiketten auf den Packungen sonst mehrdeutig werden.
4. Wird ein Code nachträglich geändert, gehört der alte Wert nach `id_alt` und
   die Datei wird umbenannt.

## Arbeitsabläufe

### Neues Medikament

1. Freien Code nach Kategorie bestimmen (siehe Tabelle), gegen alle IDs prüfen.
2. Notiz anlegen: `<Code> - <Beschwerde>.md` mit dem Frontmatter oben.
3. `vorhanden: true`, `ablaufdatum` aus dem Aufdruck (YYYY-MM-DD).
4. Für Reisebedarf zusätzlich Tag `reise`.
5. Dem Nutzer den Code nennen — er schreibt ihn auf die Packung.

### Bestand prüfen (Kisten durchgehen)

1. Nutzer nennt die Aufdrucke (z. B. „K7", „Bm") und/oder Produktnamen.
2. Notiz nachschlagen, Präparat + MHD + Bestand zurückmelden.
3. Nicht mehr vorhanden → `vorhanden: false` (landet automatisch im Archiv,
   **keine Datei verschieben**).
4. Unbekanntes Präparat → neu anlegen, Code vergeben.

### To-Go-Liste

Tag `reise` in der Notiz setzen/entfernen. Die Ansicht `To Go` in
`Tabletten-Wiki.base` zeigt automatisch alle **vorhandenen** Präparate mit
diesem Tag. Es gibt keine separate Tabelle mehr.

## Fallstricke

- **`.base` ist nicht lesbar:** `ocis_download_file` liefert wegen
  `application/octet-stream` nur einen Platzhalter. Die Datei muss komplett neu
  geschrieben werden — vorher Inhalt/Konzept merken und eine Kopie
  (`Tabletten-Wiki.base.bak-<datum>`) anlegen.
- **Datumsformat:** `2028-09-01T00:00:00.000+02:00` oder `0028-07-01` bricht die
  Bases-Formeln. Immer `YYYY-MM-DD`.
- **Eigenschaftsnamen sind case-sensitiv:** `ablaufdatum`, nicht `Ablaufdatum`.
- **Niemals ohne Rückfrage umstrukturieren.** Der Nutzer hat die IDs auf den
  Packungen stehen; eine automatische Umbenennung macht sie wertlos. Änderungen
  an Codes, Dateinamen oder Feldschema immer erst vorschlagen.
- Jede Änderung an mehreren Notizen zuerst als Tabelle zeigen, dann umsetzen.

## Referenzen

- Vault-Zugriff: Skill `obsidian`
- Base-Syntax: https://help.obsidian.md/bases/syntax
