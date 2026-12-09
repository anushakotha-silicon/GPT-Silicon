"""Wrappers around open-source EDA tools.

Each function runs one tool, keeps the full log on disk, and returns a small
dict (`ok`, key metrics, first errors) that an agent can reason about.
Tools are the source of truth: agents never decide pass/fail themselves.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .config import FLOW_DIR, PDK, tool


def _run(cmd: list[str], log: Path, cwd: Path, env: dict | None = None, timeout: int = 3600) -> tuple[int, str]:
    full_env = {**os.environ, **(env or {})}
    p = subprocess.run(cmd, cwd=cwd, env=full_env, capture_output=True, text=True, timeout=timeout)
    out = p.stdout + p.stderr
    log.write_text(f"$ {' '.join(cmd)}\n{out}")
    return p.returncode, out


def _first(lines: str, pattern: str, n: int = 8) -> list[str]:
    return [l.strip() for l in lines.splitlines() if re.search(pattern, l)][:n]


# ---------------------------------------------------------------- front end
def lint(rtl: Path, top: str, work: Path) -> dict:
    rc, out = _run([tool("verilator"), "--lint-only", "-Wall", "-Wno-DECLFILENAME",
                    "-Wno-UNUSEDSIGNAL", "--top-module", top, str(rtl)],
                   work / "lint.log", work)
    errors = _first(out, r"%Error")
    warnings = _first(out, r"%Warning")
    return {"ok": rc == 0 and not errors, "errors": errors, "warnings": warnings}


def simulate(sources: list[Path], work: Path, name: str = "sim") -> dict:
    vvp = work / f"{name}.vvp"
    rc, out = _run([tool("iverilog"), "-g2012", "-o", str(vvp), *map(str, sources)],
                   work / f"{name}_compile.log", work)
    if rc != 0:
        return {"ok": False, "stage": "compile", "errors": _first(out, r"error|Error", 10)}
    rc, out = _run([tool("vvp"), "-n", str(vvp)], work / f"{name}.log", work, timeout=600)
    passed = "TEST PASSED" in out
    return {"ok": passed, "stage": "run",
            "summary": _first(out, r"TEST (PASSED|FAILED)", 1),
            "mismatches": _first(out, r"MISMATCH", 5)}


# ---------------------------------------------------------------- synthesis
def synthesize(rtl: Path, top: str, sdc_period_ns: float, pdk: PDK, work: Path) -> dict:
    netlist = work / f"{top}.synth.v"
    dont_use = [c.strip() for c in pdk.no_synth_cells.read_text().split() if c.strip()]
    dont_use_args = " ".join(f"-dont_use {c}" for c in dont_use)
    script = work / "synth.ys"
    script.write_text(f"""
read_liberty -lib {pdk.liberty}
read_verilog -sv {rtl}
synth -top {top} -flatten
dfflibmap -liberty {pdk.liberty} {dont_use_args}
abc -D {int(sdc_period_ns * 1000)} -liberty {pdk.liberty} {dont_use_args}
opt_clean -purge
hilomap -hicell sky130_fd_sc_hd__conb_1 HI -locell sky130_fd_sc_hd__conb_1 LO
setundef -zero
splitnets
insbuf -buf sky130_fd_sc_hd__buf_2 A X
opt_clean -purge
tee -o {work}/synth_stat.rpt stat -liberty {pdk.liberty}
check -assert
write_verilog -noattr -noexpr -nohex -nodec {netlist}
""")
    rc, out = _run([tool("yosys"), "-q", "-s", str(script)], work / "synth.log", work)
    stat = (work / "synth_stat.rpt").read_text() if (work / "synth_stat.rpt").exists() else ""
    cells = re.search(r"Number of cells:\s+(\d+)", stat)
    area = re.search(r"Chip area for module.*?:\s+([\d.]+)", stat)
    latches = len(re.findall(r"dlxtp|dlxbp|dlxtn|_dlx", stat))
    return {"ok": rc == 0 and netlist.exists(), "netlist": str(netlist),
            "cells": int(cells.group(1)) if cells else None,
            "area_um2": float(area.group(1)) if area else None,
            "latches": latches, "errors": _first(out, r"ERROR|Error", 5)}


def write_sdc(top: str, period_ns: float, work: Path) -> Path:
    sdc = work / f"{top}.sdc"
    sdc.write_text(f"""create_clock -name clk -period {period_ns} [get_ports clk]
set_input_delay  [expr {period_ns} * 0.2] -clock clk [delete_from_list [all_inputs] [get_ports clk]]
set_output_delay [expr {period_ns} * 0.2] -clock clk [all_outputs]
set_load 0.033 [all_outputs]
set_driving_cell -lib_cell sky130_fd_sc_hd__inv_2 -pin Y [delete_from_list [all_inputs] [get_ports clk]]
set_clock_uncertainty 0.25 [get_clocks clk]
""")
    return sdc


# ---------------------------------------------------------------- back end
def _tracks_tcl(pdk: PDK, work: Path) -> Path:
    tracks: dict[str, dict[str, tuple[str, str]]] = {}
    for line in pdk.tracks_info.read_text().split("\n"):
        parts = line.split()
        if len(parts) == 4:
            tracks.setdefault(parts[0], {})[parts[1]] = (parts[2], parts[3])
    lines = [f"make_tracks {layer} -x_offset {d['X'][0]} -x_pitch {d['X'][1]} "
             f"-y_offset {d['Y'][0]} -y_pitch {d['Y'][1]}" for layer, d in tracks.items()]
    f = work / "tracks.tcl"
    f.write_text("\n".join(lines) + "\n")
    return f


def floorplan_only(src: Path, dst: Path) -> Path:
    """Strip COMPONENTS and NETS from a floorplan DEF so only die, rows, tracks and
    pins remain. That makes it reusable by any netlist with the same ports."""
    out, skip = [], None
    for line in src.read_text().splitlines():
        head = line.split()[:1]
        if skip is None and head and head[0] in ("COMPONENTS", "NETS", "SPECIALNETS"):
            skip = head[0]
            continue
        if skip is not None:
            if line.startswith(f"END {skip}"):
                skip = None
            continue
        out.append(line)
    dst.write_text("\n".join(out) + "\n")
    return dst


def place_and_route(netlist: Path, sdc: Path, top: str, knobs: dict, pdk: PDK, work: Path) -> dict:
    env = {
        "TOP": top, "OUT_DIR": str(work), "NETLIST": str(netlist), "SDC": str(sdc),
        "TECH_LEF": str(pdk.tech_lef), "CELL_LEF": str(pdk.cell_lef), "LIB": str(pdk.liberty),
        "TRACKS_TCL": str(_tracks_tcl(pdk, work)),
        "RCX_RULES": str(pdk.tech / "openlane" / f"rules.openrcx.{pdk.name}.nom.magic"),
        "CORE_UTIL": str(knobs.get("core_utilization", 0.45)),
        "PL_DENSITY": str(knobs.get("placement_density", 0.6)),
        "ASPECT": str(knobs.get("aspect_ratio", 1.0)),
        "CORE_MARGIN": str(knobs.get("core_margin_um", 10)),
        "TOP_ROUTE_LAYER": str(knobs.get("top_routing_layer", "met5")),
        "FLOORPLAN_DEF": str(floorplan_only(Path(knobs["floorplan_def"]), work / "floorplan_in.def"))
                         if knobs.get("floorplan_def") else "",
    }
    rc, out = _run([tool("openroad"), "-no_init", "-exit", str(FLOW_DIR / "pnr.tcl")],
                   work / "pnr.log", work, env)
    m = dict(re.findall(r"GPTS_METRIC (\w+) (\S+)", out))
    area = re.search(r"Design area ([\d.]+) u\^2 (\d+)% utilization", out)
    power = re.search(r"^Total\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", out, re.M)
    route_drc = 0
    rpt = work / "route_drc.rpt"
    if rpt.exists():
        route_drc = len(re.findall(r"violation type", rpt.read_text()))
    defp = work / f"{top}.def"
    return {
        "ok": rc == 0 and defp.exists(),
        "wns_ns": float(m["wns"]) if "wns" in m else None,
        "tns_ns": float(m["tns"]) if "tns" in m else None,
        "hold_wns_ns": float(m["hold_wns"]) if "hold_wns" in m else None,
        "cell_area_um2": float(area.group(1)) if area else None,
        "utilization_pct": int(area.group(2)) if area else None,
        "power_w": float(power.group(4)) if power else None,
        "route_drc_violations": route_drc,
        "floorplan": m.get("floorplan"),
        "floorplan_def": str(work / f"{top}.floorplan.def"),
        "die_w_um": float(m["die_w_um"]) if "die_w_um" in m else None,
        "die_h_um": float(m["die_h_um"]) if "die_h_um" in m else None,
        "errors": _first(out, r"\[ERROR", 5),
    }


def gds_and_drc(top: str, pdk: PDK, work: Path) -> dict:
    env = {"TOP": top, "OUT_DIR": str(work), "CELL_GDS": str(pdk.cell_gds), "PDK_ROOT": str(pdk.root),
           "TECH_LEF_MAGIC": str(pdk.tech_lef)}
    rc, out = _run([tool("magic"), "-dnull", "-noconsole", "-rcfile", str(pdk.magicrc),
                    str(FLOW_DIR / "gds_drc.tcl")], work / "magic.log", work, env)
    m = dict(re.findall(r"GPTS_METRIC (\w+) (\S+)", out))
    gds = work / f"{top}.gds"
    return {"ok": gds.exists() and m.get("drc_count") == "0",
            "gds": str(gds) if gds.exists() else None,
            "gds_bytes": gds.stat().st_size if gds.exists() else 0,
            "drc_violations": int(m["drc_count"]) if "drc_count" in m else None,
            "rules": [l.strip() for l in (work / "magic_drc.rpt").read_text().splitlines() if l.strip()][:8]
            if (work / "magic_drc.rpt").exists() else [],
            "errors": _first(out, r"Error|error", 5)}


def lvs(top: str, pdk: PDK, work: Path) -> dict:
    script = work / "lvs.tcl"
    script.write_text(f"""
set layout [readnet spice {work}/{top}.ext.spice]
set source [readnet spice {pdk.cell_spice}]
readnet verilog {work}/{top}.pnr_pwr.v $source
lvs "$layout {top}" "$source {top}" {pdk.netgen_setup} {work}/lvs.rpt -json
""")
    rc, out = _run([tool("netgen"), "-batch", "source", str(script)], work / "lvs.log", work)
    rpt = (work / "lvs.rpt").read_text() if (work / "lvs.rpt").exists() else ""
    final = re.search(r"Final result:\s*(.*)", rpt)
    verdict = final.group(1).strip() if final else "no result"
    ok = verdict.startswith("Circuits match uniquely")
    pins = _first(rpt.split("Subcircuit pins:")[-1], r"Mismatch|no matching", 6) if not ok else []
    return {"ok": ok, "verdict": verdict, "pin_mismatches": pins}


# ---------------------------------------------------------------- coverage
def coverage(dut: Path, tb: Path, top: str, work: Path) -> dict:
    """Line + toggle + branch coverage of the DUT with Verilator."""
    cov = work / "cov"
    cov.mkdir(exist_ok=True)
    rc, out = _run([tool("verilator"), "--binary", "--timing", "--coverage", "-Wno-fatal",
                    "-Wno-lint", "-Wno-style", "--top-module", "tb", "-Mdir", str(cov / "obj"),
                    "-o", "simcov", str(tb), str(dut)], work / "cov_build.log", cov)
    if rc != 0:
        return {"ok": False, "errors": _first(out, r"%Error", 5)}
    rc, out = _run([str(cov / "obj" / "simcov")], work / "cov_run.log", cov)
    dat = cov / "coverage.dat"
    if not dat.exists():
        return {"ok": False, "errors": ["no coverage.dat"]}
    per: dict[str, list[int]] = {}
    for line in dat.read_text(errors="replace").splitlines():
        if not line.startswith("C '"):
            continue
        key, count = line[3:].rsplit("' ", 1)
        fields = dict(f.split("\x02", 1) for f in key.split("\x01") if "\x02" in f)
        if Path(fields.get("f", "")).name != dut.name:
            continue
        kind = fields.get("t") or fields.get("page", "other").split("/")[0].replace("v_", "")
        hit = per.setdefault(kind, [0, 0])
        hit[1] += 1
        hit[0] += int(count) > 0
    pct = {k: round(100.0 * h / n, 1) for k, (h, n) in per.items() if n}
    total_h = sum(h for h, _ in per.values()); total_n = sum(n for _, n in per.values())
    return {"ok": True, "by_type_pct": pct, "points": total_n,
            "total_pct": round(100.0 * total_h / total_n, 1) if total_n else None,
            "passed": "TEST PASSED" in out}


# ---------------------------------------------------------------- gate-level sim
def gate_sim(netlist: Path, tb: Path, pdk: PDK, work: Path, extra: list[Path] | None = None,
             name: str = "gl", passed: str = "TEST PASSED") -> dict:
    gl = work / name
    gl.mkdir(exist_ok=True)
    v = pdk.cell_verilog
    rc, out = _run([tool("iverilog"), "-g2012", "-DFUNCTIONAL", "-DUNIT_DELAY=#1", "-o", str(gl / "gl.vvp"),
                    str(v / "primitives.v"), str(v / f"{pdk.lib_name}.v"), str(netlist), str(tb),
                    *map(str, extra or [])], work / f"{name}_compile.log", gl)
    if rc != 0:
        return {"ok": False, "errors": _first(out, r"error", 5)}
    rc, out = _run([tool("vvp"), "-n", str(gl / "gl.vvp")], work / f"{name}_sim.log", gl, timeout=3600)
    vcd = gl / "tb.vcd"
    return {"ok": passed in out and "FAILED" not in out, "vcd": str(vcd) if vcd.exists() else None,
            "summary": _first(out, r"TEST (PASSED|FAILED)", 1), "mismatches": _first(out, r"MISMATCH", 5)}


# ---------------------------------------------------------------- signoff analysis
def signoff_analysis(top: str, sdc: Path, vcd: str | None, vdd: float, pdk: PDK, work: Path) -> dict:
    env = {"TOP": top, "OUT_DIR": str(work), "SDC": str(sdc), "VDD": str(vdd),
           "TECH_LEF": str(pdk.tech_lef), "CELL_LEF": str(pdk.cell_lef), "LIB": str(pdk.liberty),
           "VCD": vcd or "", "VCD_SCOPE": "tb/dut"}
    rc, out = _run([tool("openroad"), "-no_init", "-exit", str(FLOW_DIR / "signoff.tcl")],
                   work / "signoff.log", work, env)
    m = dict(re.findall(r"GPTS_METRIC (\w+) (\S+)", out))
    ir = [float(x) for x in re.findall(r"Worstcase IR drop:\s*(\S+)", out)]
    em = [float(x) for x in re.findall(r"Maximum current:\s*(\S+)", out)]
    f = lambda k: float(m[k]) if k in m else None
    worst_ir = max(ir) if ir else None
    return {
        "ok": rc == 0 and len(ir) == 2,
        "activity_source": m.get("activity_source"),
        "power_total_w": f("power_total_w"), "power_switching_w": f("power_switching_w"),
        "power_internal_w": f("power_internal_w"), "power_leakage_w": f("power_leakage_w"),
        "wns_ns": f("wns"), "hold_wns_ns": f("hold_wns"),
        "ir_drop_vpwr_v": ir[0] if ir else None, "ir_drop_vgnd_v": ir[1] if len(ir) > 1 else None,
        "ir_drop_worst_pct_vdd": round(100 * worst_ir / vdd, 3) if worst_ir is not None else None,
        "em_max_current_a": max(em) if em else None,
        "ir_map_csv": str(work / "ir_VPWR.csv"),
        "errors": _first(out, r"\[ERROR", 5),
    }
