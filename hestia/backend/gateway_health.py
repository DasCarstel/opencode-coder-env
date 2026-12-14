#!/usr/bin/env python3
"""gateway_health.py — KI-Gateway (LiteLLM) aus Hestia beobachten.

Das LiteLLM-Gateway läuft auf dem Docker-Host (10.0.10.10:4000) und verwaltet
die Modell-Aliase aller Dienste. Dieses Modul liefert die Payload für
GET /api/gateway/health:

  1. Health:   GET /health/liveliness + /health/readiness (key-frei, 200 = ok)
  2. Modelle:  GET /model/info mit Virtual-Key (Env GATEWAY_API_KEY, Alias
               "hestia-probe") — liefert model_name + Upstream-Mapping
               (litellm_params.model) + api_base je konfiguriertem Alias.
               Wildcard-Routen expandieren auf den kompletten Upstream-Katalog
               (>200 IDs) — _keep_configured() reduziert auf die echten
               model_list-Einträge (ki-* oder harte Liste GATEWAY_MODELS).
               Fallback: GET /v1/models (nur Namen), dann Env GATEWAY_MODELS.
               Fehlt der Key oder lehnt das Gateway ab (401), bleibt
               models=null (Panel zeigt "—").
  3. Nutzung:  Read-only-Queries auf LiteLLM_SpendLogs der LiteLLM-Postgres
               (Port 5433 von außen — 5432 ist durch yazio-postgres belegt!).
               DSN via Env GATEWAY_DB_DSN (Rolle hestia_ro). Fehlt die DSN oder
               ist die DB down → usage=null bzw. usage.ok=false, nie ein Crash.

Alles graceful degradierend: payload() wirft nie. Ein 30-s-In-Process-Cache
(samt Zeitstempel) hält mehrere Browser-Tabs davon ab, das Gateway / die DB
hämmern zu lassen.
"""
import datetime
import json
import os
import time
import urllib.error
import urllib.request

GATEWAY_BASE = (os.environ.get("GATEWAY_BASE") or "http://10.0.10.10:4000").rstrip("/")
GATEWAY_API_KEY = (os.environ.get("GATEWAY_API_KEY") or "").strip()
GATEWAY_DB_DSN = (os.environ.get("GATEWAY_DB_DSN") or "").strip()
GATEWAY_MODELS = [s.strip() for s in
                  (os.environ.get("GATEWAY_MODELS") or "").split(",") if s.strip()]

HTTP_TIMEOUT = 4          # s — Health-Checks + /v1/models
HEALTH_PING_TIMEOUT = 2   # s — schneller Single-Check für /api/health
CACHE_TTL = 30.0          # s — Panel pollt im Minutentakt, mehrere Tabs teilen den Cache
SPEND_TABLE = '"LiteLLM_SpendLogs"'   # Prisma erzeugt quoted Case-Sensitive-Ids

_CACHE = {"ts": 0.0, "data": None}


def _log(msg):
    print(f"[hestia-gateway] {time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def _get(url: str, timeout: float, headers: dict | None = None) -> tuple[int | None, str]:
    """HTTP GET → (status, body-Text). Fehler → (None, Fehlertext)."""
    req = urllib.request.Request(
        url, headers={"Accept": "application/json",
                      "User-Agent": "Hestia/1.0 (gateway-health)", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode() or ""
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # noqa: BLE001 — Netz/DNS/Timeout → status None
        return None, str(e)


def health() -> dict:
    """Liveliness + Readiness messen (je eigener Latenz). Wirft nie."""
    out = {"up": False, "latency_ms": None, "liveliness_ok": None,
           "readiness_ok": None, "error": None}
    for key, path in (("liveliness_ok", "/health/liveliness"),
                      ("readiness_ok", "/health/readiness")):
        t0 = time.monotonic()
        status, body = _get(GATEWAY_BASE + path, HTTP_TIMEOUT)
        ms = round((time.monotonic() - t0) * 1000.0)
        ok = status == 200
        out[key] = ok
        # Latenz = die der Readiness (zweiter Aufruf, repräsentativ für die
        # Last); fehlt sie, die der Liveliness.
        if ok and (out["latency_ms"] is None or key == "readiness_ok"):
            out["latency_ms"] = ms
        if not ok and out["error"] is None:
            out["error"] = f"{path}: HTTP {status}" if status else f"{path}: {body[:120]}"
    out["up"] = bool(out["liveliness_ok"] and out["readiness_ok"])
    return out


def quick_up() -> bool:
    """Ein einziger schneller Liveliness-Check (für unauth /api/health)."""
    if _CACHE["data"] is not None and time.monotonic() - _CACHE["ts"] < CACHE_TTL:
        return bool((_CACHE["data"].get("gateway") or {}).get("up"))
    status, _ = _get(GATEWAY_BASE + "/health/liveliness", HEALTH_PING_TIMEOUT)
    return status == 200


def _keep_configured(name: str) -> bool:
    """Filtert Wildcard-Expansion raus: nur echte model_list-Einträge.

    Ohne Env GATEWAY_MODELS gilt das Präfix "ki-" (der LiteLLM-Wildcard-Catch-All
    "*" bläht /model/info und /v1/models sonst auf >200 Upstream-IDs auf).
    """
    if GATEWAY_MODELS:
        return name in GATEWAY_MODELS
    return name.startswith("ki-")


def _model_info() -> list[dict] | None:
    """GET /model/info (Bearer-Key) → [{name, upstream, api_base}]. None bei Fehler."""
    status, body = _get(GATEWAY_BASE + "/model/info", HTTP_TIMEOUT,
                        headers={"Authorization": f"Bearer {GATEWAY_API_KEY}"})
    if status != 200:
        return None
    try:
        data = json.loads(body or "{}")
        out = []
        for entry in data.get("data") or []:
            name = str(entry.get("model_name") or "")
            params = entry.get("litellm_params") or {}
            out.append({"name": name,
                        "upstream": str(params.get("model") or ""),
                        "api_base": str(params.get("api_base") or "")})
        return out or None
    except Exception:  # noqa: BLE001 — kaputtes JSON → Fallback /v1/models
        return None


def models() -> dict | None:
    """Konfigurierte Modell-Aliase des Gateways, gerne mit Upstream-Mapping.

    Quelle 1: GET /model/info (Virtual-Key, funktioniert) — model_name +
    litellm_params.model (Upstream) + api_base. Quelle 2: GET /v1/models
    (nur Namen). Beide Antworten enthalten bei Wildcard-Routen den kompletten
    Upstream-Katalog (>200 IDs) — _keep_configured() reduziert auf die echten
    model_list-Einträge. Quelle 3: harte Liste aus Env GATEWAY_MODELS.
    None ohne Key.
    """
    if not GATEWAY_API_KEY:
        return None

    # Quelle 1: /model/info — mit Upstream-Ziel und api_base
    entries = _model_info()
    if entries is not None:
        kept = [e for e in entries if _keep_configured(e["name"])]
        if kept:
            kept.sort(key=lambda e: e["name"])
            return {"ok": True, "count": len(kept), "models": kept,
                    "source": "model/info", "error": None}

    # Quelle 2: /v1/models — nur Namen
    status, body = _get(GATEWAY_BASE + "/v1/models", HTTP_TIMEOUT,
                        headers={"Authorization": f"Bearer {GATEWAY_API_KEY}"})
    if status == 200:
        try:
            data = json.loads(body or "{}")
            names = sorted({str(m.get("id") or "") for m in data.get("data") or []
                            if m.get("id") and _keep_configured(str(m.get("id")))})
            return {"ok": True, "count": len(names),
                    "models": [{"name": n, "upstream": "", "api_base": ""}
                               for n in names],
                    "source": "/v1/models", "error": None}
        except Exception as e:  # noqa: BLE001 — kaputtes JSON darf nie crashen
            last_error = f"Antwort unlesbar: {e}"
    else:
        last_error = f"HTTP {status}" if status else (body[:120] or "unreachable")

    # Quelle 3: harte Liste aus Env (Gateway antwortet gar nicht brauchbar)
    if GATEWAY_MODELS:
        return {"ok": True, "count": len(GATEWAY_MODELS),
                "models": [{"name": n, "upstream": "", "api_base": ""}
                           for n in GATEWAY_MODELS],
                "source": "env:GATEWAY_MODELS", "error": None}
    return {"ok": False, "count": None, "models": [], "error": last_error}


def _usage_rows(conn) -> dict:
    """SpendLogs-Queries (24 h) — Read-only-Rolle hestia_ro."""
    window = "WHERE \"startTime\" >= now() - interval '24 hours'"
    sqls = {
        "requests_24h": f'SELECT COUNT(*) FROM {SPEND_TABLE} {window}',
        "tokens_24h": (
            f'SELECT COALESCE(SUM("total_tokens"), 0) FROM {SPEND_TABLE} {window}'),
        "spend_24h": (
            f'SELECT COALESCE(SUM("spend"), 0) FROM {SPEND_TABLE} {window}'),
        "errors_24h": (
            f'SELECT COUNT(*) FROM {SPEND_TABLE} {window} '
            "AND status IS NOT NULL AND lower(trim(status)) <> 'success'"),
        "last": (
            f'SELECT model, status, spend, "total_tokens", "startTime" '
            f'FROM {SPEND_TABLE} ORDER BY "startTime" DESC LIMIT 1'),
        "by_model": (
            f'SELECT model, COUNT(*) AS n, COALESCE(SUM("total_tokens"), 0) AS tokens, '
            f'COALESCE(SUM("spend"), 0) AS spend FROM {SPEND_TABLE} {window} '
            "GROUP BY model ORDER BY n DESC"),
    }
    out = {}
    with conn.cursor() as cur:
        for key, sql in sqls.items():
            cur.execute(sql)
            out[key] = cur.fetchall() if key in ("last", "by_model") else cur.fetchone()
    return out


def usage() -> dict | None:
    """Nutzung/Kosten der letzten 24 h aus LiteLLM_SpendLogs. None ohne DSN."""
    if not GATEWAY_DB_DSN:
        return None
    try:
        import psycopg2
    except ImportError:
        return {"ok": False, "reason": "psycopg2 nicht installiert (DSN vorhanden)"}
    try:
        conn = psycopg2.connect(GATEWAY_DB_DSN, connect_timeout=5)
    except Exception as e:  # noqa: BLE001 — DB down → ok=false statt Crash
        return {"ok": False, "reason": f"DB nicht erreichbar: {e}"}
    try:
        rows = _usage_rows(conn)
        conn.rollback()
    except Exception as e:  # noqa: BLE001 — Panel darf nie crashen
        return {"ok": False, "reason": f"Abfrage fehlgeschlagen: {e}"}
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    def _num(v):
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    last_rows = rows.get("last") or []
    last_row = None
    if last_rows:
        row = last_rows[0]
        started = row[4]
        last_row = {
            "model": row[0],
            "status": (row[1] or "").strip() or None,
            "spend": round(_num(row[2]), 6),
            "tokens": int(_num(row[3])),
            "at": started.isoformat(timespec="seconds")
                  if isinstance(started, datetime.datetime) else str(started or ""),
        }
    return {
        "ok": True,
        "reason": None,
        "requests_24h": int(_num((rows.get("requests_24h") or [0])[0])),
        "tokens_24h": int(_num((rows.get("tokens_24h") or [0])[0])),
        "spend_24h": round(_num((rows.get("spend_24h") or [0])[0]), 6),
        "errors_24h": int(_num((rows.get("errors_24h") or [0])[0])),
        "last": last_row,
        "by_model": [{"model": m, "count": int(_num(n)), "tokens": int(_num(t)),
                      "spend": round(_num(s), 6)}
                     for m, n, t, s in (rows.get("by_model") or [])],
    }


def payload(force: bool = False) -> dict:
    """API-Nutzlast für GET /api/gateway/health (best effort, wirft nie)."""
    if not force and _CACHE["data"] is not None \
            and time.monotonic() - _CACHE["ts"] < CACHE_TTL:
        return _CACHE["data"]

    h = health()
    out = {
        "gateway": {"up": h["up"], "latency_ms": h["latency_ms"],
                    "liveliness_ok": h["liveliness_ok"],
                    "readiness_ok": h["readiness_ok"],
                    "error": h["error"],
                    "checked_at": datetime.datetime.now().isoformat(timespec="seconds")},
        "models": models(),
        "usage": usage(),
        "base": GATEWAY_BASE,
    }
    _CACHE.update(ts=time.monotonic(), data=out)
    return out


if __name__ == "__main__":
    print(json.dumps(payload(force=True), indent=2, ensure_ascii=False))
