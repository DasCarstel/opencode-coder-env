# MuellerConnect (minijob) – OpenCode-Projekt

## Kontext
Mini-Job-Workspace (Netz `coder-mc`). Zugriff auf den **Arbeits-Vault
`MuellerConnect`** (oCIS), lokales PDF-Lesen und den **Carsten-PC via
`ssh-mcp`** (exklusiv: nur `carsten-pc`, kein anderes Host-Profil). Kein
internes VLAN (Krefeld/Kleve).

## MCP-Server
- **ocis** (lokal) – Arbeits-Vault `MuellerConnect`
  - Env: `OCIS_MUELLERCONNECT_USER` / `OCIS_MUELLERCONNECT_TOKEN` (aus OpenBao)
- **pdf** (lokal) – `npx @sylphx/anymd@8.5.1`
- **ssh-mcp** (lokal) – **exklusiv der Carsten-PC**: `config-general.toml`
  enthält nur Profil `carsten-pc` (Windows, 10.0.0.20, Key
  `/root/.ssh/id_ed25519_mcp_pc` aus OpenBao `secret/data/mcp/ssh-mcp-pc`)
  - Windows-Shell: PowerShell explizit angeben; kein `privileged-command`

## Richtlinien
- Nur der Arbeits-Vault `MuellerConnect` — der private Vault ist hier physisch
  nicht erreichbar (getrenntes Token, Hard-Guardrail)
- ssh-mcp nur mit Profil `carsten-pc` — Krefeld/Kleve/TrueNAS sind bewusst
  nicht definiert; kein internes VLAN
- Keine Secrets, Tokens oder private Keys im Repo

## Skills
Aus `../../skills/shared` (`create-skill`, `docker-host*`),
`../../skills/minijob` (`obsidian`, Arbeits-Vault, `carsten-pc` für ssh-mcp)
und `../../skills/server`.
