#!/usr/bin/env python3
"""
solis_tou.py – Akkus des Solis RAI-3K-48ES-5G nachts gezielt "schlafen legen"
über den Time-of-Use-Schalter (SolisCloud-API). Ganzjährig nach Monatsplan.

Prinzip
  * Im Wechselrichter ist ein TOU-Ladeslot mit 0,1 A eingestellt. Ist TOU AN,
    lädt der WR in dieser Zeit minimal → die Pylontech-BMS gehen schlafen.
  * Abends/nachts (Prüfphase, ab dem Abendbeginn des Monats): stündlich SOC
    prüfen. Ist SOC <= Schwelle des Monats, wird TOU EINgeschaltet. In der
    Prüfphase wird TOU NIE ausgeschaltet.
  * ab 07:15: TOU wird AUSgeschaltet (mehrere Läufe bis Vormittag als Sicherung).
  * Morgens wird Ladeslot 1 (Abendbeginn–07:15, 0,1 A) automatisch auf den Plan
    der kommenden Nacht gesetzt, falls die Zeit abweicht oder der Ladestrom
    deutlich zu hoch ist. Das passiert nur bei Monatswechseln mit neuem
    Abendbeginn und bei der Zeitumstellung (ca. 8× im Jahr).

Winterschlaf (Nov–Feb, siehe WINTERSCHLAF_MONATE): Ladeslot 1 ganztags; hat der Akku nachts
geschlafen, bleibt TOU morgens an, bis der Smart-Meter >= WECK_SCHWELLE_W Einspeisung misst.

Monatsplan (siehe MONATSPLAN): Abendbeginn = Sonnenuntergang −1 Std., auf die
volle Stunde aufgerundet, Slot jeweils ab Minute 15 (die Sonne hat Vorrang). TOU aus ab 07:15.

Schalten: pro Lauf ein Schreibbefehl je Register. Danach Kontrolle durch
Zurücklesen. Nicht bestätigt → Warnung; der nächste Lauf prüft erneut.
Findet die letzte Aus-Sicherung am Vormittag TOU noch AN → Fehler + E-Mail.

Aufruf
  python3 solis_tou.py status            # Plan, Modus, SOC, Ladeslots, Entscheidung
  python3 solis_tou.py auto [--dry-run]  # automatischer Lauf (GitHub-Zeitplan)
  python3 solis_tou.py on   [--dry-run]  # TOU sofort einschalten
  python3 solis_tou.py off  [--dry-run]  # TOU sofort ausschalten
  python3 solis_tou.py ladeslot [--dry-run]  # Ladeslot 1 (+ Entladegrenze) sofort auf den heutigen Plan
  python3 solis_tou.py grenzen           # SOC-Grenzen im Wechselrichter nur lesen
  python3 solis_tou.py pv                # alle Messwerte roh anzeigen (nur lesen)
  python3 solis_tou.py protokoll         # PROTOKOLL.md neu erzeugen und anzeigen

Protokoll (optional): Ist die Umgebungsvariable PROTOKOLL_DIR gesetzt, wird jede
Schaltung (und morgens der SOC) in <PROTOKOLL_DIR>/protokoll/ereignisse.csv
festgehalten. Daraus entsteht <PROTOKOLL_DIR>/PROTOKOLL.md (letzte Nächte,
Monatsübersicht). Der Workflow legt beides in einem separaten, PRIVATEN Repository
ab – so bleiben die Daten privat, auch wenn dieses Repository öffentlich ist.
Ohne PROTOKOLL_DIR läuft die Steuerung ganz normal, nur ohne Protokoll.

Exit-Code 1 bei Fehlern → GitHub markiert den Lauf rot und schickt eine E-Mail.

Benötigt: pip install requests
Umgebungsvariablen: SOLIS_KEY_ID, SOLIS_KEY_SECRET, SOLIS_INVERTER_SN
  Nur für WR_WEG = "web" (Ein/Aus über die Weboberfläche):
  SOLIS_WEB_USER, SOLIS_WEB_PASS, WEB_SIGN_SECRET (optional SOLIS_WEB_DEVICE_ID)
"""

import argparse
import csv
import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from email.utils import formatdate
from pathlib import Path

import requests

# ============================ EINSTELLUNGEN ================================

# Monatsplan – gilt für die Nacht, die an einem Tag dieses Monats beginnt.
#   abend    = Abendbeginn (Stunde; Slot startet zur Minute SLOT_MINUTE): Start von Ladeslot 1
#              UND Beginn der SOC-Prüfung
#   abend_sz = abweichender Abendbeginn, solange Sommerzeit gilt (nur März und Oktober nötig;
#              die Zeitumstellung erkennt das Skript selbst)
#   soc      = TOU an, wenn SOC <= diesem Wert (kostet keine Schreibvorgänge, frei änderbar)
#   odsoc    = Entladegrenze (Overdischarge-SOC) im Wechselrichter für diesen Monat;
#              fehlt der Eintrag, gilt ODSOC_NORMAL. Wird nur geschrieben, wenn sie sich ändert.
#   fsoc     = Zwangslade-SOC (Force-Charge-SOC) für diesen Monat; fehlt der Eintrag, gilt
#              FSOC_NORMAL. Muss unter odsoc liegen. Wird nur geschrieben, wenn er sich ändert.
# Abendbeginn = Sonnenuntergang −1 Std., spätester Wert des Monats, auf volle Stunde aufgerundet.
# Januar und Februar bewusst 1 Std. früher: Die Sonne ist dann schon gegen 15 Uhr von den Modulen weg,
# und im Winterschlaf steht der Ladeslot fest (00:00-23:59) – die Änderung kostet keinen Schreibvorgang.
# cron-job.org startet stündlich rund um die Uhr – Änderungen am Abendbeginn brauchen dort nichts.
# Nov + Feb: Schwelle UND Entladegrenze 30 % (Winterpuffer, Akku hungert nicht bei 15 %), sonst 15/15.
# Dez + Jan: 40/40 und Zwangslade-SOC 20 % – der Wechselrichter ist dann oft tagelang aus, und das
# kleinere Modul (US3000C neben 3× US5000) läuft schneller leer, als der Gesamt-SOC zeigt.
MONATSPLAN = {
    1:  {"abend": 16, "soc": 40, "odsoc": 40, "fsoc": 20},   # Ausnahme: 1 Std. früher (Südausrichtung,
                                                             # Sonne im Winter ab ca. 15 Uhr weg)
    2:  {"abend": 17, "soc": 30, "odsoc": 30},   # Ausnahme wie Januar
    3:  {"abend": 18, "abend_sz": 19, "soc": 15},
    4:  {"abend": 20, "soc": 15},
    5:  {"abend": 21, "soc": 15},
    6:  {"abend": 21, "soc": 15},
    7:  {"abend": 21, "soc": 15},
    8:  {"abend": 21, "soc": 15},
    9:  {"abend": 20, "soc": 15},
    10: {"abend": 17, "abend_sz": 19, "soc": 15},
    11: {"abend": 17, "soc": 30, "odsoc": 30},
    12: {"abend": 16, "soc": 40, "odsoc": 40, "fsoc": 20},
}
LADESTROM = "0.1"         # Ladestrom von Slot 1 in A (lässt die Pylontech-BMS schlafen)
SLOT_MINUTE = 15          # Minute für Beginn und Ende von Ladeslot 1 = Startminute bei cron-job.org

# Winterschlaf (Nov–Feb): Hat der Akku nachts geschlafen, bleibt er tagsüber im Schlaf, bis es
# Überschuss gibt (Einspeisung am Smart-Meter >= WECK_SCHWELLE_W). Schnee, Nebel, Dauerregen oder
# hoher Verbrauch → keine Einspeisung → Akku schläft weiter. Ladeslot 1 läuft dann ganztags.
# Für schnelles Wecken: zweiter cron-job.org-Job alle 15 Minuten tagsüber (siehe README).
WINTERSCHLAF_MONATE = {11, 12, 1, 2}
WINTER_LADEZEIT = "00:00-23:59"
WECK_SCHWELLE_W = 50      # Einspeisung in Watt, ab der der Akku geweckt wird
NETZ_MAX_ALTER_MIN = 20   # ältere Netzwerte gelten als unbekannt (Logger lädt alle ~5 Min. hoch)

# Entladegrenze (Overdischarge-SOC): Darunter entlädt der Wechselrichter den Akku nicht weiter.
# Im Winter (Nov–Feb) 30 % als Puffer, sonst ODSOC_NORMAL.
# CID 158 ist bei RAI-3K-48ES-5G bestätigt. Andere Geräte: erst mit "grenzen" prüfen, welche
# CID den Wert aus der Solis-App zeigt, bevor ODSOC_STEUERN = True gesetzt wird.
# Schwelle (soc) und Entladegrenze (odsoc) bewusst IDENTISCH halten: Der Akku entlädt bis zur
# Grenze, schläft dort ein und bleibt nach dem Ausschalten morgens sparsam im Standby.
# Seit dem Firmware-Update von Wechselrichter und Datenlogger (26.11.2026, Solis-Service) lässt sich
# der Overdischarge-SOC auch aus der Ferne schreiben. Geprüft/geschrieben wird nur zusammen mit dem
# Ladeslot (07:15 + Reserve 10:15, siehe ABGLEICH_STUNDEN). Eine Handänderung in der App wird dabei
# auf den Plan zurückgesetzt (Hinweis im Protokoll).
ODSOC_STEUERN = True
ODSOC_SCHREIBEN = True    # False = nur prüfen und bei Abweichung täglich per Mail erinnern
ODSOC_CID = 158           # bestätigt am 23.10.2026 (Abgleich mit der Solis-App)
ODSOC_NORMAL = 15         # Overdischarge-SOC außerhalb des Winters (bewusst = SOC-Schwelle)
FSOC_CID = 160            # Force-Charge-SOC (Zwangsladung; vom BMS je Modul ausgelöst)
FSOC_NORMAL = 11          # Zwangslade-SOC, wenn der Monatsplan keinen eigenen Wert hat
SOC_GRENZEN = {           # art → (CID, Protokoll-Ereignis, Name)
    "odsoc": (ODSOC_CID, "ENTLADEGRENZE", "Entladegrenze"),
    "fsoc": (FSOC_CID, "ZWANGSLADUNG", "Zwangslade-SOC"),
}
# Wechselrichter nachts vom Netz (Dez–Jan): Ist TOU an, wird der Speicher-Wechselrichter AUS-
# geschaltet (keine Netzaufschaltung, Akku wird weder geladen noch entladen, spart ca. 15 W).
# Wechselrichter und Datenlogger bleiben versorgt, Messwerte (psum, SOC) laufen weiter.
# Wieder AN geht er IMMER zusammen mit TOU AUS (z. B. wenn die Sonne den Akku weckt).
# Die PV hängt an eigenen Mikrowechselrichtern und ist davon nicht betroffen.
WR_AUS_AKTIV = True           # aktiv seit 10.12.2026 (wr-aus / wr-an per Web von Hand getestet).
                              # Mit WR_WEG = "api" ginge es erst nach Freigabe von CID 52/54.
WR_AUS_MONATE = {12, 1}
WR_MAX_NAECHTE = 7            # spätestens nach so vielen Nächten am Stück aus: morgens AN bis zum Abend,
                              # damit die Zwangsladung (Force-Charge-SOC, vom BMS je Modul ausgelöst)
                              # greifen kann – der Gesamt-SOC zeigt ein leeres Einzelmodul nicht an
CID_WR_AN, CID_WR_AUS = 52, 54     # Solis-API für Hybrid-/Speicher-Wechselrichter
WR_WERT_AN, WR_WERT_AUS = "190", "222"
WR_KANDIDATEN = (52, 54)           # werden von "wr-status" einzeln gelesen (48/53 kennt der RAI nicht)
# Weg zum Ein/Ausschalten:
#   "api" – offizielle Cloud-API (CID 52/54). Robust, braucht aber die Solis-Parameterfreigabe
#           (ohne sie kommt B0610).
#   "web" – SolisCloud-Weboberfläche wie ein Browser (Konto-Login, atCommand). Schaltet denselben
#           Wert auch OHNE die Freigabe, ist aber ein inoffizieller, undokumentierter Weg und
#           braucht das Konto-Passwort. Angemeldet wird NUR in Läufen, die wirklich schalten;
#           danach wird zurückgelesen und sofort abgemeldet. Alles Übrige (TOU, Ladeslot,
#           Grenzen) läuft weiter über die offizielle API.
WR_WEG = "web"

GRENZEN_KANDIDATEN = {    # werden von "grenzen" nur gelesen (beim RAI-3K-48ES-5G bestätigt)
    157: "Reserve-/Backup-SOC",
    158: "Overdischarge-SOC (Entladegrenze)",
    160: "Force-Charge-SOC (darunter Netzladung)",
}
ZEITZONE = ZoneInfo("Europe/Berlin")

PRUEF_ENDE = 6            # letzte Prüfung in der Stunde 06:00–06:59
AUS_BEGINN = 7            # ab 07:00 Uhr wird TOU ausgeschaltet (bis zur nächsten Prüfphase)
LETZTE_AUS_SICHERUNG = 10 # ab diesem Lauf: TOU noch AN → Fehler + E-Mail
LADESLOT_ABGLEICH = True  # morgens Ladeslot 1 automatisch auf den Plan der kommenden Nacht setzen
ABGLEICH_STUNDEN = (7, 10)  # Läufe um 07:15 und 10:15 (Reserve) gleichen den Ladeslot ab

# Nach dem Schreiben zurücklesen und bestätigen? (False = nur schreiben)
RUECKLESEN = True
RUECKLESE_WARTEZEIT = (15, 30)   # Sekunden: 1. Kontrolle nach 15 s, 2. nach weiteren 30 s

PROTOKOLL_TAGE = 60       # so viele Nächte zeigt die Detailtabelle in PROTOKOLL.md
HINWEISE_MAX = 15         # so viele Nächte mit Hinweisen werden höchstens aufgelistet
MONATS_UEBERSICHT = 60    # so viele Monate zeigt die Monatsübersicht (CSV behält alles)

MAX_LAUFZEIT = 150        # Sekunden: danach bricht das Skript ab (normale Läufe brauchen 10–60 s)
WIEDERHOL_PAUSEN = (10, 30)  # Sekunden Pause vor dem 2. und 3. Versuch, wenn die Cloud hakt
# Antwortzeit je Endpunkt in Sekunden. atRead fragt vermutlich live beim Wechselrichter nach
# (über Datenlogger) und ist daher langsamer als die zwischengespeicherten Messwerte.
TIMEOUT = {"/v2/api/atRead": 30, "/v2/api/control": 30}
AUSSETZER_FENSTER = 75    # Minuten: zwei Cloud-Aussetzer innerhalb dieser Zeit = Fehler + E-Mail

# ===========================================================================

BASE_URL = "https://www.soliscloud.com:13333"
API_ID = os.environ.get("SOLIS_KEY_ID", "")
API_SECRET = os.environ.get("SOLIS_KEY_SECRET", "")
INVERTER_SN = os.environ.get("SOLIS_INVERTER_SN", "")

# Nur für WR_WEG = "web": Anmeldung an der SolisCloud-Weboberfläche. Das Passwort steht als
# Secret in der Umgebung und wird nie ausgegeben. Die interne Geräte-ID der Weboberfläche (weder
# Seriennummer noch Plant-ID) sucht das Skript nach dem Login selbst über SOLIS_INVERTER_SN;
# SOLIS_WEB_DEVICE_ID ist nur optional (überspringt die Suche).
WEB_BASE = "https://www.soliscloud.com"
WEB_USER = os.environ.get("SOLIS_WEB_USER", "")
WEB_PASS = os.environ.get("SOLIS_WEB_PASS", "")
WEB_DEVICE_ID = os.environ.get("SOLIS_WEB_DEVICE_ID", "")
WEB_SIGN_SECRET = os.environ.get("WEB_SIGN_SECRET", "")   # interne Signatur der Weboberfläche

CID_STORAGE_MODE = 636       # Bitfeld Speichermodus (≙ Modbus 43110)
CID_CHARGE_DISCHARGE = 103   # Lade-/Entladezeiten und -ströme (3 Slots)
BIT_TOU = 1

BITS = {
    0: "Self-Use",
    1: "Time of Use",
    2: "Off-Grid",
    4: "Batterie-Reserve (Backup)",
    5: "Netzladen erlaubt",
    6: "Feed-in Priority",
    11: "Peak Shaving",
}


class Fehler(Exception):
    pass


class CloudFehler(Fehler):
    """Cloud nicht erreichbar / gestört (Timeout, 502 …) – meist vorübergehend."""


class KeinRetry(Fehler):
    """API lehnt den Aufruf grundsätzlich ab (z. B. B0610 = keine Berechtigung) – nicht wiederholen."""


KEINE_WIEDERHOLUNG = {"B0610"}

CLOUD_PREFIX = "Cloud-Aussetzer"


def aussetzer_kurz_zuvor(now: datetime) -> bool:
    """True = jetzt eine Fehler-Mail auslösen: Der vorige Lauf ist schon an der Cloud gescheitert
    (innerhalb AUSSETZER_FENSTER) UND diese Störung wurde noch nicht gemeldet.
    Eine Störung = lückenlose Kette von Cloud-Aussetzern (Abstand <= AUSSETZER_FENSTER) ohne
    erfolgreichen Lauf dazwischen (erkennbar an einem anderen Protokolleintrag).
    So gibt es pro Störung genau EINE Mail, egal wie lange sie dauert.
    Ohne Protokoll lässt sich das nicht prüfen → True (lieber melden)."""
    if not PROTOKOLL_AKTIV:
        return True
    zuletzt, kette, gemeldet = now, 0, False
    for e in reversed(lies_ereignisse()):
        try:
            t = datetime.strptime(e["zeit"], "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        if zuletzt - t > timedelta(minutes=AUSSETZER_FENSTER):
            break
        if not (e["ereignis"] in ("WARNUNG", "FEHLER") and e["info"].startswith(CLOUD_PREFIX)):
            break                       # erfolgreicher Lauf dazwischen → Störung war vorbei
        kette += 1
        gemeldet = gemeldet or e["ereignis"] == "FEHLER"
        zuletzt = t
    if kette and gemeldet:
        print("Cloud-Störung dauert an – bereits per E-Mail gemeldet, daher nur Warnung.")
    return kette > 0 and not gemeldet


# ----------------------------- Protokoll -----------------------------------
PROTOKOLL_DIR = os.environ.get("PROTOKOLL_DIR", "").strip()
PROTOKOLL_AKTIV = bool(PROTOKOLL_DIR)
_BASIS = Path(PROTOKOLL_DIR).resolve() if PROTOKOLL_AKTIV else Path(__file__).resolve().parent
PROTOKOLL_CSV = _BASIS / "protokoll" / "ereignisse.csv"
PROTOKOLL_MD = _BASIS / "PROTOKOLL.md"
CSV_FELDER = ["zeit", "nacht", "saison", "ereignis", "soc", "quelle", "info"]

LOG = {"aktiv": False, "quelle": "auto", "soc": None, "geaendert": False}


def tou_sicher_aus() -> bool:
    """True, wenn laut Protokoll das letzte TOU-Ereignis ein bestätigtes AUS war
    (oder der Morgenlauf TOU bereits aus vorfand)."""
    for e in reversed(lies_ereignisse()):
        if e["ereignis"] == "TOU_AUS":
            return "bestätigt" in e["info"]
        if e["ereignis"] == "MORGEN":
            return e["info"] == "TOU war aus"
        if e["ereignis"] == "TOU_AN":
            return False
    return False


def lies_ereignisse() -> list[dict]:
    if not PROTOKOLL_AKTIV or not PROTOKOLL_CSV.exists():
        return []
    with PROTOKOLL_CSV.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def protokolliere(ereignis: str, soc: float | None = None, info: str = "") -> None:
    """Hängt ein Ereignis an protokoll/ereignisse.csv an (nicht bei Dry-Run / status)."""
    if not LOG["aktiv"] or not PROTOKOLL_AKTIV:
        return
    now = datetime.now()
    neu = not PROTOKOLL_CSV.exists()
    PROTOKOLL_CSV.parent.mkdir(exist_ok=True)
    with PROTOKOLL_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FELDER, lineterminator="\n")
        if neu:
            w.writeheader()
        w.writerow({
            "zeit": now.strftime("%Y-%m-%d %H:%M"),
            "nacht": nacht_datum(now).isoformat(),
            "saison": plan(nacht_datum(now))["ladezeit"],   # Spalte heißt historisch "saison"
            "ereignis": ereignis,
            "soc": "" if soc is None else f"{soc:.0f}",
            "quelle": LOG["quelle"],
            "info": info.replace("\n", " ")[:200],
        })
    LOG["geaendert"] = True




def _dauer(minuten: int) -> str:
    return f"{minuten // 60}:{minuten % 60:02d}"


SPAET_AUS = "08:00"         # Ausschalten ab dieser Uhrzeit gilt als auffällig (Hinweis ⚠)


def werte_nacht_aus(d: date, evs: list[dict], vorbei: bool = True) -> dict:
    """Fasst die Ereignisse einer Nacht zusammen. vorbei=False für die laufende Nacht."""
    ladezeit = ladezeit_aus_protokoll(evs[0]["saison"], d)
    an = next((e for e in evs if e["ereignis"] == "TOU_AN"), None)
    aus = (next((e for e in evs if e["ereignis"] == "TOU_AUS" and "unbestätigt" not in e["info"]), None)
           or next((e for e in evs if e["ereignis"] == "TOU_AUS"), None))
    morgen = next((e for e in evs if e["ereignis"] == "MORGEN"), None)
    hinweise, fehler = [], 0
    for e in evs:
        if e["ereignis"] in ("FEHLER", "WARNUNG", "LADESLOT", "ENTLADEGRENZE", "ZWANGSLADUNG"):
            hinweise.append(f"{e['zeit'][11:]} {e['ereignis'].capitalize()}: {e['info']}")
            fehler += e["ereignis"] == "FEHLER"
        elif e["ereignis"] in ("TOU_AN", "TOU_AUS") and e["quelle"] != "auto":
            hinweise.append(f"{e['zeit'][11:]} {e['ereignis'].replace('_', ' ')} manuell")
        if e["ereignis"] in ("TOU_AN", "TOU_AUS") and "unbestätigt" in e["info"]:
            hinweise.append(f"{e['zeit'][11:]} {e['ereignis'].replace('_', ' ')} unbestätigt")
        if e["ereignis"] in ("WR_AUS", "WR_AN") and "war schon" not in e["info"]:
            art = "aus" if e["ereignis"] == "WR_AUS" else "an"
            hinweise.append(f"{e['zeit'][11:]} WR {art} ({e['info']})")

    weck = next((e for e in evs if e["ereignis"] == "WECKEN"), None)
    if weck:
        hinweise.append(f"{weck['zeit'][11:]} Sonne – geweckt ({weck['info']})")
    winter = ladezeit == WINTER_LADEZEIT
    # Winterschlaf über mehrere Tage: Diese Nacht begann ohne neues Einschalten, weil der Akku
    # seit der Vornacht durchschläft (Morgenlauf fand TOU an) → als fortgesetzter Schlaf zählen.
    fort = winter and not an and morgen is not None and morgen["info"] == "TOU war an"
    if an and aus and aus["zeit"][11:] >= SPAET_AUS and not winter:
        hinweise.append(f"TOU erst um {aus['zeit'][11:]} aus")
    if an and not aus and vorbei:
        hinweise.append("Winterschlaf: durchgeschlafen (keine Sonne)" if winter else "TOU AUS nicht protokolliert")

    schlaf = None
    if (an or fort) and not aus and not vorbei:
        pass                     # laufende Nacht: Dauer steht erst morgens fest
    elif winter and (an or fort):
        # Winter (Slot ganztags): Schlaf von "TOU an" (bzw. Abendbeginn bei fortgesetztem Schlaf)
        # bis "TOU aus" (bzw. Abendbeginn am Folgetag, wenn durchgeschlafen) – keine Doppelzählung
        def abendbeginn(tag: date) -> datetime:
            return datetime.combine(tag, datetime.min.time()) + timedelta(
                hours=plan(tag)["abend"], minutes=SLOT_MINUTE)
        t_an = datetime.strptime(an["zeit"], "%Y-%m-%d %H:%M") if an else abendbeginn(d)
        t_aus = (datetime.strptime(aus["zeit"], "%Y-%m-%d %H:%M") if aus
                 else abendbeginn(d + timedelta(days=1)))
        schlaf = max(0, int((t_aus - t_an).total_seconds() // 60))
    elif an:
        # wirksame Schlafzeit = Überschneidung von "TOU an" und Ladeslot
        von_s, bis_s = ladezeit.split("-")
        slot_von = datetime.combine(d, datetime.strptime(von_s, "%H:%M").time())
        slot_bis = datetime.combine(d + timedelta(days=1), datetime.strptime(bis_s, "%H:%M").time())
        t_an = datetime.strptime(an["zeit"], "%Y-%m-%d %H:%M")
        t_aus = datetime.strptime(aus["zeit"], "%Y-%m-%d %H:%M") if aus else slot_bis
        schlaf = max(0, int((min(t_aus, slot_bis) - max(t_an, slot_von)).total_seconds() // 60))
    return {
        "an": an["zeit"][11:] if an else ("↻" if fort else None),
        "soc_an": float(an["soc"]) if an and an["soc"] else None,
        "aus": aus["zeit"][11:] if aus else ("↻" if winter and (an or fort) and vorbei else None),
        # SOC beim Aufwachen (TOU aus); sonst der erste Morgenlauf
        "soc_morgen": (float(aus["soc"]) if aus and aus["soc"]
                       else float(morgen["soc"]) if morgen and morgen["soc"] else None),
        "schlaf": schlaf,
        "hinweise": hinweise,
        "fehler": fehler,
        # ✓ statt ⚠: im Winter von der Sonne geweckt und keine Probleme (Fehler, Warnung, unbestätigt)
        "geweckt": weck is not None,
        "probleme": fehler > 0 or any(e["ereignis"] == "WARNUNG" or "unbestätigt" in e["info"] for e in evs),
        "vorbei": vorbei,
    }


def _buendeln(hinweise: list[str]) -> list[str]:
    """Gleiche Hinweise einer Nacht zusammenfassen: '11:01, 11:31 Warnung: …' statt jede Zeile
    einzeln. Ein Fehler "(zweimal in Folge)" bekommt statt des Zusatzes beide Zeiten (die der
    vorausgehenden gleichen Warnung wandert mit). Reihenfolge nach dem ersten Auftreten."""
    zweimal = " (zweimal in Folge)"
    gruppen: dict[str, list[tuple[int, str]]] = {}
    for i, h in enumerate(hinweise):
        if not (len(h) > 6 and h[2] == ":" and h[:2].isdigit() and h[3:5].isdigit() and h[5] == " "):
            gruppen.setdefault(h, []).append((i, ""))
            continue
        zeit, text = h[:5], h[6:]
        if text.startswith("Fehler: ") and zweimal in text:
            text = text.replace(zweimal, "")
            warnung = "Warnung: " + text[len("Fehler: "):]
            if gruppen.get(warnung):
                gruppen.setdefault(text, []).append(gruppen[warnung].pop())
                if not gruppen[warnung]:
                    del gruppen[warnung]
        gruppen.setdefault(text, []).append((i, zeit))
    zeilen = sorted(gruppen.items(), key=lambda g: min(i for i, _ in g[1]))
    return [f"{', '.join(z for _, z in sorted(e))} {text}" if e[0][1] else text for text, e in zeilen]


def _markierung(n: dict) -> str:
    """✓ = von der Sonne geweckt ohne Probleme; nichts = nur durchgeschlafen (Winterschlaf);
    ⚠ = sonstige Hinweise (Fehler, Warnungen, Ladeslot …)."""
    if n["geweckt"] and not n["probleme"]:
        return "✓"
    relevant = [h for h in n["hinweise"] if not h.startswith("Winterschlaf: durchgeschlafen")
                and not (" WR " in f" {h}" and "unbestätigt" not in h)]
    return "⚠" if relevant else ""


def _soc_paar(n: dict) -> str:
    """'15→13%' (SOC beim Einschalten → SOC morgens); ohne Einschalten nur '→44%'."""
    an = f"{n['soc_an']:.0f}" if n["soc_an"] is not None else ""
    frueh = (f"{n['soc_morgen']:.0f}%" if n["soc_morgen"] is not None
             else ("?" if n["vorbei"] else "…") if an else "")
    return f"{an}→{frueh}" if (an or frueh) else ""


def _kennzahlen(naechte: list[dict]) -> tuple[int, int, str, str, int]:
    geschlafen = [n for n in naechte if n["an"]]
    socs = [n["soc_an"] for n in geschlafen if n["soc_an"] is not None]
    schlaf = [n["schlaf"] for n in geschlafen if n["schlaf"]]
    return (len(geschlafen), len(naechte) - len(geschlafen),
            f"{sum(socs) / len(socs):.0f}%" if socs else "–",
            _dauer(int(sum(schlaf) / len(schlaf))) if schlaf else "–",
            sum(n["fehler"] for n in naechte))


def _statuszeile(now: datetime) -> str:
    """Kurzer Stand im Kopf von PROTOKOLL.md (schmal fürs Handy), leer außerhalb des Winterschlafs.
    Dez/Jan: Tage seit der Wechselrichter aus ist (gleiche Zählung wie WR_MAX_NAECHTE) + Status.
    Nov/Feb: nur Tage seit dem letzten Wecken."""
    ev = lies_ereignisse()
    if WR_AUS_AKTIV and now.month in WR_AUS_MONATE:
        start, an = None, None
        for e in ev:
            if e["ereignis"] == "WR_AUS" and start is None:
                start = date.fromisoformat(e["nacht"])
            elif e["ereignis"] == "WR_AN" and "unbestätigt" not in e["info"]:
                start, an = None, e
        tage = (now.date() - start).days if start else 0
        zuletzt = f" (zuletzt {datetime.strptime(an['zeit'], '%Y-%m-%d %H:%M'):%d.%m. %H:%M})" if an else ""
        pflicht_heute = (start is None and an is not None and "Nächte aus" in an["info"]
                         and an["zeit"][:10] == f"{now:%Y-%m-%d}" and phase(now) == "aus")
        status = "WR bleibt heute an" if pflicht_heute or tage >= WR_MAX_NAECHTE else "WR darf ausgehen"
        return f"Tage ohne Wecken: {tage}/{WR_MAX_NAECHTE}{zuletzt}  \nStatus: {status}"
    if now.month in WINTERSCHLAF_MONATE:
        wecken = [e for e in ev if e["ereignis"] == "WECKEN"]
        if wecken:
            zuletzt = datetime.strptime(wecken[-1]["zeit"], "%Y-%m-%d %H:%M")
            return f"Tage ohne Wecken: {(now.date() - zuletzt.date()).days} (zuletzt {zuletzt:%d.%m. %H:%M})"
    return ""


def erzeuge_markdown() -> str:
    """Erzeugt PROTOKOLL.md (letzte PROTOKOLL_TAGE Nächte + Monatsübersicht) und gibt den Text zurück."""
    nach_nacht: dict[date, list[dict]] = {}
    for e in lies_ereignisse():
        nacht = date.fromisoformat(e["nacht"])
        if e["ereignis"] in ("WECKEN", "TOU_AUS", "MORGEN"):
            # Ende einer Nacht: vor dem Abendbeginn gehört es zur Nacht davor (ältere Einträge
            # wurden noch mit der 12-Uhr-Grenze gespeichert). Alles andere bleibt, wie gespeichert.
            try:
                nacht = min(nacht, nacht_datum(datetime.strptime(e["zeit"], "%Y-%m-%d %H:%M")))
            except ValueError:
                pass
        nach_nacht.setdefault(nacht, []).append(e)
    laufend = nacht_datum(datetime.now())
    auswertung = {d: werte_nacht_aus(d, evs, vorbei=d < laufend) for d, evs in nach_nacht.items()}

    ende = max([nacht_datum(datetime.now()), *auswertung])
    erste = min(auswertung) if auswertung else ende
    start = max(erste, ende - timedelta(days=PROTOKOLL_TAGE - 1))

    # Detailtabelle der letzten Nächte (schmal, damit sie aufs Handy im Hochformat passt)
    zeilen, im_zeitraum, hinweis_zeilen = [], [], []
    # Ab 0:00 steht der heutige Tag schon oben – mit der Uhrzeit des ersten Abendchecks,
    # solange für die kommende Nacht noch nichts passiert ist (Nacht beginnt am Abend).
    heute = datetime.now().date()
    chk = f"| {heute:%d.%m.} | Chk→{plan(heute)['abend']}:{SLOT_MINUTE:02d} | | |"
    if heute > ende:
        zeilen.append(chk)
    d = ende
    while d >= start:
        tag = f"{d:%d.%m.}"
        n = auswertung.get(d)
        if n is None and d == heute:
            zeilen.append(chk)
        elif n is None:
            zeilen.append(f"| {tag} | | | k. D. |")
        else:
            im_zeitraum.append(n)
            if n["hinweise"]:
                hinweis_zeilen.append(f"- **{tag}** " + "; ".join(_buendeln(n["hinweise"])))
            zeilen.append("| " + " | ".join([
                tag,
                # Ein- und Ausschaltzeit mit geschütztem Bindestrich (U+2011) → kein Zeilenumbruch
                (f"{n['an']}\u2011{n['aus'] or ('…' if n['schlaf'] is None else '?')}" if n["an"] else "–"),
                _soc_paar(n) + _markierung(n),
                "läuft" if n["an"] and n["schlaf"] is None else (_dauer(n["schlaf"]) if n["an"] else "∞"),
            ]) + " |")
        d -= timedelta(days=1)
    k = _kennzahlen(im_zeitraum)

    # Monatsübersicht (gesamte Historie, neueste oben)
    monate: dict[tuple[int, int], list[dict]] = {}
    for d, n in auswertung.items():
        monate.setdefault((d.year, d.month), []).append(n)
    monats_zeilen = []
    for (j, m) in sorted(monate, reverse=True)[:MONATS_UEBERSICHT]:
        mk = _kennzahlen(monate[(j, m)])
        monats_zeilen.append(f"| {m:02d}/{j % 100:02d} | {mk[0]} | {mk[1]} | {mk[2]} | {mk[3]} | {mk[4]} |")

    nach_oben = "[↑ Top](#protokoll-akku-schlaf)"
    text = "\n".join([
        "# Protokoll Akku-Schlaf",
        "",
        f"Stand {datetime.now():%d.%m.%Y %H:%M} · automatisch erzeugt",
        "",
        *([z, ""] if (z := _statuszeile(datetime.now())) else []),
        "Springen zu: [Hinweise](#hinweise-zur-nacht-datum) · [Monate](#monate) · [Legende](#legende)",
        "",
        "## Nächte",
        "",
        f"Letzte {PROTOKOLL_TAGE} Nächte, neueste oben.",
        "",
        "| 💤 | ∞ | Ø SOC an | Ø Dauer | Fehler |",
        "|---|---|---|---|---|",
        f"| {k[0]} | {k[1]} | {k[2]} | {k[3]} | {k[4]} |",
        "",
        "| Nacht | TOU | SOC 1→0 | Dauer |",
        "|---|---|---|---|",
        *zeilen,
        "",
        "## Hinweise zur Nacht (Datum)",
        "",
        nach_oben,
        "",
        *(hinweis_zeilen[:HINWEISE_MAX] or [f"Keine Hinweise in den letzten {PROTOKOLL_TAGE} Nächten."]),
        *([f"- … {len(hinweis_zeilen) - HINWEISE_MAX} weitere Nächte mit Hinweisen, siehe "
           "[`protokoll/ereignisse.csv`](protokoll/ereignisse.csv)"] if len(hinweis_zeilen) > HINWEISE_MAX else []),
        "",
        "## Monate",
        "",
        f"{nach_oben} · Bis zu {MONATS_UEBERSICHT} Monate, neueste oben.",
        "",
        "| Monat | 💤 | ∞ | Ø SOC | Ø Dauer | Fehler |",
        "|---|---|---|---|---|---|",
        *monats_zeilen,
        "",
        "## Legende",
        "",
        nach_oben,
        "",
        "- **TOU**: TOU an‑aus (Uhrzeiten); – = nicht nötig, … = läuft noch, ? = Aus nicht protokolliert, "
        "↻ = Winterschlaf ohne Sonne, Akku schlief über den Tag weiter, "
        "Chk→17:15 = Nacht dieses Tages beginnt mit dem Abendcheck um diese Uhrzeit",
        "- **SOC 1→0**: SOC beim Einschalten (TOU 1) → SOC beim Aufwachen (TOU 0; sonst erster Lauf am Morgen) "
        "(… = Nacht läuft noch, ? = kein Wert)",
        "- **Dauer**: wirksame Schlafzeit in Stunden (TOU an *und* Ladeslot aktiv)",
        "- **💤**: Nächte, in denen die Akkus geschlafen haben",
        "- **∞**: Akkus liefen durch (TOU blieb aus); in den Übersichten: Anzahl solcher Nächte",
        "- **⚠**: Hinweis vorhanden (Fehler, manuelle Schaltung, Ladeslot-Wechsel), siehe [Hinweise](#hinweise-zur-nacht-datum); "
        "ohne Symbol bei ↻ = Winterschlaf ohne Sonne durchgeschlafen, alles in Ordnung",
        "- **✓**: Winterschlaf – von der Sonne geweckt, ohne Probleme (bei Fehlern/Warnungen stattdessen ⚠)",
        "- **k. D.**: keine Daten für diese Nacht",
        "- Eine Nacht zählt zu dem Tag bzw. Monat, an dem sie beginnt, und dauert bis zum nächsten Abendbeginn "
        "(z. B. 17:15) – auch ein Wecken am Nachmittag gehört noch zur Nacht davor.",
        "",
        "Rohdaten: [`protokoll/ereignisse.csv`](protokoll/ereignisse.csv)",
        "",
    ])
    PROTOKOLL_MD.write_text(text, encoding="utf-8")
    return text

START = time.monotonic()


def restzeit() -> float:
    return MAX_LAUFZEIT - (time.monotonic() - START)


# ------------------------------- API ---------------------------------------
def _headers(endpoint: str, body: str) -> dict:
    content_md5 = base64.b64encode(hashlib.md5(body.encode()).digest()).decode()
    content_type = "application/json"
    gmt_date = formatdate(usegmt=True)
    to_sign = "\n".join(["POST", content_md5, content_type, gmt_date, endpoint])
    signature = base64.b64encode(
        hmac.new(API_SECRET.encode(), to_sign.encode(), hashlib.sha1).digest()
    ).decode()
    return {
        "Content-MD5": content_md5,
        "Content-Type": content_type,
        "Date": gmt_date,
        "Authorization": f"API {API_ID}:{signature}",
    }


def _post(endpoint: str, payload: dict) -> object:
    if not (API_ID and API_SECRET and INVERTER_SN):
        raise Fehler("Fehlt: SOLIS_KEY_ID, SOLIS_KEY_SECRET oder SOLIS_INVERTER_SN")

    body = json.dumps(payload)
    last_err = None
    for attempt in range(3):  # die Cloud-API ist gelegentlich zickig
        if restzeit() < 5:
            break
        try:
            r = requests.post(BASE_URL + endpoint, data=body,
                              headers=_headers(endpoint, body),
                              timeout=min(TIMEOUT.get(endpoint, 15), max(3, restzeit())))
            r.raise_for_status()
            js = r.json()
            if str(js.get("code")) != "0":
                if str(js.get("code")) in KEINE_WIEDERHOLUNG:
                    # z. B. fehlende Berechtigung: Wiederholen bringt nichts, sofort melden
                    raise KeinRetry(f"{endpoint}: API-Fehler {js.get('code')}: {js.get('msg')}")
                raise Fehler(f"API-Fehler {js.get('code')}: {js.get('msg')}")
            return js.get("data")
        except KeinRetry:
            raise
        except Exception as e:  # noqa: BLE001
            last_err = e
            if attempt < 2:
                pause = WIEDERHOL_PAUSEN[attempt]
                if restzeit() < pause + 20:
                    break
                time.sleep(pause)
    raise CloudFehler(f"{endpoint} fehlgeschlagen: {last_err or 'Zeitlimit erreicht'}")


def read_cid(cid: int) -> str:
    data = _post("/v2/api/atRead", {"inverterSn": INVERTER_SN, "cid": cid})
    return data["msg"]


def write_cid(cid: int, value: str, old_value: str | None = None) -> None:
    payload = {"inverterSn": INVERTER_SN, "cid": cid, "value": value}
    if old_value is not None:
        payload["yuanzhi"] = old_value  # alter Wert, wie ihn die Solis-App mitsendet
    data = _post("/v2/api/control", payload)
    for item in data or []:
        if str(item.get("code", "0")) != "0":
            raise Fehler(f"Control fehlgeschlagen: {item.get('msg')}")


_DETAIL: dict = {}


def _detail() -> dict:
    """inverterDetail – pro Lauf nur einmal abfragen (SOC und Netzwert kommen aus demselben Aufruf)."""
    if not _DETAIL:
        _DETAIL.update(_post("/v1/api/inverterDetail", {"sn": INVERTER_SN}) or {})
    return _DETAIL


def read_netz() -> tuple[float, float]:
    """Netzleistung am Smart-Meter in W (positiv = Einspeisung, negativ = Bezug) und Alter der
    Daten in Minuten. Nutzt das dokumentierte Feld psum (+ psumStr), sonst psumOrgin (W)."""
    data = _detail()
    if data.get("psum") is not None:
        einheit = str(data.get("psumStr") or "kW").strip().lower()
        watt = float(data["psum"]) * (1000 if einheit == "kw" else 1)
    elif data.get("psumOrgin") is not None:
        watt = float(data["psumOrgin"])
    else:
        raise Fehler("Netzwert (psum) fehlt in inverterDetail")
    ts = data.get("dataTimestamp")
    alter = ((datetime.now() - datetime.fromtimestamp(int(ts) / 1000)).total_seconds() / 60
             if ts else 999.0)
    return watt, alter


def read_soc() -> tuple[float, str]:
    """Akku-SOC in % und Zeitpunkt der letzten Meldung des Datenloggers."""
    data = _detail()
    soc = data.get("batteryCapacitySoc")
    if soc is None:
        raise Fehler("Feld 'batteryCapacitySoc' fehlt in inverterDetail")
    ts = data.get("dataTimestamp")
    stand = datetime.fromtimestamp(int(ts) / 1000).strftime("%d.%m. %H:%M") if ts else ""
    return float(soc), stand


# ----------------------------- Logik ---------------------------------------
def decode(mode: int) -> str:
    active = [name for bit, name in BITS.items() if mode & (1 << bit)]
    return f"{mode} (0b{mode:012b}) → " + (", ".join(active) or "keine Bits gesetzt")


def nacht_datum(now: datetime) -> date:
    """Eine Nacht gehört zum Tag, an dem sie abends beginnt – und dauert bis zum nächsten
    Abendbeginn (z. B. 17:15). Alles davor, auch ein Wecken am Nachmittag im Winterschlaf,
    zählt noch zur Nacht vom Vortag."""
    return now.date() if now.hour >= plan(now.date())["abend"] else (now - timedelta(days=1)).date()


def plan(d: date) -> dict:
    """Plan für die Nacht, die am Tag d beginnt: Abendbeginn, SOC-Schwelle, Ladezeit."""
    m = MONATSPLAN[d.month]
    sommerzeit = bool(datetime(d.year, d.month, d.day, 18, tzinfo=ZEITZONE).dst())
    abend = m["abend_sz"] if sommerzeit and "abend_sz" in m else m["abend"]
    ladezeit = (WINTER_LADEZEIT if d.month in WINTERSCHLAF_MONATE
                else f"{abend:02d}:{SLOT_MINUTE:02d}-{AUS_BEGINN:02d}:{SLOT_MINUTE:02d}")
    return {"abend": abend, "soc": m["soc"], "odsoc": m.get("odsoc", ODSOC_NORMAL),
            "fsoc": m.get("fsoc", FSOC_NORMAL), "ladezeit": ladezeit}


def winterschlaf(now: datetime) -> bool:
    """Tagsüber in einem Wintermonat: Akku darf bis zur ersten Einspeisung weiterschlafen."""
    return now.month in WINTERSCHLAF_MONATE and phase(now) == "aus"


def plan_text(d: date) -> str:
    p = plan(d)
    return f"ab {p['abend']}:{SLOT_MINUTE:02d}, SOC <= {p['soc']} %"


# Ältere Protokollzeilen enthalten noch den Saisonnamen statt der Ladezeit
_ALTE_SAISONS = {"winter": "18:00-07:00", "sommer": "20:00-07:00"}


def ladezeit_aus_protokoll(wert: str, d: date) -> str:
    if "-" in (wert or ""):
        return wert
    return _ALTE_SAISONS.get(wert, plan(d)["ladezeit"])


def phase(now: datetime) -> str:
    h = now.hour
    if h >= plan(now.date())["abend"] or h <= PRUEF_ENDE:
        return "pruefen"
    return "aus"


def entscheide(now: datetime, tou_an: bool | None, soc: float | None) -> tuple[bool | None, str]:
    """(Soll-Zustand oder None = nichts tun, Begründung)."""
    if winterschlaf(now):
        if not tou_an:
            return None, "Tagsüber, Akku ist wach → nichts zu tun"
        netz = LOG.get("netz")
        if netz is None:
            return None, "Winterschlaf: Netzwert unbekannt → Akku schläft weiter"
        if netz >= WECK_SCHWELLE_W:
            return False, (f"Winterschlaf: Einspeisung {netz:.0f} W >= {WECK_SCHWELLE_W} W "
                           "→ Sonne, Akku wecken (TOU AUS)")
        art = (f"Einspeisung {netz:.0f} W < {WECK_SCHWELLE_W} W" if netz >= 0
               else f"Netzbezug {-netz:.0f} W, keine Einspeisung")
        return None, f"Winterschlaf: {art} → Akku schläft weiter"
    if phase(now) == "aus":
        heute = plan(now.date())["abend"]
        return False, f"Tagsüber (ab {AUS_BEGINN}:{SLOT_MINUTE:02d} bis {heute}:{SLOT_MINUTE:02d}) → TOU AUS, Akkus laufen normal"

    # Prüfphase – hier wird NUR eingeschaltet, nie ausgeschaltet
    schwelle = plan(nacht_datum(now))["soc"]
    if tou_an:
        return None, "TOU ist bereits AN (Akkus schlafen) → bleibt bis morgens so"
    if soc is None:
        return None, "SOC nicht lesbar → keine Änderung"
    if soc <= schwelle:
        return True, f"SOC {soc:.0f} % <= {schwelle} % → Akkus schlafen legen (TOU AN)"
    return None, f"SOC {soc:.0f} % > {schwelle} % → Akkus laufen weiter"


def tou_bit(raw: str) -> bool:
    return bool(int(raw) & (1 << BIT_TOU))


def schalte(enable: bool, dry_run: bool) -> bool:
    """Setzt NUR das TOU-Bit mit EINEM Schreibbefehl.
    Rückgabe: True = Zustand bestätigt (oder war schon so), False = unbestätigt."""
    ziel = "AN" if enable else "AUS"
    old_raw = read_cid(CID_STORAGE_MODE)      # nötig: Bitfeld lesen, nur ein Bit ändern
    old = int(old_raw)
    if tou_bit(old_raw) == enable:
        print(f"TOU ist bereits {ziel} – nichts zu tun.")
        return True
    new = old | (1 << BIT_TOU) if enable else old & ~(1 << BIT_TOU)
    print(f"Schreibe: {decode(old)}  →  {decode(new)}")
    if dry_run:
        print("Dry-Run – es wurde nichts geschrieben.")
        return True
    write_cid(CID_STORAGE_MODE, str(new), old_raw)
    print(f"Schreibbefehl TOU {ziel} von der Cloud angenommen.")
    ereignis = "TOU_AN" if enable else "TOU_AUS"

    if not RUECKLESEN:
        print("Rücklesen abgeschaltet – Kontrolle beim nächsten Lauf.")
        protokolliere(ereignis, LOG["soc"], "geschrieben (ohne Rücklesen)")
        return True

    # Befehl läuft Cloud → Datenlogger → Wechselrichter; etwas warten.
    for warte in RUECKLESE_WARTEZEIT:
        if restzeit() < warte + 10:
            break
        time.sleep(warte)
        try:
            if tou_bit(read_cid(CID_STORAGE_MODE)) == enable:
                print(f"OK – TOU {ziel}, am Wechselrichter bestätigt.")
                protokolliere(ereignis, LOG["soc"], "bestätigt")
                return True
        except Fehler as e:
            print(f"Rücklesen hakt: {e}")
    print(f"::warning::TOU {ziel} noch nicht bestätigt – der nächste Lauf prüft erneut.")
    protokolliere(ereignis, LOG["soc"], "unbestätigt")
    return False


def setze_ladeslot(d: date, dry_run: bool, alt: str | None = None) -> bool:
    """Setzt Ladestrom und Ladezeit von Slot 1 (CID 103) auf den Plan der Nacht ab Tag d.
    Format: Ladestrom,Entladestrom,Ladezeit,Entladezeit (× 3 Slots).
    Alles andere (Entladung, Slots 2 und 3) bleibt unverändert."""
    ziel = {"zeit": plan(d)["ladezeit"], "strom": LADESTROM}
    if alt is None:
        alt = read_cid(CID_CHARGE_DISCHARGE)
    teile = alt.split(",")
    if len(teile) != 12:
        raise Fehler(f"Unerwartetes Format von CID {CID_CHARGE_DISCHARGE}: {alt}")
    neu_teile = list(teile)
    neu_teile[0] = ziel["strom"]
    neu_teile[2] = ziel["zeit"]
    neu = ",".join(neu_teile)
    print(f"Ladeslot 1 → Plan ab {d:%d.%m.} ({ziel['strom']} A, {ziel['zeit']})")
    print(f"Ladeslots alt: {alt}")
    print(f"Ladeslots neu: {neu}")
    if neu == alt:
        print("Keine Änderung nötig.")
        return True
    if dry_run:
        print("Dry-Run – es wurde nichts geschrieben.")
        return True
    write_cid(CID_CHARGE_DISCHARGE, neu, alt)
    print("Schreibbefehl von der Cloud angenommen.")
    text = f"{ziel['zeit']}, {ziel['strom']} A"
    if restzeit() < 25:
        protokolliere("LADESLOT", None, f"{text}, ohne Kontrolle (Zeitbudget)")
        print("Kein Zeitbudget mehr für die Kontrolle – der nächste Lauf prüft erneut.")
        return True
    ok, zurueck = zuruecklesen(CID_CHARGE_DISCHARGE,
                               lambda w: len(w.split(",")) == 12 and w.split(",")[2] == ziel["zeit"])
    if ok is None:
        protokolliere("LADESLOT", None, f"{text}, Kontrolle unvollständig (Zeitbudget)")
        print("Kontrolle aus Zeitmangel unvollständig – der nächste Lauf prüft erneut.")
        return True
    protokolliere("LADESLOT", None, f"{text}, {'bestätigt' if ok else 'unbestätigt'}")
    if ok:
        print(f"OK – Ladezeit {ziel['zeit']} bestätigt. Ladestrom wird als '{zurueck.split(',')[0]}' "
              f"angezeigt (0,1 A erscheint gerundet als 0) – bitte in der App kontrollieren.")
        return True
    print("::warning::Neue Ladezeit nicht bestätigt – Cloud hat angenommen, Wechselrichter "
          "hat nicht übernommen (Datenlogger offline?).")
    return False


def zuruecklesen(cid: int, passt) -> tuple[bool | None, str]:
    """Kontrolle nach dem Schreiben: bis zu zwei Rücklesungen (RUECKLESE_WARTEZEIT).
    Rückgabe True = bestätigt, False = nach allen Kontrollen nicht bestätigt,
    None = Kontrolle aus Zeitmangel unvollständig (der nächste Lauf prüft erneut).
    Ein Cloud-Aussetzer beim Rücklesen zählt als 'nicht bestätigt'."""
    wert = ""
    for i, warte in enumerate(RUECKLESE_WARTEZEIT):
        if restzeit() < warte + 10:
            return None, wert
        time.sleep(warte)
        try:
            wert = read_cid(cid)
        except Fehler as e:
            print(f"Rücklesen ({i + 1}. Kontrolle) fehlgeschlagen: {e}")
            continue
        print(f"Zurückgelesen ({i + 1}. Kontrolle): {wert}")
        if passt(wert):
            return True, wert
    return False, wert


def heute_unbestaetigt(ereignis: str, now: datetime) -> bool:
    """True, wenn heute schon ein Schreibversuch dieser Art unbestätigt blieb (Sperre:
    höchstens ein Versuch pro Tag). Ohne Protokoll nicht feststellbar → False."""
    heute = now.strftime("%Y-%m-%d")
    return any(e["ereignis"] == ereignis and e["zeit"].startswith(heute) and "unbestätigt" in e["info"]
               for e in lies_ereignisse())


def strom_passt(gelesen: str, ziel: str) -> bool:
    """Vergleicht den gelesenen Ladestrom mit dem Ziel. 0,1 A liest die API als 0,
    deshalb gilt bei Zielen unter 1 A alles bis 0,1 A als passend. Ein deutlich
    höherer Wert (z. B. 50 A aus einer früheren Einstellung) wird erkannt.
    Unlesbare Werte gelten als passend, damit nicht endlos neu geschrieben wird."""
    try:
        g, z = float(gelesen), float(ziel)
    except ValueError:
        return True
    return g <= 0.1 if z < 1 else abs(g - z) < 0.05


def ladeslot_abgleich(now: datetime, dry_run: bool) -> bool:
    """Morgens: Ladeslot 1 auf den Plan der kommenden Nacht setzen, falls die Zeit
    abweicht oder der Ladestrom deutlich zu hoch ist (0,1 A liest die API als 0).
    Rückgabe False = Schreibversuch nicht bestätigt (→ Fehler + E-Mail)."""
    heute = now.date()
    ziel = plan(heute)["ladezeit"]
    if restzeit() < 35:
        print("Ladeslot-Abgleich übersprungen (Zeitbudget) – nächster Lauf.")
        return True
    alt = read_cid(CID_CHARGE_DISCHARGE)
    teile = alt.split(",")
    if len(teile) == 12 and teile[2] == ziel:
        if strom_passt(teile[0], LADESTROM):
            print(f"Ladeslot 1 passt zum Plan ({teile[2]}).")
            return True
        print(f"Ladeslot 1: Zeit passt, aber Ladestrom '{teile[0]}' A statt "
              f"{LADESTROM} A – wird korrigiert.")
    else:
        print(f"Neuer Abendbeginn: Ladeslot 1 ({teile[2] if len(teile) == 12 else '?'}) → {ziel}.")
    if heute_unbestaetigt("LADESLOT", now):
        print("Sperre: Heute blieb schon ein Schreibversuch unbestätigt – nächster Versuch morgen früh.")
        return True
    if setze_ladeslot(heute, dry_run, alt):
        return True
    protokolliere("FEHLER", None, f"Ladeslot {ziel} nicht übernommen (Datenlogger offline?) – "
                                  "nächster Versuch morgen früh")
    return False


def odsoc_aktiv() -> bool:
    return ODSOC_STEUERN and ODSOC_NORMAL is not None


def setze_entladegrenze(d: date, dry_run: bool, alt: str | None = None, art: str = "odsoc") -> bool:
    """Setzt eine SOC-Grenze (art: "odsoc" Entladegrenze, "fsoc" Zwangslade-SOC) auf den Plan der
    Nacht ab Tag d. Ein Schreibbefehl, danach Kontrolle durch Zurücklesen."""
    cid, ereignis, name = SOC_GRENZEN[art]
    ziel = plan(d)[art]
    if alt is None:
        alt = read_cid(cid)
    try:
        ist = int(float(alt))
    except ValueError:
        raise Fehler(f"{name} (CID {cid}) unlesbar: {alt!r}")
    if not 5 <= ziel <= 50:
        raise Fehler(f"{name} {ziel} % außerhalb 5–50 % – bitte MONATSPLAN prüfen")
    if ist == ziel:
        print(f"{name} passt zum Plan ({ist} %).")
        return True
    print(f"{name} {ist} % → {ziel} % (Plan ab {d:%d.%m.})")
    if dry_run:
        print("Dry-Run – es wurde nichts geschrieben.")
        return True
    write_cid(cid, str(ziel), alt)
    print("Schreibbefehl von der Cloud angenommen.")
    if restzeit() < 25:
        protokolliere(ereignis, None, f"{ist} → {ziel} %, ohne Kontrolle (Zeitbudget)")
        print("Kein Zeitbudget mehr für die Kontrolle – der nächste Lauf prüft erneut.")
        return True
    def passt(w: str) -> bool:
        try:
            return int(float(w)) == ziel
        except ValueError:
            return False
    ok, zurueck = zuruecklesen(cid, passt)
    if ok is None:
        protokolliere(ereignis, None, f"{ist} → {ziel} %, Kontrolle unvollständig (Zeitbudget)")
        print("Kontrolle aus Zeitmangel unvollständig – der nächste Lauf prüft erneut.")
        return True
    protokolliere(ereignis, None, f"{ist} → {ziel} %, {'bestätigt' if ok else 'unbestätigt'}")
    if ok:
        print(f"OK – {name} {ziel} % bestätigt.")
        return True
    print(f"::warning::{name} nicht bestätigt (gelesen: {zurueck or '?'}) – Cloud hat angenommen, "
          "Wechselrichter hat nicht übernommen (Datenlogger offline?).")
    return False


def entladegrenze_abgleich(now: datetime, dry_run: bool, art: str = "odsoc") -> bool:
    """Morgens: SOC-Grenze (Entladegrenze bzw. Zwangslade-SOC) mit dem Plan der kommenden Nacht
    vergleichen (nur lesen),
    bei Abweichung schreiben – höchstens ein unbestätigter Versuch pro Tag (Sperre).
    Fehlt das Zeitbudget, macht es der nächste Lauf. Rückgabe False → Fehler + E-Mail."""
    cid, ereignis, name = SOC_GRENZEN[art]
    if restzeit() < 35:
        print(f"{name}-Abgleich übersprungen (Zeitbudget) – nächster Lauf.")
        return True
    ziel = plan(now.date())[art]
    alt = read_cid(cid)
    if alt.strip() == str(ziel) or _gleich(alt, ziel):
        print(f"{name} passt zum Plan ({ziel} %).")
        return True
    if not ODSOC_SCHREIBEN:
        text = f"{name} {alt.strip()} % statt {ziel} % – bitte am Gerät einstellen"
        if any(e["ereignis"] == "FEHLER" and e["info"].startswith(name) and "am Gerät" in e["info"]
               and e["zeit"].startswith(now.strftime("%Y-%m-%d")) for e in lies_ereignisse()):
            print(f"{text} (Erinnerung heute schon verschickt).")
            return True
        print(f"::error::{text} (Overdischarge-SOC ist aus der Ferne nicht schreibbar).")
        protokolliere("FEHLER", None, text)
        return False
    if heute_unbestaetigt(ereignis, now):
        print(f"Sperre: {name} {alt} % statt {ziel} %, aber heute blieb schon ein Schreibversuch "
              "unbestätigt – nächster Versuch morgen früh.")
        return True
    if setze_entladegrenze(now.date(), dry_run, alt, art):
        return True
    protokolliere("FEHLER", None, f"{name} {ziel} % nicht übernommen (Datenlogger offline?) – "
                                  "nächster Versuch morgen früh")
    return False


def _gleich(wert: str, ziel: int) -> bool:
    try:
        return int(float(wert)) == ziel
    except ValueError:
        return False


def zeige_pv() -> None:
    """Zeigt alle Felder aus inverterDetail roh an (nur lesen) – zur Suche nach Netz-/PV-Werten."""
    import re
    data = _post("/v1/api/inverterDetail", {"sn": INVERTER_SN})
    # Alle Einzelwerte ausgeben, außer leeren PV-Strings 3–32 (das Gerät hat höchstens 2)
    leer = re.compile(r"^[uip]Pv([3-9]|[1-3]\d)(Str)?$|^pow([3-9]|[1-3]\d)(Str)?$")
    print("Alle Felder aus inverterDetail (roh):")
    for k in sorted(data):
        if not isinstance(data[k], (dict, list)) and not leer.match(k) and k != "sn":
            print(f"  {k:28} = {data[k]!r}")


# --------------------------- Web-Sitzung (Ein/Aus) -------------------------
# Die offizielle Cloud-API gibt Ein/Aus (CID 52/54) nur mit Parameterfreigabe frei (sonst B0610).
# Die SolisCloud-Weboberfläche schaltet denselben Wert (Register 43007: 190 = an, 222 = aus) über
# den Steuerbaum, auch ohne diese Freigabe. Dieses Modul meldet sich dafür wie der Browser an,
# liest den aktuellen Wert, schaltet und meldet sich wieder ab. Das Passwort wird als MD5-Hash
# gesendet (so macht es die Weboberfläche) und nie ausgegeben; die Sitzung hält den Cookie selbst.
WEB_MENU_PID = "5164"       # Menüpunkt "on/off" im Steuerbaum
WEB_ONOFF_CID = "5162"      # Kind-Knoten mit dem aktuellen Wert (Feld currentValue)
WEB_WERT_AN, WEB_WERT_AUS = "190", "222"
WEB_VERSION = "5.3.142"
WEB_TIMEOUT = 20
# Von der SolisCloud-Weboberfläche verwendete interne Request-Signatur ("WEB 2424:…").
# Das ist NICHT SOLIS_KEY_SECRET / die offizielle API-Signatur. Der Schlüssel dazu steht im
# Secret WEB_SIGN_SECRET (oben eingelesen), nicht im Code.
WEB_SIGN_KEY_ID = "2424"


class WebSitzung:
    """Kurzlebige angemeldete Sitzung auf der SolisCloud-Weboberfläche – nur für Ein/Aus."""

    def __init__(self) -> None:
        if not (WEB_USER and WEB_PASS and WEB_SIGN_SECRET):
            raise Fehler("Fehlt: SOLIS_WEB_USER, SOLIS_WEB_PASS oder WEB_SIGN_SECRET")
        self.s = requests.Session()
        self.geraet = WEB_DEVICE_ID   # leer = nach dem Login über die Seriennummer nachschlagen
        self.client_id = secrets.token_hex(32)   # wie die Browser-Geräte-Kennung, pro Lauf neu
        self.angemeldet = False

    def _headers(self, body: str, pfad: str) -> dict:
        """Erzeugt die von der Weboberfläche erwartete WEB-HMAC-SHA1-Signatur.

        Solis erwartet hier ausdrücklich den Präfix WEB 2424 (nicht die offizielle
        API-Signatur `API <KeyID>:...`). Signiert wird der Pfad OHNE `/api` und
        als Content-Type im Signaturtext nur `application/json`.
        """
        content_md5 = base64.b64encode(hashlib.md5(body.encode("utf-8")).digest()).decode("ascii")
        zeit = formatdate(usegmt=True)
        sign_pfad = pfad[4:] if pfad.startswith("/api/") else pfad
        sign_text = f"POST\n{content_md5}\napplication/json\n{zeit}\n{sign_pfad}"
        signatur = base64.b64encode(
            hmac.new(WEB_SIGN_SECRET.encode("ascii"), sign_text.encode("utf-8"), hashlib.sha1).digest()
        ).decode("ascii")
        return {
            "Authorization": f"WEB {WEB_SIGN_KEY_ID}:{signatur}",
            "Content-MD5": content_md5,
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "Language": "2",
            "Platform": "Web",
            "Time": zeit,
            "Version": WEB_VERSION,
            "X-Cloud-Platform": "GLY",
            "X-Theme": "light",
            "device-id": self.client_id,
        }

    def _post(self, pfad: str, payload: dict) -> dict:
        if restzeit() < 6:
            raise Fehler("Zeitbudget vor Web-Aufruf erschöpft")
        voll = {**payload, "localTime": int(time.time() * 1000), "localTimeZone": 1, "language": "2"}
        body = json.dumps(voll, separators=(",", ":"), ensure_ascii=False)
        try:
            r = self.s.post(WEB_BASE + pfad, data=body, headers=self._headers(body, pfad),
                            timeout=min(WEB_TIMEOUT, max(4, restzeit())))
            r.raise_for_status()
            js = r.json()
        except (requests.RequestException, ValueError) as e:
            # Netz-/HTTP-/JSON-Fehler als Fehler melden → Automatik gibt nur eine Warnung aus
            raise Fehler(f"Web {pfad.split('/')[-1]}: {type(e).__name__}") from None
        if not js.get("success") or str(js.get("code")) != "0":
            # Passwort/Code nie mitloggen – nur der API-Code und die Meldung
            raise Fehler(f"Web {pfad.split('/')[-1]}: {js.get('code')} {js.get('msg') or ''}".strip())
        return js

    def login(self) -> None:
        self._post("/api/user/login2",
                   {"userInfo": WEB_USER, "passWord": hashlib.md5(WEB_PASS.encode()).hexdigest(),
                    "yingZhenType": 1})
        self.angemeldet = True
        if not self.geraet:
            self.geraet = self._geraet_suchen()

    def _geraet_suchen(self) -> str:
        """Interne Geräte-ID der Weboberfläche über die Inverter-Liste und SOLIS_INVERTER_SN."""
        js = self._post("/api/inverter/index/list",
                        {"pageSize": 50, "pageNo": 1, "orderBy": "name", "orderByAsc": "true"})
        recs = ((js.get("data") or {}).get("page") or {}).get("records") or []
        treffer = [r for r in recs if INVERTER_SN and str(r.get("sn", "")).strip() == INVERTER_SN.strip()]
        if not treffer and len(recs) == 1:
            treffer = recs        # nur ein Wechselrichter im Konto
        if not treffer or not treffer[0].get("id"):
            raise Fehler("Wechselrichter in der Web-Liste nicht gefunden (SOLIS_INVERTER_SN prüfen)")
        return str(treffer[0]["id"])

    def logout(self) -> None:
        if not self.angemeldet:
            return
        try:
            self._post("/api/user/logout1", {})
        except Exception:   # Abmelden darf keinen Lauf rot machen
            pass
        finally:
            self.angemeldet = False

    def _onoff_knoten(self) -> dict:
        js = self._post("/api/device/control/webTree",
                        {"pid": WEB_MENU_PID, "refreshParams": [],
                         "deviceId": self.geraet, "deviceType": "inverter"})
        for n in js.get("data") or []:
            if str(n.get("id")) == WEB_ONOFF_CID:
                return n
        raise Fehler("Ein/Aus-Knoten (5162) nicht im Steuerbaum gefunden")

    def zustand(self) -> str:
        return str(self._onoff_knoten().get("currentValue", "")).strip()

    def schalten(self, ziel_wert: str, alt_wert: str) -> None:
        js = self._post("/api/device/atCommand",
                        {"cid": WEB_ONOFF_CID, "value": ziel_wert, "yuanzhi": alt_wert,
                         "deviceId": self.geraet, "deviceType": "inverter"})
        for item in js.get("data") or []:
            if str(item.get("code", "0")) != "0" or "Success" not in str(item.get("msg", "")):
                raise Fehler(f"Web-Schaltbefehl abgelehnt: {item.get('msg')}")


def wr_web_schalten(an: bool, dry_run: bool) -> bool:
    """Ein/Aus über die Weboberfläche: anmelden, lesen, schalten, zurücklesen, abmelden."""
    ziel = WEB_WERT_AN if an else WEB_WERT_AUS
    text = "AN" if an else "AUS"
    ereignis = "WR_AN" if an else "WR_AUS"
    sitz = WebSitzung()
    try:
        sitz.login()
        alt = sitz.zustand()
        if alt == ziel:
            print(f"Wechselrichter ist bereits {text}.")
            protokolliere(ereignis, LOG.get("soc"), "war schon so")
            return True
        print(f"Wechselrichter → {text} (Web, {alt or '?'} → {ziel})")
        if dry_run:
            print("Dry-Run – es wurde nichts geschaltet.")
            return True
        sitz.schalten(ziel, alt or ziel)
        print("Schaltbefehl von der Weboberfläche angenommen.")
        if restzeit() < 20:
            protokolliere(ereignis, LOG.get("soc"), "ohne Kontrolle (Zeitbudget)")
            return True
        ok, zurueck = None, ""
        for pause in RUECKLESE_WARTEZEIT:
            time.sleep(min(pause, max(0.0, restzeit() - 6)))
            try:
                zurueck = sitz.zustand()
                ok = zurueck == ziel
                if ok:
                    break
            except Fehler:
                pass
        protokolliere(ereignis, LOG.get("soc"),
                      f"{LOG.get('wr_grund', '')}{'bestätigt' if ok else 'unbestätigt'}")
        if ok:
            print(f"OK – Wechselrichter {text} bestätigt.")
        else:
            print(f"::warning::Wechselrichter {text} nicht bestätigt (gelesen: {zurueck or '?'}).")
        return bool(ok)
    finally:
        sitz.logout()


def wr_zustand() -> str:
    """Aktueller Ein/Aus-Zustand. Web: currentValue des Steuerbaums. API: CID 52/54."""
    if WR_WEG == "web":
        sitz = WebSitzung()
        try:
            sitz.login()
            w = sitz.zustand()
        finally:
            sitz.logout()
        return {WEB_WERT_AN: "an", WEB_WERT_AUS: "aus"}.get(w, f"unklar (Web: {w!r})")
    a, b = read_cid(CID_WR_AN).strip(), read_cid(CID_WR_AUS).strip()
    if a == b == WR_WERT_AN:
        return "an"
    if a == b == WR_WERT_AUS:
        return "aus"
    return f"unklar (CID {CID_WR_AN}={a!r}, CID {CID_WR_AUS}={b!r})"


def wr_schalten(an: bool, dry_run: bool) -> bool:
    """Schaltet den Wechselrichter AN (190) oder AUS (222), danach Kontrolle durch Zurücklesen.
    Rückgabe True = bestätigt (oder war schon so). Weg je nach WR_WEG (Web oder offizielle API)."""
    if WR_WEG == "web":
        return wr_web_schalten(an, dry_run)
    ziel_wert = WR_WERT_AN if an else WR_WERT_AUS
    text = "AN" if an else "AUS"
    ereignis = "WR_AN" if an else "WR_AUS"
    cid = CID_WR_AN if an else CID_WR_AUS
    alt = read_cid(cid).strip()
    if alt == ziel_wert:
        print(f"Wechselrichter ist bereits {text}.")
        protokolliere(ereignis, LOG.get("soc"), "war schon so")   # hält den Protokoll-Zustand aktuell
        return True
    print(f"Wechselrichter → {text} (CID {cid}: {alt} → {ziel_wert})")
    if dry_run:
        print("Dry-Run – es wurde nichts geschrieben.")
        return True
    write_cid(cid, ziel_wert, alt)
    print("Schreibbefehl von der Cloud angenommen.")
    if restzeit() < 25:
        protokolliere(ereignis, LOG.get("soc"), "ohne Kontrolle (Zeitbudget)")
        return True
    ok, zurueck = zuruecklesen(CID_WR_AUS, lambda w: w.strip() == ziel_wert)
    if ok is None:
        protokolliere(ereignis, LOG.get("soc"), "Kontrolle unvollständig (Zeitbudget)")
        return True
    protokolliere(ereignis, LOG.get("soc"), f"{LOG.get('wr_grund', '')}{'bestätigt' if ok else 'unbestätigt'}")
    if ok:
        print(f"OK – Wechselrichter {text} bestätigt.")
    else:
        print(f"::warning::Wechselrichter {text} nicht bestätigt (gelesen: {zurueck or '?'}).")
    return bool(ok)


AKKU_MUSTER = ("bat", "bms", "soc", "soh", "charg", "storage", "force", "cell", "pack")


def zeige_akku() -> None:
    """Nur lesen: alle Batterie-/BMS-Felder aus inverterDetail (Suche nach Einzelmodul-Werten,
    Lade-/Entladegrenzen oder Zwangslade-Flag). Einheiten aus den zugehörigen ...Str-Feldern."""
    data = _detail()
    treffer = sorted(k for k in data if any(m in k.lower() for m in AKKU_MUSTER) and not k.endswith("Str"))
    print(f"inverterDetail: {len(data)} Felder, davon {len(treffer)} zu Akku/BMS:")
    for k in treffer:
        einheit = data.get(k + "Str") or ""
        print(f"  {k} = {data[k]!r} {einheit}".rstrip())
    rest = sorted(k for k in data if k not in treffer and not k.endswith("Str"))
    print("Übrige Feldnamen (ohne Werte): " + ", ".join(rest))


def wr_aus_naechte(now: datetime) -> int:
    """Wie viele Nächte der Wechselrichter laut Protokoll schon am Stück aus ist (0 = an).
    Gezählt ab der Nacht des ersten WR_AUS nach dem letzten bestätigten WR_AN, inkl. laufender Nacht."""
    start = None
    for e in lies_ereignisse():
        if e["ereignis"] == "WR_AUS" and start is None:
            start = date.fromisoformat(e["nacht"])
        elif e["ereignis"] == "WR_AN" and "unbestätigt" not in e["info"]:
            start = None
    return (nacht_datum(now) - start).days + 1 if start else 0


def wr_aus_laut_protokoll() -> bool:
    """True, wenn der Wechselrichter laut Protokoll zuletzt ausgeschaltet und seitdem nicht
    bestätigt wieder eingeschaltet wurde (spart das Abfragen bei jedem Lauf)."""
    for e in reversed(lies_ereignisse()):
        if e["ereignis"] == "WR_AUS":
            return True
        if e["ereignis"] == "WR_AN" and "unbestätigt" not in e["info"]:
            return False
    return False


def zeige_grenzen() -> None:
    """Liest die Kandidaten-CIDs für SOC-Grenzen (nur lesen) – zum Abgleich mit der Solis-App."""
    print("SOC-Grenzen (nur gelesen) – bitte mit den Werten in der Solis-App vergleichen:")
    for cid, text in GRENZEN_KANDIDATEN.items():
        try:
            wert = read_cid(cid)
        except Fehler as e:
            wert = f"nicht lesbar ({e})"
        print(f"  CID {cid}: {wert!s:>6}   ({text})")
    print(f"Eingestellt: ODSOC_CID = {ODSOC_CID}, Steuerung {'AKTIV' if odsoc_aktiv() else 'aus'}")


def main() -> int:
    p = argparse.ArgumentParser(description="Solis TOU / Akku-Schlaf per SolisCloud-API")
    p.add_argument("command", choices=["status", "auto", "on", "off", "ladeslot", "grenzen", "pv", "protokoll",
                                       "wr-status", "wr-aus", "wr-an", "akku"])
    p.add_argument("--dry-run", action="store_true", help="nur anzeigen, nichts schreiben")
    a = p.parse_args()

    _DETAIL.clear()
    now = datetime.now()
    print(f"--- {now:%Y-%m-%d %H:%M} · {a.command} · Nacht vom {nacht_datum(now):%d.%m.} · "
          f"Plan {plan_text(nacht_datum(now))} ---")

    if a.command == "protokoll":
        if not PROTOKOLL_AKTIV:
            print("Protokoll ist nicht eingerichtet (PROTOKOLL_DIR / PROTOKOLL_TOKEN fehlt).")
            return 0
        print(erzeuge_markdown())
        return 0

    LOG["wr_grund"] = ""
    LOG["aktiv"] = not a.dry_run and a.command != "status"
    LOG["quelle"] = "auto" if a.command == "auto" else "manuell"
    try:
        return _ablauf(a, now)
    except CloudFehler as e:
        if a.command != "auto":
            print(f"FEHLER: {e}")
            return 1
        if phase(now) == "aus" and tou_sicher_aus():
            # Tagsüber, TOU ist laut Protokoll bereits bestätigt aus → kein Grund für Alarm
            print(f"::warning::Cloud-Problem, aber TOU ist bereits bestätigt AUS: {e}")
            protokolliere("WARNUNG", None, f"{CLOUD_PREFIX} (TOU war schon aus): {e}")
            return 0
        letzte_sicherung = (phase(now) == "aus" and now.hour >= LETZTE_AUS_SICHERUNG
                            and not winterschlaf(now))
        if not letzte_sicherung and not aussetzer_kurz_zuvor(now):
            # Einzelner Aussetzer: der nächste Lauf holt es nach → nur Warnung, keine E-Mail
            print(f"::warning::Cloud-Aussetzer – der nächste Lauf versucht es erneut: {e}")
            protokolliere("WARNUNG", None, f"{CLOUD_PREFIX}: {e}")
            return 0
        grund = "letzte Aus-Sicherung" if letzte_sicherung else "zweimal in Folge"
        print(f"FEHLER ({grund}): {e}")
        protokolliere("FEHLER", None, f"{CLOUD_PREFIX} ({grund}): {e}")
        return 1
    except Fehler as e:
        print(f"FEHLER: {e}")
        protokolliere("FEHLER", None, str(e))
        return 1
    finally:
        if PROTOKOLL_AKTIV and (LOG["geaendert"] or (LOG["aktiv"] and not PROTOKOLL_MD.exists())):
            erzeuge_markdown()
            print("Protokoll aktualisiert.")


def _ablauf(a, now: datetime) -> int:
    if a.command == "ladeslot":
        ok = setze_ladeslot(now.date(), a.dry_run)
        if odsoc_aktiv() and ODSOC_SCHREIBEN:
            ok = setze_entladegrenze(now.date(), a.dry_run) and ok
            ok = setze_entladegrenze(now.date(), a.dry_run, art="fsoc") and ok
        elif odsoc_aktiv():
            print(f"Entladegrenze: {read_cid(ODSOC_CID)} %, Plan {plan(now.date())['odsoc']} % "
                  "(wird nicht geschrieben – am Gerät einstellen)")
        return 0 if ok else 1

    if a.command == "grenzen":
        zeige_grenzen()
        return 0

    if a.command == "pv":
        zeige_pv()
        return 0

    if a.command == "akku":
        zeige_akku()
        return 0

    if a.command == "wr-status":
        print(f"Weg: {WR_WEG}  (190 = an, 222 = aus)")
        if WR_WEG == "web":
            try:
                print(f"Wechselrichter (Weboberfläche): {wr_zustand()}")
            except Fehler as e:
                print(f"::warning::Web-Status nicht lesbar – {e}")
        else:
            print("Ein/Aus-Parameter (nur lesen):")
            for cid in WR_KANDIDATEN:
                try:
                    print(f"  CID {cid}: {read_cid(cid)!r}  → erlaubt")
                except Fehler as e:
                    print(f"  CID {cid}: verweigert/Fehler – {e}")
            try:
                print(f"Wechselrichter (CID {CID_WR_AN}/{CID_WR_AUS}): {wr_zustand()}")
            except Fehler:
                pass
        print(f"Protokoll: {'AUS' if wr_aus_laut_protokoll() else 'AN'}")
        print(f"Automatik nachts aus: {'AKTIV' if WR_AUS_AKTIV else 'aus'} (Monate {sorted(WR_AUS_MONATE)})")
        return 0

    if a.command in ("wr-aus", "wr-an"):
        return 0 if wr_schalten(a.command == "wr-an", a.dry_run) else 1

    if a.command in ("on", "off"):
        return 0 if schalte(a.command == "on", a.dry_run) else 1

    raw = read_cid(CID_STORAGE_MODE)
    tou_an = tou_bit(raw)
    print(f"Speichermodus: {decode(int(raw))}")

    # Morgens einmal pro Nacht den SOC festhalten (für das Protokoll)
    morgen_eintrag = (a.command == "auto" and phase(now) == "aus" and now.hour < 12
                      and not any(e["nacht"] == nacht_datum(now).isoformat() and e["ereignis"] == "MORGEN"
                                  for e in lies_ereignisse()))

    soc = None
    soc_folgefehler = False
    if a.command == "status" or morgen_eintrag or (phase(now) == "pruefen" and not tou_an):
        try:
            soc, stand = read_soc()
            print(f"SOC: {soc:.0f} %" + (f" (Stand {stand})" if stand else ""))
        except Fehler as e:
            print(f"::warning::SOC nicht lesbar: {e}")
            if phase(now) == "pruefen" and a.command == "auto":
                soc_folgefehler = aussetzer_kurz_zuvor(now)
                protokolliere("FEHLER" if soc_folgefehler else "WARNUNG", None,
                              f"{CLOUD_PREFIX}: SOC nicht lesbar" + (" (zweimal in Folge)" if soc_folgefehler else ""))
    LOG["soc"] = soc
    LOG["netz"] = None
    if winterschlaf(now) and tou_an:
        try:
            netz, alter = read_netz()
            if LOG["soc"] is None:
                try:
                    LOG["soc"] = read_soc()[0]     # gleicher inverterDetail-Aufruf, kein Extra-Request
                except Fehler:
                    pass
            print(f"Netz: {netz:+.0f} W ({'Einspeisung' if netz >= 0 else 'Bezug'}), Daten {alter:.0f} Min. alt")
            if alter <= NETZ_MAX_ALTER_MIN:
                LOG["netz"] = netz
            else:
                print(f"::warning::Netzwert ist {alter:.0f} Min. alt (Datenlogger?) – Akku schläft weiter.")
                if a.command == "auto":
                    protokolliere("WARNUNG", None, f"Netzwert {alter:.0f} Min. alt – Datenlogger?")
        except Fehler as e:
            print(f"::warning::Netzwert nicht lesbar: {e}")
            if a.command == "auto":
                # Nie Fehler/Mail: TOU bleibt an (sicherer Zustand), das Wecken verzögert sich nur.
                # Eigener Text ohne CLOUD_PREFIX → zählt nicht in die Aussetzer-Kette der übrigen Abfragen.
                protokolliere("WARNUNG", None, f"Netzwert nicht lesbar – {str(e)[:90]}")
    if morgen_eintrag:
        protokolliere("MORGEN", soc, f"TOU war {'an' if tou_an else 'aus'}")

    soll, grund = entscheide(now, tou_an, soc)
    print(f"Entscheidung: {grund}")

    if a.command == "status":
        n, h = plan(nacht_datum(now)), plan(now.date())
        print(f"Plan dieser Nacht: Prüfung ab {n['abend']}:{SLOT_MINUTE:02d}, letzte {PRUEF_ENDE}:{SLOT_MINUTE:02d} Uhr, SOC <= {n['soc']} %, "
              f"Ladeslot {n['ladezeit']} mit {LADESTROM} A")
        if h != n:
            print(f"Plan ab heute Abend: {plan_text(now.date())}, Ladeslot {h['ladezeit']}")
        if now.month in WINTERSCHLAF_MONATE:
            try:
                netz, alter = read_netz()
                print(f"Winterschlaf aktiv: Wecken ab {WECK_SCHWELLE_W} W Einspeisung; Netz jetzt "
                      f"{netz:+.0f} W, Daten {alter:.0f} Min. alt")
            except Fehler as e:
                print(f"Winterschlaf aktiv; Netzwert nicht lesbar: {e}")
        if odsoc_aktiv():
            try:
                print(f"Entladegrenze (CID {ODSOC_CID}): {read_cid(ODSOC_CID)} %, Plan ab heute Abend {h['odsoc']} %")
                print(f"Zwangslade-SOC (CID {FSOC_CID}): {read_cid(FSOC_CID)} %, Plan ab heute Abend {h['fsoc']} %")
            except Fehler as e:
                print(f"Entladegrenze nicht lesbar: {e}")
        else:
            print("Entladegrenze: wird nicht geprüft (ODSOC_STEUERN = False; manuell lesen mit 'grenzen')")
        try:
            print(f"Lade-/Entladezeiten (CID {CID_CHARGE_DISCHARGE}): {read_cid(CID_CHARGE_DISCHARGE)}")
        except Fehler as e:
            print(f"Lade-/Entladezeiten nicht lesbar: {e}")
        return 0

    rc = 0
    if soll is not None:
        if soll is False and winterschlaf(now) and a.command == "auto":
            protokolliere("WECKEN", LOG["soc"], f"Einspeisung {LOG['netz']:.0f} W")
        ok = schalte(soll, a.dry_run)
        if not ok and soll is False and winterschlaf(now):
            # Winter: Wecken nicht bestätigt → nächster Lauf (15 Min.) versucht es erneut;
            # zweimal in Folge → Fehler + E-Mail
            zuvor = any(e["ereignis"] == "TOU_AUS" and "unbestätigt" in e["info"]
                        and now - datetime.strptime(e["zeit"], "%Y-%m-%d %H:%M") <= timedelta(minutes=40)
                        and now - datetime.strptime(e["zeit"], "%Y-%m-%d %H:%M") > timedelta(minutes=1)
                        for e in lies_ereignisse())
            if zuvor:
                print("FEHLER: Akku trotz Sonne zweimal nicht geweckt – bitte in der App TOU ausschalten!")
                protokolliere("FEHLER", None, "Winterschlaf: Wecken zweimal nicht bestätigt")
                rc = 1
        elif not ok and soll is False and now.hour >= LETZTE_AUS_SICHERUNG:
            print("FEHLER: Letzte Aus-Sicherung – TOU ist noch AN. Bitte in der App ausschalten!")
            protokolliere("FEHLER", None, "letzte Aus-Sicherung: TOU noch AN")
            rc = 1
    elif soc_folgefehler:
        rc = 1   # SOC zweimal in Folge nicht lesbar → roter Lauf + E-Mail

    if WR_AUS_AKTIV and a.command == "auto" and not a.dry_run:
        rc = max(rc, wr_automatik(now, tou_an if soll is None else soll))

    # Ladeslot nur noch um 07:15 abgleichen (+ 10:15 als Reserve, falls die Cloud morgens hakt) –
    # spart viele atRead-Abfragen; der Slot ändert sich ohnehin nur ein paar Mal im Jahr.
    abgleich_jetzt = now.hour in ABGLEICH_STUNDEN and 10 <= now.minute < 30
    if LADESLOT_ABGLEICH and phase(now) == "aus" and (abgleich_jetzt or a.command != "auto"):
        try:
            if not ladeslot_abgleich(now, a.dry_run):
                rc = 1
        except Fehler as e:
            print(f"::warning::Ladeslot-Abgleich fehlgeschlagen: {e}")
        if odsoc_aktiv():
            for art in ("odsoc", "fsoc"):   # Werte im Plan so gewählt, dass die Reihenfolge egal ist
                name = SOC_GRENZEN[art][2]
                try:
                    if not entladegrenze_abgleich(now, a.dry_run, art):
                        rc = 1
                except Fehler as e:
                    print(f"::warning::{name}-Abgleich fehlgeschlagen: {e}")
                    protokolliere("WARNUNG", None, f"{name}-Abgleich: {e}")
    return rc


def wr_automatik(now: datetime, tou_nach_lauf: bool) -> int:
    """1. Wechselrichter laut Protokoll aus → einschalten, wenn
          a) TOU aus ist (z. B. Sonne), oder
          b) tagsüber: er schon WR_MAX_NAECHTE Nächte am Stück aus war (Zwangsladung zulassen)
             oder die Monate WR_AUS_MONATE vorbei sind.
          Zweimal gescheitert = Mail.
       2. Dez–Jan abends/nachts: TOU an und Wechselrichter an → ausschalten, höchstens ein Versuch
          pro Nacht (tagsüber nie – so bleibt er nach 1b bis zum Abend an).
       Rückgabe: Exit-Code (1 = Fehler + E-Mail)."""
    rc = 0
    tag = phase(now) == "aus"
    naechte = wr_aus_naechte(now)
    pflicht = tag and tou_nach_lauf and (naechte >= WR_MAX_NAECHTE or now.month not in WR_AUS_MONATE)
    try:
        if (not tou_nach_lauf or pflicht) and wr_aus_laut_protokoll():
            if not tou_nach_lauf:
                LOG["wr_grund"] = "TOU aus → "
            elif now.month not in WR_AUS_MONATE:
                LOG["wr_grund"] = "Saisonende → "
            else:
                LOG["wr_grund"] = f"{naechte} Nächte aus → "
                print(f"Wechselrichter war {naechte} Nächte am Stück aus → AN bis zum Abend (Zwangsladung möglich)")
            try:
                ok = wr_schalten(True, False)
            except Fehler as e:   # Cloud/Web nicht erreichbar → wie unbestätigt (zweimal = Mail)
                print(f"::warning::Wechselrichter AN fehlgeschlagen: {e}")
                protokolliere("WR_AN", LOG.get("soc"), f"{LOG['wr_grund']}unbestätigt ({e})")
                ok = False
            if not ok:
                zuvor = any(e["ereignis"] == "WR_AN" and "unbestätigt" in e["info"]
                            and timedelta(minutes=1) < now - datetime.strptime(e["zeit"], "%Y-%m-%d %H:%M")
                            <= timedelta(minutes=75) for e in lies_ereignisse())
                if zuvor:
                    print("FEHLER: Wechselrichter zweimal nicht eingeschaltet – bitte in der App prüfen!")
                    protokolliere("FEHLER", None, "Wechselrichter zweimal nicht eingeschaltet")
                    rc = 1
        elif (tou_nach_lauf and not tag and now.month in WR_AUS_MONATE and not wr_aus_laut_protokoll()
              and not any(e["nacht"] == nacht_datum(now).isoformat() and e["ereignis"] == "WR_AUS"
                          for e in lies_ereignisse())):
            LOG["wr_grund"] = "TOU an → "
            wr_schalten(False, False)
    except Fehler as e:
        print(f"::warning::Wechselrichter-Automatik: {e}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
