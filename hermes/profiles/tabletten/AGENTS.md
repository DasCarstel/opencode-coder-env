<!-- GENERIERT von hermes/scripts/gen-profiles.py — Änderungen werden beim nächsten Lauf überschrieben -->

# Tabletten – Herdr-Space im general-Profil

## Kontext
Eigener Space ausschließlich für den Medikamenten-Katalog im privaten
Obsidian-Vault (`/01-Gesundheit/Tabletten-Wiki/`). Kein Infrastruktur-Zugriff,
kein `ssh-mcp`, keine Server-Verwaltung — hier werden nur Medikamente
angelegt, geprüft und gepflegt.

## Pflicht-Skill
Vor jeder Arbeit **`tabletten-wiki`** laden (dort stehen Datenmodell,
ID-System, Buchstaben-Legende und Arbeitsabläufe) und **`obsidian`** für den
Dateizugriff. Der Skill liegt in `skills/tabletten/` und wird ausschließlich
über die session-lokale `opencode.json` dieses Spaces eingebunden — in anderen
Spaces (auch Server Management) ist er bewusst nicht sichtbar.

## MCP-Server
Session-lokal in `opencode.json` festgelegt — bewusst nur zwei:

- **ocis** – privater Obsidian-Vault (`OCIS_PRIVATE_USER`/`_TOKEN`), der
  einzige Zugriff, den dieser Space braucht
- **pdf** – `npx @sylphx/anymd@8.5.1`, für Beipackzettel

Dazu kommt **ssh-mcp** aus der globalen Config des general-Profils
(`config-general.toml`, also ausschließlich `carsten-pc`) — hier nicht nötig,
aber harmlos. **notion und super-productivity sind weg**: die standen in
`workspaces/general/opencode.json` und wurden nur vererbt.

## Lage im Repo
Der Space liegt unter `workspaces/tabletten/` — **neben** dem Profilordner
`workspaces/general/`, nicht darin. Grund: OpenCode mischt die Config aller
Elternverzeichnisse ein; unter `workspaces/general/` würde er notion und
super-productivity erben. Der Start läuft trotzdem im general-Container
(`WS_LIST`-Eintrag `Tabletten:../tabletten`).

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
