#!/usr/bin/env python3
"""oc-dispatch.py - idempotenter OpenCode-Dispatch fuer Hermes.

Problem (12.10.2026): Der Agent legte per curl eine OpenCode-Session an und
stuerzte danach ab (Antwort-Parsing). Er retryte und erzeugte dabei 3 Sessions,
2 davon leer. Ursache: "Session anlegen" war ein frei wiederholbarer Einzelaufruf
und damit nicht idempotent.

Loesung: Dieses Skript kapselt "Session anlegen + Prompt feuern" als EINE
retry-sichere Operation. Es wird NIE vom Modell selbst geschrieben, nur aufgerufen.

Garantien:
  * Pro (Verzeichnis, Auftragstext) existiert hoechstens EINE Session.
  * Die Session-ID wird sofort nach dem Anlegen persistiert - noch BEVOR der
    Prompt gefeuert wird. Bricht der Prozess danach ab, adoptiert der naechste
    Aufruf die vorhandene Session statt eine neue anzulegen.
  * Selbst wenn die Persistierung komplett verloren ging, sucht das Skript eine
    vorhandene Session mit gleichem Titel + Verzeichnis (Zeitfenster
    --recover-minutes) und adoptiert sie ("healing").
  * Ein zweiter Aufruf feuert den Prompt NICHT erneut (--force-prompt erzwingt).
    Er fragt dafuer den Server ab, ob die Session schon eine User-Nachricht hat -
    das greift auch, wenn die Registry dazwischen verloren ging.
  * --sid <sid> pinnt eine bestehende Session fuer die Fortsetzung. Damit wird
    unabhaengig von Titel, Zeitstempel und Registry garantiert genau diese
    Session verwendet.

Aufruf:
  /opt/hermes/.venv/bin/python /opt/data/bin/oc-dispatch.py \
      --dir /home/carstenmueller2002/opencode-coder-env/workspaces/infrastructure/server-management \
      --title "H: Kurztitel 20261013-1930" \
      --task-file /tmp/auftrag.txt

  ... oder --text "..." als Auftrag, oder Auftrag via stdin:
  printf '%s' "$AUFTRAG" | oc-dispatch.py --dir ... --title ...

  Antwort abholen (ohne Versand):
  oc-dispatch.py --collect <session-id>

Optionen:
  --agent fast|medium|heavy
                        Hestia-Tier, dessen Modell uebernommen wird (Default
                        medium). Das Modell wird beim Agenten gelesen, nicht hier
                        festgelegt - Panel-Aenderungen ziehen damit automatisch mit.
  --model provider/model[#variant]
                        Explizites Modell; ueberschreibt --agent.
  --force-prompt        Prompt erneut feuern (z.B. Fortsetzung), auch wenn erledigt
  --profile NAME        Profil-Verzeichnis-Sperre: erlaubte Directories
                        kommen aus dispatch.allowed_directories der
                        Profil-Config (default: /opt/data/config.yaml,
                        sonst /opt/data/profiles/<name>/config.yaml).
                        Default: Ableitung aus HERMES_PROFILE/
                        HERMES_PROFILE_NAME/HERMES_HOME.
  --dry-run             Nur Status zeigen, nichts aendern
  --recover-minutes N   Ad-hoc-/Healing-Fenster in Minuten (Default 30, 0 = aus)
  --wait SECONDS        Nach PROMPT=sent (oder auf einer bereits gesendeten
                        Session) bis zu SECONDS Sekunden auf das Turn-Ende und
                        die Antwort warten (Poll alle 5 s, Default 0 = aus).
                        Waehrend Tool-Calls erscheinende Zwischentexte sind
                        keine Antwort; es wird auf type=idle gewartet.
                        Exit 0: Antwort da (ANSWER-Block); Exit 4: Wartefrist
                        abgelaufen (STATUS=waiting); Exit 5: Rueckfrage/
                        Formular offen (FORM=/FRAGE=); Exit 2: keine Antwort
                        beim Send/Warten (z.B. Turn beendet ohne Text).
  --collect SID         Letzte vollstaendige Assistant-Antwort der Session SID
                        abholen (kein Versand; --dir/--title nicht noetig).
                        Exit 0: Antwort im ANSWER-Block; Exit 1: Session fehlt
                        oder keine Antwort.
  --json                Ausgabe als JSON

Ausgabe (immer maschinenlesbar auf stdout):
  SID=<session-id>
  STATUS=new|adopted|reused
  PROMPT=sent|skipped|failed
  TITLE=<titel>
  DIRECTORY=<verzeichnis>

Bei --wait bzw. --collect folgt auf die Standard-Ausgabe (bzw. SID=) der
Antwort-Block:
  ANSWER_BEGIN
  <Antworttext unveraendert>
  ANSWER_END
  ANSWER_CHARS=<zeichen>

Wichtig: Ein erneuter Aufruf mit demselben Auftrag ist GEFAHRLOS. Er erzeugt
keine zweite Session.
"""

import argparse
import base64
import errno
import fcntl
import hashlib
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request

ENV_FILE = "/opt/data/.env"
STATE_DIR = "/opt/data/state/oc-dispatch"
REGISTRY = os.path.join(STATE_DIR, "registry.json")
LOCKFILE = os.path.join(STATE_DIR, "lock")
PASSWORD_VAR = "OPENCODE_SERVER_PASSWORD"
DEFAULT_HERMES_HOME = "/opt/data"
# Workspace-Root im OpenCode-Container. Eintraege in dispatch.
# allowed_directories sind Namen relativ zu diesem Pfad (oder absolute
# Pfade, die mit "/" beginnen). Ueber OC_INFRA_WORKSPACES ueberschreibbar.
OC_INFRA_WORKSPACES = (os.environ.get("OC_INFRA_WORKSPACES")
    or "/home/carstenmueller2002/opencode-coder-env/workspaces/infrastructure").rstrip("/")
PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

TIMESTAMP_SUFFIX = re.compile(r"\s*\d{8}-\d{4}\s*$")


# Workspace-Routing: Welcher OpenCode-Server bedient welches --dir?
# Der General-Container (coder-carstenmueller2002-general) betreibt einen
# eigenen OpenCode-Server und haengt am isolierten Bridge-Netz "coder-gen".
# Das Mapping ist eine simple Liste von (Pfad-Suffix unter _OC_REPO_ROOT, URL)
# - neue Workspaces einfach als weitere Paare ergaenzen.
_OC_URL_GENERAL = "http://coder-carstenmueller2002-general:49374"
_OC_URL_DEFAULT = "http://coder-carstenmueller2002-infrastructure:49374"
_OC_REPO_ROOT = "/home/carstenmueller2002/opencode-coder-env"
_OC_URL_BY_DIR = (
    ("workspaces/general", _OC_URL_GENERAL),
    ("workspaces/tabletten", _OC_URL_GENERAL),
)


def oc_base_url_for_dir(directory):
    """Basis-URL des OpenCode-Servers fuer ein Workspace-Verzeichnis.

    Match auf dem realpath (aufgeloest, ohne abschliessende Slashes), damit
    ".." oder Trailing-Slashes das Mapping nicht brechen. Passt der Pfad in
    kein bekanntes Wurzelverzeichnis, gilt der Infrastructure-Server.
    OC_SERVER_URL gewinnt gegen das Mapping (fuer ALLE Verzeichnisse - das
    erlaubt Debugging und bleibt abwaertskompatibel); OPENCODE_BASE_URL
    bleibt als aeltere Override-Form erhalten.
    """
    override = os.environ.get("OC_SERVER_URL") or os.environ.get(
        "OPENCODE_BASE_URL"
    )
    if override:
        return override
    resolved = os.path.realpath((directory or "").rstrip("/"))
    if not resolved.startswith(_OC_REPO_ROOT + os.sep):
        return _OC_URL_DEFAULT
    suffix = resolved[len(_OC_REPO_ROOT) + 1:]
    for path_suffix, url in _OC_URL_BY_DIR:
        if suffix == path_suffix or suffix.startswith(path_suffix + os.sep):
            return url
    return _OC_URL_DEFAULT


def resolved_base_url(args):
    """--base-url > OC_SERVER_URL > Mapping aus --dir. Loggt den Override."""
    base_url = args.base_url or oc_base_url_for_dir(
        getattr(args, "directory", None)
    )
    if base_url == _OC_URL_GENERAL:
        log("INFO: General-Workspace -> coder-carstenmueller2002-general:49374")
    elif base_url != _OC_URL_DEFAULT:
        log("INFO: Endpoint-Override aktiv: %s" % base_url)
    return base_url

# Poll-Intervall fuer --wait (Sekunden).
POLL_INTERVAL = 5.0


class DispatchError(Exception):
    """Fehler, der dem Modell eine klare, retry-sichere Handlung vorgibt."""


class TimeoutDispatchError(DispatchError):
    """DispatchError durch Zeitueberschreitung eines API-Aufrufs."""


def log(msg):
    sys.stderr.write("[oc-dispatch] %s\n" % msg)


def load_password():
    """Liest das Serverpasswort. Wird niemals ausgegeben."""
    try:
        with open(ENV_FILE, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith(PASSWORD_VAR + "="):
                    value = line.split("=", 1)[1].strip()
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                        value = value[1:-1]
                    if value:
                        return value
    except OSError as exc:
        raise DispatchError("Kann %s nicht lesen: %s" % (ENV_FILE, exc))
    raise DispatchError(
        "%s enthaelt kein %s. Dispatch abgebrochen - es wurde KEINE Session angelegt."
        % (ENV_FILE, PASSWORD_VAR)
    )


def hermes_home():
    """HERMES_HOME des aufrufenden Prozesses (ohne Override: /opt/data)."""
    return (os.environ.get("HERMES_HOME") or "").rstrip("/") or DEFAULT_HERMES_HOME


def profile_home(profile):
    """Config-Lage eines Profils: default = /opt/data, sonst /opt/data/profiles/<name>."""
    if not profile or profile == "default":
        return DEFAULT_HERMES_HOME
    return os.path.join(DEFAULT_HERMES_HOME, "profiles", profile)


def resolve_profile(cli_profile):
    """Profil des Aufrufers bestimmen.

    Reihenfolge: CLI --profile > ENV (HERMES_PROFILE/HERMES_PROFILE_NAME,
    gleiche Konvention wie hermes_cli.profiles.current_profile_name) >
    Ableitung aus HERMES_HOME (wie get_active_profile_name: default-Home
    => "default", <root>/profiles/<name> => <name>). None, wenn nichts
    erkennbar ist - dann bleibt die Verzeichnis-Sperre bewusst AUS (nur
    WARNING), damit keine Konfigurationsluecke Dispatches blockiert.
    """
    cli = (cli_profile or "").strip().lower()
    if cli:
        return cli
    env = (os.environ.get("HERMES_PROFILE")
           or os.environ.get("HERMES_PROFILE_NAME") or "").strip().lower()
    if env:
        return env
    home = os.path.normpath(hermes_home())
    if home == os.path.normpath(DEFAULT_HERMES_HOME):
        return "default"
    if (os.path.basename(os.path.dirname(home)) == "profiles"
            and PROFILE_ID_RE.match(os.path.basename(home) or "")):
        return os.path.basename(home)
    return None


def _flow_list(raw):
    """'[a, b]' -> ['a', 'b'] (JSON ist eine YAML-Teilmenge)."""
    text = (raw or "").strip()
    if not (text.startswith("[") and text.endswith("]")):
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, list) else None


def read_dispatch_config(config_path):
    """dispatch.allowed_directories aus der Profil-Config lesen.

    Das venv traegt kein PyYAML, daher ein minimaler, konservativer Parser
    fuer genau die zwei Schreibweisen, die die Sektion setzt:

        dispatch:
          allowed_directories:
          - homeassistant
          - server-management

        dispatch:
          allowed_directories: [homeassistant, server-management]

    Rueckgabe: Liste von Strings, oder None wenn Sektion/Key fehlt.
    Keine Kommentare innerhalb der Liste, keine Schluessel nebeneinander
    auf einer Zeile - beides absichtlich nicht unterstuetzt.
    """
    try:
        with open(config_path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        raise DispatchError(
            "Profil-Config %s nicht lesbar (%s). Dispatch abgebrochen - "
            "es wurde KEINE Session angelegt." % (config_path, exc)
        )
    in_dispatch = False
    items = []
    key_indent = None
    for line in lines:
        if not in_dispatch:
            if line == "dispatch:":
                in_dispatch = True
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            break  # naechste Top-Level-Sektion
        if key_indent is None:
            match = re.match(r"allowed_directories\s*:\s*(.*)$", stripped)
            if match:
                value = match.group(1).strip()
                if value:
                    return _flow_list(value)
                key_indent = indent
            continue
        match = re.match(r"-\s*(\S.*)$", stripped)
        if match and indent >= key_indent:
            items.append(match.group(1).strip().strip("'\""))
        else:
            break
    return items or None


def enforce_profile_directory(profile, directory):
    """Harte Profil-Verzeichnis-Sperre (dispatch.allowed_directories).

    Eintraege in der Profil-Config sind Namen relativ zu
    OC_INFRA_WORKSPACES ($WS/infrastructure, z. B. "homeassistant") oder
    absolute Pfade (beginnen mit "/"). Erlaubt ist das Ziel-Verzeichnis
    exakt oder als Unterverzeichnis eines Eintrags. Fehlt der Config-Key,
    bleibt die Sperre AUS (Risiko-arme Einfuehrung, nur WARNING). Bei
    Verstoß: klare Ablehnung - niemals stilles Umleiten.

    Basis und Ziel werden vor dem Vergleich jeweils per os.path.realpath()
    normalisiert - damit sind "../"-Ausbrueche und Symlink-Umwege wirkungslos.
    """
    if not profile:
        log("WARNUNG: Profil nicht erkennbar (weder --profile noch "
            "HERMES_PROFILE/HERMES_PROFILE_NAME noch HERMES_HOME-Ableitung). "
            "Verzeichnis-Sperre ist AUS.")
        return
    config_path = os.path.join(profile_home(profile), "config.yaml")
    allowed = read_dispatch_config(config_path)
    if not allowed:
        log("WARNUNG: %s definiert kein dispatch.allowed_directories - "
            "Verzeichnis-Sperre ist AUS (Fallback-Verhalten)." % config_path)
        return
    bases = []
    for name in allowed:
        if not isinstance(name, str):
            continue
        raw = name.strip()
        if raw.startswith("/"):
            # Absoluter Eintrag: unverändert uebernehmen (erst startswith("/")
            # pruefen, dann erst ggf. Strip - sonst wuerde der Strip den
            # Absolutpfad-Zweig totlegen).
            path = raw
        else:
            path = raw.strip("/")
            if not path:
                continue
            if "/" in path:
                parent = os.path.dirname(OC_INFRA_WORKSPACES)
                path = parent + "/" + path
            else:
                path = OC_INFRA_WORKSPACES + "/" + path
        bases.append(os.path.realpath(path))
    bases = sorted(set(bases))
    target = os.path.realpath(directory)
    for base in bases:
        if target == base or target.startswith(base + "/"):
            return
    raise DispatchError(
        "PROFIL-SPERRE: Profil '%s' darf nicht nach '%s' dispatchen.\n"
        "  Erlaubt sind nur: %s\n"
        "  (Quelle: dispatch.allowed_directories in %s)\n"
        "  Dispatch abgebrochen - es wurde KEINE Session angelegt."
        % (profile, directory, (", ".join(bases) or "(leer)"), config_path)
    )


def sanitize_model(model):
    """Nur die von der API erlaubten Felder (Model.Ref: additionalProperties=false)."""
    if not isinstance(model, dict):
        return None
    clean = {"id": model.get("id"), "providerID": model.get("providerID")}
    if model.get("variant"):
        clean["variant"] = model["variant"]
    if not clean["id"] or not clean["providerID"]:
        return None
    return clean


def model_ref(model):
    """{providerID,id,variant} -> 'provider/id#variant' (nur fuer Logs)."""
    if not isinstance(model, dict):
        return "-"
    ref = "%s/%s" % (model.get("providerID") or "?", model.get("id") or "?")
    if model.get("variant"):
        ref += "#%s" % model["variant"]
    return ref


def models_equal(left, right):
    """id/providerID muessen exakt passen; variant nur, wenn beide gesetzt sind.

    Bewusst tolerant bei fehlender variant: die Variante ist Feinschliff, die
    Modell-Identitaet ist das Sicherheitskriterium. Eine fehlende Variante darf
    den Dispatch nicht blockieren.
    """
    left = sanitize_model(left)
    right = sanitize_model(right)
    if not left or not right:
        return False
    if left["id"] != right["id"] or left["providerID"] != right["providerID"]:
        return False
    left_variant, right_variant = left.get("variant"), right.get("variant")
    if left_variant and right_variant and left_variant != right_variant:
        return False
    return True


def parse_model_spec(spec):
    """'provider/modelID[#variant]' -> Model.Ref."""
    raw = (spec or "").strip()
    if "/" not in raw:
        raise DispatchError(
            "--model braucht die Form provider/modelID[#variant], z. B. "
            "'opencode/space-bunny-free#high' (bekam: %r)" % spec
        )
    ref, _, variant = raw.partition("#")
    provider, _, model_id = ref.partition("/")
    model = {"id": model_id.strip(), "providerID": provider.strip()}
    if variant.strip():
        model["variant"] = variant.strip()
    if not model["id"] or not model["providerID"]:
        raise DispatchError("--model ist unvollstaendig: %r" % spec)
    return model


def message_text(message):
    """Textinhalte einer OpenCode-Nachricht sammeln (parts bzw. content)."""
    chunks = []
    parts = message.get("parts")
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, dict) and part.get("type") in (None, "text"):
                text = part.get("text")
                if isinstance(text, str) and text:
                    chunks.append(text)
    if not chunks:
        content = message.get("content")
        if isinstance(content, str) and content:
            chunks.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") in (None, "text"):
                    text = part.get("text")
                    if isinstance(text, str) and text:
                        chunks.append(text)
    return "\n".join(chunks)


def message_complete(message):
    """Heuristik: Nachricht gilt als fertig, wenn ein Abschluss-Zeitpunkt
    vorhanden ist. Fehlt das "completed"-Feld ganz (aeltere Server), wird die
    Nachricht als vollstaendig behandelt - sonst wuerde --wait nie fertig.
    """
    stamp = message.get("time")
    if isinstance(stamp, dict) and "completed" in stamp:
        return bool(stamp.get("completed"))
    return True


def form_question(form):
    """Fragetext eines offenen Formulars best-effort extrahieren."""
    for key in ("title", "message", "question", "prompt"):
        value = form.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    fields = form.get("fields") or form.get("parts")
    if isinstance(fields, list):
        for field in fields:
            if isinstance(field, dict):
                for key in ("title", "message", "label", "question"):
                    value = field.get(key)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
    return ""


def print_answer(args, sid, text):
    """Antwort im festen Blockformat ausgeben (--json: als JSON)."""
    if args.json:
        print(json.dumps({"sid": sid, "answer": text}, ensure_ascii=False))
        return
    print("ANSWER_BEGIN")
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    print("ANSWER_END")
    print("ANSWER_CHARS=%d" % len(text))


def wait_for_answer(client, sid, since_ms, wait_seconds):
    """Nach dem Versand auf die Antwort pollen.

    Rueckgabe: ("answer", text) | ("form", form_dict) | ("idle", idle_msg)
    | ("timeout", None).
    Reihenfolge der Pruefung: erst Formular (Rueckfrage blockiert den Turn),
    dann Turn-Ende (type=idle) nach since_ms - erst danach ist die letzte
    Assistant-Nachricht die echte Endantwort und nicht nur eine Vorrede vor
    einem Tool-Call.
    """
    deadline = time.time() + wait_seconds
    while True:
        form = client.pending_form(sid)
        if form is not None:
            return ("form", form)
        idle = client.turn_idle_after(sid, since_ms)
        if idle is not None:
            answer = client.last_assistant_answer(sid, since_ms)
            if answer is not None and answer.strip():
                return ("answer", answer)
            return ("idle", idle)
        remaining = deadline - time.time()
        if remaining <= 0:
            return ("timeout", None)
        time.sleep(min(POLL_INTERVAL, remaining))


class OpenCodeClient(object):
    def __init__(self, base_url, password, timeout=45):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        token = base64.b64encode(
            ("opencode:" + password).encode("utf-8")
        ).decode("ascii")
        self.auth_header = "Basic " + token

    def request(self, method, path, body=None):
        """Fuehrt einen API-Aufruf aus. Gibt (status, parsed_json) zurueck."""
        url = self.base_url + path
        data = None
        headers = {"Authorization": self.auth_header, "Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, self._parse(raw)
        except urllib.error.HTTPError as exc:
            raw = ""
            try:
                raw = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            return exc.code, self._parse(raw)
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise TimeoutDispatchError(
                    "Zeitueberschreitung beim API-Aufruf (%s %s)." % (method, path)
                )
            raise DispatchError(
                "OpenCode nicht erreichbar (%s). Versand nicht moeglich - "
                "nochmal versuchen ist gefahrlos." % exc.reason
            )
        except (socket.timeout, TimeoutError) as exc:
            raise TimeoutDispatchError(
                "Zeitueberschreitung beim API-Aufruf (%s %s): %s"
                % (method, path, exc)
            )

    @staticmethod
    def _parse(raw):
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            return {"_raw": raw[:400]}

    def list_sessions(self):
        status, payload = self.request("GET", "/api/session")
        if status != 200:
            raise DispatchError("GET /api/session lieferte HTTP %s" % status)
        if isinstance(payload, dict):
            return payload.get("data") or []
        return payload or []

    def session_exists(self, sid):
        status, _ = self.request("GET", "/api/session/%s" % sid)
        return status == 200

    def has_user_messages(self, sid):
        """True, wenn die Session bereits eine User-Nachricht enthaelt.

        Zweite Idempotenz-Stufe: selbst wenn die Registry verloren ging, wird
        ein bereits versandter Auftrag nicht ein zweites Mal gefeuert.
        """
        status, payload = self.request(
            "GET", "/api/session/%s/message?limit=5" % sid
        )
        if status != 200:
            return False
        messages = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(messages, list):
            return False
        for message in messages:
            if not isinstance(message, dict):
                continue
            # OpenCode v2 liefert "type"; aeltere Versionen nutzen "role".
            if message.get("type") == "user" or message.get("role") == "user":
                return True
        return False

    def get_session_messages(self, sid, limit=100):
        """Nachrichten einer Session als Liste (leer, wenn nicht abrufbar)."""
        status, payload = self.request(
            "GET", "/api/session/%s/message?limit=%d" % (sid, limit)
        )
        if status != 200:
            return []
        messages = payload.get("data") if isinstance(payload, dict) else payload
        return messages if isinstance(messages, list) else []

    def latest_user_created(self, sid):
        """Zeitstempel (ms) der juengsten User-Nachricht, oder 0."""
        for message in self.get_session_messages(sid):
            if not isinstance(message, dict):
                continue
            kind = message.get("type") or message.get("role")
            if kind != "user":
                continue
            created = ((message.get("time") or {}).get("created")) or 0
            if created:
                return created
        return 0

    def turn_idle_after(self, sid, since_ms):
        """Turn-Ende-Ereignis (type=idle) nach since_ms, oder None."""
        for message in self.get_session_messages(sid):
            if not isinstance(message, dict):
                continue
            kind = message.get("type") or message.get("role")
            if kind != "idle":
                continue
            created = ((message.get("time") or {}).get("created")) or 0
            if since_ms and (not created or created < since_ms):
                continue
            return message
        return None

    def last_assistant_answer(self, sid, since_ms):
        """Letzte VOLLSTAENDIGE Assistant-Antwort (nach since_ms), oder None.

        since_ms ist der Versand-Zeitpunkt in Millisekunden; Nachrichten mit
        frueherem Zeitstempel werden ignoriert. Fehlt der Zeitstempel, wird
        die Nachricht toleriert (best-effort, kein hartes Kriterium).
        Zwischenantworten vor Tool-Calls (finish=tool-calls) sind keine
        Endantworten und werden uebersprungen.
        """
        best = None
        best_created = -1
        for message in self.get_session_messages(sid):
            if not isinstance(message, dict):
                continue
            role = message.get("role") or message.get("type")
            if role != "assistant":
                continue
            finish = message.get("finish")
            if finish and finish not in ("stop", "length", "end_turn"):
                continue
            created = ((message.get("time") or {}).get("created")) or 0
            if since_ms and created and created < since_ms:
                continue
            if not message_complete(message):
                continue
            text = message_text(message)
            if not text.strip():
                continue
            if created >= best_created:
                best, best_created = text, created
        return best

    def pending_form(self, sid):
        """Ganzes Formular-Dict, wenn auf dieser Session ein Formular wartet.

        Genau das ist der Fall, wenn der Vater (Nutzer) auf eine Rueckfrage
        antwortet: die Facharbeiter-Session blockiert im Formular und wartet.
        """
        status, payload = self.request("GET", "/api/session/%s/form" % sid)
        if status != 200:
            return None
        data = payload.get("data") if isinstance(payload, dict) else payload
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            return None
        for form in data:
            if isinstance(form, dict) and form.get("id"):
                return form
        return None

    def pending_form_id(self, sid):
        """Form-ID, wenn auf dieser Session ein Formular auf Antwort wartet."""
        form = self.pending_form(sid)
        if form is not None:
            return form.get("id")
        return None

    def agent_model(self, agent):
        """Tier-Modell eines Agenten erfragen.

        Der Agent traegt das von Hestia im Panel gesetzte Tier-Modell. Das ist die
        einzige Quelle, die einer Panel-Aenderung automatisch folgt - ohne
        Modellpflege in diesem Skript.
        """
        status = 0
        payload = {}
        for attempt in range(1, 4):
            status, payload = self.request("GET", "/api/agent/%s" % agent)
            if status == 200:
                break
            if status in (404, 429, 500, 502, 503, 504) and attempt < 3:
                log("GET /api/agent/%s lieferte HTTP %s (Versuch %d/3) - "
                    "neuer Versuch in %.1fs." % (agent, status, attempt, 0.4 * attempt))
                time.sleep(0.4 * attempt)
                continue
            break
        if status != 200:
            raise DispatchError(
                "GET /api/agent/%s lieferte HTTP %s - Tier-Modell nicht "
                "ermittelbar. Dispatch abgebrochen, es wurde KEINE Session angelegt."
                % (agent, status)
            )
        data = payload.get("data") if isinstance(payload, dict) else payload
        model = None
        if isinstance(data, dict):
            model = sanitize_model(data.get("model"))
        if not model:
            raise DispatchError(
                "Agent %r traegt kein verwendbares Modell. Dispatch abgebrochen, "
                "es wurde KEINE Session angelegt." % agent
            )
        return model

    def session_model(self, sid):
        """Aktuelles Modell einer Session lesen (fuer die Verifikation)."""
        status, payload = self.request("GET", "/api/session/%s" % sid)
        if status != 200:
            return None
        data = payload.get("data") if isinstance(payload, dict) else payload
        return (data or {}).get("model") if isinstance(data, dict) else None

    def set_session_model(self, sid, model):
        status, payload = self.request(
            "POST", "/api/session/%s/model" % sid, {"model": sanitize_model(model)}
        )
        if status not in (200, 201, 204):
            raise DispatchError(
                "POST /api/session/%s/model lieferte HTTP %s: %s"
                % (sid, status, str(payload)[:200])
            )

    def ensure_session_model(self, sid, wanted):
        """Stellt sicher, dass die Session genau auf `wanted` laeuft.

        Reihenfolge: lesen -> bei Abweichung nativ umstellen -> erneut lesen.
        Schlaegt die Verifikation fehl, wird KEIN Prompt gefeuert.
        """
        current = self.session_model(sid)
        if models_equal(current, wanted):
            return current
        log("Session %s traegt %s - stelle auf %s um."
            % (sid, model_ref(current), model_ref(wanted)))
        self.set_session_model(sid, wanted)
        current = self.session_model(sid)
        if not models_equal(current, wanted):
            raise DispatchError(
                "Session %s laeuft auf %s statt auf %s. Prompt NICHT gesendet."
                % (sid, model_ref(current), model_ref(wanted))
            )
        return current

    def create_session(self, directory, title, model):
        status, payload = self.request(
            "POST",
            "/api/session",
            {
                "location": {"directory": directory},
                "title": title,
                "model": sanitize_model(model),
            },
        )
        if status not in (200, 201):
            raise DispatchError(
                "POST /api/session lieferte HTTP %s: %s - keine Session angelegt."
                % (status, str(payload)[:200])
            )
        sid = None
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict):
                sid = data.get("id")
            if not sid:
                sid = payload.get("id")
        if not sid:
            raise DispatchError(
                "POST /api/session: keine ID in der Antwort: %s" % str(payload)[:200]
            )
        return sid

    def fire_prompt(self, sid, text):
        try:
            status, payload = self.request(
                "POST", "/api/session/%s/prompt" % sid, {"text": text}
            )
        except TimeoutDispatchError:
            # Der Versand kann trotzdem beim Server angekommen sein. Deshalb
            # KEIN automatischer Retry und kein Traceback: die Session existiert
            # und laeuft weiter - die Antwort spaeter mit --collect abholen.
            raise DispatchError(
                "Zeitueberschreitung beim Senden. Die Session %s existiert und "
                "laeuft weiter. Nichts erneut senden - spaeter mit --collect %s "
                "abholen." % (sid, sid)
            )
        if status not in (200, 201, 202):
            raise DispatchError(
                "POST /api/session/%s/prompt lieferte HTTP %s: %s"
                % (sid, status, str(payload)[:200])
            )
        return payload


DATEISH = re.compile(r"\d{4}-\d{2}-\d{2}|\d{8}[-_]?\d{4}|\d{1,2}:\d{2}")
NOISE_WORDS = {"neu", "wieder", "erneut", "retry", "wiederholung", "neuversuch"}
MIN_PREFIX_MATCH = 8


def normalize_title(title):
    """Vereinheitlicht einen Session-Titel fuer den Adoption-Abgleich.

    Entfernt trailing Klammern sowie trailing Tokens, die wie ein Zeitstempel
    oder ein Flickwort aussehen - bewahrt aber Tokens, die Teil des Themas sind:
      "H: Linkwarden Verfuegbarkeit 20261012-1358"      -> "h: linkwarden verfuegbarkeit"
      "H: Linkwarden Verfuegbarkeit (wiederholt) 14:02"  -> "h: linkwarden verfuegbarkeit"
      "H: selftest-t2"                                   -> "h: selftest-t2"  (bleibt!)
      "H: selftest-t2 NEU-20260101-0000"                 -> "h: selftest-t2"
    """
    text = (title or "").strip().lower()
    changed = True
    while changed and text:
        changed = False
        stripped = re.sub(r"\s*[\(\[\{][^\)\]\}]*[\)\]\}]\s*$", "", text)
        if stripped != text:
            text, changed = stripped, True
        tokens = text.split()
        if tokens:
            last = tokens[-1]
            if DATEISH.search(last) or last.strip(".,;:") in NOISE_WORDS:
                tokens.pop()
                text, changed = " ".join(tokens), True
    return text.strip()


def titles_match(left, right):
    """Passt ein Titel zum anderen (gleich oder einer ist Prefix des anderen)?"""
    a = normalize_title(left)
    b = normalize_title(right)
    if not a or not b:
        return False
    if a == b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    # Mindestlaenge verhindert Fehltreffer wie "h: test" -> "h: testbackup".
    if len(shorter) < MIN_PREFIX_MATCH:
        return False
    return longer.startswith(shorter)


def task_key(directory, text):
    # Verzeichnis normalisieren, damit "/a/b" und "/a/b/" denselben Key ergeben.
    normalized_dir = (directory or "").strip().rstrip("/") or "/"
    raw = normalized_dir + "\x00" + (text or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def load_registry():
    try:
        with open(REGISTRY, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_registry(registry):
    """Atomar schreiben - damit ein Abbruch mitten im Schreiben nichts zerstoert."""
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = REGISTRY + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(registry, fh, indent=2, sort_keys=True)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, REGISTRY)


class Lock(object):
    """Exklusiver Lock, damit parallele Aufrufe keine Doppel-Session erzeugen."""

    def __init__(self, timeout=60.0):
        self.timeout = timeout
        self.handle = None

    def __enter__(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        self.handle = open(LOCKFILE, "a+")
        deadline = time.time() + self.timeout
        while True:
            try:
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if time.time() >= deadline:
                    raise DispatchError(
                        "Warte zu lange auf den oc-dispatch-Lock (%s). "
                        "Ein anderer Dispatch laeuft noch." % LOCKFILE
                    )
                time.sleep(0.25)

    def __exit__(self, exc_type, exc, tb):
        if self.handle is not None:
            try:
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            finally:
                self.handle.close()
        return False


def adopt_existing(sessions, directory, title, recover_minutes):
    """Healing: eine bereits serverseitig existierende Session uebernehmen."""
    if recover_minutes <= 0:
        return None
    window_ms = recover_minutes * 60 * 1000
    now_ms = int(time.time() * 1000)
    wanted_dir = (directory or "").rstrip("/")
    best = None
    for session in sessions:
        if not isinstance(session, dict):
            continue
        location = session.get("location") or {}
        existing_dir = (location.get("directory") or "").rstrip("/")
        if existing_dir != wanted_dir:
            continue
        if not titles_match(session.get("title"), title):
            continue
        created = ((session.get("time") or {}).get("created")) or 0
        if created and abs(now_ms - created) > window_ms:
            continue
        if best is None or created > ((best.get("time") or {}).get("created") or 0):
            best = session
    if best and best.get("id"):
        return best["id"]
    return None


def adopt_pending_form(client, sessions, directory):
    """Healing 2: Session mit OFFENEM FORMULAR im selben Verzeichnis uebernehmen.

    Greift, wenn der Vater eine Rueckfrage beantwortet und der Turn neu
    startet: dann ist der Auftragstext im zweiten Turn fast nie wortgleich
    (Registry-Miss) und der Titel weicht ab (Adoptions-Miss) - ohne diesen
    Fallback entstaende eine zweite Session und die Antwort waere verloren.

    Bewusst streng: nur EINE Session mit offenem Formular im Verzeichnis
    genuegt; bei mehreren ist unklar, welche gemeint ist, und es wird nichts
    adoptiert (kein Fehl-Ziel).
    """
    wanted_dir = (directory or "").rstrip("/")
    candidates = []
    for session in sessions:
        if not isinstance(session, dict):
            continue
        location = session.get("location") or {}
        if (location.get("directory") or "").rstrip("/") != wanted_dir:
            continue
        sid = session.get("id")
        if not sid:
            continue
        try:
            form_id = client.pending_form_id(sid)
        except Exception:
            continue
        if form_id:
            created = ((session.get("time") or {}).get("created")) or 0
            candidates.append((created or 0, sid, form_id))
    if len(candidates) == 1:
        return candidates[0][1], candidates[0][2]
    return None, None


def read_task_text(args):
    if args.task_file:
        if args.task_file == "-":
            return sys.stdin.read()
        try:
            with open(args.task_file, "r", encoding="utf-8") as fh:
                return fh.read()
        except OSError as exc:
            raise DispatchError("Auftragsdatei nicht lesbar: %s" % exc)
    if args.text is not None:
        return args.text
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise DispatchError(
        "Kein Auftrag uebergeben. Nutze --task-file <pfad>, --text \"...\" oder stdin."
    )


def emit(args, sid, status, prompt_state, title, directory):
    if args.json:
        print(json.dumps({
            "sid": sid,
            "status": status,
            "prompt": prompt_state,
            "title": title,
            "directory": directory,
        }, ensure_ascii=False))
    else:
        print("SID=%s" % (sid or "-"))
        print("STATUS=%s" % status)
        print("PROMPT=%s" % prompt_state)
        print("TITLE=%s" % title)
        print("DIRECTORY=%s" % directory)


def collect_answer(args):
    """--collect SID: letzte Assistant-Antwort einer bestehenden Session holen.

    Rein lesend - kein Lock, keine Registry-Aenderung, kein Versand.
    """
    sid = (args.collect or "").strip()
    client = OpenCodeClient(resolved_base_url(args), load_password())
    if not client.session_exists(sid):
        log("FEHLER: Session %s existiert nicht (mehr). Nichts abgeholt." % sid)
        return 1
    answer = client.last_assistant_answer(sid, None)
    if not answer or not answer.strip():
        log("FEHLER: Session %s enthaelt keine vollstaendige Assistant-Antwort. "
            "Laesst die Session noch laufen? Spaeter erneut abholen." % sid)
        return 1
    if args.json:
        print(json.dumps({"sid": sid, "answer": answer}, ensure_ascii=False))
    else:
        print("SID=%s" % sid)
        print_answer(args, sid, answer)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Idempotenter OpenCode-Dispatch (Session anlegen + Prompt feuern)."
    )
    parser.add_argument("--dir", "--directory", dest="directory", default=None,
                        help="Workspace-Verzeichnis fuer location.directory "
                             "(erforderlich, ausser bei --collect)")
    parser.add_argument("--title", default=None,
                        help='Session-Titel, z. B. "H: Kurztitel 20261013-1930" '
                             "(erforderlich, ausser bei --collect)")
    parser.add_argument("--task-file", default=None,
                        help="Datei mit dem Auftrag ('-' = stdin). Empfohlen.")
    parser.add_argument("--text", default=None,
                        help="Auftrag direkt als Argument (besser: --task-file)")
    parser.add_argument("--agent", default="medium",
                        choices=["fast", "medium", "heavy"],
                        help="Hestia-Tier, dessen Modell verwendet wird (Default "
                             "medium). Das Modell wird beim Agenten gelesen, nicht "
                             "hier festgelegt.")
    parser.add_argument("--model", default=None,
                        help="Explizites Modell provider/modelID[#variant], z. B. "
                             "'opencode/space-bunny-free#high'. Ueberschreibt --agent.")
    parser.add_argument("--base-url",
                        default=None,
                        help="Basis-URL des OpenCode-Servers. Default: aus --dir "
                             "abgeleitet (general/tabletten -> General-Container, "
                             "sonst Infrastructure-Container). OC_SERVER_URL "
                             "ueberschreibt das Mapping fuer alle Verzeichnisse.")
    parser.add_argument("--force-prompt", action="store_true",
                        help="Prompt erneut feuern (Fortsetzung)")
    parser.add_argument("--sid", default=None,
                        help="Bestehende Session direkt verwenden (Fortsetzung). "
                             "Ueberschreibt Registry und Adoption.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Nur Status zeigen, nichts aendern")
    parser.add_argument("--recover-minutes", type=int, default=30,
                        help="Healing-Fenster fuer verwaiste Sessions (Default 30)")
    parser.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                        help="Nach PROMPT=sent bis zu SECONDS Sekunden auf die "
                             "Antwort warten (Poll alle 5 s, Default 0 = aus). "
                             "Exit 0 = Antwort (ANSWER-Block), Exit 4 = Wartefrist "
                             "abgelaufen (STATUS=waiting), Exit 5 = Rueckfrage/"
                             "Formular offen (FORM=/FRAGE=).")
    parser.add_argument("--collect", metavar="SID", default=None,
                        help="Letzte vollstaendige Assistant-Antwort der Session "
                             "SID abholen (kein Versand; --dir/--title nicht "
                             "noetig). Exit 1, wenn Session fehlt oder keine "
                             "Antwort vorliegt.")
    parser.add_argument("--json", action="store_true", help="Ausgabe als JSON")
    parser.add_argument("--profile", default=None,
                        help="Profil fuer die Verzeichnis-Sperre (dispatch."
                             "allowed_directories). Default: Ableitung aus "
                             "HERMES_PROFILE bzw. HERMES_HOME.")
    args = parser.parse_args(argv)

    if args.wait < 0:
        parser.error("--wait braucht einen Wert >= 0 (Sekunden).")

    # --collect ist ein eigenes, rein lesendes Kommando ohne Dispatch-Pflichten.
    if args.collect:
        return collect_answer(args)

    if not args.directory or not args.title:
        parser.error("--dir und --title sind erforderlich (ausser bei --collect).")

    directory = (args.directory or "").strip()
    _REPO = "/home/carstenmueller2002/opencode-coder-env"
    if directory.startswith("/opt/data"):
        directory = _REPO + directory[len("/opt/data"):]
        log("Verzeichnis normalisiert: /opt/data -> %s" % _REPO)
    # Pfad ZUERST auf die echte Lage normalisieren (loest auch "../" und
    # Symlinks auf), DANN pruefen, DANN ausschliesslich mit diesem realpath
    # weiterarbeiten (Versand und Registry). Bewusst KEIN stilles Umleiten
    # mehr: die fruehere Zwangsumleitung auf einen festen Workspace war der
    # Grund, warum Dispatches ins Repo-Root unmoeglich wurden.
    directory = os.path.realpath(directory)
    # HINTERGRUND (12.11.2026): Der OpenCode-Server loescht STUMM alle Sessions
    # eines Verzeichnisses, sobald dessen Location-Service evicted wird und das
    # Verzeichnis kein verwaltetes Workspace-Verzeichnis im Server-Container
    # ist. Deshalb gilt hier strikt: erlaubt ist nur das Repo-Root selbst
    # (_REPO) und JEDES Verzeichnis darunter; alles ausserhalb wird abgelehnt.
    if directory != _REPO and not directory.startswith(_REPO + "/"):
        raise DispatchError(
            "Verzeichnis ausserhalb des Repo-Roots: %s. Erlaubt sind nur %s "
            "und Verzeichnisse darunter. Dispatch abgebrochen - es wurde "
            "KEINE Session angelegt." % (directory, _REPO)
        )
    # PROFIL-SPERRE (19.11.2026): harte Trennung der Dispatch-Profile.
    # Profil aus --profile > HERMES_PROFILE/HERMES_PROFILE_NAME >
    # HERMES_HOME-Ableitung, geprueft gegen dispatch.allowed_directories
    # der Profil-Config. Verstoß = klare Ablehnung (Exit 3), niemals ein
    # stilles Umleiten in ein anderes Verzeichnis.
    profile = resolve_profile(args.profile)
    log("Profil: %s (HERMES_HOME: %s)" % (profile or "UNBEKANNT", hermes_home()))
    enforce_profile_directory(profile, directory)
    text = read_task_text(args).strip()
    if not text:
        raise DispatchError("Leerer Auftrag - Dispatch abgebrochen.")
    # KEIN lokaler isdir-Check: das Workspace-Verzeichnis existiert im
    # OpenCode-Container, nicht im Hermes-Container. Validiert wird stattdessen
    # gegen die Verzeichnisse, die der OpenCode-Server kennt (siehe unten).

    client = OpenCodeClient(resolved_base_url(args), load_password())
    # Modell VOR allem anderen festlegen. Ohne diesen Schritt erbt die Session den
    # Server-Default (/api/model/default), der nicht setzbar und nicht ueberwacht
    # ist - genau so kam am 14.10.2026 ein unbrauchbares Modell in den Lauf.
    if args.model:
        wanted_model = parse_model_spec(args.model)
        model_source = "--model"
    else:
        wanted_model = client.agent_model(args.agent)
        model_source = "Tier @%s" % args.agent
    log("Modell: %s (aus %s)" % (model_ref(wanted_model), model_source))
    key = task_key(directory, text)

    sent_sid = None
    sent_status = None
    since_ms = None

    with Lock():
        registry = load_registry()
        entry = registry.get(key) or {}
        sid = None
        status = None

        if args.sid:
            # Fortsetzung: der Aufrufer pinnt die Session explizit. Damit ist
            # garantiert, dass genau diese Session weiterverwendet wird - unab-
            # haengig von Titel, Zeitstempel und Registry-Zustand.
            if not client.session_exists(args.sid):
                raise DispatchError(
                    "Session %s existiert nicht (mehr). Nichts gesendet." % args.sid
                )
            sid = args.sid
            status = "explicit"
            log("Explizite Session %s uebernommen." % sid)
        elif entry.get("sid") and client.session_exists(entry["sid"]):
            sid = entry["sid"]
            status = "reused"
            log("Registry-Treffer: Session %s wird wiederverwendet." % sid)
        elif entry.get("sid"):
            log("Session %s existiert nicht mehr - lege neue an." % entry["sid"])
            registry.pop(key, None)

        if sid is None:
            sessions = client.list_sessions()
            known_dirs = set()
            for session in sessions:
                if isinstance(session, dict):
                    known = (session.get("location") or {}).get("directory")
                    if known:
                        known_dirs.add(known.rstrip("/"))
            if known_dirs and directory not in known_dirs:
                log("WARNUNG: Der Server kennt %s bisher nicht (%d bekannte "
                    "Verzeichnisse). Moeglicher Tippfehler - es wird trotzdem "
                    "angelegt." % (directory, len(known_dirs)))
            adopted = adopt_existing(
                sessions, directory, args.title, args.recover_minutes
            )
            if adopted:
                sid = adopted
                status = "adopted"
                log("Verwaiste Session %s adoptiert (keine neue angelegt)." % sid)
                registry[key] = {
                    "sid": sid,
                    "title": args.title,
                    "directory": directory,
                    "created_at": int(time.time()),
                    "adopted": True,
                    "profile": profile,
                    "home": hermes_home(),
                }
                save_registry(registry)

        if sid is None:
            # Zweite Heilungsstufe: laeuft im selben Verzeichnis genau eine
            # Session mit offenem Formular, ist der neue Auftrag deren Antwort
            # (der Vater hat auf die Rueckfrage geantwortet). Dann muss DIESE
            # Session fortgefuehrt werden - niemals eine zweite angelegt werden.
            pending_sid, pending_form = adopt_pending_form(
                client, sessions, directory
            )
            if pending_sid:
                sid = pending_sid
                status = "adopted-form"
                log(
                    "Offenes Formular %s auf Session %s uebernommen - der Prompt "
                    "wird gesperrt, bis die Rueckfrage beantwortet ist."
                    % (pending_form, sid)
                )
                registry[key] = {
                    "sid": sid,
                    "title": args.title,
                    "directory": directory,
                    "created_at": int(time.time()),
                    "adopted": True,
                    "profile": profile,
                    "home": hermes_home(),
                }
                save_registry(registry)

        if sid is None:
            if args.dry_run:
                emit(args, None, "would-create", "dry-run", args.title, directory)
                return 0
            sid = client.create_session(directory, args.title, wanted_model)
            status = "new"
            # Fail-closed: Modell verifizieren, BEVOR registriert oder gesendet wird.
            client.ensure_session_model(sid, wanted_model)
            # WICHTIG: sofort persistieren, BEVOR der Prompt gefeuert wird.
            # Bricht der Prozess danach ab, adoptiert der naechste Aufruf diese
            # Session, statt eine zweite anzulegen.
            registry[key] = {
                "sid": sid,
                "title": args.title,
                "directory": directory,
                "created_at": int(time.time()),
                "prompted_at": None,
                "profile": profile,
                "home": hermes_home(),
            }
            save_registry(registry)
            log("Session %s angelegt und registriert (%s)." % (sid, key))

        if args.dry_run:
            emit(args, sid, status or "existing", "dry-run", args.title, directory)
            return 0

        # FORMULAR-SPERRE (Live-Bug 20.11.2026): Eine per adopt_pending_form()
        # uebernommene - oder sonstwie gewaehlte - bestehende Session mit
        # OFFENEM Formular blockiert auf die Antwort einer Rueckfrage. Ein
        # neuer Prompt wuerde diese Antwort ueberholen und den laufenden Turn
        # zerstoeren. Deshalb: kein Prompt, Exit 5 mit dem Formular. Nur ein
        # ausdrueckliches --force-prompt umgeht die Sperre (mit Warnung).
        if status != "new":
            open_form = None
            try:
                open_form = client.pending_form(sid)
            except Exception as exc:
                log("Formular-Check fehlgeschlagen (%s) - Fahrt wird "
                    "fortgesetzt." % exc)
            if open_form and open_form.get("id"):
                form_id = open_form["id"]
                if args.force_prompt:
                    log("WARNUNG: --force-prompt ueberschreibt das offene "
                        "Formular %s auf Session %s bewusst." % (form_id, sid))
                else:
                    frage = form_question(open_form)
                    frage = " ".join(frage.split()) if frage else ""
                    if len(frage) > 500:
                        frage = frage[:497] + "..."
                    emit(args, sid, "form", "skipped", args.title, directory)
                    log("Offenes Formular %s (Session %s) - kein Prompt "
                        "gesendet, erst antworten." % (form_id, sid))
                    print("FORM=%s" % form_id)
                    print("FRAGE=%s" % (frage or "-"))
                    return 5

        if status != "new":
            # Bestehende Session (reused/adopted/explicit): Modell ebenfalls
            # verifizieren und bei Abweichung nativ nachziehen. Eine Session aus
            # einem frueheren Lauf kann sonst auf einem unbrauchbaren Modell sitzen.
            resolved = client.ensure_session_model(sid, wanted_model)
            log("Verifiziert: Session %s laeuft auf %s."
                % (sid, model_ref(resolved)))

        already_prompted = bool((registry.get(key) or {}).get("prompted_at"))
        if status == "explicit":
            # Fortsetzung: die Session hat natuerlich schon Nachrichten, sonst
            # waere gar kein Fortsetzen moeglich. Nur die Registry entscheidet,
            # ob genau dieser Auftragstext schon versandt wurde.
            pass
        elif not already_prompted and not args.force_prompt:
            # Registry koennte verloren sein (Prozessabbruch). Zweite Stufe:
            # fragt der Server, ob die Session schon eine User-Nachricht hat.
            if client.has_user_messages(sid):
                log("Session %s enthaelt bereits eine User-Nachricht - "
                    "kein erneuter Versand." % sid)
                already_prompted = True
        if already_prompted and not args.force_prompt:
            if args.wait <= 0:
                emit(args, sid, status or "reused", "skipped", args.title, directory)
                return 0
            # --wait auf einer bereits gesendeten Session: nicht sofort mit
            # Exit 0 ohne Antwort zurueckkehren, sondern auf das Turn-Ende der
            # laufenden Session warten. since_ms kommt aus der Registry bzw.
            # aus der juengsten User-Nachricht (nicht aus "jetzt", sonst
            # wuerde ein laufender Turn nie ein idle-Ereignis finden).
            sent_sid = sid
            sent_status = status or "reused"
            entry_now = registry.get(key) or {}
            since_ms = (
                entry_now.get("prompted_at_ms")
                or client.latest_user_created(sid)
                or int((entry_now.get("prompted_at") or 0) * 1000)
                or 0
            )
            log("Session %s hat den Auftrag bereits - warte auf die Antwort."
                % sid)
        else:
            prompt_text = text
            if args.force_prompt and already_prompted:
                prompt_text = (
                    text
                    + "\n\n(Fortsetzung: Der vorige Auftrag wurde bereits ausgefuehrt. "
                    "Bitte nur die neue Anweisung bearbeiten.)"
                )
            since_ms = int(time.time() * 1000)
            try:
                client.fire_prompt(sid, prompt_text)
            except DispatchError as exc:
                log("Prompt nicht gesendet: %s" % exc)
                log("Die Session %s existiert. Erneut ausfuehren ist gefahrlos." % sid)
                emit(args, sid, status or "reused", "failed", args.title, directory)
                return 2

            entry = registry.setdefault(key, {})
            entry["sid"] = sid
            entry["prompted_at"] = int(time.time())
            entry["prompted_at_ms"] = since_ms
            save_registry(registry)

            sent_sid = sid
            sent_status = status or "reused"

    # Warten auf die Antwort bewusst AUSSERHALB des Locks: die kritische
    # Sektion (Anlegen + Senden + Registry) ist abgeschlossen; eine laengere
    # Wartezeit darf andere Dispatches nicht blockieren.
    if args.wait > 0:
        outcome, payload = wait_for_answer(client, sent_sid, since_ms, args.wait)
        if outcome == "answer":
            emit(args, sent_sid, sent_status, "sent", args.title, directory)
            print_answer(args, sent_sid, payload)
            return 0
        if outcome == "form":
            form_id = payload.get("id") or "-"
            emit(args, sent_sid, "form", "sent", args.title, directory)
            log("Offenes Formular %s - Rueckfrage wartet auf die Antwort."
                % form_id)
            print("FORM=%s" % form_id)
            print("FRAGE=%s" % (form_question(payload) or "-"))
            return 5
        if outcome == "idle":
            emit(args, sent_sid, "idle", "sent", args.title, directory)
            log("Turn beendet (outcome=%s), aber keine Textantwort in Session %s."
                % ((payload or {}).get("outcome") if isinstance(payload, dict) else "-", sent_sid))
            print("OUTCOME=%s" % ((payload or {}).get("outcome") if isinstance(payload, dict) else "-"))
            return 2
        emit(args, sent_sid, "waiting", "sent", args.title, directory)
        log("--wait abgelaufen. Die Session %s laeuft weiter; spaeter mit "
            "--collect %s abholen." % (sent_sid, sent_sid))
        return 4

    emit(args, sent_sid, sent_status, "sent", args.title, directory)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except DispatchError as exc:
        log("FEHLER: %s" % exc)
        sys.exit(3)
    except KeyboardInterrupt:
        log("Abgebrochen.")
        sys.exit(130)
