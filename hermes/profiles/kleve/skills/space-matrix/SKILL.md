---
name: space-matrix
description: PFICHT bei Aufgaben mit „OpenCode“/„delegiere“ und bei mehrstufigen Analyse-, Coding-, Automations-, Home-Assistant-, Server- oder Obsidian-Aufträgen. REST-Feuern ohne Warten im Turn, Status auf Nachfrage oder durch den Wächter, Rückfrage über Formular-Reply, Fortsetzen.
---

# OpenCode-Delegation (REST, ohne Warten im Turn)

**kleve-Zusatz (überschreibt das „wortgetreu“):** Fragen und Ergebnisse dem Vater in
einfacher Sprache vorlegen (keine Fachwörter, IDs, Befehle). Die exakten Auswahl-Werte
intern merken und für das Formular-Reply unverändert nutzen.

```bash
P=$(grep '^OPENCODE_SERVER_PASSWORD=' /opt/data/.env | cut -d= -f2- | sed 's/^"//; s/"$//'); test -n "$P" || exit 1
OC=${OC_SERVER_URL:-http://coder-carstenmueller2002-infrastructure:49374}
WS=/home/carstenmueller2002/opencode-coder-env/workspaces
DISPATCH="/opt/hermes/.venv/bin/python /opt/data/bin/oc-dispatch.py"
```

**Endpoint:** `$DISPATCH` leitet die OpenCode-URL aus `--dir` ab (oc-dispatch.py):
`$WS/general`, `$WS/general/health` und `$WS/tabletten` → General-Container
(`http://coder-carstenmueller2002-general:49374`), sonst Infrastructure-Container.
`OC_SERVER_URL` überschreibt das Mapping für alle Verzeichnisse. `OC` oben ist nur
der Default für direkte `curl`-Aufrufe — bei Workspaces im General-Container curl
mit `OC=http://coder-carstenmueller2002-general:49374` richten; den Dispatch selbst
übernimmt immer `$DISPATCH`.

**directory:** `$WS/general` (General-Container) · `$WS/general/health` und
`$WS/tabletten` (ebenfalls General-Container) · minijob (läuft derzeit im
Infrastructure-Container) · `$WS/infrastructure/{homeassistant,server-management,svelte,cleve}`

**Muster 0 — keine Eigenarbeit.** Delegierbar ⇒ sofort Muster 1, ohne Vorab-Nachforschung. Fehlende Parameter ⇒ EINE Rückfrage.

**Muster 1 — Auftrag geben, Turn NICHT offen halten**

Aufträge ans Haus in Kleve gehen an die Workspace-`directory` `/home/carstenmueller2002/opencode-coder-env/workspaces/infrastructure/cleve` (Pflicht-Pfad, sonst fehlen Home-Assistant-Kleve und SSH).

1) Auftrag und Versand in EINEM Aufruf. Das Modell setzt `$DISPATCH` selbst (Hestia-Tier):

Auftragsdatei ins Profil-Scratchpad schreiben, NICHT nach /tmp (/tmp liegt außerhalb des
erlaubten Schreibbereichs — der Schreibversuch wird verweigert).

Die Auftragsdatei (`oc-auftrag.txt`) ist ein WIEDERVERWENDETER fester Name und überdauert
frühere Sessions: Vor dem Neuschreiben IMMER zuerst `read_file` auf sie ausführen, dann den
neuen Auftrag komplett hineinschreiben (alter Inhalt ersetzen, nötigenfalls nützliche
Bestandteile wie Ziel-Infrastruktur-Zeilen in den neuen Text übernehmen). Ein blindes
Schreiben ohne vorheriges Lesen wird von `write_file` mit `stale_write_blocked` verweigert;
ein ungelöschtes Alt-Auftragsdokument würde sonst wortgetreu mitverschickt:

```bash
cat > /opt/data/profiles/kleve/cache/scratch/oc-auftrag.txt <<'EOF'
<Auftrag wortgetreu>. Bei Entscheidungen Question-Werkzeug nutzen, auf Antwort warten.
EOF
$DISPATCH --dir "<DIR>" --title "H: <kurz> <YYYYMMDD-HHMM>" --task-file /opt/data/profiles/kleve/cache/scratch/oc-auftrag.txt
```

Ausgabe: `SID=` (gilt für alle Fenster), `STATUS=new|reused|adopted|explicit`,
`PROMPT=sent|skipped`. `reused|adopted|skipped` sind normal; bei `skipped` direkt zu 2.

2) **Nicht warten.** Der Turn endet direkt nach dem Versand. Polling-Schleifen im Turn
   sterben am 180-s-Limit (`Command timed out after 180s`) — am 2026-11-11 hat genau das
   einen fertigen Bericht vernichtet. Das Status-Polling macht der Wächter (Filter
   `facharbeiter_waechter` am kleve-Modell) oder eine spätere Nachfrage (Muster 3). Fertig wird am Feld
   **`outcome`** von `GET /api/session/<sid>` erkannt, nie an `/api/session/active`
   (nicht generierende Sessions fehlen dort). Fragen nur über `…/<sid>/form`,
   nicht über `/api/form`.

3) Antwort an den Aufrufer:
- Vorgibt der Aufruf im System das WÄCHTER-PROTOKOLL (Wächter-Filter am kleve-Modell),
  antworte GENAU EINE Zeile und sonst nichts:
  `FACHARBEITER_DISPATCH sid=<SID> titel=<exakt der verwendete Titel>`
- Sonst (direktes Gespräch mit dem Vater): „Ist raus — der Facharbeiter ist dran. Du
  kannst den Chat schließen; der Bericht kommt später genau hierher und zusätzlich als
  Push aufs Handy. Wenn ich mich nicht melde, frag mich einfach nochmal (Muster 3).“
  Turn beenden.

**Muster 2 — Antwort zurückschreiben (Formular-Reply)**

Auslöser: Entweder meldet der Wächter `FACHARBEITER_FORM frm=<formID> key=<feld-key>
frage=<Frage + Optionen>` (dann sind Formular-Daten schon in der Hand), oder eine
Nachfrage/im eigenen Turn wird ein offenes Formular gefunden (Ablauf unten).

`curl -s -u "opencode:$P" -X POST -H 'Content-Type: application/json' -d '{"answer":{"<key>":"<Wert>"}}' "$OC/api/session/<sid>/form/<formID>/reply"` → Melden, dass die Antwort übergeben ist; das weitere Polling übernimmt wieder der Wächter bzw. eine spätere Nachfrage.

- **JSON-Quoting (Pitfall):** Werte mit typografischen Anführungszeichen („ “), Umlauten oder anderen Nicht-ASCII-Zeichen dürfen NICHT inline per `-d '{...}'` in die Shell geschrieben werden — die Shell/Curl-Quoting bricht dann mit `InvalidRequestError: Expected a valid JSON body`. Stattdessen die Payload mit Python `json.dump(..., ensure_ascii=False)` in eine Datei schreiben und mit `--data-binary @datei` senden. Erfolg zeigt sich als leerer 200-Body und anschließend leerem Formular (`{"data":[]}`).

- Ein Feld mit `custom: true` akzeptiert auch Werte, die nicht in der Optionsliste stehen (z. B. „22 °C“, wenn die Optionen nur 23/24/25 °C bieten). Den vom Vater genannten Wert dann wortgetreu als String senden, Format wie in den Optionen („22 °C“, nicht „22"). Bei `custom: false` (oder fehlendem Feld) nur einen der Optionswerte verwenden — sonst wird das Reply abgelehnt.

Kommt die Antwort als **neue Nachricht** (naechster Turn, z. B. in Open WebUI): **NIEMALS eine neue Session anlegen.** Es laeuft noch eine Facharbeiter-Session mit offenem Formular - die muss gefunden und beantwortet werden:

1) Laufende Sessions holen und je …/<sid>/form pruefen:
   curl -s -u "opencode:$P" "$OC/api/session/active"
   curl -s -u "opencode:$P" "$OC/api/session/<sid>/form"
   Die Session mit offenem Formular (frm_...) und passendem Thema ist die richtige.
2) Formular-Reply dorthin (Kommando oben) — fertig; Status-Abfragen macht danach der
   Wächter bzw. die naechste Nachfrage.
3) Nur wenn es KEINE Session mit offenem Formular gibt: **Fortsetzen mit `--sid` — und NUR die Antwort senden, niemals den ganzen Auftrag wiederholen:**
   `$DISPATCH --sid <sid> --title "<exakt derselbe Titel wie beim ersten Mal>" --text "Antwort des Vaters auf deine Rueckfrage: <nur die Antwort, ohne den Auftrag zu wiederholen>"`
   `--sid` setzt STATUS=explicit und trifft dieselbe Session; ihr Verlauf (Auftrag + Rueckfrage) bleibt voll erhalten. Den Auftrag wortgetreu erneut zu feuern erzeugt dagegen ein Duplikat in der Session und sieht fuer den Vater wie eine neue Session aus - verboten. Ein anderer Kurz-Titel oder `--sid` zu vergessen erzeugt eine zweite Session, und die Antwort geht verloren.

**Muster 3 — Status („Was läuft?“ / Wächter-Protokoll)**

EIN Status-Call pro Nachfrage, keine Schleife:
`S=$(curl -s -m 5 -u "opencode:$P" "$OC/api/session/<sid>")` (terminal mit `timeout=30`).

Fehlt die SID im Auftrag: erst in die Dispatch-Datei
`/opt/data/profiles/kleve/cache/scratch/dispatch.out` schauen — dort steht `SID=`, `TITLE=`
und `DIRECTORY=`. Liefert `GET /api/session/<sid>` `SessionNotFoundError`, ist die SID tot
(konnt den Lauf nicht anhand der ID finden) ⇒ NICHT „läuft noch“ rufen, sondern
`GET /api/session` listen und die Session per Titel-Muster der letzten Dispatches
(`H: … <Datum-Uhrzeit>`) neu bestimmen, dann mit der gefundenen SID weiter.

- `"outcome"` enthalten ⇒ letzte assistant-Message (`…/<sid>/message?limit=2`) holen und
  in einfacher Sprache berichten bzw. im Wächter-Fall als `FACHARBEITER_DONE` melden.
- `frm_` in `GET …/<sid>/form` ⇒ Frage stellen (Muster 2).
- Beides nicht ⇒ läuft noch. SID nicht in `/api/session/active` und kein `outcome` ⇒
  ebenfalls läuft noch (nicht generierende Sessions fehlen in `active`).

JSON-Form: Antwortkörper der Session- und Message-Endpunkte sind in `{"data": …}`
eingepackt — Felder immer über `.data` lesen (`outcome`, `title` unter
`.data.outcome`/`.data.title`, Messages unter `.data[]`). Beim Auswerten der Messages nur
den Eintrag mit `type=="assistant"` berichten — die Liste enthält auch `idle`-Events mit
eigenem `outcome`, die keinen Berichtstext tragen.

Wächter-Antwortformat (Wächter-Filter am kleve-Modell):
- `FACHARBEITER_DONE outcome=<succeeded|failed> bericht=<Ergebnis in einfacher Sprache>`
  (bei `failed`: klar sagen, was nicht geklappt hat)
- `FACHARBEITER_FORM frm=<formID> key=<feld-key> frage=<Frage + alle Optionen wortgetreu>`
- `FACHARBEITER_RUNNING` (wenn noch nicht fertig)

**Muster 4 — Fortsetzen/Abbrechen**

Fortsetzen: Muster 1 mit `--sid <sid>` statt über den Titel. `--force-prompt` nur für exakt
denselben Text. Abbrechen: `POST "$OC/api/session/<sid>/interrupt"`.

**Störungen**

- `STATUS=adopted-form` übernimmt eine Session mit offenem Formular im selben Verzeichnis.
  Das ist NUR richtig, wenn das neue Auftragstext die Antwort auf diese offene Frage IST —
  ODER das offene Formular genau die Rückfragen stellt, die der neue Auftrag ohnehin
  verlangt (z. B. Auftrag „frage erst, dann lege an“ und das Formular fragt bereits
  welches Gerät / welche Uhrzeit). Das entscheidet der FORMULAR-INHALT, nicht das
  Bauchgefühl: erst `GET …/<sid>/form` holen und die Frage(+Optionen) mit dem Auftrag
  abgleichen. Passt das Thema (Frage deckt den Auftrag ab) ⇒ Adoption ist korrekt: nichts
  interrupten, kein erneuter Prompt — die Formular-Fragen dem Vater direkt im Chat
  vorlegen (einfache Sprache) und die exakten Feld-Keys/Werte für das spätere Reply merken.
  Passt das Thema NICHT, ist es eine Fehl-Adoption: Session interrupten
  (`POST …/<sid>/interrupt`), Session löschen (`DELETE …/<sid>`), Registry-Einträge mit
  dieser SID entfernen, dann neu dispatchen. Nicht den Auftrag in die falsche Session
  laufen lassen.

  Verifikation der Löschung: Der `DELETE` kann mit leerem Body antworten, obwohl die
  Session weg ist (oder nicht). Der einzige zuverlässige Beweis, dass die
  Fehl-Adoption behoben ist, ist ein anschließender Dispatch mit `STATUS=new`
  (neue SID). Kommt stattdessen wieder `adopted`/`adopted-form`, ist die Session noch
  da — nochmals interrupten und löschen, nicht den Auftrag feuern. Registry-Einträge
  finden sich nicht über den Key (der ist ein Hash aus Verzeichnis+Text), sondern durch
  Durchsuchen der Registry-Werte nach der SID.

- Leerer erster Turn (`"finish":"error"`, leerer `content`) = Modell-/Providerfehler, nicht
  das Thema. Signatur und Vorgehen: `references/provider-fehler-und-session-modell.md`.
- Session-Modell statt Fleet-Tier ändern: `POST "$OC/api/session/<sid>/model"` mit
  `{"model":{"id":"…","providerID":"…","variant":"high"}}` (204), danach
  `--sid <sid> --force-prompt`.

**Home-Assistant Kleve — Ziel-Infrastruktur** (Aufträge des Vaters zu Licht/Heizung/Fenster zielen auf DIESE Instanz):

- HA läuft auf `cleve-docker` (192.168.178.52), Container `homeassistant`.
- Config per SSH auf `cleve-docker`: `/var/lib/docker/apps/homeassistant/automations.yaml`
  (Gehört uid 999 — Datei **in place** editieren, keine neuen root-Dateien anlegen, keine Rechte ändern).
- Nach jeder Änderung Automationen neu laden: `docker restart homeassistant`
  (auf cleve-docker), dann prüfen, dass HA wieder `Up` ist und die Automation aktiv ist.
- Das `homeassistant-kleve`-MCP eignet sich zum Lesen/Status; Anlegen/Ändern von Automationen
  geht über den SSH-Weg oben.

**Regeln**

- Session-Anlage und Prompt-Versand **nur** über `$DISPATCH`; nie selbst `POST /api/session`.
- Nie ein Modell im Auftrag nennen — die Auswahl gehört `$DISPATCH` (Hestia-Tier).
- **Der Turn wird NIE offen gehalten** — nach dem Versand endet er. Warten oder Pollen im
  Turn vernichtet den Bericht (Vorfall 2026-11-11). Das Status-Polling übernimmt der Wächter
  (Filter `facharbeiter_waechter`, am kleve-Modell hängend); ohne Wächter meldet der Facharbeiter
  sich auf Nachfrage (Muster 3). Rückfragen erreichen den Vater trotzdem — über die Zustellung
  des Wächters bzw. die nächste Nachricht des Vaters.
- Wiederholen ist gefährlos: identischen Auftrag erneut, es entsteht keine zweite Session.
- Kein Turn ohne Werkzeugaufruf: erst `$DISPATCH` feuern, dann melden.
- `skill_view` kann `content_returned:false` (Dedup) liefern — dann SKILL.md direkt lesen.
- Kein Selbstbau über diese Muster hinaus; Debugging zuerst `$OC/openapi.json`.
