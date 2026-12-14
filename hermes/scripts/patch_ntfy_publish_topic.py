#!/usr/bin/env python3
"""Laesst den ntfy-Adapter pro Ziel ein eigenes Topic adressieren.

Upstream faellt in ``plugins/platforms/ntfy/adapter.py`` fuer ``publish_topic``
auf das *Abo*-Topic zurueck::

    self._publish_topic = _extra_or_secret(...) or self._topic

Damit landet jede Nachricht immer auf dem Topic, das der Adapter abonniert
(``topic``) — ein Cron-Job kann also kein eigenes Topic ansteuern
(``deliver: "ntfy:timer"`` wuerde trotzdem auf ``hermes`` publizieren).

``send()`` rechnet ohnehin ``metadata["publish_topic"] or self._publish_topic or
chat_id``. Ohne den ``or self._topic``-Fallback greift also die ``chat_id`` des
Ziels — bei Antworten auf eingehende Nachrichten ist das genau das Abo-Topic,
bei Cron-Jobs das per ``deliver`` gewaehlte Topic.

Der Patch ist idempotent und bricht den Image-Build ab, wenn Upstream die Zeile
umformuliert hat.
"""

from __future__ import annotations

import pathlib
import sys

TARGET = pathlib.Path("/opt/hermes/plugins/platforms/ntfy/adapter.py")
OLD = (
    'self._publish_topic: str = _extra_or_secret(extra, "publish_topic", '
    '"NTFY_PUBLISH_TOPIC") or self._topic'
)
NEW = (
    'self._publish_topic: str = _extra_or_secret(extra, "publish_topic", '
    '"NTFY_PUBLISH_TOPIC")'
)


def main() -> int:
    if not TARGET.is_file():
        print(f"FEHLER: {TARGET} nicht gefunden", file=sys.stderr)
        return 1

    src = TARGET.read_text(encoding="utf-8")

    if OLD not in src:
        if NEW in src:
            print("ntfy-adapter: publish_topic-Fallback bereits entfernt")
            return 0
        print(
            "FEHLER: publish_topic-Zeile im ntfy-Adapter nicht gefunden. "
            "Upstream hat sie umformuliert — Patch anpassen (nicht entfernen), "
            "sonst publiziert jeder Cron-Job auf das Abo-Topic.",
            file=sys.stderr,
        )
        return 1

    TARGET.write_text(src.replace(OLD, NEW, 1), encoding="utf-8")
    print("ntfy-adapter: publish_topic-Fallback auf Abo-Topic entfernt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
