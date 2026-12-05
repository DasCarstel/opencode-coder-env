#!/usr/bin/env python3
"""accounts.py — Budget-Überwachung der Provider-Konten (OpenCode Go).

Quelle der Wahrheit ist .opencode/hestia-accounts.jsonc (SOT, wie die
Fallbacks-Datei via GitHub Contents API gelesen). Jedes Konto hat einen
keyRef auf ein Feld im OpenBao-Pfad secret/data/mcp/opencode-go; der
bootstrap.py lädt diese Felder als OC_GO_DEFAULT1..3 nach Env.

P1 macht bewusst NUR Abfrage + Anzeige. switch_account() dispatcht zuerst den
Workflow switch-account.yml (der Key des Zielkontos aus OpenBao
secret/data/mcp/opencode-go wird im CI in die OpenCode-Container gesetzt).
Die Bestätigung ist bewusst ASYNCHRON: der Verifikations-Thread
(_verify_switch) sucht den dispatched Run, pollt seinen Status und schreibt
erst bei conclusion "success" das Feld "active" in die SOT (diese Datei)
zurück — bei CI-Fehlern bleibt die SOT unangetastet und der aktive Account
bleibt der alte (lastSwitch/Cooldown starten nur bei Erfolg). Ein Cooldown
nach Fehlern gibt es bewusst trotzdem nicht für MANUELLE Wechsel — sie dürfen
sofort wiederholt werden. Nur die AUTOMATIK (mode=auto) backt nach
aufeinanderfolgenden Fehlern exponentiell ab (SWITCH_BACKOFF_BASE → Cap
SWITCH_BACKOFF_MAX, Reset bei Erfolg), damit ein hartnäckiger CI-Fehler nicht
alle paar Minuten erneut dispatcht und die GitHub-Mails flutet. Früher wurde
die SOT VOR dem Dispatch geschrieben und der Erfolg
gemeldet, bevor CI überhaupt gelaufen war (Panel zeigte den falschen Account,
real passiert am 2026-10 bei einem CI-Fehler). Hestia ist damit weiterhin die
EINZIGE Stelle, die den aktiven Account bestimmt — das gleichnamige Feld
"active" im OpenBao-Secret wird nicht mehr benutzt. Der Key wird im
Panel-Prozess nie gelesen oder angefasst.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import github_api
import hjsonc

ACCOUNTS_PATH = os.environ.get("HESTIA_ACCOUNTS_PATH", ".opencode/hestia-accounts.jsonc")
CACHE_TTL = int(os.environ.get("HESTIA_ACCOUNTS_CACHE", "60"))   # Sekunden für die Usage-Cache
CONFIG_TTL = 300                                                 # Sekunden für die Config (SOT)
HTTP_TIMEOUT = 10
# Workflow, der den eigentlichen Konto-Wechsel ausführt (OpenBao + Container).
SWITCH_WORKFLOW = os.environ.get("HESTIA_SWITCH_WORKFLOW", "switch-account.yml")
DEFAULT_COOLDOWN = int(os.environ.get("HESTIA_SWITCH_COOLDOWN") or 1800)   # Sekunden
# --- Auto-Wechsel-Backoff (Circuit Breaker, NUR für die Automatik) ---
# Nach aufeinanderfolgenden CI-Fehlern pausiert der automatische Wechsel
# exponentiell (900 s → 30 min → 1 h → 2 h → 4 h → 6 h-Cap); Erfolg setzt
# alles zurück. Manuelle/Panel-Wechsel sind davon NICHT betroffen.
SWITCH_BACKOFF_BASE = int(os.environ.get("HESTIA_SWITCH_BACKOFF_BASE") or 900)      # s nach dem 1. Fehlversuch
SWITCH_BACKOFF_MAX = int(os.environ.get("HESTIA_SWITCH_BACKOFF_MAX") or 6 * 3600)   # s Obergrenze (6 h)
# --- Wechsel-Verifikation (SOT-Commit erst nach CI-Erfolg) ---
VERIFY_FIND_TIMEOUT = int(os.environ.get("HESTIA_VERIFY_FIND_TIMEOUT") or 90)    # s bis der dispatched Run auftaucht
VERIFY_POLL_INTERVAL = int(os.environ.get("HESTIA_VERIFY_POLL_INTERVAL") or 15)  # s zwischen Status-Polls
VERIFY_MAX_RUNTIME = int(os.environ.get("HESTIA_VERIFY_MAX_RUNTIME") or 20 * 60)  # s Obergrenze für den CI-Lauf
PENDING_RETENTION = 120                                     # s: abgeschlossenes pending lesbar halten

LOCK = threading.Lock()
_CONFIG_CACHE = {"at": 0.0, "cfg": None}
_STATE_CACHE = {"at": 0.0}
# Drossel fürs Backoff-Log: zuletzt geloggte Restminute (sonst loggt der Loop
# jeden Tick dieselbe Meldung).
_backoff_logged_minute = -1

STATE = {
    "ok": True,
    "mode": "auto",
    "interval": 900,        # Default = checkIntervalSeconds-Fallback (15 min)
    "active": None,
    "accounts": [],
    "lastRun": None,
    "events": [],
    "error": None,
    "recommendation": {"switchRecommended": False, "target": None, "reason": ""},
    # --- P2: Wechsel ---
    "lastSwitch": None,     # Unix-Zeitpunkt des letzten ERFOLGREICHEN Wechsels
                            # (Cooldown startet nur nach Erfolg — Fehlversuche
                            # blockieren den nächsten manuellen Versuch nicht)
    "switching": False,     # kurzzeitig WAHREND des Dispatches (nicht mehr für die Verifikation)
    "switchPending": None,  # Live-Status eines laufenden/abgeschlossenen Wechsels
                            # (nur im Prozess, kein Redis): siehe switch_account()
    "switchWorkflow": SWITCH_WORKFLOW,
    # --- Backoff/Circuit Breaker für AUTOMATISCHE Wechsel (manuell nie blockiert) ---
    "switchFailCount": 0,       # aufeinanderfolgende Fehlversuche (Erfolg setzt auf 0)
    "switchBackoffUntil": None, # Unix-Ts: Auto-Wechsel pausiert bis hier (siehe _finish_failed)
    "lastSwitchError": None,    # letzter Fehler des Wechsels (Panel-Anzeige)
}


def _log(msg):
    print(f"[hestia-accounts] {time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def _config(force: bool = False) -> dict:
    """SOT (JSONC) lesen; 300 s Cache, damit der Panel-Polling nicht GitHub plagt."""
    now = time.time()
    with LOCK:
        if not force and _CONFIG_CACHE["cfg"] is not None \
                and now - _CONFIG_CACHE["at"] < CONFIG_TTL:
            return _CONFIG_CACHE["cfg"]
    cfg, err = {}, None
    try:
        raw = github_api.get_file(ACCOUNTS_PATH)
        if raw:
            cfg = hjsonc.parse(raw) or {}
        else:
            err = f"{ACCOUNTS_PATH} nicht lesbar (fehlt oder leer)"
    except Exception as e:  # noqa: BLE001
        err = str(e)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg["_error"] = err
    with LOCK:
        _CONFIG_CACHE["at"] = now
        _CONFIG_CACHE["cfg"] = cfg
    return cfg


def _key(field: str) -> str:
    """API-Key aus dem Env (vom bootstrap.py aus OpenBao geladen)."""
    return os.environ.get("OC_GO_" + str(field or "").upper(), "")


def _fetch(account: dict, provider: dict) -> dict:
    """Usage eines Kontos abfragen. P1: nur http-json-Adapter (OpenCode Go)."""
    if (provider or {}).get("type") != "http-json":
        return {"ok": False, "error": "kein Adapter (Platzhalter)", "windows": {}}
    url = provider.get("url") or ""
    key = _key((account.get("keyRef") or {}).get("field") or account.get("id") or "")
    if not key:
        return {"ok": False, "error": "kein Key im Env", "windows": {}}
    # opencode.ai weist den Default-urllib-User-Agent mit 403 ab → eigener UA nötig.
    headers = {"Accept": "application/json", "User-Agent": "Hestia/1.0 (opencode-model-panel)"}
    if (provider.get("auth") or "bearer").lower() == "bearer":
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode(errors="replace")[:200].strip()
        except Exception:  # noqa: BLE001
            pass
        # Nur ein echtes EntitlementError ist "nicht abonniert" — andere 403
        # (z. B. WAF/User-Agent) mit Code + Body zeigen, damit sie diagnostizierbar sind.
        if e.code == 403 and "EntitlementError" in body:
            return {"ok": False, "error": "nicht abonniert", "windows": {}}
        return {"ok": False, "error": f"HTTP {e.code}: {body}".strip(), "windows": {}}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "windows": {}}

    usage = payload.get("usage") or {}
    windows = {}
    for name, api_key in (provider.get("windows") or {}).items():
        w = usage.get(api_key) or {}
        try:
            percent = float(w.get("percent") or 0)
        except (TypeError, ValueError):
            percent = 0.0
        status = w.get("status") or "unknown"
        used = max(0.0, min(100.0, percent))
        free = 0.0 if status == "rate-limited" else max(0.0, 100.0 - used)
        windows[name] = {
            "used": round(used, 1),
            "free": round(free, 1),
            "status": status,
            "resetsAt": w.get("resetsAt") or "",
        }
    return {"ok": True, "error": None, "windows": windows}


def _min_free(account: dict, windows) -> float:
    """Kleinster Frei-Wert über die betrachteten Fenster (fehlende Fenster = 0)."""
    vals = []
    for name in windows:
        w = (account.get("windows") or {}).get(name)
        if not w:
            return 0.0
        vals.append(float(w.get("free") or 0))
    return min(vals) if vals else 0.0


def _avg_used(account: dict, windows) -> float:
    vals = []
    for name in windows:
        w = (account.get("windows") or {}).get(name)
        if w:
            vals.append(float(w.get("used") or 0))
    return sum(vals) / len(vals) if vals else 0.0


def _exhausted(account: dict) -> bool:
    """Konto aktuell gesperrt? — irgendein Fenster 0 % frei oder rate-limited.

    Gleiche Definition wie Regel 1 (`switchWhenExhausted`) und das
    "gesperrt"-Badge im Panel. Ein gesperrtes Abo lässt sich nicht
    leerverbrauchen: "use it or lose it" kann dort nichts retten, und die
    Usage-API setzt `free` für rate-limited Fenster ohnehin auf 0.
    """
    for w in (account.get("windows") or {}).values():
        if not isinstance(w, dict):
            continue
        if w.get("status") == "rate-limited":
            return True
        try:
            if float(w.get("free") or 0) <= 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _min_for_window(name: str, min_remaining: float, min_by_window) -> float:
    """Mindestgrenze für ein Fenster: per-Window-Override vor globalem Wert."""
    if isinstance(min_by_window, dict):
        v = min_by_window.get(name)
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return min_remaining


def _within_for_window(name: str, within_hours: float, within_by_window) -> float:
    """Vorlauf für ein Fenster: per-Window-Override vor globalem Wert."""
    if isinstance(within_by_window, dict):
        v = within_by_window.get(name)
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return within_hours


def _expiring(account: dict, windows, within_hours: float, min_remaining: float,
              min_by_window=None, within_by_window=None):
    """Fenster, das innerhalb von within_hours zurücksetzt und noch >= min_remaining % frei hat.

    Rückgabe: {"window": <name>, "hoursLeft": float, "free": float} oder None.

    Gesperrte Konten liefern immer None (siehe _exhausted): Ein Abo, das in
    einem anderen Fenster bei 0 % steht, kann man nicht mehr leerverbrauchen —
    das Panel zeigte sonst "⚡ wird jetzt bevorzugt leergefahren" für bereits
    leere Konten (beobachtet 2026-10-18: Monatsfenster 0 %, Wochenfenster
    100 % frei).
    """
    if _exhausted(account):
        return None
    best = None
    for name in (windows or []):
        w = (account.get("windows") or {}).get(name) or {}
        try:
            free = float(w.get("free") or 0)
        except (TypeError, ValueError):
            continue
        # Nur zählen, wenn vom Fenster noch etwas übrig ist — ein leeres
        # Abo bringt keinen Benefit, das tut schon die Erschöpft-Regel.
        # Per-Window-Override: z. B. Monatsfenster mit Grenze 0 rettet
        # beliebig kleine Monatsreste (0 % selbst bleibt gesperrt).
        mw = _min_for_window(name, min_remaining, min_by_window)
        if free < mw:
            continue
        iso = str(w.get("resetsAt") or "")
        if not iso:
            continue
        try:
            dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hours = (dt - datetime.now(timezone.utc)).total_seconds() / 3600.0
        # Vergangene/ungültige Zeitpunkte und zu weit entfernte Resets ignorieren.
        # Per-Window-Override: z. B. Monatsfenster mit 72 h Vorlauf statt 24 h.
        wh = _within_for_window(name, within_hours, within_by_window)
        if not (0 <= hours <= wh):
            continue
        if best is None or hours < best["hoursLeft"]:
            best = {"window": name, "hoursLeft": hours, "free": free}
    return best


def _drain_windows(account: dict, windows, within_hours: float, min_remaining: float,
                   min_by_window=None, within_by_window=None) -> dict:
    """Pro Fenster: wann wäre es leerfahrbar? (nur Anzeige, keine Policy)

    Liefert eine Map name -> Eintrag
      {"state", "window", "free", "minRemaining", "resetsAt", "startsAt",
       "hoursLeft"}
    mit state:
      "draining"        Fenster qualifiziert jetzt (Reset <= withinHours, >= minRemaining % frei)
      "scheduled"       qualifiziert, sobald startsAt (= Reset - withinHours) erreicht ist
      "too_little_free" Rest < minRemaining % -> bis zum Reset gar nicht leerfahrbar

    Nur Fenster mit gültigem, zukünftigem resetsAt tauchen auf. Bei gesperrtem
    Konto (_exhausted) kommt einheitlich ein LEERES dict zurück: die
    Fensterzeilen nutzen dann das bestehende "gesperrt"-Badge (siehe Frontend).
    """
    if _exhausted(account):
        return {}
    out = {}
    for name in (windows or []):
        w = (account.get("windows") or {}).get(name) or {}
        iso = str(w.get("resetsAt") or "")
        if not iso:
            continue
        try:
            dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hours = (dt - datetime.now(timezone.utc)).total_seconds() / 3600.0
        if hours < 0:
            continue
        try:
            free = float(w.get("free") or 0)
        except (TypeError, ValueError):
            continue
        # Effektive Fenstergrenze (per-Window-Override vor globalem Wert).
        # Grenze 0: free == 0 ist durch _exhausted ohnehin gesperrt, aber ein
        # Fenster darf bei Grenze 0 nicht "scheduled" liefern, solange kein
        # Rest vorhanden ist — daher draining/scheduled nur bei free > 0.
        mw = _min_for_window(name, min_remaining, min_by_window)
        # Effektiver Vorlauf (per-Window-Override vor globalem Wert).
        wh = _within_for_window(name, within_hours, within_by_window)
        if free > 0 and free >= mw and hours <= wh:
            state = "draining"
        elif free > 0 and free >= mw:
            state = "scheduled"
        else:
            state = "too_little_free"
        out[name] = {"state": state, "window": name, "free": free,
                     "minRemaining": mw, "resetsAt": iso,
                     "startsAt": (dt - timedelta(hours=wh)).isoformat(),
                     "hoursLeft": hours, "withinHours": wh}
    return out


def _drain_plan(account: dict, windows, within_hours: float, min_remaining: float,
                min_by_window=None, within_by_window=None):
    """Bester Eintrag aus _drain_windows (Anzeige in der Account-Karte).

    Signaturen/Rückgabe wie bisher: der Eintrag mit dem besten Zustand
    (draining < scheduled < too_little_free) und dann frühestem Reset — oder
    {"state": "blocked", ...} bei gesperrtem Konto (siehe _exhausted), None
    ohne qualifiziertes Fenster.
    """
    if _exhausted(account):
        return {"state": "blocked", "window": None, "free": None,
                "minRemaining": min_remaining, "resetsAt": "", "startsAt": "",
                "hoursLeft": None}
    rank = {"draining": 0, "scheduled": 1, "too_little_free": 2}
    best = None
    for cand in _drain_windows(account, windows, within_hours, min_remaining,
                               min_by_window, within_by_window).values():
        key = (rank[cand["state"]], cand["hoursLeft"])
        if best is None or key < best[0]:
            best = (key, cand)
    return best[1] if best else None


def evaluate(cfg: dict, accounts: list) -> dict:
    """Reine Funktion: Wechsel-Empfehlung aus Config + aktuellem Zustand.

    Reihenfolge: bald ablaufend ("use it or lose it") → erschöpft → Gleichgewicht.
    """
    policy = cfg.get("policy") or {}
    bal = policy.get("balance") or {}
    out = {"switchRecommended": False, "target": None, "reason": ""}
    if policy.get("mode") == "off":
        out["reason"] = "Policy-Modus: off"
        return out
    active_id = str(cfg.get("active") or "")   # SOT (diese Datei) ist die einzige Quelle
    active = next((a for a in accounts if a.get("id") == active_id), None)
    others = [a for a in accounts
              if a.get("id") != active_id and a.get("ok") and a.get("windows")]

    # --- Regel 0: bald ablaufendes Abo bevorzugen ("use it or lose it") ---
    # Steht das bevorzugte Konto schon auf active, greifen die Regeln unten.
    exp = policy.get("expiring") or {}
    if exp.get("enabled") and active_id:
        within = float(exp.get("withinHours") or 24)
        min_rem = float(exp.get("minRemainingPercent") or 0)
        min_by = exp.get("minRemainingPercentByWindow") or None
        within_by = exp.get("withinHoursByWindow") or None
        ewin = exp.get("windows") or ["weekly", "monthly"]
        # Hysterese: Ist das AKTIVE Konto selbst bald ablaufend (und hat dort noch
        # Guthaben), wird es bis zu seinem Reset abgearbeitet — genau das ist die
        # Absicht von "use it or lose it". Ohne diese Sperre betrachtet die Regel
        # in `others` nur die jeweils ANDEREN Konten: laufen zwei Abos gleichzeitig
        # bald ab, zeigt jede Prüfung nach Ablauf des Cooldowns auf das jeweils
        # andere Konto → Endlos-Ping-Pong im Cooldown-Takt (beobachtet am
        # 2026-10-18 zwischen default2 und default3, alle ~30 min).
        # Ein selbst gesperrtes aktives Konto (siehe _exhausted) bremst die
        # Regel bewusst nicht: es lässt sich ohnehin nicht abarbeiten.
        if active is not None and _expiring(active, ewin, within, min_rem, min_by,
                                            within_by) is None:
            soon = [(a, _expiring(a, ewin, within, min_rem, min_by, within_by))
                    for a in others]
            soon = [(a, e) for a, e in soon if e]
            if soon:
                best_acc, best_exp = min(soon, key=lambda p: p[1]["hoursLeft"])
                out.update({"switchRecommended": True, "target": best_acc["id"],
                            "reason": (f"bald ablaufend ({best_exp['window']}-Reset in "
                                       f"{best_exp['hoursLeft']:.1f} h, {best_exp['free']:.0f} % frei)")})
                return out

    # --- Regel 1: aktives Konto erschöpft (0 % frei oder rate-limited) ---
    if policy.get("switchWhenExhausted", True) and active and active.get("ok"):
        dead = [n for n, w in (active.get("windows") or {}).items()
                if (w.get("status") == "rate-limited" or float(w.get("free") or 0) <= 0)]
        if dead:
            pool = [a for a in others if _min_free(a, (active.get("windows") or {}).keys()) > 0]
            if pool:
                best = max(pool, key=lambda a: _min_free(a, (active.get("windows") or {}).keys()))
                out.update({"switchRecommended": True, "target": best["id"],
                            "reason": f"aktiv erschöpft ({', '.join(dead)})"})
            else:
                out["reason"] = f"aktiv erschöpft ({', '.join(dead)}) — kein Ziel frei"
            return out

    # --- Regel 2: weiches Gleichgewicht über die Balance-Fenster ---
    if not (bal.get("enabled") and active and active.get("ok") and others):
        return out
    bwin = bal.get("windows") or ["weekly", "monthly"]
    active_avg = _avg_used(active, bwin)
    others_avg = sum(_avg_used(a, bwin) for a in others) / len(others)
    spread = float(bal.get("maxSpreadPercentPoints") or 25)
    head = float(bal.get("minHeadroomPercent") or 30)
    if active_avg - others_avg >= spread:
        pool = [a for a in others if _min_free(a, bwin) >= head]
        if pool:
            best = max(pool, key=lambda a: _min_free(a, bwin))
            out.update({"switchRecommended": True, "target": best["id"],
                        "reason": "Gleichgewicht (Woche/Monat)"})
    return out


def refresh(force: bool = False) -> dict:
    """Alle Konten abfragen und STATE neu aufbauen."""
    now = time.time()
    with LOCK:
        fresh = _STATE_CACHE["at"] and now - _STATE_CACHE["at"] < CACHE_TTL
    if fresh and not force:
        with LOCK:
            return dict(STATE)

    cfg = _config(force=force)
    providers = cfg.get("providers") or {}
    active_id = str(cfg.get("active") or "")   # SOT (diese Datei) ist die einzige Quelle
    results = []
    for acc in (cfg.get("accounts") or []):
        provider = providers.get(acc.get("provider")) or {}
        key = _key((acc.get("keyRef") or {}).get("field") or acc.get("id") or "")
        res = _fetch(acc, provider)
        results.append({
            "id": acc.get("id"),
            "label": acc.get("label") or acc.get("id"),
            "provider": acc.get("provider"),
            "priority": acc.get("priority"),
            # 'ok' = Usage-Endpoint erreichbar (GET, gratis). Ehemalige
            # Mini-Modellaufrufe (_probe) sind entfernt: 864 wirkungslose
            # POSTs/Tag, und der URL-Bau war falsch (provider.url = Usage-URL
            # + "/chat/completions" → 404). Ob ein Konto wirklich limitiert
            # ist, meldet inzwischen OpenCode selbst — der Ereignis-Watcher
            # des Ausfallschutzes klassifiziert free-limit/quota-Events.
            "isActive": acc.get("id") == active_id,
            "hasKey": bool(key),
            "ok": bool(res.get("ok")),
            "error": res.get("error"),
            "windows": res.get("windows") or {},
        })
    results.sort(key=lambda a: (a.get("priority") is None, a.get("priority") or 0, a.get("id") or ""))
    policy = cfg.get("policy") or {}
    exp = policy.get("expiring") or {}
    if exp.get("enabled"):
        # Pro Konto das bald zurücksetzende Fenster markieren (Anzeige + Regel 0).
        within = float(exp.get("withinHours") or 24)
        min_rem = float(exp.get("minRemainingPercent") or 0)
        min_by = exp.get("minRemainingPercentByWindow") or None
        within_by = exp.get("withinHoursByWindow") or None
        ewin = exp.get("windows") or ["weekly", "monthly"]
        for acc in results:
            acc["expiring"] = _expiring(acc, ewin, within, min_rem, min_by, within_by)
            acc["drain"] = _drain_plan(acc, ewin, within, min_rem, min_by, within_by)
            acc["drainWindows"] = _drain_windows(acc, ewin, within, min_rem, min_by,
                                                 within_by)
    else:
        for acc in results:
            acc["expiring"] = None
            acc["drain"] = None
            acc["drainWindows"] = None
    rec = evaluate(cfg, results)
    with LOCK:
        STATE["ok"] = not cfg.get("_error") and all(a["ok"] for a in results) if results else False
        STATE["mode"] = policy.get("mode") or "auto"
        STATE["interval"] = int(cfg.get("checkIntervalSeconds") or 900)
        # Default 900 s (15 min) statt 300 s: die Mini-Proben sind entfallen,
        # der Plan S-1 senkt die Abfragefrequenz auf ~192 GETs/Tag pro Konto.
        STATE["active"] = active_id or None
        STATE["accounts"] = results
        STATE["lastRun"] = time.time()
        STATE["error"] = cfg.get("_error")
        STATE["recommendation"] = rec
        STATE["display"] = cfg.get("display") or {}
        STATE["policy"] = policy
        _STATE_CACHE["at"] = time.time()
        return dict(STATE)


def state() -> dict:
    """Panel-Abfrage: Cache nutzen, aber spätestens nach CACHE_TTL neu laden."""
    try:
        return refresh()
    except Exception as e:  # noqa: BLE001
        with LOCK:
            st = dict(STATE)
        st["error"] = st.get("error") or str(e)
        return st


def run_check() -> dict:
    """Manueller Check (Panel-Button): frisch abfragen, ohne Umschalten (P1)."""
    return refresh(force=True)


def _cooldown() -> int:
    """Mindestabstand zwischen zwei Wechseln: policy.cooldownSeconds > Env > 1800."""
    policy = _config().get("policy") or {}
    try:
        return int(policy.get("cooldownSeconds") or os.environ.get("HESTIA_SWITCH_COOLDOWN") or 1800)
    except (TypeError, ValueError):
        return DEFAULT_COOLDOWN


def _event(**fields) -> dict:
    """Ereignis an dieSTATE anhängen (Ringpuffer, älteste zuerst raus)."""
    ev = {"at": time.time(), **fields}
    with LOCK:
        events = STATE.setdefault("events", [])
        events.append(ev)
        del events[:-200]
    return ev


def _notify(target: str, reason: str) -> bool:
    """Empfehlungs-Event nur einmal pro Ziel+Intervall (notify-Modus, P2)."""
    now = time.time()
    with LOCK:
        events = STATE.setdefault("events", [])
        # gleiches Ziel, gleiche Begründung und innerhalb des Intervalls → nichts Neues
        for ev in events:
            if ev.get("type") != "recommendation" or ev.get("target") != target:
                continue
            if now - float(ev.get("at") or 0) < int(STATE.get("interval") or 300):
                return False
    _event(type="recommendation", target=target, reason=reason)
    return True


def _set_sot_active(target: str, reason: str) -> str:
    """'active' in der SOT (JSONC) setzen und atomar zurückschreiben.

    Bewusst per Regex auf dem Rohtext statt per json.dumps: so überleben die
    Kommentare in hestia-accounts.jsonc. Gibt die Commit-SHA zurück ("" wenn
    die API keine meldet).
    """
    raw = github_api.get_file(ACCOUNTS_PATH)
    if not raw:
        raise RuntimeError(f"{ACCOUNTS_PATH} nicht lesbar")
    pat = re.compile(r'^[ \t]*"active"[ \t]*:[ \t]*"[^"]*"[ \t]*,?[ \t]*$', re.M)
    if pat.search(raw):
        # Kommentarzeilen, die an das active-Feld angehängt sind, bleiben stehen.
        new_raw = pat.sub(f'  "active": "{target}",', raw, count=1)
    else:
        # Feld fehlt: direkt nach der öffnenden Klammer einfügen
        i = raw.find("{")
        if i < 0:
            raise RuntimeError(f"{ACCOUNTS_PATH}: keine öffnende Klammer gefunden")
        new_raw = raw[:i + 1] + f'\n  "active": "{target}",' + raw[i + 1:]
    # Kontrolle: muss wieder parsbar sein und target enthalten
    check = hjsonc.parse(new_raw) or {}
    if str(check.get("active") or "") != target:
        raise RuntimeError(f"active={target} nicht in die SOT geschrieben")
    msg = f"hestia: active OpenCode-Go-Account -> {target} ({reason})"
    res = github_api.put_files({ACCOUNTS_PATH: new_raw}, msg)
    commit = ""
    if isinstance(res, dict):
        commit = str(res.get("commit") or res.get("sha") or "")
    elif isinstance(res, list) and res:
        first = res[0]
        if isinstance(first, dict):
            commit = str(first.get("commit") or first.get("sha") or "")
    _log(f"SOT aktualisiert: active={target} ({ACCOUNTS_PATH}, commit {commit or 'n/a'})")
    return commit


def switch_account(target: str, reason: str = "", force: bool = False, by: str = "manual") -> dict:
    """Konto-Wechsel anstoßen: Dispatch → Verifikations-Thread → Bestätigung.

    Bewusst KEIN SOT-Schreiben vor dem Dispatch: die alte Logik meldete
    `switched` und setzte `active`, bevor der CI-Lauf überhaupt gelaufen war —
    bei CI-Fehlern zeigte das Panel dann den falschen aktiven Account und es
    gab keinen Run-Status und keinen Rollback (real passiert am 2026-10).

    Neue Reihenfolge:
      1. Validierungen + Cooldown (force umgeht NUR den Cooldown, nie die
         pending-Sperre — max. 1 gleichzeitiger Wechsel).
      2. dispatch_workflow (Fehler → pending entfernen, SOT bleibt unangetastet).
      3. pending setzen, Verifikations-Thread starten und SOFORT
         {switched: True, accepted: True, pending: {...}} zurückgeben.
      4. _verify_switch bestätigt im Hintergrund: erst bei conclusion
         "success" wird die SOT geschrieben und active gesetzt; der Cooldown
         startet erst mit dem Erfolg (lastSwitch bleibt bei Fehlern unberührt).

    Rückgabe ist immer ein Dict; Fehler kommen als
    {"switched": False, "error": ...} zurück, damit der Panel-Check und die
    loop() nicht werfen müssen.
    """
    target = str(target or "").strip()
    if not target:
        return {"switched": False, "error": "kein Zielkonto"}

    # Max. 1 gleichzeitiger Wechsel: ein aktives pending (dispatch/ci/verify)
    # blockt IMMER — auch bei force. Ein abgeschlossenes pending (done/failed)
    # blockt nicht mehr, damit ein fehlgeschlagener Wechsel sofort wiederholt
    # werden kann (kein künstlicher Cooldown nach Fehlern).
    with LOCK:
        pend = STATE.get("switchPending")
        if pend and pend.get("phase") not in ("done", "failed"):
            return {"switched": False, "error": "Wechsel läuft bereits",
                    "pending": dict(pend), "target": target}

    # Zustand ggf. frisch holen, damit hasKey/ok aus dem aktuellen Lauf stammen
    if not STATE.get("accounts"):
        try:
            refresh(force=True)
        except Exception as e:  # noqa: BLE001
            return {"switched": False, "error": f"Konten nicht lesbar: {e}"}

    acc = next((a for a in STATE.get("accounts") or [] if a.get("id") == target), None)
    if acc is None:
        return {"switched": False, "error": f"unbekanntes Konto: {target}"}
    if not acc.get("hasKey"):
        return {"switched": False, "error": f"kein Key im Env für {target}"}
    if not acc.get("ok"):
        return {"switched": False,
                "error": f"{target} nicht abfragbar: {acc.get('error') or 'unbekannt'}"}

    cooldown = _cooldown()
    last = STATE.get("lastSwitch")
    if last and not force:      # force umgeht NUR den Cooldown
        remaining = cooldown - (time.time() - float(last))
        if remaining > 0:
            _event(type="switch-skipped", target=target, reason="Cooldown aktiv", by=by)
            return {"switched": False, "error": "Cooldown aktiv", "cooldownRemaining": int(remaining)}

    # Vorherigen aktiven Account merken (Fallback für das Panel nach Fail):
    # erst STATE (schnell), sonst die SOT (Config-Cache).
    prev = STATE.get("active")
    if not prev:
        prev = str((_config() or {}).get("active") or "") or None

    # 1) Dispatch — die SOT bleibt bis zur CI-Bestätigung unangetastet.
    with LOCK:
        STATE["switching"] = True
    try:
        disp = github_api.dispatch_workflow(
            SWITCH_WORKFLOW,
            inputs={"account": target, "reason": reason or "hestia"},
        )
    except Exception as e:  # noqa: BLE001
        with LOCK:
            STATE["switching"] = False
        err = f"Dispatch fehlgeschlagen: {e}"
        _event(type="switch-error", target=target, reason=err, by=by)
        _log(f"Wechsel nicht angestoßen: {target} — {err}")
        return {"switched": False, "error": str(e)}
    pending = {
        "target": target,
        "previous": prev,
        "startedAt": time.time(),
        "phase": "dispatch",
        "runId": None,
        "runNumber": None,
        "runUrl": None,
        "error": None,
        "elapsed": None,
        # Zusatzinfos (Panel darf sie anzeigen, das Frontend kann sie ignorieren)
        "reason": reason or "hestia",
        "by": by,
    }
    with LOCK:
        STATE["switching"] = False
        STATE["switchPending"] = pending
    _log(f"Wechsel angestoßen: {target} (via {by}, {SWITCH_WORKFLOW}) — Verifikation läuft")
    # Event für den Panel-Feed: der Wechsel wurde angenommen und ist jetzt
    # pending (die eigentliche Bestätigung folgt als switch-ok/switch-error).
    _event(type="switch", target=target, reason=reason or "hestia", by=by)
    # 2) Verifikation im Hintergrund (Daemon: stirbt mit dem Panel-Prozess).
    threading.Thread(target=_verify_switch, args=(pending,), daemon=True).start()
    return {
        "switched": True, "accepted": True, "pending": dict(pending),
        "target": target, "by": by, "dispatched": disp, "sotWritten": False,
    }


def _notify_error(pending: dict, err: str) -> None:
    """Best-Effort-Benachrichtigung über einen fehlgeschlagenen Wechsel.

    Aktuell nur Log — ein Push-Kanal (z. B. ntfy) kann hier später andocken.
    Bewusst try/except: Fehler hier dürfen niemals den Fehlerpfad der
    Verifikation selbst zum Absturz bringen.
    """
    try:
        _log(f"Wechsel fehlgeschlagen gemeldet: {pending.get('target')} — {err}")
    except Exception:  # noqa: BLE001
        pass


def _finish_failed(pending: dict, err: str) -> None:
    """Wechsel als fehlgeschlagen markieren.

    KEIN SOT-Commit und `active` bleibt beim vorherigen Account; lastSwitch
    (Cooldown) bleibt unangetastet — der nächste MANUELLE Versuch darf sofort
    laufen (siehe switch_account: abgeschlossenes pending blockt nicht mehr).
    Für die Automatik wird dafür der Backoff weitergedreht: switchFailCount
    hochzählen und switchBackoffUntil exponentiell setzen (cap
    SWITCH_BACKOFF_MAX) — Erfolg setzt beide Werte in _verify_switch zurück.
    """
    with LOCK:
        pending["phase"] = "failed"
        pending["error"] = err
        pending["elapsed"] = round(time.time() - float(pending.get("startedAt") or time.time()), 1)
        # --- Backoff für den automatischen Wechsel (manuell nie blockiert) ---
        fails = int(STATE.get("switchFailCount") or 0) + 1
        backoff = min(SWITCH_BACKOFF_BASE * 2 ** (fails - 1), SWITCH_BACKOFF_MAX)
        STATE["switchFailCount"] = fails
        STATE["lastSwitchError"] = err
        STATE["switchBackoffUntil"] = time.time() + backoff
    _log(f"Auto-Wechsel pausiert nach {fails} Fehlversuchen ({backoff // 60} min)")
    _event(type="switch-error", target=pending.get("target") or "", reason=err)
    _log(f"Wechsel NICHT bestätigt: {pending.get('target')} — {err}")
    try:
        _notify_error(pending, err)
    except Exception:  # noqa: BLE001
        pass


def _verify_switch(pending: dict) -> None:
    """Verifikations-Thread: CI-Lauf abwarten, SOT erst NACH Erfolg schreiben.

    phase-Verlauf im pending (Panel liest STATE["switchPending"] live):
      dispatch → ci → verify → done    (Erfolgsfall)
      dispatch → ci          → failed  (Fehlerfall)

    Der Thread darf NIEMALS crashen: jede GitHub-Abfrage ist einzeln in
    try/except und ein Catch-All fängt unbehandelte Fehler.
    """
    target = str(pending.get("target") or "")
    try:
        # --- 1) Dispatched Run finden (bis zu VERIFY_FIND_TIMEOUT warten). ---
        run = None
        deadline = time.time() + VERIFY_FIND_TIMEOUT
        while run is None and time.time() < deadline:
            try:
                run = github_api.find_dispatched_run(
                    SWITCH_WORKFLOW, float(pending.get("startedAt") or 0.0)
                )
            except Exception as e:  # noqa: BLE001
                _log(f"[verify] Run-Suche fehlgeschlagen (weiter warten): {e}")
            if run is None:
                time.sleep(5)
        if run is None:
            _finish_failed(pending, f"kein {SWITCH_WORKFLOW}-Run seit dem Dispatch gefunden "
                                    f"({VERIFY_FIND_TIMEOUT}s) — Dispatch evtl. von GitHub abgelehnt")
            return
        with LOCK:
            pending["runId"] = run.get("id")
            pending["runNumber"] = run.get("run_number")
            pending["runUrl"] = run.get("html_url")
            pending["phase"] = "ci"
        _log(f"[verify] Run erkannt: #{run.get('run_number')} id={run.get('id')} "
             f"({run.get('html_url')})")

        # --- 2) Status pollen (VERIFY_POLL_INTERVAL-Takt, max. VERIFY_MAX_RUNTIME). ---
        status, conclusion = None, None
        hard = time.time() + VERIFY_MAX_RUNTIME
        while time.time() < hard:
            try:
                d = github_api.run_status(pending["runId"])
                status, conclusion = d.get("status"), d.get("conclusion")
            except Exception as e:  # noqa: BLE001
                # GitHub-Hackeleien → weiterpollen statt den Wechsel sofort
                # als failed zu melden; NUR der Timeout entscheidet über Abbruch.
                _log(f"[verify] run_status fehlgeschlagen (Poll wiederholt): {e}")
                status = status or "in_progress"
            with LOCK:
                pending["phase"] = "ci"
            if status == "completed":
                break
            time.sleep(VERIFY_POLL_INTERVAL)

        # --- 3) Fehlerpfad: kein SOT-Commit, active bleibt previous, kein Cooldown. ---
        if status != "completed":
            _finish_failed(pending, f"Timeout beim Warten auf den CI-Run "
                                    f"(>{VERIFY_MAX_RUNTIME // 60} min, Run {pending.get('runUrl')})")
            return
        if conclusion != "success":
            _finish_failed(pending, f"CI fehlgeschlagen: conclusion={conclusion} "
                                    f"(Run {pending.get('runUrl')})")
            return

        # --- 4) Erfolg: SOT-Commit NACH dem CI-Erfolg, dann active setzen. ---
        with LOCK:
            pending["phase"] = "verify"
        try:
            _set_sot_active(target, str(pending.get("reason") or ""))
        except Exception as e:  # noqa: BLE001
            # Der CI-Wechsel ist real durch — ein SOT-Fehler darf das nicht
            # rückrollen: active trotzdem setzen, aber als switch-warning zeigen.
            with LOCK:
                pending["sotError"] = str(e)
            _event(type="switch-warning", target=target, reason=f"SOT nicht geschrieben: {e}")
            _log(f"[verify] SOT-Commit nach CI-Erfolg fehlgeschlagen: {e}")
        with LOCK:
            STATE["active"] = target
            STATE["lastSwitch"] = time.time()      # Cooldown startet erst JETZT (nach Erfolg)
            # Backoff/Circuit Breaker nach Erfolg zurücksetzen.
            STATE["switchFailCount"] = 0
            STATE["switchBackoffUntil"] = None
            STATE["lastSwitchError"] = None
            _CONFIG_CACHE["at"] = 0.0              # nächster _config() liest die neue SOT
            pending["phase"] = "done"
            pending["elapsed"] = round(time.time() - float(pending.get("startedAt") or time.time()), 1)
        _event(type="switch-ok", target=target, reason=str(pending.get("reason") or ""),
               runNumber=pending.get("runNumber"), runUrl=pending.get("runUrl"))
        _log(f"Wechsel bestätigt: {target} (Run #{pending.get('runNumber')}, "
             f"{pending.get('runUrl')})")
        try:
            hermes = _sync_hermes_pool(target, str(pending.get("reason") or ""))
        except Exception as e:  # noqa: BLE001
            _log(f"[verify] Hermes-Sync fehlgeschlagen: {e}")
            hermes = False
        with LOCK:
            pending["hermesSync"] = hermes
    except Exception as e:  # noqa: BLE001
        # Letzte Verteidigungslinie: der Thread darf nie unbeobachtet sterben.
        _log(f"[verify] unerwarteter Fehler: {e}")
        try:
            _finish_failed(pending, f"Verifikation fehlgeschlagen: {e}")
        except Exception:  # noqa: BLE001
            pass
    finally:
        # Abgeschlossenes pending noch ~PENDING_RETENTION im STATE lassen
        # (Panel kann done/failed + error abrufen), dann abräumen — aber nur,
        # wenn nicht längst ein neuer Wechsel das Feld übernommen hat.
        try:
            time.sleep(PENDING_RETENTION)
        except Exception:  # noqa: BLE001
            pass
        with LOCK:
            if STATE.get("switchPending") is pending:
                STATE["switchPending"] = None


def _sync_hermes_pool(account: str, reason: str = "") -> bool:
    """Hermes-Pool nachziehen, wenn die SOT pool.followActive = true hat.

    Bewusst NUR ein Workflow-Dispatch: die SOT bleibt wie sie ist, der
    apply-hermes-Workflow liest sie neu und setzt die Keys in der Reihenfolge
    "aktives Abo zuerst". Ein erneuter apply()-aufruf würde nur einen leeren
    Commit erzeugen. Best-Effort: ein Fehler darf den Konto-Wechsel nie
    zurückrollen.

    Ist pool.onlyActiveWhenExpiring gesetzt UND der Grund des Wechsels ist
    "bald ablaufend", läuft der Dispatch mit single=true — dann schreibt
    apply-hermes.sh NUR den Key des aktiven Abos in den Pool (kein 401 durch
    mitgeschleppte, leere Zusatz-Abonnements).
    """
    try:
        import hermes  # lokaler Import: hermes.py importiert accounts nicht,
                       # aber so bleibt die Modul-Reihenfolge in server.py sicher
        pool = hermes.config().get("pool") or {}
        if not pool.get("followActive"):
            return False
        single = bool(pool.get("onlyActiveWhenExpiring")) and reason.startswith("bald ablaufend")
        github_api.dispatch_workflow(
            hermes.WORKFLOW, inputs={"single": "true" if single else "false"}
        )
        _log(f"Hermes-Pool nachgezogen (aktiv={account}, single={single}, via {hermes.WORKFLOW})")
        return True
    except Exception as e:  # noqa: BLE001
        _log(f"Hermes-Pool-Sync übersprungen: {e}")
        return False


def _apply_policy() -> None:
    """Empfehlung aus dem frischen Lauf umsetzen (mode: auto|notify|off)."""
    rec = STATE.get("recommendation") or {}
    mode = STATE.get("mode") or "off"
    if not rec.get("switchRecommended") or not rec.get("target"):
        return
    target, reason = rec["target"], rec.get("reason") or ""
    if mode == "auto":
        # Backoff/Circuit Breaker: nach aufeinanderfolgenden CI-Fehlern die
        # Automatik pausieren (exponentiell, cap SWITCH_BACKOFF_MAX). NUR die
        # Automatik — manuelle/Panel-Wechsel rufen switch_account direkt auf
        # und sind davon nicht betroffen.
        global _backoff_logged_minute
        until = STATE.get("switchBackoffUntil")
        if until:
            remaining = float(until) - time.time()
            if remaining > 0:
                mins = max(1, int(remaining // 60))
                if mins != _backoff_logged_minute:   # Drossel: nur pro neuer Minute loggen
                    _backoff_logged_minute = mins
                    _log(f"automatischer Wechsel pausiert ({STATE.get('switchFailCount')} "
                         f"Fehlversuche, noch {mins} min)")
                return
        # Cooldown in switch_account verhindert Ping-Pong zwischen zwei Konten.
        res = switch_account(target, reason, force=False, by="auto")
        if not res.get("switched"):
            _log(f"automatischer Wechsel nicht ausgeführt: {res.get('error')}")
    elif mode == "notify":
        if _notify(target, reason):
            _log(f"Empfehlung: Wechsel zu {target} ({reason}) — Modus notify, kein Auto-Wechsel")
    # mode == "off": bewusst nichts tun.


def loop():
    while True:
        try:
            interval = int(refresh(force=True).get("interval") or 900)
        except Exception as e:  # noqa: BLE001
            _log(f"Konten-Abfrage fehlgeschlagen: {e}")
            interval = 900
        # Policy erst NACH dem frischen Refresh — die Empfehlung muss aktuell sein.
        try:
            _apply_policy()
        except Exception as e:  # noqa: BLE001
            _log(f"Policy-Ausführung fehlgeschlagen: {e}")
        _log(f"nächste Prüfung in {interval}s")
        time.sleep(max(30, interval))


def start():
    """Hintergrund-Thread: fragt ab und setzt die Policy um (P2)."""
    threading.Thread(target=loop, daemon=True).start()
