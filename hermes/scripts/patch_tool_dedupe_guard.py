#!/usr/bin/env python3
"""Verhindert doppelte mutierende Tool-Aufrufe im selben Turn.

Beobachtet bei YAZIO: derselbe Schreibaufruf (gleiches Tool, identische
Argumente) lief dreimal hintereinander durch — bei einem Ernaehrungs-Tracker
heisst das drei Portionen statt einer.

Hermes erkennt identische Aufrufe bereits, greift aber erst bei deutlich
hoeheren Schwellen (``no_progress_block_after`` = 5) und nur fuer Tools aus
``idempotent_tools``; MCP-Schreibwerkzeuge fallen durch.

Dieser Patch sperrt den ZWEITEN erfolgreichen Aufruf mit identischen
Argumenten pro Turn:

- nur nach einem ERFOLGREICHEN Aufruf (ein Retry nach Fehler bleibt erlaubt),
- Lese-Tools (``get_*``, ``list_*``, ``tool_search`` …) bleiben ausgenommen,
- pro Turn, wird mit ``reset_for_turn`` zurueckgesetzt.

Idempotent; bricht den Image-Build ab, wenn Upstream die Anker umformuliert.
"""

from __future__ import annotations

import pathlib
import sys

TARGET = pathlib.Path(
    sys.argv[1] if len(sys.argv) > 1 else "/opt/hermes/agent/tool_guardrails.py"
)

HELPER_ANCHOR = "def _canonical_json(value: Any) -> str:"

HELPER = '''_DEDUPE_READ_PREFIXES = (
    "get_", "list_", "search_", "find_", "read_", "show_", "describe_", "query_",
    "status", "count", "history", "view_", "check_", "fetch_", "download_",
)

_DEDUPE_EXEMPT = frozenset({
    "tool_search", "tool_describe", "memory", "skills_list", "skill_view",
    "clarify", "session_search",
})


def _dedupe_exempt(tool_name: str) -> bool:
    """Lese-/Meta-Tools duerfen mehrfach mit identischen Argumenten laufen."""
    name = (tool_name or "").strip()
    if name in _DEDUPE_EXEMPT:
        return True
    tail = name.rsplit("__", 1)[-1].rsplit(".", 1)[-1].lower()
    return tail.startswith(_DEDUPE_READ_PREFIXES)


'''

RESET_ANCHOR = "        self._halt_decision: ToolGuardrailDecision | None = None"
RESET_NEW = RESET_ANCHOR + """
        # Signaturen erfolgreicher mutierender Aufrufe dieses Turns.
        self._turn_successful_mutations: set[ToolCallSignature] = set()"""

BEFORE_ANCHOR = "        allow = ToolGuardrailDecision(tool_name=tool_name, signature=signature)"
BEFORE_NEW = BEFORE_ANCHOR + """
        # Derselbe erfolgreiche Schreibaufruf darf im Turn nicht wiederholt werden.
        if signature in self._turn_successful_mutations:
            return self._decide(
                "block", "identical_mutation_block", tool_name, 2, signature,
                message=(
                    f"Blocked {tool_name}: this exact call already succeeded earlier in this "
                    "turn with identical arguments. The change is already applied — do not "
                    "repeat it. Continue with the next step or report the result."
                ),
            )"""

AFTER_ANCHOR = "        warnings = self.config.warnings_enabled"
AFTER_NEW = AFTER_ANCHOR + """
        # Erfolgreiche Mutation merken (Fehlschlaege bleiben wiederholbar).
        if not failed and not _dedupe_exempt(tool_name):
            self._turn_successful_mutations.add(signature)"""

MARKER = "identical_mutation_block"


def main() -> int:
    if not TARGET.is_file():
        print(f"FEHLER: {TARGET} nicht gefunden", file=sys.stderr)
        return 1

    src = TARGET.read_text(encoding="utf-8")

    if MARKER in src:
        print("tool_guardrails: Dedupe-Guard bereits gepatcht")
        return 0

    checks = [
        ("_canonical_json", HELPER_ANCHOR),
        ("reset_for_turn", RESET_ANCHOR),
        ("before_call-allow", BEFORE_ANCHOR),
        ("after_call-warnings", AFTER_ANCHOR),
    ]
    for name, needle in checks:
        count = src.count(needle)
        if count != 1:
            print(
                f"FEHLER: Anker '{name}' {count}x gefunden (erwartet: 1). Upstream "
                "hat den Code umformuliert — Patch anpassen (nicht entfernen), "
                "sonst greift der Dedupe-Guard nicht.",
                file=sys.stderr,
            )
            return 1

    src = src.replace(HELPER_ANCHOR, HELPER + HELPER_ANCHOR, 1)
    src = src.replace(RESET_ANCHOR, RESET_NEW, 1)
    src = src.replace(BEFORE_ANCHOR, BEFORE_NEW, 1)
    src = src.replace(AFTER_ANCHOR, AFTER_NEW, 1)
    TARGET.write_text(src, encoding="utf-8")
    print("tool_guardrails: Dedupe-Guard (identische Mutationen) gepatcht")
    return 0


if __name__ == "__main__":
    sys.exit(main())
