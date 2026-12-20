#!/usr/bin/env python3
"""hermes.py — Hermes-Agent (Nous Research) aus Hestia steuern.

Quelle der Wahrheit ist .opencode/hestia-hermes.jsonc (SOT, wie die
Accounts-Datei via GitHub Contents API gelesen). apply() validiert die Modelle
gegen den Live-Katalog, committet die SOT und dispatcht apply-hermes.yml —
der Workflow spielt sie per SSH in den Container "hermes" ein
(hestia/ci/apply-hermes.sh). Das Panel selbst fasst weder Container noch Keys
an; der Key-Pool bleibt Aufgabe des Runner-Skripts (OpenBao).
"""
import copy
import json
import os
import re
import time
import urllib.error
import urllib.request

import github_api
import hjsonc

CONFIG_PATH = os.environ.get("HESTIA_HERMES_PATH", ".opencode/hestia-hermes.jsonc")
HEALTH_URL = os.environ.get("HERMES_HEALTH_URL", "http://hermes:9119/api/health")
WORKFLOW = os.environ.get("HESTIA_HERMES_WORKFLOW", "apply-hermes.yml")
CONFIG_TTL = 60      # Sekunden Cache für die SOT (Panel pollt jede Minute)
HTTP_TIMEOUT = 5
# Erlaubte Provider (Komma-getrennt) — identisch zum Tier-System.
ALLOWED_PROVIDERS = [p.strip() for p in
                     os.environ.get("HESTIA_PROVIDERS", "opencode-go,opencode").split(",") if p.strip()]

# Erlaubte Werte für agent.reasoning_effort (Hermes-Varianten).
REASONING_EFFORTS = ("", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
# Eingebaute Toolset-Namen für platform_toolsets. Explizit freigegebene
# MCP-Toolsets stehen zusätzlich hier; generische MCP-Proxy-Namen bleiben
# weiterhin unbekannt und werden abgelehnt.
BUILTIN_TOOLSETS = frozenset({
    "web", "browser", "browser-use", "terminal", "file", "code_execution",
    "vision", "video", "image_gen", "video_gen", "x_search", "tts", "stt",
    "skills", "todo", "kanban", "memory", "context_engine", "session_search",
    "clarify", "connections", "delegation", "cronjob",
    # Home-Assistant-MCP für die spätere Sprachintegration (siehe SOT-Kommentar)
    # sowie die freigegebenen Work-MCPs (alle sechs MCP-Server für den
    # api_server: HA-Assist UND Open WebUI, inkl. Spotify).
    "mcp-homeassistant", "mcp-notion", "mcp-ocis-private",
    "mcp-ocis-muellerconnect", "mcp-super-productivity", "mcp-spotify",
    "mcp-google-calendar", "mcp-yazio", "mcp-picnic",
    "mcp-music-assistant",
    # obsidian-rag (Embedding-Suche ueber den Obsidian-Space, nur default-Profil)
    "mcp-obsidian-rag",
    # bons + opengym: in der SOT (.opencode/hestia-hermes.jsonc) und
    # hestia/ci/validate.py (HERMES_TOOLSETS) freigegebene MCP-Toolsets,
    # auch von hermes/profiles/health/config.yaml genutzt — ohne diese
    # Einträge schlägt der Live-Model-Watch-Apply fehl.
    "mcp-bons", "mcp-opengym",
})
# Alias-Regel für platforms.<plattform>.extra.model_routes.
MODEL_ROUTE_ALIAS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

_CACHE = {"at": 0.0, "cfg": None, "error": None}


def _log(msg):
    print(f"[hestia-hermes] {time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def _default_config() -> dict:
    return {
        "enabled": True,
        "primary": {"provider": "", "model": ""},
        "fallback": [],
        "pool": {"followActive": False, "onlyActiveWhenExpiring": False},
        # API-Server von Hermes (ENV-Variablen in /opt/data/.env). API_SERVER_KEY
        # ist ein Secret und wird bewusst NICHT hier gepflegt.
        "api_server": {"enabled": True, "port": 8642, "host": "0.0.0.0"},
        # Bildrouten (Hermes auxiliary.vision): gilt global für ALLE Profile —
        # apply-hermes.sh mergt die Sektion in jede config.yaml.
        "auxiliary": {"vision": {"provider": "", "model": ""}},
        "restart": True,
        # Weitere Hermes-Profile des Multiplexers (je eigene config.yaml/.env
        # unter /opt/data/profiles/<name>/). Leeres Dict = nur das Default-Profil.
        "profiles": {},
        # Erweiterte Sektionen (Hermes Voice) — optional. Fehlen sie in der SOT,
        # bleibt der jeweilige Block in der config.yaml unangetastet.
        "agent": {},
        "providers": {},
        "platform_toolsets": {},
        "platforms": {},
        "skills": {},
    }


def config(force: bool = False) -> dict:
    """SOT (JSONC) lesen; 60 s Cache. Fehler → Default + _error."""
    now = time.time()
    if not force and _CACHE["cfg"] is not None and now - _CACHE["at"] < CONFIG_TTL:
        return _CACHE["cfg"]
    cfg, err = {}, None
    try:
        raw = github_api.get_file(CONFIG_PATH)
        if raw:
            cfg = hjsonc.parse(raw) or {}
        else:
            err = f"{CONFIG_PATH} nicht lesbar (fehlt oder leer)"
    except Exception as e:  # noqa: BLE001
        err = str(e)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg["_error"] = err
    _CACHE.update(at=now, cfg=cfg, error=err)
    return cfg


def _public(cfg: dict) -> dict:
    """SOT ohne interne Felder (für Panel + apply-Vergleich)."""
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "primary": cfg.get("primary") or {},
        "fallback": cfg.get("fallback") or [],
        "pool": {"followActive": bool((cfg.get("pool") or {}).get("followActive")),
                 "onlyActiveWhenExpiring": bool(
                     (cfg.get("pool") or {}).get("onlyActiveWhenExpiring"))},
        "api_server": _api_server_public(cfg.get("api_server")),
        "auxiliary": {"vision": _vision_public(cfg)},
        "restart": bool(cfg.get("restart", True)),
        "profiles": _profiles_public(cfg.get("profiles") or {}, cfg),
        # Erweiterte Sektionen (Hermes Voice): normalisierte Tiefkopien, damit
        # Änderungserkennung und Panel sie sehen (und ein Apply sie nicht löscht).
        "agent": _agent_public(cfg.get("agent")),
        "providers": _providers_public(cfg.get("providers")),
        "platform_toolsets": _platform_toolsets_public(cfg.get("platform_toolsets")),
        "platforms": _platforms_public(cfg.get("platforms")),
        "skills": _skills_public(cfg.get("skills")),
    }


def _api_server_public(section) -> dict:
    """api_server normalisieren; fehlende/ungueltige Felder → Default.

    Aeltere SOT-Dateien ohne "api_server" bleiben so abwaertskompatibel.
    """
    d = _default_config()["api_server"]
    src = section if isinstance(section, dict) else {}
    port = src.get("port", d["port"])
    try:
        port = int(port)
    except (TypeError, ValueError):
        port = d["port"]
    if not 1 <= port <= 65535:
        port = d["port"]
    host = str(src.get("host", d["host"]) or "").strip()
    return {"enabled": bool(src.get("enabled", d["enabled"])),
            "port": port,
            "host": host or d["host"]}


def _vision_public(cfg: dict) -> dict:
    """auxiliary.vision normalisieren (Panel + Apply-Vergleich).

    Form ist immer {"provider": str, "model": str}; fehlt die Sektion, sind
    beide leer ("kein Vision-Modell"). Aeltere SOT-Dateien ohne "auxiliary"
    bleiben so abwaertskompatibel.
    """
    aux = cfg.get("auxiliary") if isinstance(cfg, dict) else None
    vis = aux.get("vision") if isinstance(aux, dict) else None
    src = vis if isinstance(vis, dict) else {}
    return {"provider": str(src.get("provider") or "").strip(),
            "model": str(src.get("model") or "").strip()}


def _validate_vision(section) -> dict:
    """auxiliary.vision aus dem Panel validieren (kein Apply bei Unsinn).

    None oder beides leer = "kein Vision-Modell" (leere Normform). Sonst:
    Provider-Allowlist + Katalog (via _validate) UND das Modell muss im
    Live-Katalog als vision-fähig geführt sein (modalities.input mit Bild-MIME).
    """
    if section is None:
        return {"provider": "", "model": ""}
    if not isinstance(section, dict):
        raise ApplyError("auxiliary.vision: muss ein Objekt sein (provider/model)")
    provider = str(section.get("provider") or "").strip()
    model = str(section.get("model") or "").strip()
    if not provider and not model:
        return {"provider": "", "model": ""}
    if not provider or not model:
        raise ApplyError("auxiliary.vision: provider und model sind Pflicht")
    normalized = _validate({"provider": provider, "model": model}, "auxiliary.vision")
    import catalog
    if not catalog.supports_vision(provider, model):
        raise ApplyError(
            f"auxiliary.vision: {provider}/{model} ist nicht vision-fähig "
            f"(keine Bild-Eingabe im Katalog)")
    return {"provider": normalized["provider"], "model": normalized["model"]}


def _validate_api_server(section) -> dict:
    """api_server aus dem Panel validieren (kein Apply bei Unsinn)."""
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise ApplyError("api_server: muss ein Objekt sein "
                         "(enabled/port/host)")
    out = {}
    if "enabled" in section:
        if not isinstance(section["enabled"], bool):
            raise ApplyError("api_server.enabled: muss true oder false sein")
        out["enabled"] = section["enabled"]
    if "port" in section:
        port = section["port"]
        if isinstance(port, bool) or not isinstance(port, (int, str)):
            raise ApplyError("api_server.port: muss eine Zahl 1-65535 sein")
        try:
            port = int(str(port).strip())
        except ValueError:
            raise ApplyError("api_server.port: muss eine Zahl 1-65535 sein") from None
        if not 1 <= port <= 65535:
            raise ApplyError(f"api_server.port: {port} liegt ausserhalb 1-65535")
        out["port"] = port
    if "host" in section:
        host = section["host"]
        if not isinstance(host, str) or not host.strip():
            raise ApplyError("api_server.host: muss ein nicht-leerer String sein")
        out["host"] = host.strip()
    return out


def _deep_merge(base: dict, incoming: dict) -> dict:
    """Rekursives Merge: Dicts verschmelzen, Listen/Skalare ersetzen.

    `incoming` gewinnt; nicht genannte Keys aus `base` bleiben erhalten — so
    überlebt z. B. platforms.ntfy einen Apply, der nur api_server schickt.
    """
    out = copy.deepcopy(base)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _is_number(value) -> bool:
    """int/float, aber nie bool (isinstance(True, int) wäre sonst True)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _agent_public(section) -> dict:
    """agent für Panel/Vergleich: Tiefkopie; unplausible Werte fliegen raus."""
    if not isinstance(section, dict):
        return {}
    out = copy.deepcopy(section)
    if "reasoning_effort" in out:
        effort = str(out["reasoning_effort"] or "").strip().lower()
        out["reasoning_effort"] = effort if effort in REASONING_EFFORTS else ""
    for key, minimum in (("api_max_retries", 1), ("auto_recovery_cycles", 0)):
        if key in out:
            v = out[key]
            if isinstance(v, bool) or not isinstance(v, int) or v < minimum:
                del out[key]
    return out


def _providers_public(section) -> dict:
    """providers für Panel/Vergleich: Tiefkopie; unplausible Timeouts raus."""
    if not isinstance(section, dict):
        return {}
    out = copy.deepcopy(section)
    go = out.get("opencode-go")
    if isinstance(go, dict):
        for key in ("request_timeout_seconds", "stale_timeout_seconds"):
            if key in go and not (_is_number(go[key]) and go[key] > 0):
                del go[key]
    return out


def _platform_toolsets_public(section) -> dict:
    """platform_toolsets für Panel/Vergleich: nur Plattformen mit String-Listen."""
    if not isinstance(section, dict):
        return {}
    out = {}
    for name, toolsets in section.items():
        if isinstance(toolsets, list):
            out[str(name)] = [t for t in toolsets if isinstance(t, str)]
    return out


def _platforms_public(section) -> dict:
    """platforms für Panel/Vergleich: reine Tiefkopie (inkl. ntfy)."""
    if not isinstance(section, dict):
        return {}
    return copy.deepcopy(section)


def _skills_public(section) -> dict:
    """skills für Panel/Vergleich: Tiefkopie; unplausible disabled-Listen raus."""
    if not isinstance(section, dict):
        return {}
    out = copy.deepcopy(section)
    if "disabled" in out and not (
            isinstance(out["disabled"], list)
            and all(isinstance(s, str) and s.strip() for s in out["disabled"])):
        del out["disabled"]
    return out


def _validate_agent(section) -> dict:
    """agent-Sektion validieren; unbekannte Keys bleiben erhalten."""
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise ApplyError("agent: muss ein Objekt sein")
    out = copy.deepcopy(section)
    if "reasoning_effort" in out:
        effort = str(out["reasoning_effort"] or "").strip().lower()
        if effort not in REASONING_EFFORTS:
            raise ApplyError(
                f"agent.reasoning_effort: '{out['reasoning_effort']}' unbekannt "
                f"(erlaubt: {'|'.join(REASONING_EFFORTS)})")
        out["reasoning_effort"] = effort
    if "api_max_retries" in out:
        v = out["api_max_retries"]
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            raise ApplyError("agent.api_max_retries: muss eine ganze Zahl >= 1 sein")
    if "auto_recovery_cycles" in out:
        v = out["auto_recovery_cycles"]
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ApplyError("agent.auto_recovery_cycles: muss eine ganze Zahl >= 0 sein")
    if "max_turns" in out:
        v = out["max_turns"]
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 1):
            raise ApplyError(
                "agent.max_turns: muss eine ganze Zahl >= 1 oder null sein")
    return out


def _validate_profile_agent(agent, label: str) -> dict:
    """profiles.<name>.agent validieren: nur harmlose Skalare (Zahlen, Bools,
    Strings). Kein freies Durchwinkern von beliebigem JSON — Dicts/Listen
    fliegen raus. Nicht vorhanden oder kein Objekt → {} (nichts schreiben)."""
    if not isinstance(agent, dict):
        return {}
    out = {}
    for key, value in agent.items():
        if not isinstance(value, (bool, int, float, str)):
            raise ApplyError(
                f"{label}.{key}: nur Zahlen, Bools oder Strings erlaubt")
        out[str(key)] = copy.deepcopy(value)
    return out


def _validate_providers(section) -> dict:
    """providers-Sektion validieren; fremde Provider/Keys bleiben erhalten."""
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise ApplyError("providers: muss ein Objekt sein")
    out = copy.deepcopy(section)
    go = out.get("opencode-go")
    if isinstance(go, dict):
        for key in ("request_timeout_seconds", "stale_timeout_seconds"):
            if key in go and not (_is_number(go[key]) and go[key] > 0):
                raise ApplyError(f"providers.opencode-go.{key}: muss eine Zahl > 0 sein")
    return out


def _validate_platform_toolsets(section) -> dict:
    """platform_toolsets validieren: Plattform → Liste gebauter Toolset-Namen."""
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise ApplyError("platform_toolsets: muss ein Objekt sein")
    out = copy.deepcopy(section)
    for name, toolsets in out.items():
        label = f"platform_toolsets.{name}"
        if (not isinstance(toolsets, list)
                or not all(isinstance(t, str) and t.strip() for t in toolsets)):
            raise ApplyError(f"{label}: muss eine Liste nicht-leerer Strings sein")
        unknown = sorted({t.strip() for t in toolsets if t.strip() not in BUILTIN_TOOLSETS})
        if unknown:
            raise ApplyError(
                f"{label}: unbekannte Toolsets {', '.join(unknown)} "
                f"(erlaubt: {', '.join(sorted(BUILTIN_TOOLSETS))})")
        if str(name) == "api_server" and not toolsets:
            raise ApplyError(f"{label}: darf für api_server nicht leer sein")
        out[name] = [t.strip() for t in toolsets]
    return out


def _validate_model_routes(routes, label: str) -> dict:
    """model_routes normalisieren: {"alias": {"provider": <p>, "model": <m>}}.

    Drei Eingabeformen werden akzeptiert:
    - String "provider/model"
    - Dict {"model": "provider/model", "reason": …} (bisherige Form)
    - Dict {"provider": …, "model": …, "reason": …} (native Form)

    Ausgabe immer in nativer Form {"provider": <p>, "model": <m>} — OHNE
    `reason` (die Begründung lebt in der Watchdog-Policy, nicht in der
    Hermes-Config). Beide Teile laufen über _validate()
    (Provider-Allowlist + Katalog).
    """
    if not isinstance(routes, dict):
        raise ApplyError(f"{label}: muss ein Objekt sein")
    out = {}
    for alias, route in routes.items():
        rlabel = f"{label}.{alias}"
        if not MODEL_ROUTE_ALIAS.match(str(alias)):
            raise ApplyError(
                f"{rlabel}: Alias '{alias}' passt nicht auf "
                f"^[A-Za-z0-9][A-Za-z0-9._-]*$")
        if isinstance(route, str):
            # String-Form "provider/model".
            provider, _, model_id = route.partition("/")
            if not provider.strip() or not model_id.strip():
                raise ApplyError(f"{rlabel}: Modell muss 'provider/model' sein")
        elif isinstance(route, dict):
            # reason darf optional mitgegeben werden und wird verworfen.
            if route.get("reason") is not None and not isinstance(route["reason"], str):
                raise ApplyError(f"{rlabel}.reason: muss ein String sein")
            provider, model_id = route.get("provider"), route.get("model")
            if provider is None:
                # Bisherige Dict-Form {"model": "provider/model", …}.
                if not isinstance(model_id, str) or model_id.count("/") < 1:
                    raise ApplyError(f"{rlabel}: Modell muss 'provider/model' sein")
                provider, _, model_id = model_id.partition("/")
            elif (not isinstance(provider, str) or not isinstance(model_id, str)  # noqa: E501
                    or not provider.strip() or not model_id.strip()):
                # Native Form {"provider": …, "model": …}.
                raise ApplyError(
                    f"{rlabel}: native Form braucht nicht-leere Strings "
                    f"'provider' und 'model'")
        else:
            raise ApplyError(f"{rlabel}: Modell muss 'provider/model' sein")
        normalized = _validate({"provider": provider, "model": model_id}, rlabel)
        out[str(alias)] = {"provider": normalized["provider"],
                           "model": normalized["model"]}
    return out


def _validate_platforms(section) -> dict:
    """platforms validieren; alle nicht genannten Keys (z. B. ntfy) bleiben."""
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise ApplyError("platforms: muss ein Objekt sein")
    out = copy.deepcopy(section)
    for name, plat in out.items():
        label = f"platforms.{name}"
        if not isinstance(plat, dict):
            raise ApplyError(f"{label}: muss ein Objekt sein")
        extra = plat.get("extra")
        if extra is None:
            continue
        if not isinstance(extra, dict):
            raise ApplyError(f"{label}.extra: muss ein Objekt sein")
        if "model_routes" in extra:
            extra["model_routes"] = _validate_model_routes(
                extra["model_routes"], f"{label}.extra.model_routes")
    return out


def _validate_skills(section) -> dict:
    """skills-Sektion validieren: nur `disabled` — Liste nicht-leerer Strings.

    Unbekannte Keys und Duplikate werden abgelehnt (validate.py prueft
    dasselbe); apply-hermes.sh kann die Liste so 1:1 in die config.yaml
    übernehmen (Replace, nie Concat).
    """
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise ApplyError("skills: muss ein Objekt sein (disabled)")
    unknown = sorted(str(k) for k in section if k != "disabled")
    if unknown:
        raise ApplyError(
            f"skills: unbekannte Keys {', '.join(unknown)} (erlaubt: disabled)")
    out = copy.deepcopy(section)
    if "disabled" in out:
        disabled = out["disabled"]
        if (not isinstance(disabled, list)
                or not all(isinstance(s, str) and s.strip() for s in disabled)):
            raise ApplyError(
                "skills.disabled: muss eine Liste nicht-leerer Strings sein")
        names = [s.strip() for s in disabled]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ApplyError(f"skills.disabled: Duplikate {', '.join(dupes)}")
        out["disabled"] = names
    return out


def _profiles_public(profiles: dict, cfg: dict) -> dict:
    """profiles für das Panel normalisieren und fehlende Felder aus dem
    Top-Level erben (das Apply-Skript macht beim Schreiben dasselbe)."""
    base_primary = cfg.get("primary") or {}
    base_fb = cfg.get("fallback") or []
    base_pool = cfg.get("pool") or {}
    out = {}
    for name, prof in (profiles or {}).items():
        if not isinstance(prof, dict):
            continue
        prof_primary = prof.get("primary") if isinstance(prof.get("primary"), dict) else {}
        prof_pool = prof.get("pool") if isinstance(prof.get("pool"), dict) else {}
        fb = prof.get("fallback") if "fallback" in prof else base_fb
        out[str(name)] = {
            "enabled": bool(prof.get("enabled", True)),
            "primary": {"provider": str(prof_primary.get("provider")
                                       or base_primary.get("provider") or ""),
                        "model": str(prof_primary.get("model")
                                     or base_primary.get("model") or "")},
            "fallback": fb if isinstance(fb, list) else [],
            "pool": {
                "followActive": bool(prof_pool["followActive"])
                if "followActive" in prof_pool else bool(base_pool.get("followActive")),
                "onlyActiveWhenExpiring": bool(prof_pool["onlyActiveWhenExpiring"])
                if "onlyActiveWhenExpiring" in prof_pool
                else bool(base_pool.get("onlyActiveWhenExpiring")),
            },
        }
        # agent durchreichen (z. B. profiles.kleve.agent.max_turns): fehlt er
        # hier, unterscheidet sich _public() dauerhaft von _public(new_cfg)
        # und jeder Apply meldet fälschlich "changed" — bzw. apply() würde
        # den Key still löschen (Datenverlust).
        prof_agent = prof.get("agent")
        if isinstance(prof_agent, dict):
            out[str(name)]["agent"] = copy.deepcopy(prof_agent)
    return out


def health() -> dict:
    """Hermes-Health abfragen. Der Default-urllib-UA wird von Hermes teils
    abgewiesen → eigener User-Agent (wie accounts.py)."""
    req = urllib.request.Request(
        HEALTH_URL,
        headers={"Accept": "application/json",
                 "User-Agent": "Hestia/1.0 (hermes-control)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return {"reachable": False, "error": f"HTTP {e.code}"}
    except Exception as e:  # noqa: BLE001
        return {"reachable": False, "error": str(e)}
    return {"reachable": True, "ok": bool(payload.get("ok")),
            "version": payload.get("version"), "error": None}


def state() -> dict:
    """Panel-Abfrage: SOT + Health + Ziel-Workflow."""
    cfg = _public(config())
    h = health()
    return {
        "enabled": cfg["enabled"],
        "reachable": h.get("reachable", False),
        "health": h,
        "config": cfg,
        "configError": _CACHE.get("error"),
        "workflow": WORKFLOW,
        "path": CONFIG_PATH,
        "providers": ALLOWED_PROVIDERS,
    }


class ApplyError(Exception):
    pass


def _validate(entry: dict, label: str) -> dict:
    """Modell-Eintrag (provider/model) gegen Katalog + Provider-Allowlist prüfen."""
    provider = str((entry or {}).get("provider") or "").strip()
    model = str((entry or {}).get("model") or "").strip()
    if not provider or not model:
        raise ApplyError(f"{label}: provider und model sind Pflicht")
    ref = f"{provider}/{model}"
    if provider not in ALLOWED_PROVIDERS:
        raise ApplyError(
            f"{label}: Provider '{provider}' nicht erlaubt (erlaubt: {', '.join(ALLOWED_PROVIDERS)})"
        )
    import catalog
    ok, res = catalog.usable(ref)
    if not ok:
        raise ApplyError(f"{label}: {res}")
    return {"provider": provider, "model": model}


def apply(payload: dict) -> dict:
    """SOT aus dem Panel schreiben und den Apply-Workflow dispatchen.

    Unveränderter Inhalt → kein Commit (nur Dispatch, damit ein Klick nach
    einem zwischenzeitlichen Fehlschlag erneut wirkt).
    """
    primary_in = payload.get("primary") or {}
    primary = _validate(primary_in, "primary")

    fb_out = []
    for i, f in enumerate(payload.get("fallback") or [], start=1):
        if not isinstance(f, dict) or (not f.get("model") and not f.get("provider")):
            continue                      # "—" = kein Fallback → überspringen
        fb_out.append(_validate(f, f"fallback[{i}]"))

    # Weitere Profile: das Panel ist schreibgeschützt, also nur validieren und
    # durchreichen. Fehlen sie im Payload, werden die der aktuellen SOT
    # übernommen — sonst würde ein apply() die Profile löschen.
    current = config(force=True)
    profiles_in = payload.get("profiles")
    if not isinstance(profiles_in, dict):
        profiles_in = current.get("profiles") or {}
    profiles_out = {}
    for name, prof in profiles_in.items():
        if not isinstance(prof, dict):
            continue
        label = f"profiles.{name}"
        # profiles.<name>.agent durchreichen (das Panel schickt es (noch) nicht
        # mit): Fehlt der Key im Payload, wird er aus der aktuellen SOT
        # übernommen — sonst würde ein apply() ihn still löschen (Datenverlust).
        # Gleiches Muster wie bei profiles_in oben: Fehlen sie im Payload,
        # gelten die der aktuellen SOT.
        if "agent" in prof:
            # Im Payload: Unsinn laut ablehnen (kein stilles Durchwinken).
            if not isinstance(prof["agent"], dict):
                raise ApplyError(f"{label}.agent: muss ein Objekt sein")
            p_agent = _validate_profile_agent(prof["agent"], f"{label}.agent")
        else:
            # Aus der aktuellen SOT übernommen: fehlt sie dort oder ist kein
            # Objekt, wird nichts geschrieben (kein Fehler — ältere SOTs
            # haben den Key schlicht nicht).
            cur_prof = (current.get("profiles") or {}).get(name)
            p_agent = _validate_profile_agent(
                cur_prof.get("agent") if isinstance(cur_prof, dict) else None,
                f"{label}.agent")
        if prof.get("enabled") is False:
            disabled_out = {"enabled": False}
            if p_agent:
                disabled_out["agent"] = p_agent
            profiles_out[str(name)] = disabled_out
            continue
        p_out = {"enabled": True}
        p_in = prof.get("primary") if isinstance(prof.get("primary"), dict) else {}
        if p_in:
            p_out["primary"] = _validate(p_in, f"{label}.primary")
        # KEIN else: fehlt "primary", wird nichts geschrieben — das Profil erbt dann
        # beim Apply vom Top-Level (apply-hermes.sh: "jedes erbt vom Top-Level, was
        # es nicht selbst setzt"). Wuerde hier der geerbte Wert eingetragen, laese
        # der naechste Apply ihn als EIGENEN Wert und das Profil folgte dem
        # Top-Level nicht mehr. Genau so ist "kleve" auf glm-5.3-flash eingefroren.
        p_fb = prof.get("fallback")
        if p_fb is not None:
            items = []
            for i, f in enumerate(p_fb, start=1):
                if not isinstance(f, dict) or (not f.get("model") and not f.get("provider")):
                    continue
                items.append(_validate(f, f"{label}.fallback[{i}]"))
            p_out["fallback"] = items
        # sonst: nichts schreiben → Fallbacks werden geerbt
        if isinstance(prof.get("pool"), dict):
            p_out["pool"] = {
                "followActive": bool(prof["pool"].get("followActive")),
                "onlyActiveWhenExpiring": bool(prof["pool"].get("onlyActiveWhenExpiring")),
            }
        if p_agent:
            p_out["agent"] = p_agent
        profiles_out[str(name)] = p_out

    pool_in = payload.get("pool") or {}
    current_pool = (current.get("pool") or {})

    # Erweiterte Sektionen (Hermes Voice): Das Panel schickt sie (noch) nicht
    # mit. Fehlen sie im Payload, werden sie aus der aktuellen SOT übernommen —
    # sonst würde ein apply() sie löschen. Ist eine Sektion im Payload, wird sie
    # validiert und per Deep-Merge über die aktuelle SOT gelegt (das Payload
    # gewinnt; nicht genannte Keys — z. B. platforms.ntfy — bleiben erhalten).
    advanced = {}
    for key, validator in (("agent", _validate_agent),
                           ("providers", _validate_providers),
                           ("platform_toolsets", _validate_platform_toolsets),
                           ("platforms", _validate_platforms),
                           ("skills", _validate_skills)):
        current_section = current.get(key)
        advanced[key] = _deep_merge(
            copy.deepcopy(current_section) if isinstance(current_section, dict) else {},
            validator(payload.get(key)),
        )

    # api_server bevorzugt aus dem Payload, sonst aus der aktuellen SOT
    # (das Panel schickt es evtl. noch nicht mit) — sonst wuerde ein apply()
    # den API-Server-Block loeschen bzw. auf den Default zuruecksetzen.
    api_in = _validate_api_server(payload.get("api_server"))
    api_server = _api_server_public({**_api_server_public(current.get("api_server")), **api_in})

    # auxiliary.vision: aus dem Payload, sonst aus der aktuellen SOT (das Panel
    # schickt es evtl. noch nicht mit) — sonst wuerde ein apply() den Block
    # loeschen. "— keiner —" (beides leer) entfernt ihn bewusst aus der SOT.
    aux_in = payload.get("auxiliary")
    if isinstance(aux_in, dict) and "vision" in aux_in:
        vision = _validate_vision(aux_in["vision"])
    else:
        vision = _vision_public(current)
    auxiliary = {}
    if vision["provider"] or vision["model"]:
        auxiliary["vision"] = vision

    new_cfg = {
        "enabled": bool(payload.get("enabled", True)),
        "primary": primary,
        "fallback": fb_out,
        # onlyActiveWhenExpiring aus der aktuellen SOT übernehmen (das Panel
        # schickt es noch nicht mit) — sonst würde ein apply() den Schalter löschen.
        "pool": {"followActive": bool(pool_in.get("followActive")),
                 "onlyActiveWhenExpiring": bool(pool_in.get(
                     "onlyActiveWhenExpiring",
                     (current_pool or {}).get("onlyActiveWhenExpiring")))},
        "api_server": api_server,
        "auxiliary": auxiliary,
        "restart": bool(payload.get("restart", True)),
        "profiles": profiles_out,
        "agent": advanced["agent"],
        "providers": advanced["providers"],
        "platform_toolsets": advanced["platform_toolsets"],
        "platforms": advanced["platforms"],
        "skills": advanced["skills"],
    }
    new_text = json.dumps(new_cfg, indent=2, ensure_ascii=False) + "\n"

    # Like-for-like vergleichen: _public() materialisiert die Profile fuer das
    # Panel (fehlende Felder erben vom Top-Level). new_cfg materialisiert nicht,
    # damit die Vererbung in der SOT erhalten bleibt. Ein direkter Vergleich
    # beider Formen waere deshalb IMMER ungleich und wuerde bei jedem Apply einen
    # Commit erzeugen.
    changed = _public(config()) != _public(new_cfg)
    commit = None
    if changed:
        desc = ", ".join(f"{f['provider']}/{f['model']}" for f in fb_out) or "—"
        prof_desc = ", ".join(
            f"{n}=" + (f"{p['primary']['provider']}/{p['primary']['model']}"
                       if p.get("primary") else "erbt")
            for n, p in profiles_out.items()
        ) or "—"
        commit = github_api.put_files({CONFIG_PATH: new_text}, (
            "hestia: Hermes-Update\n\n"
            f"primary={primary['provider']}/{primary['model']}\n"
            f"fallback={desc}\n"
            f"pool.followActive={new_cfg['pool']['followActive']}\n"
            f"api_server={new_cfg['api_server']['enabled']}@"
            f"{new_cfg['api_server']['host']}:{new_cfg['api_server']['port']}\n"
            f"profiles={prof_desc}"
        ))
        _log(f"Hermes-SOT aktualisiert: {primary['provider']}/{primary['model']} | "
             f"fallback={desc} | profiles={prof_desc}")

    try:
        dispatched = github_api.dispatch_workflow(WORKFLOW, inputs={
            # single=true → apply-hermes.sh schreibt NUR den Key des aktiven
            # Abos in den Pool (die _2/_3-Zeilen verschwinden).
            "single": "true" if (new_cfg["pool"].get("onlyActiveWhenExpiring")) else "false",
        })
    except Exception as e:  # noqa: BLE001
        _log(f"Hermes-Dispatch fehlgeschlagen: {e}")
        dispatched = {"dispatched": False, "error": str(e)}

    config(force=True)  # SOT ist jetzt im Repo — Cache für das Panel auffrischen
    return {"applied": True, "unchanged": not changed,
            "commit": commit, "dispatched": dispatched, "config": new_cfg}
