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

from . import kpis, tools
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
        pnr = tools.place_and_route(Path(syn["netlist"]), sdc, top, k, pdk, pd_dir)
        run.step("place_route", pnr, iteration=j, knobs=k)
        history.append({"knobs": k, "result": pnr})
        good = pnr["ok"] and _nonneg(pnr["wns_ns"]) and pnr["route_drc_violations"] == 0
        if good:
            break
        if explore:
            # No model in exploration mode: apply known deterministic fixes, else stop.
            if any("GPL-0302" in e for e in pnr["errors"]):      # density below utilisation
                knobs = {**(knobs or {}), "placement_density": round(k["placement_density"] + 0.1, 2)}
                continue
            break
    run.record["metrics"]["pnr"] = pnr
    run.record["knobs"] = k
    if not pnr["ok"]:
        return _finish(run, "pnr_failed")

    # ------------------------------------------------ signoff
    gl = tools.gate_sim(pd_dir / f"{top}.pnr.v", tb, pdk, pd_dir); run.step("gate_sim", gl)
    run.record["metrics"]["gate_sim"] = gl
    so = tools.signoff_analysis(top, sdc, gl.get("vcd"), spec["targets"].get("vdd", 1.8), pdk, pd_dir)
    run.step("power_ir_em", so); run.record["metrics"]["signoff"] = so
    drc = tools.gds_and_drc(top, pdk, pd_dir); run.step("gds_drc", drc); run.record["metrics"]["drc"] = drc
    lvs = tools.lvs(top, pdk, pd_dir) if drc.get("gds") else {"ok": False, "verdict": "no GDS"}
    run.step("lvs", lvs); run.record["metrics"]["lvs"] = lvs

    run.record["kpis"] = kpis.compute(run.record["metrics"], spec)
    clean = all(x.get("ok") for x in (gl, so, drc, lvs)) and _nonneg(so.get("wns_ns"))
    return _finish(run, "tapeout_ready" if clean else "signoff_issues")


def _nonneg(x) -> bool:
    return x is not None and x >= 0


def _finish(run: Run, status: str) -> dict:
    run.record["status"] = status
    run.save()
    print(f"[{run.id}] STATUS {status}  ->  {run.dir}")
    return run.record
