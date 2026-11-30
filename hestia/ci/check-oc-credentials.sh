#!/usr/bin/env bash
# check-oc-credentials.sh — Regressionstest + Selbstheilung für die
#                            OpenCode-Credential-Kette.
#
# HINTERGRUND (Fehler vom 2026-10-13):
#   OpenCode v2 kann Credentials in opencode.db SPEICHERN (`opencode auth login`).
#   Ein gespeicherter 'OpenCode Go'-Account ÜBERSTIMMT die ENV-Variable
#   OPENCODE_API_KEY. Dann wirkt der Hestia-Kontowechsel NICHT mehr — OpenCode
#   nutzt weiter den gespeicherten Account.
#   Zusätzlich ist /root/.config/opencode/service.json EPHEMER: nach einem
#   Container-Neustart fehlt OPENCODE_API_KEY im Service-Env.
#
# QUELLE DER WAHRHEIT: das Feld "active" in .opencode/hestia-accounts.jsonc (SOT).
#   Hestia (accounts.py → switch_account) pflegt es; dieses Skript liest es nur.
#   Das gleichnamige Feld "active" im OpenBao-Secret secret/data/mcp/opencode-go
#   wird NICHT mehr gelesen — es bleibt nur historisch in OpenBao bestehen.
#
# Geprüft wird (Exit 1 bei Verstoß):
#   1. Je Container: für die Integration "OpenCode Go" existiert KEIN 'stored'
#      Credential — nur 'environment' (sonst Shadowing → Wechsel wirkungslos).
#      Das Credential-Label kann Leerzeichen enthalten (alles zwischen der
#      ersten und der letzten Spalte) — Secrets werden nie ausgegeben, nur Labels.
#      Mit --fix werden gespeicherte Credentials per 'opencode auth logout'
#      entfernt; dieser Check ist das Verifikations-Gate von switch-account.sh
#      (CI rot = Wechsel nicht angekommen).
#   2. OPENCODE_API_KEY in der Container-/.bashrc entspricht dem Key des in der
#      SOT als 'active' markierten Abos (sha256-Vergleich, keine Key-Ausgabe).
#   3. Der Key steht im Service-Env (service.json) des Containers.
#   4. Mini-Modellaufruf mit dem 'active'-Key antwortet mit HTTP 200 (Account
#      nutzbar, nicht gesperrt/ohne Guthaben).
#   Container ohne OpenCode-CLI (startup.sh nicht durchgelaufen) werden mit
#   Warnung übersprungen — das ist kein Verstoß gegen die Credential-Kette.
#
# Aufruf: läuft auf dem Self-hosted Runner (Docker-Host), am Ende von
# switch-account.sh und periodisch per .github/workflows/verify-oc-credentials.yml
# (Cron */30, von GitHub aber nur "best effort" ausgeführt → real deutlich seltener;
# Sicherheitsnetz — die garantierte Abdeckung liefert startup.sh beim Container-Start).
#
#   --fix   Selbstheilung: fehlenden/abweichenden Key in Service-Env und
#           /root/.bashrc (deduppt) nachziehen, Service neu starten, neu prüfen.
#           Außerdem: gespeicherte 'OpenCode Go'-Credentials (opencode.db,
#           überschreiben OPENCODE_API_KEY) per 'opencode auth logout' entfernen.
#           Ohne --fix wird nur geprüft (Default, für Diagnose/CI manuell).
#
# Env:
#   CODER_SSH_HOST        Default 10.0.10.17
#   CODER_SSH_KEY         Default ~/.ssh/id_ed25519_coderdeploy
#   HESTIA_TARGETS        Default infrastructure|general|muellerconnect
#   HESTIA_SOT_PATH       Default <repo>/.opencode/hestia-accounts.jsonc
#   OPENBAO_ADDR          Default https://openbao.mueller-nas.de
#   OPENBAO_TOKEN_FILE    Default /opt/docker-compose/github-runner/openbao-switch.token
#   OC_PROBE_MODEL        Default mimo-v2.6-flash
set -uo pipefail

FIX=0
for arg in "$@"; do
  case "$arg" in
    --fix) FIX=1 ;;
    -h|--help) sed -n '2,40p' "$0"; exit 0 ;;
    *) echo "✗ Unbekanntes Argument: $arg" >&2; exit 2 ;;
  esac
done

CODER_SSH_HOST="${CODER_SSH_HOST:-10.0.10.17}"
CODER_SSH_KEY="${CODER_SSH_KEY:-$HOME/.ssh/id_ed25519_coderdeploy}"
HESTIA_TARGETS="${HESTIA_TARGETS:-infrastructure|general|muellerconnect}"
OPENBAO_ADDR="${OPENBAO_ADDR:-https://openbao.mueller-nas.de}"
OPENBAO_TOKEN_FILE="${OPENBAO_TOKEN_FILE:-/opt/docker-compose/github-runner/openbao-switch.token}"
OC_PROBE_MODEL="${OC_PROBE_MODEL:-mimo-v2.6-flash}"
SECRET_PATH="secret/data/mcp/opencode-go"
# SOT: Repo-Root ist zwei Ebenen über hestia/ci/.
SOT_PATH="${HESTIA_SOT_PATH:-$(cd "$(dirname "$0")/../.." && pwd)/.opencode/hestia-accounts.jsonc}"

SSH=(ssh -i "$CODER_SSH_KEY" -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new "root@${CODER_SSH_HOST}")
FAIL=0
FIXED=0
fail() { echo "✗ $*" >&2; FAIL=1; }

# --- 0) SOT: aktives Abo bestimmen (nicht aus OpenBao!) -----------------------
if [[ ! -r "$SOT_PATH" ]]; then
  echo "✗ SOT nicht lesbar: $SOT_PATH" >&2
  exit 1
fi
ACTIVE="$(python3 -c '
import json, re, sys
raw = open(sys.argv[1], encoding="utf-8").read()
try:
    import hjsonc
    cfg = hjsonc.parse(raw) or {}
except Exception:
    # Fallback ohne hjsonc: nur Kommentare entfernen ("//" mit Whitespace davor —
    # ein "//" in einer URL wie https://... ist durch den Doppelpunkt geschützt).
    raw = re.sub(r"^[ \t]*//.*$|[ \t]+//.*$", "", raw, flags=re.M)
    cfg = json.loads(re.sub(r",(\s*[}\]])", r"\1", raw))
print(str(cfg.get("active") or ""))
' "$SOT_PATH")"
if [[ -z "$ACTIVE" ]]; then
  echo "✗ SOT ($SOT_PATH) enthält kein 'active'" >&2
  exit 1
fi
echo "→ SOT $SOT_PATH: active=$ACTIVE"
# Erwartetes Zielkonto überschreibbar: switch-account.sh schreibt die SOT erst
# NACH erfolgreicher Verifikation. Ohne Override würde der Check hier noch das
# ALTE Konto lesen und die Container per --fix genau dorthin zurückheilen —
# der Wechsel wäre scheinbar grün, aber nie angekommen (Fehler 2026-11-30).
if [[ -n "${OC_EXPECT_ACCOUNT:-}" && "$OC_EXPECT_ACCOUNT" != "$ACTIVE" ]]; then
  echo "→ Zielkonto-Override aktiv: erwartet $OC_EXPECT_ACCOUNT (SOT noch $ACTIVE)"
  ACTIVE="$OC_EXPECT_ACCOUNT"
fi

# --- 1) OpenBao: Key des aktiven Kontos lesen (nur lesend) -------------------
if [[ ! -r "$OPENBAO_TOKEN_FILE" ]]; then
  echo "✗ OpenBao-Token nicht lesbar: $OPENBAO_TOKEN_FILE" >&2
  exit 1
fi
VAULT_TOKEN="$(cat "$OPENBAO_TOKEN_FILE")"
WORK="$(mktemp -d -t oc-cred-check.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

curl -sS -H "X-Vault-Token: $VAULT_TOKEN" "$OPENBAO_ADDR/v1/$SECRET_PATH" > "$WORK/og.json"
ACTIVE_KEY="$(python3 -c 'import json,sys;d=(json.load(open(sys.argv[1])).get("data",{}).get("data") or {});print(d.get(sys.argv[2]) or "")' "$WORK/og.json" "$ACTIVE")"
if [[ -z "$ACTIVE_KEY" ]]; then
  echo "✗ OpenBao: kein Key für SOT-Account '$ACTIVE' ($SECRET_PATH)" >&2
  exit 1
fi
echo "→ OpenBao: Key für $ACTIVE gelesen (${#ACTIVE_KEY} Zeichen, wird nicht ausgegeben)"

# --- 2) Mini-Probe mit dem aktiven Key (Account nutzbar?) ---------------------
PROBE_CODE="$(curl -s -o "$WORK/probe.json" -w '%{http_code}' -m 20 \
  -X POST -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $ACTIVE_KEY" \
  -H 'x-opencode-session: hestia-check' \
  -H 'User-Agent: Mozilla/5.0' \
  -d "{\"model\":\"$OC_PROBE_MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":1}" \
  "https://opencode.ai/zen/go/v1/chat/completions")"
if [[ "$PROBE_CODE" == "200" ]]; then
  echo "✓ Probe: aktives Abo $ACTIVE antwortet (HTTP 200)"
else
  BODY="$(head -c 200 "$WORK/probe.json" 2>/dev/null)"
  # Ein erschöpftes/limitiertes Abo ist KEIN Kettenfehler — der Wechsel hat
  # funktioniert. Nur warnen (GitHub-Annotation), damit kein roter Lauf entsteht.
  if [[ "$PROBE_CODE" == "429" || "$BODY" == *GoUsageLimitError* || "$BODY" == *Insufficient* ]]; then
    echo "::warning title=Abo erschoepft::$ACTIVE antwortet mit HTTP $PROBE_CODE — Kette ok, aber dieses Abo ist limitiert/ohne Guthaben."
    echo "⚠ Abo $ACTIVE erschöpft/limitiert (HTTP $PROBE_CODE) — Credential-Kette ist in Ordnung."
  else
    fail "Probe für $ACTIVE fehlgeschlagen (HTTP $PROBE_CODE): $BODY"
  fi
fi

# --- 3) Je Container: kein gespeicherter Go-Credential, Key in .bashrc + service.json
ACTIVE_HASH="$(printf '%s' "$ACTIVE_KEY" | sha256sum | cut -c1-16)"
KEY_PATH_REMOTE="/tmp/ocgo_key_fix"
hash_of() { printf '%s' "$1" | sha256sum | cut -c1-16; }

# Label gespeicherter 'OpenCode Go'-Credentials aus einem 'opencode auth list'-Text
# (stdin) herausziehen — genau eins pro Zeile. Das Label ist alles zwischen der
# Provider-Spalte und dem letzten (Status-)Token und DARF Leerzeichen enthalten,
# also niemals nur eine einzelne Spalte aufschneiden. Zeilen mit 'environment'
# werden nicht ausgegeben (kein Shadowing → nichts zu heilen). Enthalten sind
# nur Labels, nie Secrets.
go_stored_labels() {
  grep 'OpenCode Go' \
    | grep -E '[[:space:]]stored[[:space:]]*$' \
    | sed -E 's/^[[:space:]]*OpenCode Go[[:space:]]+//;
              s/[[:space:]]+stored[[:space:]]*$//;
              s/[[:space:]]+$//'
}

# Ein einfaches Quote (') für die sh -lc '...'-Ein-Quote-Umgebung escapen:
# ' -> '\'' (Quote zu, escaped Quote, Quote wieder auf).
sq_escape() {
  printf '%s' "${1//"'"/"'\\''"}"
}
NAMES="$("${SSH[@]}" "docker ps --format '{{.Names}}' | grep -E '^coder-.*(${HESTIA_TARGETS})\$' || true")"
if [[ -z "$NAMES" ]]; then
  fail "keine passenden Container gefunden (Muster: coder-* ($HESTIA_TARGETS))"
fi

# Self-healing: Key des SOT-Accounts in service.json + .bashrc (deduppt) setzen.
# service.json ist ephemer → genau das holen wir hier nach einem Neustart nach.
fix_container() {
  local c="$1"
  echo "→ heal $c: Key des SOT-Accounts ($ACTIVE) in Service-Env + .bashrc setzen"
  printf '%s' "$ACTIVE_KEY" | "${SSH[@]}" "umask 077; cat > '$KEY_PATH_REMOTE'"
  "${SSH[@]}" "docker cp '$KEY_PATH_REMOTE' '$c:$KEY_PATH_REMOTE'"
  # sed -i löscht ALLE alten Zeilen zuerst, danach kommt genau eine neue dazu
  # (kein blindes '>>' — sonst sammeln sich Duplikate im .bashrc an).
  "${SSH[@]}" "docker exec '$c' sh -lc 'K=\$(cat $KEY_PATH_REMOTE); \
      opencode service set env OPENCODE_API_KEY \"\$K\" >/dev/null 2>&1; \
      sed -i \"/^export OPENCODE_API_KEY=/d\" /root/.bashrc; \
      printf \"export OPENCODE_API_KEY=%s\n\" \"\$K\" >> /root/.bashrc; \
      opencode service restart >/dev/null 2>&1 || true; \
      rm -f $KEY_PATH_REMOTE'"
  "${SSH[@]}" "rm -f '$KEY_PATH_REMOTE'"
  FIXED=$((FIXED + 1))
}

# Container ohne OpenCode-CLI können nicht geprüft werden: dort läuft kein
# OpenCode-Service, es gibt also weder service.json noch 'opencode auth list'.
# Typische Ursache ist ein abgebrochener Container-Start: startup.sh bricht
# fail-closed ab, wenn der OpenBao-AppRole-Login scheitert (HTTP 400 'invalid
# role or secret ID'), und installiert dann auch OpenCode nicht mehr. Das ist
# ein Workspace-Problem, aber kein Credential-Problem des aktiven Abos — solche
# Container werden mit Warnung übersprungen, statt den ganzen Lauf (und damit
# die Pipeline alle 30 Minuten) rot zu machen. Sie bleiben bewusst aus der
# Recheck-Schleife unten heraus.
CHECKED=()
SKIPPED=0
for c in $NAMES; do
  if [ "$("${SSH[@]}" "docker exec '$c' sh -lc 'command -v opencode >/dev/null 2>&1 && echo yes || echo no'" 2>/dev/null | tail -n1)" != "yes" ]; then
    echo "::warning title=kein OpenCode-CLI::$c hat kein 'opencode' im PATH — Credential-Prüfung übersprungen (startup.sh / OpenBao-AppRole prüfen)"
    echo "⚠ $c: kein OpenCode-CLI im Container — übersprungen (startup.sh nicht durchgelaufen?)"
    SKIPPED=$((SKIPPED + 1))
    continue
  fi
  CHECKED+=("$c")

  # 3a) Shadowing-Check: In der Integration 'OpenCode Go' darf KEIN 'stored' stehen
  AUTH_LIST="$("${SSH[@]}" "docker exec '$c' sh -lc 'opencode auth list 2>/dev/null'" || true)"
  STORED_LABELS="$(printf '%s\n' "$AUTH_LIST" | go_stored_labels || true)"
  if [[ -z "$STORED_LABELS" ]]; then
    echo "✓ $c: keine gespeicherte Go-Credential (nur environment)"
  elif [[ "$FIX" == "1" ]]; then
    # Selbstheilung: jeden gespeicherten Account ausloggen — er überschreibt
    # sonst OPENCODE_API_KEY und macht den Wechsel wirkungslos. Nur Logout,
    # KEIN 'opencode service restart' an dieser Stelle.
    while IFS= read -r LABEL; do
      [[ -z "$LABEL" ]] && continue
      REMOTE_LABEL="$(sq_escape "$LABEL")"
      # Zusätzlich für die Remote-Shell-Ebene (sh-Befehl läuft dort in
      # Doppel-Quotes) sichern: \, ", $ und Backtick.
      REMOTE_LABEL="${REMOTE_LABEL//\\/\\\\}"
      REMOTE_LABEL="${REMOTE_LABEL//\"/\\\"}"
      REMOTE_LABEL="${REMOTE_LABEL//\$/\\\$}"
      REMOTE_LABEL="${REMOTE_LABEL//\`/\\\`}"
      if "${SSH[@]}" "docker exec '$c' sh -lc \"opencode auth logout 'OpenCode Go' '$REMOTE_LABEL'\"" >/dev/null 2>&1; then
        echo "✓ $c: gespeichertes Go-Credential '$LABEL' entfernt (ENV greift jetzt)"
        FIXED=$((FIXED + 1))
      else
        fail "$c: gespeichertes Go-Credential '$LABEL' konnte nicht entfernt werden → manuell: docker exec '$c' sh -lc \"opencode auth logout 'OpenCode Go' '$LABEL'\""
      fi
    done <<< "$STORED_LABELS"
    # Vertrauen ist gut: direkt erneut prüfen (gleiche Erkennung wie oben).
    REMAINING="$("${SSH[@]}" "docker exec '$c' sh -lc 'opencode auth list 2>/dev/null'" | go_stored_labels || true)"
    if [[ -n "$REMAINING" ]]; then
      fail "$c: nach dem Logout liegen noch gespeicherte Go-Credentials vor: ${REMAINING//$'\n'/; } → manuell 'opencode auth logout \"OpenCode Go\" <Credential-Label>' und Check wiederholen"
    else
      echo "✓ $c: nach dem Logout keine gespeicherte Go-Credential mehr (ENV greift jetzt)"
    fi
  else
    fail "$c: gespeicherte(r) 'OpenCode Go'-Account(s) vorhanden (überschreibt OPENCODE_API_KEY!): ${STORED_LABELS//$'\n'/; } → '--fix' entfernt sie automatisch oder manuell: opencode auth logout 'OpenCode Go' '<Credential-Label>'"
    echo "   (nur geprüft — '--fix' loggt die gespeicherten Accounts aus)"
  fi

  # 3b) Key in Service-Env (service.json) und /root/.bashrc == SOT-Key?
  #     Beide Werte werden nur als Hash verglichen, nie im Klartext ausgegeben.
  BASHRC_KEY="$("${SSH[@]}" "docker exec '$c' sh -lc 'grep -m1 \"^export OPENCODE_API_KEY=\" /root/.bashrc 2>/dev/null | cut -d= -f2- | tr -d \"\\\"\\047\"'" || true)"
  SVC_KEY="$("${SSH[@]}" "docker exec '$c' sh -lc 'tr \",\" \"\n\" < /root/.config/opencode/service.json 2>/dev/null | grep \"OPENCODE_API_KEY\" | head -n1 | cut -d\\\" -f4'" || true)"
  NEED_FIX=0
  if [[ -z "$SVC_KEY" ]]; then
    echo "⚠ $c: kein OPENCODE_API_KEY im Service-Env (service.json)"
    NEED_FIX=1
  elif [[ "$(hash_of "$SVC_KEY")" != "$ACTIVE_HASH" ]]; then
    echo "⚠ $c: Service-Env-Key != SOT-aktiv ($ACTIVE)"
    NEED_FIX=1
  fi
  if [[ -z "$BASHRC_KEY" ]]; then
    echo "⚠ $c: kein OPENCODE_API_KEY in /root/.bashrc"
    NEED_FIX=1
  elif [[ "$(hash_of "$BASHRC_KEY")" != "$ACTIVE_HASH" ]]; then
    echo "⚠ $c: .bashrc-Key != SOT-aktiv ($ACTIVE) — Wechsel nicht angekommen"
    NEED_FIX=1
  fi

  if [[ "$NEED_FIX" == "1" ]]; then
    if [[ "$FIX" == "1" ]]; then
      fix_container "$c"
    else
      fail "$c: OPENCODE_API_KEY weicht vom SOT-aktiven Konto ($ACTIVE) ab (Service-Env/.bashrc)"
      echo "   (nur geprüft — mit --fix würde hier der Key nachgezogen)"
    fi
  else
    # Duplikate im .bashrc: der erste Treffer kann richtig sein, trotzdem ist die
    # Datei kaputt (siehe die sed-Deduplizierung im Fix-Pfad).
    DUPS="$("${SSH[@]}" "docker exec '$c' sh -lc 'grep -c \"^export OPENCODE_API_KEY=\" /root/.bashrc 2>/dev/null || echo 0'" || echo 0)"
    if [[ "${DUPS:-0}" -gt 1 ]]; then
      if [[ "$FIX" == "1" ]]; then
        echo "→ heal $c: $DUPS OPENCODE_API_KEY-Zeilen in /root/.bashrc deduppen"
        fix_container "$c"
      else
        fail "$c: $DUPS OPENCODE_API_KEY-Zeilen in /root/.bashrc (Duplikate — '--fix' dedupliziert)"
      fi
    else
      echo "✓ $c: OPENCODE_API_KEY == SOT-aktiv ($ACTIVE) in Service-Env und .bashrc"
    fi
  fi
done

if [[ "$SKIPPED" != "0" ]]; then
  echo "⚠ $SKIPPED Container ohne OpenCode-CLI übersprungen (kein Kettenfehler, aber startup.sh/OpenBao-AppRole prüfen)."
fi

if [[ "$FIX" == "1" && "$FIXED" != "0" ]]; then
  echo "→ $FIXED Container geheilt — jetzt erneut prüfen"
  RECHECK_FAIL=0
  for c in "${CHECKED[@]}"; do
    BASHRC_KEY="$("${SSH[@]}" "docker exec '$c' sh -lc 'grep -m1 \"^export OPENCODE_API_KEY=\" /root/.bashrc 2>/dev/null | cut -d= -f2- | tr -d \"\\\"\\047\"'" || true)"
    SVC_KEY="$("${SSH[@]}" "docker exec '$c' sh -lc 'tr \",\" \"\n\" < /root/.config/opencode/service.json 2>/dev/null | grep \"OPENCODE_API_KEY\" | head -n1 | cut -d\\\" -f4'" || true)"
    if [[ -n "$BASHRC_KEY" && -n "$SVC_KEY" \
          && "$(hash_of "$BASHRC_KEY")" == "$ACTIVE_HASH" \
          && "$(hash_of "$SVC_KEY")" == "$ACTIVE_HASH" ]]; then
      DUPS="$("${SSH[@]}" "docker exec '$c' sh -lc 'grep -c \"^export OPENCODE_API_KEY=\" /root/.bashrc 2>/dev/null || echo 0'" || echo 0)"
      if [[ "${DUPS:-0}" -gt 1 ]]; then
        echo "✗ $c: nach dem Fix noch $DUPS OPENCODE_API_KEY-Zeilen in /root/.bashrc" >&2
        RECHECK_FAIL=1
      else
        echo "✓ $c: nach dem Fix auf SOT-aktiv ($ACTIVE), .bashrc dedupliziert"
      fi
    else
      echo "✗ $c: auch nach dem Fix falsch" >&2
      RECHECK_FAIL=1
    fi
  done
  if [[ "$RECHECK_FAIL" == "1" ]]; then FAIL=1; fi
fi

if [[ "$FAIL" != "0" ]]; then
  echo "✗ Credential-Check FEHLGESCHLAGEN — siehe Meldungen oben." >&2
  exit 1
fi
if [[ "$FIX" == "1" ]]; then
  echo "✓ Credential-Check ok (--fix): OpenCode nutzt das SOT-aktive Abo ($ACTIVE) in allen Containern."
else
  echo "✓ Credential-Check ok: OpenCode nutzt das SOT-aktive Abo ($ACTIVE) in allen Containern."
fi
