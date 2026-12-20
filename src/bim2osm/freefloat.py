"""F3.3 free-floating run (phases.md): annual EnergyPlus run of the delivered OSM with the site EPW, no loads, no
HVAC. Writes work/B/free-floating/{free-floating.xlsx, free-floating.png, summary.md}: climate summary, zone air
temperatures (min / mean / max, hours below 18 C and above 26/28 C), solar through the windows per facade and story.
Preliminary: how the shell behaves with generic constructions, not its energy use. `source.json` there names the
building.osm each result belongs to (`of_model`)."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from pathlib import Path

import openstudio
from openpyxl import Workbook
from openpyxl.styles import Font
from PIL import Image, ImageDraw, ImageFont

from bim2osm.engine import simulate
from bim2osm.layout import schema_of

# result -> the file whose age decides when there is no source.json (projects run before it existed)
RESULTS = {"annual": "summary.md", "shading_effect": "shading-effect.json"}


def _write_source(out: Path, source: dict) -> None:
    tmp = out / "source.json.tmp"
    tmp.write_text(json.dumps(source, indent=1))
    tmp.replace(out / "source.json")


def of_model(B: Path, result: str = "annual") -> bool:
    """Are the free-floating results in ``B/free-floating`` those of ``B/building.osm``? By the sha256 the run wrote;
    without source.json (older projects) results older than building.osm are not."""
    osm, out = B / "building.osm", B / "free-floating"
    f = out / RESULTS[result]
    if not (osm.exists() and f.exists()):
        return False
    if not (out / "source.json").exists():
        return f.stat().st_mtime >= osm.stat().st_mtime
    try:
        want = json.loads((out / "source.json").read_text()).get(result)
    except (ValueError, AttributeError):
        return False
    return want == hashlib.sha256(osm.read_bytes()).hexdigest()


def _simulate_new(m, epw, run_dir: Path):
    """Simulate; the results read afterwards must be of this run (never the ones an earlier run left there)."""
    sql = run_dir / "run" / "eplusout.sql"
    before = sql.stat().st_mtime_ns if sql.exists() else None
    res = simulate(m, epw, run_dir)
    if not sql.exists() or sql.stat().st_mtime_ns == before:
        raise RuntimeError(f"free-floating: EnergyPlus wrote no results in {run_dir} ({res.completed_status})")
    return res


def run(project) -> dict:
    name = project.root.name
    epw = project.path("epw")
    OUT = schema_of(project.work) / "free-floating"
    OUT.mkdir(parents=True, exist_ok=True)
    _write_source(OUT, {})  # no result here is valid until it is complete (each hash is written after its files)
    sha = hashlib.sha256((schema_of(project.work) / "building.osm").read_bytes()).hexdigest()
    m = openstudio.model.Model.load(openstudio.path(str(schema_of(project.work) / "building.osm"))).get()
    for var, freq in [("Zone Mean Air Temperature", "Hourly"), ("Site Outdoor Air Drybulb Temperature", "Hourly"),
                      ("Surface Window Transmitted Solar Radiation Energy", "Annual")]:
        ov = openstudio.model.OutputVariable(var, m)
        ov.setReportingFrequency(freq)
    rp = m.getRunPeriod()
    rp.setBeginMonth(1); rp.setBeginDayOfMonth(1); rp.setEndMonth(12); rp.setEndDayOfMonth(31)
    sc = m.getSimulationControl()
    sc.setRunSimulationforWeatherFileRunPeriods(True)
    sc.setRunSimulationforSizingPeriods(False)
    res = _simulate_new(m, epw, OUT / 'run')
    db = sqlite3.connect(OUT / 'run/run/eplusout.sql')


    def series(name, key=None):
        q = ("select d.KeyValue, r.Value from ReportData r join ReportDataDictionary d on r.ReportDataDictionaryIndex = "
             "d.ReportDataDictionaryIndex where d.Name = ?")
        out = {}
        for k, v in db.execute(q, (name,)):
            out.setdefault(k, []).append(v)
        return out


    T = series("Zone Mean Air Temperature")
    To = next(iter(series("Site Outdoor Air Drybulb Temperature").values()))
    sol = series("Surface Window Transmitted Solar Radiation Energy")
    north = m.getBuilding().northAxis()
    zones = {z.nameString().upper(): z for z in m.getThermalZones()}
    rows = []
    for k, ts in sorted(T.items()):
        z = zones.get(k)
        sp = z.spaces() if z else []
        area = sum(s.floorArea() for s in sp)
        story = sp[0].buildingStory().get().nameString() if sp and sp[0].buildingStory().is_initialized() else ''
        stype = sp[0].spaceType().get().nameString() if sp and sp[0].spaceType().is_initialized() else ''
        rows.append({'zone': z.nameString() if z else k, 'story': story, 'space_type': stype, 'floor_m2': round(area, 1),
                     'min_C': round(min(ts), 1), 'mean_C': round(sum(ts) / len(ts), 1), 'max_C': round(max(ts), 1),
                     'h_below_18': sum(t < 18 for t in ts), 'h_above_26': sum(t > 26 for t in ts), 'h_above_28': sum(t > 28 for t in ts)})


    def orient(ss):
        n = ss.outwardNormal()
        az = (math.degrees(math.atan2(n.x(), n.y())) + north) % 360
        return 'NESW'[int(((az + 45) % 360) // 90)]


    facade, by_story = {}, {}
    subs = {s.nameString().upper(): s for s in m.getSubSurfaces()}
    for k, v in sol.items():
        s = subs.get(k)
        if not s:
            continue
        kwh = sum(v) / 3.6e6
        o = orient(s)
        st = s.surface().get().space().get().buildingStory().get().nameString()
        facade[o] = facade.get(o, 0) + kwh
        by_story[(st, o)] = by_story.get((st, o), 0) + kwh
    months = [sum(To[i * 730:(i + 1) * 730]) / 730 for i in range(12)]

    wb = Workbook()
    ws = wb.active; ws.title = 'zones'
    ws.append(list(rows[0])); [ws.append(list(r.values())) for r in rows]
    ws2 = wb.create_sheet('solar by facade'); ws2.append(['orientation', 'transmitted solar kWh/year'])
    for o in 'NESW':
        ws2.append([o, round(facade.get(o, 0))])
    ws3 = wb.create_sheet('solar by story'); ws3.append(['story', 'N', 'E', 'S', 'W'])
    for st in sorted({k[0] for k in by_story}):
        ws3.append([st] + [round(by_story.get((st, o), 0)) for o in 'NESW'])
    ws4 = wb.create_sheet('climate'); ws4.append(['month', 'mean outdoor C'])
    for i, t in enumerate(months, 1):
        ws4.append([i, round(t, 1)])
    ws4.append([]); ws4.append(['annual min', round(min(To), 1)]); ws4.append(['annual max', round(max(To), 1)])
    for w in wb.worksheets:
        for c in w[1]:
            c.font = Font(bold=True)
    wb.save(OUT / 'free-floating.xlsx')

    # one image: monthly outdoor mean, zone temperature spread by story, solar by facade
    f = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 14)
    fb = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 16)
    im = Image.new("RGB", (1500, 560), 'white'); d = ImageDraw.Draw(im)
    d.text((20, 10), f"{name} · free-floating annual run (no loads, no HVAC) · {epw.name} · E+ {res.completed_status}, {res.severe} severe", fill='black', font=fb)
    # panel 1: monthly outdoor mean
    x0, y0, H = 40, 100, 380
    d.text((x0, y0 - 25), 'Outdoor air, monthly mean (°C)', fill='black', font=f)
    lo, hi = min(-5, math.floor(min(months) / 5) * 5), max(25, math.ceil(max(months) / 5) * 5)  # cold climates too
    for i, t in enumerate(months):
        h = max(1.0, (t - lo) / (hi - lo) * H)
        d.rectangle([x0 + i * 34, y0 + H - h, x0 + i * 34 + 26, y0 + H], fill='#7fb3e6')
        d.text((x0 + i * 34 + 2, y0 + H - h - 18), f"{t:.0f}", fill='black', font=f)
        d.text((x0 + i * 34 + 6, y0 + H + 4), 'JFMAMJJASOND'[i], fill='black', font=f)
    # panel 2: zone temperature range per story (min-mean-max of zone means)
    x0 = 520
    d.text((x0, y0 - 25), 'Zone air temperature by story: min / mean / max (°C)', fill='black', font=f)
    stories = [st.nameString() for st in sorted(m.getBuildingStorys(), key=lambda q: q.nominalZCoordinate().get()
                                                if q.nominalZCoordinate().is_initialized() else 0.0)]
    lo = min(-5, math.floor(min((r['min_C'] for r in rows), default=-5) / 5) * 5)
    hi = max(52, math.ceil(max((r['max_C'] for r in rows), default=52) / 5) * 5)
    for i, st in enumerate(stories):
        rs = [r for r in rows if r['story'] == st]
        if not rs:
            continue
        a, mu, b = min(r['min_C'] for r in rs), sum(r['mean_C'] * r['floor_m2'] for r in rs) / max(sum(r['floor_m2'] for r in rs), 1), max(r['max_C'] for r in rs)
        Y = lambda t: y0 + H - (t - lo) / (hi - lo) * H
        cx = x0 + 30 + i * 70
        d.line([cx, Y(a), cx, Y(b)], fill='#555', width=3)
        d.ellipse([cx - 6, Y(mu) - 6, cx + 6, Y(mu) + 6], fill='#e07b39')
        d.text((cx - 14, Y(b) - 20), f"{b:.0f}", fill='black', font=f); d.text((cx - 14, Y(a) + 4), f"{a:.0f}", fill='black', font=f)
        d.text((cx - 16, y0 + H + 4), st, fill='black', font=f)
    for t in (18, 26):
        Y = y0 + H - (t - lo) / (hi - lo) * H
        d.line([x0, Y, x0 + 440, Y], fill='#bbb'); d.text((x0 + 444, Y - 8), f"{t} °C", fill='#888', font=f)
    # panel 3: solar by facade
    x0 = 1060
    d.text((x0, y0 - 25), 'Solar through windows (MWh/year)', fill='black', font=f)
    mx = max(facade.values()) if facade else 1
    for i, o in enumerate('NESW'):
        v = facade.get(o, 0)
        h = v / mx * H * 0.9
        d.rectangle([x0 + i * 90, y0 + H - h, x0 + i * 90 + 60, y0 + H], fill='#f2d06b')
        d.text((x0 + i * 90 + 8, y0 + H - h - 18), f"{v / 1000:.0f}", fill='black', font=f)
        d.text((x0 + i * 90 + 24, y0 + H + 4), o, fill='black', font=f)
    im.save(OUT / 'free-floating.png')
    tot = sum(r['floor_m2'] for r in rows)
    hot = sum(r['h_above_26'] * r['floor_m2'] for r in rows) / tot
    cold = sum(r['h_below_18'] * r['floor_m2'] for r in rows) / tot
    (OUT / 'summary.md').write_text(
        f"# {name} · free-floating run\n\nOSM: building.osm of the compile, weather {epw.name}, annual, "
        f"no loads, no HVAC, generic constructions. EnergyPlus: {res.completed_status}, {res.severe} severe, {res.warnings} warnings.\n\n"
        f"- {len(rows)} zones, {tot:.0f} m2. Outdoor air: min {min(To):.1f} °C, max {max(To):.1f} °C.\n"
        f"- Area-weighted hours per zone: below 18 °C {cold:.0f} h, above 26 °C {hot:.0f} h (of 8760).\n"
        f"- Solar through windows (MWh/year): " + ", ".join(f"{o} {facade.get(o, 0) / 1000:.0f}" for o in 'NESW') + ".\n\n"
        "Preliminary: says how the shell behaves with generic constructions, not its energy use.\n")
    _write_source(OUT, {"annual": sha})
    effect = None
    if m.getShadingSurfaceGroups():
        effect = shading_effect(m, epw, OUT, facade, orient)
        _write_source(OUT, {"annual": sha, "shading_effect": sha})
    return {"status": res.completed_status, "severe": res.severe, "zones": len(rows), "out": OUT, "shading_effect": effect,
            "hours_below_18": round(cold), "hours_above_26": round(hot),
            "solar_mwh": {o: round(facade.get(o, 0) / 1000, 1) for o in "NESW"}}


def shading_effect(m, epw, OUT, with_shading: dict, orient) -> dict:
    """What the shading is worth: the same annual run without any shading surface; solar transmitted through the
    windows per facade with and without shading (kWh/year) -> free-floating/shading-effect.json (model report 5.8)."""
    bare = openstudio.model.Model(m.clone(True).to_Model())
    for g in bare.getShadingSurfaceGroups():
        g.remove()
    keep = {"Surface Window Transmitted Solar Radiation Energy"}
    for ov in bare.getOutputVariables():
        if ov.variableName() not in keep:
            ov.remove()
    res = _simulate_new(bare, epw, OUT / "run-no-shading")
    db = sqlite3.connect(OUT / "run-no-shading/run/eplusout.sql")
    q = ("select d.KeyValue, r.Value from ReportData r join ReportDataDictionary d on r.ReportDataDictionaryIndex = "
         "d.ReportDataDictionaryIndex where d.Name = 'Surface Window Transmitted Solar Radiation Energy'")
    subs = {s.nameString().upper(): s for s in m.getSubSurfaces()}
    without: dict[str, float] = {}
    for k, v in db.execute(q):
        if k in subs:
            o = orient(subs[k])
            without[o] = without.get(o, 0) + v / 3.6e6
    out = {"status": res.completed_status, "severe": res.severe,
           "facades": {o: {"with_kwh": round(with_shading.get(o, 0)), "without_kwh": round(without.get(o, 0)),
                           "reduction": round(1 - with_shading.get(o, 0) / without[o], 3) if without.get(o) else None}
                       for o in "NESW"}}
    (OUT / "shading-effect.json").write_text(json.dumps(out, indent=1))
    return out
