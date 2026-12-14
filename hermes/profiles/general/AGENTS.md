<!-- GENERIERT von hermes/scripts/gen-profiles.py — Änderungen werden beim nächsten Lauf überschrieben -->

# General – OpenCode-Projekt

## Kontext
Allgemeiner Workspace ohne Site-Bezug (Netz `coder-gen`). Zugriff auf **genau
einen** SSH-Host: den **Carsten-PC** (Windows, `10.0.0.20`) über `ssh-mcp` mit der
Config `config-general.toml` (nur Profil `carsten-pc`). Kein Zugriff auf das
Krefeld- oder Kleve-VLAN — deren Profile existieren hier nicht. Dazu der private
Obsidian-Vault (oCIS) und lokales PDF-Lesen.

## MCP-Server
- **ssh-mcp** (lokal, stdio) – ausschließlich der Carsten-PC
  - Config: `/root/.config/ssh-mcp/config-general.toml` (von `startup.sh` erzeugt)
  - Auth: exklusiver ed25519-Key aus OpenBao (`secret/data/mcp/ssh-mcp-pc`) → `/root/.ssh/id_ed25519_mcp_pc`
  - Profil: `carsten-pc` (`10.0.0.20`, User `carst`, `role=admin`, `approvalPolicy=auto`)
  - Windows-Hinweise: kein `sudo` (`privileged-command` unbrauchbar), Shell ist `cmd.exe`
    bzw. PowerShell — POSIX-Helfer (`ls`/`cat`/`grep`) sind unzuverlässig.
- **ocis** (lokal) – privater Obsidian-Vault
  - Env: `OCIS_PRIVATE_USER` / `OCIS_PRIVATE_TOKEN` (aus OpenBao)
- **pdf** (lokal) – `npx @sylphx/anymd@8.5.1`
  - lokales Lesen von PDFs und URLs, kein API-Key
- **super-productivity** (remote, session-lokal in `opencode.json`) – `https://mcp-superproductivity.mueller-nas.de/mcp`
  - Auth: `Authorization: Bearer {env:SP_MCP_TOKEN}` (aus OpenBao
    `secret/data/mcp/super-productivity`, Feld `token`)
  - Todolisten lesen/anlegen; Datenquelle ist die WebDAV-Sync-Datei auf CT 100.
    Siehe Skill `super-productivity` (Backup-/Restore-Regeln!).
- **notion** (remote, session-lokal in `opencode.json`) – `https://mcp.notion.com/mcp`
  - Notions gehosteter MCP (HTTP + **OAuth**), derselbe Server wie in Hermes — 65 Tools
  - Einmalig pro Workspace: `opencode mcp auth notion` (Browser-Flow), Credentials
    landen im persistenten OpenCode-Store (`/root/.local/share/opencode`) und
    überleben Restarts. Abmelden: `opencode mcp logout notion`
  - **Kein** OpenBao-Secret: Auth läuft ausschließlich über OAuth, nicht über einen
    Integration-Token. Die AppRole `mcp-general` bleibt unverändert.
  - Seiten müssen in Notion mit der Integration/Verbindung geteilt sein, sonst
    liefert der Server leere Suchergebnisse

## OpenBao
Eigene, minimal berechtigte AppRole `mcp-general` (Policy `mcp-server-general`) —
liest nur `secret/data/mcp/{github,opencloud-ocis,opencode-go,hermes-opencode-service,ssh-mcp-pc,super-productivity}`.
Nicht die gemeinsame `mcp-server`. Notion wird bewusst nicht über OpenBao
versorgt — der gehostete MCP authentifiziert per OAuth (siehe oben).

## Richtlinien
- ssh-mcp nur mit Profil `carsten-pc`; andere Hosts gibt es hier nicht
- Kein internes VLAN (Krefeld/Kleve) — kein Zugriff
- Keine Secrets, Tokens oder private Keys im Repo

## Skills
Aus `../../skills/shared` (`create-skill`, `docker-host*`), `../../skills/general`
(`carsten-pc`) und `../../skills/obsidian` (`obsidian`). Die `docker-host*`-Skills
bleiben hier ohne Ziel (der Carsten-PC ist kein Docker-Host).
