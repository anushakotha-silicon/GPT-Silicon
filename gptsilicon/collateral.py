"""Tapeout collateral: everything a shuttle, an integrator or a test house needs.

Builds runs/<design>/<run>/tapeout/ with the layout and its views, signoff
reports, test patterns, a datasheet, a signoff checklist and a SHA-256 manifest,
and a .tar.gz of the whole folder.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
from pathlib import Path

LAYOUT = [("gds", "{top}.gds", "Final layout, GDSII (Magic stream-out with SKY130 cell GDS)"),
          ("lef", "{top}.lef", "Abstract LEF for integrating the block as a macro"),
          ("def", "{top}.def", "Placed and routed DEF")]
NETLISTS = [("netlist", "{top}.pnr.v", "Post-route gate-level netlist"),
            ("netlist", "{top}.pnr_pwr.v", "Post-route netlist with power pins (used for LVS)"),
            ("netlist", "{top}.ext.spice", "SPICE netlist extracted from layout")]
TIMING = [("timing", "{top}.sdc", "Timing constraints"),
          ("timing", "{top}.spef", "Post-route parasitics (OpenRCX)"),
          ("timing", "{top}.sdf", "Post-route delays for timing simulation"),
          ("timing", "{top}.lib", "Liberty timing model of the block"),
          ("timing", "timing_max.rpt", "Setup timing report"),
          ("timing", "timing_min.rpt", "Hold timing report")]
REPORTS = [("signoff", "magic_drc.rpt", "Magic DRC by rule"),
           ("signoff", "lvs.rpt", "Netgen LVS report"),
           ("signoff", "power.rpt", "Power report (gate-level VCD activity)"),
           ("signoff", "ir_VPWR.csv", "Static IR drop per instance, VPWR"),
           ("signoff", "ir_VGND.csv", "Static IR drop per instance, VGND"),
           ("signoff", "em_VPWR.csv", "PDN segment currents, VPWR"),
           ("signoff", "em_VGND.csv", "PDN segment currents, VGND"),
           ("signoff", "synth_stat.rpt", "Synthesis cell statistics")]
DFT = [("dft", "scan_chain.json", "Scan chain order (flop instance, D and Q nets)"),
       ("dft", "atpg_patterns.json", "Stuck-at test patterns and expected responses"),
       ("dft", "atpg_report.json", "Fault coverage and undetected faults"),
       ("dft", "scan_tb.v", "Scan pattern testbench (verified on the routed netlist)")]


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _r(x, n=3):
    return round(x, n) if isinstance(x, (int, float)) else x


def checklist(rec: dict) -> list[tuple[str, bool, str]]:
    m = rec["metrics"]
    so, pnr = m.get("signoff", {}), m.get("pnr", {})
    dft = m.get("dft", {})
    return [
        ("RTL simulation passes", any(s["step"] == "simulate" and s["result"].get("ok") for s in rec["steps"]), "Icarus"),
        ("Code coverage >= 90%", (m.get("coverage", {}).get("total_pct") or 0) >= 90, f"{m.get('coverage', {}).get('total_pct')}%"),
        ("Gate-level functional sim passes", m.get("gate_sim", {}).get("ok", False), "routed netlist, unit delay"),
        ("Setup timing met", (so.get("wns_ns") or -1) >= 0, f"WNS {_r(so.get('wns_ns'))} ns"),
        ("Hold timing met", (so.get("hold_wns_ns") or -1) >= 0, f"hold WNS {_r(so.get('hold_wns_ns'))} ns"),
        ("Routing DRC clean", pnr.get("route_drc_violations") == 0, "OpenROAD detailed router"),
        ("Magic DRC clean", m.get("drc", {}).get("drc_violations") == 0, "full deck"),
        ("LVS clean", m.get("lvs", {}).get("ok", False), m.get("lvs", {}).get("verdict", "")),
        ("IR drop < 5% VDD", (so.get("ir_drop_worst_pct_vdd") if so.get("ir_drop_worst_pct_vdd") is not None else 99) < 5,
         f"{so.get('ir_drop_worst_pct_vdd')}%"),
        ("Scan chain inserted", (dft.get("flops") or 0) > 0, f"{dft.get('chain_length')} flops"),
        ("Stuck-at fault coverage >= 95%", (dft.get("coverage_pct") or 0) >= 95, f"{dft.get('coverage_pct')}%"),
        ("Scan patterns pass on routed netlist", m.get("scan_sim", {}).get("ok", False), f"{dft.get('pattern_count')} patterns"),
        ("Antenna check", False, "not run yet (milestone M2)"),
        ("Density / fill check", False, "not run yet (milestone M2)"),
        ("Multi-corner timing (ss/ff)", False, "typical corner only (milestone M2)"),
    ]


def datasheet(rec: dict) -> str:
    spec, m = rec["spec"], rec["metrics"]
    pnr, so, dft = m.get("pnr", {}), m.get("signoff", {}), m.get("dft", {})
    pins = "\n".join(f"| {p['name']} | {p['dir']} | {p['width']} | {p['desc']} |" for p in spec.get("interface", []))
    pins += "\n| scan_en | in | 1 | scan shift enable (DFT) |\n| scan_in | in | 1 | scan chain input (DFT) |" \
            "\n| scan_out | out | 1 | scan chain output (DFT) |" if dft.get("flops") else ""
    fmax = next((k["value"] for k in rec.get("kpis", {}).get("common", []) if k["name"] == "Fmax (setup)"), None)
    return f"""# {spec['name']} datasheet

{spec.get('summary', '').strip()}

Run `{rec['id']}`: {sum(ok for _, ok, _ in checklist(rec))} of {len(checklist(rec))} signoff checks pass (see SIGNOFF_CHECKLIST.md). Process {spec.get('pdk')} / {spec.get('std_cell_library')}.

| Parameter | Value |
| --- | --- |
| Die size | {pnr.get('die_w_um', 0):.2f} x {pnr.get('die_h_um', 0):.2f} um |
| Standard-cell area | {pnr.get('cell_area_um2')} um2 ({pnr.get('utilization_pct')}% core utilisation) |
| Target clock | {1000 / spec['targets']['clock_period_ns']:.1f} MHz |
| Fmax (typical corner) | {fmax} MHz |
| Setup / hold WNS | {_r(so.get('wns_ns'))} / {_r(so.get('hold_wns_ns'))} ns |
| Power at target clock | {so.get('power_total_w')} W ({so.get('activity_source')} activity) |
| Leakage | {so.get('power_leakage_w')} W |
| Worst static IR drop | {so.get('ir_drop_worst_pct_vdd')}% of VDD |
| Supply | VPWR {spec['targets'].get('vdd', 1.8)} V, VGND 0 V (met4 pins) |
| Scan | {dft.get('chain_length', 0)} flops in 1 chain, {dft.get('pattern_count')} patterns, {dft.get('coverage_pct')}% stuck-at coverage |

## Pins

| Pin | Dir | Width | Description |
| --- | --- | --- | --- |
{pins}
"""


def package(rec: dict, run_dir: Path) -> dict:
    top = rec["design"]
    pd, out = run_dir / "pd", run_dir / "tapeout"
    if out.exists():
        shutil.rmtree(out)
    entries, missing = [], []
    for group, pattern, desc in LAYOUT + NETLISTS + TIMING + REPORTS + DFT:
        name = pattern.format(top=top)
        src = pd / name if (pd / name).exists() else run_dir / "dft" / name
        if not src.exists():
            missing.append(name)
            continue
        dst = out / group / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
        entries.append({"file": f"{group}/{name}", "bytes": dst.stat().st_size, "sha256": _sha(dst), "what": desc})
    (out / "rtl").mkdir(parents=True, exist_ok=True)
    for f in (run_dir / "rtl" / f"{top}.v", run_dir / "rtl" / "tb.v", run_dir / "spec.yaml"):
        if f.exists():
            shutil.copy(f, out / "rtl" / f.name)
            entries.append({"file": f"rtl/{f.name}", "bytes": f.stat().st_size, "sha256": _sha(f), "what": "source"})
    checks = checklist(rec)
    (out / "DATASHEET.md").write_text(datasheet(rec))
    (out / "SIGNOFF_CHECKLIST.md").write_text(
        f"# Signoff checklist: {top} ({rec['id']})\n\n| Check | Result | Evidence |\n| --- | --- | --- |\n"
        + "\n".join(f"| {c} | {'PASS' if ok else 'OPEN'} | {ev} |" for c, ok, ev in checks) + "\n")
    (out / "MANIFEST.json").write_text(json.dumps({"design": top, "run": rec["id"], "files": entries,
                                                   "missing": missing}, indent=2))
    (out / "SHA256SUMS").write_text("".join(f"{e['sha256']}  {e['file']}\n" for e in entries))
    tgz = run_dir / f"{top}_{rec['id']}_tapeout.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        t.add(out, arcname=f"{top}_tapeout")
    passed = sum(ok for _, ok, _ in checks)
    return {"ok": not missing, "files": len(entries), "missing": missing, "checks_passed": passed,
            "checks_total": len(checks), "open_checks": [c for c, ok, _ in checks if not ok],
            "archive": str(tgz), "archive_bytes": tgz.stat().st_size}
