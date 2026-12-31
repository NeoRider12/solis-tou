# Zeitplan der Läufe (Ortszeit Deutschland)

Gestartet wird von cron-job.org: **stündlich zur Minute 15, rund um die Uhr**, ganzjährig gleich und direkt in deutscher Ortszeit. **November–Februar** zusätzlich zu den Minuten 0, 30 und 45 von 8 bis 15 Uhr (Winterschlaf, zweiter Job). Läufe außerhalb der Prüf- und Ausschaltzeiten lesen nur. GitHub braucht danach meist nur wenige Sekunden bis zum Start.

Was ein Lauf tut, hängt vom **Abendbeginn** des Monats ab (siehe `MONATSPLAN` im Skript bzw. README):

| Startzeit | Was passiert |
|---|---|
| 11:15 bis vor Abendbeginn | Tag – TOU bleibt aus (nur lesen) |
| ab Abendbeginn (z. B. Dez 16:15, Juni 21:15) | Prüfung → ggf. **EIN** |
| stündlich bis 05:15 | Prüfung → ggf. EIN |
| 06:15 | letzte Prüfung → ggf. EIN |
| 07:15 | **AUS** + Abgleich Ladeslot, Entladegrenze, Zwangslade-SOC (10:15 Reserve) |
| 08:15, 09:15 | Aus-Sicherung |
| 10:15 | letzte Aus-Sicherung, **Fehler-Mail, falls TOU noch AN** |

**November–Februar (Winterschlaf):** Ab 07:15 wird TOU **nicht** automatisch ausgeschaltet. Hat der Akku geschlafen, prüft jeder Lauf (07:15, dann alle 15 Min. 8:00–15:45) die Einspeisung am Smart-Meter: ≥ 50 W → **AUS** (Akku geweckt), sonst schläft er weiter. Keine Fehler-Mail „10:15 noch AN“.

**Dezember–Januar (Wechselrichter nachts aus):** Abends bzw. nachts geht der Wechselrichter mit TOU an **aus** (auch wenn TOU schon an war), mit TOU aus (Wecken) wieder **an**. War er 7 Nächte am Stück aus, schaltet ihn der Lauf um 07:15 **an** bis zum Abend (Zwangsladung möglich). Am 01.02. morgens geht er ebenfalls an.

## Wann der Ladeslot neu geschrieben wird

Immer morgens um 07:15 für die kommende Nacht, aber nur, wenn sich der Abendbeginn ändert:

| Datum | Ladeslot 1 |
|---|---|
| 01.03. | 18:15–07:15 (Ende Winterschlaf) |
| Beginn Sommerzeit (letzter So. im März) | 19:15–07:15 |
| 01.04. | 20:15–07:15 |
| 01.05. | 21:15–07:15 |
| 01.09. | 20:15–07:15 |
| 01.10. | 19:15–07:15 |
| Ende Sommerzeit (letzter So. im Oktober) | 17:15–07:15 |
| 01.11. | **00:00–23:59** (Winterschlaf, bis Ende Februar unverändert) |

Geprüft wird nur noch um **07:15** (Zeit und Ladestrom 0,1 A), mit **10:15** als Reserve, falls die Cloud morgens hakt. Andere Läufe lesen den Ladeslot nicht mehr.

## Legende

- **Prüfung → ggf. EIN:** Ist TOU schon an, passiert nichts. Ist TOU aus, wird der SOC gelesen und bei SOC ≤ Schwelle des Monats eingeschaltet. In der Prüfphase wird nie ausgeschaltet.
- **AUS / Aus-Sicherung:** Ist TOU an, wird es ausgeschaltet. Ist es schon aus, wird nur gelesen.

## Ablauf einer einzelnen Schaltung (ab Startzeit)

| Zeitpunkt (ca.) | Schritt |
|---|---|
| +0:20 | Skript startet und liest den Speichermodus |
| +0:25 | **ein** Schreibbefehl (nur das TOU-Bit) |
| +0:40 | 1. Kontrolle durch Zurücklesen; wenn bestätigt → fertig |
| +1:10 | 2. Kontrolle; wenn bestätigt → fertig, sonst gelbe Warnung |
| nächste volle Stunde | nächster Lauf liest neu und schreibt bei Bedarf erneut |
