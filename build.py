#!/usr/bin/env python3
"""Leest data/raw.enc, normaliseert, bouwt een met wachtwoord versleutelde site/index.html."""
import os, json, base64
from pathlib import Path
from datetime import datetime, timezone
from crypto_util import decrypt, encrypt

PW = os.environ["DASH_PASSWORD"]
REPO = os.environ.get("GITHUB_REPOSITORY", "")
raw = json.loads(decrypt(json.loads(Path("data/raw.enc").read_text()), PW))

# --- schema-diagnose (alleen sleutelnamen en typen, geen waarden)
def _shape(x, d=0):
    if isinstance(x, dict):
        return {k: _shape(v, d+1) for k, v in list(x.items())[:40]} if d < 3 else "dict"
    if isinstance(x, list):
        return [_shape(x[0], d+1)] if x and d < 3 else "list"
    return type(x).__name__
print("SCHEMA activities", json.dumps(_shape(next(iter(raw["activities"].values()))) if raw["activities"] else None))
for _n, _rs in raw["ranges"].items():
    print("SCHEMA", _n, len(_rs), json.dumps(_shape(next(iter(_rs.values()), None))))

def pick(d, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return None

def iter_items(x):
    if isinstance(x, list):
        for i in x: yield from iter_items(i) if isinstance(i, list) else [i]
    elif isinstance(x, dict):
        for k in ("dailies","summaries","sleeps","hrv","hrvSummaries","bodyBattery","bodyBatteries","stress","stressDetails","values","items","content","data","results"):
            if isinstance(x.get(k), list):
                yield from x[k]; return
        yield x

# --- activiteiten
acts = []
for a in raw["activities"].values():
    t = a.get("activityType")
    typ = (t.get("typeKey") if isinstance(t, dict) else t) or a.get("activityTypeKey") or "other"
    start = pick(a, "startTimeLocal", "startTimeGMT", "startTime")
    if start is None and pick(a, "startTimeInSeconds"):
        start = datetime.fromtimestamp(a["startTimeInSeconds"] + (a.get("startTimeOffsetInSeconds") or 0), timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    dur = pick(a, "duration", "durationInSeconds", "elapsedDuration")
    acts.append({
        "type": str(typ).lower(),
        "startTimeLocal": str(start or ""),
        "distance": pick(a, "distance", "distanceInMeters"),
        "duration": dur,
        "movingDuration": pick(a, "movingDuration") or dur,
        "elevationGain": pick(a, "elevationGain", "totalElevationGainInMeters"),
        "averageHR": pick(a, "averageHR", "averageHeartRateInBeatsPerMinute"),
        "averageSpeed": pick(a, "averageSpeed", "averageSpeedInMetersPerSecond"),
    })
acts.sort(key=lambda x: x["startTimeLocal"])

# --- dagwaarden
daily = {}
def day(item):
    d = pick(item, "calendarDate", "date", "day")
    if d is None and pick(item, "startTimeInSeconds"):
        d = datetime.fromtimestamp(item["startTimeInSeconds"], timezone.utc).strftime("%Y-%m-%d")
    return str(d)[:10] if d else None
def put(item, field, *keys):
    d = day(item); v = pick(item, *keys)
    if d and isinstance(v, (int, float)) and v >= 0:
        daily.setdefault(d, {})[field] = v
for name, ranges in raw["ranges"].items():
    for r in ranges.values():
        for it in iter_items(r):
            if not isinstance(it, dict): continue
            if name == "summaries":
                put(it, "stress", "averageStressLevel"); put(it, "restHR", "restingHeartRateInBeatsPerMinute", "restingHeartRate")
                put(it, "steps", "steps", "totalSteps")
                mi = pick(it, "moderateIntensityDurationInSeconds"); vi = pick(it, "vigorousIntensityDurationInSeconds")
                if day(it) and (mi is not None or vi is not None):
                    daily.setdefault(day(it), {})["intensity"] = ((mi or 0) + 2 * (vi or 0)) / 60
            elif name == "stress": put(it, "stress", "averageStressLevel", "overallStressLevel")
            elif name == "sleep": put(it, "sleepSec", "durationInSeconds", "sleepTimeSeconds")
            elif name == "hrv": put(it, "hrv", "lastNightAvg", "weeklyAvg")
            elif name == "bodybattery":
                put(it, "bbHigh", "bodyBatteryHighestValue", "highestValue", "maxValue", "bodyBatteryHigh")
daily = dict(sorted(daily.items()))

tpl = Path("template.html").read_text()
refresh = f"https://github.com/{REPO}/actions/workflows/update.yml" if REPO else "#"
inner = tpl.replace("__ACTS__", json.dumps(acts)).replace("__DAILY__", json.dumps(daily)).replace("__REFRESH__", refresh)

blob = encrypt(inner.encode(), PW)
gate = Path("gate.html").read_text().replace("__BLOB__", json.dumps(blob))
Path("site").mkdir(exist_ok=True)
Path("site/index.html").write_text(gate)
print(f"{len(acts)} activiteiten, {len(daily)} dagen → site/index.html")
