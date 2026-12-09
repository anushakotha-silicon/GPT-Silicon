"""Static website: one comparison page for all runs, one page per run.

No server or build step: open site/index.html in a browser, or host the folder
on any static host (GitHub Pages, S3). Layout images come from KLayout and the
IR-drop map is drawn from OpenROAD PSM's per-instance voltages.
"""
from __future__ import annotations

import csv
import html
import json
import os
import shutil
import subprocess
from pathlib import Path

from .config import tool
from .collateral import checklist
from .kpis import SEGMENTS

SEG_TITLES = {"ai_accelerator": "AI accelerator", "gpu": "GPU", "cpu": "CPU",
              "server": "Server", "soc": "SoC", "automotive": "Automotive"}

CSS = """
:root{--ink:#1d1d1f;--quiet:#6e6e73;--line:#e3e3e8;--bg:#fbfbfd;--good:#1a7f37;--bad:#c62828;--warn:#b26a00;--accent:#3b5bdb}
*{box-sizing:border-box}body{font:14px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;color:var(--ink);background:var(--bg);margin:0}
header{padding:20px 32px;border-bottom:1px solid var(--line);background:#fff}h1{font-size:20px;margin:0}
header p{margin:4px 0 0;color:var(--quiet)}main{padding:24px 32px;max-width:1280px}
h2{font-size:16px;margin:28px 0 10px}table{border-collapse:collapse;width:100%;background:#fff}
th,td{border-bottom:1px solid var(--line);padding:7px 10px;text-align:left;vertical-align:top}
th{font-weight:600;color:var(--quiet);font-size:12px;text-transform:uppercase;letter-spacing:.02em}
td.num{text-align:right;font-variant-numeric:tabular-nums}a{color:var(--accent);text-decoration:none}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600}
.ok{background:#e6f4ea;color:var(--good)}.bad{background:#fdecea;color:var(--bad)}.warn{background:#fff4e0;color:var(--warn)}
.measured{color:var(--good)}.estimated{color:var(--warn)}.needs{color:var(--quiet)}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:24px}.card{background:#fff;border:1px solid var(--line);border-radius:8px;padding:16px}
.tabs{display:flex;gap:4px;flex-wrap:wrap;margin-bottom:-1px}.tabs button{border:1px solid var(--line);background:#f2f2f5;padding:6px 14px;border-radius:8px 8px 0 0;cursor:pointer;font:inherit}
.tabs button.on{background:#fff;border-bottom-color:#fff;font-weight:600}.seg{display:none}.seg.on{display:block}
img.layout{width:100%;border:1px solid var(--line);border-radius:6px;background:#fff}small{color:var(--quiet)}
"""


def _pill(status: str) -> str:
    cls = "ok" if status in ("tapeout_ready", "core_signoff_clean", True, "ok") else "warn" if status == "signoff_issues" else "bad"
    return f'<span class="pill {cls}">{html.escape(str(status))}</span>'


def _fmt(v, digits=4) -> str:
    if v is None:
        return "&mdash;"
    if isinstance(v, float):
        return f"{v:.{digits}g}"
    return html.escape(str(v))


def _layout_png(gds: Path, png: Path) -> bool:
    script = png.parent / "_kl.py"
    script.write_text("import pya\nlv=pya.LayoutView()\nlv.load_layout(gds,0)\nlv.max_hier()\n"
                      "lv.set_config('background-color','#ffffff')\nlv.set_config('grid-visible','false')\n"
                      "lv.zoom_fit()\nlv.save_image(out,900,900)\n")
    try:
        subprocess.run([tool("klayout"), "-zz", "-rd", f"gds={gds}", "-rd", f"out={png}", "-r", str(script)],
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, capture_output=True, timeout=300)
    finally:
        script.unlink(missing_ok=True)
    return png.exists()


def _ir_svg(csv_path: Path, vdd: float) -> str:
    """Heat map of per-instance supply voltage (IR drop) over the core."""
    if not csv_path.exists():
        return "<small>No IR map for this run.</small>"
    pts = []
    with csv_path.open() as f:
        for row in csv.DictReader(f, skipinitialspace=True):
            try:
                pts.append((float(row["X location"]), float(row["Y location"]), float(row["Voltage"])))
            except (KeyError, ValueError):
                continue
    if not pts:
        return "<small>IR map is empty.</small>"
    xs, ys, vs = zip(*pts)
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    drops = [vdd - v for v in vs]
    dmax = max(drops) or 1e-12
    w, h = 420, 420 * ((y1 - y0) / (x1 - x0) if x1 > x0 else 1)
    sx = lambda x: 10 + (x - x0) / ((x1 - x0) or 1) * w
    sy = lambda y: 10 + h - (y - y0) / ((y1 - y0) or 1) * h
    dots = "".join(
        f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3" fill="hsl({int(120 - 120 * d / dmax)},70%,45%)"/>'
        for (x, y, _), d in zip(pts, drops))
    return (f'<svg viewBox="0 0 {w + 20:.0f} {h + 46:.0f}" width="100%" role="img" aria-label="IR drop map">'
            f'{dots}<text x="10" y="{h + 34:.0f}" font-size="12" fill="#6e6e73">green = 0 mV, red = worst '
            f'{dmax * 1000:.3f} mV drop on VPWR</text></svg>')


def _kpi_table(rows: list[dict]) -> str:
    body = "".join(
        f"<tr><td>{html.escape(k['name'])}</td><td class='num'>{_fmt(k['value'])}</td><td>{html.escape(k['unit'])}</td>"
        f"<td class='{k['basis']}'>{k['basis']}</td><td><small>{html.escape(k['note'])}</small></td></tr>"
        for k in rows)
    return f"<table><tr><th>KPI</th><th>Value</th><th>Unit</th><th>Basis</th><th>How</th></tr>{body}</table>"


def _run_page(rec: dict, run_dir: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    m, k = rec.get("metrics", {}), rec.get("kpis")
    gds = Path(m.get("drc", {}).get("gds") or "")
    has_png = gds.exists() and _layout_png(gds, out / "layout.png")
    vdd = rec.get("spec", {}).get("targets", {}).get("vdd", 1.8)
    ir = _ir_svg(run_dir / "pd" / "ir_VPWR.csv", vdd)
    if gds.exists():
        shutil.copy(gds, out / gds.name)
    steps = "".join(
        f"<tr><td>{s['step']}</td><td>{s.get('iteration', '')}</td><td>{_pill(s['result'].get('ok'))}</td>"
        f"<td><small>{html.escape(json.dumps({x: y for x, y in s['result'].items() if x != 'ok'})[:300])}</small></td></tr>"
        for s in rec["steps"])
    seg_html = ""
    if k:
        primary = k["primary_segment"]
        tabs = "".join(f'<button class="{"on" if s == primary else ""}" onclick="show(\'{s}\',this)">{SEG_TITLES[s]}</button>'
                       for s in SEGMENTS)
        panes = "".join(f'<div id="seg-{s}" class="seg {"on" if s == primary else ""}">{_kpi_table(k["segments"][s])}</div>'
                        for s in SEGMENTS)
        assumptions = "".join(f"<tr><td>{a['name']}</td><td class='num'>{_fmt(a['value'])}</td><td><small>{a['source']}</small></td></tr>"
                              for a in k["assumptions"])
        seg_html = (f"<h2>Silicon metrics (this block)</h2>{_kpi_table(k['common'])}"
                    f"<h2>Product KPIs by segment</h2><div class='tabs'>{tabs}</div><div class='card'>{panes}</div>"
                    f"<h2>Assumptions behind estimated KPIs</h2><table><tr><th>Assumption</th><th>Value</th><th>Source</th></tr>{assumptions}</table>")
    knobs = html.escape(json.dumps(rec.get("knobs", {})))
    tgz = Path(m.get("collateral", {}).get("archive") or "")
    if tgz.exists():
        shutil.copy(tgz, out / tgz.name)
    for f in ("SIGNOFF_CHECKLIST.md", "DATASHEET.md"):
        if (run_dir / "tapeout" / f).exists():
            shutil.copy(run_dir / "tapeout" / f, out / f)
    try:
        checks = checklist(rec) if m.get("signoff") else []
    except Exception:
        checks = []
    check_html = ("<h2>Tapeout signoff checklist</h2><table><tr><th>Check</th><th>Result</th><th>Evidence</th></tr>"
                  + "".join(f"<tr><td>{html.escape(c)}</td><td>{_pill('ok' if ok else 'open')}</td><td><small>{html.escape(str(ev))}</small></td></tr>"
                            for c, ok, ev in checks) + "</table>") if checks else ""
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>{rec['design']} {rec['id']}</title><style>{CSS}</style></head>
<body><header><h1>{rec['design']} &middot; {rec['id']} {_pill(rec.get('status'))}</h1>
<p><a href="../../index.html">All runs</a> &middot; floorplan {m.get('pnr', {}).get('floorplan', '?')} &middot; knobs {knobs}
{f'&middot; <a href="{gds.name}">GDS</a>' if gds.exists() else ''}
{f'&middot; <a href="{tgz.name}">tapeout package</a> &middot; <a href="DATASHEET.md">datasheet</a>' if tgz.exists() else ''}</p></header><main>
<div class="grid"><div class="card"><h2 style="margin-top:0">Layout</h2>
{'<img class="layout" src="layout.png" alt="layout">' if has_png else '<small>No layout image.</small>'}</div>
<div class="card"><h2 style="margin-top:0">IR drop map (VPWR)</h2>{ir}</div></div>
{check_html}
{seg_html}
<h2>Flow steps</h2><table><tr><th>Step</th><th>Iter</th><th>Result</th><th>Details</th></tr>{steps}</table>
</main><script>function show(s,b){{document.querySelectorAll('.seg').forEach(e=>e.classList.remove('on'));
document.querySelectorAll('.tabs button').forEach(e=>e.classList.remove('on'));document.getElementById('seg-'+s).classList.add('on');b.classList.add('on');}}</script>
</body></html>"""
    (out / "index.html").write_text(page)


def build(runs_root: Path, site: Path) -> Path:
    site.mkdir(parents=True, exist_ok=True)
    recs = []
    for rj in sorted(runs_root.glob("*/*/run.json")):
        rec = json.loads(rj.read_text())
        _run_page(rec, rj.parent, site / rec["design"] / rec["id"])
        recs.append(rec)
    rows = ""
    for r in sorted(recs, key=lambda r: r["id"], reverse=True):
        m = r.get("metrics", {})
        p, so, c = m.get("pnr", {}), m.get("signoff", {}), m.get("coverage", {})
        kp = {x["name"]: x["value"] for x in (r.get("kpis") or {}).get("segments", {}).get("ai_accelerator", [])}
        die = (p.get("die_w_um") or 0) * (p.get("die_h_um") or 0)
        rows += (f"<tr><td><a href='{r['design']}/{r['id']}/index.html'>{r['design']}</a></td><td>{r['id']}</td>"
                 f"<td>{_pill(r.get('status'))}</td><td>{r.get('rtl_iterations', '&mdash;')}</td><td>{p.get('floorplan', '&mdash;')}</td>"
                 f"<td class='num'>{_fmt((r.get('knobs') or {}).get('core_utilization'))}</td>"
                 f"<td class='num'>{_fmt(die / 1e6 if die else None)}</td><td class='num'>{_fmt(so.get('wns_ns'), 3)}</td>"
                 f"<td class='num'>{_fmt(so.get('power_total_w') * 1e3 if so.get('power_total_w') else None)}</td>"
                 f"<td class='num'>{_fmt(so.get('ir_drop_worst_pct_vdd'))}</td><td class='num'>{_fmt(c.get('total_pct'))}</td><td class='num'>{_fmt(m.get('dft', {}).get('coverage_pct'))}</td>"
                 f"<td class='num'>{_fmt(m.get('drc', {}).get('drc_violations'))}</td><td>{_fmt(m.get('lvs', {}).get('verdict'))}</td>"
                 f"<td class='num'>{_fmt(kp.get('TOPS per watt'))}</td></tr>")
    index = f"""<!doctype html><html><head><meta charset="utf-8"><title>GPT-Silicon runs</title><style>{CSS}</style></head>
<body><header><h1>GPT-Silicon &middot; design runs</h1><p>Every run from spec or RTL to GDS on open-source tools. Compare floorplans,
power, IR drop, coverage and product KPIs side by side.</p></header><main>
<table><tr><th>Design</th><th>Run</th><th>Status</th><th>RTL iters</th><th>Floorplan</th><th>Util</th><th>Die mm2</th>
<th>WNS ns</th><th>Power mW</th><th>IR % VDD</th><th>Coverage %</th><th>Fault cov %</th><th>DRC</th><th>LVS</th><th>TOPS/W (est.)</th></tr>{rows}</table>
</main></body></html>"""
    (site / "index.html").write_text(index)
    print(f"dashboard: {site / 'index.html'} ({len(recs)} runs)")
    return site / "index.html"
