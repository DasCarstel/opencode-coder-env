#!/usr/bin/env python3
"""Generiert Hermes-Profile aus den OpenCode-Workspaces.

Quellen (Repo-Wurzel):
  - hermes/profiles.yaml      Ableitungsregeln (exclude/models/mcp_map/overrides)
  - hermes/mcp-servers.yaml   MCP-Registry (Struktur der MCP-Server)
  - workspaces/*/opencode.json + workspaces/*/AGENTS.md

Erzeugt (nur in hermes/profiles/, niemals in der SOT):
  - hermes/profiles/<name>/config.yaml  — Marker + Modell/Fallback,
    mcp_servers (nur Registry-Server), platform_toolsets.api_server
  - hermes/profiles/<name>/AGENTS.md    — Marker + Kopie der Workspace-AGENTS.md
    (kein SOUL.md-Ersatz — die Persona bleibt manuell)

Bestands-MCP-Server (super-productivity, homeassistant, ocis-private,
ocis-muellerconnect, notion, yazio, picnic, opengym) stehen in der Registry
und werden pro Profil aufgelöst — nur die Server, die der Workspace laut
opencode.json/profiles.yaml braucht. bons, spotify und google-calendar
stehen bewusst NICHT in der Registry (kein generiertes Profil braucht sie)
und erscheinen daher — falls referenziert — nur als mcp-<name>-Toolset auf
dem api_server.

Die ${env:…}-Platzhalter der Registry werden pro Profil über die env_map
aus profiles.yaml auf die tatsächlichen .env-Variablennamen abgebildet
(oCIS-Fall: Env-KEYS OCIS_MCP_APP_TOKEN_USER/_VALUE bleiben unverändert,
die Werte zeigen auf OCIS_<scope>_USER/_TOKEN) und im Config-Header
dokumentiert.

Aufruf:
    python3 hermes/scripts/gen-profiles.py          # (neu) generieren
    python3 hermes/scripts/gen-profiles.py --check  # Drift prüfen (Exit 1 bei Abweichung)

Reine stdlib — der CI-Runner hat keine YAML-Bibliothek; die beiden
Registry-Dateien werden mit einem Mini-YAML-Parser gelesen (Maps, Listen,
Quoting, '@'-beginnende Werte, Kommentare).

Das handgepflegte Profil hermes/profiles/kleve wird NIEMALS geschrieben oder
als verwaist gemeldet: die Verwaist-Erkennung läuft ausschließlich über den
Generierungs-Marker in config.yaml.
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

GENERATED_MARKER = (
    "# GENERIERT von hermes/scripts/gen-profiles.py "
    "— Änderungen werden beim nächsten Lauf überschrieben"
)
AGENTS_MARKER = (
    "<!-- GENERIERT von hermes/scripts/gen-profiles.py "
    "— Änderungen werden beim nächsten Lauf überschrieben -->"
)
MANAGED_FILES = ("config.yaml", "AGENTS.md")

# Eingebaute Toolsets, die hinter die mcp-*-Toolsets an den api_server
# angehängt werden (analog SOT .opencode/hestia-hermes.jsonc).
TOOLSET_TAIL = ["memory", "skills", "terminal", "vision", "web", "delegation"]

DEFAULT_MODEL = "opencode-go/beam-contributor"


# ── Mini-YAML (Lesen) ─────────────────────────────────────────────────────────

def _strip_comment(line):
    """Kommentar ab ' #' (außerhalb von Quotes) abschneiden."""
    out = []
    quote = None
    i = 0
    n = len(line)
    while i < n:
        c = line[i]
        if quote == '"':
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(line[i + 1])
                i += 2
                continue
            if c == '"':
                quote = None
            i += 1
            continue
        if quote == "'":
            out.append(c)
            if c == "'":
                if i + 1 < n and line[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
            out.append(c)
            i += 1
            continue
        if c == "#" and (not out or out[-1] in " \t"):
            break
        out.append(c)
        i += 1
    return "".join(out).rstrip()


def _unquote(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return re.sub(r"\\(.)", r"\1", s[1:-1])
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _scalar(s):
    s = _unquote(s)
    if s.lower() in ("true", "false"):
        return s.lower() == "true"
    return s


def yaml_load(text):
    """Minimaler YAML-Reader: Maps, Listen (Skalare), Quoting, Kommentare."""
    lines = []
    for raw in text.splitlines():
        stripped = _strip_comment(raw)
        if stripped.strip():
            lines.append(stripped)
    if not lines:
        return {}
    pos = [0]

    def indent_of(line):
        return len(line) - len(line.lstrip(" "))

    def parse_list(indent):
        seq = []
        while pos[0] < len(lines):
            line = lines[pos[0]]
            if indent_of(line) != indent or not line.strip().startswith("- "):
                break
            body = line.strip()[2:]
            pos[0] += 1
            if not body:
                # "-" allein → verschachtelter Block folgt
                if pos[0] < len(lines) and indent_of(lines[pos[0]]) > indent:
                    nxt = lines[pos[0]]
                    seq.append(parse_list(indent_of(nxt)) if nxt.strip().startswith("- ")
                               else parse_map(indent_of(nxt)))
                else:
                    seq.append(None)
                continue
            # Map-Item ("- provider: x" + Fortsetzungspaar tiefer)?
            key, sep, rest = body.partition(":")
            if sep and body[0] not in "\"'" and (rest.startswith(" ") or rest == ""):
                item = {_unquote(key): _scalar(rest.strip()) if rest.strip() else None}
                while pos[0] < len(lines) and indent_of(lines[pos[0]]) > indent:
                    cont = lines[pos[0]].strip()
                    ckey, csep, crest = cont.partition(":")
                    if not csep:
                        raise ValueError(f"Keine Map-Zeile: {lines[pos[0]]!r}")
                    pos[0] += 1
                    item[_unquote(ckey)] = _scalar(crest.strip()) if crest.strip() else None
                seq.append(item)
            else:
                seq.append(_scalar(body))
        return seq

    def parse_map(indent):
        mapping = {}
        while pos[0] < len(lines):
            line = lines[pos[0]]
            ind = indent_of(line)
            if ind < indent:
                break
            body = line.strip()
            if body.startswith("- "):
                raise ValueError(f"Unerwarteter Listeneintrag auf Map-Ebene: {line!r}")
            key, sep, rest = body.partition(":")
            if not sep:
                raise ValueError(f"Keine Map-Zeile: {line!r}")
            pos[0] += 1
            key = _unquote(key)
            rest = rest.strip()
            if rest:
                mapping[key] = _scalar(rest)
                continue
            if pos[0] >= len(lines):
                mapping[key] = None
                continue
            nxt = lines[pos[0]]
            nind = indent_of(nxt)
            if nind > indent:
                mapping[key] = parse_list(nind) if nxt.strip().startswith("- ") else parse_map(nind)
            elif nind == indent and nxt.strip().startswith("- "):
                # Liste auf gleicher Einrückung wie der Schlüssel
                mapping[key] = parse_list(indent)
            else:
                mapping[key] = None
        return mapping

    first = lines[0]
    return parse_list(indent_of(first)) if first.strip().startswith("- ") else parse_map(indent_of(first))


# ── Mini-YAML (Schreiben, deterministisch) ────────────────────────────────────

_PLAIN_UNSAFE_START = "@#&*!|>%?*'\"`{}[],-:"
_BOOL_RE = re.compile(r"(?i)^(true|false|null|yes|no|on|off|~)$")
_NUM_RE = re.compile(r"^[+-]?(\d[\d_]*(\.\d*)?([eE][+-]?\d+)?|\.\d+([eE][+-]?\d+)?)$")
_FLOAT_RE = re.compile(r"^-?\d+\.\d+([eE][+-]?\d+)?$")


def _plain_ok(s):
    if s == "" or s != s.strip():
        return False
    if s[0] in _PLAIN_UNSAFE_START:
        return False
    if ":" in s or " #" in s or any(c in s for c in "\n\t\r"):
        return False
    if s.endswith("#"):
        return False
    if _BOOL_RE.match(s) or _NUM_RE.match(s):
        return False
    return True


def _emit_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    s = str(value)
    if _plain_ok(s):
        return s
    if _FLOAT_RE.match(s):
        # Gleitkomma-Strings (z. B. connect_timeout "20.0" aus der Registry —
        # im Mini-Reader als String gelesen) als YAML-Zahl ausgeben, damit der
        # Typ der Live-Definition (float) erhalten bleibt. Int-ähnliche
        # Strings ("1") bleiben quoted und damit Strings.
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def yaml_dump(obj, indent=0):
    """Deterministischer YAML-Writer (Maps/Listen/Skalare)."""
    pad = "  " * indent
    if isinstance(obj, dict):
        if not obj:
            return pad + "{}\n"
        parts = []
        for key, value in obj.items():
            ks = _emit_scalar(key)
            if isinstance(value, (dict, list)) and value:
                parts.append(pad + ks + ":\n" + yaml_dump(value, indent + 1))
            else:
                parts.append(pad + ks + ": " + _emit_scalar(value) + "\n")
        return "".join(parts)
    if isinstance(obj, list):
        if not obj:
            return pad + "[]\n"
        parts = []
        for item in obj:
            if isinstance(item, dict) and item:
                first = True
                for key, value in item.items():
                    ks = _emit_scalar(key)
                    if first:
                        parts.append(pad + "- " + ks + ": " + _emit_scalar(value) + "\n")
                        first = False
                    else:
                        parts.append(pad + "  " + ks + ": " + _emit_scalar(value) + "\n")
            elif isinstance(item, (dict, list)):
                parts.append(pad + "-\n" + yaml_dump(item, indent + 1))
            else:
                parts.append(pad + "- " + _emit_scalar(item) + "\n")
        return "".join(parts)
    return pad + _emit_scalar(obj) + "\n"


# ── Registry ──────────────────────────────────────────────────────────────────

def load_registry(repo_root=REPO_ROOT):
    """hermes/mcp-servers.yaml → dict 'servers' (Name → Eintrag)."""
    path = os.path.join(repo_root, "hermes", "mcp-servers.yaml")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"MCP-Registry fehlt: {path}")
    with open(path, encoding="utf-8") as fh:
        data = yaml_load(fh.read())
    servers = data.get("servers") if isinstance(data, dict) else None
    if not isinstance(servers, dict) or not servers:
        raise ValueError(f"MCP-Registry ohne 'servers'-Map: {path}")
    return servers


# ── Workspace-Erkennung / Overrides ──────────────────────────────────────────

def _match_token(token, ws_rel, parts):
    """Exclude/Override-Key: matcht relativen Pfad UND Basename."""
    if os.sep in token:
        return token == ws_rel or ws_rel.startswith(token + os.sep)
    return token in parts


def _excluded(exclude, ws_rel, parts):
    for token in exclude or []:
        if _match_token(str(token), ws_rel, parts):
            return True
    return False


def _find_key(rules, ws_rel, parts):
    for key, value in (rules or {}).items():
        if _match_token(str(key), ws_rel, parts):
            return value
    return None


def _split_model(spec, model_key="model"):
    provider, _, model = str(spec).partition("/")
    return {"provider": provider, model_key: model or provider}


def _copy_entry(value):
    """Tiefkopie eines Registry-Eintrags (nur dict/list/str/bool/float)."""
    if isinstance(value, dict):
        return {k: _copy_entry(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy_entry(v) for v in value]
    return value


_ENV_REF_RE = re.compile(r"^\$\{env:([^}]+)\}$")


def _apply_env_map(entry, mapping):
    """Setzt ${env:…}-Werte in env gemäß profiles.yaml env_map.

    mapping: Env-KEY der Server-Definition → Variablenname im Profil-.env.
    Für jeden abgebildeten KEY wird der Wert auf den Platzhalter
    "${env:<Mapping-Ziel>}" gesetzt (identisch zur Registry, wenn die
    Registry bereits den .env-Namen referenziert). Env-KEYS und alle
    übrigen Felder bleiben unverändert — der Merge in die Live-config.yaml
    bleibt semantisch identisch. Rückgabe: Liste der Abbildungen
    [(Env-KEY, .env-Variable)] für die Header-Dokumentation.
    """
    if not mapping:
        return []
    env = entry.get("env")
    if not isinstance(env, dict):
        return []
    applied = []
    for key in list(env):
        source = mapping.get(key)
        if not source:
            continue
        env[key] = "${env:" + str(source) + "}"
        applied.append((key, str(source)))
    return applied


_ENV_REF_RE = re.compile(r"^\$\{env:([^}]+)\}$")


def build_profiles(repo_root=REPO_ROOT):
    """dict Profilname → {'config.yaml': text, 'AGENTS.md': text} (deterministisch)."""
    rules_path = os.path.join(repo_root, "hermes", "profiles.yaml")
    if not os.path.isfile(rules_path):
        raise FileNotFoundError(f"Ableitungsregeln fehlen: {rules_path}")
    with open(rules_path, encoding="utf-8") as fh:
        rules = yaml_load(fh.read())
    registry = load_registry(repo_root)
    exclude = rules.get("exclude") or []
    models = rules.get("models") or {}
    default_model = models.get("default") or DEFAULT_MODEL
    fallback = [_split_model(m) for m in (models.get("fallback") or [])]
    global_map = dict(rules.get("mcp_map") or {})
    env_map_rules = rules.get("env_map") or {}
    overrides = rules.get("overrides") or {}

    ws_root = os.path.join(repo_root, "workspaces")
    if not os.path.isdir(ws_root):
        raise FileNotFoundError(f"Workspaces fehlen: {ws_root}")
    found = []
    for dirpath, dirnames, filenames in os.walk(ws_root):
        dirnames.sort()
        if "opencode.json" in filenames:
            ws_rel = os.path.relpath(dirpath, ws_root)
            found.append((ws_rel, dirpath))
    found.sort()

    profiles = {}
    for ws_rel, path in found:
        parts = ws_rel.split(os.sep)
        if _excluded(exclude, ws_rel, parts):
            continue
        override = _find_key(overrides, ws_rel, parts)
        if not isinstance(override, dict):
            override = {}
        name = override.get("name") or parts[-1]

        with open(os.path.join(path, "opencode.json"), encoding="utf-8") as fh:
            oc = json.load(fh)
        server_names = list(((oc.get("mcp") or {}).get("servers")) or {})
        if override.get("mcp"):
            server_names = list(override["mcp"])

        cmap = dict(global_map)
        cmap.update(override.get("mcp_map") or {})

        mcp_servers = {}
        toolsets = []
        env_map_used = {}  # Server → [(Env-KEY, .env-Variable)] — Header-Doku
        for server in server_names:
            resolved = cmap.get(server, server)
            if resolved in registry:
                entry = _copy_entry(registry[resolved])
                applied = _apply_env_map(
                    entry, env_map_rules.get(resolved) or {})
                mcp_servers[resolved] = entry
                if applied:
                    env_map_used[resolved] = applied
            ts = "mcp-" + resolved
            if ts not in toolsets:
                toolsets.append(ts)
        toolsets.extend(TOOLSET_TAIL)

        # Skills des Workspaces — dokumentiert im Header. Bewusst KEIN
        # skills-Schlüssel in der generierten Config: die Hermes-'skills'-
        # Sektion kennt nur disabled (hestia/backend/hermes.py
        # _validate_skills), und die Workspace-Listen sind Enable-Pfade.
        skills = []
        for entry in oc.get("skills") or []:
            base = os.path.basename(str(entry).rstrip("/\\"))
            if base and base not in skills:
                skills.append(base)

        conf = {
            "model": _split_model(default_model, "default"),
            "fallback_providers": fallback,
        }
        if mcp_servers:
            conf["mcp_servers"] = mcp_servers
        conf["platform_toolsets"] = {"api_server": toolsets}

        header_lines = [
            GENERATED_MARKER,
            f"# Quelle: workspaces/{ws_rel} (opencode.json + AGENTS.md) "
            "+ hermes/mcp-servers.yaml + hermes/profiles.yaml",
            "# Skills des Workspaces (Enable-Pfade; Hermes-'skills' kennt nur "
            "'disabled', daher hier nur dokumentiert): "
            + (", ".join(skills) if skills else "(keine)"),
        ]
        if env_map_used:
            header_lines.append(
                "# Env-Abbildung (Server-Env-KEY → .env-Variable): "
                + "; ".join(
                    srv + ": " + ", ".join(key + " ← " + name
                                           for key, name in pairs)
                    for srv, pairs in env_map_used.items()))
        config_text = "\n".join(header_lines) + "\n\n" + yaml_dump(conf)

        agents_path = os.path.join(path, "AGENTS.md")
        if not os.path.isfile(agents_path):
            raise FileNotFoundError(f"Workspace-AGENTS.md fehlt: {agents_path}")
        with open(agents_path, encoding="utf-8") as fh:
            agents_text = AGENTS_MARKER + "\n\n" + fh.read()

        profiles[name] = {"config.yaml": config_text, "AGENTS.md": agents_text}
    return profiles


# ── Schreiben / --check ───────────────────────────────────────────────────────

def write_profiles(repo_root=REPO_ROOT, profiles=None):
    profiles = profiles if profiles is not None else build_profiles(repo_root)
    base = os.path.join(repo_root, "hermes", "profiles")
    for name, files in sorted(profiles.items()):
        for fname in MANAGED_FILES:
            dst = os.path.join(base, name, fname)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "w", encoding="utf-8", newline="") as fh:
                fh.write(files[fname])
        print(f"✓ Profil geschrieben: hermes/profiles/{name}/")
    print(f"→ {len(profiles)} Profile (Hand-Profile wie kleve unangetastet)")


def _diff(want, have, path):
    import difflib
    want_lines = want.encode("utf-8").decode("utf-8").splitlines(keepends=True)
    have_lines = have.decode("utf-8").splitlines(keepends=True)
    return "".join(difflib.unified_diff(
        have_lines, want_lines, fromfile=path, tofile=path + " (generiert)"))


def check_profiles(repo_root=REPO_ROOT, profiles=None):
    """0 = aktuell, 1 = Drift (geändert/fehlend/verwaist) — mit Unified-Diff."""
    profiles = profiles if profiles is not None else build_profiles(repo_root)
    base = os.path.join(repo_root, "hermes", "profiles")
    problems = []
    tmp = tempfile.mkdtemp(prefix="gen-profiles-check.")
    try:
        for name, files in sorted(profiles.items()):
            for fname in MANAGED_FILES:
                want = files[fname].encode("utf-8")
                rel = f"hermes/profiles/{name}/{fname}"
                dst = os.path.join(tmp, name, fname)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "w", encoding="utf-8", newline="") as fh:
                    fh.write(files[fname])
                existing = os.path.join(base, name, fname)
                if not os.path.isfile(existing):
                    problems.append(f"FEHLT:    {rel}")
                    continue
                with open(existing, "rb") as fh:
                    have = fh.read()
                if have != want:
                    problems.append(f"GEÄNDERT: {rel}")
                    problems.append(_diff(files[fname], have, rel))
        # Verwaiste generierte Profile — NUR am Marker erkennbar. Hand-
        # gepflegte Profile (z. B. kleve, kein Marker) bleiben unangetastet.
        if os.path.isdir(base):
            for entry in sorted(os.listdir(base)):
                if entry in profiles:
                    continue
                cfg = os.path.join(base, entry, "config.yaml")
                if not os.path.isfile(cfg):
                    continue
                with open(cfg, encoding="utf-8") as fh:
                    first = fh.readline().rstrip("\r\n")
                if first == GENERATED_MARKER:
                    problems.append(
                        f"VERWAIST: hermes/profiles/{entry} "
                        "(Generierungs-Marker, aber kein Workspace mehr)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f"✗ gen-profiles --check: {len(problems)} Drift-Problem(e) "
              "— 'python3 hermes/scripts/gen-profiles.py' ausführen",
              file=sys.stderr)
        return 1
    print("✓ gen-profiles --check: alle generierten Profile sind aktuell "
          f"({len(profiles)} Profile; Hand-Profile ignoriert)")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generiert Hermes-Profile aus den OpenCode-Workspaces.")
    parser.add_argument("--check", action="store_true",
                        help="nur prüfen (byte-genau); Exit 1 bei Drift")
    args = parser.parse_args(argv)
    profiles = build_profiles(REPO_ROOT)
    if args.check:
        return check_profiles(REPO_ROOT, profiles)
    write_profiles(REPO_ROOT, profiles)
    return 0


if __name__ == "__main__":
    sys.exit(main())
