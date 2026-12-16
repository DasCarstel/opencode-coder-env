# MCP-Server & Skills

## Konfig-Merge: global → Workspace

OpenCode liest die globale Basis und mergt die Workspace-Config darüber. MCP-Server
und Skills werden dabei **nicht** zusammengeführt, sondern **pro Workspace gesetzt**:
was in der Workspace-Config nicht steht, ist für den Agenten nicht sichtbar.

```
coder-templates/infrastructure/config/global-opencode.json   ← Basis (Plugins opencode-model-router + @tarquinen/opencode-dcp, leere mcp.servers)
        +
workspaces/<bereich>/<space>/opencode.json                   ← MCPs + Skills + optional model/small_model
workspaces/<bereich>/workspace-global.json                   ← dito für general / minijob
```

Server-spezifische Details: [workspaces.md](workspaces.md#wie-die-trennung-funktioniert).

## Plugins

Neben den MCP-Servern laden die Container zwei OpenCode-**Plugins** (Eintrag
`plugins` in den globalen Config-Dateien):

| Plugin | Zweck | Version |
|--------|-------|---------|
| `opencode-model-router` | Tier-Routing (`fast`/`medium`/`heavy`), siehe [`hestia.md`](hestia.md) | bare — kein Pin |
| `@tarquinen/opencode-dcp` | **Dynamic Context Pruning** — kompaktiert den Kontext automatisch bei Token-Schwellenwerten | gepinnt über `DCP_VERSION` (`versions.env`) |

### `@tarquinen/opencode-dcp` (Dynamic Context Pruning)

Ergänzt OpenCodes native Kompaktierung um eine schwellenwertbasierte, fein
steuerbare Variante: ab `compress.minContextLimit` werden Kompaktierungs-Hinweise
aktiv, ab `compress.maxContextLimit` verstärkt; zusätzlich räumen die Strategien
`deduplication` und `purgeErrors` veraltete Tool-Ausgaben auf.

- **Konfiguration (SOT):** `.opencode/dcp.jsonc` im Repo-Root. `startup.sh` kopiert
  sie nach `/root/.config/opencode/dcp.jsonc` (global). DCP liest die Datei global
  **und** projektlokal (`.opencode/`) — beide liegen identisch vor, das
  Projekt-File wird per cwd-Suche nach oben gefunden.
- **Version:** `DCP_VERSION` in `versions.env` ist die einzige Wahrheit. Wichtig:
  ein **blanker** Plugin-Name würde von OpenCode selbst als `@latest` aufgelöst und
  aus dem eigenen Cache geladen — deshalb pinnt `startup.sh` den Spec nach dem
  Config-Copy auf `@tarquinen/opencode-dcp@${DCP_VERSION}`. `autoUpdate` steht in
  `dcp.jsonc` auf `false`, damit das Plugin sich nicht selbst aktualisiert.
- **Steuerung:** Aktiv-Schalter, Schwellenwerte und Presets (`light` 250k/150k,
  `moderate` 175k/100k, `max` 100k/50k) über das Hestia-Panel
  (`GET /api/dcp`, `POST /api/dcp/settings` → SOT-Commit + Rollout).
- **Prüfung:** `hestia/ci/validate.py` validiert JSONC + Schwellenwerte (Typ,
  `max ≥ min`); `scripts/check-updates.sh` meldet Drift gegen npm `latest`.

## MCP-Server im Überblick

| Server | Typ | Herkunft | Env / Auth | Verfügbar in |
|--------|-----|----------|------------|--------------|
| `homeassistant` | remote | `https://intern-homeassistant.mueller-nas.de/api/mcp` | `Authorization: Bearer {env:HA_LLA_TOKEN}` | homeassistant |
| `homeassistant-kleve` | remote | `http://192.168.178.52:8123/api/mcp` | `Authorization: Bearer {env:HA_KLEVE_LLA_TOKEN}` | cleve |
| `homarr` | remote | `https://homarr.mueller-nas.de/api/mcp` (Homarr, nativer MCP v2) | `ApiKey: {env:HOMARR_API_KEY}` (OpenBao `secret/data/mcp/homarr`) | server-management |
| `grafana` | local | offizieller `grafana/mcp-grafana` (Binary `/root/.local/bin/mcp-grafana`, Pin `GRAFANA_MCP_VERSION`) | `GRAFANA_URL`, `GRAFANA_SERVICE_ACCOUNT_TOKEN` ← `{env:GRAFANA_API_KEY}` (OpenBao `secret/data/mcp/grafana`) | grafana |
| `ocis` | local | `owncloud/ocis-mcp-server` v1.1.0 (Binary `/root/.local/bin/ocis-mcp-server`) | `OCIS_MCP_OCIS_URL`, `OCIS_MCP_APP_TOKEN_USER`, `OCIS_MCP_APP_TOKEN_VALUE` | server-management, homeassistant, svelte, general, minijob |
| `authentik` | local (via `uvx`) | Community-MCP `nikitatsym/authentik-mcp` | `AUTHENTIK_URL`, `AUTHENTIK_TOKEN` | server-management, svelte |
| `svelte` | remote | `https://mcp.svelte.dev/mcp` | – | svelte |
| `pdf` | local | `npx -y @sylphx/anymd@8.5.1` | – | general, minijob |
| `ssh-mcp` | local (stdio) | `ssh-mcp` v2.18.0, eigener Container-Pfad | statischer ed25519-Key aus OpenBao | server-management, homeassistant, svelte (**config-full**), cleve (**config-cleve**), general + minijob (**config-general**, nur Carsten-PC) |
| `super-productivity` | remote | `https://mcp-superproductivity.mueller-nas.de/mcp` — `ghcr.io/samuelb/superproductivity-sync-mcp:0.2.0` auf CT 100 (liest/schreibt die WebDAV-Sync-Datei) | `Authorization: Bearer {env:SP_MCP_TOKEN}` (OpenBao `secret/data/mcp/super-productivity`) | Hermes (manuell in `config.yaml`) |
| `notion` | remote | `https://mcp.notion.com/mcp` — Notions gehosteter MCP (65 Tools) | OAuth (kein OpenBao-Secret) | Hermes (manuell in `config.yaml`) |
| `spotify` | local (stdio) | `marcelmarais/spotify-mcp-server`, gebaut aus gepinntem Commit im Hermes-Dockerfile (`/opt/spotify-mcp/build/index.js`, Node 26.12.1 unter `/opt/node`) | Client-ID/Secret in OpenBao `secret/data/mcp/spotify` → gerendert nach `/opt/data/spotify/spotify-config.json` (`hestia/scripts/spotify_config.py`); OAuth-Refresh-Token hält der Server (der Server liest bewusst keine Env-Vars) | Hermes (manuell in `config.yaml`) |
| `picnic` | local (stdio) | `ivo-toby/mcp-picnic` v1.15.1, global im Hermes-Image; gestartet über `/opt/data/picnic/run.sh` | `PICNIC_USERNAME`/`PICNIC_PASSWORD` aus OpenBao `secret/data/mcp/picnic` → gerendert nach `/opt/data/picnic/.env` (`hestia/scripts/picnic_env.py`); Session-/Device-Datei im selben Volume | Hermes, **nur Default-Profil** (manuell in `config.yaml`) — nicht Profil `kleve` |
| `bons` | remote | `https://mcp-bons.mueller-nas.de/mcp` — eigener Container `receipt-wrangler-mcp:0.1.2` auf CT 100 (kuratierter Wrapper um die Receipt-Wrangler-API, 7 Tools) | `Authorization: Bearer {env:BONS_MCP_TOKEN}` (OpenBao `secret/data/mcp/bons`) | Hermes (manuell in `config.yaml`) |
| `filmcraft` | remote | `http://10.0.0.20:8770/filmcraft/mcp` — generisches MCP-Gateway auf dem Carsten-PC. **Live-Modus** (Bridge zur laufenden App): nur nutzbar, wenn FilmCraft per `filmcraft.exe --control 8790` läuft — Start über `C:\ProgramData\MCP Gateway\start-filmcraft-live.ps1` / Desktop-Shortcut „FilmCraft (Agent)“ bzw. geplante Aufgabe „FilmCraft Live“ (lädt `FILMCRAFT_CONTROL_TOKEN` aus `filmcraft-control.key`, identisches 64-hex-Token wie `filmcraft_control_token` in OpenBao `secret/data/mcp/mcp-gateway`); ohne laufende App antwortet der Endpoint mit sauberem MCP `isError` („bridge: cannot connect“). **Headless-Modus** (`filmcraft-headless/mcp`, `mcp` ohne `--bridge`) funktioniert immer ohne laufende App | `Authorization: Bearer {env:MCP_GATEWAY_TOKEN}` (OpenBao `secret/data/mcp/mcp-gateway`), `oauth: false` | general + muellerconnect (je Herdr-Space **Craft**) |
| `filmcraft-headless` | remote | `http://10.0.0.20:8770/filmcraft-headless/mcp` — dasselbe Gateway, headless-Variante | `Authorization: Bearer {env:MCP_GATEWAY_TOKEN}` (OpenBao `secret/data/mcp/mcp-gateway`), `oauth: false` | general + muellerconnect (je Herdr-Space **Craft**) |

### `ocis` (OpenCloud)

Lokal als Binär, per `versions.env` gepinnt auf **v1.1.0** und von
`coder-templates/shared/startup.sh` gegen die Release von `owncloud/ocis-mcp-server`
geladen. Es wird nicht per `npm`/`uvx` installiert, sondern als vorkompiliertes Binary
nach `/root/.local/bin/` gelegt (Stempel-Datei, damit der Download nur bei
Versionswechsel läuft).

Die drei Env-Namen sind fest vorgegeben und dürfen nicht umbenannt werden:

```
OCIS_MCP_OCIS_URL          → https://opencloud.mueller-nas.de
OCIS_MCP_APP_TOKEN_USER    → Service-Account
OCIS_MCP_APP_TOKEN_VALUE   → App-Token des Service-Accounts
```

Welcher Service-Account verwendet wird, entscheidet der Workspace (siehe
[oCIS-Guardrail](#ocis-guardrail)).

### `authentik`

Kein offizieller Authentik-MCP, sondern der Community-Server `nikitatsym/authentik-mcp`,
gestartet über `uvx` mit `--extra-index-url`:

```json
"command": ["/root/.local/bin/uvx", "--extra-index-url",
            "https://nikitatsym.github.io/authentik-mcp/simple",
            "authentik-mcp"]
```

`AUTHENTIK_URL` zeigt auf die Instanz, `AUTHENTIK_TOKEN` wird aus der
Umgebungsvariable `AUTHENTIK_API_KEY` durchgereicht (Startskript holt den Wert aus
OpenBao `secret/data/mcp/authentik`).

### `grafana`

Der offizielle Grafana-MCP `grafana/mcp-grafana`, lokal als vorkompiliertes
Go-Binary aus den GitHub-Releases (`mcp-grafana_Linux_x86_64.tar.gz`, Binary
`mcp-grafana` auf Top-Level des Archivs), nach `/root/.local/bin/` installiert
(Stempel-Datei `.mcp-grafana-version`, Pin `GRAFANA_MCP_VERSION` in
`versions.env`). Dashboard im Image (`infrastructure`-Dockerfile) plus
Nachinstallation zur Laufzeit (`install_mcp_grafana` in `startup.sh`).

Die beiden Env-Namen sind fest vorgegeben:

```
GRAFANA_URL                    → https://grafana.mueller-nas.de
GRAFANA_SERVICE_ACCOUNT_TOKEN  → {env:GRAFANA_API_KEY} (Service-Account-Token aus OpenBao)
```

Der Server läuft **bewusst ohne** `--disable-*`-Flags (Vollzugriff inkl.
Schreib-Tools: Dashboards, Alert-Rules, Contact-Points, Silences). Schreibaktionen
nur nach Rückfrage/explizitem Auftrag — Konvention steht in der `AGENTS.md` des
Grafana-Spaces.

### `receipt-wrangler-mcp` (Kassenbons)

Kuratierter MCP-Wrapper um die API von **Receipt Wrangler** (`https://bons.mueller-nas.de`,
Kassenbons/Belege). Für Receipt Wrangler existiert **kein** fertiger MCP-Server; ein
generischer OpenAPI-Konverter würde aus `api/swagger.yml` über 100 Tools erzeugen,
deshalb bewusst eine kleine, lesbare Oberfläche.

- **Quellcode (nicht committet):** `workspaces/infrastructure/server-management/receipt-wrangler-mcp/`
  — `src/bons_mcp/{config,client,auth,server}.py`, Tests gegen `httpx.MockTransport`
- **Image/Stack:** `receipt-wrangler-mcp:0.1.2` unter `/opt/docker-compose/receipt-wrangler-mcp/`
  auf CT 100; FastMCP (`json_response=True`, `stateless_http=True`) unter `/mcp`,
  Bearer-Middleware, `/healthz` offen, **fail-closed** ohne `RW_API_TOKEN`/`BONS_MCP_TOKEN`.
  `allowed_hosts` enthält `mcp-bons.mueller-nas.de`, sonst antwortet der Server hinter
  Traefik mit `421`.
- **Traefik:** Routing über Docker-Labels im Stack (kein Rule-File) und **ohne**
  `authentik@docker` — Agenten können kein SSO; die Authentifizierung macht der Server
  selbst über den Bearer-Token.
- **Tools:** `list_groups`, `list_receipts`, `get_receipt`, `search_receipts`,
  `get_receipt_image` (liefert das Bonbild als Image-Content → Vision), `get_categories_and_tags`
  und `set_receipt_status` — die **einzige** Schreiboperation (max. 50 IDs, Status
  `OPEN`/`NEEDS_ATTENTION`/`RESOLVED`/`DRAFT`/`DECLINED`). Beträge, Daten und Kategorien
  lassen sich bewusst nicht ändern, dafür bleibt die Weboberfläche zuständig.

**Auth-Stolperfalle:** Die Receipt-Wrangler-API erwartet den API-Key **roh** im
`Authorization`-Header — mit `Bearer` davor antwortet sie `403 {"errorMsg":"Unauthorized"}`.
Der Wrapper setzt das intern; nach außen gilt `Authorization: Bearer <MCP-Token>`.

**Antwortform von `set_receipt_status`:** `POST /api/receipt/bulkStatusUpdate` liefert in
v7.3 nur Stub-Receipts (`name: ""`, `amount: "0"`). Bei ≤ 10 IDs lädt der Wrapper die
Bons deshalb per `GET /api/receipt/{id}` nach; bei mehr IDs kommt nur `{id, status}`
plus Hinweis auf `get_receipt` zurück.

**Deploy (manuell):** `/opt/docker-compose` ist kein Git-Repo — Dateien per
`sftp-upload` nach `/root/`, dann `docker build -t receipt-wrangler-mcp:<version>` und
`docker compose up -d` im Stack-Verzeichnis; anschließend `hermes` neu starten.

**Hermes-Anbindung** (Default-Profil, `/etc/docker/hermes/data/config.yaml`):

```yaml
mcp_servers:
  bons:
    type: http
    url: https://mcp-bons.mueller-nas.de/mcp
    headers:
      Accept: application/json
      Authorization: Bearer <token aus secret/data/mcp/bons>
```

Zusätzlich je eine Zeile `- mcp-bons` in `toolsets.enabled` **und**
`platform_toolsets.api_server`. Das Profil `kleve` erbt beides nicht.

**Skill `bons`:** `hermes/skills/bons/SKILL.md`, per Bind-Mount im Container
(`/opt/data/skills/bons`). Er erzwingt die Reihenfolge `NEEDS_ATTENTION` → `OPEN` → Rest
bei „schau dir meine Bons an" und dass ein abgearbeiteter Bon (z. B. als Schuld in der
Notion-Schuldenliste erfasst) auf `RESOLVED` gesetzt wird.

Er ist bewusst die **Prozess-Schicht** und dupliziert keine Fachlichkeit: Aufteilung
Carsten/Goerkem, dm-Eigenmarken, PDF-Bons und die Abgrenzung „Bon-Status ≠
Notion-Status" stehen im zweiten, älteren Skill `bons-kassenbon`
(`/etc/docker/hermes/data/skills/research/bons-kassenbon/`, **nicht** repo-versioniert).
Bei inhaltlichem Konflikt gilt `bons-kassenbon`.

## `ssh-mcp`

`ssh-mcp` ist kein weiterer Community-Container, sondern eine im
**Workspace-Container selbst installierte CLI**, die OpenCode als lokalen
stdio-Server einbindet. Damit fällt der komplette Fernzugriff über eine einzige,
klar abgegrenzte Stelle — kein `ssh` in Bash-Befehlen, keine Credentials in
Prompt oder Kontext.

### Erzeugung

`coder-templates/shared/startup.sh` (Profile `infrastructure` und `general`) erzeugt
bei jedem Start die Konfiguration neu. Es ist die **einzige** Quelle: Es gibt keine
`config.toml` im Repo.

Ablauf:

1. Key aus OpenBao `secret/data/mcp/ssh-mcp` nach `/root/.ssh/id_ed25519_mcp`
   (statischer ed25519-Key; derselbe Key steht in `authorized_keys` der Zielhosts).
   Zusätzlich holt das Skript den **exklusiven** PC-Key `secret/data/mcp/ssh-mcp-pc`
   nach `/root/.ssh/id_ed25519_mcp_pc` (Profile `infrastructure`, `general` und
   `muellerconnect`).
2. `uvx` installieren (für den authentik-MCP) und **`ssh-mcp` per npm**,
   gepinnt über `SSH_MCP_VERSION` aus `coder-templates/versions.env`
   (aktuell **2.18.0**), mit Stempel-Datei, damit ein bereits passender Stand
   nicht erneut installiert wird.
3. TOML-Dateien unter `/root/.config/ssh-mcp/` schreiben (Infrastructure: drei Dateien,
   General + MuellerConnect: `config-general.toml`), Verzeichnis `chmod 700`, Dateien
   `chmod 600`.
   Für die Profile `general` und `muellerconnect` läuft ein **eigener zweiter
   Abschnitt** im Skript: er installiert `ssh-mcp` und schreibt ausschließlich
   `config-general.toml` mit dem Profil `carsten-pc` (beide Workspaces teilen sich
   diese Datei — sie enthält nur den Carsten-PC). `config-cleve.toml` bleibt
   unverändert.
4. `/root/.ssh-mcp-transfers` anlegen (`chmod 700`) als `transferRoot` für SFTP.

Fehlt der Key in OpenBao, warnt das Skript und fährt ohne weiter — der Container startet
trotzdem, nur SSH-Zugriffe scheitern dann.

### Die vier Config-Dateien

| Datei | Default-Profil | Gruppen | Enthält |
|-------|----------------|---------|---------|
| `config.toml` | `docker-host` | `prod`, `kleve`, `pc`, `laptop` | Krefeld- + Kleve-Profile + `carsten-pc` (+ `carsten-laptop`, nur wenn `host` im Secret gesetzt) |
| `config-full.toml` | `docker-host` | `prod`, `kleve`, `pc`, `laptop` | identisch zu `config.toml` |
| `config-cleve.toml` | `cleve-docker` | nur `kleve` | **ausschließlich** Kleve-Profile |
| `config-general.toml` | `carsten-pc` | nur `pc` | **ausschließlich** das Profil `carsten-pc` (General **und** MuellerConnect/Craft) |

`config.toml` und `config-full.toml` sind aktuell inhaltlich gleich: `config.toml` ist
die Basisdatei, `config-full.toml` der explizite Name, den die Workspaces
Server Management, Home Assistant und Svelte per `--config=` referenzieren. So kann die
Kleve-Variante später abweichen, ohne die Infra-Workspaces anzufassen.

### Profile

**Krefeld / Site-Prod** (Gruppe `prod`) — in `config.toml` und `config-full.toml`:

| Profil | Host | Zweck |
|--------|------|-------|
| `docker-host` | `10.0.10.10` | Docker Host (CT 100) |
| `proxmox` | `10.0.10.20` | Proxmox VE |
| `truenas` | `10.0.10.30` | TrueNAS (VM 200) |
| `pbs` | `10.0.10.21` | Proxmox Backup Server (CT 101) |
| `coder` | `10.0.10.17` | Coder-Host (CT 120) |
| `unifi` | `10.0.0.1` | UniFi Gateway (UCG-Ultra) |
| `media` | `10.0.10.25` | Media (CT 115) |
| `test` | `10.0.10.40` | Test (CT 105) |

> Das UCG-Ultra ist zusätzlich per MCP angebunden: Server `unifi` im Space
> Server Management (`unifi-network-mcp`, lazy Mode, Firewall/Ports/VLANs).
> Credential: `secret/data/mcp/unifi`, siehe [secrets.md](secrets.md).

**Kleve** (Gruppe `kleve`) — **nur** in `config-cleve.toml`:

| Profil | Host | Zweck |
|--------|------|-------|
| `cleve-proxmox` | `192.168.178.50` | Proxmox VE Kleve |
| `cleve-truenas` | `192.168.178.51` | TrueNAS Kleve |
| `cleve-docker` | `192.168.178.52` | Docker Host Kleve |

Erreichbar über Tailscale-Tunnel bzw. Subnet-Route.

**Carsten-PC** (Gruppe `pc`) — in `config.toml`, `config-full.toml` und
`config-general.toml` (**nicht** in `config-cleve.toml`):

| Profil | Host | Zweck |
|--------|------|-------|
| `carsten-pc` | `10.0.0.20` | Carsten-PC (Windows, User `carst`, VLAN `10.0.0.0/24`) |

Erreichbar per Inter-VLAN-Routing bzw. NAT über den Docker-Host. Details und
Windows-Einschränkungen: [Windows-Caveats](#windows-caveats-carsten-pc).

**Carsten-Laptop** (Gruppe `laptop`) — nur in `config.toml` und `config-full.toml`
(**nicht** in `config-cleve.toml`/`config-general.toml`):

| Profil | Host | Zweck |
|--------|------|-------|
| `carsten-laptop` | Tailscale-IP aus OpenBao (`secret/data/mcp/ssh-mcp-laptop`, Feld `host`) | privater Linux-Laptop |

Der Laptop ist **noch nicht** via Tailscale eingerichtet. Deshalb steht das
Profil nicht in den Heredocs: `startup.sh` hängt es per `printf` dynamisch an,
**nur wenn** das Feld `host` im Secret gesetzt ist — sobald der Laptop über
Tailscale erreichbar ist, genügt `bao kv patch secret/mcp/ssh-mcp-laptop
host=<TAILSCALE-IP>` (plus `user`, falls abweichend) und der nächste
Workspace-Start bindet ihn ohne Code-Änderung an. Key: eigener ed25519-Key
`/root/.ssh/id_ed25519_mcp_laptop`, Bootstrap in `scripts/bootstrap-hosts.sh`.

### Policy

```toml
[defaults]
defaultProfile = "docker-host"     # config-cleve.toml: "cleve-docker"; config-general.toml: "carsten-pc"
approvalMode = "auto"
transferRoot = "/root/.ssh-mcp-transfers"

[policy.roleBindings.admin]
prod  = ["read-only", "safe", "destructive", "privileged"]
kleve = ["read-only", "safe", "destructive", "privileged"]
pc    = ["read-only", "safe", "destructive", "privileged"]
laptop = ["read-only", "safe", "destructive", "privileged"]   # carsten-laptop (Host aus OpenBao)

[[profiles]]
role = "admin"
approvalPolicy = "auto"
```

Erklärung:

- **`role = "admin"`** — jeder Host bekommt die volle Rolle; die eigentliche
  Beschränkung sitzt an der Rollen-Bindung der Gruppe.
- **Jede Befehlsklasse ist erlaubt** (`read-only`, `safe`, `destructive`,
  `privileged`), inklusive `sudo`. Das ist Absicht: ohne `privileged` wären
  Docker-, Proxmox- und Systemarbeiten nicht möglich.
- **Deshalb bleibt die eingebaute Forbidden-Liste des Servers aktiv** (`rm -rf /`,
  `mkfs`, Partitionieren o. ä.). Sie ist der Ersatz für eine Rollen-Differenzierung:
  nicht die Operation wird verboten, sondern die bekannten Unfallbefehle.
- **`approvalPolicy = "auto"`** — keine interaktive Rückfrage je Befehl. Für einen
  unbeaufsichtigten Container-Workflow ist eine Bestätigungsprompt, die niemand
  beantwortet, schlechter als die klare Regel: alles darf, außer was die
  Forbidden-Liste kennt.
- **`transferRoot`** begrenzt SFTP auf `/root/.ssh-mcp-transfers`, nicht auf das
  gesamte Dateisystem.

### Harte Site-Trennung

`config-cleve.toml` enthält **kein `prod`-Binding und keine Krefeld-Profile**. Ein
Cleve-Workspace kann also nicht auf `docker-host`, `proxmox` & Co. zugreifen — nicht
weil das unterbinden würde, sondern weil die Profile dort schlicht nicht existieren.
Die Site-Trennung ist damit eine Eigenschaft der Datei, nicht eine Regel, die jemand
einhalten muss.

Der Cleve-Workspace bindet `ssh-mcp` entsprechend mit
`--config=/root/.config/ssh-mcp/config-cleve.toml` an; die Infra-Workspaces nutzen
`config-full.toml`.

`config-general.toml` folgt demselben Muster wie `config-cleve.toml`: Der General-Workspace
bekommt `ssh-mcp` mit `--config=/root/.config/ssh-mcp/config-general.toml`, und in dieser
Datei existiert **nur** das Profil `carsten-pc`. Krefeld- und Kleve-Profile fehlen dort
vollständig — die Trennung ist auch hier eine Eigenschaft der Datei.

### Windows-Caveats (Carsten-PC)

- **Kein `sudo`:** `privileged-command` ist gegen den Windows-Host nicht verwendbar.
- **Shell ist `cmd.exe` bzw. PowerShell:** POSIX-Helfer (`ls`, `cat`, `grep`) sind
  unzuverlässig; Befehle und Pfade müssen Windows-Syntax nutzen (`C:\...`, `\`-Trenner).
- **Einmalige Einrichtung auf dem PC:** `scripts/setup-windows-pc-ssh.ps1` als
  Administrator ausführen. Das Skript installiert den OpenSSH-Server, öffnet TCP/22 in der
  Firewall, legt den Public-Key ab und setzt optional PowerShell als `DefaultShell`.
  Hängt `Add-WindowsCapability` (wartet auf Windows Update / die FoD-Quelle), bricht das
  Skript nach einem Timeout ab und installiert die Standalone-Variante von
  `PowerShell/Win32-OpenSSH` (unabhängig von Windows Update).
- **Erreichbarkeit:** Der Container erreicht den PC per NAT über den Docker-Host. Für
  `10.0.0.20` sollte in der UniFi eine DHCP-Reservierung bestehen.

### Grenzen von `run-command` (2026-10-22)

- **Keine Zeilenumbrüche:** Mehrzeilige Kommandos werden abgelehnt
  („Command cannot contain a line break"). Mehrzeilige Skripte deshalb per
  `sftp-upload` ablegen und per Pfad starten (`bash /tmp/x.sh`), für
  Abgekoppeltes `setsid nohup bash /tmp/x.sh … &`.
- **Timeout 60 s:** Längere Läufe (Template-Rollout, Builds) laufen in den
  Timeout. Abgekoppelte Prozesse laufen weiter — Fortschritt über Logdatei und
  Marker (`touch`) verfolgen, nicht über die Antwort.
- **`read-command` ist strikt allowlist-basiert** (z. B. kein
  `docker exec … grep`); wird ein Lesebefehl abgelehnt, `run-command` verwenden.
- **Skript in einen Container bringen:** `docker exec -i <container> sh -s <
  /tmp/x.sh` (Host-Datei als stdin) — spart Quoting-Ebenen.
- `sftp-upload` nimmt kurzen Text direkt, `sftp-upload-file` Dateien innerhalb
  des konfigurierten `transferRoot`.

## oCIS-Guardrail

Zwei OpenCloud-Service-Accounts existieren:

| Account | Env-Paar | verwendet von |
|---------|----------|---------------|
| privat | `OCIS_PRIVATE_USER` / `OCIS_PRIVATE_TOKEN` | infrastructure, general |
| MuellerConnect | `OCIS_MUELLERCONNECT_USER` / `OCIS_MUELLERCONNECT_TOKEN` | muellerconnect (minijob) |

Beide stammen aus **einem** OpenBao-Secret `secret/data/mcp/opencloud-ocis` (Felder
`obsidian_private_*`, `obsidian_muellerconnect_*`). Es gibt also genau eine
Secret-Quelle, aber zwei getrennte Identitäten.

Der Guardrail wird in `shared/startup.sh` pro Profil durchgesetzt — und zwar aktiv,
nicht nur durch Weglassen:

```
infrastructure|general   →  set env OCIS_PRIVATE_*
                         →  unset env OCIS_MUELLERCONNECT_*
muellerconnect            →  set env OCIS_MUELLERCONNECT_*
                         →  unset env OCIS_PRIVATE_*
```

Das `unset` ist der eigentliche Schutz. Ein Workspace, der das falsche Paar
referenziert, bekommt nicht irgendein anderes gültiges Token, sondern gar keins —
der Aufruf schlägt sichtbar fehl, statt still in den falschen Space zu greifen.

**Ausnahme:** der **Hermes-Agent** — ein Host-Deployment auf dem Coder-Host, kein
Coder-Template (siehe [`hermes.md`](hermes.md)) — bekommt bewusst **beide** Paare
über seine vom Hestia-Panel gepflegte `.env` und definiert daraus zwei getrennte
MCP-Server (`ocis-private`, `ocis-muellerconnect`). Er ist der einzige Ort, an dem
beide Identitäten gleichzeitig ankommen — der OpenCode-Guardrail greift dort nicht.

## Skills-Architektur

### Generisch vs. Site-spezifisch

Die `docker-host*`-Skills (`docker-host`, `docker-host-compose`,
`docker-host-filesystem`, `docker-host-git`) sind **generisch** und liegen in
`skills/shared/` — sie werden von *allen* acht Workspaces geladen. Was sie nicht
wissen, ist, *welcher* Host gemeint ist.

Das weiß der **Location-Skill `docker-host-location`**. Er existiert zweimal, mit
unterschiedlicher Zielauflösung:

| Skill-Ordner | geladen von | löst auf |
|--------------|-------------|----------|
| `skills/server/docker-host-location` | server-management, homeassistant, svelte | Krefeld → Profil `docker-host` |
| `skills/cleve/docker-host-location` | cleve | Kleve → Profil `cleve-docker` |

Wer `docker-host-compose` in Kleve lädt, bekommt automatisch das Kleve-Target, ohne
dass eine einzige Skill-Datei doppelt existieren muss. Das ist das einzige, was ein
Site-Skill jemals wissen muss — und der einzige Ort, an dem sich die beiden Sites
wirklich unterscheiden.

**Regel für neue Skills:** wenn eine Skill-Datei nur Inhalt beschreibt und keinen
Host nennt → `skills/shared/`. Wenn sie einen Host nennt → in den Site-Ordner.

### Lade-Matrix

| Skill-Ordner | server-mgmt | homeassistant | svelte | cleve | grafana | general | minijob |
|--------------|:-----------:|:------------:|:------:|:-----:|:-------:|:-------:|:-------:|
| `shared` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `server` | ✅ | ✅ | ✅ | — | ◻️ | — | — |
| `cleve` | — | — | — | ✅ | — | — | — |
| `homeassistant` | — | ✅ | — | — | — | — | — |
| `obsidian` | ✅ | ✅ | ✅ | — | ✅ | ✅ | — |
| `general` | — | — | — | — | — | ✅ | — |
| `minijob` | — | — | — | — | — | — | ✅ |
| `grafana` | — | — | — | — | ✅ | — | — |

◻️ = lädt nur einen einzelnen Skill aus der Gruppe (`server/docker-host-location`),
nicht die ganze Gruppe.

Inhalt der Gruppen:

- `skills/shared/` — `docker-host`, `docker-host-compose`, `docker-host-filesystem`,
  `docker-host-git`, `create-skill`
- `skills/server/` — `authentik`, `authentik-integration`,
  `authentik-troubleshooting`, `docker-host-location` (→ Krefeld)
- `skills/cleve/` — `docker-host-location` (→ Kleve)
- `skills/general/` — `carsten-pc` (→ ssh-mcp Carsten-PC, Profil `carsten-pc`),
  `super-productivity` (→ Remote-MCP, Tasks lesen/anlegen)
- `skills/homeassistant/` — `home-assistant`, `google-home-exposure`
- `skills/obsidian/` — `obsidian` (Vault-Zugriff)
- `skills/minijob/` — `obsidian` (Vault-Zugriff mit MuellerConnect-Zugang),
  `carsten-pc` (→ ssh-mcp Carsten-PC, Profil `carsten-pc` — nur im
  MuellerConnect-Space; der General-Space hat seinen eigenen `carsten-pc`-Skill
  in `skills/general/`)
- `skills/grafana/` — `grafana-oss`, `dashboarding`, `alerting-irm`
  (vendored aus `grafana/skills`, Apache-2.0 — Quelle/Update-Prozedur:
  `skills/grafana/README.md`)

### Built-in-Skills

Unabhängig vom Repo liefert OpenCode selbst zwei Skills mit, die immer verfügbar sind:

- **`opencode`** — alles über OpenCode selbst: Provider, Modelle, MCP, Skills,
  Permissions, TUI, Server, SDK, Plugins, Beiträge zur OpenCode-Codebase.
- **`report`** — sammelt die Standard-Diagnostik und eröffnet ein GitHub-Issue über
  die GitHub-CLI.

Ein neuer Skill wird mit `create-skill` aus `skills/shared/` angelegt — inklusive
korrektem Frontmatter und Ordnerkonvention.