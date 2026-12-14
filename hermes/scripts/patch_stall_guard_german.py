#!/usr/bin/env python3
"""Deutsche Ankuendigungen im Stall-Guard erkennen.

Hermes faengt am Turn-Ende ab, wenn eine Antwort *keinen* Werkzeugaufruf macht
und auf eine angekuendigte naechste Aktion endet: der Guard fragt dann nach
("mach es jetzt") statt den Turn zu beenden. Die Muster dafuer
(`_TRAILING_CONTINUE_INTENT_RE` in ``agent/agent_runtime_helpers.py``) sind
englisch und thai — deutsche Saetze liefen durch, der Turn endete mit dem
Versprechen und nichts wurde ausgefuehrt.

Belegt (YAZIO, 12.12.2026): "Ich versuche es jetzt nochmal. Zuerst suche ich
die Produkte in YAZIO, dann trage ich das Abendessen ein." — Guard griff nicht,
weil nur "ich <verb>" bekannt war, nicht die im Deutschen uebliche Umstellung
"<verb> ich".

Der Patch ergaenzt beide Formen (ich werde/trage/... und versuche ich/trage
ich/...) plus die Fuellwoerter Moment/Sekunde/Augenblick. Falsch-Positive sind
billig: der Guard fragt hoechstens zweimal pro Turn nach.

Idempotent; bricht den Build ab, wenn Upstream die Ankerzeile umformuliert hat.
"""

from __future__ import annotations

import pathlib
import sys

TARGET = pathlib.Path("/opt/hermes/agent/agent_runtime_helpers.py")

ANCHOR = '    r"|\\bnow i(?:\'[\\u2019]ll| will)\\b|\\bnext[,:] i\\b")'

MARKER = "Deutsch: angekuendigte naechste Aktion am Textende"

BLOCK = '''    # Deutsch: angekuendigte naechste Aktion am Textende ("Ich trage das jetzt
    # in YAZIO ein.", "Zuerst suche ich die Produkte ...", "Moment.")
    r"|\\bich (?:werde|versuche|korrigiere|wiederhole|trage|logge|suche|mache"
    r"|pr(?:ü|ue)fe|schaue|starte|lege|f(?:ü|ue)ge|erg(?:ä|ae)nze|aktualisiere"
    r"|erfasse|notiere|buche|hole|speichere|lade|setze|öffne|oeffne)\\b"
    r"|\\b(?:versuche|korrigiere|wiederhole|trage|logge|suche|mache|pr(?:ü|ue)fe"
    r"|schaue|starte|lege|f(?:ü|ue)ge|erg(?:ä|ae)nze|aktualisiere|erfasse|notiere"
    r"|buche|hole|speichere|lade|setze|öffne|oeffne)\\s+(?:es\\s+)?(?:jetzt\\s+"
    r"|gleich\\s+|zuerst\\s+|nochmal\\s+)?ich\\b"
    r"|\\b(?:einen )?moment\\b|\\bsekunde\\b|\\baugenblick\\b"'''


def main() -> int:
    if not TARGET.is_file():
        print(f"FEHLER: {TARGET} nicht gefunden", file=sys.stderr)
        return 1

    src = TARGET.read_text(encoding="utf-8")

    if MARKER in src:
        print("stall-guard: deutsche Muster bereits vorhanden")
        return 0

    lines = src.splitlines(keepends=True)
    target_idx = None
    for idx, line in enumerate(lines):
        stripped = line.strip()
        # Letzte Alternative des Detektors: r"|...|\bnext[,:] i\b)"
        if stripped.startswith('r"|') and "next[,:] i" in stripped and stripped.endswith('\\b)"'):
            target_idx = idx
            break

    if target_idx is None:
        print(
            "FEHLER: Abschlusszeile des Detektors (next[,:] i) nicht in "
            "agent_runtime_helpers.py gefunden. Upstream hat den Detektor "
            "umformuliert — Patch anpassen (nicht entfernen), sonst enden "
            "deutsche Ankuendigungen weiter ohne Werkzeugaufruf.",
            file=sys.stderr,
        )
        return 1

    old_line = lines[target_idx].rstrip("\n")
    # Gruppe und String schliessen: aus  r"|...next[,:] i\b)"  wird
    #   r"|...next[,:] i\b"  + deutsche Alternativen +  r")"
    lines[target_idx] = old_line[:-2] + '"\n' + BLOCK + '\n    r")"\n'

    TARGET.write_text("".join(lines), encoding="utf-8")
    print("stall-guard: deutsche Continue-Intent-Muster ergaenzt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
