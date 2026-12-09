"""gptsilicon command line.

  gptsilicon run SPEC [--model replay|anthropic] [--replay DIR]
      Agent mode: spec -> micro-architecture -> testbench -> RTL rewrite loop -> GDS.
  gptsilicon explore SPEC --rtl F --tb F [--util 0.35,0.5] [--density ..] [--floorplan-from RUN]
      Exploration mode: no LLM. Sweep floorplan knobs, or re-run new RTL on a frozen floorplan.
  gptsilicon dashboard [RUNS_DIR]
      Build the static website comparing every run.
"""
from __future__ import annotations

import argparse
import itertools
import json
from pathlib import Path

from .dashboard import build as build_dashboard
from .llm import make_llm
from .orchestrator import run_flow


def _floats(s: str | None) -> list[float | None]:
    return [float(x) for x in s.split(",")] if s else [None]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="gptsilicon")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="agent mode: spec to GDS")
    r.add_argument("spec", type=Path)
    r.add_argument("--model", default="replay", choices=["replay", "anthropic"])
    r.add_argument("--model-id", default=None, help="e.g. claude-opus-5-5")
    r.add_argument("--replay", type=Path, default=None, help="folder of stored answers")
    r.add_argument("--out", type=Path, default=Path("runs"))
    r.add_argument("--max-rtl-iters", type=int, default=4)

    e = sub.add_parser("explore", help="floorplan exploration on fixed RTL, no LLM")
    e.add_argument("spec", type=Path)
    e.add_argument("--rtl", type=Path, required=True)
    e.add_argument("--tb", type=Path, required=True)
    e.add_argument("--util", default=None, help="comma list of core utilisations")
    e.add_argument("--density", default=None, help="comma list of placement densities")
    e.add_argument("--aspect", default=None, help="comma list of aspect ratios")
    e.add_argument("--floorplan-from", type=Path, default=None,
                   help="earlier run folder whose floorplan (die, rows, pins) is reused")
    e.add_argument("--out", type=Path, default=Path("runs"))

    d = sub.add_parser("dashboard", help="build the website")
    d.add_argument("runs", type=Path, nargs="?", default=Path("runs"))
    d.add_argument("--site", type=Path, default=Path("site"))

    a = ap.parse_args(argv)
    if a.cmd == "run":
        a.out.mkdir(parents=True, exist_ok=True)
        llm = make_llm(a.model, a.replay or a.spec.parent / "replay", a.out / "transcript.jsonl", a.model_id)
        rec = run_flow(a.spec, llm, a.out, max_rtl_iters=a.max_rtl_iters, label="agent")
        build_dashboard(a.out, Path("site"))
        print(json.dumps({"status": rec["status"], "run": rec["id"]}))
    elif a.cmd == "explore":
        fp = None
        if a.floorplan_from:
            fp = next(Path(a.floorplan_from).glob("pd/*.floorplan.def"))
        for u, dn, asp in itertools.product(_floats(a.util), _floats(a.density), _floats(a.aspect)):
            knobs = {k: v for k, v in (("core_utilization", u), ("placement_density", dn),
                                       ("aspect_ratio", asp)) if v is not None}
            label = "fp-reuse" if fp else "u{}-d{}-a{}".format(*(v if v is not None else "def" for v in (u, dn, asp)))
            run_flow(a.spec, None, a.out, rtl_path=a.rtl, tb_path=a.tb, knobs=knobs,
                     floorplan_def=fp, label=label)
        build_dashboard(a.out, Path("site"))
    elif a.cmd == "dashboard":
        build_dashboard(a.runs, a.site)


if __name__ == "__main__":
    main()
