# KI-Gateway-Migration & SRT-Ersatz (13.–21.12.2026)

> **Zweck dieses Dokuments:** Vollständige Projektdokumentation. Die dazugehörige
> OpenCode-Session wurde geschlossen — alles, was hier nicht steht, wäre verloren.
> Dieses Dokument ist die autoritative Referenz für Architektur, Entscheidungen,
> Prozeduren und Trouble-Shooting-Wissen.

---

## 1. Projektziel

Alle lokalen Chat-LLM-Quellen (Ollama) auf dem Docker-LXC durch **OpenCode-Go**
ersetzen — über eine **KI-agnostische, OpenAI-kompatible Schnittstelle** hinter
einem LiteLLM-Gateway. Ziel: Backend-Wechsel (OpenCode-Go ↔ Ollama) ohne
Service-Edits, GPU-RAM freimachen, einen zentralen Ort für Keys/Modelle.

Zweitprojekt im selben Zeitraum: Ersatz für den **SRT-Stack** (Untertitel-Video-
Transkription) durch eine eigene Pipeline auf Basis des Qwen3-ForcedAligner,
integriert in die bestehende stt-ui — danach komplette SRT-Abschaltung.

### Betroffene Hosts

| Host | Rolle |
|------|-------|
| Docker-LXC Krefeld (CT 100, 10.0.10.10, ssh-mcp-Profil `docker-host`) | ai-gateway, alle Services, SOT-Repo `/opt/docker-compose` (Git) |
| Coder-Host (10.0.10.17, Profil `coder`) | Hestia-Dashboard (Port 49400, Netz `coder-infra`) — **nicht** im Docker-LXC |

**Wichtig:** Hestia läuft auf dem Coder-Host, nicht im Docker-LXC. Der
Docker-LXC hat nur 12 GiB VRAM (7,9 G freier Host-RAM) — das begrenzt
Modellwahl (CPU-torch statt GPU-torch für den Aligner).

---

## 2. Architektur

```
                    ┌────────────────────────────────────────────┐
Chat-LLM-Services   │            ai-gateway (LiteLLM)            │
─────────────       │  /opt/docker-compose/ai-gateway/           │
open-webui      ───►│  Port 4000 (nur intern), Master-Key        │──► Upstream A:
paperless-ngx   ───►│  Virtual-Keys je Service                   │    OpenCode-Go
linkwarden      ───►│  Modelle: ki-chat / ki-vision              │    (opencode.ai,
inbox-zero      ───►│  Wildcard-Catch-All "*" → openai/*         │     inference/go)
opengym         ───►│                                            │
receipt-wrangler───►│  litellm-db (postgres, Port 5433 host)     │──► Upstream B:
                    └────────────────────────────────────────────┘    Ollama
                                                                      (gemma4:12b,
Hestia-Tab „KI-Gateway" ──liest──► /api/gateway/health                Fallback,
(Coder-Host, Port 49400)              + Read-only-DB hestia_ro        lädt nur bei Bedarf)
```

**Kernidee:** Services kennen nur stabile Namen, die sich nie ändern:
- Base-URL: `http://ai-gateway:4000/v1`
- Chat-Modell: `ki-chat`, Vision-Modell: `ki-vision`
- Upstream/Keys werden **nur im Gateway** umgestellt (`_shared/ai.env`).

---

## 3. ai-gateway (LiteLLM)

### 3.1 Aufbau (`/opt/docker-compose/ai-gateway/`)

- Image `ghcr.io/berriai/litellm:main-stable`, Port **4000 nur intern**
- `config.yaml`:
  - `model_list`: `ki-chat` und `ki-vision` → `os.environ/AI_UPSTREAM_CHAT_MODEL|VISION_MODEL`
    + `api_base: os.environ/AI_UPSTREAM_BASE_URL` + `api_key: os.environ/AI_UPSTREAM_API_KEY`
  - Wildcard-Catch-All `"*"` → `openai/*` (reicht den Upstream-Katalog durch — deshalb
    zeigt `/v1/models` 232 Route-IDs; die echten konfigurierten Modelle liefert `/model/info`)
  - `extra_headers: x-opencode-session: ai-gateway-1` — **zwingend nötig**, sonst 400 vom Upstream
  - `drop_params: true`
  - Auto-Fallback-Block (OpenCode-Go → Ollama bei Fehler) ist **auskommentiert vorhanden**, wird manuell geschaltet
- Healthcheck: Python-Urllib auf `/health/liveliness` (Image hat **kein curl/wget**)
- `.env` (0600, gitignored): `LITELLM_MASTER_KEY`, `LITELLM_RO_PASSWORD`, `AI_UPSTREAM_*`
- **Netze:** `ollama`, `paperless_internal`, `inbox-zero_net`, `receipt-wrangler_internal`,
  `linkwarden_internal` (Linkwarden hängt im gluetun-Netz → **fixe IP 172.23.0.3** nötig,
  weil dort kein Docker-DNS aufgelöst werden kann)

### 3.2 Gateway-Härtung (14.12.)

- `dangerously_permit_weak_or_unset_master_key` entfernt → `master_key: os.environ/LITELLM_MASTER_KEY`
- **`/v1/*` ohne Key → 401** (chat + models), Health-Routen weiterhin key-frei 200
- **Virtual-Keys** (Doku mit Key-Werten: `/root/.config/litellm-virtual-keys.json`, 0600):

| Key | Genutzt von |
|-----|-------------|
| `shared-env` | `ai.env` `LLM_API_KEY` + `OPENAI_API_KEY` → open-webui, Linkwarden |
| `paperless` | Compose-Env `${PAPERLESS_AI_LLM_API_KEY}` + DB `paperless_applicationconfiguration.llm_api_key` |
| `inbox-zero` | `inbox-zero/.env` `LLM_API_KEY` |
| `opengym` | `/etc/docker/opengym/data/coach.json` `auth.compatible.data` |
| `receipt-wrangler-vision` | DB `receipt_processing_settings` Row 1 (Spalte war vorher **leer** — der Dienst schickte vorher gar keinen Key) |
| `receipt-wrangler-chat` | DB Row 2 |
| `hestia-probe` | Hestia-Tab, alle models |

- ollama-Compose: hardcoded `OPENAI_API_KEY=ki-gateway` → `${OPENAI_API_KEY}` (neues `ollama/.env`)

### 3.3 litellm-db (Postgres)

- `postgres:16-alpine`, Read-only-Rolle **`hestia_ro`** (SELECT ALL + default privileges;
  INSERT → permission denied, vom Docker- und Coder-Host getestet)
- **Host-Port 5433** (5432 ist durch yazio-postgres belegt) über eigenes non-internal
  Bridge-Netz `litellm-db-lan` (das `litellm_db`-Netz ist `internal: true` und hat keinen Host-Port)
- DSN: `postgres://hestia_ro:<pw>@10.0.10.10:5433/litellm`
- Tabelle `"LiteLLM_SpendLogs"` (case-sensitiv, gequotet; Spalten `"startTime"`, `"total_tokens"`;
  Statuswerte haben Leading-Whitespace → `trim()`) — wächst unbegrenzt, irgendwann aufräumen

---

## 4. Umgestellte Services (alle mit `ki-chat`/`ki-vision` über das Gateway)

| Service | Wo konfiguriert | Besonderheit |
|---------|-----------------|--------------|
| open-webui | `_shared/ai.env` (`LLM_API_KEY`, `OPENAI_API_KEY`, `OPENAI_API_BASE_URL`) | Erbt auch `OLLAMA_MODEL` via env_file (reliktisch, siehe § 9.3) |
| paperless-ngx | Compose **UND** DB `paperless_applicationconfiguration` | ⚠️ **DB überschreibt Env!** Beide Stellen mussten gesetzt werden (Key + URL) |
| linkwarden | `_shared/ai.env` | Im gluetun-Netz, kein Docker-DNS → fixe IP 172.23.0.3 fürs Gateway |
| inbox-zero | eigenes `inbox-zero/.env` | `DEFAULT_LLMS`/`ECONOMY_LLMS` = `openai-compatible:ki-chat` |
| receipt-wrangler | DB `receipt_processing_settings` | Row 1 = Vision (`ki-vision`), Row 2 = Chat/Fallback (`ki-chat`); Keys dort **verschlüsselt** ablegen (siehe § 9.4) |
| opengym | `/etc/docker/opengym/data/coach.json` → `auth.compatible.data` | Coach-Call |

Unverändert blieben: STT-Stack (qwen3-asr, stt-ui, wyoming-qwen3, piper),
ollama-Container selbst (Fallback-Reserve, lädt Modelle nur bei Bedarf).
`whisper-unload-manager` (GPU-Management für SRT-Whisper) fiel mit der
SRT-Stilllegung weg — Ollama lädt on-demand, braucht das nicht mehr.

### 4.1 Backend-Wechsel-Prozedur (die zentrale Operation)

Vier Zeilen in `/opt/docker-compose/_shared/ai.env`, dann:

```
docker compose -f /opt/docker-compose/ai-gateway/docker-compose.yml up -d
```

Services bleiben unberührt, laufen sofort auf dem neuen Backend.

| Zeile | OpenCode-Go (Standard) | Ollama (Fallback) |
|-------|------------------------|-------------------|
| `AI_BACKEND` | `opencode-go`-Label | `ollama`-Label |
| `AI_UPSTREAM_BASE_URL` | `https://opencode.ai/inference/go/openai/v1` | `http://ollama:11434/v1` |
| `AI_UPSTREAM_CHAT_MODEL` | `glm-5.3-flash` | `gemma4:12b` |
| `AI_UPSTREAM_VISION_MODEL` | `deepseek-v4.1-flash` | `gemma4:12b` |

`AI_UPSTREAM_API_KEY` = `GO_API_KEY` aus `ai-shim/.env` (serverseitig kopiert;
`ai.env` ist gitignored, kein Secret im Repo).

Chat-Modell ist die **Hestia-Medium-Bindung** (`glm-5.3-flash`), manuell
überschreibbar über die Zeilen oben.

---

## 5. Hestia-Tab „KI-Gateway"

Hestia = selbstgebautes Dashboard (Svelte-Frontend + Python-Stdlib-Backend),
läuft auf dem Coder-Host (10.0.10.17, Port 49400, Netz `coder-infra`), Deploy
via CI (`deploy-hestia.yml`: push → rsync → `up -d --build`).

### 5.1 Struktur (wichtig für Erweiterungen)

- Kapitel sind fest in `hestia/frontend/src/App.svelte` verankert:
  Tab-Enum `:43-48` (LS_TAB), Buttons `:1566-1572`, `{#if}`-Panels ab `:1630`,
  `loadX` + `setInterval` `:1489-1495`
- Backend: `hestia/server.py` `do_GET`-Zweige; Muster:
  - `hermes.py` (urllib-Health-Checks)
  - `wardrobe_panel.py` (psycopg2)
- Neu: `hestia/backend/gateway_health.py`

### 5.2 `gateway_health.py`

- Liveliness + Readiness, Timeout 4 s, 30-s-Cache; graceful degrade
- Models: 3-stufig — (1) `GET /model/info` (funktioniert mit dem
  `hestia-probe`-Virtual-Key) → gefiltert via `_keep_configured()`
  (Env `GATEWAY_MODELS`-Kommaliste, sonst Präfix `ki-`);
  (2) Fallback `/v1/models` (nur Namen, gefiltert); (3) harte Liste `GATEWAY_MODELS`
- Usage: psycopg2 auf `postgres://hestia_ro:…@10.0.10.10:5433/litellm`,
  gequotet `"LiteLLM_SpendLogs"`, `trim()` auf Statuswerte
- `server.py`: auth `GET /api/gateway/health`, unauth `/api/health` erweitert um `gatewayReachable`
- Envs: `GATEWAY_BASE`, `GATEWAY_API_KEY`, `GATEWAY_DB_DSN` — Werte **nur** in
  `/opt/docker-compose/hestia/.env` auf dem Coder-Host (0600)

### 5.3 Modell-Chips (Nutzer-Upgrade vom 16.12.)

Vorher: 232 Route-IDs (Upstream-Katalog durch die Wildcard) — nicht klickbar, wertlos.
Jetzt: Panel zeigt die **2 echten konfigurierten Modelle** als klickbare Buttons:
`ki-chat → glm-5.3-flash via OpenCode-Go`, `ki-vision → deepseek-v4.1-flash via OpenCode-Go`.
Hover/Klick öffnet CSS-Detail-Tooltip (Upstream, Provider + api_base, 24-h-Nutzung
aus `by_model` — gematcht auf Alias **oder** Upstream-Name, weil SpendLogs die
Upstream-Namen führt, z. B. `openai/glm-5.3-flash`). Keine neuen Dependencies.

---

## 6. SRT-Ersatz: qwen-srt-pipeline + stt-ui Video-Modus

### 6.1 Hintergrund & Entscheidungen

- SRT-Stack (speaches-srt + whisper-srt-tool + whisper-unload-manager auf
  `srt.mueller-nas.de`) lieferte native SRT-Untertitel; **Nutzung seit 20.10.2026 null**.
- qwen3-asr (vLLM, Qwen3-ASR-0.6B) kann **keine Zeitstempel** (`verbose_json`/`srt`
  → 400); Zeitstempel nur via separates **Qwen3-ForcedAligner-0.6B**
  (max. 5 min Speech, 11 Sprachen, Wort-Ebene, Paket `qwen-asr`).
- Nutzer-Entscheidungen: Video→Transkript **in die bestehende stt-ui** integrieren;
  Aligner **on-demand laden** (TTL-Muster wie `STT_MODEL_TTL`); Ausgabe **SRT + Text**;
  danach SRT komplett abschalten, **Löschung später**.

### 6.2 Pipeline (`/opt/docker-compose/qwen-srt-pipeline/`)

Dockerfile + compose + `app.py` + `tests.py`; Image 2,56 GB
(python:3.12-slim + ffmpeg + **torch-CPU** + qwen-asr); Netze `proxy` + `voice-net`;
env_file `qwen3-asr/.env`; HF-Cache-Volume; `./jobs:/tmp/jobs`.

**Async-Job-API:**
```
POST /api/video-transcribe   (multipart: file ≤500 MB + language, z. B. "de")
  → 202 {"job_id": "..."}
GET  /api/jobs/<id>          → {srt, text, duration_s, chunks} (Polling)
GET  /healthz
```

**Pipeline-Schritte:** ffmpeg → 16 kHz Mono · Chunking ≤ 4,5 min an Stille
(silencedetect) · Transkription via qwen3-asr (`language` weitergereicht) ·
**Aligner lazy auf CPU** (transformers-Backend — vLLM kann nicht unloaden;
Tradeoff ~30–60 s/Chunk) · Satzsegmentierung (Interpunktion + Pausen) ·
SRT-Renderer (42 Zeichen/2 Zeilen, Wrap-Fix mit 3 Iterationen, legal auch
>2 Zeilen à ≤42) · Monotonie der Timestamps erzwungen ·
Reaper-Thread entlädt Aligner nach `ALIGNER_TTL=300` s
(Log: „Aligner: entladen (Idle 300 s).", RSS 4,85 → 4,27 GiB).

**Architektur-Begründung CPU statt GPU:** vLLM-Backend kann nicht unloaden;
CPU-torch ~8× kleiner (Host nur 7,9 G frei); VRAM bleibt konstant ~6,6 GiB
(nur qwen3-asr). GPU-Alignment wäre nach einem Disk-Upgrade nachrüstbar
(GPU-torch + `deploy.resources`).

### 6.3 stt-ui Integration

Card „Video/Audio-Transkript" (Formate mp4/mkv/mov/avi/webm/m4v/mp3/wav/m4a,
Sprachwahl, Polling 3 s, SRT/TXT-Download) + Proxy-Routen
`/api/video-transcribe`, `/api/jobs/<id>`. Diktat (Raw-WAV an qwen3-asr) unverändert.
stt-ui = python:3.12-alpine, bind-mountet nur `ui/app.py` + `ui/index.html` — die
Dateien sind live, kein Rebuild nötig. Kein ffmpeg im stt-ui-Container.

### 6.4 Tests (alle grün)

- Unit 8/8 (SRT-Monotonie, fmt_ts, Line-Wrap, Satz-Split, Chunk-Offsets, Chunk-Planung, Multipart)
- E2E deutsch, 410-s-MP4 (piper `de_DE-thorsten-medium` erzeugt): direkt
  `cues=101 · monoton=OK · zeilen≤42=OK · 3 Themen · chunks=3` (~2,5 min);
  via stt-ui-Proxy `cues=100` alle OK; Diktat-Regression 200
- **E2E mit echtem Nutzervideo** (16.12.): Screenrecording vom Carsten-PC
  (15 MB, 89 s), Upload wie die Webseite → `202` → done < 2 min, 20 Cues,
  monoton, ≤42 Zeichen; Ergebnis: `/root/e2e-test-video.{srt,txt,mp4}` auf dem Docker-Host
- Aligner-TTL-Unload per Log belegt

### 6.5 SRT-Stilllegung

- `docker compose -f /opt/docker-compose/speaches/docker-compose.yml down`
  → speaches-srt, whisper-srt-tool, whisper-unload-manager entfernt
- `srt.mueller-nas.de` → 404; `stt.mueller-nas.de` → 302 (Authentik, lebt)
- Kein Homer-Tile/keine Traefik-Datei-Route vorhanden (Labels fielen mit `down`)
- `/opt/docker-compose/speaches/` bleibt **als Referenz liegen** (Löschung später,
  Nutzerentscheidung)

---

## 7. Open Points der Go-Live-Phase — alle abgearbeitet

### 7.1 inbox-zero (Gmail-Webhooks) — 14./15.12. gefixt

- Ursache 1: `.env` hatte noch Ollama-Modelle (`DEFAULT_LLMS`/`ECONOMY_LLMS`
  = `openai-compatible:gemma4:12b`) → Gateway-403 „model not available".
- Ursache 2: Eine Zeile war teils korrigiert, aber der **Container wurde nie
  recreated** — lief mit alter Config weiter. Lehre: nach `.env`-Änderung immer `up -d`.
- Fix: beide Variablen → `openai-compatible:ki-chat`, recreate, Backup
  `.env.bak-ink0fix-20261214`. Test-Call mit dem echten Dienst-Key → 200.

### 7.2 open-webui 401s — aufgeklärt, Rest beim Nutzer

- Server-Konfiguration korrekt (`shared-env`-Key byte-identisch verifiziert),
  DB komplett durchsucht (456 config-Rows): **0 Legacy-Treffer**, `direct.enable=false`.
- Die 401s kommen von einer **Direct Connection im Browser des Nutzers** mit dem
  wörtlichen Legacy-Key `ki-gateway` (Vor-Härtung) — der Server leitet nur weiter.
  **Nutzer-To-do:** in open-webui unter Verbindungen die Direct-Connection löschen
  oder den neuen `shared-env`-Key eintragen.

### 7.3 `OLLAMA_MODEL` aus `ai.env` entfernt (16.12.)

- Einziger Träger war open-webui (via env_file geerbt); keine aktive Compose-Datei
  nutzt die Variable. Entfernt, open-webui/paperless-ngx/Linkwarden recreated
  (healthy), Gateway-Test 200. Backup `ai.env.bak-ollamamodel-20261214`.

### 7.4 receipt-wrangler — zweistufige Fehlersuche (16.12., erster echter Bon)

**Stufe 1 — „Error occurred" beim Quickscan:**
- Compose hatte `REDIS_HOST: redis` hartkodiert. Der Name `redis` löst über das
  geteilte `proxy`-Netz auf **authentiks Redis** auf (Alias-Kollision!). Dieses war
  kaputt (siehe § 7.5) → asynq konnte den Job nicht enqueuen → App-Fehler,
  **bevor** überhaupt eine AI-Anfrage ging.
- Fix: `REDIS_HOST: receipt-wrangler-redis`, recreate, Commit `4845246`.

**Stufe 2 — `illegal base64 data at input byte 2`:**
- Die Migration hatte die Virtual-Keys **im Klartext** in `receipt_processing_settings.key`
  geschrieben (25 Zeichen, `sk-…`). receipt-wrangler erwartet dort aber
  `base64(AES-128-GCM(sha256(ENCRYPTION_KEY)[:16], plaintext))` und **dekodiert
  bei jeder Chat-Completion** (`ai/open_ai.go getKey()` → `decryptKey()`).
  Das `-` von `sk-` steht an Index 2 → exakt die Fehlermeldung.
- OCR lief OHNE Key (deshalb SUCCEEDED) — erst die Chat-Completion crashte.
- Fix: beide Keys serverseitig verschlüsselt (Node-Script, AES-128-GCM,
  Layout `nonce||ciphertext||tag`, StdEncoding) und per UPDATE zurückgeschrieben
  (`key_len` 25 → 72). Backup: `/tmp/rw-fix/receipt_processing_settings_backup_20261216.sql`
  (enthält Klartext-Keys — bei Bedarf löschen).
- Von jetzt an: speichert man die receipt-wrangler-Einstellungen über die UI,
  schreibt die App die Keys selbst korrekt verschlüsselt.

**E2E-Beleg:** Nutzer-Bon „dm-drogerie markt", 13,25 €, 14.12.2026 →
Receipt **#31** in der DB (QUICK_SCAN / CHAT_COMPLETION / RECEIPT_UPLOADED alle
SUCCEEDED). Status `NEEDS_ATTENTION` = Nutzer soll erkannte Daten in der App bestätigen → dann RESOLVED.

### 7.5 authentik-Redis — 16.12. repariert

- `authentik-redis-1` unhealthy seit Docker-Restart 15.12.: **stale Bind-Mount** —
  `/data` erschien im Container leer, obwohl Host-Pfad
  `/etc/docker/authentik/redis` mit `dump.rdb` korrekt war
  (typisches LXC-Problem auf CT 100). Redis persistierte nicht (13.399 fehlgeschlagene
  BGSAVEs) und verweigerte Schreiboperationen (`MISCONF`).
- Fix: einfacher `docker restart authentik-redis-1` re-etablierte den Mount.
  Healthy, `rdb_last_bgsave_status:ok`, Authentik-Health-Endpoints 200, SSO lebt.
- Querschnitt: **kein** anderer Stack nutzt `REDIS_HOST: redis` — der
  Alias-Konflikt ist einzigartig behoben.

---

## 8. Grundwissen / Fallen (für zukünftige Sessions)

1. **DB überschreibt Env** (open-webui- und paperless-Pattern): persistierte
   Connection-Settings in der Dienst-DB schlagen Compose-Env. Bei „Env stimmt,
   aber Dienst verhält sich alt" → immer DB prüfen.
2. **Nach `.env`-Änderung: Container recreaten** (`docker compose up -d`) —
   sonst läuft der alte Stand weiter (inbox-zero-Lehre).
3. **Shared-Network-Alias-Falle:** generic Namen (`redis`, `postgres`) im geteilten
   `proxy`-Netz können auf FREMDE Container auflösen (hier: authentiks Redis).
   Services immer auf ihren eigenen, eindeutigen Hostnamen zeigen lassen.
4. **LXC-Bind-Mount-Staleness:** nach Docker-Restarts auf CT 100 können Bind-Mounts
   ins Leere zeigen; ein Restart des Containers fixt es meist. Diagnose-Blocker:
   `docker exec` ohne `-w /` kann mit „container breakout detected" scheitern,
   wenn das Workdir defekt ist.
5. **receipt-wrangler-Key-Format:** DB-Spalte `key` = base64(AES-128-GCM(...)),
   Klartext dort führt zu „illegal base64 data at input byte 2". Keys über die
   UI speichern (dann verschlüsselt die App selbst).
6. **LiteLLM-Details:** `/v1/models` zeigt die Wildcard-Expansion (232 IDs),
   `/model/info` die echten konfigurierten Modelle; SpendLogs führt
   Upstream-Namen (`openai/glm-5.3-flash`), nicht die Aliase.
7. **OpenCode-Go verlangt** Header `x-opencode-session` — ohne ihn 400.
8. **Repo-Hygiene:** `/opt/docker-compose` ist die SOT (Git), `/etc/docker` nur für
   homer/traefik. `.env`/`ai.env`/`*.bak-*` gitignored. **Kein `git add -A`** —
   es gibt parallele fremde WIP-Dateien (qwen3-asr, songlib, obsidian-rag,
   hermes/*), die unangetastet bleiben.
9. **ssh-mcp statt raw SSH**; Subagenten nutzen `/usr/bin/ssh-mcp` per
   stdio-JSON-RPC (`printf … | (cat; sleep N) | ssh-mcp`).
   Carsten-PC ist Windows: kein sudo, cmd/PowerShell.

---

## 9. Offene Punkte (Stand 21.12.2026)

| Punkt | Was | Wann |
|-------|-----|------|
| opengym-Coach | Erster echter Coach-Call über das Gateway — noch nie gelaufen | nächste Trainingssession beobachten |
| inbox-zero | Webhooks laufen (200), aber erste echte Mail-Verarbeitung noch nicht beobachtet | erste eingehende Mail |
| open-webui Direct Connection | Nutzer löscht/aktualisiert die Legacy-Connection im Browser (Legacy-Key `ki-gateway`) | Nutzer-To-do, 1 min |
| Bon #31 bestätigen | In der App prüfen + RESOLVED setzen | Nutzer |
| speaches-Ruine | `/opt/docker-compose/speaches/` + Images löschen | später, Nutzerentscheidung |
| SpendLogs-Wachstum | Unbegrenzte Request-Logs in litellm-db | irgendwann aufräumen |
| GPU-Alignment | CPU-Aligner (~30–60 s/Chunk) → GPU-torch nachrüstbar | nur nach Disk-Upgrade |
| ASR-Quirk | „warmen Phase" wird gelegentlich „Wannphase" (Modelleigenheit) | keiner |
| `/etc/docker` Laufzeitdaten | ~75 Zeilen getrackte Runtime-Dateien (SQLite, HA-Storage) | Repo-Design-Entscheid |
| paperless-Rest | Literaler `ki-gateway`-String in `paperless/docker-compose.yml` (funktioniert trotzdem) | beim nächsten Kontakt prüfen |
| Hestia-Fremd-WIP | `hestia/ci/apply-hermes.sh`, `hermes/*`, `validate-hestia-config.yml` unberührt | nicht meins |

---

## 10. Commits & Backups

**`/opt/docker-compose` (SOT):**
`903ba84` Gateway + Chat-LLM-Services · `fc58019` Härtung (Master-/Virtual-Keys,
read-only-DB-Port) · `7608399` qwen-srt-pipeline + stt-ui Video-Modus + SRT-Stilllegung ·
`4845246` receipt-wrangler REDIS_HOST · neue Service-Commits vom Aufräum-Lauf
(4948920, 8440ef0, 99af132, 5162b75, 7690d6d: yazio-exercise-bridge, opengym
session-end, Gaeste-Volumes, seerr OIDC, medicine-cabinet+songlib)

**`/etc/docker`:** `9adaead9` Homer-Tile KI-Gateway · 6 Aufräum-Commits (21c061-Reihe: audiobookshelf, z2m, HA-Doku, Reminder-Bridge, ha-diag, cronmaster)

**Hestia-Repo:** `0702595` + `7cc3a0c` Tab · `f993e58` + `926dd5e` Modell-Chips

**Backups auf dem Docker-Host (alle gitignored `*.bak-*`):**
`docker-compose.yml.bak-healthcheck-20261214`, `*.bak-vkeys-20261214`,
DB-Dumps `/root/{paperless-appconf,receipt-rps}.bak-vkeys-20261214.sql`,
`*.bak-srtpipeline-20261214`, `app.py.bak-wrapfix-20261214`,
`.env.bak-ink0fix-20261214`, `ai.env.bak-ollamamodel-20261214`,
`docker-compose.yml.bak-scanfix-20261216`, `docker-compose.yml.bak-redisfix-20261216`,
`/tmp/rw-fix/receipt_processing_settings_backup_20261216.sql` (⚠️ enthält Klartext-Keys).

**Key-Doku:** `/root/.config/litellm-virtual-keys.json` (0600, Docker-Host).

---

## 11. Test-Methodik (wie hier verifiziert wird)

- AI-Calls immer mit dem **echten Dienst-Key** simulieren (aus Container-Env in
  Shell-Variable, nie ausgeben) und Statuscode + Gateway-Log-Zeile als Beleg
- E2E mit **echtem Nutzervideo** vom Carsten-PC statt nur synthetischer Tests
- Gateway-Logs grep (`docker logs ai-gateway --since …`) für 4xx/5xx nach Quell-IP
- Änderungen: Backup → ändern → recreate → healthy-Check → Logs → Test-Call →
  ggf. Commit (nur eigene Pfade)
