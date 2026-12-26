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

_sl = next(iter(raw["ranges"].get("sleep", {}).values()), None)
_si = next(iter_items(_sl), None) if _sl is not None else None
if isinstance(_si, dict):
    print("LEAVES sleepScores", json.dumps(sorted(p for p, _ in flat(_si) if p.startswith(".sleepScores"))))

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
        "sets": a.get("totalSets"),
        "cal": a.get("calories"),
        "te": a.get("aerobicTrainingEffect"),
        "maxHR": a.get("maxHR"),
        "ex": [{k: s.get(k) for k in ("category", "sets", "reps", "volume", "maxWeight")} for s in (a.get("summarizedExerciseSets") or []) if isinstance(s, dict)] or None,
    })
acts.sort(key=lambda x: x["startTimeLocal"])
_u, _dub = {}, set()
for a in acts:  # dezelfde activiteit die twee keer is opgeslagen telt één keer
    _k = (a["startTimeLocal"], a["type"], round(a["duration"] or 0), round(a["distance"] or 0))
    if _k in _u: _dub.add(str(a["id"]))
    else: _u[_k] = a
acts = list(_u.values())

# --- dagwaarden
daily = {}
from datetime import timedelta
RECENT = (datetime.now(timezone.utc) - timedelta(days=21)).strftime("%Y-%m-%d")
def leaf(path): return path.rsplit(".", 1)[-1]
def first(leaves, names):
    for p, v in leaves.items():
        if leaf(p) in names and v >= 0: return v
def at(lv, p):
    v = lv.get(p)
    return v if v is not None and v >= 0 else None
def setd(d, field, v):
    if d and v is not None: daily.setdefault(str(d)[:10], {})[field] = v
_GOAL_PROBE = [max((str(pick(it, 'calendarDate', 'date', 'day')) for r in (raw['ranges'].get('summaries') or {}).values() for it in iter_items(r) if isinstance(it, dict) and pick(it, 'calendarDate', 'date', 'day')), default=None)]
for name, ranges in raw["ranges"].items():
    for r in ranges.values():
        for it in iter_items(r):
            if not isinstance(it, dict): continue
            d = pick(it, "calendarDate", "date", "day")
            lv = dict(flat(it))
            if name == "summaries":
                setd(d, "stress", first(lv, ("averageStressLevel", "avgStressLevel", "avgLevel")))
                setd(d, "restHR", at(lv, ".heartRate.restingValue"))
                setd(d, "steps", at(lv, ".movement.steps.value"))
                setd(d, "bbHigh", at(lv, ".bodyBattery.maxValue"))
                setd(d, "resp", at(lv, ".respiration.avgValue"))
                setd(d, "floors", at(lv, ".movement.floorsAscended.value"))
                hy = at(lv, ".hydration.consumedInMl")
                if hy: setd(d, "hydr", hy)
                for _p, _v in lv.items():
                    _l = _p.lower()
                    if "goal" in _l and isinstance(_v, (int, float)) and _v > 0:
                        if "step" in _l: setd(d, "sg", _v)
                        elif "intens" in _l and ("week" in _l or "goal" in _l): setd(d, "ig", _v)
                        if d == _GOAL_PROBE[0]: print("GOAL-SLEUTEL:", _p)
                mi = lv.get(".intensityMinutes.moderate", 0) or 0
                vi = lv.get(".intensityMinutes.vigorous", 0) or 0
                if mi or vi: setd(d, "intensity", mi + 2 * vi)
            elif name == "stress":
                setd(d, "stress", first(lv, ("overallStressLevel", "averageStressLevel")))
            elif name == "sleep":
                setd(d, "sleepSec", first(lv, ("sleepTimeSeconds", "durationInSeconds")))
                for f, k in (("deep", "deepSleepSeconds"), ("light", "lightSleepSeconds"), ("rem", "remSleepSeconds"), ("awake", "awakeSleepSeconds")):
                    setd(d, f, it.get(k))
                setd(d, "sleepHR", it.get("avgHeartRate"))
                setd(d, "sleepScore", at(lv, ".sleepScores.overall.value"))
                setd(d, "awk", it.get("awakeCount"))
                setd(d, "sst", it.get("avgSleepStress"))
                setd(d, "sresp", it.get("averageRespirationValue"))
                for f, k in (("bed", "sleepStartTimestampLocal"), ("wake", "sleepEndTimestampLocal")):
                    ms = it.get(k)
                    if isinstance(ms, (int, float)):
                        t = datetime.fromtimestamp(ms / 1000, timezone.utc)
                        m = t.hour * 60 + t.minute
                        if f == "bed" and m >= 720: m -= 1440
                        setd(d, f, m)
                setd(d, "snB", at(lv, ".sleepNeed.baseline"))
                setd(d, "snA", at(lv, ".sleepNeed.actual"))
                setd(d, "nsA", at(lv, ".nextSleepNeed.actual"))
                if str(d)[:10] >= RECENT:
                    sn = it.get("sleepNeed") or {}
                    for f, v in (("sf", it.get("sleepScoreFeedback")), ("si", it.get("sleepScoreInsight")), ("sp", it.get("sleepScorePersonalizedInsight")), ("nf", sn.get("feedback")), ("nt", sn.get("trainingFeedback")), ("nh", sn.get("hrvAdjustment")), ("nl", sn.get("sleepHistoryAdjustment"))):
                        if isinstance(v, str) and v: setd(d, f, v)
            elif name == "hrv":
                _n = at(lv, ".lastNightAvg"); _w = at(lv, ".weeklyAvg")
                setd(d, "hrv", _w if _w is not None else _n)  # 7-daags gemiddelde, hoort bij de Garmin-basislijn
                setd(d, "hrvN", _n)  # losse nacht
                if isinstance(it.get("status"), str): setd(d, "hrvSt", it["status"])
                setd(d, "hrv5", it.get("lastNight5MinHigh"))
                _bl = it.get("baseline") if isinstance(it.get("baseline"), dict) else {}
                setd(d, "hrvLo", _bl.get("balancedLow")); setd(d, "hrvHi", _bl.get("balancedUpper"))
                if str(d)[:10] >= RECENT and isinstance(it.get("feedbackPhrase"), str): setd(d, "hrvF", it["feedbackPhrase"])
            elif name == "bodybattery":
                vals = [e[1] for e in (it.get("bodyBatteryValuesArray") or []) if isinstance(e, list) and len(e) > 1 and isinstance(e[1], (int, float))]
                if vals: setd(d, "bbHigh", max(vals))
                setd(d, "bbCh", it.get("charged")); setd(d, "bbDr", it.get("drained"))
daily = dict(sorted(daily.items()))

# een dutje overdag (begonnen tussen 07:00 en 12:00, korter dan 5 uur) is geen nacht
_dut = set()
for _d, _x in daily.items():
    if 420 < _x.get("bed", 0) < 720 and 0 < (_x.get("sleepSec") or 0) < 18000:
        _dut.add(_d)
        for _f in ("sleepSec", "deep", "light", "rem", "awake", "sleepHR", "sleepScore", "awk", "sst", "sresp", "bed", "wake", "sf", "si", "sp"): _x.pop(_f, None)

det = {}
if Path("data/details.enc").exists():
    try:
        det = json.loads(decrypt(json.loads(Path("data/details.enc").read_text()), PW))
    except Exception as e:
        print("details lezen mislukt:", type(e).__name__)
for _k, _v in (det.get("extra") or {}).items():
    if _k.split("|")[0] != "vo2max" or not isinstance(_v, list): continue
    for _it in _v:
        _g = _it.get("generic") if isinstance(_it, dict) else None
        if isinstance(_g, dict) and _g.get("vo2MaxValue"): setd(_g.get("calendarDate"), "vo2", _g["vo2MaxValue"])
daily = dict(sorted(daily.items()))
def _walk(x):
    if isinstance(x, dict):
        yield x
        for v in x.values(): yield from _walk(v)
    elif isinstance(x, list):
        for v in x: yield from _walk(v)
HRZ = None
_c = [d for d in _walk(det.get("hrz")) if all(isinstance(d.get(f"zone{i}Floor"), (int, float)) for i in range(1, 6))]
if _c:
    _p = next((d for d in _c if str(d.get("sport", "")).upper() == "RUNNING"), None) or next((d for d in _c if str(d.get("sport", "")).upper() == "DEFAULT"), _c[0])
    HRZ = [_p[f"zone{i}Floor"] for i in range(1, 6)] + [_p.get("maxHeartRateUsed") or 0, str(_p.get("trainingMethod") or ""), str(_p.get("sport") or "")]
    print("ZONES:", ", ".join(f"{d.get('sport')}={d.get('trainingMethod')}" for d in _c))
print("HRZ:", "gevonden" if HRZ else "niet gevonden", json.dumps(_shape(det.get("hrz")))[:500] if det.get("hrz") is not None else "geen data")
DET = {}
for k, v in (det.get("acts") or {}).items():
    if not isinstance(v, dict): continue
    r = v.get("route") or []
    step = len(r) // 80 + 1
    DET[str(k)] = {"sp": [[s.get("s"), s.get("hr"), s.get("up")] for s in (v.get("splits") or [])], "h": v.get("hist") or {}, "r": [[round(p[0], 4), round(p[1], 4)] for p in r[::step]]}
    if v.get("st"): DET[str(k)]["st"] = v["st"]
print("details:", len(DET), "runs,", sum(1 for d in DET.values() if d["r"]), "met route")
_seen = set()
for _k, _v in (det.get("extra") or {}).items():
    _n = _k.split("|")[0]
    if _n in _seen or not _v: continue
    _seen.add(_n)
    print("EXTRA", _n, json.dumps(_shape(_v))[:600])

tpl = Path("template.html").read_text()
refresh = f"https://github.com/{REPO}/actions/workflows/update.yml" if REPO else "#"
inner = tpl.replace("__ACTS__", json.dumps(acts)).replace("__DAILY__", json.dumps(daily)).replace("__REFRESH__", refresh).replace("__BUILT__", str(int(datetime.now(timezone.utc).timestamp() * 1000))).replace("__DET__", json.dumps(DET, separators=(",", ":"))).replace("__HRZ__", json.dumps(HRZ))

from controle import controle
try:
    fout = controle(raw, inner, tpl, _dub, _dut)
except Exception as e:
    print("CONTROLE kon niet draaien:", type(e).__name__); fout = -1
inner = inner.replace("__CHECK__", str(fout))

blob = encrypt(inner.encode(), PW)
gate = Path("gate.html").read_text().replace("__BLOB__", json.dumps(blob))
Path("site").mkdir(exist_ok=True)
Path("site/index.html").write_text(gate)
print(f"{len(acts)} activiteiten, {len(daily)} dagen → site/index.html")
