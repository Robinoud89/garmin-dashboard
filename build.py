#!/usr/bin/env python3
"""Leest data/raw.enc, normaliseert, bouwt een met wachtwoord versleutelde site/index.html."""
import os, json, base64
from pathlib import Path
from datetime import datetime, timezone
from crypto_util import decrypt, encrypt

PW = os.environ["DASH_PASSWORD"]
REPO = os.environ.get("GITHUB_REPOSITORY", "")
raw = json.loads(decrypt(json.loads(Path("data/raw.enc").read_text()), PW))

def flat(x, p=""):
    if isinstance(x, dict):
        for k, v in x.items(): yield from flat(v, p + "." + k)
    elif isinstance(x, (int, float)) and not isinstance(x, bool):
        yield p, x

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
_s = next(iter(raw["ranges"].get("summaries", {}).values()), None)
_it = next(iter_items(_s), None) if _s is not None else None
if isinstance(_it, dict):
    print("LEAVES summaries", json.dumps(sorted({p for p, _ in flat(_it)})))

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
        "id": a.get("activityId"),
        "name": a.get("activityName") or "",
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
def leaf(path): return path.rsplit(".", 1)[-1]
def first(leaves, names):
    for p, v in leaves.items():
        if leaf(p) in names and v >= 0: return v
def setd(d, field, v):
    if d and v is not None: daily.setdefault(str(d)[:10], {})[field] = v
for name, ranges in raw["ranges"].items():
    for r in ranges.values():
        for it in iter_items(r):
            if not isinstance(it, dict): continue
            d = pick(it, "calendarDate", "date", "day")
            lv = dict(flat(it))
            if name == "summaries":
                setd(d, "stress", first(lv, ("averageStressLevel", "avgStressLevel")))
                setd(d, "restHR", first(lv, ("restingHeartRate", "restingHeartRateInBeatsPerMinute")))
                setd(d, "steps", first(lv, ("steps", "totalSteps")))
                setd(d, "bbHigh", first(lv, ("highestValue", "bodyBatteryHighestValue", "highest", "maxValue")))
                mi = sum(v for p, v in lv.items() if "oderate" in leaf(p) and "inute" in leaf(p))
                vi = sum(v for p, v in lv.items() if "igorous" in leaf(p) and "inute" in leaf(p))
                if mi or vi: setd(d, "intensity", mi + 2 * vi)
            elif name == "stress":
                setd(d, "stress", first(lv, ("overallStressLevel", "averageStressLevel")))
            elif name == "sleep":
                setd(d, "sleepSec", first(lv, ("sleepTimeSeconds", "durationInSeconds")))
            elif name == "hrv":
                setd(d, "hrv", first(lv, ("lastNightAvg", "weeklyAvg")))
            elif name == "bodybattery":
                vals = [e[1] for e in (it.get("bodyBatteryValuesArray") or []) if isinstance(e, list) and len(e) > 1 and isinstance(e[1], (int, float))]
                if vals: setd(d, "bbHigh", max(vals))
daily = dict(sorted(daily.items()))

tpl = Path("template.html").read_text()
refresh = f"https://github.com/{REPO}/actions/workflows/update.yml" if REPO else "#"
inner = tpl.replace("__ACTS__", json.dumps(acts)).replace("__DAILY__", json.dumps(daily)).replace("__REFRESH__", refresh).replace("__BUILT__", str(int(datetime.now(timezone.utc).timestamp() * 1000)))

blob = encrypt(inner.encode(), PW)
gate = Path("gate.html").read_text().replace("__BLOB__", json.dumps(blob))
Path("site").mkdir(exist_ok=True)
Path("site/index.html").write_text(gate)
print(f"{len(acts)} activiteiten, {len(daily)} dagen → site/index.html")
