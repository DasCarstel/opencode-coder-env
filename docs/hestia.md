# Hestia — OpenCode Model Panel

> Vertiefung, Hintergründe und die Projektakte liegen im Obsidian-Vault unter dem
> Projekt **PRO-302** („AUTO AI"). Dieses Dokument beschreibt nur den Ist-Zustand.

## Zweck und Historie

Hestia ist das Kontrollpanel für die Modell-Auswahl der OpenCode-Fleet. Es ging aus
**PRO-302 („AUTO AI")** hervor, in dem die Agenten-Tiers (`@fast` / `@medium` /
`@heavy`) überhaupt erst automatisch auf Modelle abbildbar wurden. Die ursprüngliche
Frage lautete: welches Modell soll welcher Agent sein? Daraus entstanden die
Modell-Katalog-Anzeige, der Apply-Durchstich in CI und später das Budget-/Konto-
System über die OpenCode-Go-Abos.

Heute macht Hestia sechs Dinge:

1. **Tier-Zuordnung** verwalten (Modell, Variant/Effort, Kostenratio, Stufenlimits je Tier)
2. **Budget überwachen** — Restbudget je OpenCode-Go-Abo, mit automatischen Kontowechsel
3. **Ausfallsicherheit** — bezahltes Gegenmodell hinter jedem Gratis-Tier, Auto-Failover
4. **Hermes steuern** — Modell, Fallback-Kette und Abo-Pool für den Hermes-Agenten
5. **Wardrobe versorgen** — das AI-Wardrobe (Tagging + Outfit-Text) läuft über dasselbe Go-Abo und zieht bei jedem Kontowechsel das neue Key automatisch nach
6. **Wardrobe-Panel** — Bild-Modell + Verbrauch/Budget der Outfit-Bilder verwalten (siehe „Wardrobe-Panel" unten), Benchmark-Quelle „Artificial Analysis" migrated auf den Free-Endpoint von Nov 2026

## KI-Gateway-Tab (LiteLLM-Gateway)

*(2026-12-14, ergänzt)* Der Tab „KI-Gateway" beobachtet das LiteLLM-Gateway auf dem
Docker-Host (`http://10.0.10.10:4000`, `/opt/docker-compose/ai-gateway/`): drei Karten
im Panel — **Status** (Ampel + Latenz aus `/health/liveliness` + `/health/readiness`,
beide key-frei), **Modell-Aliase** (`GET /v1/models` mit dem Virtual-Key
`hestia-probe`) und **Nutzung & Kosten 24 h** (Read-only-Queries auf
`LiteLLM_SpendLogs` in der LiteLLM-Postgres). Kein Alerting — reine Ansicht.

| Aspect | Wert |
|---|---|
| Backend | `hestia/backend/gateway_health.py` — Endpunkt `GET /api/gateway/health` (auth-geschützt, 30-s-Servercache, wirft nie; `models`/`usage` degradieren auf `null` bzw. `ok:false` + `reason`) |
| Unauth-Ampel | `/api/health` liefert zusätzlich `gatewayReachable` (Boolean aus einem 2-s-Liveliness-Ping bzw. dem Cache) |
| Virtual-Key | `hestia-probe` (steht auf dem Docker-Host in `/root/.config/litellm-virtual-keys.json`); Wert liegt NUR in der Hestia-`.env` auf dem Coder-Host — nie im Repo |
| DB-Zugriff | Rolle `hestia_ro` (read-only) der LiteLLM-Postgres; externer Port **5433** (5432 ist durch yazio-postgres belegt!). Tabelle `"LiteLLM_SpendLogs"` — Prisma erzeugt quoted Case-Sensitive-Ids, Spalten wie `"startTime"` müssen gequoted werden; `status` enthält Werte wie `success`/`failure` (leading Whitespace möglich → `trim()` im SQL) |
| Envs (in `hestia/docker-compose.yml` durchgereicht) | `GATEWAY_BASE` (Default `http://10.0.10.10:4000`), `GATEWAY_API_KEY` (Virtual-Key, fehlt er → `models: null`), `GATEWAY_DB_DSN` (z. B. `postgres://hestia_ro:<pw>@10.0.10.10:5433/litellm`; fehlt er → `usage: null`) |
| Deploy-Envs | Werte kommen per `.env` (`env_file`-Muster des Coder-Host-Ordners `/opt/docker-compose/hestia/.env`, 0600) — Key aus `/root/.config/litellm-virtual-keys.json` (Docker-Host), Passwort aus `LITELLM_RO_PASSWORD` in `/opt/docker-compose/ai-gateway/.env` (Docker-Host) |

## Wardrobe (AI-Wardrobe-Integration über das Go-Abo)

*(2026-11-09, ergänzt)* Das AI-Wardrobe auf dem Docker-Host (10.0.10.10,
`/opt/docker-compose/wardrobe/`, Projekt PRO-347) erzeugt seine Text-KI-Ergebnisse —
Item-Tagging der Kleidungsfotos und Outfit-Vorschläge — seit 2026-11-09 über das
**OpenCode-Go-Abo** statt wie bisher über die Gemini-API. Die Bildgenerierung
(Nano Banana) bleibt bei Gemini.

| Aspekt | Stand |
|---|---|
| Modelle | `glm-5.3-flash` für beides (`AI_VISION_MODEL` + `AI_TEXT_MODEL`), gewählt nach Modell-Eval: 3/4 Tag-Exaktheit, schnellster (≈2 s), kürzeste Outputs; Gemini-Modelle als Fallback |
| Weg | Wardrobe → **wardrobe-shim** (Docker-Host, `/opt/docker-compose/ai-shim/`) → `opencode.ai/inference/go` |
| Routing | Shim mappt bei `model=glm-5.3-flash` den Pfad `/v1beta/openai/*` → `/openai/v1/*`, setzt `Authorization: Bearer $GO_API_KEY` aus `/opt/docker-compose/ai-shim/.env` (600) und schickt die Go-Rep-Header (`user-agent: my-coding-agent/1.0`, `x-opencode-session: wardrobe-shim-1`) |
| Fallback | Bei Go-HTTP ≥ 400 oder Netzfehler wiederholt der Shim den Request automatisch gegen den Gemini-Upstream (modell=`gemini-flash-latest`) mit dem Caller-Key aus der Wardrobe-`.env` — Wardrobe merkt nichts |
| Records | OpenBao `secret/data/wardrobe/ai` → `OPENCODE_API_KEY` (Key-Kopie, dokumentiert; **Laufzeit-Quelle** ist die Shim-`.env`) |
| Kontobindung | Der Shim-Key wird nicht per Hand gepflegt: `switch-account.sh` schreibt bei jedem Kontowechsel den Key des Zielkontos direkt in die Shim-`.env` und erstellt den Container neu (Schritt 3b) — Wardrobe fährt damit immer auf dem gerade aktiven Abo |
| Kosten | Wardrobe-Volumen ist sub-cent pro Vorschlag/Tagging-Item; Limit `glm-5.3-flash` $60/mo — unbedeutend gegenüber dem Agent-/Hermes-Verbrauch, erscheint aber im Budget-Balken des abonierten Kontos |
| Wartung | Nach wardrowbe/shim-Updates: Shim-Änderungen sind baked (Dockerfile `COPY app.py`), Änderung = Datei editieren + `docker compose -f /opt/docker-compose/ai-shim/docker-compose.yml up -d --build ai-shim` |

## Wardrobe-Panel (Bildmodell, Verbrauch & Budget)

*(2026-11-09, ergänzt)* Der Wardrobe-Tab hat drei Karten: **Konfiguration** (Bild-Modell
wahl, Bildgröße, Monats-Budget, Text-KI-Modellwahl), **Verbrauch & Budget** (Monats-/
Lifetime-Ausgaben, Ampel, letzte Renders mit Kosten je Anfrage) und unten den
bekannten **Modellkatalog** (`/api/wardrobe/costs`, unverändert).

Mechanik:

| Aspekt | Stand |
|---|---|
| Datenquelle | Wardrobe-DB (Postgres auf 10.0.10.10, jetzt published auf `10.0.10.10:5433`). Der Render-Dienst (`outfits-render`) legt bei Start `panel_settings` (key/value) + `render_usage` (eine Zeile pro Bildanfrage: Token-Split prompt/text/image, Modell, Größe, Dauer, Status) an und liest `image_model`/`image_size` **pro Request** aus `panel_settings` — Umschalten wirkt sofort ohne Restart |
| Backend | `hestia/backend/wardrobe_panel.py`: Preistabelle der Gemini-Bildmodelle (USD/1M Tokens, Stand Nov 2026) → Kosten je Render = prompt×text_in + text_out×text_out + image×image_out; `GET /api/wardrobe/panel` (payload mit settings/usage/image_models/text_models), `POST /api/wardrobe/settings` (validatede Upserts; text_model-Wechsel triggert den Workflow `wardrobe-model.yml`) |
| Auth DB | DB-Rolle **`hestia`** (Minimalrechte: SELECT auf render_usage; SELECT/INSERT/UPDATE auf panel_settings) — DSN in OpenBao `secret/data/wardrobe/db` Feld `dsn`, gelesen von `bootstrap.py` → env `WARDROBE_DSN` (optional; ohne DSN liefert das Panel einen Fehler-Payload statt Crash) |
| Text-KI-Modell | Umschaltbar über `ci/update-wardrobe-model.sh` (eigener Workflow `wardrobe-model.yml`, self-hosted Runner auf dem Docker-Host): setzt `AI_TEXT_MODEL`+`AI_VISION_MODEL` in der Wardrobe-`.env` und recreated backend/worker nur bei echter Änderung; bei Go-Modellen ergänzt er `GO_MODELS` in der Shim-`.env` (glm-5.3-flash, gpt-6-luna), bei Gemini-Modellen bleibt der Shim unangetastet (nicht in GO_MODELS → direkt Gemini) |
| Kosten je Bild | ≈ $0.05–0.10 je nach Modell/Größe (Nano-Banana-2.1 2K ≈ $0.054). Messung läuft NICHT über eine Gemini-Billing-API (die existiert pro API-Key nicht, nur projektweites Cloud-Billing >24 h verzögert), sondern über eigenes Token-Tracking `render_usage` × Preistabelle |
| AA-Fix | Artificial Analysis hat die Legacy-Endpunkte `/api/v2/data/*` am 04.11.2026 retiriert (HTTP 410) → `benchmarks.py` ist jetzt migriert auf `GET /api/v2/language/models/free` (`x-api-key`, paginiert); Pro-Endpoint braucht Pro-Subscription |

## Erreichbarkeit

| Weg | Adresse | Auth |
|-----|---------|------|
| Primär | `https://hestia.mueller-nas.de` | Authentik-SSO (Traefik) |
| Fallback | `10.0.10.17:49400` | HTTP-Basic |

Der primäre Weg läuft über Traefik mit Authentik-SSO. Der Fallback ist der direkt
veröffentlichte Port aus der Compose-Datei (`49400:8000`), geschützt durch
HTTP-Basic-Authentifizierung im Backend.

Zusätzlich akzeptiert das Backend einen Proxy-Secret-Header `X-Hestia-Proxy-Secret`
(`HESTIA_PROXY_SECRET`). Damit kann ein vorgeschalteter Reverse Proxy
Panel-Anfragen durchreichen, ohne das Basic-Passwort zu kennen — nützlich, wenn der
Zugriff nicht über die normale SSO-Kette läuft.

Die Compose-Datei ist bewusst **ohne Volumes** aufgebaut: Der Container ist
zustandslos. Alles, was er speichern muss (Panel-Config, Kontostand, Fallbacks),
liegt in OpenBao, GitHub oder den Coder-Workpaces. Neustart, Update oder
Wiederherstellung bedeuten deshalb nur „Container neu starten".

## Technik

| Aspekt | Umsetzung |
|--------|-----------|
| Backend | Python-3.12-**Stdlib**-HTTP-Server (`http.server`), keine externen Frameworks |
| Quelltext | `hestia/backend/` — `server.py`, `accounts.py`, `catalog.py`, `failover.py`, `github_api.py`, `hermes.py`, `suggest.py`, `bootstrap.py`, `hjsonc.py` |
| Secret-Bootstrap | `bootstrap.py` — startet als `command`, holt alle Secrets aus OpenBao |
| Frontend | Svelte; `frontend/dist/` ist **committet** |
| Image | `python:3.12-slim`, baut Backend + fertiges Frontend ein |
| Netz | externes Docker-Netz `coder-infra`; Container `hestia` |

Zwei Konsequenzen aus dem Setup:

- **Im Container wird nichts gebaut.** Das Frontend-Dist liegt im Repo, das Image
  kopiert es nur. Ein CI-Build braucht keine Node-Toolchain.
- **Keine Abhängigkeiten, kein Lockfile.** Das Backend kommt mit der Python-Standard-
  Bibliothek aus. Ein Sicherheitsupdate des Panels ist ein `git pull` und ein
  Container-Neustart.

`bootstrap.py` liest, wenn nicht überschrieben:

| OpenBao-Pfad | Feld | Env im Container |
|-------------|------|------------------|
| `secret/data/mcp/github` | `api_key` | `GITHUB_TOKEN` |
| `secret/data/mcp/hermes-opencode-service` | `password` | `OC_SERVER_PASSWORD` |
| `secret/data/mcp/hestia` | `password` | `HESTIA_PASSWORD` (optional) |
| `secret/data/mcp/opencode-go` | `default1`, `default2`, `default3` (Hestia-Rotation), `default4` (Reserve) | `OC_GO_DEFAULT1..4` |

Der Rest der Env (`OPENBAO_ADDR`, `GITHUB_REPO`, `OC_SERVER_URL`, Timeout- und
Schwellenwerte) steht als Klartext in `hestia/docker-compose.yml`.

## Single Sources of Truth

Neun Dateien unter `.opencode/` im Repo-Root, alle von Hestia verwaltet:

| Datei | Inhalt | Wer liest sie |
|-------|--------|---------------|
| `opencode-model-router.overrides.jsonc` | **Tiers**: `fast`/`medium`/`heavy` je Modell, `variant`, `costRatio`, `steps`, `whenToUse`; dazu `activePreset` und weitere Presets | Plugin `opencode-model-router` |
| `hestia-accounts.jsonc` | **Konten und Policy**: `active`, `accounts[]` mit `keyRef`, `policy` (Modus, Balance, expiring), `display`, `providers` | Hestia (`accounts.py`), CI-Workflows, `startup.sh` |
| `hestia-fallbacks.json` | Ausfallmodell je Tier (Model + Variant) | Hestia (`failover.py`), CI |
| `hestia-hermes.jsonc` | Hermes-Modell, Fallback-Kette, Pool-Regeln, Profil-Overrides, erweiterte Sektionen (`agent`, `providers`, `platform_toolsets`, `platforms`, `skills`) | Hestia (`hermes.py`), Workflow `apply-hermes` |
| `hestia-primary-agents.json` | Agent→Modell-Zuordnung für `build` und `plan` | Hestia (`/api/config`) |
| `hestia-failover.jsonc` | **Ausfallschutz-Einstellungen**: `enabled`, `threshold`, `intervalSeconds`, `timeoutSeconds`, `quarantineHours` | Hestia (`failover.py`) |
| `hestia-model-health.json` | **Modell-Gedächtnis**: Zustand je Tier sowie Fehlschlagsserie, Fehlerart (Kontingent/Ausfall) und Quarantäne je Modell | Hestia (`failover.py`), Panel-Anzeige |
| `hestia-suggest.jsonc` | **KI-Vorschlag-Automatik**: `enabled`, `checkIntervalSeconds`, `cooldownSeconds`, `analysisModel` | Hestia (`suggest.py`) |
| `hestia-benchmarks.jsonc` | **Modell-Benchmarks**: `enabled`, `refreshDays`, `fields`, `aliases` (Quelle OpenRouter) | Hestia (`benchmarks.py`) |
| `dcp.jsonc` | **DCP-Kontext-Schwellenwerte**: `enabled`, `compress.maxContextLimit`/`minContextLimit`, `modelMaxLimits`/`modelMinLimits` | Plugin `@tarquinen/opencode-dcp` (global kopiert von `startup.sh`), Hestia (`dcp.py`) |

Das Overrides-File ist JSONC (Kommentare erlaubt) und wird vom Router-Plugin per
**cwd-Suche nach oben** bis zur Repo-Root gefunden. Deshalb braucht kein Workspace
einen Symlink und keinen Cache-Eingriff — jedes Container-Arbeitsverzeichnis im Repo
zieht automatisch dieselbe Datei.

### Der aktive Account: genau eine Quelle

**Der aktive OpenCode-Go-Account steht in `.opencode/hestia-accounts.jsonc`**, im Feld
`active`. Das ist die einzige Quelle.

OpenBao `secret/data/mcp/opencode-go` enthält **ausschließlich die Keys**
(`default1`, `default2`, `default3`). Ein dort historisch ebenfalls vorhandenes Feld
`active` wird **nicht mehr gelesen und nicht mehr geschrieben** — es bleibt nur als
Altlast in OpenBao bestehen und ist ohne Wirkung.

Warum die Verlagerung? Ein Attribut, das zwei Systeme pflegen, driftet. Der alte
Ablauf hatte Hestia und OpenBao beide als Schreiber; wenn eins der beiden ausfiel,
konnten beide „der aktive Account sein". Jetzt schreibt nur noch Hestia, und der
CI-Workflow verteilt daraus den Key.

`hestia-accounts.jsonc` im Repo enthält außerdem die Konto-IDs `default1`/`default2`/
`default3` mit `keyRef` auf das jeweilige OpenBao-Feld — aber keine Schlüsselwerte.

## REST-Endpunkte

Aus `hestia/backend/server.py`. Alle Endpunkte außer `/api/health` verlangen
Autorisierung; ein GET auf einen POST-only-Endpunkt liefert 405 mit Klartext-Hinweis.

### GET

| Pfad | Antwort |
|------|---------|
| `/api/health` | `status` (`ok`/`degraded`), Erreichbarkeit von OpenCode-Server und GitHub, Repo, Overrides-Pfad, `gatewayReachable` (Boolean-Ampel des LiteLLM-KI-Gateways). **Bewusst unauthentifiziert** — monitoring-freundlich, keine sensiblen Inhalte |
| `/api/catalog` | Live-Modellkatalog + erlaubte Provider + aktiver Preset-Provider; zusätzlich `benchmarks` je Modell und `benchmarksStatus` |
| `/api/benchmarks/status` | Benchmark-Cache: Quelle, Datenstand/Alter, Anzahl, fehlende Modelle |
| `/api/config` | aktiver Preset, Tiers, effektive Primary-Agents, Fallbacks, verfügbare Modes, Git-SHA und HTML-URL der Overrides |
| `/api/rollout/status` | Rollout-Fortschritt: `pending` (Phasen + Run-Info + Elapsed), `last` (letzter abgeschlossener Run), `events` (letzte 20 Rollout-Ereignisse), `workflow`; zusätzlich Abwärtskompatibilitätsfelder des letzten Laufs (`run_number`/`status`/`conclusion`/`html_url`/`event`/`created_at`) |
| `/api/failover/status` | Auto-Failover-Zustand |
| `/api/suggest/status` | KI-Vorschlag-Zustand (läuft gerade? welches Modell, welcher Versuch, Laufzeit) + `auto` (Automatik-Einstellungen, Fingerprint, nächste Prüfung) + `proposal` (letzter automatischer Vorschlag) |
| `/api/accounts`, `/api/accounts/status` | Kontostand, Restbudget je Fenster, `isActive`, `expiring`, Modus |
| `/api/hermes`, `/api/hermes/status` | aktuell an Hermes verteiltes Modell, Fallback-Kette, Pool |
| `/api/gateway/health` | KI-Gateway (LiteLLM): `gateway` (Ampel `up`, Latenz ms, Liveliness/Readiness-Checks, Zeitstempel), `models` (Modell-Aliase via Virtual-Key, `null` ohne `GATEWAY_API_KEY`) und `usage` (Requests/Tokens/Kosten/Fehler der letzten 24 h + letzter Request + je Modell, aus `LiteLLM_SpendLogs`; `null` ohne `GATEWAY_DB_DSN`, `ok:false` mit `reason` bei DB-Fehler). Payload wird serverseitig 30 s gecacht |
| `/api/dcp` | DCP-Kontext-Schwellenwerte (`enabled`, `maxContextLimit`, `minContextLimit`, `modelMax/MinLimits`) + Pfad der SOT |
| `/api/knowledge` | Knowledge-Panel (obsidian-rag): `health` (Service/TEI/Qdrant-Chips, Index-Stats `files`/`chunks`/`dim`/`chunker_version`, Ingest `last_ok_age_s`/`last_mode`/`last_error`/`running`), `status` (Admin-Status: `running_job`, Historie, `active_collection`/`previous_collection`), `reachable`/`configured`/`error`. `/health` ist key-frei; ohne `KNOWLEDGE_ADMIN_TOKEN` bleibt der Health-Teil sichtbar und der Admin-Status degradiert auf `null` + `status_error` „token fehlt" |

### POST

| Pfad | Wirkung |
|------|---------|
| `/api/apply` | Tier-Konfiguration validieren + committen + Rollout auslösen (Änderung → Commit → Push-Run; unverändert → Dispatch-Run). Antwort enthält `rollout: {started, pending, …}` — `applied` bleibt auch bei Rollout-Fehlern `true` |
| `/api/suggest` | KI-Modellvorschlag starten (asynchron) |
| `/api/suggest/settings` | KI-Vorschlag-Automatik speichern (SOT-Commit, wirkt sofort) |
| `/api/failover/check` | Failover-Probe sofort ausführen |
| `/api/failover/settings` | Ausfallschutz-Einstellungen speichern (SOT-Commit, wirkt sofort) |
| `/api/benchmarks/refresh` | Benchmarks sofort bei OpenRouter neu holen (read-only, gecacht) |
| `/api/accounts/check` | Budget aller Konten sofort neu abfragen |
| `/api/accounts/switch` | manueller Kontowechsel |
| `/api/hermes/apply` | Hermes-Konfiguration verteilen |
| `/api/dcp/settings` | DCP-Schwellenwerte + Aktiv-Schalter speichern (SOT-Commit, Rollout) |
| `/api/rollout` | Force-Rollout (Workflow-Dispatch, kein Commit); **409**, wenn bereits ein Rollout läuft |
| `/api/knowledge/reindex` | Reindex bei obsidian-rag anstoßen (`scope` `incremental`\|`full`, Validierung → **400**); **409** „job läuft bereits", wenn ein Job läuft; **502**, wenn der Dienst nicht erreichbar ist |
| `/api/knowledge/search` | RAG-Testsuche im Knowledge-Index (`query` nicht leer, `top_k` 1–10 → sonst **400**); Antwort mit `hits` (Pfad/Titel/Score/Snippet), `top_score`, `margin`, `escalate`, `took_ms` |
| `/api/knowledge/rollback` | Auf die vorherige Qdrant-Collection zurückrollen; **409**, wenn es keine vorherige Collection gibt |

## Knowledge-Panel (obsidian-rag)

Das Tab **Knowledge** beobachtet und steuert den externen RAG-Dienst
**obsidian-rag** (FastAPI im LAN, indiziert die Obsidian-Vault-Markdown-Dateien
in Qdrant; Hestia selbst hält keinen Index). Hestia ist dabei reiner
Thin-Client: alle Aufrufe über stdlib `urllib.request` (eigener User-Agent,
10-s-Timeout, wirft nie — degradiert auf `reachable:false`/`status:null`).

| Bestandteil | Beschreibung |
|------|---------|
| Status | Health-Chips Service/TEI/Qdrant (grün/rot), Modell + Embedding-Dim + Chunker-Version; Index-Stats (Dateien, Chunks), aktive Collection (+ vorherige) und Alias; Ingest mit human-readable `last_ok_age` (rot/Drift-Warnung ab > 15 min), Modus, `last_error`, `running` |
| Aktionen | **Inkrementell** und **Voll-Reindex** (mit `confirm()`) → `POST /api/knowledge/reindex`; **Rollback** nur klickbar, wenn eine `previous_collection` existiert. Danach pollt das Panel `GET /api/knowledge`, bis `running_job` wieder `null` ist |
| Testsuche | `POST /api/knowledge/search` mit Query-Box (top_k 5) — Trefferliste (Pfad, Score, Snippet) plus `top_score`/`margin`/`escalate`-Badge/`took_ms` |
| Backend | `hestia/backend/knowledge_panel.py` — Fehlerkonvention `(http_status, payload)`; Validierungsfehler (`scope`, leere Query, `top_k` außerhalb 1–10) werfen `ValueError` → server.py antwortet **400**. Testbar ohne Netz (`base_url`/`token` sind injizierbar), Tests: `hestia/ci/test_knowledge_panel.py` (CI-Schritt „Knowledge-Panel testen (kein Netz)") |

### Env-Variablen (hestia-Service in `hestia/docker-compose.yml`)

| Variable | Bedeutung |
|------|---------|
| `KNOWLEDGE_URL` | Base-URL des obsidian-rag-Dienstes (Default `http://10.0.10.10:8390`) |
| `KNOWLEDGE_ADMIN_TOKEN` | Admin-Token für `/admin/*` (Header `X-Admin-Token`) — nur in der .env auf dem Coder-Host. **Fehlt er, bleibt das Panel benutzbar**: `/health` zeigt den Status, die Admin-Aktionen melden klar „token fehlt" statt Crash |

## Rollout-Fortschritt

Sowohl ein Force-Rollout (`POST /api/rollout`) als auch das Anwenden einer
Tier-Änderung (`POST /api/apply`) laufen in denselben Live-Fortschritt — gleiches
Muster wie beim Konto-Wechsel (`switchPending`). Zustandsquelle ist
`hestia/backend/rollout.py`; abgefragt wird der Stand über `GET
/api/rollout/status`.

**Phasen** (`pending.phase`, Panel zeigt Leiste + Elapsed + Run-Link):
`wait-run` → `running` → `done`; Fehler bzw. Timeout endet in `failed` (mit
Fehlergrund inkl. Run-URL). Beispiel:

```jsonc
{
  "pending": {
    "workflow": "rollout.yml",
    "mode": "dispatch",        // "dispatch" (Force) | "push" (Apply)
    "phase": "running",        // wait-run | running | done | failed
    "startedAt": 1762160000.0, // Unix-Sekunden
    "runId": 4242424,
    "runNumber": 47,
    "runUrl": "https://github.com/…/actions/runs/4242424",
    "headSha": "cafef00d…",    // gesetzt bei mode=push (Commit-SHA)
    "error": null,             // Fehlergrund bei failed
    "elapsed": 12.3,           // s — läuft live mit, friert bei done/failed ein
    "by": "manual",
    "reason": "force"
  },
  "last": { "runId": "…", "runNumber": "…", "runUrl": "…", "conclusion": "success",
            "workflow": "rollout.yml", "at": "…", "duration": 38.4 },
  "events": [ { "at": "…", "type": "rollout|rollout-ok|rollout-error", "…": "…" } ],
  "workflow": "rollout.yml",
  // Abwärtskompatibilität (altes „Letzter Rollout“-Badge):
  "run_number": 47, "status": "completed", "conclusion": "success",
  "html_url": "…", "event": "push", "created_at": "…"
}
```

**dispatch vs. push:** Ein Force-Rollout dispatcht `rollout.yml` direkt; der
Verifikations-Thread sucht den Run per `event=workflow_dispatch`. Apply mit
Änderung macht KEINEN Dispatch — der Commit-Push feuert den Workflow selbst;
der Run wird deshalb über den Parameter `head_sha` (Commit-SHA) gefunden, damit
nicht der VORHERIGE Run abgefangen wird (und keine doppelten Rollouts
entstehen). Apply „unverändert“ nutzt den Dispatch-Weg.

**409 bei laufendem Rollout:** Max. 1 gleichzeitiger Rollout. Läuft bereits
einer (Phase `wait-run`/`running`), antworten `POST /api/rollout` und ein neuer
Anstoßen mit HTTP 409 — Body enthält `error: "Rollout läuft bereits"` und das
aktive `pending`. Abgeschlossene Pendings (`done`/`failed`, ~180 s nachlesbar)
blockieren nicht.

## Ablauf „Anwenden"

Der Weg von einer Panel-Änderung bis zu einem laufenden Modell:

```
Panel-Änderung
   → POST /api/apply
   → Validierung gegen den Live-Katalog (Modell existiert noch? Provider erlaubt?)
   → Commit via GitHub Contents API auf master
   → CI: validate-hestia-config.yml   (Schema-/Werteprüfung der SOT-Dateien)
   → CI: rollout.yml                   (SSH vom Self-hosted Runner auf den Coder-Host)
   → Container infrastructure / general / muellerconnect neu starten
   → entrypoint zieht frisches Repo
   → Overrides aktiv
```

Der Container-Neustart ist deshalb nötig: `startup.sh` setzt das Service-Env bei
jedem Start neu, und das Plugin liest die Overrides beim Prozessstart.

## Budget, Konten und Policy

### Quoten

Je Konto liefert die OpenCode-Go-Usage-API (`https://opencode.ai/zen/go/v1/usage`)
den Verbrauch für drei Fenster: **rolling**, **weekly**, **monthly**.

`checkIntervalSeconds` (Standard 300 s) legt das Abfrageintervall fest. Die
Anzeige-Schwellen stehen unter `display`:

- `barMetric` — `used` (Balken zeigt Verbrauch) oder `free` (Restbudget)
- `warnBelowPercentFree` — gelbe Warnstufe
- `criticalBelowPercentFree` — rote/kritische Stufe (`0` = erschöpft)

### Ablauf-Bevorzugung („use it or lose it")

Ein Wochen- oder Monatsfenster, das sich bald zurücksetzt, ist wertlos, wenn es
unerreicht bleibt. Hestia bevorzugt deshalb ein solches Konto, solange es noch
Restbudget hat. Konfiguriert in `policy.expiring`:

| Feld | Wirkung |
|------|---------|
| `enabled` | Bevorzugung an/aus |
| `withinHours` | „bald" = Reset in ≤ X Stunden |
| `windows` | welche Fenster zählen — bewusst **nicht** `rolling`/5 h |
| `minRemainingPercent` | nur bevorzugen, wenn noch ≥ X % frei sind |

Gesperrte Abos sind **ausgenommen**: Steht irgendein Fenster des Kontos bei 0 %
frei (Status `rate-limited`), lässt es sich nicht leerverbrauchen — das Panel
markiert es dann auch nicht mit `⚡`. Die Empfehlung bleibt in diesem Fall bei
den Regeln 2 und 3 (Erschöpfung/Ausgleich).

Die Bevorzugung gilt, **bevor** die Ausgleichs- und Erschöpfungsregeln greifen. Eine
abgelaufene Bevorzugung im aktiven Konto wird also nicht zurückgenommen.

### Auto-Kontowechsel

`policy.mode` steuert das Verhalten:

- `auto` — Wechsel ohne Rückfrage
- `notify` — Vorschlag mit Bestätigung
- `off` — nur manuell über das Panel

Auslöser in dieser Reihenfolge:

1. **Bevorzugung** (`policy.expiring`, siehe oben)
2. **Erschöpfung** — `switchWhenExhausted` bei 0 % frei bzw. Status `rate-limited`
   in irgendeinem Fenster → Zielkonto mit dem meisten Restbudget
3. **Ausgleich** (`policy.balance`) — aktiv, wenn der Verbrauch des aktiven Kontos in
   Woche/Monat um `maxSpreadPercentPoints` über dem Durchschnitt der anderen liegt
   und das Zielkonto mindestens `minHeadroomPercent` frei hat

`cooldownSeconds` (Standard 1800) setzt den Mindestabstand zwischen zwei Wechseln —
das Panel selbst kann den Wert als Env `HESTIA_SWITCH_COOLDOWN` überschreiben.

Mechanik eines Wechsels:

```
accounts.py → switch_account()
  → schreibt "active" in .opencode/hestia-accounts.jsonc  (SOT, atomar via GitHub Contents API)
  → dispatcht .github/workflows/switch-account.yml
  → hestia/ci/switch-account.sh
      liest den Key des neuen aktiven Kontos aus OpenBao
      opencode service set env OPENCODE_API_KEY   je betroffenem Container
      KEIN Container-Neustart
```

Der CI-Run verifiziert den Wechsel **vor dem `active`-Wechsel zum Zielkonto** über den
Mini-Modellaufruf am Ende von `switch-account.sh` (inklusive `--fix`-Selbstheilung
gegen gespeicherte opencode.db-Credentials). Der Check bekommt das Zielkonto per
`OC_EXPECT_ACCOUNT` aus dem Workflow-Input — **nicht** aus der SOT, die in diesem
Moment noch das alte Konto enthält. Ohne diesen Override heilte `--fix` die Container
sonst auf das alte Konto zurück, der Lauf war grün und SOT/Container liefen dauerhaft
auseinander (Vorfall 2026-11-30: SOT `default1`, Container `default3` mit HTTP 429).
Erst nach erfolgreicher CI-Verifikation
setzt das Panel `active`/`lastSwitch` und schreibt die SOT; bei Fehlschlag bleibt der
bisherige Account aktiv (Event `switch-error` mit Run-Link), und der Fehlversuch löst
**keinen** Cooldown aus — manuelle Wechsel dürfen sofort wiederholt werden. Nur die
**Automatik** (`mode=auto`) backt nach aufeinanderfolgenden Fehlern exponentiell ab
(`HESTIA_SWITCH_BACKOFF_BASE`, Default 900 s, verdopplend bis zu einem Cap von 6 h
via `HESTIA_SWITCH_BACKOFF_MAX`) und setzt den Backoff bei Erfolg zurück — so kann
ein hartnäckiger CI-Fehler nicht alle `checkIntervalSeconds` erneut dispatchen und
GitHub-Mails fluten. Der `cooldownSeconds`-Cooldown gilt für alle Wechsel; das
Panel bietet bei 409 „Cooldown aktiv" einen bewussten Force-Retry (`force: true`) an.

Das Key-Lesen in `switch-account.sh` lief seit 2026-10-30 mit `python3 -I` über
stdin statt als Heredoc-Datei in /tmp — eine Fremd-/Schad-Datei `/tmp/<modul>.py`
kann sonst ein Stdlib-Modul verdrängen (damaliger Ausfall: „Exit 1 nach 50 ms" bei
jedem Switch-Run). Seit 2026-11 prüft das Skript zusätzlich den HTTP-Status:
403 (ungültiger Token / Policy fehlt), 404 (Secret fehlt) und andere Codes
bekommen eigene, eindeutige Fehlermeldungen statt des irreführenden
„Kein Key für Konto".

### Runner-Token (OpenBao, Policy runner)

Der CI-Job liest den Key mit einem **periodischen OpenBao-Token** aus
`/opt/docker-compose/github-runner/openbao-switch.token` (0600). Der Token hat
die Policy **`runner`** (read auf `secret/data/mcp/opencode-go` +
`auth/token/renew-self`) und eine Period von **720 h** — periodische Token
laufen ab, wenn sie nicht erneuert werden.

- **Erneuerung:** `hestia/ci/renew-openbao-token.sh` (`POST auth/token/renew-self`,
  Increment 720 h) liegt auf dem Docker-Host unter
  `/opt/docker-compose/github-runner/renew-openbao-token.sh` und wird vom
  bestehenden Runner-Watchdog (`/opt/docker-compose/github-runner/watchdog.sh`,
  systemd-Timer `runner-watchdog.timer`, Takt 5 min) **höchstens 1× pro Tag**
  aufgerufen — Stamp `/var/lib/openbao-token-renew.stamp`, Wiederholung also
  auch nach einem Host-Neustart. Es ist jederzeit gefahrlos lauffähig und gibt
  den Token nie aus.
- **Anlegen** (einmalig, mit Root-Token):
  `bao token create -policy=runner -period=720h -display-name=github-runner-switch`
  → Client-Token in die Datei oben, `chmod 600`.
- **Symptom, wenn der Token stirbt:** der CI-Job schlägt in unter einer Sekunde
  fehl (OpenBao antwortet HTTP 403) — früher mit der irreführenden Meldung
  „Kein Key für Konto"; `switch-account.sh` meldet das jetzt explizit
  („OpenBao verweigert (HTTP 403): Token … ungültig oder Policy 'runner' fehlt").


`coder-templates/shared/startup.sh` legt bei jedem Container-Start
**`/etc/opencode-go.env`** an (umask 077, chmod 600, root, idempotent überschrieben):
`export OC_GO_DEFAULT1..4` (nur non-empty Felder) und `OC_GO_ACTIVE_FIELD` (Spiegel
der SOT). `oc-go` liest daraus; `/etc/opencode.env` (BAO/GITHUB/NTFY-Token-File)
dient nur in Altcontainern als Fallback.

## Selbstheilung

### Credential-Kette — `verify-oc-credentials.yml`

Der Workflow `hestia/ci/check-oc-credentials.sh --fix` prüft und heilt die
Kette, die nach einem Kontowechsel am ehesten bricht. Er ist auf **alle 30 Minuten**
getaktet — **in der Praxis aber deutlich seltener**: GitHubs Zeitplan ist „best
effort" (gemessen am 2026-10-14: nur **6 Läufe in 24 h**, Lücken bis ~5,5 h). Die
**verlässliche** Absicherung ist der Key, den `coder-templates/shared/startup.sh`
bei **jedem** Container-Start setzt; der Workflow ist das zusätzliche Sicherheitsnetz
für den Fall, dass sich *während* des Betriebs ein gespeicherter Account
dazwischenschiebt. Anlass war ein Fehler vom
2026-10-13, bei dem OpenCode v2 Credentials in `opencode.db` speichern konnte
(`opencode auth login`) — ein gespeicherter Account **überschriebt dann die
ENV-Variable** `OPENCODE_API_KEY`, und der Wechsel wird wirkungslos, ohne dass irgendwo
ein Fehler sichtbar wird. Zusätzlich ist `/root/.config/opencode/service.json`
**ephemer**: nach einem Container-Neustart fehlt der Key im Service-Env.

Geprüft wird (Exit 1 bei Verstoß), je Container:

1. Für die Integration „OpenCode Go" existiert **kein** gespeichertes (`stored`)
   Credential, nur `environment` — sonst greift das Shadowing.
2. `OPENCODE_API_KEY` in der `.bashrc` entspricht dem Key des in der SOT als `active`
   markierten Kontos — Vergleich über **sha256**, der Key wird nie ausgegeben.
3. Der Key steht im Service-Env (`service.json`).
4. Ein Mini-Modellaufruf mit dem `active`-Key antwortet mit HTTP 200 (Konto nutzbar,
   nicht gesperrt und nicht ohne Guthaben).

`--fix` zieht einen fehlenden oder abweichenden Key im Service-Env und in
`/root/.bashrc` (dedupliziert) nach. Zusätzlich entfernt `--fix` gespeicherte
(`stored`) „OpenCode Go"-Credentials automatisch per
`opencode auth logout 'OpenCode Go' '<Credential-Label>'` — sie überstimmen
sonst die ENV-Variable (Shadowing) und heilen sich sonst nie von selbst. Der
Credential-Label kann Leerzeichen enthalten und wird beim Parsen als alles
zwischen der Provider-Spalte und dem Status-Token gelesen; im Log erscheint
nur das Label, nie ein Secret. Nach dem Logout prüft der Check direkt erneut —
liegen noch `stored`-Zeilen vor, bleibt der Lauf rot mit Hinweis auf den
manuellen Befehl.

`hestia/ci/switch-account.sh` nutzt diesen Check als Verifikations-Gate: ist
die CI rot (z. B. weil in `opencode.db` noch ein gespeichertes „OpenCode Go"-
Credential liegt), ist der Wechsel nicht angekommen — das Panel übernimmt
`active` erst nach erfolgreicher Verifikation. Real passiert in Run #33: ein
gespeicherter „OpenCode Go"-Account machte den Wechsel unwirksam; seit Run #34
entfernt `--fix` solche Credentials selbstständig („Geht"-Label), danach war
der Wechsel grün.

### Service-Env bei jedem Container-Start

Weil `service.json` ephemer ist, setzt `coder-templates/shared/startup.sh` den Key des
aktuellen Kontos bei **jedem** Container-Start neu
(`opencode service set env OPENCODE_API_KEY`). Das ist die Gegenmaßnahme, die einen
Neustart von einem Selbstheilungs-Fall befreit.

### `oc-go` — lokaler Kontowechsel

Im Container gibt es ein Shell-Kommando zum manuellen Umschalten, ohne Panel:

```bash
oc-go list            # Konten + Key-Status + aktives Konto aus 3 Quellen
oc-go status          # list + Prüfung gespeicherter opencode.db-Credentials
oc-go use default1    # Key lokal setzen (Test-Umschaltung) + Mini-Verifikation
oc-go use default2
oc-go use default3
oc-go repair [name] [key]   # Notfall-Reparatur mit manuellem Key
```

`oc-go list`/`oc-go status` ermitteln das aktive Konto aus **drei Quellen** und
zeigen je Quelle ✓/✗ — bei Abweichung eine zentrale Warnung
(`⚠ ABWEICHUNG: SOT=default2, Shell=default1, Service=…`):

1. **SOT** — das Feld `active` in `.opencode/hestia-accounts.jsonc` des
   Repo-Checkouts (Priorität `$OC_REPO_ROOT`, sonst `/home/*/opencode-coder-env`;
   Fallback auf `OC_GO_ACTIVE_FIELD` aus `/etc/opencode-go.env`),
2. **Shell** — die `export OPENCODE_API_KEY=`-Zeile in `/root/.bashrc`,
3. **Service** — `opencode service env` (via `service.json`).

`oc-go status` prüft zusätzlich, ob in `~/.local/share/opencode/opencode.db`
ein **gespeichertes** „OpenCode Go"-Credential liegt (schreibgeschützte sqlite3-Abfrage) —
dieses würde die ENV-Variable überstimmen (siehe „Credential-Kette" oben). Der
Wechsel über `use` verifiziert den Key danach per Mini-Usage-Request gegen
`https://opencode.ai/zen/go/v1/usage` (200 = ok, 401/403 = Key falsch,
404 = Konto nicht abonniert) und zeigt bei Fehlschlag eine klare Warnung.

Der Wechsel schreibt `.bashrc` (deduppt) und das Service-Env sowie
`/etc/opencode-go.env` — **kein** OpenBao-Schreibzugriff, kein Container-Neustart.

### `oc-go repair` — Notfall-Reparatur

Wenn das Panel nicht erreichbar ist und weder SOT noch env-Datei weiterhelfen:

```bash
# interaktiv (Key-Eingabe ohne Echo):
oc-go repair default2
# oder komplett als Argument (scripted):
oc-go repair default2 'oc_sk_…'
```

Validierung: Key darf nicht leer sein, muss >= 40 Zeichen lang sein und mit
`oc_sk_` beginnen (sonst Fehler + Exit 1). Danach setzt `repair` den Key in
`/root/.bashrc` (deduppt, genau eine Zeile), exportiert ihn für die Shell, setzt
das Service-Env (`opencode service set env OPENCODE_API_KEY`) und — wenn ein
Konto-Name angegeben war — `OC_GO_ACTIVE_FIELD=<name>` in `/etc/opencode-go.env`.
Der Key erscheint **nicht** im Log (nur Länge + Präfix) und nicht in der
Shell-History. Weicht der eingegebene Key vom hinterlegten Mapping-Key ab, wird
nur gewarnt — der manuelle Key hat beim Repair Vorrang.

Danach läuft dieselbe Usage-Verifikation (HTTP-Code-Ausgabe) und die Frage
**„OpenCode-Service jetzt neu starten? [j/N]"** — Default ist **NEIN**, weil jeder
Service-Neustart laufende Sessions abbricht; bei `j` folgt `opencode service restart`.

Ein `oc-go default` gibt es **nicht mehr**; der Aufruf wird mit einer Fehlermeldung
abgewiesen. Welcher Account aktiv ist, steht im SOT-Feld `active` — nicht in einer
Konfiguration, die ein einzelnes `oc-go` nachträglich divergieren könnte.

## Failover

**Ereignisgesteuerter Ausfallschutz (2026-11-08):** Hestia betreibt einen
Ereignis-Watcher, der den SSE-Strom des OpenCode-Servers
(`GET {OC_SERVER_URL}/api/event`, Basic-Auth — Client bereits vorhanden)
mitliest. Er filtert `session.execution.failed`-Events und klassifiziert den
fehler nach seinem Typ — OpenCode meldet Fehler typisiert **inklusive exakter
Reset-Zeit** (`Session.StructuredError`):

| Fehlertyp | HTTP | Reaktion |
|-----------|------|----------|
| `provider.free-limit` — Gratis-Kontingent erschöpft | 429, mit `retryAfterMs` (rollierendes ~8-h-Fenster) | **Sofort-Swap** auf das Ausweichmodell (Schwelle 1, keine Probe); Rückweg per **Timer** = `now + retryAfterMs` |
| `provider.quota` — Konto leer | 402 | Swap, **kein** Auto-Rückweg (dauerhaft) |
| `provider.no-route` — gesetzte Variante gibt es für das Modell nicht (neue Klasse `variant`) | — | **Variante aus dem Preset räumen** und es erneut probieren: kein Wechsel auf das Ausweichmodell, keine Fehlschlagserie, genau ein sync-Rollout (idempotent, sofern die Variante ungültig war) |
| sonstige echte Ausfälle (Klasse `other`) | — | bestehende Fehlerschwelle (2) wie bisher |

Fällt der SSE-Strom aus oder fehlt `retryAfterMs`, greift als Sicherheitsnetz
die **Watchdog-Probe**: sie startet **sofort beim Verlust des Ereignis-Streams**
und läuft danach höchstens **1×/h** auf den aktiven Tier-Modellen (statt wie
früher alle Tiers alle 3 h).

**Propagation ohne Neustart:** Der Swap committet die Tier-Modelle nach
`.opencode/opencode-model-router.overrides.jsonc`. `hestia/ci/sync.sh`
(Workflow `sync.yml`, rein manuell) ersetzt dann **die drei Router-Dateien** in
den laufenden Coder-Containern — Overrides (Tier-Modelle),
`.opencode/hestia-fallbacks.json` (Ausfallmodelle) und
`.opencode/hestia-primary-agents.json` (hergeleitete Agenten) — je Datei per
`git show FETCH_HEAD:<Datei> > <Datei>`, ohne `reset --hard` und ohne
Container-Neustart (`rollout.yml` behält den Restart-Pfad für echte
Deployments). Das Router-Plugin liest die Overrides
live neu (Cache-Fingerprint über mtime/size) — der **nächste Prompt** fährt
bereits das neue Modell; ein laufender Agent wird nicht gestört.

> **Bewusste Grenze:** Hestia reagiert nur **zwischen** Ausführungen. Ein
> Agent, der genau im Moment des Limits läuft, bricht ab; erst der nächste
> Prompt läuft auf dem bezahlten Modell. Lückenloses Überleben mitten im Lauf
> leistet nur ein Retry-Proxy — bewusst zurückgestellt.

**Zustandsautomat je Tier:** Default-Zustand = das **Gratis-Modell** (Kosten
0/0); `heavy` läuft als Ausnahme von vornherein auf dem bezahlten
`opencode-go/glm-5.3` (Variante `high`). Wird ein Tier auf ein Gratis-Modell
gesetzt, hinterlegt Hestia das **bezahlte Gegenstück** als Ausfallmodell in
`.opencode/hestia-fallbacks.json` (Model + Variant je Tier). Dieses Ausfallmodell
lässt sich im **Tier-Editor** je Tier auch **manuell** wählen — oder bewusst auf
„kein Ausfall-Modell" setzen; die Auswahl wird mit dem Tier-Update committet.

Beim `free-limit`-Event wechselt das Tier **sofort** (Schwelle 1, ohne Probe) auf
das bezahlte Ausfallmodell — das Preset zeigt es für die Dauer des bezahlten
Fensters als **primäres Tier-Modell**, und nach Ablauf des Termins springt der
Rückweg automatisch auf das Gratis-Modell zurück (siehe unten). Der Zustand liegt
im Modell-Gedächtnis `.opencode/hestia-model-health.json`:

| Feld in der Health-Datei (`health.tiers[tier]`) | Bedeutung |
|---|---|
| `primaryModel` / `primaryVariant` | Primärmodell samt Version, auf das der Rückweg zurückwechselt |
| `paidReason` | Grund des Swaps (`free_limit`, `quota` oder `outage`) |
| `paidUntil` | Rückweg-Termin = Empfangszeitpunkt + `retryAfterMs`; nur beim `free_limit`-Swap gesetzt |
| `swappedAt` | Zeitpunkt des Swaps |

Der **Rückweg** läuft zeitgesteuert über `check_returns()` — der Failover-Loop
ruft es jeden Tick auf (max. alle ≤ 60 s): ist `paidUntil` erreicht, wechselt
die Funktion auf `primaryModel`/`primaryVariant` zurück — bewusst **ohne
Modell-Probe**: nach Ablauf von `retryAfterMs` ist das Gratis-Kontingent wieder
offen, ein Zusatz-Turn würde nur kosten.
Quota-Swaps haben kein `paidUntil` und bleiben daher dauerhaft. Ein einmaliger
sync-Rollout verteilt die Rückkehr an alle Container.

| Tier | Primär | Ausweich (bezahltes Ausfallmodell) |
|------|--------|-----------------------------------|
| `fast` | `opencode/deepseek-v4.1-flash-free` | `opencode-go/deepseek-v4.1-flash` |
| `medium` | `opencode/glm-5.3-flash-free` | `opencode-go/glm-5.3-flash` |
| `heavy` | `opencode-go/glm-5.3` (Variante `high`) | `opencode-go/qwen3.8-max#xhigh` |

> `heavy` ist bewusst kein Gratis-Primärmodell — das Zen-Guthaben für
> `opencode/gpt-6.1-sol` ist leer, deshalb läuft das Tier direkt auf dem
> bezahlten `opencode-go/glm-5.3#high` und wählt bei echtem Ausfall
> `opencode-go/qwen3.8-max#xhigh`.

Bei erschöpftem Gratis-Kontingent schaltet der Auto-Failover auf das bezahlte
Modell (sofort beim `free-limit`-Event, zurück per Timer — siehe oben). Die
Schwellen und Prüfintervalle stehen in `.opencode/hestia-failover.jsonc` und
sind im Tier-Editor einstellbar (`POST /api/failover/settings`); die Env-Variablen dienen
nur noch als Startwerte, wenn die SOT fehlt:

| Einstellung | Feld in der SOT | Startwert (Env) | Wirkung |
|-------------|-----------------|-----------------|---------|
| Auto-Failover | `enabled` | `HESTIA_AUTO_FAILOVER` (`0`) | `false` = nur manuell (Panel-Button), `true` = automatisch beim Event-/Probe-Lauf |
| Prüfintervall | `intervalSeconds` | `HESTIA_PROBE_INTERVAL` (`900`) | Intervall der Watchdog-Wiederholung (60..86400 s; der Watchdog selbst läuft höchstens 1×/h) |
| Fehlerschwelle | `threshold` | `HESTIA_FAIL_THRESHOLD` (`2`) | Fehlversuche bis zum Umschalten (1..10) |
| Probe-Timeout | `timeoutSeconds` | `HESTIA_PROBE_TIMEOUT` (`35`) | Zeitfenster je Probe (5..300 s) |
| Modell-Quarantäne | `quarantineHours` | `HESTIA_QUARANTINE_HOURS` (`6`) | Stunden, in denen ein mehrfach echt ausgefallenes Modell nicht als Ausweich-Ziel gewählt wird (0..72; `0` = aus) |

Änderungen wirken **sofort**: Beim Umschalten von `enabled` startet bzw. stoppt der
Hintergrund-Thread live, Intervall und Schwelle werden je Iteration neu gelesen —
ein Container-Neustart ist nicht nötig.

> **Betriebshinweis (2026-10-14):** Die SOT **übersteuert** die Env-Variable
> `HESTIA_AUTO_FAILOVER`. Ein `"enabled": false` in `.opencode/hestia-failover.jsonc`
> schaltet die Automatik still ab — die Env-Variable (z. B. `HESTIA_AUTO_FAILOVER=1`
> aus `.env`) dient nur noch als Startwert, wenn die SOT fehlt. Beim Auto-Swap
> werden auch die **hergeleiteten Primary-Agents** (`build`/`plan`) auf das neue
> `@medium` gezogen; manuell gesetzte Agenten bleiben unangetastet. Ohne die
> SOT-Synchronisierung wäre ein Failover nur für die Subagent-Tiers wirksam
> gewesen, nicht für die Chat-Agenten.

Status über `/api/failover/status`, Ereignis-Historie per `GET /api/failover/events`,
Sofort-Prüfung per `POST /api/failover/check`.

### Warum der Wächter nicht mehr grundlos neu startet

Der Wächter wechselt nur noch, wenn der Wechsel tatsächlich etwas ändert. Jede
Regel schließt einen konkreten Fehlfall aus, der zuvor stündlich Rollouts mit
Container-Neustarts auslöste, ohne dass sich etwas geändert hatte:

| Regel | Verhindert |
|-------|-----------|
| **Kontingent ≠ Ausfall** — ist das aktive Konto erschöpft/rate-limited (429), passiert nichts; das Feld übernimmt `accounts.py` (Kontowechsel) | Modellwechsel, der gegen ein leeres Kontingent nichts hilft |
| **Kein No-op-Swap** — steht das Tier schon auf seinem Ausweich-Modell, wird nicht committet; `github_api.put_files` überspringt identische Inhalte generell | Leere Commits + Rollout (die Ursache der Dauer-Neustarts) |
| **Ausweich-Modell wird im Watchdog vorher geprobt** (`run_probes`, auch beim manuellen `POST /api/failover/check`) — der Ereignis-Pfad probiert bewusst **nicht**: ein zusätzlicher Probe-Turn kostet einen bezahlten Turn ohne Nutzen, der Swap ist idempotent und der Rückweg-Timer korrigiert im Zweifel selbst | Wechsel auf ein Modell, das selbst nicht antwortet (nur im Probe-Pfad; auf dem Event-Pfad fängt der Rückweg-Timer es) |
| **Modell-Quarantäne** (`hestia-model-health.json`) — ein mehrfach echt ausgefallenes Modell wird `quarantineHours` lang nicht als Ziel gewählt | Hin-und-Her-Wechseln (Flip-Flop) zwischen zwei Modellen |
| **Ein Rollout pro Prüflauf** — mehrere gleichzeitig ausgefallene Tiers werden in einem Commit gebündelt und lösen genau einen Rollout aus (zusätzlich `concurrency` in `rollout.yml`) | Parallele Rollouts, die die Workspaces mehrfach neu starten |

Das Gedächtnis (`hestia-model-health.json`) liegt **außerhalb** des `paths`-Filters
von `rollout.yml`: ein Schreiben dokumentiert nur den Zustand und startet nichts neu.
Im Panel zeigt der Ausfallschutz-Kasten je Tier `Modell · n× Fehlerart` und listet
Modelle in laufender Quarantäne mit Endzeitpunkt — so ist sofort sichtbar, welches
Modell gerade Probleme macht.

## KI-Vorschlag

`POST /api/suggest` dispatcht eine OpenCode-Session und lässt sie die Modellwahl
analysieren. Kein Request-Block: Der Panel-Request kehrt sofort zurück, der Zustand
wird über `/api/suggest/status` verfolgt (Modell, Versuch, Laufzeit).

### Automatik (ereignisgesteuert, 2026-10-13)

Der Vorschlag kann **automatisch** laufen — aber **nicht** nach Kalender, sondern nur
bei einer **materiellen Katalogänderung**. Konfiguration in `.opencode/hestia-suggest.jsonc`
(im Panel einstellbar, `POST /api/suggest/settings`):

- **Prüfen (billig, lokal):** alle `checkIntervalSeconds` (Default 6 h) **ein** Abruf des
  eigenen OpenCode-Server-Katalogs → Fingerprint über die **materiellen** Felder der
  relevanten Provider: Modell-ID, Status, Varianten, Preise. Reine Namens-/Beschreibungs-
  änderungen ändern ihn **nicht**.
- **Analysieren (teuer, selten):** ein KI-Lauf startet nur, wenn sich der Fingerprint
  geändert hat **und** der `cooldownSeconds` (Default 24 h) seit dem letzten Auto-Lauf
  abgelaufen ist. Änderungen innerhalb des Cooldowns bleiben „anstehend" und laufen danach
  nach — Obergrenze also **max. 1 Lauf je Cooldown**.
- **Baseline-Regel:** ohne gespeicherten Fingerprint wird nur der Ist-Stand gemerkt —
  **kein** KI-Lauf (sonst würde jeder Deploy/Neustart einen Lauf auslösen).
- **Modell:** der Auto-Lauf nutzt `analysisModel` (Default ein **Gratis-Modell**), damit er
  nie am erschöpften Abo-Budget scheitert; der manuelle Lauf bleibt `@heavy`.
- **Zustand lokal:** Fingerprint + letzter Vorschlag liegen unter `/etc/hestia`
  (Bind-Mount → `/app/data`, **nicht** im Repo committet) und überleben Deploys.
- **Sichtbarkeit:** Das Panel zeigt den letzten automatischen Vorschlag, markiert
  Abweichungen zur aktiven Konfiguration und kann ihn in den Tier-Editor übernehmen.

- **Analyse-Modell (Kandidaten-Kette):** Der Lauf wählt das Analyse-Modell aus
  der Kette **Panel-`analysisModel` (Auto-Lauf bzw. Panel-Auswahl) → `@heavy` →
  `@medium` → Session-Default**. Ein explizit gewähltes Modell ersetzt den
  ersten Kandidaten; die dahinter liegenden bleiben als Sicherheitsnetz
  erhalten. Ohne Panel-Auswahl greift für `@heavy` zuerst `OC_SUGGEST_MODEL`
  (Env, Format `provider/model#variant`; leer = Tier-Heavy aus den committeten
  Overrides, inklusive Effort-Variante) — die Env gilt **nur** für `@heavy` und
  nur, wenn kein Modell im Panel gewählt ist. Varianten werden vor dem Lauf
  gegen den Live-Katalog geprüft; eine unbekannte Variante wird still
  abgewählt und protokolliert.
- **Fallback-Kette:** fährt die Kette von oben runter — antwortet ein Kandidat
  im Live-Versuch nicht, wird der nächste probiert, statt den Vorschlag
  abzubrechen.
- **Kontext:** der Vorschlags-Prompt liest die aktuellen Ausweichmodelle aus
  `.opencode/hestia-fallbacks.json` („aktuelle Ausfall-Modelle"), sodass das
  Modell auch diese bewerten und beim Neuvorschlag berücksichtigen kann.
- **Antwortschema:** für `fast`/`medium` liefert der Vorschlag je ein `paid`
  (stabil, kostenpflichtig) + `free` (Gratis-Modell); für `heavy` entfällt
  `free` bewusst — dafür gibt es `paid` + `fallback` (das bezahlte
  Ausweichmodell des Ausfallschutzes, das beim `@heavy`-Ausfall automatisch
  übernimmt; es darf nicht das bezahlte `paid`-Modell selbst sein).
- **Validierung:** jede Vorschlags-Ref wird gegen `catalog.usable` geprüft,
  jede Variante gegen die Live-Varianten des Modells. Ungültige Vorschläge
  werden verworfen und als `warnings` (max. 8) im Ergebnis fürs Panel geführt —
  der Lauf bricht deswegen nicht ab.
- **Übernehmen:** beim Überführen des Vorschlags in den Tier-Editor landet das
  heavy-`fallback` als Ausfallmodell in `.opencode/hestia-fallbacks.json`.
- **Timeouts** (bewusst unterschiedlich): `OC_SUGGEST_STALL_TIMEOUT` = 45 s Stille,
  `OC_SUGGEST_TIMEOUT` = 150 s gesamt (beide per Env überschreibbar). Ein Hänger
  wird über *Stille* erkannt, nicht über das Gesamtlimit — deshalb sind die
  Grenzen getrennt.
- **Aufräumen:** die Analyse-Session wird danach automatisch gelöscht;
  `OC_SUGGEST_KEEP_SESSIONS=1` behält sie zum Debuggen.

## Benchmarks (Artificial Analysis + OpenRouter, 2026-10-14)

Preisübersicht und KI-Vorschlag nutzen **Modell-Benchmarks** aus zwei Quellen, pro
Feld zusammengeführt — **der erste Treffer gewinnt**:

1. **Artificial Analysis** (primär): `GET https://artificialanalysis.ai/api/v2/data/llms/models`
   (Header `x-api-key`; gratis, 1.000 Requests/Tag, **Attribution Pflicht**). Der Key liegt
   in OpenBao unter `secret/data/mcp/artificialanalysis` (`api_key`) → Env `AA_API_KEY`;
   fehlt er, fällt die Quelle automatisch weg (dann alles über OpenRouter).
2. **OpenRouter** (Fallback/Ergänzung): `GET https://openrouter.ai/api/v1/models` —
   öffentlich, **kein API-Key**.

- **Felder** (konfigurierbar in `.opencode/hestia-benchmarks.jsonc`; Labels aus
  `benchmarks.FIELD_LABELS`): `intelligence_index`, `coding_index` (AA/OR),
  `terminalbench` (AA, Terminal-Bench v4.0 ×100), `speed` (AA, Tok/s),
  `agentic_index` (nur OR), `code_elo`/`code_rank` (nur OR). AA liefert zusätzlich
  SciCode und τ²-bench; `livecodebench` ist für unsere Modelle leer und bewusst ungenutzt.
- **Zuordnung** Katalog-Ref → Quelle: expliziter Alias → `modelID` ohne `-free` →
  Modellname → **`canonical_slug` datumsbereinigt** (nur bei Eindeutigkeit, sonst „—");
  bei AA zusätzlich über `slug`/`model_creator.slug`. Verifizierter Stand 2026-10-14:
  **61 von 78** mit Zahlen (AA 700 Modelle, OR 462).
- **Verifizierte Lücken (0 Zuordnungsfehler):** Die Modelle ohne Zahlen sind geprüft —
  überwiegend **Zen-exklusiv ohne Zwilling** bei beiden Quellen (`space-bunny`,
  `cat-jam`, `big-pickle`, `exo`, `ling-3.0-flash-fin`, `longcat-2.5-preview`,
  `gpt-5.3-codex-spark` …); der Rest hat bei den Quellen (noch) keine Werte. Neue
  Modelle werden beim nächsten Abgleich mitgezogen.
- **Regressionstest:** `hestia/ci/test_benchmarks.py` (36 Tests, **kein Netz**) prüft
  Zuordnung inkl. `canonical_slug`/Eindeutigkeit, Werte-Extraktion, Cache,
  Fault-Tolerance, Drossel und TTL — läuft in `validate-hestia-config.yml` mit.
- **Lokaler Cache:** `/etc/hestia/model-benchmarks.json` (Bind-Mount, **nicht** im
  Repo). Neu geholt wird nur bei Bedarf — Cache fehlt, älter als `refreshDays`
  (Default 30), ein Modell fehlt — oder manuell über `POST /api/benchmarks/refresh`;
  dazu eine 6-h-Drossel. Bei Netzfehler bleibt der alte Cache stehen (`lastError`).
- **Für die AI (entscheidend):** Die Zahlen werden dem KI-Vorschlag **mitgeliefert**
  (Spalte `Bench (…)` mit den in der SOT gewählten Feldern und ihren Labels) samt
  verbindlicher Regel, **keine eigenen Benchmarks abzurufen oder zu schätzen**;
  `—` heißt „unbekannt".
- **Anzeige (UI-Redesign 2026-10-14):** Die Preisübersicht zeigt in der **Hauptzeile**
  nur `Modell · Kontext · in/out` plus **2–3 per Chip wählbare Kennzahlen** als
  Mini-Balken + Zahl (Auswahl in `localStorage`, max. 3; Balken relativ zum Maximum
  über die sichtbaren Zeilen). Ein **Klick auf die Zeile** klappt eine **Detailzeile**
  auf: alle vorhandenen Benchmarks (Label · Balken · Wert), Kontext/Max-Output,
  Cache-Preise, Varianten, Status sowie die Quell-IDs (`aa_id`/`or_id`) mit
  Attribution. Sortierung, Kennzahlen-Toggle, Provider-Filter, „Top-40/alle" und
  Refresh bleiben; `table-layout: fixed` + Ellipsis verhindern horizontales Scrollen.

## Hermes-Steuerung

SOT ist `.opencode/hestia-hermes.jsonc`:

- `primary` — Provider und Modell
- `fallback[]` — geordnete Ausfallkette
- `pool` — `followActive` zieht den Abo-Pool nach jedem Kontowechsel automatisch nach;
  `onlyActiveWhenExpiring` schränkt den Pool auf das aktive Konto ein, solange keine
  Bevorzugung greift
- `restart` — Container nach dem Anwenden neu starten
- `profiles` — **pro Profil** abweichende Regeln, aktuell `kleve` (mit eigenem Primary
  und kürzerer Fallback-Kette, abweichend vom Standard)
- `agent` / `providers` / `platform_toolsets` / `platforms` / `skills` — **erweiterte
  Sektionen** (Hermes Voice): Effort und Retries, Provider-Timeouts, Toolsets
  je Plattform, `model_routes` für den API-Server und die `skills.disabled`-Liste.
  Das Panel schickt sie nicht mit — Hestia **erhält** sie beim Apply (Deep-Merge
  gegen die aktuelle SOT, `platforms.ntfy` und unbekannte Keys überleben), und
  `apply-hermes.sh` merged sie in die `config.yaml` im Container (`mcp_servers`,
  `tools`, `model.base_url` & Co. bleiben unangetastet; schlägt `hermes config check`
  fehl, stellt das Skript das Merge-Backup wieder her)

Verteilung:

```
Panel-Karte „Hermes — Modell/Provider"
  → POST /api/hermes/apply
  → schreibt .opencode/hestia-hermes.jsonc (SOT)
  → .github/workflows/apply-hermes.yml
  → hestia/ci/apply-hermes.sh
      config set
      fallback_providers
      erweiterte Sektionen (agent/providers/platform_toolsets/platforms/skills)
        per Deep-Merge in die config.yaml
      Pool aus OpenBao
      Restart
```

Nach einem Kontowechsel wird der Pool automatisch nachgezogen, solange
`pool.followActive` gesetzt ist.

## `model-curator`-Skill

Der Skill `model-curator` (`hestia/skills/model-curator/`) fragt Hestia im
**Lesemodus** ab — er liest Konfiguration, schreibt nichts. Er läuft im
**Standardprofil**; das **kleve-Profil ist bewusst ausgeschlossen**, weil der
Curator die Standard-Konfiguration beschreibt und eine site-spezifische Ausnahme
nicht sinnvoll allgemeingültig beantworten kann.

## One-Time-Setup

Einmalig auszuführen, danach läuft alles über GitHub Actions:

**`hestia/ci/setup/README.md`**

1. Self-hosted GitHub-Runner auf dem Docker-Host (CT 100) — `setup-runner.sh`,
   Label `docker-host`, systemd-Service `github-runner-hestia`
2. SSH-Deploy-Key für den Coder-Host (CT 120) — `setup-coderhost-deploy-key.sh`
3. GitHub-Secrets und OpenBao-AppRole
4. Runner-Watchdog — `runner-watchdog.sh`

## Status Phase 5 / O6

**Umgesetzt:**

- Budget-System über die OpenCode-Go-Usage-API, mit Anzeige, Schwellen und
  Selbstheilung der Credential-Kette
- Hestia → Hermes-Steuerung (Modell, Fallback-Kette, Pool-Nachzug)
- Runner-Watchdog für den self-hosted Runner

**Bewusst offen:**

- **Gemini- und Codex-Adapter.** In `hestia-accounts.jsonc` stehen beide Provider als
  `"type": "placeholder"` — das Gerüst ist da, die Nutzungs-API noch nicht angebunden.
- **Echter Cross-Provider-Fallback.** Die Fallback-Kette funktioniert derzeit nur
  innerhalb eines Providers. Ein Wechsel *über* Provider-Grenzen (z. B. von
  `opencode-go` auf `opencode`) braucht zwei belastbare Provider-Keys und ist bis
  dahin nicht belastbar zu bauen.

## Weiterführend

- [workspaces.md](workspaces.md) — Workspaces und ihre Trennung
- [mcp-skills.md](mcp-skills.md) — MCP-Server, `ssh-mcp`-Profile, Skills
- [architecture.md](architecture.md) — Gesamtarchitektur
- [secrets.md](secrets.md) — OpenBao-Struktur