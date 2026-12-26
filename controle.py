"""Vaste test bij elke update: ruwe Garmin-gegevens tegenover de gebouwde pagina.
Leest de ruwe gegevens met eigen code (niet via build.py). Logt alleen aantallen, nooit waarden of datums."""
import json, math, re, subprocess

def _dicts(x):
    if isinstance(x, dict):
        yield x
        for v in x.values(): yield from _dicts(v)
    elif isinstance(x, list):
        for v in x: yield from _dicts(v)

def _pad(x, *ks):
    for k in ks:
        x = x.get(k) if isinstance(x, dict) else None
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 else None

# veld op de pagina: (bron, plek in de ruwe gegevens)
DAG = {
    "steps": ("summaries", ("movement", "steps", "value")),
    "restHR": ("summaries", ("heartRate", "restingValue")),
    "sleepSec": ("sleep", ("sleepTimeSeconds",)),
    "sleepScore": ("sleep", ("sleepScores", "overall", "value")),
    "hrvN": ("hrv", ("lastNightAvg",)),
    "hrv": ("hrv", ("weeklyAvg",)),
}
ACT = {"duration": "duration", "distance": "distance", "averageHR": "averageHR", "maxHR": "maxHR", "te": "aerobicTrainingEffect"}
SLAAP = ("sleepSec", "sleepScore")

def _blok(inner, naam, volgende):
    a = inner.index(naam + "=") + len(naam) + 1
    return json.loads(inner[a:inner.index(", " + volgende + "=", a)])

def _gelijk(a, b): return abs(a - b) < 1e-6

def controle(raw, inner, tpl, dubbel=(), dutjes=()):
    acts, daily = _blok(inner, "ACTS", "DAILY"), _blok(inner, "DAILY", "BUILT")
    fout, tel = {}, {}
    def meld(k, ok):
        tel[k] = tel.get(k, 0) + 1
        if not ok: fout[k] = fout.get(k, 0) + 1

    # 1. dagen: elk getal moet in de ruwe gegevens van die dag staan, en niets mag ontbreken
    for veld, (bron, pad) in DAG.items():
        ruw = {}
        for x in _dicts(raw["ranges"].get(bron)):
            d = x.get("calendarDate") or x.get("date") or x.get("day")
            v = _pad(x, *pad)
            if isinstance(d, str) and v is not None: ruw.setdefault(d[:10], []).append(v)
        for d in set(ruw) | {d for d, x in daily.items() if x.get(veld) is not None}:
            if veld in SLAAP and d in dutjes: continue
            v = daily.get(d, {}).get(veld)
            if veld == "hrv" and d not in ruw: continue  # geen weekgemiddelde bij Garmin: de losse nacht staat er
            meld("dag " + veld, v is not None and any(_gelijk(v, r) for r in ruw.get(d, [])))

    # 2. activiteiten: alle activiteiten aanwezig, met dezelfde waarden
    R = {str(a.get("activityId")): a for a in raw["activities"].values()}
    P = {str(a["id"]): a for a in acts}
    meld("aantal activiteiten", set(R) - set(dubbel) == set(P))
    for i, a in P.items():
        for veld, k in ACT.items():
            r, v = R.get(i, {}).get(k), a.get(veld)
            if r is None and veld == "duration": continue
            meld("activiteit " + veld, (r is None and v is None) or (r is not None and v is not None and _gelijk(r, v)))

    # 3. slaapfases tellen op tot de slaapduur (2 minuten speling)
    for x in daily.values():
        if x.get("sleepSec") and all(x.get(k) is not None for k in ("deep", "light", "rem")):
            meld("slaapfases", abs(x["deep"] + x["light"] + x["rem"] - x["sleepSec"]) <= 120)

    # 4. het getal op het scherm: de rekenregels van de pagina zelf, nagerekend
    regels = [next(l for l in tpl.splitlines() if l.startswith(b)) for b in ("const dateOf=", "const fmt=")]
    js = "\n".join(regels) + "\nconst I=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(JSON.stringify({a:I.a.map(a=>[hm(hrs(a)),fmt(km(a),1)]),s:I.s.map(s=>hm(s/3600))}))"
    S = [x["sleepSec"] for x in daily.values() if x.get("sleepSec")]
    u = json.loads(subprocess.run(["node", "-e", js], input=json.dumps({"a": acts, "s": S}), capture_output=True, text=True, check=True, timeout=60).stdout)
    def klok(sec):
        m = math.floor(sec / 60 + .5 + 1e-9); return m // 60 * 60 + m % 60
    def terug(s):
        h, m = s.split(":"); return int(h) * 60 + int(m)
    for a, (t, k) in zip(acts, u["a"]):
        r = R.get(str(a["id"]), {})
        d, m, km = r.get("duration") or a["duration"] or 0, r.get("movingDuration") or a["movingDuration"] or 0, r.get("distance") or 0
        sec = 0 if d > 18000 and not km else m if d > 21600 and m < d / 2 else d
        meld("scherm tijd", abs(terug(t) - klok(sec)) <= (1 if abs(sec / 60 % 1 - .5) < 1e-6 else 0))
        meld("scherm afstand", abs(float(k.replace(".", "").replace(",", ".")) - km / 1000) <= .0501)
    for s, t in zip(S, u["s"]): meld("scherm slaap", terug(t) == klok(s))

    n = sum(fout.values())
    print("CONTROLE:", "goed" if not n else "FOUT", "|", ", ".join(f"{k} {tel[k] - fout.get(k, 0)}/{tel[k]}" for k in tel))
    return n
