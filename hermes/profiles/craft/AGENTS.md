<!-- GENERIERT von hermes/scripts/gen-profiles.py — Änderungen werden beim nächsten Lauf überschrieben -->

# Craft – Herdr-Space im general-Profil

## Kontext
Craft-Space innerhalb des general-Profils (eigener Herdr-Workspace
`workspaces/general/craft`, Agent `opencode-craft`, Netz `coder-gen`). Hier
laufen die **Craft-Apps** über das generische **MCP-Gateway auf dem
Carsten-PC** (`http://10.0.0.20:8770/<name>/mcp`): aktuell **FilmCraft** (live
und headless). Weitere Craft-Apps können später als eigene Gateway-Server
dazukommen (neuer `<name>/mcp`-Endpoint am Gateway, dann hier eintragen).

## MCP-Server (session-lokal)
- **filmcraft** (remote) – `http://10.0.0.20:8770/filmcraft/mcp`, Bearer-Token
  aus OpenBao `secret/data/mcp/mcp-gateway` (Feld `token`).
  **Live-Modus** (Bridge zur laufenden App): nur nutzbar, wenn FilmCraft auf
  dem Carsten-PC läuft — Start über Desktop-Shortcut **„FilmCraft (Agent)“**
  oder geplante Aufgabe **„FilmCraft Live“**. Ohne laufende App antwortet der
  Endpoint mit sauberem MCP `isError` („bridge: cannot connect“).
- **filmcraft-headless** (remote) – `http://10.0.0.20:8770/filmcraft-headless/mcp`
  — dasselbe Gateway ohne Bridge; funktioniert immer, auch ohne laufende App.

## MCP-Server (geerbt aus workspace-global.json des general-Profils)
- **ocis** (lokal) – privater Obsidian-Vault (`OCIS_PRIVATE_USER`/`_TOKEN`)
- **pdf** (lokal) – `npx @sylphx/anymd@8.5.1`
- **ssh-mcp** (lokal) – nur Profil `carsten-pc` (Windows-Hinweise im
  general-`AGENTS.md`); für Craft-Aufgaben meist nicht nötig

## OpenBao
Die AppRole des general-Profils `mcp-general` (Policy `mcp-server-general`)
liest zusätzlich `secret/data/mcp/mcp-gateway`. Nicht die gemeinsame
`mcp-server`.

## Richtlinien
- Kein internes VLAN (Krefeld/Kleve) — kein Zugriff
- Keine Secrets, Tokens oder private Keys im Repo
