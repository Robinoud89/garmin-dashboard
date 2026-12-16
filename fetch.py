#!/usr/bin/env python3
"""Haalt data op via de Garmin Personal API en voegt die toe aan data/raw.enc (versleuteld)."""
import os, json, sys, time
from datetime import date, timedelta
from pathlib import Path
from garmin_personal_api import GarminPersonalApiClient, PersonalApiAuthenticator
from crypto_util import encrypt, decrypt

RAW = Path("data/raw.enc")
RAW.parent.mkdir(exist_ok=True)
PW = os.environ["DASH_PASSWORD"]
KEY = os.environ["GARMIN_API_KEY"]
BACKFILL = int(os.environ.get("BACKFILL_DAYS", "365"))
RECENT = 14

raw = json.loads(decrypt(json.loads(RAW.read_text()), PW)) if RAW.exists() else {"activities": {}, "ranges": {}}
first_run = not raw["ranges"] and not raw["activities"]
days = BACKFILL if first_run else RECENT
end = date.today(); start = end - timedelta(days=days)

with PersonalApiAuthenticator() as a:
    token = a.obtain_token(KEY)
client = GarminPersonalApiClient(token.access_token)

def windows(s, e, n):
    while s <= e:
        w = min(s + timedelta(days=n - 1), e)
        yield s, w
        s = w + timedelta(days=1)

errors = []
def call(name, fn, s, e):
    try:
        return fn(s.isoformat(), e.isoformat())
    except Exception as ex:
        errors.append(f"{name} {s}..{e}: {ex}")
        return None

# Dagwaarden per endpoint, in vensters (stress/stappen max 28 dagen, rest max 31)
EPS = {"summaries": (client.get_daily_summaries, 28), "stress": (client.get_daily_stress, 28),
       "sleep": (client.get_daily_sleep_summaries, 28), "hrv": (client.get_daily_hrv_summaries, 28),
       "bodybattery": (client.get_daily_body_battery, 28)}
raw.setdefault("ranges", {})
for name, (fn, n) in EPS.items():
    store = raw["ranges"].setdefault(name, {})
    for s, e in windows(start, end, n):
        r = call(name, fn, s, e)
        if r is not None:
            store[f"{s}|{e}"] = r
        time.sleep(0.3)

# Activiteiten: pagineren tot we bekende tegenkomen (of bij eerste run tot de startdatum)
acts = raw["activities"]
offset = 0
while True:
    try:
        batch = client.search_activities(start=offset, limit=50, start_date=start.isoformat() if first_run else None)
    except Exception as ex:
        errors.append(f"activities offset {offset}: {ex}"); break
    items = batch if isinstance(batch, list) else (batch.get("activities") or batch.get("items") or batch.get("content") or [])
    if not items: break
    new = 0
    for it in items:
        k = str(it.get("activityId") or it.get("summaryId") or json.dumps(it, sort_keys=True)[:80])
        if k not in acts: acts[k] = it; new += 1
    if new == 0 and not first_run: break
    offset += 50; time.sleep(0.3)

RAW.write_text(json.dumps(encrypt(json.dumps(raw).encode(), PW)))
print(f"activiteiten: {len(acts)} · fouten: {len(errors)}")
for e in errors[:20]: print("  ", e)
if errors and len(errors) > 30: sys.exit("Te veel fouten")
