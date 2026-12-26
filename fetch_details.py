#!/usr/bin/env python3
"""Haalt extra data op: weight/VO2max/hydratie per dag, en per run splits, hartslag en route uit het originele bestand.
Resultaat wordt versleuteld bewaard in data/details.enc. Elke run gaat verder waar de vorige stopte (nieuwste eerst)."""
import os, io, json, time, zipfile, math, sys
from datetime import date, timedelta
from pathlib import Path
from garmin_personal_api import GarminPersonalApiClient, PersonalApiAuthenticator
from crypto_util import encrypt, decrypt

PW = os.environ["DASH_PASSWORD"]; KEY = os.environ["GARMIN_API_KEY"]
RAW = Path("data/raw.enc"); OUT = Path("data/details.enc")
T0 = time.time(); BUDGET = 40 * 60

raw = json.loads(decrypt(json.loads(RAW.read_text()), PW))
det = json.loads(decrypt(json.loads(OUT.read_text()), PW)) if OUT.exists() else {"extra": {}, "acts": {}, "fail": {}}
for k in ("extra", "acts", "fail"): det.setdefault(k, {})

token = None
for t in range(5):
    try:
        with PersonalApiAuthenticator() as a: token = a.obtain_token(KEY)
        break
    except Exception as ex:
        print("token poging", t + 1, "mislukt"); time.sleep(10 * (t + 1))
if token is None: sys.exit("Geen token")
client = GarminPersonalApiClient(token.access_token)

def retry(fn, *a, n=3):
    for t in range(n):
        try: return fn(*a), None
        except Exception as ex:
            err = str(ex)[:80]; time.sleep(3 * (t + 1))
    return None, err

def save():
    OUT.write_text(json.dumps(encrypt(json.dumps(det).encode(), PW)))

# ---- 1) extra dagdata per venster van 28 dagen (weight, vo2max, hydratie)
starts = [k.split("|")[0] for st in raw["ranges"].values() for k in st]
first = date.fromisoformat(min(starts)) if starts else date.today()
EP = {"weight": client.get_weight_measurements, "vo2max": client.get_daily_vo2_max, "hydration": client.get_daily_hydration}
end = date.today(); s = end - timedelta(days=27); n_ok = n_err = 0
recent_cut = end - timedelta(days=60)
while s >= first - timedelta(days=27) and time.time() - T0 < BUDGET * 0.4:
    w = s + timedelta(days=27)
    for name, fn in EP.items():
        key = f"{name}|{s}|{w}"
        if key in det["extra"] and w < recent_cut: continue
        if det["fail"].get(key, 0) >= 3: continue
        r, err = retry(fn, s.isoformat(), w.isoformat(), n=2)
        if err and r is None:
            det["fail"][key] = det["fail"].get(key, 0) + 1; n_err += 1
        else:
            det["extra"][key] = r; n_ok += 1
        time.sleep(0.2)
    s -= timedelta(days=28)
print(f"extra: {n_ok} ok, {n_err} fout")
# hartslagzones uit het Garmin-profiel
try:
    import inspect
    _fn = client.get_heart_rate_zones
    _ps = [p for p in inspect.signature(_fn).parameters.values() if p.default is p.empty and p.kind in (p.POSITIONAL_OR_KEYWORD, p.POSITIONAL_ONLY)]
    print("hrzones parameters:", [p.name for p in _ps])
    _r, _err = retry(_fn, *[date.today().isoformat()] * len(_ps), n=2)
    if _r is not None: det["hrz"] = _r
    print("hrzones:", "ok" if _r is not None else "fout " + str(_err))
except Exception as ex:
    print("hrzones mislukt:", type(ex).__name__, str(ex)[:80])
save()

# ---- 2) per run: splits, hartslag, route uit het FIT-bestand
import fitdecode
def semi(x): return x * (180 / 2**31)

def parse_fit(zbytes, sport_run=True):
    z = zipfile.ZipFile(io.BytesIO(zbytes))
    name = next(n for n in z.namelist() if n.lower().endswith(".fit"))
    pts = []
    with fitdecode.FitReader(io.BytesIO(z.read(name))) as fr:
        for fr_ in fr:
            if isinstance(fr_, fitdecode.FitDataMessage) and fr_.name == "record":
                g = lambda k: fr_.get_value(k) if fr_.has_field(k) else None
                ts, d = g("timestamp"), g("distance")
                if ts is None: continue
                if d is None: d = pts[-1][1] if pts else 0.0
                pts.append((ts.timestamp(), float(d), g("heart_rate"), g("position_lat"), g("position_long"), g("enhanced_altitude") or g("altitude")))
    if len(pts) < 5: raise ValueError("te weinig punten")
    t0 = pts[0][0]
    splits, nxt, last_t, last_alt, hrs, gain = [], 1000.0, t0, None, [], 0.0
    hist = {}
    for i, (t, d, hr, la, lo, alt) in enumerate(pts):
        if hr is not None:
            hrs.append(hr)
            dt = (t - pts[i - 1][0]) if i else 1
            if 0 < dt < 30: hist[int(hr // 5 * 5)] = hist.get(int(hr // 5 * 5), 0) + round(dt)
        if alt is not None:
            if last_alt is not None and alt > last_alt: gain += alt - last_alt
            last_alt = alt
        if d >= nxt:
            splits.append({"s": round(t - last_t), "hr": round(sum(hrs) / len(hrs)) if hrs else None, "up": round(gain)})
            last_t, hrs, gain, nxt = t, [], 0.0, nxt + 1000.0
    gps = [(semi(p[3]), semi(p[4])) for p in pts if p[3] is not None and p[4] is not None]
    step = max(1, len(gps) // 120)
    route = [[round(a, 5), round(b, 5)] for a, b in gps[::step]]
    if not sport_run: route = []; splits = []
    return {"splits": splits, "hist": hist, "route": route, "st": reeks(pts) if sport_run else None}

def reeks(pts, n=80):
    """Hartslag, tempo (s/km) en hoogte in n gelijke stukken afstand."""
    tot = pts[-1][1]
    if tot < 500: return None
    hr = [[] for _ in range(n)]; al = [[] for _ in range(n)]; tm = [0.0] * n; ds = [0.0] * n
    for i, (t, d, h, la, lo, alt) in enumerate(pts):
        b = min(n - 1, int(d / tot * n))
        if h is not None: hr[b].append(h)
        if alt is not None: al[b].append(alt)
        if i and 0 < t - pts[i - 1][0] < 30: tm[b] += t - pts[i - 1][0]; ds[b] += d - pts[i - 1][1]
    m = lambda l: round(sum(l) / len(l)) if l else None
    pace = [round(tm[i] / ds[i] * 1000) if ds[i] > 1 else None for i in range(n)]
    return [[m(x) for x in hr], [p if p and 150 <= p <= 900 else None for p in pace], [m(x) for x in al]]

todo = [(str(v.get("startTimeLocal") or ""), k) for k, v in raw["activities"].items()
        if k not in det["acts"]
        and det["fail"].get("act" + k, 0) < 3]
todo.sort(reverse=True)  # nieuwste eerst
print("runs te doen:", len(todo), "al klaar:", len(det["acts"]))
done = fails = 0
for _, k in todo:
    if time.time() - T0 > BUDGET: break
    z, err = retry(client.download_activity, k, n=2)
    try:
        if z is None: raise RuntimeError("download")
        det["acts"][k] = parse_fit(z, "running" in str(((raw["activities"].get(k) or {}).get("activityType") or {}).get("typeKey", ""))); done += 1
    except Exception as ex:
        det["fail"]["act" + k] = det["fail"].get("act" + k, 0) + 1; fails += 1
        if fails <= 5: print("activiteit mislukt:", type(ex).__name__, str(ex)[:60])
    if (done + fails) % 25 == 0: save()
    time.sleep(0.3)
# ---- 3) oudere runs aanvullen met hartslag, tempo en hoogte (nieuwste eerst)
def is_run(v): return "running" in str(((v or {}).get("activityType") or {}).get("typeKey", ""))
oud = sorted(((str(v.get("startTimeLocal") or ""), k) for k, v in raw["activities"].items()
              if is_run(v) and k in det["acts"] and "st" not in det["acts"][k] and det["fail"].get("st" + k, 0) < 3), reverse=True)
extra = 0
for _, k in oud:
    if time.time() - T0 > BUDGET: break
    z, err = retry(client.download_activity, k, n=2)
    try:
        if z is None: raise RuntimeError("download")
        det["acts"][k]["st"] = parse_fit(z, True)["st"]; extra += 1
    except Exception as ex:
        det["fail"]["st" + k] = det["fail"].get("st" + k, 0) + 1
    if extra % 50 == 49: save()
    time.sleep(0.3)
print(f"reeksen: {extra} aangevuld, nog te doen {max(0, len(oud) - extra)}")
save()
print(f"details: {done} nieuw, {fails} mislukt, totaal {len(det['acts'])}, nog te doen {max(0, len(todo) - done - fails)}")
