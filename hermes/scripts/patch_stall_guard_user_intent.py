#!/usr/bin/env python3
"""Stall-Guard: Nutzer-Absicht statt Modell-Formulierung pruefen.

Hermes faengt Turns ab, die ohne Werkzeugaufruf mit einer angekuendigten
Aktion enden ("Ich trage das jetzt ein."). Der Detektor
``trailing_continue_intent`` matcht aber nur feste Formulierungen; jede neue
Wortwahl ("Lass mich das kurz machen.", "Das erledige ich gleich.") rutscht
durch und der Auftrag ist verloren.

Dieser Patch ergaenzt eine zweite, absichtsbasierte Bedingung: Hat der Nutzer
in seiner Nachricht eine Handlung verlangt ("trage ... ein", "logge ...",
"versuch es nochmal", "ergaenze ...") und der Turn endet ohne jeden
Werkzeugaufruf, wird ebenfalls nachgefasst (gleiches Limit: 2 pro Turn).

Bewusst grob: ein Fehlalarm kostet eine Modellrunde, ein uebersehener Treffer
kostet den kompletten Auftrag.

Idempotent; bricht den Image-Build ab, wenn Upstream die Anker umformuliert.
"""

from __future__ import annotations

import pathlib
import sys

TARGET = pathlib.Path(
    sys.argv[1] if len(sys.argv) > 1 else "/opt/hermes/agent/turn_final_response.py"
)

IMPORT_ANCHOR = "import logging\n"
# Hinweis: turn_final_response.py importiert `Any` bereits selbst
# ("from typing import Any, Callable, ..." direkt nach "import logging").
IMPORT_NEW = "import logging\nimport os\nimport re\n"

DEF_ANCHOR = "def finish_text_response("

HELPER = '''# Deutsch: Absicht des Nutzers statt Formulierung des Modells. Wenn in der
# Nutzer-Nachricht eine Handlung verlangt wird und der Turn ohne jeden
# Werkzeugaufruf endet, ist die Antwort fast immer eine blosse Ankuendigung.
_USER_ACTION_RE = re.compile(
    r"\\b(?:"
    r"trag|eintrag|logg|speicher|erfass|notier|buch|hol|such"
    r"|erg(?:\\u00e4|ae)nz|aktualisier|leg|f(?:\\u00fc|ue)g|mach|starte|setz|schalt"
    r"|(?:\\u00f6|oe)ffne|pr(?:\\u00fc|ue)f|schau|versuch|korrigier|l(?:\\u00f6|oe)sch"
    r"|schick|send|zeig|nenn|berechn|erstell|anleg|wiederhol|nochmal|erneut"
    r"|erledig|k(?:\\u00fc|ue)mmer|bearbeit|eingeb|einpfleg|hinterleg|vorbereit"
    r")\\w*\\b",
    re.IGNORECASE,
)

# Wie oft ein Turn hoechstens nachgefasst wird. Zwei Nachfragen reichten nicht:
# jede Nachfrage bringt den Agenten oft nur einen Schritt weiter
# (tool_search -> tool_describe -> Aufruf), dann endet er wieder mit einer
# Ankuendigung. 4 ist per ENV anpassbar.
_STALL_NUDGE_CAP = max(1, int(os.getenv("HERMES_STALL_NUDGE_CAP", "4")))


def user_requested_action(user_message: Any) -> bool:
    """True, wenn die Nutzer-Nachricht eine Handlung verlangt (deutsch).

    Interne Aufgaben (Follow-up-Vorschlaege "### Task: Predict ...", Verdichtungs-
    Zusammenfassungen, Systemzeilen) sind KEINE Nutzer-Absicht: sie wuerden den
    Agenten sonst dazu bringen, eine fremde Aufgabe auszufuehren.

    Akzeptiert auch OpenAI-Multimodal-Nachrichten (Liste aus Text-/Bild-Teilen);
    dann zaehlen nur die Text-Teile. Alles andere fällt auf ``str(...)`` zurueck.
    """
    if user_message is None:
        text = ""
    elif isinstance(user_message, list):
        text = " ".join(
            part.get("text", "")
            for part in user_message
            if isinstance(part, dict) and part.get("type") in (None, "text")
        )
    else:
        text = str(user_message)
    text = text.strip()
    if not text or text.startswith("[System:"):
        return False
    if len(text) > 800 or text.startswith("#") or "### Task:" in text:
        return False
    return bool(_USER_ACTION_RE.search(text))


'''

STALL_OLD = """    _stall_text = agent._strip_think_blocks(final_response or "")
    _stall_continue_intent = (
        bool(getattr(agent, "_stall_guards", True))
        and agent.valid_tool_names
        and codex_ack_continuations < 2
        and (
            trailing_continue_intent(_stall_text)
            or (bool(_promoted) and promoted_reasoning_announces_action(_stall_text))
        )
    )"""

STALL_NEW = """    _stall_text = agent._strip_think_blocks(final_response or "")
    # Nur fuer den Intent-Guard: hat dieser Turn ueberhaupt Werkzeuge ausgefuehrt?
    _stall_tool_rows = tool_results_this_turn(messages)
    _stall_continue_intent = (
        bool(getattr(agent, "_stall_guards", True))
        and agent.valid_tool_names
        and codex_ack_continuations < 2
        and (
            trailing_continue_intent(_stall_text)
            or (bool(_promoted) and promoted_reasoning_announces_action(_stall_text))
            # Absicht des Nutzers: greift nur, wenn der Turn noch NICHTS getan hat.
            # Sonst wuerde eine fertige Antwort nach erledigter Arbeit erneut
            # nachgefasst und der Nutzer bekaeme "bereits oben berichtet".
            or (user_requested_action(user_message) and _stall_tool_rows == 0)
        )
    )"""

MARKER = "_STALL_NUDGE_CAP"


def main() -> int:
    if not TARGET.is_file():
        print(f"FEHLER: {TARGET} nicht gefunden", file=sys.stderr)
        return 1

    src = TARGET.read_text(encoding="utf-8")

    if MARKER in src:
        print("turn_final_response: Intent-Guard bereits gepatcht")
        return 0

    for name, needle in (
        ("import logging", IMPORT_ANCHOR),
        ("finish_text_response", DEF_ANCHOR),
        ("stall-intent-block", STALL_OLD),
    ):
        if needle not in src:
            print(
                f"FEHLER: Anker '{name}' nicht gefunden. Upstream hat den Code "
                "umformuliert — Patch anpassen (nicht entfernen), sonst greift "
                "der Intent-Guard nicht.",
                file=sys.stderr,
            )
            return 1

    src = src.replace(IMPORT_ANCHOR, IMPORT_NEW, 1)
    src = src.replace(DEF_ANCHOR, HELPER + DEF_ANCHOR, 1)
    src = src.replace(STALL_OLD, STALL_NEW, 1)

    # Nudge-Limit 2 -> _STALL_NUDGE_CAP (4): zwei Nachfragen reichten nicht,
    # weil jede Nachfrage den Agenten oft nur einen Schritt weiterbringt.
    src = src.replace(
        "codex_ack_continuations < 2", "codex_ack_continuations < _STALL_NUDGE_CAP"
    )
    src = src.replace(
        '"(%d/2)", codex_ack_continuations + 1,',
        '"(%d/%d)", codex_ack_continuations + 1, _STALL_NUDGE_CAP,',
    )
    src = src.replace(
        '"re-prompting (%d/2)"',
        '"re-prompting (%d/" + str(_STALL_NUDGE_CAP) + ")"',
    )

    TARGET.write_text(src, encoding="utf-8")
    print("turn_final_response: Intent-Guard (Nutzer-Absicht) gepatcht")
    return 0


if __name__ == "__main__":
    sys.exit(main())
