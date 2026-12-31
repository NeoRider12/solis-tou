# Solis Time of Use – Akkus nachts schlafen legen

Steuert den „Time of Use“-Schalter (TOU) eines Solis RAI-3K-48ES-5G über die SolisCloud-API. Das läuft ganzjährig per GitHub Actions, ohne eigene Hardware. Gestartet wird stündlich und pünktlich von [cron-job.org](https://cron-job.org).

> Privates Hobbyprojekt, ohne Gewähr. Es schreibt Einstellungen in deinen Wechselrichter. Nutzung auf eigenes Risiko (siehe `LICENSE`).

> **Getestet mit:** Solis RAI-3K-48ES-5G und 4× Pylontech US5000. Andere Modelle oder Firmware-Stände können die Register anders belegen – vor dem ersten scharfen Lauf unbedingt Schritt 6 der Einrichtung durchgehen.

## Prinzip

Im Wechselrichter ist ein **Ladeslot mit 0,1 A** eingestellt. Ist TOU an, lädt der Wechselrichter in dieser Zeit minimal, und die Pylontech-BMS gehen schlafen. Das Skript prüft ab dem **Abendbeginn** stündlich den SOC und schaltet TOU ein, sobald er unter die Schwelle des Monats fällt. Morgens um 07:15 schaltet es TOU wieder aus.

**Monatsplan** (`MONATSPLAN` im Skript): Der Abendbeginn ist Sonnenuntergang −1 Std., jeweils der späteste Wert des Monats, auf die volle Stunde aufgerundet, plus 15 Minuten passend zum Lauftakt. So beginnt der Akkuschlaf nie, solange die Sonne noch laden könnte – **die Sonne hat Vorrang**. Berechnet für Norddeutschland (ca. 52° N), für andere Orte anpassen.

| Monat | Abend | SOC ≤ | ODSOC | FSOC |
|---|---|---|---|---|
| Jan | 17:15 | 40 % | 40 % | 20 % |
| Feb | 18:15 | 30 % | 30 % | 11 % |
| Mär | 18:15 (SZ 19:15) | 15 % | 15 % | 11 % |
| Apr | 20:15 | 15 % | 15 % | 11 % |
| Mai–Aug | 21:15 | 15 % | 15 % | 11 % |
| Sep | 20:15 | 15 % | 15 % | 11 % |
| Okt | 19:15 (WZ 17:15) | 15 % | 15 % | 11 % |
| Nov | 17:15 | 30 % | 30 % | 11 % |
| Dez | 16:15 | 40 % | 40 % | 20 % |

- **Abend** = Abendbeginn = Start Ladeslot 1 (SZ = solange Sommerzeit gilt, WZ = ab Winterzeit).
- **SOC ≤** = TOU an, sobald der SOC darunter fällt (gilt nur im Skript, kostet keine Schreibvorgänge).
- **ODSOC** = Entladegrenze (Overdischarge-SOC), bewusst gleich der Schwelle. **FSOC** = Zwangslade-SOC (Force-Charge-SOC), immer unter ODSOC. Beide schreibt das Skript in den Wechselrichter, siehe *Entladegrenze und Zwangslade-SOC*.

Ladeslot 1 läuft vom Abendbeginn bis **07:15** mit **0,1 A** – Beginn und Ende liegen genau auf den Startzeiten bei cron-job.org (Minute 15, `SLOT_MINUTE`). TOU aus ab 07:15, Aus-Sicherungen bis 10 Uhr. **Ausnahme November–Februar:** Winterschlaf, siehe unten.

- In der Prüfphase wird **nur eingeschaltet, nie ausgeschaltet**.
- **Ladeslot nachführen:** Morgens prüft das Skript, ob Ladeslot 1 zur kommenden Nacht passt, und setzt ihn bei Bedarf neu – nur bei einem neuen Abendbeginn und bei der Zeitumstellung, also ca. 8× im Jahr. Die SOC-Schwelle wird nie geschrieben, sie gilt nur im Skript. Entladezeiten und die Slots 2 und 3 bleiben unverändert.
- **Zeitumstellung:** erkennt das Skript selbst. Der Wechselrichter muss sich ebenfalls umstellen (Solis-App: *Daylight Saving* automatisch), weil die Slot-Zeiten in seiner Uhrzeit gelten.
- Eine Nacht zählt zum Tag, an dem sie beginnt. Die Nacht vom 31.01. auf den 01.02. gilt also noch als Januarnacht.

## Aufbau: öffentlich steuern, privat protokollieren

| Repository | Sichtbarkeit | Inhalt |
|---|---|---|
| dieses Repo (z. B. `solis-tou`) | **öffentlich** | Skript + Workflow. Öffentliche Repos verbrauchen keine Actions-Minuten. |
| `solis-protokoll` | **privat** | `protokoll/ereignisse.csv` und `PROTOKOLL.md`. Der Workflow schreibt dort hinein. |

Zugangsdaten stehen nie im Code, sondern nur in den **Secrets** dieses Repos. Secrets sind auch in öffentlichen Repos nicht einsehbar und werden in Logs automatisch als `***` ausgeblendet.

## Dateien

| Datei | Zweck |
|---|---|
| `solis_tou.py` | Das Skript (status / auto / on / off / ladeslot / grenzen / pv / akku / wr-status / wr-aus / wr-an / protokoll) |
| `requirements.txt` | Python-Abhängigkeit (`requests`) |
| `.github/workflows/solis-tou.yml` | externer Start (cron-job.org), manueller Start, Protokoll-Speicherung |
| `ZEITPLAN.md` | Tabelle aller Läufe und Schaltzeiten |

## Einrichtung

0. **SolisCloud-API beantragen:** In SolisCloud den API-Zugang anfordern (KeyID + KeySecret) und dabei ausdrücklich die **Steuerungsfreigabe (Device Control)** mit beantragen. Ohne sie kann das Skript nur lesen, jeder Schreibbefehl wird abgelehnt.
1. **Privates Repo** `solis-protokoll` anlegen (darf leer sein oder die bisherigen Protokolldateien enthalten).
2. **Fine-grained Token** erstellen: nur Zugriff auf `solis-protokoll`, Berechtigung *Contents: Read and write*.
3. **Dieses Repo** öffentlich anlegen und den Ordnerinhalt hochladen (inkl. `.github/workflows/`).
4. **Secrets** unter *Settings → Secrets and variables → Actions → New repository secret*:

   | Secret | Inhalt |
   |---|---|
   | `SOLIS_KEY_ID` | API KeyID aus SolisCloud |
   | `SOLIS_KEY_SECRET` | API KeySecret aus SolisCloud |
   | `SOLIS_INVERTER_SN` | Seriennummer des Wechselrichters |
   | `PROTOKOLL_TOKEN` | der Fine-grained Token aus Schritt 2 |

   Heißt das Protokoll-Repo anders, lege unter *Variables* die Variable `PROTOKOLL_REPO` an (z. B. `meinname/anderer-name`).
5. **Manuell starten** unter *Actions → Solis Time of Use → Run workflow*:
   - `status` zeigt Plan, Speichermodus, SOC, Ladeslots und die aktuelle Entscheidung.
   - `auto` führt den normalen Lauf aus. Mit Dry-Run siehst du nur, was geschaltet würde.
   - `on` / `off` schalten TOU sofort.
   - `ladeslot` setzt Ladeslot 1 (und, falls aktiviert, die Entladegrenze) sofort auf den Plan von heute Abend.
   - `grenzen` liest die SOC-Grenzen im Wechselrichter aus (nur lesen).
   - `protokoll` erzeugt `PROTOKOLL.md` im privaten Repo neu und zeigt die Tabelle im Log an.
6. **Erster Test und Ladeslot setzen:**
   - `status` starten und prüfen: Der Speichermodus (CID 636) sollte **1** (TOU aus) bzw. **3** (TOU an) zeigen. Steht dort etwas anderes, ist dein Gerät anders belegt – dann **nicht** scharf schalten, sondern erst die Bits prüfen.
   - `auto` mit Dry-Run starten und die Entscheidung im Log ansehen.
   - Einmal `ladeslot` **ohne** Dry-Run starten. Damit steht Ladeslot 1 sicher auf **0,1 A** und der richtigen Zeit. Wichtig, falls dort vorher ein höherer Ladestrom eingestellt war: Sonst lädt der Wechselrichter nachts mit diesem Strom aus dem Netz, sobald TOU angeht.
   - Danach in der Solis-App kontrollieren, dass Slot 1 wirklich 0,1 A zeigt (die API liest 0,1 A als `0`).

7. **cron-job.org einrichten** (nächster Abschnitt). Ohne diesen Schritt läuft nichts automatisch.

**Zeitzone:** Das Skript rechnet mit deutscher Ortszeit (`TZ: Europe/Berlin` im Workflow), der cron-job.org-Job ebenfalls. Wer woanders wohnt, passt beides an.

## Stündlich starten mit cron-job.org

GitHubs eigener Zeitplan (`schedule`) startet nur „nach bestem Bemühen“: oft 30–60 Minuten zu spät, manchmal gar nicht. Deshalb gibt es hier keinen GitHub-Zeitplan. Stattdessen startet der kostenlose Dienst [cron-job.org](https://cron-job.org) den Workflow auf die Minute genau über die GitHub-API.

**1. Token für den Start erstellen** (GitHub → Settings → Developer settings → Fine-grained tokens):
- *Repository access:* nur dieses Repo
- *Permissions:* **Actions: Read and write** (sonst nichts)
- Ablaufdatum notieren und rechtzeitig erneuern.

**2. Job bei cron-job.org anlegen:**

| Feld | Wert |
|---|---|
| URL | `https://api.github.com/repos/<dein-name>/<dieses-repo>/actions/workflows/solis-tou.yml/dispatches` |
| Zeitplan | `15 * * * *` – stündlich zur Minute **15**, rund um die Uhr, jeden Tag |
| Zeitzone | **Europe/Berlin** (dann gibt es kein Sommer-/Winterzeit-Problem) |
| Methode (Erweitert) | **POST** |
| Header | `Authorization: Bearer <Token>` · `Accept: application/vnd.github+json` · `X-GitHub-Api-Version: 2022-11-28` · `Content-Type: application/json` |
| Body | `{"ref":"main","inputs":{"command":"extern"}}` |
| Benachrichtigung | bei Fehlschlag per E-Mail |

Für den Winterschlaf kommt ein **zweiter Job** dazu (siehe *Winterschlaf*).

Erfolgreich ist der Aufruf, wenn GitHub mit **204** antwortet. In der Liste der Läufe heißt er dann *„Extern (cron-job.org)“*, manuelle Läufe heißen *„Manuell: …“*. Rund um die Uhr, damit es tagsüber im Winter keine Lücke gibt; Läufe außerhalb der Prüfzeiten lesen nur und tun nichts. Wird ein Abendbeginn im `MONATSPLAN` geändert, muss am Job nichts angepasst werden.

**Ohne Reserve:** Fällt cron-job.org aus, läuft nichts. Deshalb die Fehler-Benachrichtigung dort einschalten. Notfalls von Hand starten (*Run workflow* → `auto` ohne Dry-Run). Bleibt TOU morgens versehentlich an, passiert tagsüber nichts (siehe *Sicherheit*).

**Was kann jemand mit diesem Token?** Nur Läufe dieses Repos starten, abbrechen, löschen und deren Logs lesen – keinen Code ändern, keine Secrets lesen. Starten kann er auch `on`/`off`/`ladeslot`/`grenzen`/`wr-aus`/`wr-an`, also nur die fest im Skript hinterlegten, sicheren Aktionen (schlimmstenfalls schlafen die Akkus eine Nacht nicht). Bei Verdacht: Token in GitHub löschen, neu erstellen, bei cron-job.org tauschen.

**Actions-Minuten:** Öffentlich kostenlos. Im privaten Repo ca. 24 Läufe/Tag (im Winter + 24 aus Job 2) ≈ 750–1.500 min/Monat (frei sind 2.000).

## Was öffentlich sichtbar ist

- **Liste der Läufe** (Uhrzeit, Dauer, grün/rot): für jeden sichtbar, nicht abschaltbar.
- **Externe Läufe (cron-job.org) laufen im stillen Modus:** Das Log zeigt nur `Lauf OK`, eine Warnung oder einen Fehler – keine SOC-Werte, keinen Speichermodus, keine Ladeslots. Bei Warnung oder Fehler legt der Workflow das vollständige Log ins private Repo: `protokoll/letzter-problemlauf.txt`.
- **Manuelle Läufe** (`status`, `on`, …) zeigen die volle Ausgabe. Danach bei Bedarf löschen: Lauf öffnen → „…“ → *Delete workflow run*.
- **Zugangsdaten** erscheinen nie, sie werden immer als `***` ausgeblendet.
- **Empfehlung:** *Settings → Actions → General → Artifact and log retention* auf **1 Tag** stellen.
- **Aufräumen:** Der Lauf um 07:15 löscht einmal täglich alle Läufe, die älter als 30 Tage sind (`AUFBEWAHRUNG_TAGE` im Workflow, höchstens 100 pro Tag). Dafür hat der Workflow die Berechtigung `actions: write` – nur für die Läufe dieses Repos.

## Winterschlaf (November–Februar)

Im Winter steht der Akku morgens oft leer an der Entladegrenze – er kann dann nichts liefern, wach kostet er nur Standby (ca. 30 W). Deshalb:

- **Ladeslot 1 läuft ganztags** (`00:00-23:59`, 0,1 A). Geschrieben wird nur am 1. November und am 1. März zurück.
- **Hat der Akku nachts geschlafen, bleibt TOU morgens an.** Jeder Lauf tagsüber liest den Smart-Meter (`psum`, positiv = Einspeisung):
  - **Einspeisung ≥ 50 W** (`WECK_SCHWELLE_W`) → Sonne, Überschuss → **TOU aus, Akku wird geweckt** und lädt.
  - Keine oder weniger Einspeisung (Schnee, Nebel, Dauerregen, Ofen/Trockner laufen) → Akku **schläft weiter** – er könnte ohnehin nichts laden.
- Ein wacher Akku schluckt den Überschuss selbst, die Einspeisung geht dann gegen 0 – tagsüber wird er deshalb **nicht erneut** schlafen gelegt. Abends gilt wieder die normale SOC-Prüfung.
- Schneetage: Der Akku schläft durch bis zur nächsten Sonne, auch über mehrere Tage (Protokoll: ↻).
- **Sicherheit:** Netzwerte älter als 20 Minuten (`NETZ_MAX_ALTER_MIN`) gelten als unbekannt → Akku schläft weiter. Ist der Netzwert nicht lesbar, gibt es nur eine Warnung im Protokoll, keine Mail (TOU bleibt an, das Wecken verzögert sich nur). Wecken zweimal in Folge nicht bestätigt → Fehler + E-Mail. Die Aus-Sicherung „10 Uhr noch AN“ entfällt in diesen Monaten.
- **Zweiter cron-job.org-Job** für schnelles Wecken (sonst bis zu 1 Std. Verzögerung): gleiche Einstellungen wie der Hauptjob (einfach klonen), Zeitplan

  ```
  0,30,45 8-15 * 1,2,11,12 *
  ```
  (Minuten 0, 30, 45, Stunden 8–15, Jan/Feb/Nov/Dez – die :15 macht der Hauptjob, so laufen nie zwei Jobs gleichzeitig). Reaktionszeit dann ≤ ca. 20 Min. (15 Min. Takt + bis 5 Min. Datenverzug des Loggers).

## Wechselrichter nachts aus (Dezember–Januar, aktiv seit 10.12.2026)

Der Speicher-Wechselrichter (RAI) schaltet nur den Akku parallel zum Netz auf – die PV-Module hängen an eigenen Mikrowechselrichtern. Im Dezember und Januar kann er deshalb zusammen mit dem TOU-Schlaf **ausgeschaltet** werden: keine Netzaufschaltung, der Akku wird weder geladen noch entladen. Wechselrichter und Datenlogger bleiben versorgt, die Messwerte (Netz, SOC) laufen weiter. Das spart rund 15 W.

- **Aus:** Abends bzw. nachts, sobald TOU an ist (Dezember, Januar) – auch wenn TOU schon vorher an war. Höchstens ein Versuch pro Nacht, tagsüber nie.
- **An:** **Immer zusammen mit TOU aus** – also wenn die Sonne den Akku weckt (Einspeisung ≥ 50 W). Jeder Lauf prüft zusätzlich: TOU aus, aber Wechselrichter laut Protokoll noch aus → einschalten. Scheitert das zweimal in Folge: Fehler + E-Mail.
- **Kein Wetterbericht nötig:** Kommt doch Sonne, wird er beim Wecken wieder eingeschaltet. An sonnigen Tagen kostet das nur eine (schonende) Relaisschaltung.
- **Zwei Wege** (`WR_WEG` im Skript), beide schalten denselben Wert (Register 43007: 190 = an, 222 = aus):
  - `"api"` – offizielle Cloud-API (CID **52**/**54**). Robust, braucht aber eine eigene Steuerfreigabe von Solis; ohne sie kommt Fehler B0610 „Access denied“.
  - `"web"` – die SolisCloud-**Weboberfläche** wie ein Browser. Schaltet auch **ohne** diese Freigabe, ist aber ein inoffizieller, undokumentierter Weg und braucht das Konto-Passwort. Das Skript meldet sich **nur in Läufen an, die wirklich schalten** (Dez/Jan etwa zweimal am Tag), liest den Wert zurück und meldet sich sofort wieder ab. Alles Übrige (TOU, Ladeslot, Grenzen) bleibt bei der offiziellen API.
- **Nur für `WR_WEG = "web"`** zusätzliche Secrets:

  | Secret | Inhalt |
  |---|---|
  | `SOLIS_WEB_USER` | SolisCloud-Login (E-Mail) |
  | `SOLIS_WEB_PASS` | SolisCloud-Passwort |
  | `WEB_SIGN_SECRET` | Schlüssel der internen Web-Signatur (`WEB 2424:…`) – kein persönliches Geheimnis, gehört aber nicht in den Code |
  | `SOLIS_WEB_DEVICE_ID` | *optional* – interne Geräte-ID der Weboberfläche (weder Seriennummer noch Plant-ID). Ohne sie sucht das Skript sie nach dem Login selbst über `SOLIS_INVERTER_SN`. Zu finden in der Adresszeile unter Wechselrichter → Fernsteuerung (`…remoteControl?id=…`). |

- **Automatik** (`WR_AUS_AKTIV = True`, seit 10.12.2026 an) – vorher von Hand getestet:
  1. `wr-status` – zeigt den Weg und den aktuellen Zustand (bei `api` zusätzlich, ob CID 52/54 „erlaubt“ sind).
  2. `wr-aus` – in der App prüfen, ob der Wechselrichter vom Netz geht; `wr-status` zeigt „aus“.
  3. `wr-an` – wieder einschalten, `wr-status` zeigt „an“.
  4. Relais im Wechselrichter einmal mit eigenen Augen prüfen, dann `WR_AUS_AKTIV = True`.
- **Höchstens 7 Nächte am Stück aus** (`WR_MAX_NAECHTE`): Danach schaltet ihn der Morgenlauf ein, er bleibt bis zum Abend an. So kann die Zwangsladung (Force-Charge-SOC, Dez/Jan 20 %, vom BMS je Modul ausgelöst) greifen – der Gesamt-SOC zeigt ein fast leeres Einzelmodul (z. B. US3000C neben US5000) nicht an. Nach Ende Januar geht er tagsüber ebenfalls wieder an.
- **`akku`** (nur lesen): zeigt alle Akku-/BMS-Felder aus `inverterDetail`, um Einzelmodul-Werte oder Lade-/Entladegrenzen zu finden.
- **Fehler:** Klappt das Ausschalten nicht (Cloud/Web nicht erreichbar), versucht es der nächste Lauf erneut – nur Warnung. Klappt das Einschalten zweimal hintereinander nicht, kommt eine Fehlermail.

## Entladegrenze und Zwangslade-SOC

Im Winter reicht die Sonne selten, um die Akkus voll zu laden. Damit sie nicht wochenlang am unteren Rand hängen, setzt das Skript die **Entladegrenze** (Overdischarge-SOC, in der App unter *Battery settings*) im **November und Februar auf 30 %**, im **Dezember und Januar auf 40 %** und am 1. März zurück auf **15 %** (`ODSOC_NORMAL`). Der Wechselrichter entlädt den Akku dann nicht unter diese Grenze, und das Skript legt ihn bei SOC ≤ Grenze schlafen.

Genauso gleicht es den **Zwangslade-SOC** (Force-Charge-SOC, **CID 160**) ab: im **Dezember und Januar 20 %**, sonst **11 %** (`FSOC_NORMAL`, je Monat `fsoc` im `MONATSPLAN`). Grund: In diesen Monaten ist der Wechselrichter oft tagelang aus, und ein kleineres Modul (US3000C neben 3× US5000) läuft schneller leer, als der Gesamt-SOC zeigt – mit 20 % bleibt genug Puffer bis zur Abschaltung des Moduls. Der Zwangslade-SOC muss immer unter der Entladegrenze liegen. Hinweis im Protokoll z. B. „Zwangsladung: 11 → 20 %, bestätigt“.

- **Aus der Ferne schreibbar seit dem Firmware-Update** von Wechselrichter und Datenlogger (26.11.2026). Vorher meldeten App, Web und API beim Overdischarge-SOC „Datenlogger offline“. Mit `ODSOC_SCHREIBEN = False` würde das Skript nur prüfen und bei Abweichung täglich per Mail erinnern.
- **Geprüft wird zusammen mit dem Ladeslot:** um **07:15** und **10:15** (Reserve), sonst nie. Weicht der Wert ab, schreibt das Skript den Planwert – auch nach einer Handänderung in der App (Hinweis im Protokoll, z. B. „Entladegrenze: 35 → 30 %, bestätigt“ bzw. „Zwangsladung: 11 → 20 %, bestätigt“). **Dauerhaft ändern also im `MONATSPLAN`.**
- **Schreibvorgänge:** Entladegrenze 4 im Jahr (1. November, 1. Dezember, 1. Februar, 1. März), Zwangslade-SOC 2 (1. Dezember, 1. Februar), plus Korrekturen.
- **Kontrolle:** Nach dem Schreiben wird zweimal zurückgelesen (nach 15 und 30 s). Jeder Morgenlauf vergleicht den Wert mit dem Plan (nur lesen).
- **Sperre:** Bleibt ein Schreibversuch unbestätigt (Cloud nimmt an, Wechselrichter übernimmt nicht – z. B. Datenlogger offline), gibt es **Fehler + E-Mail** und **höchstens einen Versuch pro Tag**; der nächste folgt am nächsten Morgen. Dasselbe gilt für den Ladeslot. Der manuelle Befehl `ladeslot` umgeht die Sperre.
- **CID:** Beim RAI-3K-48ES-5G **158** = Entladegrenze (`ODSOC_CID`), **160** = Zwangslade-SOC (`FSOC_CID`), 157 = Reserve-/Backup-SOC (wird nicht geändert). **Bei anderen Geräten** vorher prüfen:
  1. *Run workflow* → `grenzen` starten. Das liest drei Kandidaten (CID 157, 158, 160) nur aus.
  2. Die Werte mit der Solis-App vergleichen: Welche CID zeigt den Overdischarge-SOC? (Sicherheitshalber den Wert in der App kurz testweise ändern und `grenzen` erneut starten.)
  3. Im Skript `ODSOC_CID` eintragen, `ODSOC_NORMAL` prüfen (Normalwert, hier 15 %) und `ODSOC_STEUERN = True`.
- **Schwelle und Entladegrenze bewusst gleich:** Der Akku entlädt bis zur Grenze und schläft genau dort ein. Morgens nach dem Ausschalten bleibt er im sparsamen Standby, statt weiter zu entladen.
- Werte außerhalb 5–50 % schreibt das Skript nie.

## Einstellungen (oben in `solis_tou.py`)

```python
MONATSPLAN = {
    1:  {"abend": 17, "soc": 40, "odsoc": 40, "fsoc": 20},   # Dez/Jan 40/40/20, Nov/Feb 30/30
    # …
    3:  {"abend": 18, "abend_sz": 19, "soc": 15},   # abend_sz = solange Sommerzeit gilt
    # …
    12: {"abend": 16, "soc": 40, "odsoc": 40, "fsoc": 20},
}
LADESTROM = "0.1"         # Ladestrom von Slot 1 in A
ODSOC_STEUERN = True      # Entladegrenze + Zwangslade-SOC prüfen/steuern (07:15 + 10:15)
ODSOC_SCHREIBEN = True    # per API schreiben (seit Firmware-Update 26.11.2026 möglich)
ODSOC_CID = 158           # CID des Overdischarge-SOC (RAI-3K-48ES-5G)
ODSOC_NORMAL = 15         # Entladegrenze, wenn der Monat keine eigene hat
FSOC_CID = 160            # CID des Force-Charge-SOC
FSOC_NORMAL = 11          # Zwangslade-SOC, wenn der Monat keinen eigenen hat
WR_AUS_AKTIV = True       # Wechselrichter Dez/Jan nachts aus
WR_MAX_NAECHTE = 7        # spätestens danach morgens AN bis zum Abend
PRUEF_ENDE = 6            # letzte Prüfung 06:00–06:59
AUS_BEGINN = 7            # ab hier TOU aus
LETZTE_AUS_SICHERUNG = 10
LADESLOT_ABGLEICH = True  # False = Ladeslot nie automatisch ändern
```

`soc` kannst du jederzeit ändern, das kostet keine Schreibvorgänge. Legst du einen `abend` früher als 16 Uhr, erweitere den cron-job.org-Job, damit die Läufe die neue Uhrzeit abdecken.

## Protokoll

Öffne `PROTOKOLL.md` im **privaten** Repo `solis-protokoll` auf GitHub. Die Datei wird dort als Tabelle angezeigt, auch in der GitHub-App am Handy.

Die Tabellen sind bewusst schmal gehalten, damit sie auch am Handy im Hochformat passen. Die Spalten sind ganz unten in `PROTOKOLL.md` in einer Legende erklärt. Hinweise (Fehler, manuelle Schaltungen, Ladeslot-Wechsel) stehen als Liste unter der Tabelle, die betroffene Nacht ist mit ⚠ markiert. Es werden höchstens 15 Nächte mit Hinweisen aufgelistet (`HINWEISE_MAX`), ältere stehen in der CSV.

Darunter folgt eine **Monatsübersicht** mit einer Zeile pro Monat (neueste oben, bis zu 60 Monate). Sie zeigt Nächte mit Schlaf, durchgelaufene Nächte, Ø SOC beim Einschalten, Ø Schlafzeit und Fehler. Die Anzahl der Tage bzw. Monate stellst du oben im Skript mit `PROTOKOLL_TAGE` und `MONATS_UEBERSICHT` ein.

So funktioniert es:
- Der Workflow holt `solis-protokoll` mit dem `PROTOKOLL_TOKEN` in den Unterordner `protokoll-repo` und übergibt ihn dem Skript als `PROTOKOLL_DIR`.
- Das Skript schreibt jede Schaltung sowie morgens einmal den SOC in `protokoll/ereignisse.csv` und erzeugt daraus `PROTOKOLL.md`.
- Der Workflow committet beide Dateien ins private Repo, aber nur, wenn sich etwas geändert hat (meist 1–2 kleine Commits pro Tag).
- Dry-Runs und `status` werden nicht protokolliert.
- **Fehlt der Token oder ist er ungültig, läuft die Steuerung trotzdem**, nur ohne Protokoll. Im Lauf erscheint dann eine gelbe Warnung.

**Wichtig für GitHub Desktop:** Im Repo `solis-protokoll` schreibt der Workflow selbst. Wenn du es lokal geklont hast, vor eigenen Änderungen immer zuerst **„Fetch origin“ / „Pull origin“**.

## Sicherheit

- Beim TOU-Schalten ändert das Skript nur Bit 1 im Speichermodus-Register (CID 636 ≙ Modbus 43110). Alle anderen Bits bleiben unverändert.
- Beim Ladeslot ändert es nur Ladestrom und Ladezeit von Slot 1 (CID 103), bei den Grenzen nur Entladegrenze (CID 158) und Zwangslade-SOC (CID 160).
- **Pro Lauf gibt es höchstens einen Schreibbefehl je Register.** Danach wird zurückgelesen. Ist der neue Wert nicht bestätigt, gibt es eine gelbe Warnung, und der nächste Lauf prüft erneut.
- Der Ladestrom 0,1 A wird von der API als `0` gelesen, intern arbeitet der Wechselrichter aber mit 0,1 A. Beim morgendlichen Abgleich gilt deshalb ein gelesener Strom bis 0,1 A als passend; ein deutlich höherer Wert (z. B. 50 A) wird erkannt und auf 0,1 A korrigiert.
- **Geduld bei Cloud-Störungen:** Jeder API-Aufruf wird bis zu dreimal versucht, mit 10 und 30 s Pause dazwischen. Die SolisCloud hat erfahrungsgemäß kurze Aussetzer, gehäuft um Mitternacht Pekinger Zeit (17:00 bzw. 18:00 bei uns) – deshalb starten die Läufe zur Minute 15.
- **Fehler mit E-Mail** gibt es in diesen Fällen:
  - Die API lehnt einen Schreibbefehl ab.
  - Die Cloud ist **zweimal in Folge** nicht erreichbar oder der SOC zweimal in Folge nicht lesbar (ein nicht lesbarer Netzwert gibt nur eine Warnung).
  - Der Wechselrichter lässt sich zweimal in Folge nicht einschalten, oder eine Grenze bzw. der Ladeslot wird nicht übernommen.
  - Die letzte Aus-Sicherung am Vormittag findet TOU noch AN vor (oder kann es wegen der Cloud nicht prüfen, obwohl TOU nicht bestätigt aus ist).
- **Eine Mail pro Störung:** Dauert eine Cloud-Störung länger, kommt nur beim zweiten Aussetzer in Folge eine Mail; weitere Aussetzer derselben Störung sind nur Warnungen. Nach einem erfolgreichen Lauf kann die nächste Störung wieder melden.
- **Kein Alarm bei einzelnen Cloud-Aussetzern:** Ein einzelner gescheiterter Lauf ergibt nur eine gelbe Warnung und einen Hinweis im Protokoll – der nächste Lauf holt es nach. Ohne Protokoll-Repo wird jeder Aussetzer gemeldet (dann fehlt das Gedächtnis).
- Fällt das Ausschalten am Morgen komplett aus, passiert tagsüber nichts: Außerhalb des Ladeslots arbeitet der Wechselrichter trotz TOU normal im Self-Use.
- Notfall: unter *Actions → Run workflow* `off` ohne Dry-Run wählen. Oder in der Solis-App TOU ausschalten.
- **Forks und Pull Requests** fremder Leute bekommen keinen Zugriff auf deine Secrets, und der Workflow reagiert nicht auf Pull Requests.

## Actions-Minuten

In **öffentlichen** Repos sind die Minuten auf Standard-Runnern kostenlos. Im privaten Repo: ca. 19 Läufe pro Tag, jeder zählt als volle Minute → ca. 590 min/Monat, bei gestörter Solis-Cloud bis ca. 1.100 min (frei sind 2.000).

Das Skript bricht nach spätestens 150 s ab (normale Läufe brauchen 10–60 s, länger nur bei Cloud-Störungen), die Notbremse von GitHub greift nach 4 min.

Den genauen Zeitplan aller Läufe findest du in `ZEITPLAN.md`.
