#!/usr/bin/env python3
"""Macht das Request-Body-Limit des Hermes-API-Servers per ENV konfigurierbar.

Upstream verdrahtet in ``gateway/platforms/api_server.py`` ein festes Limit::

    MAX_REQUEST_BYTES = 10_000_000  # 10 MB — accommodates long agent ...

Fuer Open WebUI ist das zu klein: Open WebUI schickt Bilder als base64 im
Body von ``/v1/chat/completions`` (rund 33 % Aufschlag gegenueber der Datei).
Zwei normale Screenshots sprengen die 10 MB, Hermes antwortet dann mit
``HTTP 413`` und ``{"code": "body_too_large"}`` — der Fehler erscheint in
Open WebUI als "Request body too large".

Der Patch ersetzt die Konstante durch einen ENV-Read. Ist die ENV nicht
gesetzt, bleibt der Upstream-Default (10 MB) aktiv.

Der Patch ist idempotent und bricht den Image-Build ab, wenn Upstream die
Zeile umformuliert hat — dann muss der Patch angepasst, nicht entfernt werden.
"""

from __future__ import annotations

import pathlib
import re
import sys

TARGET = pathlib.Path("/opt/hermes/gateway/platforms/api_server.py")
# Ganze Zeile inkl. Upstream-Kommentar ersetzen, damit kein irrefuehrendes
# "# 10 MB ..." neben dem neuen Limit stehen bleibt.
OLD_RE = re.compile(r"^MAX_REQUEST_BYTES = 10_000_000.*$", re.MULTILINE)
NEW = (
    'MAX_REQUEST_BYTES = int(os.getenv("HERMES_API_MAX_REQUEST_BYTES", "10000000"))'
    "  # ENV-gesteuert, Default = Upstream (10 MB)"
)


def main() -> int:
    if not TARGET.is_file():
        print(f"FEHLER: {TARGET} nicht gefunden", file=sys.stderr)
        return 1

    src = TARGET.read_text(encoding="utf-8")

    if NEW in src:
        print("api_server.py: Body-Limit bereits gepatcht")
        return 0

    if OLD_RE.search(src) is None:
        print(
            "FEHLER: 'MAX_REQUEST_BYTES = 10_000_000' nicht in api_server.py "
            "gefunden. Upstream hat die Zeile umformuliert — Patch anpassen "
            "(nicht entfernen), sonst greift HERMES_API_MAX_REQUEST_BYTES nicht.",
            file=sys.stderr,
        )
        return 1

    if "\nimport os\n" not in src and "\nimport os," not in src:
        print("FEHLER: kein 'import os' in api_server.py — Patch anpassen", file=sys.stderr)
        return 1

    TARGET.write_text(OLD_RE.sub(NEW, src, count=1), encoding="utf-8")
    print("api_server.py: Body-Limit gepatcht (ENV HERMES_API_MAX_REQUEST_BYTES)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
