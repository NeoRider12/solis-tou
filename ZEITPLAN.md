# Schedule of the runs (German local time)

Runs are started by cron-job.org: **hourly at minute 15, around the clock**, the same all year and directly in German local time. **November–February** additionally at minutes 0, 30 and 45 from 08:00 to 15:59 (winter sleep, second job). Runs outside the check and switch-off times only read. GitHub then usually needs only a few seconds to start.

What a run does depends on the month's **evening start** (see `MONATSPLAN` in the script or the README):

| Start time | What happens |
|---|---|
| 11:15 until before the evening start | Day – TOU stays off (read only) |
| from the evening start (e.g. Dec 16:15, June 21:15) | Check → **ON** if needed |
| hourly until 05:15 | Check → ON if needed |
| 06:15 | last check → ON if needed |
| 07:15 | **OFF** + sync of charge slot, OSOC, FSOC (10:15 backup) |
| 08:15, 09:15 | Off safeguard |
| 10:15 | last off safeguard, **error e-mail if TOU is still ON** |

**November–February (winter sleep):** From 07:15 TOU is **not** switched off automatically. If the batteries slept, every run (07:15, then every 15 min 08:00–15:45) checks the feed-in at the smart meter: ≥ 50 W → **OFF** (batteries woken up), otherwise they keep sleeping. No error e-mail "still ON at 10:15".

**December–January (inverter off at night):** In the evening or at night the inverter goes **off** with TOU on (even if TOU was already on), and back **on** with TOU off (wake-up). If it has been off for 7 nights in a row, the 07:15 run switches it **on** until the evening (force charging possible). On 1 Feb it is also switched on in the morning.

## When the charge slot is rewritten

Always at 07:15 in the morning for the coming night, but only when the evening start changes:

| Date | Charge slot 1 |
|---|---|
| 1 Mar | 18:15–07:15 (end of winter sleep) |
| Start of DST (last Sunday in March) | 19:15–07:15 |
| 1 Apr | 20:15–07:15 |
| 1 May | 21:15–07:15 |
| 1 Sep | 20:15–07:15 |
| 1 Oct | 19:15–07:15 |
| End of DST (last Sunday in October) | 17:15–07:15 |
| 1 Nov | **00:00–23:59** (winter sleep, unchanged until the end of February) |

It is only checked at **07:15** (time and charge current 0.1 A), with **10:15** as a backup in case the cloud is having problems in the morning. Other runs no longer read the charge slot.

## Legend

- **Check → ON if needed:** If TOU is already on, nothing happens. If TOU is off, the SOC is read and TOU is switched on at SOC ≤ the month's threshold. TOU is never switched off during the check phase.
- **OFF / off safeguard:** If TOU is on, it is switched off. If it is already off, it is only read.

## Sequence of a single switching operation (from start time)

| Time (approx.) | Step |
|---|---|
| +0:20 | Script starts and reads the storage mode |
| +0:25 | **one** write command (only the TOU bit) |
| +0:40 | 1st verification by reading back; if confirmed → done |
| +1:10 | 2nd verification; if confirmed → done, otherwise yellow warning |
| next full hour | next run reads again and writes again if needed |
