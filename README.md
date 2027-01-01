# Solis Time of Use – putting the batteries to sleep at night

Controls the "Time of Use" switch (TOU) of a Solis RAI-3K-48ES-5G via the SolisCloud API. It runs all year round on GitHub Actions, with no hardware of your own. Runs are started hourly and on time by [cron-job.org](https://cron-job.org).

> Private hobby project, no warranty. It writes settings to your inverter. Use at your own risk (see `LICENSE`).

> **Tested with:** Solis RAI-3K-48ES-5G with 3× Pylontech US5000 + 1× US3000C. Other models or firmware versions may map the registers differently – be sure to go through step 6 of the setup before the first live run.

> The script's log output and the protocol (`PROTOKOLL.md`) are in German.

## How it works

Charge slot 1 in the inverter is set to **0.1 A**. While TOU is on, the inverter charges with this minimal current during the slot, and the Pylontech BMS go to sleep. From the **evening start** onwards, the script checks the SOC every hour and switches TOU on as soon as it drops below the month's threshold. At 07:15 in the morning it switches TOU off again.

**Monthly plan** (`MONATSPLAN` in the script): The evening start is sunset −1 h, using the latest value of the month, rounded up to the full hour, plus 15 minutes to match the run schedule. So the batteries never go to sleep while the sun could still charge them – **the sun has priority**. Calculated for northern Germany (approx. 52° N); adjust for other locations.

| Month | Evening | SOC ≤ | OSOC | FSOC | INV Switch? |
|---|---|---|---|---|---|
| Jan | 16:15\* | 40 % | 40 % | 20 % | Yes |
| Feb | 17:15\* | 30 % | 30 % | 11 % | No |
| Mar | 18:15 (DST 19:15) | 15 % | 15 % | 11 % | No |
| Apr | 20:15 | 15 % | 15 % | 11 % | No |
| May–Aug | 21:15 | 15 % | 15 % | 11 % | No |
| Sep | 20:15 | 15 % | 15 % | 11 % | No |
| Oct | 19:15 (std. 17:15) | 15 % | 15 % | 11 % | No |
| Nov | 17:15 | 30 % | 30 % | 11 % | No |
| Dec | 16:15 | 40 % | 40 % | 20 % | Yes |

- **Evening** = evening start = start of charge slot 1 (DST = while daylight saving time applies, std. = from standard time on). \* January and February deliberately one hour earlier than the rule: with the modules facing south, the sun is already off them at around 15:00 in winter, and during winter sleep the charge slot is fixed (00:00–23:59), so this costs no write operations.
- **SOC ≤** = TOU on as soon as the SOC drops to this value (only used inside the script, costs no write operations).
- **OSOC** = overdischarge SOC (discharge limit), deliberately equal to the threshold. **FSOC** = force-charge SOC, always below OSOC. The script writes both to the inverter, see *Overdischarge and force-charge SOC*.
- **INV Switch?** = inverter off at night (with TOU on) and back on (with TOU off, or after 7 nights at the latest), see *Inverter off at night*.

Charge slot 1 runs from the evening start until **07:15** at **0.1 A** – start and end are exactly on the cron-job.org run times (minute 15, `SLOT_MINUTE`). TOU off from 07:15, off safeguards until 10:00. **Exception November–February:** winter sleep, see below.

- During the check phase TOU is **only switched on, never off**.
- **Charge slot follow-up:** Every morning the script checks whether charge slot 1 matches the coming night and rewrites it if needed – only when the evening start changes and at the DST switch, i.e. about 8× a year. The SOC threshold is never written; it only exists in the script. Discharge times and slots 2 and 3 remain unchanged.
- **DST switch:** detected by the script. The inverter has to switch too (Solis app: *Daylight Saving* automatic), because the slot times are in the inverter's clock.
- A night belongs to the day it starts. The night from 31 Jan to 1 Feb therefore still counts as a January night.

## Structure: public control, private protocol

| Repository | Visibility | Content |
|---|---|---|
| this repo (e.g. `solis-tou`) | **public** | Script + workflow. Public repos don't use Actions minutes. |
| `solis-protokoll` | **private** | `protokoll/ereignisse.csv` and `PROTOKOLL.md`. The workflow writes there. |

Credentials are never in the code, only in this repo's **secrets**. Secrets cannot be viewed even in public repos and are automatically masked as `***` in logs.

## Files

| File | Purpose |
|---|---|
| `solis_tou.py` | The script (status / auto / on / off / ladeslot / grenzen / pv / akku / wr-status / wr-aus / wr-an / protokoll) |
| `requirements.txt` | Python dependency (`requests`) |
| `.github/workflows/solis-tou.yml` | external start (cron-job.org), manual start, saving the protocol |
| `ZEITPLAN.md` | Table of all runs and switching times |

## Setup

0. **Request the SolisCloud API:** Request API access in SolisCloud (KeyID + KeySecret) and explicitly ask for **device control** permission as well. Without it the script can only read; every write command is rejected.
1. Create the **private repo** `solis-protokoll` (may be empty or contain existing protocol files).
2. Create a **fine-grained token**: access to `solis-protokoll` only, permission *Contents: Read and write*.
3. Create **this repo** as public and upload the folder contents (including `.github/workflows/`).
4. **Secrets** under *Settings → Secrets and variables → Actions → New repository secret*:

   | Secret | Content |
   |---|---|
   | `SOLIS_KEY_ID` | API KeyID from SolisCloud |
   | `SOLIS_KEY_SECRET` | API KeySecret from SolisCloud |
   | `SOLIS_INVERTER_SN` | serial number of the inverter |
   | `PROTOKOLL_TOKEN` | the fine-grained token from step 2 |

   If the protocol repo has a different name, create the variable `PROTOKOLL_REPO` under *Variables* (e.g. `myname/other-name`).
5. **Start manually** under *Actions → Solis Time of Use → Run workflow*:
   - `status` shows the plan, storage mode, SOC, charge slots, limits and the current decision.
   - `auto` performs the normal run. With dry run you only see what would be switched.
   - `on` / `off` switch TOU immediately.
   - `ladeslot` immediately sets charge slot 1 (and, if enabled, OSOC and FSOC) to tonight's plan.
   - `grenzen` reads the SOC limits in the inverter (read only).
   - `akku` shows all battery/BMS fields from `inverterDetail` (read only).
   - `wr-status` / `wr-aus` / `wr-an` show / switch the inverter off / on (see *Inverter off at night*).
   - `protokoll` regenerates `PROTOKOLL.md` in the private repo and shows the table in the log.
6. **First test and setting the charge slot:**
   - Run `status` and check: the storage mode (CID 636) should show **1** (TOU off) or **3** (TOU on). If it shows something else, your device is mapped differently – then **don't** go live, check the bits first.
   - Run `auto` with dry run and look at the decision in the log.
   - Run `ladeslot` once **without** dry run. This makes sure charge slot 1 is set to **0.1 A** and the right time. Important if a higher charge current was set there before: otherwise the inverter charges from the grid at night with that current as soon as TOU goes on.
   - Then check in the Solis app that slot 1 really shows 0.1 A (the API reads 0.1 A as `0`).

7. **Set up cron-job.org** (next section). Without this step nothing runs automatically.

**Time zone:** The script works in German local time (`TZ: Europe/Berlin` in the workflow), and so does the cron-job.org job. If you live elsewhere, adjust both.

## Hourly start with cron-job.org

GitHub's own schedule (`schedule`) only starts "on a best-effort basis": often 30–60 minutes late, sometimes not at all. That's why there is no GitHub schedule here. Instead, the free service [cron-job.org](https://cron-job.org) starts the workflow to the minute via the GitHub API.

**1. Create a token for starting runs** (GitHub → Settings → Developer settings → Fine-grained tokens):
- *Repository access:* this repo only
- *Permissions:* **Actions: Read and write** (nothing else)
- Note the expiry date and renew in time.

**2. Create the job at cron-job.org:**

| Field | Value |
|---|---|
| URL | `https://api.github.com/repos/<your-name>/<this-repo>/actions/workflows/solis-tou.yml/dispatches` |
| Schedule | `15 * * * *` – hourly at minute **15**, around the clock, every day |
| Time zone | **Europe/Berlin** (then there are no DST problems) |
| Method (advanced) | **POST** |
| Headers | `Authorization: Bearer <token>` · `Accept: application/vnd.github+json` · `X-GitHub-Api-Version: 2022-11-28` · `Content-Type: application/json` |
| Body | `{"ref":"main","inputs":{"command":"extern"}}` |
| Notification | by e-mail on failure |

For the winter sleep a **second job** is added (see *Winter sleep*).

The call succeeded if GitHub answers with **204**. In the list of runs it is then called *"Extern (cron-job.org)"*; manual runs are called *"Manuell: …"*. Around the clock so that there's no gap during winter days; runs outside the check times only read and do nothing. If an evening start is changed in `MONATSPLAN`, nothing needs to be adjusted on the job.

**No backup:** If cron-job.org fails, nothing runs. So turn on the failure notification there. If necessary start manually (*Run workflow* → `auto` without dry run). If TOU accidentally stays on in the morning, nothing happens during the day (see *Safety*).

**What can someone do with this token?** Only start, cancel and delete runs of this repo and read their logs – no code changes, no reading of secrets. They could also start `on`/`off`/`ladeslot`/`grenzen`/`wr-aus`/`wr-an`, i.e. only the safe actions hard-coded in the script (worst case the batteries don't sleep for a night). If in doubt: delete the token in GitHub, create a new one, replace it at cron-job.org.

**Actions minutes:** Free for public repos. In a private repo approx. 24 runs/day (in winter + 24 from job 2) ≈ 750–1,500 min/month (2,000 are free).

## What is publicly visible

- **List of runs** (time, duration, green/red): visible to everyone, cannot be turned off.
- **External runs (cron-job.org) run in silent mode:** The log only shows `Lauf OK`, a warning or an error – no SOC values, no storage mode, no charge slots. On a warning or error, the workflow puts the full log into the private repo: `protokoll/letzter-problemlauf.txt`.
- **Manual runs** (`status`, `on`, …) show the full output. Delete them afterwards if needed: open the run → "…" → *Delete workflow run*.
- **Credentials** never appear; they are always masked as `***`.
- **Recommendation:** set *Settings → Actions → General → Artifact and log retention* to **1 day**.
- **Cleanup:** Once a day, the 07:15 run deletes all runs older than 30 days (`AUFBEWAHRUNG_TAGE` in the workflow, at most 100 per day). For this the workflow has the permission `actions: write` – only for this repo's runs.

## Winter sleep (November–February)

In winter the batteries are often empty at the discharge limit in the morning – they can't deliver anything then, and awake they only cost standby (approx. 30 W). Therefore:

- **Charge slot 1 runs all day** (`00:00-23:59`, 0.1 A). It is only written on 1 November and back on 1 March.
- **If the batteries slept during the night, TOU stays on in the morning.** Every daytime run reads the smart meter (`psum`, positive = feed-in):
  - **Feed-in ≥ 50 W** (`WECK_SCHWELLE_W`) → sun, surplus → **TOU off, batteries are woken up** and charge.
  - No or less feed-in (snow, fog, constant rain, stove/dryer running) → batteries **keep sleeping** – they couldn't charge anyway.
- Awake batteries absorb the surplus themselves, so feed-in drops towards 0 – that's why they are **not** put back to sleep during the day. In the evening the normal SOC check applies again.
- Snow days: the batteries sleep until the next sun, even over several days (protocol: ↻).
- **Safety:** Grid values older than 20 minutes (`NETZ_MAX_ALTER_MIN`) count as unknown → batteries keep sleeping. If the grid value can't be read, there is only a warning in the protocol, no e-mail (TOU stays on, waking up is only delayed). Wake-up not confirmed twice in a row → error + e-mail. The off safeguard "still ON at 10:00" does not apply in these months.
- **Second cron-job.org job** for fast wake-up (otherwise up to 1 h delay): same settings as the main job (just clone it), schedule

  ```
  0,30,45 8-15 * 1,2,11,12 *
  ```
  (minutes 0, 30, 45, hours 8–15, Jan/Feb/Nov/Dec – minute :15 is done by the main job, so two jobs never run at the same time). Reaction time then ≤ approx. 20 min (15 min interval + up to 5 min logger data delay).

## Inverter off at night (December–January, active since 10 Dec 2026)

The storage inverter (RAI) only connects the batteries to the grid in parallel – the PV modules are on their own micro-inverters. In December and January it can therefore be **switched off** together with the TOU sleep: no grid connection, the batteries are neither charged nor discharged. Inverter and data logger stay powered, the measurements (grid, SOC) keep running. This saves about 15 W.

- **Off:** In the evening or at night, as soon as TOU is on (December, January) – even if TOU was already on before. At most one attempt per night, never during the day.
- **On:** **Always together with TOU off** – i.e. when the sun wakes the batteries (feed-in ≥ 50 W). Every run also checks: TOU off, but inverter still off according to the protocol → switch on. If that fails twice in a row: error + e-mail.
- **No weather forecast needed:** If the sun does come out, it's switched back on at wake-up. On sunny days this only costs one (gentle) relay switch.
- **Two ways** (`WR_WEG` in the script), both switch the same value (register 43007: 190 = on, 222 = off):
  - `"api"` – official cloud API (CID **52**/**54**). Robust, but needs a separate control permission from Solis; without it you get error B0610 "Access denied".
  - `"web"` – the SolisCloud **web interface**, like a browser. Switches even **without** this permission, but is an unofficial, undocumented way and needs the account password. The script **only logs in during runs that actually switch** (Dec/Jan about twice a day), reads the value back and logs out immediately. Everything else (TOU, charge slot, limits) stays on the official API.
- **Only for `WR_WEG = "web"`**, additional secrets:

  | Secret | Content |
  |---|---|
  | `SOLIS_WEB_USER` | SolisCloud login (e-mail) |
  | `SOLIS_WEB_PASS` | SolisCloud password |
  | `WEB_SIGN_SECRET` | key of the internal web signature (`WEB 2424:…`) – not a personal secret, but doesn't belong in the code |
  | `SOLIS_WEB_DEVICE_ID` | *optional* – internal device ID of the web interface (neither serial number nor plant ID). Without it, the script looks it up after login via `SOLIS_INVERTER_SN`. Can be found in the address bar under inverter → remote control (`…remoteControl?id=…`). |

- **Automation** (`WR_AUS_AKTIV = True`, on since 10 Dec 2026) – tested manually beforehand:
  1. `wr-status` – shows the way and the current state (with `api` also whether CID 52/54 are "allowed").
  2. `wr-aus` – check in the app that the inverter disconnects from the grid; `wr-status` shows "aus" (off).
  3. `wr-an` – switch back on, `wr-status` shows "an" (on).
  4. Check the relay in the inverter once with your own eyes, then `WR_AUS_AKTIV = True`.
- **Off for at most 7 nights in a row** (`WR_MAX_NAECHTE`): After that the morning run switches it on, and it stays on until the evening. This lets force charging (force-charge SOC, Dec/Jan 20 %, triggered by the BMS per module) kick in – the overall SOC doesn't show an almost empty single module (e.g. a US3000C next to US5000s). After the end of January it is also switched back on during the day.
- **`akku`** (read only): shows all battery/BMS fields from `inverterDetail`. The RAI sees the stack as **one** battery – there are no per-module values; the BMS only reports total charge/discharge current limits and alarm flags.
- **Errors:** If switching off fails (cloud/web not reachable), the next run tries again – warning only. If switching on fails twice in a row, an error e-mail is sent.

## Overdischarge and force-charge SOC

In winter the sun rarely charges the batteries fully. So that they don't hang at the bottom for weeks, the script sets the **overdischarge SOC** (OSOC, discharge limit, in the app under *Battery settings*) to **30 % in November and February**, **40 % in December and January**, and back to **15 %** on 1 March (`ODSOC_NORMAL`). The inverter then doesn't discharge the batteries below this limit, and the script puts them to sleep at SOC ≤ limit.

The **force-charge SOC** (FSOC, **CID 160**) is synchronised the same way: **20 % in December and January**, otherwise **11 %** (`FSOC_NORMAL`, per month `fsoc` in `MONATSPLAN`). Reason: in these months the inverter is often off for days, and a smaller module (US3000C next to 3× US5000) runs empty faster than the overall SOC shows – 20 % leaves enough buffer before the module shuts down. The FSOC must always be below the OSOC. Protocol note e.g. "Zwangsladung: 11 → 20 %, bestätigt".

- **Writable remotely since the firmware update** of inverter and data logger (26 Nov 2026). Before that, app, web and API reported "data logger offline" for the overdischarge SOC. With `ODSOC_SCHREIBEN = False` the script would only check and send a daily reminder e-mail on deviation.
- **Checked together with the charge slot:** at **07:15** and **10:15** (backup), never otherwise. If the value deviates, the script writes the planned value – even after a manual change in the app (protocol note e.g. "Entladegrenze: 35 → 30 %, bestätigt" or "Zwangsladung: 11 → 20 %, bestätigt"). **So make permanent changes in `MONATSPLAN`.**
- **Write operations:** OSOC 4 a year (1 November, 1 December, 1 February, 1 March), FSOC 2 (1 December, 1 February), plus corrections.
- **Verification:** After writing, the value is read back twice (after 15 and 30 s). Every morning run compares the value with the plan (read only).
- **Lock:** If a write attempt remains unconfirmed (cloud accepts, inverter doesn't apply – e.g. data logger offline), there is an **error + e-mail** and **at most one attempt per day**; the next one follows the next morning. The same applies to the charge slot. The manual command `ladeslot` bypasses the lock.
- **CID:** On the RAI-3K-48ES-5G **158** = OSOC (`ODSOC_CID`), **160** = FSOC (`FSOC_CID`), 157 = reserve/backup SOC (not changed). **On other devices** check first:
  1. *Run workflow* → start `grenzen`. It only reads three candidates (CID 157, 158, 160).
  2. Compare the values with the Solis app: which CID shows the overdischarge SOC? (To be safe, briefly change the value in the app as a test and run `grenzen` again.)
  3. Enter `ODSOC_CID` (and `FSOC_CID`) in the script, check `ODSOC_NORMAL` (normal value, here 15 %) and set `ODSOC_STEUERN = True`.
- **Threshold and OSOC deliberately equal:** The batteries discharge down to the limit and fall asleep exactly there. In the morning after switching off they stay in economical standby instead of discharging further.
- The script never writes values outside 5–50 %.

## Settings (at the top of `solis_tou.py`)

```python
MONATSPLAN = {
    1:  {"abend": 16, "soc": 40, "odsoc": 40, "fsoc": 20},   # Dec/Jan 40/40/20, Nov/Feb 30/30
    # …
    3:  {"abend": 18, "abend_sz": 19, "soc": 15},   # abend_sz = while DST applies
    # …
    12: {"abend": 16, "soc": 40, "odsoc": 40, "fsoc": 20},
}
LADESTROM = "0.1"         # charge current of slot 1 in A
ODSOC_STEUERN = True      # check/control OSOC + FSOC (07:15 + 10:15)
ODSOC_SCHREIBEN = True    # write via API (possible since firmware update 26 Nov 2026)
ODSOC_CID = 158           # CID of the overdischarge SOC (RAI-3K-48ES-5G)
ODSOC_NORMAL = 15         # OSOC if the month has none of its own
FSOC_CID = 160            # CID of the force-charge SOC
FSOC_NORMAL = 11          # FSOC if the month has none of its own
WR_AUS_AKTIV = True       # inverter off at night in Dec/Jan
WR_MAX_NAECHTE = 7        # after this at the latest: ON in the morning until the evening
PRUEF_ENDE = 6            # last check 06:00–06:59
AUS_BEGINN = 7            # TOU off from here
LETZTE_AUS_SICHERUNG = 10
LADESLOT_ABGLEICH = True  # False = never change the charge slot automatically
```

You can change `soc` at any time; it costs no write operations. If you set an `abend` earlier than 16:00, extend the cron-job.org job so that the runs cover the new time.

## Protocol

Open `PROTOKOLL.md` in the **private** repo `solis-protokoll` on GitHub. The file is displayed there as a table, also in the GitHub mobile app.

The tables are deliberately narrow so that they fit on a phone in portrait mode. The columns are explained in a legend at the very bottom of `PROTOKOLL.md`. Notes (errors, manual switching, charge slot changes) are listed below the table; identical notes of a night are grouped with all their times, and the affected night is marked with ⚠. At most 15 nights with notes are listed (`HINWEISE_MAX`); older ones are in the CSV.

Below follows a **monthly overview** with one line per month (newest on top, up to 60 months). It shows nights with sleep, nights without sleep, avg. SOC at switch-on, avg. sleep time and errors. You set the number of days and months at the top of the script with `PROTOKOLL_TAGE` and `MONATS_UEBERSICHT`.

How it works:
- The workflow fetches `solis-protokoll` with the `PROTOKOLL_TOKEN` into the subfolder `protokoll-repo` and passes it to the script as `PROTOKOLL_DIR`.
- The script writes every switching operation plus the SOC once in the morning to `protokoll/ereignisse.csv` and generates `PROTOKOLL.md` from it.
- The workflow commits both files to the private repo, but only if something changed (usually 1–2 small commits a day).
- Dry runs and `status` are not logged.
- **If the token is missing or invalid, the control still runs**, just without a protocol. A yellow warning then appears in the run.

**Important for GitHub Desktop:** The workflow itself writes to the repo `solis-protokoll`. If you have cloned it locally, always **"Fetch origin" / "Pull origin"** first before making your own changes.

## Safety

- When switching TOU, the script only changes bit 1 in the storage mode register (CID 636 ≙ Modbus 43110). All other bits remain unchanged.
- For the charge slot it only changes charge current and charge time of slot 1 (CID 103), for the limits only OSOC (CID 158) and FSOC (CID 160).
- **At most one write command per register per run.** The value is then read back. If the new value is not confirmed, there is a yellow warning and the next run checks again.
- The API reads the 0.1 A charge current as `0`, but internally the inverter works with 0.1 A. In the morning check a read current of up to 0.1 A therefore counts as matching; a clearly higher value (e.g. 50 A) is detected and corrected to 0.1 A.
- **Patience with cloud outages:** Every API call is tried up to three times, with 10 and 30 s pauses in between. In our experience the SolisCloud has short outages, especially around midnight Beijing time (17:00 or 18:00 in Germany) – that's why the runs start at minute 15.
- **Errors with e-mail** occur in these cases:
  - The API rejects a write command.
  - The cloud is not reachable **twice in a row**, or the SOC can't be read twice in a row (an unreadable grid value only gives a warning).
  - The inverter can't be switched on twice in a row, or a limit or the charge slot is not applied.
  - The last off safeguard in the morning finds TOU still ON (or can't check it because of the cloud, although TOU is not confirmed off).
- **One e-mail per outage:** If a cloud outage lasts longer, an e-mail is only sent on the second failure in a row; further failures of the same outage are only warnings. After a successful run, the next outage can report again.
- **No alarm for single cloud failures:** A single failed run only gives a yellow warning and a note in the protocol – the next run catches up. Without a protocol repo every failure is reported (there is no memory then).
- If switching off in the morning fails completely, nothing happens during the day: outside the charge slot the inverter works normally in self-use despite TOU.
- Emergency: choose `off` without dry run under *Actions → Run workflow*. Or switch TOU off in the Solis app.
- **Forks and pull requests** from other people get no access to your secrets, and the workflow doesn't react to pull requests.

## Actions minutes

In **public** repos the minutes on standard runners are free. In a private repo: approx. 19 runs a day, each counting as a full minute → approx. 590 min/month, up to approx. 1,100 min if the Solis cloud is disrupted (2,000 are free).

The script aborts after 150 s at the latest (normal runs take 10–60 s, longer only during cloud outages); GitHub's emergency brake kicks in after 4 min.

You'll find the exact schedule of all runs in `ZEITPLAN.md`.
