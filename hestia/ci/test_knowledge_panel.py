#!/usr/bin/env python3
"""Regressionstests für hestia/backend/knowledge_panel.py — KEIN Netz.

Das Knowledge-Panel spricht den externen RAG-Dienst "obsidian-rag" an
(/health, /admin/status, /admin/reindex, /admin/search, /admin/rollback).
Diese Tests ersetzen urllib.request.urlopen durch einen Fake und halten fest:

  1. payload() degradiert, wenn der Dienst nicht erreichbar ist
     (reachable=False, error gesetzt, health/status=None, kein Crash).
  2. payload() ohne Admin-Token: Health klappt, Status liefert "token fehlt"
     (status_error + error) statt Crash.
  3. trigger() lehnt ungültige Scopes mit ValueError ab; gültige Scopes
     erzeugen einen POST /admin/reindex mit X-Admin-Token-Header.
  4. 409 ("job running") wird auf die Meldung "job läuft bereits" gemappt
     (Status bleibt 409, Upstream-Payload als detail erhalten).
  5. search() lehnt leere Query und top_k außerhalb 1–10 ab.
  6. rollback() gibt 409 unverändert durch ("no previous collection").
  7. server.py routet die vier Knowledge-Endpunkte (Ast-Check: import,
     GET-Zweig, POST-Zweige, POST-only-405-Tuple, Docstring).

Läuft mit pytest UND direkt:
    pytest -q hestia/ci/test_knowledge_panel.py
    python3 hestia/ci/test_knowledge_panel.py
"""
import io
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

import knowledge_panel as kp  # noqa: E402

fails = []


def check(label, cond, extra=""):
    mark = "ok  " if cond else "FAIL"
    print(f"  {mark} {label}" + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails.append(label)


# ── Fake-Urllib: Antworten je Pfad protokollieren ───────────────────────────

class FakeResponse(io.BytesIO):
    status = 200

    def __init__(self, body, status=200):
        super().__init__(body if isinstance(body, bytes) else body.encode())
        self.status = status


CALLS = []


def fake_urlopen_factory(responses):
    """responses: {pfad: (status, body_dict)} — eintraglos → Verbindungsfehler."""

    def fake_urlopen(req, timeout=None):
        # Pfadanteil aus der vollen URL abschneiden (nach scheme://host)
        idx = req.full_url.find("/", req.full_url.find("//") + 2)
        path = req.full_url[idx:]
        CALLS.append({
            "path": path,
            "method": req.get_method(),
            "headers": dict(req.headers),
            "body": json.loads(req.data.decode()) if req.data else None,
        })
        entry = responses.get(path)
        if entry is None:
            raise urllib.error.URLError("connection refused (Fake)")
        status, body = entry
        if status >= 400:
            raise urllib.error.HTTPError(
                req.full_url, status, "err", {}, io.BytesIO(json.dumps(body).encode()))
        return FakeResponse(json.dumps(body).encode(), status)

    return fake_urlopen


def install(responses):
    CALLS.clear()
    return fake_urlopen_factory(responses)


# ── Tests ────────────────────────────────────────────────────────────────────

def test_payload_unreachable():
    """Dienst nicht erreichbar → degradiert, kein Crash."""
    old = kp.urllib.request.urlopen
    kp.urllib.request.urlopen = install({})
    try:
        out = kp.payload(base_url="http://fake:1", token="t")
        check("unreachable: reachable=False", out["reachable"] is False)
        check("unreachable: error gesetzt", bool(out["error"]))
        check("unreachable: health/status None",
              out["health"] is None and out["status"] is None)
        check("unreachable: configured True (URL gesetzt)", out["configured"] is True)
    finally:
        kp.urllib.request.urlopen = old


def test_payload_ok_and_token_missing():
    """Health klappt, Status ohne Token → 'token fehlt', Health-Chips sichtbar."""
    health = {"ok": True, "service": "obsidian-rag", "version": "1.0",
              "tei": {"ok": True, "model": "Qwen3-Embedding-0.6B", "error": None},
              "qdrant": {"ok": True, "collection": "c1", "points": 123,
                         "alias": "obsidian_current", "error": None},
              "index": {"files": 4243, "chunks": 5231, "model": "m", "dim": 1024,
                        "chunker_version": 1},
              "ingest": {"last_run_at": None, "last_ok_at": None,
                         "last_ok_age_s": 42, "last_mode": "incremental",
                         "last_error": None, "next_run_at": None, "running": False},
              "settings": {"score_min": 0.42, "margin_min": 0.03}}
    old = kp.urllib.request.urlopen
    kp.urllib.request.urlopen = install({
        "/health": (200, health),
        "/admin/status": (200, {"running_job": None, "active_collection": "c1"}),
    })
    try:
        out = kp.payload(base_url="http://fake:1", token="secret")
        check("payload ok: reachable", out["reachable"] is True)
        check("payload ok: health durchgereicht",
              out["health"].get("index", {}).get("chunks") == 5231)
        check("payload ok: status durchgereicht",
              out["status"].get("active_collection") == "c1")
        check("payload ok: kein Fehler", out["error"] is None)
        admin_calls = [c for c in CALLS if c["path"] == "/admin/status"]
        check("payload ok: X-Admin-Token gesendet",
              admin_calls and admin_calls[0]["headers"].get("X-admin-token") == "secret",
              str(admin_calls[0]["headers"] if admin_calls else "kein Call"))
    finally:
        kp.urllib.request.urlopen = old

    # Ohne Token: Status schlägt fehl (kein Header, klarer Fehler)
    kp.urllib.request.urlopen = install({"/health": (200, health)})
    try:
        out = kp.payload(base_url="http://fake:1", token="")
        check("token fehlt: health trotzdem da", out["health"] is not None)
        check("token fehlt: status None", out["status"] is None)
        check("token fehlt: status_error nennt Token",
              "token fehlt" in (out["status_error"] or ""), str(out))
        check("token fehlt: error sichtbar", "token fehlt" in (out["error"] or ""))
    finally:
        kp.urllib.request.urlopen = old


def test_trigger_validation_and_409():
    """trigger(): ungültiger Scope → ValueError; 409 → 'job läuft bereits'."""
    for bad in ("", "alles", None):
        try:
            kp.trigger(bad, base_url="http://fake:1", token="t")
            check(f"trigger: Scope {bad!r} abgelehnt", False, "kein ValueError")
        except ValueError:
            check(f"trigger: Scope {bad!r} abgelehnt", True)
    old = kp.urllib.request.urlopen
    kp.urllib.request.urlopen = install({
        "/admin/reindex": (202, {"started": True, "job": {"scope": "full"}})})
    try:
        # Scope wird bewusst normalisiert (trim + lower) statt abgelehnt
        status, res = kp.trigger("FULL ", base_url="http://fake:1", token="t")
        check("trigger: Scope 'FULL ' normalisiert", status == 202)
        call = [c for c in CALLS if c["path"] == "/admin/reindex"][-1]
        check("trigger: Body scope normalisiert", call["body"] == {"scope": "full"})
    finally:
        kp.urllib.request.urlopen = old

    kp.urllib.request.urlopen = install({
        "/admin/reindex": (202, {"started": True, "job": {"scope": "incremental"}})})
    try:
        status, res = kp.trigger("incremental", base_url="http://fake:1", token="t")
        check("trigger: 202 durchgereicht", status == 202 and res.get("started") is True)
        call = [c for c in CALLS if c["path"] == "/admin/reindex"][-1]
        check("trigger: Body scope", call["body"] == {"scope": "incremental"})
        check("trigger: Header Token", call["headers"].get("X-admin-token") == "t")
        check("trigger: POST", call["method"] == "POST")
    finally:
        kp.urllib.request.urlopen = old

    kp.urllib.request.urlopen = install({
        "/admin/reindex": (409, {"error": "job running", "job": {"scope": "full"}})})
    try:
        status, res = kp.trigger("full", base_url="http://fake:1", token="t")
        check("trigger 409: Status bleibt", status == 409)
        check("trigger 409: Meldung gemappt", res.get("error") == "job läuft bereits")
        check("trigger 409: Detail erhalten", res.get("detail", {}).get("job", {}).get("scope") == "full")
    finally:
        kp.urllib.request.urlopen = old


def test_search_validation():
    """search(): leere Query und top_k außerhalb 1–10 → ValueError."""
    for bad_q in ("", "   ", None):
        try:
            kp.search(bad_q, base_url="http://fake:1", token="t")
            check(f"search: Query {bad_q!r} abgelehnt", False, "kein ValueError")
        except ValueError:
            check(f"search: Query {bad_q!r} abgelehnt", True)
    for bad_k in (0, 11, "x", None):
        try:
            kp.search("thema", top_k=bad_k, base_url="http://fake:1", token="t")
            check(f"search: top_k {bad_k!r} abgelehnt", False, "kein ValueError")
        except ValueError:
            check(f"search: top_k {bad_k!r} abgelehnt", True)
    old = kp.urllib.request.urlopen
    kp.urllib.request.urlopen = install({
        "/admin/search": (200, {"top_score": 0.62, "margin": 0.11, "n_results": 1,
                                "escalate": False, "reason": "", "took_ms": 42,
                                "hits": [{"path": "/a.md", "title": "A", "score": 0.62,
                                          "snippet": "…"}], "truncated": False})})
    try:
        status, res = kp.search("thema", top_k=5, base_url="http://fake:1", token="t")
        check("search: 200 + hits", status == 200 and res["n_results"] == 1)
        call = [c for c in CALLS if c["path"] == "/admin/search"][-1]
        check("search: Body", call["body"] == {"query": "thema", "top_k": 5})
        # Verbindungsfehler → 502 statt Crash
        kp.urllib.request.urlopen = install({})
        status, res = kp.search("thema", base_url="http://fake:1", token="t")
        check("search: Verbindungsfehler → 502", status == 502 and "error" in res)
    finally:
        kp.urllib.request.urlopen = old


def test_rollback():
    """rollback(): 409 (keine vorherige Collection) unverändert durchreichen."""
    old = kp.urllib.request.urlopen
    kp.urllib.request.urlopen = install({
        "/admin/rollback": (409, {"error": "no previous collection"})})
    try:
        status, res = kp.rollback(base_url="http://fake:1", token="t")
        check("rollback 409: Status bleibt", status == 409)
        check("rollback 409: Meldung unverändert", res.get("error") == "no previous collection")
    finally:
        kp.urllib.request.urlopen = old
    kp.urllib.request.urlopen = install({
        "/admin/rollback": (200, {"ok": True, "active_collection": "c1"})})
    try:
        status, res = kp.rollback(base_url="http://fake:1", token="t")
        check("rollback 200: ok", status == 200 and res.get("ok") is True)
    finally:
        kp.urllib.request.urlopen = old


def test_server_routing():
    """server.py: Modul eingebunden, Routen + 405-Tuple + Docstring vorhanden."""
    import ast

    src_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", "backend", "server.py")
    with open(src_path, encoding="utf-8") as fh:
        src = fh.read()
    tree = ast.parse(src)
    text = src
    check("server: knowledge import",
          "import knowledge_panel as knowledge_mod" in text)
    for needle in ("path == \"/api/knowledge\"",
                   "path == \"/api/knowledge/reindex\"",
                   "path == \"/api/knowledge/search\"",
                   "path == \"/api/knowledge/rollback\""):
        check(f"server: Route {needle}", needle in text)
    check("server: POST-only-Tuple erweitert",
          '"/api/knowledge/reindex", "/api/knowledge/search",\n                    "/api/knowledge/rollback"' in text)
    check("server: Docstring erwähnt /api/knowledge",
          "GET  /api/knowledge" in text)
    # AST-Konsistenz: Datei muss trotzdem parsendokumentiert sein
    check("server: Datei parst sauber", isinstance(tree, ast.Module))


def main() -> int:
    test_payload_unreachable()
    test_payload_ok_and_token_missing()
    test_trigger_validation_and_409()
    test_search_validation()
    test_rollback()
    test_server_routing()
    print(f"\n{'OK' if not fails else 'FAILURES: ' + ', '.join(fails)}")
    return 1 if fails else 0


def test_knowledge_panel():
    """pytest-Einstieg: führt die gesamte Suite aus."""
    fails.clear()
    assert main() == 0, f"Regressionen: {fails}"


if __name__ == "__main__":
    sys.exit(main())
