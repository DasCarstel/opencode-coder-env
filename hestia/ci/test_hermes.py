#!/usr/bin/env python3
"""Regressionstests für hestia/backend/hermes.py — komplett ohne Netz.

Hintergrund (20.10.2026, Hermes Voice Phase 1): Die SOT kennt fünf erweiterte
Sektionen (`agent`, `providers`, `platform_toolsets`, `platforms`, `skills`),
die das Panel nicht schickt. Ein apply() hat sie stillschweigend gelöscht, weil
`_default_config()`, `_public()` und der new_cfg-Literal nur die sieben
klassischen Keys kannten. Diese Tests halten fest:

  1. Ein Panel-artiger Apply OHNE die erweiterten Sektionen erhält sie in der SOT
     (inkl. profiles, platforms.ntfy und unbekannten agent-Keys).
  2. Ein zweiter identischer Apply erzeugt keinen Commit (keine Diff-Schleife).
  3. Ungültige agent-Werte (api_max_retries, auto_recovery_cycles, reasoning_effort)
     werden abgelehnt.
  4. Ungültige Provider-Timeouts werden abgelehnt.
  5. Unbekannte Toolset-Namen und leere api_server-Listen werden abgelehnt.
  6. model_routes: String-, alte Dict- und native Form → native Form
     {"provider", "model"} ohne reason; Unsinn wird abgelehnt.
  7. `_public()` enthält alle fünf Sektionen (Panel + Änderungserkennung).
  8. Ein teilweiser agent-Payload ergänzt statt zu ersetzen (Deep-Merge).
  9. `skills.disabled` überlebt Apply und Serialisierung; ungültige
     skills-Sektionen werden abgelehnt; Listen werden im Merge ersetzt statt
     konkateniert (hermes.py UND der eingebettete Merge aus apply-hermes.sh).
  10. `mcp-bons`/`mcp-opengym` sind in BUILTIN_TOOLSETS freigegeben und die
      vollständige Toolset-Liste der echten SOT passt durch h.apply()
      (Model-Watch-Fix 20.12.2026: CI grün, Live-Apply rot).

Läuft mit pytest UND direkt:
    pytest -q hestia/ci/test_hermes.py
    python3 hestia/ci/test_hermes.py
"""
import ast
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import types

BACKEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend")
sys.path.insert(0, BACKEND)

HERMES_PATH = ".opencode/hestia-hermes.jsonc"

# Provider-Allowlist deterministisch halten (hermes.py liest sie beim Import).
os.environ.pop("HESTIA_PROVIDERS", None)

fails = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  -> {detail}" if detail else ""))
    if not cond:
        fails.append(name)


# ── Fakes (kein Netz, kein GitHub, kein Katalog) ─────────────────────────────
FILES = {}
CALLS = {"put_files": [], "dispatch": []}


def _fake_github():
    gh = types.ModuleType("github_api")

    def get_file(path):
        return FILES.get(path)

    def put_files(files, message):
        CALLS["put_files"].append({"paths": sorted(files), "message": message})
        FILES.update(files)
        return {"sha": "deadbeefcafe", "html_url": ""}

    def dispatch_workflow(wf, ref=None, inputs=None):
        CALLS["dispatch"].append(wf)
        return {"dispatched": True, "workflow": wf}

    gh.get_file = get_file
    gh.put_files = put_files
    gh.dispatch_workflow = dispatch_workflow
    return gh


def _fake_catalog():
    c = types.ModuleType("catalog")
    c.usable = lambda ref: (True, "")
    return c


def _fake_hjsonc():
    h = types.ModuleType("hjsonc")
    h.parse = lambda s: json.loads(s) if s else {}
    h.serialize = lambda cfg: json.dumps(cfg, indent=2)
    return h


for _name, _mod in (("github_api", _fake_github()), ("catalog", _fake_catalog()),
                    ("hjsonc", _fake_hjsonc())):
    sys.modules[_name] = _mod

# SOT-Fixture — entspricht .opencode/hestia-hermes.jsonc plus Erhaltungsbeweisen:
# platforms.ntfy, den (in der echten SOT entfernten) Model-Routen und einem
# unbekannten agent-Key.
SOT = {
    "enabled": True,
    "primary": {"provider": "opencode-go", "model": "beam-free"},
    "fallback": [
        {"provider": "opencode-go", "model": "glm-5.3-flash"},
        {"provider": "opencode-go", "model": "longcat-2.5-preview-free"},
    ],
    "pool": {"followActive": True, "onlyActiveWhenExpiring": False},
    "api_server": {"enabled": True, "port": 8642, "host": "0.0.0.0"},
    "restart": True,
    "profiles": {"kleve": {"enabled": True}},
    "agent": {"reasoning_effort": "low", "api_max_retries": 1,
              "auto_recovery_cycles": 0, "extra_key": "bleibt"},
    "providers": {"opencode-go": {"request_timeout_seconds": 25,
                                  "stale_timeout_seconds": 20}},
    "platform_toolsets": {"api_server": ["web", "todo", "memory", "clarify",
                                         "skills", "terminal"]},
    "skills": {"disabled": ["pdf", "github", "notion", "obsidian", "xlsx"]},
    "platforms": {
        "api_server": {"extra": {"model_routes": {
            "hermes-free": {"provider": "opencode-go", "model": "beam-free"},
            "hermes-paid": {"provider": "opencode-go", "model": "glm-5.3-flash"},
        }}},
        "ntfy": {"enabled": True},
    },
}

# Was das Panel heute schickt (ohne die erweiterten Sektionen).
PANEL_PAYLOAD = {
    "enabled": True,
    "primary": {"provider": "opencode-go", "model": "beam-free"},
    "fallback": [
        {"provider": "opencode-go", "model": "glm-5.3-flash"},
        {"provider": "opencode-go", "model": "longcat-2.5-preview-free"},
    ],
    "pool": {"followActive": True, "onlyActiveWhenExpiring": False},
    "api_server": {"enabled": True, "port": 8642, "host": "0.0.0.0"},
    "restart": True,
}


def reset():
    FILES.clear()
    CALLS["put_files"].clear()
    CALLS["dispatch"].clear()
    FILES[HERMES_PATH] = json.dumps(SOT)
    sys.modules.pop("hermes", None)
    mod = importlib.import_module("hermes")
    mod._CACHE.update(at=0.0, cfg=None, error=None)
    return mod


def expect_apply_error(h, payload, name):
    try:
        h.apply(payload)
        check(name, False, "kein ApplyError")
    except h.ApplyError as e:
        check(name, True, str(e))


def main():
    print("\n[1] Panel-Apply ohne erweiterte Sektionen erhält sie in der SOT")
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["primary"] = {"provider": "opencode-go", "model": "glm-5.3-flash"}  # erzwingt Commit
    res = h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    check("Commit erfolgt", CALLS["put_files"] != [], str(res.get("commit")))
    check("primary übernommen", written["primary"]["model"] == "glm-5.3-flash",
          str(written["primary"]))
    check("agent überlebt", written.get("agent", {}).get("reasoning_effort") == "low",
          str(written.get("agent")))
    check("agent: unbekannte Keys bleiben", written.get("agent", {}).get("extra_key") == "bleibt",
          str(written.get("agent")))
    check("providers überleben",
          written.get("providers", {}).get("opencode-go", {}).get("request_timeout_seconds") == 25,
          str(written.get("providers")))
    check("platform_toolsets überleben",
          written.get("platform_toolsets", {}).get("api_server")
          == ["web", "todo", "memory", "clarify", "skills", "terminal"],
          str(written.get("platform_toolsets")))
    check("platforms.api_server überlebt",
          written.get("platforms", {}).get("api_server", {}).get("extra", {})
          .get("model_routes", {}).get("hermes-free", {})
          == {"provider": "opencode-go", "model": "beam-free"},
          str(written.get("platforms")))
    check("platforms.ntfy überlebt", written.get("platforms", {}).get("ntfy") == {"enabled": True},
          str(written.get("platforms")))
    check("profiles überleben", written.get("profiles", {}).get("kleve") == {"enabled": True},
          str(written.get("profiles")))
    check("skills überleben", written.get("skills") == SOT["skills"],
          str(written.get("skills")))
    check("Dispatch erfolgt", CALLS["dispatch"] == ["apply-hermes.yml"], str(CALLS["dispatch"]))

    print("\n[2] Zweiter identischer Apply → kein Commit (keine Diff-Schleife)")
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["primary"] = {"provider": "opencode-go", "model": "glm-5.3-flash"}
    h.apply(payload)
    commits_after_first = len(CALLS["put_files"])
    res2 = h.apply(payload)
    check("kein zweiter Commit", len(CALLS["put_files"]) == commits_after_first,
          f"{len(CALLS['put_files'])} Commits, unchanged={res2.get('unchanged')}")

    print("\n[3] agent: unsinnige Werte werden abgelehnt")
    for bad_agent, name in (
            ({"api_max_retries": 0}, "api_max_retries=0 abgelehnt"),
            ({"api_max_retries": True}, "api_max_retries=true (bool) abgelehnt"),
            ({"api_max_retries": "1"}, "api_max_retries='1' (String) abgelehnt"),
            ({"auto_recovery_cycles": -1}, "auto_recovery_cycles=-1 abgelehnt"),
            ({"auto_recovery_cycles": True}, "auto_recovery_cycles=true (bool) abgelehnt"),
            ({"reasoning_effort": "turbo"}, "reasoning_effort=turbo abgelehnt"),
    ):
        h = reset()
        payload = json.loads(json.dumps(PANEL_PAYLOAD))
        payload["agent"] = bad_agent
        expect_apply_error(h, payload, name)

    print("\n[4] providers: unplausible Timeouts werden abgelehnt")
    for bad_prov, name in (
            ({"opencode-go": {"request_timeout_seconds": 0}}, "request_timeout_seconds=0 abgelehnt"),
            ({"opencode-go": {"stale_timeout_seconds": -5}}, "stale_timeout_seconds=-5 abgelehnt"),
            ({"opencode-go": {"request_timeout_seconds": "25"}}, "Timeout als String abgelehnt"),
            ({"opencode-go": {"request_timeout_seconds": True}}, "Timeout als bool abgelehnt"),
    ):
        h = reset()
        payload = json.loads(json.dumps(PANEL_PAYLOAD))
        payload["providers"] = bad_prov
        expect_apply_error(h, payload, name)

    print("\n[5] platform_toolsets: unbekannte Namen / leere api_server-Liste")
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["platform_toolsets"] = {"api_server": ["web", "mcp-homeassistant"]}
    h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    check("mcp-homeassistant als API-Toolset erlaubt",
          written.get("platform_toolsets", {}).get("api_server")
          == ["web", "mcp-homeassistant"],
          str(written.get("platform_toolsets")))
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["platform_toolsets"] = {"api_server": ["web", "not-a-toolset"]}
    expect_apply_error(h, payload, "unbekanntes Toolset abgelehnt")
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["platform_toolsets"] = {"api_server": []}
    expect_apply_error(h, payload, "leere api_server-Liste abgelehnt")

    print("\n[6] model_routes: alle drei Eingabeformen → native Form, Unsinn abgelehnt")
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["platforms"] = {"api_server": {"extra": {"model_routes": {
        "hermes-voice": "opencode-go/glm-5.3-flash",   # String-Form, neuer Alias
    }}}}
    h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    routes = written["platforms"]["api_server"]["extra"]["model_routes"]
    check("String-Route → native Form",
          routes.get("hermes-voice") == {"provider": "opencode-go", "model": "glm-5.3-flash"},
          str(routes))
    check("bestehende Dict-Route → native Form, reason verworfen",
          routes.get("hermes-free") == {"provider": "opencode-go", "model": "beam-free"},
          str(routes))
    check("hermes-paid bleibt (nativ)",
          routes.get("hermes-paid") == {"provider": "opencode-go", "model": "glm-5.3-flash"},
          str(routes))
    check("ntfy bleibt bei Plattform-Payload erhalten",
          written["platforms"].get("ntfy") == {"enabled": True}, str(written["platforms"]))

    # Native Dict-Form ({"provider", "model", "reason"}) und alte Dict-Form direkt.
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["platforms"] = {"api_server": {"extra": {"model_routes": {
        "hermes-voice": {"provider": "opencode-go", "model": "glm-5.3-flash",
                         "reason": "Voice-Policy"},
        "hermes-free": {"model": "opencode-go/beam-free"},   # bisherige Form
    }}}}
    h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    routes = written["platforms"]["api_server"]["extra"]["model_routes"]
    check("native Dict-Route bleibt nativ",
          routes.get("hermes-voice") == {"provider": "opencode-go", "model": "glm-5.3-flash"},
          str(routes))
    check("reason erscheint nicht in der Ausgabe",
          "reason" not in routes.get("hermes-voice", {}), str(routes))
    check("alte Dict-Route → native Form",
          routes.get("hermes-free") == {"provider": "opencode-go", "model": "beam-free"},
          str(routes))
    for bad_platforms, name in (
            ({"api_server": {"extra": {"model_routes": {"x": "ohne-slash"}}}},
             "Route ohne provider/model abgelehnt"),
            ({"api_server": {"extra": {"model_routes": {"-bad": "opencode-go/glm-5.3-flash"}}}},
             "ungültiger Alias abgelehnt"),
            ({"api_server": {"extra": {"model_routes": {"x": "fremd/glm"}}}},
             "fremder Provider abgelehnt"),
            ({"api_server": {"extra": {"model_routes": {
                "x": {"model": "opencode-go/glm-5.3-flash", "reason": 42}}}}},
             "reason als Zahl abgelehnt"),
            ({"api_server": {"extra": {"model_routes": {
                "x": {"model": "glm-5.3-flash"}}}}},
             "native Form ohne provider abgelehnt"),
            ({"api_server": {"extra": {"model_routes": {
                "x": {"provider": "opencode-go", "model": 42}}}}},
             "natives Modell als Zahl abgelehnt"),
    ):
        h = reset()
        payload = json.loads(json.dumps(PANEL_PAYLOAD))
        payload["platforms"] = bad_platforms
        expect_apply_error(h, payload, name)

    print("\n[7] _public() enthält alle fünf Sektionen")
    h = reset()
    pub = h._public(h.config(force=True))
    check("agent in _public", pub.get("agent", {}).get("reasoning_effort") == "low",
          str(pub.get("agent")))
    check("providers in _public",
          pub.get("providers", {}).get("opencode-go", {}).get("stale_timeout_seconds") == 20,
          str(pub.get("providers")))
    check("platform_toolsets in _public",
          pub.get("platform_toolsets", {}).get("api_server")
          == ["web", "todo", "memory", "clarify", "skills", "terminal"],
          str(pub.get("platform_toolsets")))
    check("platforms in _public",
          pub.get("platforms", {}).get("api_server", {}).get("extra", {})
          .get("model_routes", {}).get("hermes-paid", {})
          == {"provider": "opencode-go", "model": "glm-5.3-flash"},
          str(pub.get("platforms")))
    check("skills in _public", pub.get("skills") == SOT["skills"],
          str(pub.get("skills")))

    print("\n[8] Teilweiser agent-Payload ergänzt statt zu ersetzen (Deep-Merge)")
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["agent"] = {"reasoning_effort": "high"}
    h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    ag = written.get("agent", {})
    check("reasoning_effort aktualisiert", ag.get("reasoning_effort") == "high", str(ag))
    check("api_max_retries bleibt", ag.get("api_max_retries") == 1, str(ag))
    check("auto_recovery_cycles bleibt", ag.get("auto_recovery_cycles") == 0, str(ag))
    check("unbekannter Key bleibt", ag.get("extra_key") == "bleibt", str(ag))

    print("\n[9] skills.disabled überlebt Panel-Apply und Serialisierung")
    h = reset()
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["primary"] = {"provider": "opencode-go", "model": "glm-5.3-flash"}
    h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    check("skills.disabled überlebt",
          written.get("skills", {}).get("disabled") == SOT["skills"]["disabled"],
          str(written.get("skills")))
    pub = h._public(h.config(force=True))
    check("skills in _public", pub.get("skills") == SOT["skills"],
          str(pub.get("skills")))

    print("\n[10] skills: ungültige Sektionen werden abgelehnt")
    for bad_skills, name in (
            ("kein-objekt", "skills als String abgelehnt"),
            ({"unknown": []}, "unbekannter skills-Key abgelehnt"),
            ({"disabled": "pdf"}, "disabled als String abgelehnt"),
            ({"disabled": ["pdf", ""]}, "leerer disabled-Eintrag abgelehnt"),
            ({"disabled": ["pdf", 42]}, "disabled mit Zahl abgelehnt"),
            ({"disabled": ["pdf", "pdf"]}, "disabled-Duplikat abgelehnt"),
    ):
        h = reset()
        payload = json.loads(json.dumps(PANEL_PAYLOAD))
        payload["skills"] = bad_skills
        expect_apply_error(h, payload, name)

    print("\n[11] _deep_merge: Listen werden ersetzt, nicht konkateniert")
    h = reset()
    merged = h._deep_merge(
        {"skills": {"disabled": ["alt-1", "alt-2"]},
         "platforms": {"ntfy": {"themen": ["a", "b"]}}},
        {"skills": {"disabled": ["neu"]},
         "platforms": {"ntfy": {"themen": ["c"]}}},
    )
    check("skills.disabled ersetzt", merged["skills"]["disabled"] == ["neu"], str(merged))
    check("verschachtelte Liste ersetzt",
          merged["platforms"]["ntfy"]["themen"] == ["c"], str(merged))
    check("Dicts verschmelzen weiterhin",
          h._deep_merge({"skills": {"a": 1}}, {"skills": {"b": 2}})["skills"]
          == {"a": 1, "b": 2})

    print("\n[12] apply-hermes.sh: eingebetteter Merge ersetzt Listen ebenfalls")
    script_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "apply-hermes.sh")
    script_src = open(script_path, encoding="utf-8").read()
    merge_src = re.search(r"def merge\(target, patch\):.*?target\[key\] = value\n",
                          script_src, re.S)
    if merge_src is None:
        check("merge() aus apply-hermes.sh extrahiert", False, "nicht gefunden")
    else:
        ns = {}
        exec(merge_src.group(0), ns)  # nur die reine Merge-Funktion, kein YAML/Netz
        target = {"skills": {"disabled": ["alt-1", "alt-2"]}}
        ns["merge"](target, {"skills": {"disabled": ["neu-1", "neu-2", "neu-3"]}})
        check("skills.disabled wird ersetzt (SOT-Liste gewinnt)",
              target["skills"]["disabled"] == ["neu-1", "neu-2", "neu-3"], str(target))
        fresh = {}
        ns["merge"](fresh, {"skills": {"disabled": ["nur-sot"]}})
        check("fehlender skills-Key wird angelegt",
              fresh["skills"]["disabled"] == ["nur-sot"], str(fresh))

    print("\n[12b] apply-hermes.sh: mcp-merge.py — additiv + expliziter Prune")
    # Der eingebettete mcp-merge.py (Schritt 4c) darf nur löschen, was in der
    # Prune-Liste `remove:` der Registry steht; ein nur aus `servers`
    # gelöschter Name muss in der Live-Config überleben, live-only-Server
    # (bons, spotify, google-calendar) dürfen NIE verschwinden.
    mcp_merge_heredoc = re.search(r"cat >\"\$WORK/mcp-merge\.py\" <<'PY'\n(.*?)\nPY\n",
                                  script_src, re.S)
    mcp_merge_fn = re.search(r"def merge_registry_into_config\(registry, cfg\):"
                             r".*?return added, updated, removed\n", script_src, re.S)
    if mcp_merge_heredoc is None or mcp_merge_fn is None:
        check("mcp-merge.py / Merge-Funktion aus apply-hermes.sh extrahiert",
              False, "heredoc oder Funktion nicht gefunden")
    else:
        # Syntax-Check des kompletten eingebetteten Skripts (fängt Argument-
        # Fehler-Klasse wie 5fbe084: Skript muss als Datei lauffähig sein).
        ok, detail = True, ""
        try:
            compile(mcp_merge_heredoc.group(1), "mcp-merge.py", "exec")
        except SyntaxError as exc:
            ok, detail = False, str(exc)
        check("mcp-merge.py heredoc kompiliert", ok, detail)
        # Aufrufpfad statisch sichern: zwei Dateipfade als Argumente, kein stdin.
        check("mcp-merge.py liest zwei sys.argv-Pfade",
              "sys.argv[1], sys.argv[2]" in script_src)
        check("mcp-merge.py Funktion wird aufgerufen",
              "merge_registry_into_config(registry, cfg)" in script_src)

        ns_mcp = {}
        exec(mcp_merge_fn.group(0), ns_mcp)  # reine Merge-Logik, kein YAML/Netz
        merge_mcp = ns_mcp["merge_registry_into_config"]

        def merged_keys(registry, mcp_servers):
            cfg = {"mcp_servers": json.loads(json.dumps(mcp_servers))}
            merge_mcp(registry, cfg)
            return set(cfg["mcp_servers"])

        base = {
            "homeassistant-kleve": {"type": "http", "url": "http://192.168.178.52/api/mcp"},
            "bons": {"type": "http", "url": "https://bons"},
            "spotify": {"command": "/opt/data/spotify/run.sh"},
            "google-calendar": {"command": "uvx google-calendar-mcp"},
            "super-productivity": {"type": "http", "url": "https://old"},
        }
        registry = {"servers": {"super-productivity": {"type": "http", "url": "https://neu"}},
                    "remove": ["homeassistant-kleve"]}
        added, updated, removed = merge_mcp(registry, {"mcp_servers": dict(base)})
        check("Prune: Registry-'remove' löscht genau diesen Eintrag",
              (added, updated, removed) == (0, 1, 1), f"{added}/{updated}/{removed}")
        keys = merged_keys(registry, base)
        check("homeassistant-kleve verschwindet aus Live-Config",
              "homeassistant-kleve" not in keys, str(keys))
        check("live-only-Server bleiben unangetastet (bons/spotify/google-calendar)",
              {"bons", "spotify", "google-calendar"} <= keys, str(keys))
        cfg_upd = {"mcp_servers": json.loads(json.dumps(base))}
        merge_mcp(registry, cfg_upd)
        check("Registry-Server überschreibt gleichnamigen",
              cfg_upd["mcp_servers"]["super-productivity"]
              == {"type": "http", "url": "https://neu"},
              str(cfg_upd["mcp_servers"].get("super-productivity")))

        check("neuer Registry-Server wird ergänzt",
              merged_keys({"servers": {"neu-server": {"type": "http"}}, "remove": []},
                          base) >= {"neu-server"} | {"bons"})
        check("remove mit Teil-Treffer ('weg' fehlt, 'bons' genannt): kein Fehler",
              merge_mcp({"servers": {"a": {"b": 1}}, "remove": ["weg", "bons"]},
                        {"mcp_servers": {"bons": {}}}) == (1, 0, 1))
        check("remove 'bons' entfernt nur, wenn explizit genannt",
              "bons" not in merged_keys({"servers": {"a": {"b": 1}},
                                         "remove": ["bons"]}, {"mcp_servers": {"bons": {}}}),
              "explizit genannt — erlaubt, aber nur dann")

        # Idempotenz: zweiter Lauf ändert nichts mehr.
        cfg_once = {"mcp_servers": json.loads(json.dumps(base))}
        merge_mcp(registry, cfg_once)
        cfg_twice = json.loads(json.dumps(cfg_once))
        merge_mcp(registry, cfg_twice)
        check("Idempotenz: zweiter Merge-Lauf ändert nichts",
              cfg_once == cfg_twice and
              "homeassistant-kleve" not in cfg_twice["mcp_servers"],
              str(cfg_twice["mcp_servers"]))

        # Fehlerfälle: Widerspruch servers/remove, remove keine Liste.
        for bad_registry, name in (
                ({"servers": {"x": {"a": 1}}, "remove": ["x"]},
                 "Name in servers UND remove abgelehnt"),
                ({"servers": {"x": {"a": 1}}, "remove": "x"},
                 "remove als String abgelehnt"),
                ({"servers": {"x": {"a": 1}}, "remove": [42]},
                 "remove mit Nicht-Name abgelehnt"),
                ({"remove": []}, "Registry ohne 'servers' abgelehnt"),
                ({"servers": {"x": "keine-map"}, "remove": []},
                 "Registry-Eintrag keine Map abgelehnt"),
        ):
            try:
                merge_mcp(bad_registry, {"mcp_servers": {}})
                check(name, False, "kein ValueError")
            except ValueError:
                check(name, True)

    print("\n[13] Fastpath hardening")
    # Statische Offline-Prüfung: apply-hermes.sh muss die Fastpath-Skripte und
    # Skills installieren, das Service-Passwort Hermes-only aus OpenBao syncen
    # und dabei niemals Passwort-Werte loggen. Die Quell-Bäume müssen existieren
    # und kompilieren.
    root = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    sh_path = os.path.join(root, "hestia", "ci", "apply-hermes.sh")
    sh_src = open(sh_path, encoding="utf-8").read()

    for script in ("notion_fast.py", "obsidian_fast.py"):
        p = os.path.join(root, "hestia", "scripts", script)
        src = open(p, encoding="utf-8").read()
        ok, detail = True, ""
        try:
            compile(src, p, "exec")      # py_compile-Äquivalent, ohne .pyc-Reste
            ast.parse(src)
        except SyntaxError as e:
            ok, detail = False, str(e)
        check(f"fastpath kompiliert: {script}", ok, detail)

    check("install_fast_paths definiert", "install_fast_paths()" in sh_src)
    check("install_fast_paths wird aufgerufen",
          bool(re.search(r"^install_fast_paths\s*$", sh_src, re.M)))
    check("patch_api_tool_surface definiert", "patch_api_tool_surface()" in sh_src)
    check("patch_api_tool_surface wird aufgerufen",
          bool(re.search(r"^patch_api_tool_surface\s*$", sh_src, re.M)))
    check("API-Surface nutzt include_default_mcp_servers=False",
          'include_default_mcp_servers=False' in sh_src)
    check("API-Surface-Neustart berücksichtigt", "API_SURFACE_PATCHED" in sh_src)
    check("sync_hermes_service_password definiert",
          "sync_hermes_service_password()" in sh_src)
    check("sync_hermes_service_password wird aufgerufen",
          bool(re.search(r"^sync_hermes_service_password\s", sh_src, re.M)))
    check("OpenBao-Pfad für Hermes-Service-Passwort",
          "secret/data/mcp/hermes-opencode-service" in sh_src)
    check("AppRole-Fallback vorhanden",
          "OPENBAO_ROLE_ID" in sh_src and "OPENBAO_APPROLE_SECRET_ID" in sh_src)
    check("Fastpath via tar-over-ssh installiert", "tar -x -C /opt/data" in sh_src)
    check("Fastpath-Scripts: chmod 0755 + hermes:hermes",
          "chmod 0755 /opt/data/bin/notion_fast.py /opt/data/bin/obsidian_fast.py" in sh_src
          and re.search(r"chown hermes:hermes [^\n]*/opt/data/bin/notion_fast\.py", sh_src) is not None
          and re.search(r"chown hermes:hermes /opt/data/bin /opt/data/skills", sh_src) is not None)
    check(".env in-place mit chown/chmod 600 geschrieben",
          "cat > $env_file && chown hermes:hermes $env_file && chmod 600 $env_file" in sh_src)
    check("Skills-Installation löscht keine fremden Einträge",
          "--delete" not in sh_src and "rm -rf /opt/data/skills" not in sh_src)
    check("Service-Passwort-Sync abschaltbar",
          "HERMES_SYNC_SERVICE_PASSWORD" in sh_src)

    # Passwort-Werte dürfen nie per echo/print (oder in einer SSH-Kommandozeile)
    # landen — statisch prüfen: Variablen mit PASSWORD/PW im Namen auf solchen
    # Zeilen sind ein Leak-Indiz; nur Längen-Ausgaben sind erlaubt.
    leaks = [ln.strip() for ln in sh_src.splitlines()
             if re.search(r"\b(echo|print)\b", ln)
             and re.search(r"\$\{?\w*(PASSWORD|PW)", ln, re.I)]
    check("kein echo/print von Passwort-Werten", not leaks, " | ".join(leaks[:2]))
    ssh_leaks = [ln.strip() for ln in sh_src.splitlines()
                 if "SSH" in ln and re.search(r"\$\{?\w*(PASSWORD|PW)", ln, re.I)]
    check("Passwort nie in SSH-Kommandozeile", not ssh_leaks, " | ".join(ssh_leaks[:2]))

    # Hermes-only: startup.sh und die OpenCode-Config bleiben außen vor.
    check("startup.sh wird nicht angetastet",
          "coder-templates/shared/startup.sh" not in sh_src)

    sot_path = os.path.join(root, ".opencode", "hestia-hermes.jsonc")
    sot_src = open(sot_path, encoding="utf-8").read()
    check("SOT erlaubt alle fünf MCP-Toolsets",
          all(ts in sot_src for ts in ("mcp-homeassistant", "mcp-notion",
                                       "mcp-ocis-private", "mcp-ocis-muellerconnect",
                                       "mcp-super-productivity")))

    for skill, refs in (("notion-database", ("full-mcp-workflow.md", "schuldenliste-schema.md")),
                        ("obsidian-ocis", ("full-mcp-workflow.md",))):
        d = os.path.join(root, "hestia", "skills", skill)
        check(f"Skill-Verzeichnis vorhanden: {skill}", os.path.isdir(d))
        check(f"SKILL.md vorhanden: {skill}", os.path.isfile(os.path.join(d, "SKILL.md")))
        refs_dir = os.path.join(d, "references")
        has_refs = os.path.isdir(refs_dir) and any(
            f.endswith(".md") and os.path.isfile(os.path.join(refs_dir, f))
            for f in os.listdir(refs_dir)) if os.path.isdir(refs_dir) else False
        check(f"references/ nicht leer: {skill}", has_refs, refs_dir)
        for ref in refs:
            p = os.path.join(refs_dir, ref)
            check(f"Referenz vorhanden: {skill}/references/{ref}", os.path.isfile(p))

    print("\n[14] profiles.<name>.agent überlebt einen Panel-Apply (Datenverlust-Fix)")
    # SOT-Variante: Profil mit agent-Block (wie .opencode/hestia-hermes.jsonc).
    sot_kleve = json.loads(json.dumps(SOT))
    sot_kleve["profiles"] = {"kleve": {
        "enabled": True,
        "primary": {"provider": "opencode-go", "model": "beam-contributor"},
        "agent": {"max_turns": 40},
    }}

    def reset_with(sot):
        """reset(), aber mit anderer SOT-Fixture."""
        FILES.clear()
        CALLS["put_files"].clear()
        CALLS["dispatch"].clear()
        FILES[HERMES_PATH] = json.dumps(sot)
        sys.modules.pop("hermes", None)
        mod = importlib.import_module("hermes")
        mod._CACHE.update(at=0.0, cfg=None, error=None)
        return mod

    # Panel-Payload OHNE profiles → agent muss aus der SOT übernommen werden.
    h = reset_with(sot_kleve)
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["primary"] = {"provider": "opencode-go", "model": "glm-5.3-flash"}
    h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    prof = written.get("profiles", {}).get("kleve", {})
    check("profiles.kleve.agent überlebt Panel-Apply",
          prof.get("agent") == {"max_turns": 40}, str(prof))
    check("übrige Profil-Felder unverändert",
          {k: v for k, v in prof.items() if k != "agent"}
          == {"enabled": True,
              "primary": {"provider": "opencode-go", "model": "beam-contributor"}},
          str(prof))
    check("_public() zeigt profiles.<name>.agent (sonst Diff-Schleife)",
          h._public(json.loads(FILES[HERMES_PATH]))["profiles"]["kleve"]
          .get("agent") == {"max_turns": 40})
    # Zweiter Apply mit gleichem Payload → kein Commit (keine Diff-Schleife).
    commits_after_first = len(CALLS["put_files"])
    res = h.apply(payload)
    check("kein Commit durch agent-Erhalt",
          len(CALLS["put_files"]) == commits_after_first,
          f"{len(CALLS['put_files'])} Commits, unchanged={res.get('unchanged')}")

    # agent im Payload: Unsinn wird laut abgelehnt (kein stilles Durchwinken).
    for bad_agent, name in (
            ({"max_turns": {"deep": 1}}, "agent mit Dict-Wert abgelehnt"),
            ({"max_turns": [40]}, "agent mit Listen-Wert abgelehnt"),
            ({"max_turns": None}, "agent mit null abgelehnt"),
            ("kein-objekt", "agent als String abgelehnt"),
    ):
        h = reset_with(sot_kleve)
        payload = json.loads(json.dumps(PANEL_PAYLOAD))
        payload["profiles"] = {"kleve": {"enabled": True, "agent": bad_agent}}
        expect_apply_error(h, payload, name)

    # Deaktiviertes Profil behält agent ebenfalls (für Re-Enable).
    h = reset_with(sot_kleve)
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["profiles"] = {"kleve": {"enabled": False}}
    h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    check("deaktiviertes Profil behält agent",
          written["profiles"]["kleve"] == {"enabled": False, "agent": {"max_turns": 40}},
          str(written["profiles"]))

    print("\n[15] apply-hermes.sh: Backup-Rotation (letzte 10 pro Muster)")
    # Statisch: Rotation definiert, Haltedauer 10, beide Muster (hestia+adv),
    # Aufruf erst NACH config check + Neustart/Health (Abschnitt 7b).
    check("trim_backups definiert", "trim_backups()" in sh_src)
    check("trim_backups wird aufgerufen",
          bool(re.search(r"^trim_backups ", sh_src, re.M)))
    check("Haltedauer 10 Backups", "TRIM_KEEP=10" in sh_src)
    check("Trim pro Muster (hestia+adv)", "for suffix in hestia adv" in sh_src)
    check("numerische Sortierung nach epoch-Suffix", "sort -n" in sh_src)
    m_trim = sh_src.find('trim_backups "$CONFIG_IN_CONTAINER"')
    check("Trim-Aufruf vorhanden", m_trim != -1)
    check("Trim erst nach config check + Neustart/Health",
          m_trim != -1 and sh_src.rfind("config check") < m_trim
          and "RESTARTED=1" in sh_src and sh_src.find("RESTARTED=1") < m_trim)
    # Fehlende Dateien/leere Globs: || true-Guards vorhanden.
    trim_src = sh_src[sh_src.find("trim_backups()"):sh_src.find("trim_backups()") + 2000]
    check("Trim: leere Globs brechen nicht ab (|| true)", "|| true" in trim_src)

    # Funktionale Prüfung der Auswahl-Logik: Spiegel der Pipeline aus
    # trim_backups() (das Skript selbst braucht einen SSH-Container).
    # 12 Backups, epoch-Suffixe durcheinander → die zwei ältesten fliegen,
    # alphabetische Sortierung würde hier FALSCH löschen (1000 < 2).
    proc = subprocess.run(
        ["bash", "-c",
         "awk -F- '{print $NF \"\\t\" $0}' | sort -n | cut -f2- | head -n -10"],
        input="\n".join(f"/opt/data/config.yaml.bak-hestia-{e}" for e in
                        (100, 2, 300, 1000, 50, 999, 7, 800, 60, 70, 80, 90)),
        capture_output=True, text=True)
    check("Trim-Selektion: älteste überzählige Backups zuerst (numerisch)",
          proc.returncode == 0 and proc.stdout.split() ==
          ["/opt/data/config.yaml.bak-hestia-2", "/opt/data/config.yaml.bak-hestia-7"],
          (proc.stdout + proc.stderr).strip())
    proc = subprocess.run(
        ["bash", "-c",
         "awk -F- '{print $NF \"\\t\" $0}' | sort -n | cut -f2- | head -n -10"],
        input="", capture_output=True, text=True)
    check("Trim-Selektion: leerer Glob → nichts zu löschen, kein Fehler",
          proc.returncode == 0 and proc.stdout.strip() == "",
          (proc.stdout + proc.stderr).strip())

    print("\n[16] apply-hermes.sh: Profil-.env-Sync aus der Haupt-.env (6a)")
    # Hermes liest die Keys eines Profils NUR aus seiner eigenen .env —
    # später ergänzte Keys der Haupt-.env fehlten deshalb in den Profilen.
    # Der eingebettete sync-env.py (Schritt 6a) merged die Haupt-.env ADDITIV
    # in jede Profil-.env: Keys der Haupt-.env ergänzen/aktualisieren,
    # profil-eigene Keys bleiben, kleve wird nie angefasst, kein Wert im Log.
    sync_heredoc = re.search(r"cat >\"\$WORK/sync-env\.py\" <<'PY'\n(.*?)\nPY\n",
                             sh_src, re.S)
    if sync_heredoc is None:
        check("sync-env.py aus apply-hermes.sh extrahiert", False,
              "heredoc nicht gefunden")
    else:
        sync_src = sync_heredoc.group(1)
        ok, detail = True, ""
        try:
            compile(sync_src, "sync-env.py", "exec")
        except SyntaxError as exc:
            ok, detail = False, str(exc)
        check("sync-env.py heredoc kompiliert", ok, detail)

        # Statisch: kleve-Ausschluss, Rechte, Fail-safe, Idempotenz, Log-Sicherheit.
        check("sync-env.py wird je Profil mit der Haupt-.env aufgerufen",
              'python3 "$WORK/sync-env.py" "$WORK/main.env"' in sh_src)
        check("kleve wird im .env-Sync explizit übersprungen (nie lesen/schreiben)",
              re.search(r'if \[\[ "\$P_NAME" == "kleve" \]\]; then\n\s*echo "  → \[\$P_NAME\] \.env-Sync übersprungen',
                        sh_src) is not None)
        check("Profil-.env bekommt Owner 10000:10000 + 0600",
              "chown 10000:10000 $P_ENV && chmod 600 $P_ENV" in sh_src)
        check("Fail-safe: unlesbare/leere Haupt-.env bricht den Apply nicht ab",
              "nicht lesbar/leer — Profil-.env-Sync übersprungen" in sh_src)
        check("Idempotenz: unveränderte .env wird nicht zurückgeschrieben (cmp -s)",
              "! cmp -s" in sh_src)
        check("keine Werte im Log: sync-env.py schreibt nur Zahlen nach stderr",
              "added=" in sync_src and "sys.stdout.write" not in sync_src)

        # Funktionaler Trockentest mit Fixtures (kein Netz, kein Container):
        # gemeinsamer Key aktualisiert, fehlender angehängt, profil-eigener
        # Key + export-Form + Kommentare bleiben, nur Zahlen im stderr.
        with tempfile.TemporaryDirectory() as tmp:
            main_env = os.path.join(tmp, "main.env")
            prof_env = os.path.join(tmp, "profil.env")
            out_env = os.path.join(tmp, "profil.new.env")
            with open(main_env, "w", encoding="utf-8") as fh:
                fh.write("# Haupt-.env\n"
                         "COMMON_A=wert-a1\n"
                         "COMMON_B=geheim-b1\n"
                         "NEW_C=neu-c1\n"
                         "NTFY_SERVER_URL=https://ntfy.example\n")
            with open(prof_env, "w", encoding="utf-8") as fh:
                fh.write("# Profil-.env\n"
                         "COMMON_B=geheim-b-alt\n"
                         "NTFY_TOPIC=alt-topic\n"
                         "NTFY_TOKEN=alt-token\n"
                         "PROFIL_D=nur-profil\n"
                         "export EXPORTED_E=bleibt\n")
            sync_file = os.path.join(tmp, "sync-env.py")
            with open(sync_file, "w", encoding="utf-8") as fh:
                fh.write(sync_src)
            proc = subprocess.run(
                [sys.executable, sync_file, main_env, prof_env, out_env, "test"],
                capture_output=True, text=True)
            with open(out_env, encoding="utf-8") as fh:
                merged = fh.read()
            check("Merge: gemeinsamer Key aktualisiert (Haupt-.env gewinnt)",
                  "COMMON_B=geheim-b1" in merged, merged)
            check("Merge: fehlender Key der Haupt-.env angehängt",
                  "NEW_C=neu-c1" in merged)
            check("Merge: fehlender Key ohne export bleibt wörtlich",
                  "COMMON_A=wert-a1" in merged)
            check("Merge: profil-eigener Key bleibt (nichts gelöscht)",
                  "PROFIL_D=nur-profil" in merged)
            check("Merge: export-Form erhalten", "export EXPORTED_E=bleibt" in merged)
            check("Merge: Kommentare der Profil-.env bleiben",
                  merged.startswith("# Profil-.env\n"), merged[:40])
            check("Merge: NTFY_* nie aus der Haupt-.env übernommen, "
                  "vorhandene NTFY_-Zeilen entfernt (Duplicate-Credential-Fix)",
                  "NTFY_" not in merged and "removed=2" in proc.stderr,
                  merged)
            check("Merge: nur Zahlen im stderr, kein Key-Wert",
                  proc.returncode == 0 and "added=2 updated=1 kept=2 removed=2" in proc.stderr
                  and "geheim" not in proc.stderr and "wert-a1" not in proc.stderr
                  and "neu-c1" not in proc.stderr, proc.stderr.strip())

            # Idempotenz: zweiter Lauf mit dem Ergebnis als Input → byte-identisch.
            out2 = os.path.join(tmp, "profil.new2.env")
            proc2 = subprocess.run(
                [sys.executable, sync_file, main_env, out_env, out2, "test"],
                capture_output=True, text=True)
            with open(out2, encoding="utf-8") as fh:
                merged2 = fh.read()
            check("Idempotenz: zweiter Lauf byte-identisch, added=0 updated=0",
                  proc2.returncode == 0 and merged2 == merged
                  and "added=0 updated=0" in proc2.stderr, proc2.stderr.strip())

            # Fail-safe: fehlende Haupt-.env → Exit 2, klare Warnung, kein Absturz.
            proc3 = subprocess.run(
                [sys.executable, sync_file,
                 os.path.join(tmp, "fehlt.env"), prof_env, out2, "test"],
                capture_output=True, text=True)
            check("Fail-safe: fehlende Haupt-.env → Exit 2 mit klarer Warnung",
                  proc3.returncode == 2 and "nicht lesbar" in proc3.stderr,
                  (proc3.stdout + proc3.stderr).strip())

    print("\n[16b] apply-hermes.sh: Secret-Sync aus OpenBao (5b)")
    # Der 401-Fall vom 2026-12-15: OpenBao rotierte HA_LLA_TOKEN am 18.10.,
    # die Hermes-.env wurde nie nachgezogen. Schritt 5b mergt die gemappten
    # Secrets (BAO_SECRETS) VOR dem Profil-.env-Sync in die Haupt-.env.
    # Der Test prüft Mapping, Reihenfolge, Merge-Semantik und Log-Sicherheit
    # ohne Netz und ohne Container.
    bao_merge = re.search(
        r'python3 - "\$WORK/\$base\.bao\.old" "\$WORK/\$base\.bao\.new" "\$WORK" "\$\{ok_names\[\*\]\}" >"\$WORK/\$base\.bao\.new" <<\'PY\'\n(.*?)\nPY\n',
        sh_src, re.S)
    if bao_merge is None:
        check("5b-Merge aus apply-hermes.sh extrahiert", False,
              "heredoc nicht gefunden")
    else:
        bao_src = bao_merge.group(1)
        ok, detail = True, ""
        try:
            compile(bao_src, "bao-merge.py", "exec")
        except SyntaxError as exc:
            ok, detail = False, str(exc)
        check("5b-Merge heredoc kompiliert", ok, detail)

        # Statisch: Mapping, Deaktivier-Schalter, Aufruf vor dem Profil-Sync.
        check("5b: Mapping enthält die vier geprüften Pfade",
              all(s in sh_src for s in (
                  "HA_LLA_TOKEN|secret/data/mcp/homeassistant|api_key|100",
                  "HA_KLEVE_LLA_TOKEN|secret/data/mcp/homeassistant-kleve|api_key|100",
                  "HOMARR_API_KEY|secret/data/mcp/homarr|api_key|20",
                  "AUTHENTIK_TOKEN|secret/data/mcp/authentik|api_key|20")))
        check("5b: deaktivierbar (HERMES_SYNC_BAO_SECRETS)",
              'HERMES_SYNC_BAO_SECRETS="${HERMES_SYNC_BAO_SECRETS:-true}"' in sh_src)
        i_bao = sh_src.find('sync_hermes_bao_secrets "$ENV_IN_CONTAINER" "default"')
        i_prof = sh_src.find("6a) Profil-.envs mit der Haupt-.env abgleichen")
        check("5b: läuft VOR dem Profil-.env-Sync (6a)",
              0 < i_bao < i_prof, f"i_bao={i_bao} i_prof={i_prof}")
        check("5b: Fail-safe — unlesbare .env bricht ohne Überschreiben ab",
              "nicht lesbar oder leer — 5b-Secrets nicht geschrieben" in sh_src)
        check("5b: Backup vor dem Write-back",
              "cp -a $env_file $env_file.bak-hestia-" in sh_src)

        # Funktionaler Trockentest: Werte aus bao-<name>-Dateien, gemappte
        # Keys aktualisiert, übersprungener Key behält Alt-Wert, fremde
        # Keys/Kommentare bleiben, stderr enthält nur Längen.
        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.path.join(tmp, "main.env")
            new_env = os.path.join(tmp, "main.new.env")
            work = tmp  # bao-<name>-Dateien liegen direkt im Workdir
            with open(old_env, "w", encoding="utf-8") as fh:
                fh.write("# Haupt-.env\n"
                         "HA_LLA_TOKEN=alt-ha\n"
                         "HA_KLEVE_LLA_TOKEN=alt-kleve\n"
                         "HOMARR_API_KEY=alt-homarr\n"
                         "AUTHENTIK_TOKEN=alt-auth\n"
                         "OTHER=bleibt\n")
            fresh = {"HA_LLA_TOKEN": "neu-ha-token",
                     "HA_KLEVE_LLA_TOKEN": "neu-kleve-token",
                     "AUTHENTIK_TOKEN": "neu-auth-token"}  # HOMARR fehlt (Pfad nicht lesbar)
            for name, val in fresh.items():
                with open(os.path.join(work, f"bao-{name}"), "w", encoding="utf-8") as fh:
                    fh.write(val)
            merge_file = os.path.join(tmp, "bao-merge.py")
            with open(merge_file, "w", encoding="utf-8") as fh:
                fh.write(bao_src)
            proc = subprocess.run(
                [sys.executable, merge_file, old_env, new_env, work,
                 " ".join(fresh)], capture_output=True, text=True)
            with open(new_env, "w", encoding="utf-8") as fh:
                fh.write(proc.stdout)
            merged = proc.stdout
            check("Merge: frische Werte gesetzt",
                  all(f"{k}={v}" in merged for k, v in fresh.items()), merged)
            check("Merge: übersprungener Key (HOMARR) behält Alt-Wert",
                  "HOMARR_API_KEY=alt-homarr" in merged)
            check("Merge: fremde Keys/Kommentare bleiben",
                  "OTHER=bleibt" in merged and merged.startswith("# Haupt-.env\n"))
            check("Merge: genau eine Zeile je Key",
                  all(merged.count(f"{k}=") == 1 for k in fresh))
            check("Merge: nur Längen im stderr, keine Werte",
                  proc.returncode == 0 and "Zeichen)" in proc.stderr
                  and "neu-ha-token" not in proc.stderr and "alt-ha" not in proc.stderr,
                  proc.stderr.strip())

    print("\n[17] platform_toolsets: mcp-bons/mcp-opengym im Runtime-Apply (Model-Watch-Fix)")
    # Regression zum 20.12.2026: BUILTIN_TOOLSETS kannte die beiden Namen
    # nicht → der Live-Model-Watch-Apply der SOT schlug alle 5 Minuten fehl
    # ("unbekannte Toolsets mcp-bons, mcp-opengym"), während
    # hestia/ci/validate.py (HERMES_TOOLSETS) sie akzeptierte — CI grün,
    # Runtime rot.
    h = reset()
    check("mcp-bons in BUILTIN_TOOLSETS", "mcp-bons" in h.BUILTIN_TOOLSETS)
    check("mcp-opengym in BUILTIN_TOOLSETS", "mcp-opengym" in h.BUILTIN_TOOLSETS)
    payload = json.loads(json.dumps(PANEL_PAYLOAD))
    payload["platform_toolsets"] = {"api_server": ["web", "mcp-bons", "mcp-opengym"]}
    h.apply(payload)
    written = json.loads(FILES[HERMES_PATH])
    check("mcp-bons/mcp-opengym als API-Toolsets erlaubt",
          written.get("platform_toolsets", {}).get("api_server")
          == ["web", "mcp-bons", "mcp-opengym"],
          str(written.get("platform_toolsets")))

    # Die ECHTE SOT muss in ihrer Gänze durch das Runtime-Validation passen:
    # jedes Toolset aus platform_toolsets.api_server der Datei
    # .opencode/hestia-hermes.jsonc liegt in BUILTIN_TOOLSETS.
    sot_path = os.path.join(root, ".opencode", "hestia-hermes.jsonc")
    sot_src = open(sot_path, encoding="utf-8").read()
    m_ts = re.search(r'"platform_toolsets"\s*:\s*\{.*?"api_server"\s*:\s*\[(.*?)\]',
                     sot_src, re.S)
    if m_ts is None:
        check("SOT platform_toolsets.api_server extrahierbar", False, sot_path)
    else:
        sot_toolsets = re.findall(r'"([^"]+)"', m_ts.group(1))
        check("SOT-Toolsets extrahiert (inkl. mcp-bons/mcp-opengym)",
              {"mcp-bons", "mcp-opengym"} <= set(sot_toolsets), str(sot_toolsets))
        unknown = sorted(t for t in sot_toolsets if t not in h.BUILTIN_TOOLSETS)
        check("alle SOT-Toolsets in BUILTIN_TOOLSETS (Live-Apply schlägt nicht fehl)",
              not unknown, str(unknown))
        # Funktional: vollständige SOT-Liste durch h.apply() validieren.
        h = reset()
        payload = json.loads(json.dumps(PANEL_PAYLOAD))
        payload["platform_toolsets"] = {"api_server": sot_toolsets}
        try:
            h.apply(payload)
            written = json.loads(FILES[HERMES_PATH])
            check("komplette SOT-Toolset-Liste wird angewendet",
                  written.get("platform_toolsets", {}).get("api_server") == sot_toolsets,
                  str(written.get("platform_toolsets")))
        except h.ApplyError as e:
            check("komplette SOT-Toolset-Liste wird angewendet", False, str(e))

    return 1 if fails else 0


def test_hermes_voice():
    """pytest-Einstieg: führt die gesamte Suite aus."""
    fails.clear()
    assert main() == 0, f"Regressionen: {fails}"


if __name__ == "__main__":
    sys.exit(main())
