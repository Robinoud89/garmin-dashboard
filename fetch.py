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
BACKFILL = int(os.environ.get("BACKFILL_DAYS", "9000"))
RECENT = 14

raw = json.loads(decrypt(json.loads(RAW.read_text()), PW)) if RAW.exists() else {"activities": {}, "ranges": {}}
raw.setdefault("ranges", {})
T0 = time.time(); BUDGET = 25 * 60
end = date.today()
target = end - timedelta(days=BACKFILL)

starts = [k.split("|")[0] for st in raw["ranges"].values() for k in st]
covered = date.fromisoformat(raw.get("covered_from") or (min(starts) if starts else end.isoformat()))
fresh = not starts
deep = covered > target and not raw.get("history_done")
start = end - timedelta(days=RECENT)

token = None
for _t in range(5):
    try:
        with PersonalApiAuthenticator() as a:
            token = a.obtain_token(KEY)
        break
    except Exception as ex:
        print("token poging", _t + 1, "mislukt:", str(ex)[:120]); time.sleep(10 * (_t + 1))
if token is None: sys.exit("Geen token kunnen krijgen")
client = GarminPersonalApiClient(token.access_token)

errors = []
def call(name, fn, s, e):
    for _t in range(3):
        try:
            return fn(s.isoformat(), e.isoformat())
        except Exception as ex:
            if _t == 2: errors.append(f"{name} {s}..{e}: {str(ex)[:100]}")
            else: time.sleep(3 * (_t + 1))
    return None

def has_items(x):
    if isinstance(x, list): return any(has_items(i) or isinstance(i, (int, float, str)) for i in x) if x else False
    if isinstance(x, dict): return any(has_items(v) for v in x.values())
    return False

EPS = {"summaries": client.get_daily_summaries, "stress": client.get_daily_stress,
       "sleep": client.get_daily_sleep_summaries, "hrv": client.get_daily_hrv_summaries,
       "bodybattery": client.get_daily_body_battery}
N = 28
def fetch_window(s, e):
    got = False
    for name, fn in EPS.items():
        r = call(name, fn, s, e)
        if r is not None:
            raw["ranges"].setdefault(name, {})[f"{s}|{e}"] = r
            got = got or has_items(r)
        time.sleep(0.25)
    return got

# 1) recente dagen altijd verversen
s = start
while s <= end:
    w = min(s + timedelta(days=N - 1), end); fetch_window(s, w); s = w + timedelta(days=1)

# 2) geschiedenis terug in de tijd, tot 13 lege vensters achter elkaar of de tijdsbudget op is
empty = 0
if deep:
    cur = min(covered, start)
    while cur > target and empty < 13 and time.time() - T0 < BUDGET:
        s = max(cur - timedelta(days=N), target); w = cur - timedelta(days=1)
        if fetch_window(s, w): empty = 0
        else: empty += 1
        cur = s; covered = cur
    raw["covered_from"] = covered.isoformat()
    if empty >= 13 or covered <= target: raw["history_done"] = True
    print(f"geschiedenis tot {covered} · klaar: {bool(raw.get('history_done'))}")

# 3) activiteiten: alles ophalen (deep) of tot bekende (normaal)
acts = raw["activities"]
offset = 0
while time.time() - T0 < BUDGET + 240:
    batch = None
    for _t in range(3):
        try:
            batch = client.search_activities(start=offset, limit=50); break
        except Exception as ex:
            if _t == 2: errors.append(f"activities offset {offset}: {str(ex)[:100]}")
            else: time.sleep(3 * (_t + 1))
    if batch is None: break
    items = batch if isinstance(batch, list) else (batch.get("activities") or batch.get("items") or batch.get("content") or [])
    if not items: break
    new = 0
    for it in items:
        k = str(it.get("activityId") or it.get("summaryId") or json.dumps(it, sort_keys=True)[:80])
        if k not in acts: acts[k] = it; new += 1
    if new == 0 and not deep: break
    offset += 50; time.sleep(0.3)
if acts:
    oldest = min(str(v.get("startTimeLocal") or "9") for v in acts.values())
    print("oudste activiteit:", oldest[:10])

RAW.write_text(json.dumps(encrypt(json.dumps(raw).encode(), PW)))
print(f"activiteiten: {len(acts)} · fouten: {len(errors)}")
for e in errors[:20]: print("  ", e[:160])
