#!/usr/bin/env python3
"""Erlaubt einen echten ntfy-Titel pro Nachricht.

Der ntfy-Adapter setzt nur ``Content-Type`` und ``X-Tags``; jede Nachricht
erscheint auf dem Handy unter dem Topic-Namen statt unter einem Titel. Fuer
Timer/Erinnerungen ist aber genau der Zweck ("Zahnarzt") der interessante Teil.

Der Patch fuehrt eine erste Zeile ``TITLE: <Thema>`` ein: sie wird zum
HTTP-Header ``X-Title``, der Rest der Nachricht bleibt der Text. Ohne die
Markerzeile wird nichts veraendert — normale Antworten laufen unveraendert
durch.

Der Patch ist idempotent und bricht den Image-Build ab, wenn Upstream die
Ankerzeilen umformuliert hat.
"""

from __future__ import annotations

import pathlib
import sys

TARGET = pathlib.Path("/opt/hermes/plugins/platforms/ntfy/adapter.py")

HELPER_ANCHOR = "def _truncate_body(message: str, *, context: str) -> bytes:"
HELPER = '''def _split_title_marker(message: str) -> tuple[str, str]:
    """Erste Zeile ``TITLE: …`` wird zum ntfy-Titel, der Rest bleibt Nachricht.

    Marker nur am Zeilenanfang und nur, wenn danach noch Text folgt — sonst
    bleibt die Nachricht unveraendert (kein stiller Textverlust).
    """
    first, sep, rest = message.partition("\\n")
    if sep and first.strip().lower().startswith("title:"):
        title = first.split(":", 1)[1].strip()
        if 0 < len(title) <= 120 and rest.strip():
            return title, rest.strip()
    return "", message


'''

SEND_OLD = '''        headers = _publish_headers(self._token, bool((self.config.extra or {}).get("markdown", False)))
        if len(content) > self.MAX_MESSAGE_LENGTH:'''

SEND_NEW = '''        headers = _publish_headers(self._token, bool((self.config.extra or {}).get("markdown", False)))
        _title, content = _split_title_marker(content)
        if _title:
            headers["X-Title"] = _title
        if len(content) > self.MAX_MESSAGE_LENGTH:'''


def main() -> int:
    if not TARGET.is_file():
        print(f"FEHLER: {TARGET} nicht gefunden", file=sys.stderr)
        return 1

    src = TARGET.read_text(encoding="utf-8")

    if "_split_title_marker" in src:
        print("ntfy-adapter: TITLE-Marker bereits gepatcht")
        return 0

    missing = [name for name, needle in (
        ("_truncate_body", HELPER_ANCHOR), ("send-headers", SEND_OLD),
    ) if needle not in src]
    if missing:
        print(
            "FEHLER: Anker im ntfy-Adapter nicht gefunden "
            f"({', '.join(missing)}). Upstream hat den Code umformuliert — "
            "Patch anpassen (nicht entfernen), sonst gibt es keinen Titel.",
            file=sys.stderr,
        )
        return 1

    src = src.replace(HELPER_ANCHOR, HELPER + HELPER_ANCHOR, 1)
    src = src.replace(SEND_OLD, SEND_NEW, 1)
    TARGET.write_text(src, encoding="utf-8")
    print("ntfy-adapter: TITLE-Marker -> X-Title gepatcht")
    return 0


if __name__ == "__main__":
    sys.exit(main())
