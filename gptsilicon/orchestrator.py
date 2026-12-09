"""The closed loop: spec -> RTL (rewritten until tools pass) -> layout -> signoff -> KPIs.

Every step writes into runs/<run-id>/ and appends to run.json, so the dashboard
can show and compare any run, and any run can be resumed or replayed.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import yaml

from . import collateral, dft, kpis, tools
from .agents import ArchitectAgent, PDAgent, RTLAgent, VerifAgent
from .config import get_pdk
from .llm import LLM


class Run:
    def __init__(self, out_root: Path, name: str, label: str = ""):
        self.id = time.strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else "")
        self.dir = out_root / name / self.id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.record: dict = {"id": self.id, "design": name, "label": label, "steps": [], "metrics": {}}

    def step(self, name: str, result: dict, **extra) -> None:
        entry = {"step": name, "t": round(time.time(), 1), **extra, "result": result}
        self.record["steps"].append(entry)
        ok = result.get("ok", "")
        print(f"[{self.id}] {name:<14} ok={ok} {json.dumps({k: v for k, v in result.items() if k not in ('ok',)})[:220]}")
        self.save()

    def save(self) -> None:
        (self.dir / "run.json").write_text(json.dumps(self.record, indent=2, default=str))


def run_flow(spec_path: Path, llm: LLM | None, out_root: Path, *, rtl_path: Path | None = None,
             tb_path: Path | None = None, knobs: dict | None = None, floorplan_def: Path | None = None,
             max_rtl_iters: int = 4, max_pd_iters: int = 3, label: str = "") -> dict:
    spec_path, out_root = spec_path.resolve(), out_root.resolve()
    rtl_path = rtl_path.resolve() if rtl_path else None
    tb_path = tb_path.resolve() if tb_path else None
    floorplan_def = floorplan_def.resolve() if floorplan_def else None
    spec = yaml.safe_load(spec_path.read_text())
    top = spec["name"]
    period = spec["targets"]["clock_period_ns"]
    pdk = get_pdk(spec.get("pdk", "sky130A"))
    run = Run(out_root, top, label)
    shutil.copy(spec_path, run.dir / "spec.yaml")
    run.record["spec"] = spec
    rtl_dir, pd_dir = run.dir / "rtl", run.dir / "pd"
    rtl_dir.mkdir(exist_ok=True); pd_dir.mkdir(exist_ok=True)

    # ------------------------------------------------ front end: spec -> verified RTL
    if rtl_path and tb_path:      # exploration mode: reuse frozen RTL + testbench, no LLM calls
        rtl, tb = rtl_dir / f"{top}.v", rtl_dir / "tb.v"
        shutil.copy(rtl_path, rtl); shutil.copy(tb_path, tb)
        run.step("rtl_import", {"ok": True, "rtl": str(rtl_path)})
        lint = tools.lint(rtl, top, rtl_dir); run.step("lint", lint)
        sim = tools.simulate([rtl, tb], rtl_dir); run.step("simulate", sim)
        if not (lint["ok"] and sim["ok"]):
            return _finish(run, "rtl_failed")
    else:
        assert llm is not None, "agent mode needs a model"
        plan = ArchitectAgent(llm).run(spec)
        (run.dir / "microarch.md").write_text(plan)
        run.step("architect", {"ok": True, "chars": len(plan)})
        tb = rtl_dir / "tb.v"
        tb.write_text(VerifAgent(llm).run(spec, plan))
        run.step("testbench", {"ok": True, "lines": tb.read_text().count("\n")})
        rtl_agent, previous, feedback = RTLAgent(llm), None, None
        for i in range(1, max_rtl_iters + 1):
            code = rtl_agent.run(spec, plan, previous, feedback)
            rtl = rtl_dir / f"{top}_v{i}.v"
            rtl.write_text(code)
            lint = tools.lint(rtl, top, rtl_dir); run.step("lint", lint, iteration=i)
            sim = tools.simulate([rtl, tb], rtl_dir, name=f"sim_v{i}") if lint["ok"] else {"ok": False, "skipped": "lint failed"}
            run.step("simulate", sim, iteration=i)
            if lint["ok"] and sim["ok"]:
                break
            previous, feedback = code, json.dumps({"lint": lint, "simulation": sim}, indent=1)
        else:
            return _finish(run, "rtl_not_converged")
        shutil.copy(rtl, rtl_dir / f"{top}.v")
        rtl = rtl_dir / f"{top}.v"
        run.record["rtl_iterations"] = i

    cov = tools.coverage(rtl, tb, top, rtl_dir); run.step("coverage", cov)
    run.record["metrics"]["coverage"] = cov

    # ------------------------------------------------ synthesis
    syn = tools.synthesize(rtl, top, period, pdk, pd_dir); run.step("synthesize", syn)
    run.record["metrics"]["synth"] = syn
    if not syn["ok"]:
        return _finish(run, "synth_failed")
    sdc = tools.write_sdc(top, period, pd_dir)

    # ------------------------------------------------ DFT on the gate-level netlist
    pnr_netlist, scan_on = Path(syn["netlist"]), spec.get("dft", {}).get("scan", True)
    dft_dir = run.dir / "dft"
    dft_dir.mkdir(exist_ok=True)
    if scan_on:
        ins = dft.insert_scan(Path(syn["netlist"]), top, pd_dir / f"{top}.scan.v")
        (dft_dir / "scan_chain.json").write_text(json.dumps(ins["chain"], indent=1))
        model = dft.Model(Path(syn["netlist"]), top, pdk, dft_dir)
        atp = dft.atpg(model)
        exp = dft.expected_responses(model, atp["patterns"])
        (dft_dir / "atpg_patterns.json").write_text(json.dumps(
            [{"load": {str(k): v for k, v in p.items()}, "expect": e} for p, e in zip(atp["patterns"], exp)]))
        dres = {"ok": atp["coverage_pct"] is not None, "flops": ins["flops"], "chain_length": ins["chain_length"],
                "faults": atp["faults"], "detected": atp["detected"], "coverage_pct": atp["coverage_pct"],
                "pattern_count": len(atp["patterns"]), "undetected_count": atp["faults"] - atp["detected"],
                "fault_model": "net stuck-at-0/1, full scan, random patterns with fault dropping"}
        (dft_dir / "atpg_report.json").write_text(json.dumps({**dres, "undetected": atp["undetected"]}, indent=1))
        dft.scan_testbench(model, ins["chain"], atp["patterns"], top, dft_dir / "scan_tb.v")
        pnr_netlist = Path(ins["netlist"])
        run.step("dft_scan_atpg", dres)
        run.record["metrics"]["dft"] = dres

    # ------------------------------------------------ physical design loop
    history: list[dict] = []
    explore = knobs is not None or floorplan_def is not None or llm is None
    for j in range(1, max_pd_iters + 1):
        if explore:
            k = {**PDAgent.DEFAULTS, **(knobs or {}), "reason": "user-specified exploration knobs"}
        else:
            k = PDAgent(llm).run(spec, syn, history)
        if floorplan_def:
            k["floorplan_def"] = str(floorplan_def)
        pnr = tools.place_and_route(pnr_netlist, sdc, top, k, pdk, pd_dir)
        run.step("place_route", pnr, iteration=j, knobs=k)
        history.append({"knobs": k, "result": pnr})
        drc = tools.gds_and_drc(top, pdk, pd_dir) if pnr["ok"] else {"ok": False, "drc_violations": None}
        run.step("gds_drc", drc, iteration=j)
        history[-1]["drc"] = drc
        good = pnr["ok"] and _nonneg(pnr["wns_ns"]) and pnr["route_drc_violations"] == 0 and drc["ok"]
        if good:
            break
        if explore:
            # No model in exploration mode: apply known deterministic fixes, else stop.
            if any("GPL-0302" in e for e in pnr["errors"]):      # density below utilisation
                knobs = {**(knobs or {}), "placement_density": round(k["placement_density"] + 0.1, 2)}
                continue
            rpt = pd_dir / "magic_drc.rpt"
            if pnr["ok"] and rpt.exists() and "minimum area" in rpt.read_text() \
                    and k.get("top_routing_layer", "met5") != "met3":
                # short via-stack jogs on met3: keep signal routing below met4
                knobs = {**(knobs or {}), "top_routing_layer": "met3"}
                continue
            break
    run.record["metrics"]["pnr"] = pnr
    run.record["knobs"] = k
    if not pnr["ok"]:
        return _finish(run, "pnr_failed")

    # ------------------------------------------------ signoff
    tie = [dft.tie_off_file(dft_dir / "scan_tie_off.v")] if scan_on else []
    gl = tools.gate_sim(pd_dir / f"{top}.pnr.v", tb, pdk, pd_dir, extra=tie); run.step("gate_sim", gl)
    run.record["metrics"]["gate_sim"] = gl
    if scan_on:
        ss = tools.gate_sim(pd_dir / f"{top}.pnr.v", dft_dir / "scan_tb.v", pdk, pd_dir, name="scan",
                            passed="SCAN TEST PASSED")
        run.step("scan_patterns", ss); run.record["metrics"]["scan_sim"] = ss
    so = tools.signoff_analysis(top, sdc, gl.get("vcd"), spec["targets"].get("vdd", 1.8), pdk, pd_dir)
    run.step("power_ir_em", so); run.record["metrics"]["signoff"] = so
    run.record["metrics"]["drc"] = drc
    lvs = tools.lvs(top, pdk, pd_dir) if drc.get("gds") else {"ok": False, "verdict": "no GDS"}
    run.step("lvs", lvs); run.record["metrics"]["lvs"] = lvs

    run.record["kpis"] = kpis.compute(run.record["metrics"], spec)
    col = collateral.package(run.record, run.dir); run.step("tapeout_collateral", col)
    run.record["metrics"]["collateral"] = col
    scan_ok = run.record["metrics"].get("scan_sim", {}).get("ok", True)
    clean = all(x.get("ok") for x in (gl, so, drc, lvs)) and scan_ok and _nonneg(so.get("wns_ns")) \
        and _nonneg(so.get("hold_wns_ns"))
    # "tapeout_ready" only when every checklist item passes; checks the flow does
    # not run yet (antenna, fill, multi-corner) keep it at "core_signoff_clean".
    if clean and col["checks_passed"] == col["checks_total"]:
        status = "tapeout_ready"
    else:
        status = "core_signoff_clean" if clean else "signoff_issues"
    return _finish(run, status)


def _nonneg(x) -> bool:
    return x is not None and x >= 0


def _finish(run: Run, status: str) -> dict:
    run.record["status"] = status
    run.save()
    print(f"[{run.id}] STATUS {status}  ->  {run.dir}")
    return run.record
