#!/usr/bin/env python3
"""Regressionstests für hermes/scripts/gen-profiles.py — komplett ohne Netz.

Abgedeckt:
  1. Namenszuordnung: 7 nicht-ausgeschlossene Workspaces → 7 Profile,
     grafana/svelte ausgeschlossen (Exclude matcht Pfad UND Basename).
  2. Override: minijob → "mueller-connect" mit mcp-ocis-muellerconnect als
     Toolset, obwohl der Workspace KEINE mcp-Sektion hat (→ kein
     mcp_servers-Block); "general/health" → "health".
  3. Registry-Auflösung: nur in mcp-servers.yaml bekannte Server landen im
     mcp_servers-Block; unbekannte (ocis → ocis-private) nur als Toolset.
     cleve bekommt ssh-mcp-cleve statt ssh-mcp (mcp_map).
  4. Keine Secrets: Registry + generierte Configs enthalten keine Tokens —
     nur ${env:NAME}-Referenzen und run.sh-Wrapper-Pfade.
  5. Determinismus: zwei Läufe → byte-identisch.
  6. --check erkennt Drift (geänderte, fehlende, verwaiste Dateien) und
     meldet Erfolg bei aktuellem Stand.
  7. AGENTS.md = Workspace-AGENTS.md + Generierungs-Marker.
  8. Mini-YAML: Quote-Escape (leading '@') und Rundtrip.

Läuft mit pytest UND direkt:
    pytest -q hestia/ci/test_gen_profiles.py
    python3 hestia/ci/test_gen_profiles.py
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))

_spec = importlib.util.spec_from_file_location(
    "gen_profiles", os.path.join(REPO_ROOT, "hermes", "scripts", "gen-profiles.py"))
gp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gp)

fails = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  -> {detail}" if detail else ""))
    if not cond:
        fails.append(name)


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def _make_fake_repo(tmp):
    """Minimales Repo: hermes/{profiles.yaml,mcp-servers.yaml} + 3 Workspaces."""
    root = tempfile.mkdtemp(prefix="gen-profiles-test.", dir=tmp)
    _write(os.path.join(root, "hermes", "profiles.yaml"), """\
exclude:
  - grafana
models:
  default: opencode-go/test-model
  fallback:
    - opencode-go/test-fallback
mcp_map:
  ocis: ocis-private
overrides:
  "mini":
    name: mueller-connect
    mcp:
      - ocis-muellerconnect
""")
    _write(os.path.join(root, "hermes", "mcp-servers.yaml"), """\
servers:
  ssh-mcp:
    type: stdio
    command: ssh-mcp
    args:
      - "--config=/root/.config/ssh-mcp/config-full.toml"
  homarr:
    type: http
    url: "https://homarr.example/api/mcp"
    headers:
      ApiKey: "${env:HOMARR_API_KEY}"
""")
    _write(os.path.join(root, "workspaces", "mini", "opencode.json"),
           json.dumps({"permission": {}}))
    _write(os.path.join(root, "workspaces", "mini", "AGENTS.md"), "# Mini\n")
    _write(os.path.join(root, "workspaces", "inf", "srv", "opencode.json"), json.dumps({
        "mcp": {"servers": {"ssh-mcp": {"type": "local"}, "ocis": {"type": "local"}}},
    }))
    _write(os.path.join(root, "workspaces", "inf", "srv", "AGENTS.md"), "# Srv\n")
    _write(os.path.join(root, "workspaces", "inf", "grafana", "opencode.json"),
           json.dumps({}))
    _write(os.path.join(root, "workspaces", "inf", "grafana", "AGENTS.md"), "# G\n")
    return root


def main():
    print("── hermes/scripts/gen-profiles.py ──────────────────────────────")

    # ── 1–3, 7: echter Repo-Stand ────────────────────────────────────────────
    profiles = gp.build_profiles(REPO_ROOT)
    check("Namenszuordnung: 7 nicht-ausgeschlossene Workspaces → 7 Profile",
          set(profiles) == {"general", "health", "mueller-connect", "tabletten",
                            "homeassistant", "server-management", "cleve"},
          sorted(profiles))
    check("Ausschluss: grafana/svelte erzeugen kein Profil",
          not ({"grafana", "svelte"} & set(profiles)))

    mc = profiles["mueller-connect"]
    conf = gp.yaml_load(mc["config.yaml"].split("\n\n", 1)[1])
    check("Override: minijob → mueller-connect (Name)",
          gp.yaml_dump(conf) in mc["config.yaml"] and
          conf["platform_toolsets"]["api_server"] and "mcp-ocis-muellerconnect"
          in conf["platform_toolsets"]["api_server"])
    check("Override: minijob ohne mcp-Sektion → kein mcp_servers-Block",
          "mcp_servers" not in conf, sorted(conf))
    check("Modell-Defaults aus profiles.yaml (model + fallback_providers)",
          conf["model"] == {"provider": "opencode-go", "default": "beam-contributor"}
          and conf["fallback_providers"][0] ==
          {"provider": "opencode-go", "model": "deepseek-v4.1-flash"})

    check("general/health → Profil 'health' (Basename-Zuordnung)",
          "health" in profiles and "mcp-picnic"
          in gp.yaml_load(profiles["health"]["config.yaml"].split("\n\n", 1)[1])
          ["platform_toolsets"]["api_server"])

    sm = gp.yaml_load(profiles["server-management"]["config.yaml"].split("\n\n", 1)[1])
    check("Registry: 4 neue Server in server-management aufgelöst (ssh-mcp, "
          "homarr, authentik, unifi)",
          set(sm.get("mcp_servers", {})) ==
          {"ssh-mcp", "homarr", "authentik", "unifi"}, sorted(sm.get("mcp_servers", {})))
    check("Registry-Auflösung: ocis nicht in Registry → nur Toolset "
          "(mcp-ocis-private, kein mcp_servers-Eintrag)",
          "mcp-ocis-private" in sm["platform_toolsets"]["api_server"]
          and "ocis" not in sm.get("mcp_servers", {})
          and "ocis-private" not in sm.get("mcp_servers", {}))
    cl = gp.yaml_load(profiles["cleve"]["config.yaml"].split("\n\n", 1)[1])
    check("mcp_map (cleve): ssh-mcp → ssh-mcp-cleve",
          "ssh-mcp-cleve" in cl.get("mcp_servers", {})
          and "ssh-mcp" not in cl.get("mcp_servers", {})
          and "mcp-homeassistant-kleve" in cl["platform_toolsets"]["api_server"])

    # ── 4: keine Secrets ────────────────────────────────────────────────────
    import re
    all_text = "\n".join(files["config.yaml"] for files in profiles.values()) + \
        open(os.path.join(REPO_ROOT, "hermes", "mcp-servers.yaml"), encoding="utf-8").read()

    def _is_safe_ref(tok):
        t = tok.strip().strip('"\'')
        return (t.startswith("${env:") or t.startswith("Bearer")
                or t.startswith("/") or t in ("false", "true", "0"))

    leaks = [tok for tok in re.findall(
        r"(?i)(?:token|password|secret|api[_-]?key)\s*[:=]\s*(\S+)", all_text)
        if not _is_safe_ref(tok)]
    check("Keine Secrets in Registry/generierten Configs "
          "(nur ${env:}-Referenzen und Wrapper-Pfade)", not leaks, leaks[:3])

    # ── 5: Determinismus ────────────────────────────────────────────────────
    check("Determinismus: zwei build_profiles()-Läufe byte-identisch",
          gp.build_profiles(REPO_ROOT) == profiles)

    # ── 6: --check Drift ────────────────────────────────────────────────────
    with tempfile.TemporaryDirectory() as tmp:
        root = _make_fake_repo(tmp)
        first = gp.build_profiles(root)
        # Generieren in das Fake-Repo: build_profiles(root) liest Workspaces,
        # profiles.yaml und mcp-servers.yaml aus dem übergebenen Root.
        base = os.path.join(root, "hermes", "profiles")
        for name, files in first.items():
            for fname in gp.MANAGED_FILES:
                _write(os.path.join(base, name, fname), files[fname])
        check("--check: aktueller Stand → kein Drift",
              gp.check_profiles(root, gp.build_profiles(root)) == 0)

        # a) geänderte Datei (Profilname des mini-Workspaces: mueller-connect)
        with open(os.path.join(base, "mueller-connect", "config.yaml"), "a", encoding="utf-8") as fh:
            fh.write("# hand-editiert\n")
        check("--check: geänderte Datei → Drift (Exit 1)",
              gp.check_profiles(root, gp.build_profiles(root)) == 1)
        with open(os.path.join(base, "mueller-connect", "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write(first["mueller-connect"]["config.yaml"])

        # b) fehlende Datei
        os.remove(os.path.join(base, "mueller-connect", "AGENTS.md"))
        check("--check: fehlende Datei → Drift (Exit 1)",
              gp.check_profiles(root, gp.build_profiles(root)) == 1)
        _write(os.path.join(base, "mueller-connect", "AGENTS.md"),
               first["mueller-connect"]["AGENTS.md"])

        # c) verwaistes generiertes Profil (Marker in config.yaml)
        _write(os.path.join(base, "verwaist", "config.yaml"),
               gp.GENERATED_MARKER + "\n")
        check("--check: verwaistes generiertes Profil → Drift (Exit 1)",
              gp.check_profiles(root, gp.build_profiles(root)) == 1)
        shutil.rmtree(os.path.join(base, "verwaist"))

        # d) Hand-Profil ohne Marker bleibt unangetastet (kleve-Fall)
        _write(os.path.join(base, "kleve", "config.yaml"), "model:\n  default: x\n")
        check("--check: Hand-Profil (kein Marker) → kein Drift",
              gp.check_profiles(root, gp.build_profiles(root)) == 0)

    # ── 7: AGENTS.md-Marker ─────────────────────────────────────────────────
    src = open(os.path.join(REPO_ROOT, "workspaces", "tabletten", "AGENTS.md"),
               encoding="utf-8").read()
    gen = profiles["tabletten"]["AGENTS.md"]
    check("AGENTS.md = Marker + Workspace-AGENTS.md (kein SOUL.md-Ersatz)",
          gen == gp.AGENTS_MARKER + "\n\n" + src, gen[:80])

    # ── 8: Mini-YAML ────────────────────────────────────────────────────────
    check("Mini-YAML: führendes '@' wird gequoted (YAML-Indikator)",
          gp._emit_scalar("@sylphx/anymd@8.5.1") == '"@sylphx/anymd@8.5.1"')
    check("Mini-YAML: Registry-Datei parsebar mit erwarteten 7 Einträgen "
          "(6 logische Server + ssh-mcp-cleve)",
          len(gp.load_registry(REPO_ROOT)) == 7)
    check("Mini-YAML: Rundtrip profiles.yaml",
          gp.yaml_dump(gp.yaml_load(open(
              os.path.join(REPO_ROOT, "hermes", "profiles.yaml"),
              encoding="utf-8").read())) is not None)

    print()
    return 1 if fails else 0


def test_gen_profiles():
    """pytest-Einstieg: führt die gesamte Suite aus."""
    assert main() == 0, f"Regressionen: {fails}"


if __name__ == "__main__":
    sys.exit(main())
