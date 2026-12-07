# Wecker-Routine: Klima 30 min vorher auf 19 °C

[[2026-12-07]]

Ursprungsauftrag (Sprachdiktat, wortgetreu): *„Erstelle eine Aufgabe, die OpenCode
erledigen soll. Das ist nämlich eine Schlaf- also Weckerroutine. Die startet vor
dem Wecker, die mit der Portastatiklimaanlage bei 21 Grad, das so umgestellt
werden für 19 Grad."* — interpretiert als: Routine, die **vor dem Wecker** startet
und die tragbare Klimaanlage von 21 °C auf **19 °C** stellt
(„Portastatiklimaanlage" = Sprach-Garbler für **PortaSplit-Klimaanlage**).

## Beteiligte Entities

| Rolle | Entity |
|---|---|
| Klimaanlage (Midea PortaSplit, Area Wohnküche) | `climate.153931629248029_climate` |
| Wecker-Quelle (Handy S25 Ultra, SleepAsAndroid) | `sensor.s25_ultra_next_alarm` (device_class timestamp) |
| Alarm-Event-Sensor (Snooze-sicheres Warten) | `sensor.sleepasandroid_sleepasandroid_2` |
| Vorlauf-Automation (umgebaut, ID unverändert) | `automation.wecker_30_min_vorher_klima_vorheizen` (id `1782400000001`) |
| Vorlauf-Skript (umgebaut) | `script.schlaf_klima_vorlauf` |
| Vorlauf-Flag (Lifecycle unverändert) | `input_boolean.klima_aufwaermen_aktiv` |
| Guards | `input_select.portasplit_standort`, `person.carsten`, `binary_sensor.fenstergruppe_zimmer`, `input_boolean.wecker_aktiv` |

Die Voice-PE-Box (`home_assistant_voice_0af9dd`) speichert ihre Alarme lokal
(kein Alarm-Entity, `assist_satellite` ohne Alarm-Attribute) — der echte Wecker
läuft über das Handy, daher ist `sensor.s25_ultra_next_alarm` die Wecker-Quelle.

## Trigger-Zeitpunkt: 30 min vor dem Wecker

Begründung: Der Offset ist in dieser Installation etabliert (die umgebaute
Automation hieß bereits „30 min vorher" und folgt dem Namensschema
`WECKER | 30 min vorher = …`); 30 Minuten reichen der Klima, sich auf 19 °C
einzupendeln, ohne die Nacht-Temperatur vorher merklich zu stören.
Trigger-Template (bewährtes Muster der Kette):

```jinja
{{ states('sensor.s25_ultra_next_alarm') not in ['unknown', 'unavailable', '', none]
   and 0 < (as_timestamp(states('sensor.s25_ultra_next_alarm'))
            - as_timestamp(now())) <= 1800 }}
```

## Was geändert wurde (Nutzer-Entscheidungen via Question-Tool)

1. **Bestehende Automation auf 19 °C umbauen** (keine zweite Automation → keine
   Trigger-Kollision mit der alten heat-23-°C-Logik).
2. **Nur Solltemperatur 19 °C setzen** — HVAC-Modus und Lüftermodus werden nicht
   angefasst (in `heat` heizt sie nur bis 19 statt 23, in `cool` kühlt bis 19).
3. **Nach Wecker-Ende bleibt 19 °C stehen** — kein Restore.

Konkret in `/etc/docker/homeassistant/` (Commit `3e7ceba4`, +35/−57):

- **automations.yaml** (`1782400000001`): neuer alias
  „WECKER | 30 min vorher = Klima auf 19 Grad", aktualisierte description,
  Trigger unverändert; Guards reduziert (Luftermodus-Guard und
  `numeric_state below: 23` entfernt — beides galt nur für das alte Heizen);
  Action unverändert (`script.turn_on` → `script.schlaf_klima_vorlauf`).
- **scripts.yaml** (`schlaf_klima_vorlauf`): `choose` mit `set_hvac_mode heat` /
  `set_temperature 23` / `set_fan_mode low` **entfernt** (inkl. des
  latent buggy Heizungs-Fallbacks, der `script.turn_on` mit `data` statt
  `variables` nutzte) — ersetzt durch einen Verfügbarkeits-`if`-Guard plus
  `climate.set_temperature 19`. Das snooze-sichere `wait_for_trigger`
  (bis `alarm_alert_dismiss` oder `sleep_tracking_stopped`, Timeout 8 h,
  `continue_on_timeout`) und der Flag-Lifecycle bleiben unverändert.
  Icon YAML/Registry: `mdi:fire` → `mdi:snowflake-melt`.

## Fehlzustände

- **Klima `off`**: Vorlauf setzt nichts, schaltet nicht ein — die Solltemperatur
  wird nicht an eine ausgeschaltete Anlage durchgereicht (Vermeidung, dass die
  Integration sie ggf. einschaltet).
- **Klima `unavailable`/`unknown`**: Vorlaufzweig greift nicht (kein Fallback auf
  die Zimmer-Heizung mehr).
- In beiden Fällen bleibt die Anlage unangetastet; dokumentiert in der
  Automation-description.

## Registry (Pflicht-Schritte)

- Automation: Icon `mdi:thermometer-minus`, Kategorie „Wecker"
  (`01HXAPP00PSD59E34BHQCRARJ1`), Labels unangetastet (waren bereits
  Superset inkl. `ai_made`).
- Script: Icon `mdi:snowflake-melt`, Kategorie „Klima"
  (`01M6KRTQ8ZBSZSWVF4NEM9D5P2`), Labels unangetastet (Superset inkl. `ai_made`).
- Abschließender `ha_registry.py check`: 0 fehlende Icons/Labels/Kategorien.

## Test (Live, 2026-12-07)

- `check_config`: EXIT 0, keine Fehler.
- Trigger-Template via `/api/template` gerendert → `False` (Wecker morgen
  06:00, Delta > 1800 s), kein Template-Fehler.
- `script/turn_on script.schlaf_klima_vorlauf` manuell: Skript lief bis in den
  Wait (`current: 1`, Flag `on`), `set_temperature 19` fehlerfrei; danach
  `script/turn_off` + Flag aus — final Skript `off`, Flag `off`.
- Klima vorher/nachher: `temperature 19.0`, `hvac_mode heat`, `fan_mode auto`
  (zustandsidentisch — Aufruf war geräteseitig No-op, Pipeline aber geprüft).
- Automations-State nach Reload: `on`, friendly_name neu, `last_triggered`
  2026-12-07T05:31:14Z (morgendlicher Lauf der alten Logik vor dem Umbau).

## Stand nach Grading (unabhängige Prüfung, PASS)

- Beide YAML-Blöcke exakt wie beschrieben; Commit `3e7ceba4` enthält nur die
  beiden Dateien; kein Remote im `/etc/docker`-Repo (Commit bleibt lokal).
- Klima aktuell: state `off`, target 19.0, Raum 22 °C → der `off`-Fehlzustand
  ist live abgedeckt (nichts wird eingeschaltet).
- Host-Repo-Rauschen (uncommitted, nicht Teil dieses Commits):
  `homeassistant/scripts.yaml` 1 Zeile („HERMES | Assist öffnen", Altlast einer
  früheren Naming-Session) und `.storage/lovelace.dashboard_default`.

## Rollback

```bash
git -C /etc/docker revert 3e7ceba4   # auf dem Host (CT 100)
# automation.reload + script.reload danach
```

Zeitfenster ändern: die `1800` im Trigger-Template (Sekunden).
