#!/usr/bin/env python3
"""knowledge_panel.py — Knowledge-Panel: obsidian-rag steuern und beobachten.

Der externe RAG-Dienst "obsidian-rag" (FastAPI, LAN auf dem Docker-Host,
Default http://10.0.10.10:8390) indiziert die Obsidian-Vault-Markdown-Dateien
in Qdrant. Dieses Modul ist der Thin-Client dafür — ALLE Aufrufe über stdlib
`urllib.request` (eigener User-Agent wie hermes.health(), Timeout 10 s) und
NIEMALS aufwärts werfend: das Panel darf nie crashen.

Env (docker-compose.yml hestia-Service):
  KNOWLEDGE_URL          Base-URL des Dienstes (Default http://10.0.10.10:8390)
  KNOWLEDGE_ADMIN_TOKEN  Admin-Token für /admin/* (Header X-Admin-Token).
                         Fehlt er, bleibt das Panel benutzbar: /health (ohne
                         Auth) zeigt den Status, /admin/* liefert klar benannte
                         "token fehlt"-Fehler statt Crash.

Fehlerkonvention: jedes Backend-Fragment gibt (http_status, payload_dict)
zurück — status 0 = Verbindung/Protokoll-Fehler, den der Aufrufer (server.py)
als 502 durchreicht. Validierungsfehler (scope/query/top_k) werfen ValueError,
die server.py als 400 mapped. Testbarkeit ohne Netz: base_url/token sind
Parameter bzw. Globals, die Tests per Monkeypatch setzen.
"""
import json
import os
import urllib.error
import urllib.request

KNOWLEDGE_URL = os.environ.get("KNOWLEDGE_URL", "http://10.0.10.10:8390")
ADMIN_TOKEN = os.environ.get("KNOWLEDGE_ADMIN_TOKEN", "")
HTTP_TIMEOUT = 10
USER_AGENT = "Hestia/1.0 (knowledge-panel)"
SCOPES = ("incremental", "full")
TOKEN_MISSING = "token fehlt — KNOWLEDGE_ADMIN_TOKEN nicht gesetzt"


# ── HTTP-Basis (ein Helfer, alles darüber darf nie an upward werfen) ────────


def _request(path: str, method: str = "GET", body=None, admin: bool = False,
             base_url: str | None = None, token: str | None = None) -> tuple:
    """Einen Aufruf gegen obsidian-rag fahren → (http_status, payload_dict).

    admin=True setzt den Header X-Admin-Token; ohne Token wird gar nicht erst
    gesendet (klarer TOKEN_MISSING-Fehler statt 401-Ratespiel). HTTP-Fehler
    (409/502 …) kommen als (code, upstream-dict) zurück, sonstige Fehler als
    (0, {"error": …}).
    """
    base_url = (base_url if base_url is not None else KNOWLEDGE_URL) or ""
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if admin:
        tok = token if token is not None else ADMIN_TOKEN
        if not str(tok).strip():
            return 0, {"error": TOKEN_MISSING}
        headers["X-Admin-Token"] = str(tok)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        base_url.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            status, raw = resp.status, resp.read().decode() or "{}"
    except urllib.error.HTTPError as e:
        # Upstream-Fehler (409 "job running" etc.) als Payload durchreichen —
        # der body enthält meist {"error": …}, den das Panel anzeigen kann.
        try:
            payload = json.loads(e.read().decode() or "{}")
        except Exception:  # noqa: BLE001 — Body nicht lesbar? Status reicht
            payload = {}
        if not isinstance(payload, dict):
            payload = {"error": str(payload)}
        return e.code, payload
    except Exception as e:  # noqa: BLE001 — Timeout, DNS, refused …
        return 0, {"error": f"obsidian-rag nicht erreichbar: {e}"}
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = {"error": f"ungültige JSON-Antwort: {raw[:120]}"}
    if not isinstance(payload, dict):
        payload = {"data": payload}
    return status, payload


# ── Payload-API (GET /api/knowledge) ───────────────────────────────────────


def payload(base_url: str | None = None, token: str | None = None) -> dict:
    """UI-Nutzlast: Health + Admin-Status, best effort, wirft nie.

    Health (/health, kein Auth) entscheidet über reachable; schlägt sie fehl,
    bleibt der Rest leer. /admin/status degradiert getrennt (status=None +
    status_error) — fehlender Admin-Token wird zusätzlich als `error`
    sichtbar gemacht ("token fehlt"), damit das Panel ihn klar anzeigt.
    """
    out = {"configured": bool(str(base_url if base_url is not None else KNOWLEDGE_URL).strip()),
           "reachable": False, "error": None, "health": None, "status": None}
    status, health = _request("/health", base_url=base_url, token=token)
    if status == 200:
        out["reachable"] = True
        out["health"] = health
    else:
        out["error"] = str(health.get("error") or f"HTTP {status or 'keine Verbindung'}")
        return out

    st_status, st = _request("/admin/status", admin=True, base_url=base_url, token=token)
    if st_status == 200:
        out["status"] = st
    else:
        out["status_error"] = str(st.get("error") or f"HTTP {st_status or 'keine Verbindung'}")
        if "token fehlt" in out["status_error"]:
            out["error"] = out["status_error"]
    return out


# ── Aktionen (POST-Endpunkte) ──────────────────────────────────────────────


def trigger(scope: str, base_url: str | None = None, token: str | None = None) -> tuple:
    """Reindex anstoßen → (http_status, payload). Validierung vorab.

    scope in {"incremental","full"}; sonst ValueError (server.py → 400).
    409 ("job running" am Upstream) wird auf die klare deutschsprachige
    Meldung gemappt, der Upstream-Payload bleibt als `detail` erhalten.
    """
    scope = str(scope or "").strip().lower()
    if scope not in SCOPES:
        raise ValueError(
            f"scope '{scope}' unbekannt — erlaubt: " + ", ".join(SCOPES))
    status, res = _request("/admin/reindex", method="POST", body={"scope": scope},
                           admin=True, base_url=base_url, token=token)
    if status == 0:
        return 502, res
    if status == 409:
        detail = {k: v for k, v in res.items() if k != "error"}
        return 409, {"error": "job läuft bereits", **({"detail": detail} if detail else {})}
    return status, res


def search(query: str, top_k: int = 5, base_url: str | None = None,
           token: str | None = None) -> tuple:
    """RAG-Testsuche → (http_status, payload). query/top_k vorab validiert."""
    query = str(query or "").strip()
    if not query:
        raise ValueError("query darf nicht leer sein")
    try:
        top_k = int(top_k)
    except (TypeError, ValueError):
        raise ValueError(f"top_k '{top_k}' ist keine ganze Zahl")
    if not (1 <= top_k <= 10):
        raise ValueError("top_k muss zwischen 1 und 10 liegen")
    status, res = _request("/admin/search", method="POST",
                           body={"query": query, "top_k": top_k},
                           admin=True, base_url=base_url, token=token)
    if status == 0:
        return 502, res
    return status, res


def rollback(base_url: str | None = None, token: str | None = None) -> tuple:
    """Auf die vorherige Qdrant-Collection zurückrollen (409 = keine vorhanden)."""
    status, res = _request("/admin/rollback", method="POST", body={},
                           admin=True, base_url=base_url, token=token)
    if status == 0:
        return 502, res
    return status, res


if __name__ == "__main__":
    print(json.dumps(payload(), indent=2, ensure_ascii=False))
