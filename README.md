# GPT-Silicon

An open-source, agentic chip design flow: **architecture spec in, DRC/LVS-clean GDSII out**, on
open-source EDA tools and open PDKs. It is an open take on the idea behind GPT-Synopsys
(OpenAI + Synopsys, announced 2026-09-30): agents run the EDA tools themselves and iterate until the
tools say the design is good.

It is also an **exploration tool**: try floorplans, tweak them, and see coverage, power, IR drop,
EM and product KPIs (TOPS/W, tokens per MW, perf per dollar...) side by side, without redoing the
floorplan every time the RTL changes.

```
spec.yaml ─▶ architect + verif agents ─▶ RTL agent ⇄ lint + sim (Verilator, Icarus)
                                                  │ pass
          floorplan library ┄┄reuse┄┄▶ place & route (OpenROAD) ⇄ PD agent ◀─ synth + coverage (Yosys)
                                                  │
     power / IR / EM (OpenROAD PSM) ─▶ GDS, DRC, LVS (Magic, Netgen) ─▶ KPI engine ─▶ dashboard website
```

Design doc: [docs/DESIGN.md](docs/DESIGN.md).

## What v0 does

On the example spec ([examples/mac8/spec.yaml](examples/mac8/spec.yaml), an 8-bit MAC, the building
block of a systolic matrix engine) one command runs, in about 100 s on 4 cores:

| Step | Tool | Result on the example |
| --- | --- | --- |
| Micro-architecture, testbench | architect + verif agents | self-checking testbench written from the spec only |
| RTL, rewritten until it passes | RTL agent + Verilator lint + Icarus | draft 1 truncated the product (2,142 mismatches), draft 2 passed |
| Coverage | Verilator | 100% line and toggle |
| Synthesis | Yosys + ABC, sky130_fd_sc_hd | 497 cells |
| Floorplan, PDN, place, CTS, route | OpenROAD | 122.9 x 122.9 um, WNS +9.25 ns at 50 MHz, 0 route DRC |
| Gate-level sim | Icarus + SKY130 cell models | passes the same testbench |
| Power, IR drop, EM | OpenROAD (VCD activity, PSM) | 0.40 mW, worst IR drop 0.008% of VDD |
| GDS, DRC, LVS | Magic, Netgen, KLayout | 0 DRC violations, LVS clean |
| KPIs | built in | measured silicon metrics + estimated KPIs for 6 segments |

The example uses a **replay model** (stored answers in `examples/mac8/replay/`) so it runs with no
API key and is reproducible. With a key, `--model anthropic` uses Claude (default `claude-opus-5-5`).

## Install

Linux, no root or Docker needed:

```bash
PREFIX=$HOME/eda ./scripts/install_tools.sh       # tools from conda (litex-hub) + SKY130 PDK
export PATH=$HOME/eda/edabin:$PATH PDK_ROOT=$HOME/eda/pdks/sky130
python3 -m venv .venv && . .venv/bin/activate && pip install -e '.[anthropic]'
```

## Use

```bash
# Agent mode: spec -> RTL (rewritten until tests pass) -> GDS, then build the website
gptsilicon run examples/mac8/spec.yaml --model replay          # or: --model anthropic

# Exploration mode (no LLM): sweep floorplans on fixed RTL
gptsilicon explore examples/mac8/spec.yaml --rtl runs/mac8/<run>/rtl/mac8.v \
    --tb runs/mac8/<run>/rtl/tb.v --util 0.3,0.45,0.6 --density 0.6,0.7

# Changed RTL on a frozen floorplan (same die, rows, pins) - no re-floorplanning
gptsilicon explore examples/mac8/spec.yaml --rtl examples/mac8/rtl_changes/mac8_eco.v \
    --tb runs/mac8/<run>/rtl/tb.v --floorplan-from runs/mac8/<run>

gptsilicon dashboard runs        # writes site/index.html; open it in a browser
```

A sample dashboard from the v0 runs is in [results/dashboard/index.html](results/dashboard/index.html).

## Product KPIs by segment

Set `product.segment` and `product.assumptions` in the spec. Every KPI is tagged **measured**
(tool report), **estimated** (measured x stated assumptions) or **needs** (says what is missing).

| Segment | Examples |
| --- | --- |
| AI accelerator | TOPS, TOPS/W, TOPS/mm2, TOPS/$, tokens/s, tokens/J, tokens/s per MW |
| GPU | throughput, perf/W, perf/mm2, perf/$ |
| CPU | MIPS (assumed IPC), MIPS/W, core area |
| Server | wall power with PUE, perf per server, perf per TCO dollar |
| SoC | active and leakage power, pJ/op, area |
| Automotive | coverage today; hot-corner timing, EM lifetime, fault coverage, FMEDA listed as needed |

Cost and scaling defaults (wafer cost, defect density, instance count) are placeholders: set your own.

## Layout

```
gptsilicon/
  cli.py           run | explore | dashboard
  orchestrator.py  the loops, run store (runs/<design>/<run>/run.json)
  agents.py        architect, verif, RTL, PD agents (prompts + parsers)
  llm.py           replay and Claude backends, JSONL transcript for fine-tuning
  tools.py         wrappers: lint, sim, coverage, synth, PnR, gate sim, power/IR/EM, GDS/DRC, LVS
  kpis.py          segment KPIs and cost model
  dashboard.py     static website
  flow/            OpenROAD and Magic Tcl scripts
examples/mac8/     spec, replay answers, an RTL change for floorplan reuse
results/           v0 run records and the generated dashboard
```

## Status and limits

v0 skeleton. Tool builds are from early 2024 (OpenROAD 2.0-12381, Yosys 0.38, Magic 8.3.465).
Not yet: live-model runs at scale, multi-corner STA, antenna and density fill checks, SRAM macros,
scan/ATPG, EM limit checks against PDK rules. See the milestones in the design doc.

Licence: Apache-2.0.
