# Secrets

Alle Zugangsdaten kommen zur Laufzeit aus **OpenBao**; im Repository steht kein
einziger Secret-Wert.

## Fluss

```
Coder-Parameter "openbao_approle_secret_id"  (main.tf, mutable)
  │  injiziert als Env
  ▼
OPENBAO_APPROLE_SECRET_ID  (+ OPENBAO_ROLE_ID = mcp-server)
  │  coder-templates/shared/startup.sh → POST /v1/auth/approle/login
  ▼
kurzlebiger Client-Token (BAO_TOKEN, nur in /etc/opencode.env)
  │  read_secret <pfad> <key> <VAR>  → curl + X-Vault-Token
  ▼
OpenBao KV v2:  secret/data/mcp/*
  ├── export VARIABLE=…           (Shell / start.sh-Phase)
  ├── /etc/opencode.env           (0600, pro Start neu)
  ├── /root/.ssh/id_ed25519_mcp   (statischer ssh-mcp-Key)
  └── opencode service set env …  (EPHEMER → bei jedem Container-Start neu)
       │
       ▼
MCP-Server lesen die Werte aus der Umgebung:  {env:AUTHENTIK_API_KEY}
```

Der Token wird nach dem Secret-Laden nicht weitergegeben; `startup.sh` legt ihn
ausschließlich in `/etc/opencode.env` (Mode 0600) ab.

## Secret-Pfade in OpenBao

| Pfad | Geladene Variablen |
|------|--------------------|
| `secret/data/mcp/homeassistant` | `HA_LLA_TOKEN` (`api_key`) |
| `secret/data/mcp/homeassistant-kleve` | `HA_KLEVE_LLA_TOKEN` (`api_key`) |
| `secret/data/mcp/authentik` | `AUTHENTIK_API_KEY` (`api_key`) |
| `secret/data/mcp/homarr` | `HOMARR_API_KEY` (`api_key`) — Header `ApiKey` für den nativen Homarr-MCP (`/api/mcp`) |
| `secret/data/mcp/grafana` | `GRAFANA_API_KEY` (`api_key`) — muss ein Grafana-**Service-Account-Token** sein (Präfix `glsa_`, Role **Admin** für die Schreib-Tools des mcp-grafana); der Wert wird beim Start per `opencode service set env` als `GRAFANA_API_KEY` an den Service gedrückt |
| `secret/data/mcp/opencloud` | `OPENCLOUD_API_KEY`, `OPENCLOUD_USERNAME` |
| `secret/data/mcp/opencloud-ocis` | `OCIS_PRIVATE_USER/TOKEN`, `OCIS_MUELLERCONNECT_USER/TOKEN` |
| `secret/data/mcp/opencode-go` | `OC_GO_DEFAULT1..4` — `default1`–`default3` sind die Go-Accounts der Hestia-Rotation, `default4` ist ein Reserve-Key (kein Go-Abo) |
| `secret/data/mcp/ssh-mcp` | statischer ed25519-Key → `/root/.ssh/id_ed25519_mcp` |
| `secret/data/mcp/ssh-mcp-pc` | exklusiver ed25519-Key für den Carsten-PC (Windows) → `/root/.ssh/id_ed25519_mcp_pc` (Profile `general` **und** `muellerconnect`/Craft via `config-general.toml`; **nicht** der gemeinsame Key) |
| `secret/data/mcp/ssh-mcp-laptop` | exklusiver ed25519-Key für den Carsten-Laptop (Linux, via Tailscale) → `/root/.ssh/id_ed25519_mcp_laptop`; Felder: `private_key`, `public_key`, `host` (**Tailscale-IP/MagicDNS — Platzhalter, wird manuell gesetzt**, sobald der Laptop erreichbar ist), `user`, `comment`. Das Profil `carsten-laptop` erscheint nur in `config.toml`/`config-full.toml`, wenn `host` gesetzt ist |
| `secret/data/mcp/tailscale` | `TS_AUTHKEY` |
| `secret/data/mcp/unifi` | `password` — lokaler Admin `mcp-svc` am UCG-Ultra (Local Access Only, ohne MFA); wird beim Start als Datei `/root/.config/unifi-mcp/password` (0600) abgelegt und vom `unifi-network-mcp` per `UNIFI_PASSWORD_FILE` gelesen (**nicht** im OpenCode-Service-Env) |
| `secret/data/mcp/mcp-gateway` | `MCP_GATEWAY_TOKEN` (`token`) — Bearer-Token des generischen MCP-Gateways auf dem Carsten-PC (`http://10.0.0.20:8770`, Server `filmcraft`/`filmcraft-headless` im Herdr-Space **Craft** des General-Profils und des MuellerConnect-Profils — MuellerConnect liest ihn über die gemeinsame AppRole `mcp-server`, keine eigene Policy nötig); zusätzliches Feld `filmcraft_control_token` — 64-hex Control-Token für den Live-FilmCraft-Bridge (`filmcraft --control 8790`), wird **nicht** ins Workspace-Env geladen, sondern liegt auf dem PC als `C:\ProgramData\MCP Gateway\filmcraft-control.key` (restriktive ACL) |
| `secret/data/mcp/github` | GitHub-PAT (via `scripts/setup-git-credentials.sh`) |
| `secret/data/mcp/hermes-opencode-service` | `OPENCODE_SERVER_PASSWORD` |
| `secret/data/mcp/super-productivity` | `token` — Bearer-Token des Super-Productivity-MCP (`SP_MCP_TOKEN`), gelesen vom General-Workspace |
| `secret/data/mcp/receipt-wrangler` | `api_key` — API-Key der Receipt-Wrangler-API (Scope Read **und** Write); der MCP-Server sendet ihn als **Rohwert** im `Authorization`-Header (ohne `Bearer`) an `https://bons.mueller-nas.de/api` |
| `secret/data/mcp/bons` | `token` — eingehender Bearer-Token des MCP-Servers `https://mcp-bons.mueller-nas.de/mcp`, den Hermes als `Authorization: Bearer …` sendet (liegt in der Hermes-`config.yaml`, nicht im Repo) |
| `secret/data/mcp/picnic` | `username`, `password`, optional `country_code` (Default `DE`) — Picnic-MCP im Hermes-Container; `hestia/scripts/picnic_env.py` rendert daraus `/opt/data/picnic/.env` |
| `secret/data/mcp/artificialanalysis` | `AA_API_KEY` (Artificial Analysis, **optional** — ohne Key laufen die Benchmarks nur über OpenRouter) |
| `secret/data/mcp/notify` | `NTFY_TOKEN` (`opencode_token`), `url` — Zugang zum ntfy-Hub, siehe [`notifications.md`](notifications.md). **Noch nicht angelegt** (Stand: ntfy ist live, Token liegt in `/etc/docker/ntfy/credentials.env`); bis dahin bleibt das OpenCode-Plugin still |
| `secret/data/uni/fernuni-ocis` | `user`, `token`, `password`, `space_id`, `url` – oCIS App-Token des Service-Accounts `fernuni-obsidian` für den Space „FernUni" (FernUni/Obsidian-Second-Brain) |
| `secret/data/uni/moodle` | `username`, `password`, `base_url` – FernUni-Moodle-Zugang für die Sync-Pipeline (lokaler Login, kein SSO/2FA) |

> **Hinweis zu `opencode-go`:** Der Pfad enthält ausschließlich die drei Keys
> `default1`, `default2`, `default3` (Go-Rotation) und `default4` (Reserve). Das frühere Feld `active` wird weder
> gelesen noch geschrieben — die aktive Konto-Wahl lebt im Repo (siehe unten).

**AppRoles** (Details in [`OPENBAO.md`](../OPENBAO.md)): `mcp-server` für die
Coder-Workspaces (`secret/data/mcp/*` — inklusive `ssh-mcp-pc`, dem exklusiven
Carsten-PC-Key für `general` und `muellerconnect` — und `secret/data/uni/*`
lesen, `ssh/sign/host-access`),
`mcp-general` (Policy `mcp-server-general`) für den General-Workspace — minimal
berechtigt, liest nur `secret/data/mcp/{github,opencloud-ocis,opencode-go,hermes-opencode-service,ssh-mcp-pc,ssh-mcp-laptop,super-productivity,opengym,picnic,yazio,mcp-gateway}` —
`mcp-uni` (Policy `mcp-server-uni`, Role-ID `0727dc69-cf01-014c-d3c5-a907499d0e43`)
für den uni-Workspace — liest `secret/data/uni/*` plus dieselbe mcp-Auswahl wie
`mcp-general` — und `host-access` nur für die SSH-CA-Signierung. Die Host-/SSH-Credentials der
Zielmaschinen selbst sind nicht Teil dieses Flusses; sie liegen in
`authorized_keys` bzw. `TrustedUserCAKeys` auf den Hosts.

## Keine Secrets in

- ❌ Git-Repository (inkl. History — keine Secrets mehr committen, wenn welche drin sind)
- ❌ lokale Dateien außer der bewussten Ausnahme `bootstrap.env` auf dem Docker-Host
- ❌ Shell-History
- ❌ Container-Logs

Ausnahme im Container: `/etc/opencode.env`, `/root/.ssh/*` und
`~/.config/opencode/service.json` — alle mit restriktiven Rechten und alle
ephemer bzw. aus OpenBao befüllt.

## `oc-go`-Helper

`startup.sh` installiert den Helper nach `/usr/local/bin/oc-go`.

| Befehl | Wirkung |
|--------|---------|
| `oc-go list` | zeigt die im Container verfügbaren Keys (`default1..3`) und welcher **lokal** als `OPENCODE_API_KEY` gesetzt ist (nur Key-Länge, nie der Wert) |
| `oc-go use default1\|default2\|default3\|default4` | setzt den Key **in diesem Container**: `.bashrc` (dedupliziert) + OpenCode-Service-Env |

- Die **Keys** kommen aus OpenBao (`secret/data/mcp/opencode-go`).
- Der **aktive Account** kommt aus der SOT `.opencode/hestia-accounts.jsonc`
  (Feld `active`, gepflegt vom Hestia-Panel). `startup.sh` liest dieses Feld
  beim Start und setzt den passenden Key; ohne Repo-Checkout greift `default1`.
- `oc-go use` ist **lokal und temporär** — dauerhaft umschalten nur über das
  Hestia-Panel, damit alle Container synchron bleiben.
- **`oc-go default` existiert nicht.** Der Aufruf bricht mit einer
  entsprechenden Meldung ab.

## Weiterführend

- [`../OPENBAO.md`](../OPENBAO.md) — Policies, AppRoles, Secret-Pfade, SSH-CA,
  Bootstrap (`scripts/bootstrap-hosts.sh`), neues Secret-ID ausstellen
- [`hestia/ci/setup/README.md`](../hestia/ci/setup/README.md) — AppRole und
  GitHub-Secrets für das Hestia-Panel
- [`coder-templates.md`](coder-templates.md) — wo die Env-Injektion und das
  oCIS-Guardrail in `startup.sh` passieren