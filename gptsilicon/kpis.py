"""Product KPIs by market segment.

Turns the measured block metrics (frequency, area, power, IR, coverage) into the
numbers each segment is judged on. Every KPI carries a `basis`:
  measured  - read straight from a tool report for this block
  estimated - computed from measured numbers plus the assumptions shown
  needs     - cannot be computed yet; says what input or flow step is missing
Assumptions come from the spec's `product:` section; defaults are placeholders
and are labelled as such in the dashboard.
"""
from __future__ import annotations

import math

SEGMENTS = ["ai_accelerator", "gpu", "cpu", "server", "soc", "automotive"]

DEFAULT_ASSUMPTIONS = {
    # silicon cost model (placeholders; replace with your foundry quote)
    "wafer_cost_usd": 3000.0,          # 200 mm SKY130 MPW-class wafer, guess
    "wafer_diameter_mm": 200.0,
    "defect_density_per_cm2": 0.1,
    "packaging_test_usd_per_die": 2.0,
    # how the measured block scales into a product
    "instances": 1,                    # copies of this block on the die
    "uncore_area_factor": 1.6,         # die area = instances * block area * factor
    "uncore_power_factor": 1.3,
    "ops_per_cycle_per_instance": 2,   # a MAC = multiply + add
    "sustained_utilization": 0.5,
    # AI inference
    "model_params_billion": 1.0,       # tokens/s assumes decode, 2 ops per param per token
    # CPU
    "ipc": 1.0,
    # server / datacenter
    "chips_per_server": 8,
    "server_overhead_w": 400.0,
    "pue": 1.3,
    "electricity_usd_per_kwh": 0.10,
    "lifetime_years": 4,
    "server_capex_usd": 20000.0,
    # automotive
    "mission_temp_c": 125,
}


def _kpi(name, value, unit, basis, note=""):
    return {"name": name, "value": value, "unit": unit, "basis": basis, "note": note}


def dies_per_wafer(die_mm2: float, wafer_d_mm: float) -> float:
    r = wafer_d_mm / 2
    return max(0.0, math.pi * r * r / die_mm2 - math.pi * wafer_d_mm / math.sqrt(2 * die_mm2))


def compute(metrics: dict, spec: dict) -> dict:
    prod = spec.get("product", {}) or {}
    a = {**DEFAULT_ASSUMPTIONS, **(prod.get("assumptions") or {})}
    user_keys = set((prod.get("assumptions") or {}).keys())
    period = spec["targets"]["clock_period_ns"]
    vdd = spec.get("targets", {}).get("vdd", 1.8)

    pnr, so, syn, cov = (metrics.get(k) or {} for k in ("pnr", "signoff", "synth", "coverage"))
    wns = so.get("wns_ns", pnr.get("wns_ns"))
    fmax_mhz = 1000.0 / (period - wns) if wns is not None and period - wns > 0 else None
    f_hz = 1e9 / period                                  # we run at the target clock
    die_block_mm2 = ((pnr.get("die_w_um") or 0) * (pnr.get("die_h_um") or 0)) / 1e6
    p_block = so.get("power_total_w") or pnr.get("power_w")

    # ---- scale the block into a product (estimated)
    n = a["instances"]
    die_mm2 = die_block_mm2 * n * a["uncore_area_factor"]
    chip_w = (p_block or 0) * n * a["uncore_power_factor"]
    yield_ = math.exp(-a["defect_density_per_cm2"] * die_mm2 / 100.0) if die_mm2 else None
    dpw = dies_per_wafer(die_mm2, a["wafer_diameter_mm"]) if die_mm2 else 0
    die_cost = (a["wafer_cost_usd"] / (dpw * yield_) + a["packaging_test_usd_per_die"]) if dpw and yield_ else None
    ops = a["ops_per_cycle_per_instance"] * n * f_hz * a["sustained_utilization"]

    common = [
        _kpi("Clock target", round(f_hz / 1e6, 1), "MHz", "measured", "from spec"),
        _kpi("Fmax (setup)", round(fmax_mhz, 1) if fmax_mhz else None, "MHz", "measured", "1 / (period - WNS), post-route RC"),
        _kpi("Setup WNS", round(wns, 3) if wns is not None else None, "ns", "measured"),
        _kpi("Hold WNS", round(so.get("hold_wns_ns"), 3) if so.get("hold_wns_ns") is not None else None, "ns", "measured"),
        _kpi("Block die area", round(die_block_mm2, 4), "mm2", "measured"),
        _kpi("Std-cell area", pnr.get("cell_area_um2"), "um2", "measured"),
        _kpi("Block power", p_block, "W", "measured", f"activity: {so.get('activity_source', 'default')}"),
        _kpi("Leakage share", round(100 * so["power_leakage_w"] / p_block, 4) if so.get("power_leakage_w") and p_block else None, "%", "measured"),
        _kpi("Worst IR drop", so.get("ir_drop_worst_pct_vdd"), "% of VDD", "measured", "OpenROAD PSM, static"),
        _kpi("Max PDN segment current (EM)", so.get("em_max_current_a"), "A", "measured", "limit check needs PDK EM rules"),
        _kpi("Code coverage (line+toggle)", cov.get("total_pct"), "%", "measured", str(cov.get("by_type_pct", ""))),
        _kpi("Stuck-at fault coverage", metrics.get("dft", {}).get("coverage_pct"), "%", "measured",
             f"{metrics.get('dft', {}).get('pattern_count')} scan patterns, full scan"),
        _kpi("DRC violations", metrics.get("drc", {}).get("drc_violations"), "", "measured", "Magic full deck"),
        _kpi("LVS", metrics.get("lvs", {}).get("verdict"), "", "measured", "Netgen"),
        _kpi("Die cost (scaled product)", round(die_cost, 2) if die_cost else None, "USD", "estimated",
             f"{n} instances, Poisson yield {round(100 * yield_, 1) if yield_ else '?'}%"),
    ]

    tops = ops / 1e12
    perf_w = ops / chip_w if chip_w else None
    seg = {}
    seg["ai_accelerator"] = [
        _kpi("Sustained TOPS", round(tops, 6), "TOPS", "estimated", "ops/cycle x instances x f x utilisation"),
        _kpi("TOPS per watt", round(perf_w / 1e12, 4) if perf_w else None, "TOPS/W", "estimated"),
        _kpi("TOPS per mm2", round(tops / die_mm2, 6) if die_mm2 else None, "TOPS/mm2", "estimated"),
        _kpi("TOPS per dollar", round(tops / die_cost, 8) if die_cost else None, "TOPS/USD", "estimated", "silicon cost only"),
        _kpi("Decode tokens per second", round(ops / (2e9 * a["model_params_billion"]), 3), "tok/s", "estimated",
             f"{a['model_params_billion']}B params, compute-bound; memory bandwidth not modelled"),
        _kpi("Tokens per joule", round(ops / (2e9 * a["model_params_billion"]) / chip_w, 3) if chip_w else None, "tok/J", "estimated"),
        _kpi("Tokens per second per MW (facility)", round(ops / (2e9 * a["model_params_billion"]) / (chip_w * a["pue"]) * 1e6, 1) if chip_w else None,
             "tok/s/MW", "estimated", f"chip power x PUE {a['pue']}"),
        _kpi("Memory bandwidth per TOPS", None, "GB/s/TOPS", "needs", "SRAM/HBM macros and a memory model"),
    ]
    seg["gpu"] = [
        _kpi("Peak INT8-equivalent throughput", round(tops, 6), "TOPS", "estimated"),
        _kpi("Perf per watt", round(perf_w / 1e9, 3) if perf_w else None, "GOPS/W", "estimated"),
        _kpi("Perf per mm2", round(ops / 1e9 / die_mm2, 3) if die_mm2 else None, "GOPS/mm2", "estimated"),
        _kpi("Perf per dollar", round(ops / 1e9 / die_cost, 3) if die_cost else None, "GOPS/USD", "estimated"),
        _kpi("FP32/FP16 TFLOPS", None, "TFLOPS", "needs", "floating-point datapath in RTL"),
    ]
    seg["cpu"] = [
        _kpi("Single-thread MIPS", round(a["ipc"] * f_hz / 1e6, 1), "MIPS", "estimated", f"IPC {a['ipc']} (assumed)"),
        _kpi("MIPS per watt", round(a["ipc"] * f_hz / 1e6 / chip_w, 1) if chip_w else None, "MIPS/W", "estimated"),
        _kpi("Core area", round(die_block_mm2, 4), "mm2", "measured"),
        _kpi("SPECint / CoreMark", None, "", "needs", "a CPU core and benchmark run in simulation"),
    ]
    yearly_kwh = (chip_w * a["chips_per_server"] + a["server_overhead_w"]) * a["pue"] * 24 * 365 / 1000
    tco = a["server_capex_usd"] + (die_cost or 0) * a["chips_per_server"] + yearly_kwh * a["electricity_usd_per_kwh"] * a["lifetime_years"]
    seg["server"] = [
        _kpi("Server power (wall)", round((chip_w * a["chips_per_server"] + a["server_overhead_w"]) * a["pue"], 1), "W", "estimated"),
        _kpi("Perf per server", round(ops * a["chips_per_server"] / 1e12, 6), "TOPS", "estimated"),
        _kpi("Perf per TCO dollar", round(ops * a["chips_per_server"] / 1e9 / tco, 6), "GOPS/USD", "estimated",
             f"{a['lifetime_years']}-year TCO incl. energy at ${a['electricity_usd_per_kwh']}/kWh"),
        _kpi("Rack density", None, "kW/rack", "needs", "rack and cooling model"),
    ]
    seg["soc"] = [
        _kpi("Active power", p_block, "W", "measured"),
        _kpi("Leakage (standby) power", so.get("power_leakage_w"), "W", "measured", "typical corner, 25 C"),
        _kpi("Energy per operation", round(chip_w / ops * 1e12, 3) if ops and chip_w else None, "pJ/op", "estimated"),
        _kpi("Area", round(die_mm2, 4), "mm2", "estimated"),
        _kpi("Power domains / DVFS", None, "", "needs", "UPF-style power intent (milestone M4)"),
    ]
    seg["automotive"] = [
        _kpi("Timing at hot corner", None, "ns", "needs", f"ss_100C liberty run at {a['mission_temp_c']} C mission profile"),
        _kpi("EM lifetime margin", None, "%", "needs", "PDK EM current limits"),
        _kpi("Fault coverage (stuck-at)", metrics.get("dft", {}).get("coverage_pct"), "%", "measured",
             "automotive usually asks >= 99% stuck-at plus transition faults (not modelled yet)"),
        _kpi("ISO 26262 FMEDA / ASIL", None, "", "needs", "safety analysis; outside the open-source flow today"),
        _kpi("Code coverage", cov.get("total_pct"), "%", "measured"),
    ]
    assumptions = [{"name": k, "value": v, "source": "spec" if k in user_keys else "default (placeholder)"}
                   for k, v in a.items()]
    return {"primary_segment": prod.get("segment", "ai_accelerator"), "common": common,
            "segments": seg, "assumptions": assumptions}
