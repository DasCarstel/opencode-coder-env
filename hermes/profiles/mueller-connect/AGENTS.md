<!-- GENERIERT von hermes/scripts/gen-profiles.py — Änderungen werden beim nächsten Lauf überschrieben -->

# Craft – Herdr-Space im MuellerConnect-Profil (minijob)

## Kontext
Craft-Space innerhalb des MuellerConnect-Profils (eigener Herdr-Workspace
`workspaces/minijob/craft`, Agent `opencode-mc-craft`, Netz `coder-mc`). Hier
laufen die **Craft-Apps** über das generische **MCP-Gateway auf dem
Carsten-PC** (`http://10.0.0.20:8770/<name>/mcp`): aktuell **FilmCraft** (live
und headless). Weitere Craft-Apps können später als eigene Gateway-Server
dazukommen (neuer `<name>/mcp`-Endpoint am Gateway, dann hier eintragen).

## MCP-Server (session-lokal)
- **filmcraft** (remote) – `http://10.0.0.20:8770/filmcraft/mcp`, Bearer-Token
  aus OpenBao `secret/data/mcp/mcp-gateway` (Feld `token`).
  **Live-Modus** (Bridge zur laufenden App): nur nutzbar, wenn FilmCraft auf
  dem Carsten-PC läuft — Start über das Startmenü **„FilmCraft“** /
  **„FilmCraft (Agent)“** (Bridge auf Port 8790). Ohne laufende App antwortet
  der Endpoint mit sauberem MCP `isError` („bridge: cannot connect“).
- **filmcraft-headless** (remote) – `http://10.0.0.20:8770/filmcraft-headless/mcp`
  — dasselbe Gateway ohne Bridge; funktioniert immer, auch ohne laufende App.

## MCP-Server (geerbt aus workspace-global.json des minijob-Profils)
- **ocis** (lokal) – Arbeits-Vault `MuellerConnect`
  (`OCIS_MUELLERCONNECT_USER`/`_TOKEN`)
- **pdf** (lokal) – `npx @sylphx/anymd@8.5.1`
- **ssh-mcp** (lokal) – **exklusiv der Carsten-PC**: `config-general.toml`
  enthält nur Profil `carsten-pc` (Windows, 10.0.0.20, Key
  `/root/.ssh/id_ed25519_mcp_pc` aus OpenBao `secret/data/mcp/ssh-mcp-pc`)
  - Nur für direkte Befehle/SFTP auf dem PC; die Craft-Apps laufen über das
    MCP-Gateway (oben), nicht über ssh-mcp

## OpenBao
Der Token kommt über die **gemeinsame AppRole `mcp-server`** (Policy erlaubt
`secret/data/mcp/*`) — keine eigene Rolle nötig, anders als beim general-Profil
(`mcp-general`).

## Richtlinien
- Nur der Arbeits-Vault `MuellerConnect` — der private Vault ist hier physisch
  nicht erreichbar (getrenntes Token, Hard-Guardrail)
- ssh-mcp nur mit Profil `carsten-pc` — Krefeld/Kleve/TrueNAS sind bewusst
  nicht definiert
- Kein internes VLAN (Krefeld/Kleve) — kein Zugriff
- Keine Secrets, Tokens oder private Keys im Repo
