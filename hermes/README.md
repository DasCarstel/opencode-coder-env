# Hermes (Host-Compose)

Der **Hermes-Agent** (Nous Research) läuft als dauerhafter Dienst auf dem
**Coder-Host** (`10.0.10.17`) — nicht als Coder-Template. Er bekommt keine
Workspace-Session, sondern Modell-, Provider- und Secret-Konfiguration von
**Hestia** verteilt.

Details und Betrieb: [`../docs/hermes.md`](../docs/hermes.md).

## Komponenten

| Datei | Inhalt |
|-------|--------|
| [`Dockerfile`](Dockerfile) | Basis-Image `nousresearch/hermes-agent:latest` + `opencode-mcp@3.0.0` + `ocis-mcp-server` v1.1.0 + uv/uvx 0.13.15 unter `/usr/local/bin` + node 26.12.1 unter `/opt/node` + spotify-mcp-server, danach wieder `USER hermes` |
| [`mcp-servers.yaml`](mcp-servers.yaml) | MCP-Registry (geheimnisfrei): Struktur der MCP-Server, die `hestia/ci/apply-hermes.sh` (Schritt 4c) additiv in die Live-`config.yaml` merged und `gen-profiles.py` für die Profile auflöst; die optionale Prune-Liste `remove:` nennt Server, die der Merge zusätzlich **explizit** aus der Live-Config löscht (live-only-Server wie `bons`/`spotify`/`google-calendar` bleiben unangetastet) |
| [`profiles.yaml`](profiles.yaml) | Ableitungsregeln Workspace → Profil (exclude, Modelle, mcp_map, overrides) |
| [`scripts/gen-profiles.py`](scripts/gen-profiles.py) | Generator für `profiles/<name>/{config.yaml,AGENTS.md}` (reine stdlib); `--check` prüft auf Drift |
| [`docker-compose.yml`](docker-compose.yml) | Service `hermes`, Netz `coder-infra` (extern), Ports **9119** (Dashboard) und **8642** (API-Server, u. a. Open WebUI), Neustart `unless-stopped` |
| [`SOUL.md`](SOUL.md) | Persona und Verhaltensregeln des Agenten; wird per Datei-Mount nach `/opt/data/SOUL.md` gelegt |

Der Container nutzt das **Entrypoint des Basis-Images**
(`/opt/hermes/docker/entrypoint-dispatch.sh`) — es gibt hier bewusst **kein**
eigenes `entrypoint.sh`. Die früher im Repo liegende `entrypoint.sh`
(Host-Variante des alten Coder-Templates) ist tote Historie und wurde entfernt.

## Profile aus den OpenCode-Workspaces (generiert)

`hermes/scripts/gen-profiles.py` leitet aus den OpenCode-Workspaces sieben
Hermes-Profile ab — pro Profil `profiles/<name>/config.yaml` (Modell +
Fallback-Kette, `mcp_servers` aus der Registry
[`mcp-servers.yaml`](mcp-servers.yaml), `platform_toolsets.api_server`) und
`profiles/<name>/AGENTS.md` (Marker + Kopie der Workspace-`AGENTS.md`; kein
SOUL.md-Ersatz — die Persona bleibt manuell). Die Regeln der Ableitung
(exclude, Modelle, `mcp_map` wie `ocis → ocis-private`, Overrides wie
`minijob → mueller-connect` oder `cleve → ssh-mcp-cleve`) stehen in
[`profiles.yaml`](profiles.yaml).

- **Generieren:** `python3 hermes/scripts/gen-profiles.py` (reine stdlib, kein
  Netz, keine YAML-Abhängigkeit). Schreibt ausschließlich nach
  `hermes/profiles/<name>/`.
- **Drift prüfen (CI):** `python3 hermes/scripts/gen-profiles.py --check`
  generiert in ein Temp-Verzeichnis und vergleicht byte-genau. Bei Abweichung:
  Exit 1, Liste der geänderten/fehlenden Dateien (mit Unified-Diff) und der
  **verwaisten generierten Profile** (Erkennung am Generierungs-Marker in der
  `config.yaml`).
- **Hand-Profile:** `hermes/profiles/kleve` ist handgepflegt und bleibt vom
  Generator unangetastet — er erkennt es am fehlenden Marker und meldet es
  nie als verwaist. Nach dem Bearbeiten einfach `--check` laufen lassen;
  bis auf `kleve` gehört alles unter `hermes/profiles/` in die Hand des
  Generators (nicht von Hand editieren — `--check` schlägt sonst an).
- **Regressionstests:** `python3 hestia/ci/test_gen_profiles.py`; beide Schritte
  laufen zusätzlich im Workflow `validate-hestia-config`.

### Secrets live aus OpenBao (5a/5b)

Die `.env`-Secrets von Hermes haben zwei Bezugsarten:

- **Live aus OpenBao** (beim jedem Apply neu gelesen): `OPENCODE_GO_API_KEY*`
  (Abo-Pool, Schritt 5), `OPENCODE_SERVER_PASSWORD`
  (`secret/data/mcp/hermes-opencode-service`, Schritt 5a) und die
  OpenBao-gemappten Secrets des Schritts **5b**
  (`HERMES_SYNC_BAO_SECRETS`, Default true, Mapping in `BAO_SECRETS`
  in [`hestia/ci/apply-hermes.sh`](../hestia/ci/apply-hermes.sh):
  `HA_LLA_TOKEN`, `HA_KLEVE_LLA_TOKEN`, `HOMARR_API_KEY`, `AUTHENTIK_TOKEN`).
  Das verhindert den 401-Fall vom 2026-12-15 (OpenBao rotierte
  `secret/data/mcp/homeassistant` am 18.10.2026, die Hermes-.env zog nie
  nach → Hermes konnte Home Assistant nicht mehr steuern). Fail-safe wie
  bei 5a: Pfad nicht lesbar, Feld fehlt oder Wert zu kurz → Warnung,
  bestehender Wert bleibt.
- **Statisch (SOT):** alle übrigen Keys. Rotiert OpenBao eines davon, muss
  die SOT aktualisiert und der Apply neu laufen gelassen werden.

Schritt 5b läuft **vor** dem Profil-.env-Sync (6a), damit die Profile die
frischen Werte im selben Apply erben. Regressionstests: Abschnitt `[16b]`
in `python3 hestia/ci/test_hermes.py`.

### Profil-`.env`s (Live, im Volume)

Die generierten Profile lesen ihre MCP-Keys **nur** aus ihrer eigenen `.env`
im Volume (`/etc/docker/hermes/data/profiles/<name>/.env`) — die Haupt-`.env`
wird **nicht** geerbt. Diese `.env`s liegen im Volume, sind **nicht
versioniert** und werden vom Deploy nicht angefasst. Damit später ergänzte
Keys (z. B. `SUPER_PRODUCTIVITY_TOKEN`, `OPENGYM_TOKEN`) nicht in jedem
Profil fehlen, gleicht [`hestia/ci/apply-hermes.sh`](../hestia/ci/apply-hermes.sh)
(Schritt 6a) sie bei jedem Apply **additiv** mit der Haupt-`.env` ab:

- Keys der Haupt-`.env`: fehlen → werden angehängt, existieren → Wert
  aktualisiert. Profil-eigene Keys, Kommentare und Reihenfolge bleiben —
  **nichts wird gelöscht**.
- Idempotent: eine unveränderte Profil-`.env` wird nicht zurückgeschrieben;
  Besitzer/Rechte bleiben `10000:10000`, `0600`.
- **`kleve` wird niemals angefasst** (handgepflegtes Profil mit eigener
  Key-Welt) — weder gelesen noch geschrieben.
- Fail-safe: Ist die Haupt-`.env` unlesbar/leer, warnt der Schritt und der
  Apply läuft ohne Sync weiter. Eine geänderte Profil-`.env` zählt über
  `hermes_state_hash` und löst den gewohnten Hermes-Neustart aus, damit neue
  Keys wirksam werden.
- Regressionstests: Abschnitt `[16]` in `python3 hestia/ci/test_hermes.py`.

## Erreichbarkeits-Regel für MCP-HTTP-Server

Ein Registry-Eintrag in `mcp-servers.yaml` wird beim **Gateway-Boot** im Rahmen
der Profil-Discovery tatsächlich verbunden. Ein HTTP-Server, den der
Coder-Host/Hermes-Container nicht erreichen kann, blockiert diese Discovery bis
zum Default-Connect-Timeout (60 s, `_DEFAULT_CONNECT_TIMEOUT` in
`tools/mcp/models.py`) — bei mehreren solchen Servern droht das Boot-Race mit
den 90 s des Container-Hauptprozesses (`gateway_connection.py:293
start(self, timeout=90)`). Registry-HTTP-Server müssen daher vom Hermes-Host
aus erreichbar sein; Server, die nur aus einem OpenCode-Workspace (z. B. über
dessen Tailscale-Node) erreichbar sind, gehören **nicht** in die Registry, auch
wenn sie in der `opencode.json` des Workspaces stehen — dort wird der Zugang
per `mcp`-Override in `profiles.yaml` für das generierte Profil unterdrückt
(Beispiel: `homeassistant-kleve` im cleve-Profil, entfernt 2026-12-14).

## Bind-Mounts (Laufzeit-Zustand)

```yaml
- /etc/docker/hermes/data:/opt/data                  # Volume: config.yaml, profiles/
- /opt/docker-compose/hermes/.env:/opt/data/.env    # einzelne Datei: Secrets/Pool
- /opt/docker-compose/hermes/SOUL.md:/opt/data/SOUL.md  # Persona, aus dem Repo
```

Beides liegt **außerhalb** dieses Repos:

- `/etc/docker/hermes/data` ist ein Docker-Volume und enthält `config.yaml` sowie
  `profiles/<name>/{config.yaml,.env}`.
- `.env` ist eine einzelne, von Hestia geschriebene Datei direkt im
  Deploy-Verzeichnis auf dem Coder-Host.
- `SOUL.md` liegt dagegen **im Repo** ([`SOUL.md`](SOUL.md)) und wird per Deploy
  ins Deploy-Verzeichnis gespiegelt. Der Datei-Mount legt sie über den
  Ordner-Mount — die im Volume vorhandene Altdatei bleibt damit unberührt und
  wird nicht mehr gelesen. Änderungen wirken mit dem nächsten
  `docker compose up -d` (der Deploy recreated den Container ohnehin).

Die Spotify-Zugangsdaten des MCP-Servers liegen dazu im selben Volume unter
`/opt/data/spotify/spotify-config.json` (0600, außerhalb des Repos); der
Container greift per Symlink `/opt/spotify-mcp/spotify-config.json` darauf zu.

> **Nicht löschen:** Im Volume `/etc/docker/hermes/data` liegt eine **0-Byte**-Datei
> `.env`. Das ist **Dockers Mount-Ziel-Platzhalter** für den Datei-Bind-Mount
> (`/opt/docker-compose/hermes/.env` → `/opt/data/.env`) — kein Rest. Wird er im
> laufenden Betrieb entfernt, sieht der Container sein `.env` nicht mehr; Fix:
> `docker compose up -d --force-recreate` (Docker legt den Platzhalter neu an).
> Echte Reste (löschbar) sind dagegen `.env.new`, `.env.lock` und `.env.legacy-*`.

## Keine Secrets im Repo

Weder `Dockerfile` noch `docker-compose.yml` enthalten Zugangsdaten. Die früheren
Umgebungsvariablen `OPENBAO_ROLE_ID` und `OPENBAO_SECRET_ID` sind **entfernt** —
sie gehörten zur gelöschten `entrypoint.sh` und werden vom aktuellen Deployment
nicht ausgewertet.

Der Laufzeit-Zustand (`.env`, `config.yaml`) wird gepflegt von
[`hestia/ci/apply-hermes.sh`](../hestia/ci/apply-hermes.sh) aus der SOT
[`.opencode/hestia-hermes.jsonc`](../.opencode/hestia-hermes.jsonc); der
rsync im Deploy-Workflow schließt `.env` deshalb explizit aus.

## Deploy

Nicht manuell, sondern per Workflow:

```text
Push auf master (Pfade hermes/** oder .github/workflows/deploy-hermes.yml)
  → .github/workflows/deploy-hermes.yml
      rsync hermes/ → root@10.0.10.17:/opt/docker-compose/hermes/   (.env ausgeschlossen)
      docker compose build && docker compose up -d                  (bewusst ohne --pull)
```

Details: [`../docs/hermes.md`](../docs/hermes.md#deploy).