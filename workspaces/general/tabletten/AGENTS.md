# Tabletten – Herdr-Space im general-Profil

## Kontext
Eigener Space ausschließlich für den Medikamenten-Katalog im privaten
Obsidian-Vault (`/01-Gesundheit/Tabletten-Wiki/`). Kein Infrastruktur-Zugriff,
kein `ssh-mcp`, keine Server-Verwaltung — hier werden nur Medikamente
angelegt, geprüft und gepflegt.

## Pflicht-Skill
Vor jeder Arbeit **`tabletten-wiki`** laden (dort stehen Datenmodell,
ID-System, Buchstaben-Legende und Arbeitsabläufe) und **`obsidian`** für den
Dateizugriff. Beide werden über die globale Config des general-Profils
eingebunden (`skills/obsidian`), es braucht keine session-lokale `skills`-Liste.

## Bestand
- Vault: `/01-Gesundheit/Tabletten-Wiki/`, alle Notizen flach im Ordner
- Base: `Tabletten-Wiki.base` mit den Ansichten Bestand, To Go,
  Bald abgelaufen, Abgelaufen, Archiv, Katalog, Alles
- Vorlage: `_Vorlage Medikament.md`

## Richtlinien
- **IDs sind unantastbar.** Der Code steht auf der Packung; wird er geändert,
  zeigt das Etikett auf ein anderes Präparat. Änderungen an Codes oder
  Dateinamen nur nach ausdrücklicher Freigabe, alter Wert gehört nach `id_alt`.
- Bestand ändern heißt `vorhanden: true/false` — niemals Dateien verschieben.
- `ablaufdatum` immer `YYYY-MM-DD`; kein MHD bekannt → Feld weglassen.
- Reisebedarf über Tag `reise`, die Ansicht `To Go` generiert sich selbst.
- Keine Secrets, Tokens oder private Keys im Repo.
