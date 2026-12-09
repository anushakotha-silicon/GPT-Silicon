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
                  synth + coverage (Yosys) ─▶ DFT: scan insertion + ATPG
                                                  │
 floorplan library ┄┄reuse┄┄▶ place & route + GDS/DRC (OpenROAD, Magic) ⇄ PD agent
                                                  │
 gate-level + scan pattern sim ─▶ power / IR / EM ─▶ LVS ─▶ KPI engine ─▶ tapeout collateral ─▶ dashboard
```

Design doc: [docs/DESIGN.md](docs/DESIGN.md).

## What v0 does

On the example spec ([examples/mac8/spec.yaml](examples/mac8/spec.yaml), an 8-bit MAC, the building
block of a systolic matrix engine) one command runs, in about 3 minutes on 4 cores:

| Step | Tool | Result on the example |
| --- | --- | --- |
| Micro-architecture, testbench | architect + verif agents | self-checking testbench written from the spec only |
| RTL, rewritten until it passes | RTL agent + Verilator lint + Icarus | draft 1 truncated the product (2,142 mismatches), draft 2 passed |
| Coverage | Verilator | 100% line and toggle |
| Synthesis | Yosys + ABC, sky130_fd_sc_hd | 497 cells |
| DFT on the gate-level netlist | built in: mux-D scan insertion + stuck-at ATPG | 25-flop scan chain, 47 patterns, 99.4% stuck-at fault coverage |
| Floorplan, PDN, place, CTS, route | OpenROAD | 125.9 x 125.9 um, setup WNS +8.8 ns at 50 MHz, hold +0.37 ns |
| GDS + DRC inside the PD loop | Magic | attempt 1: 3 met3 min-area errors; PD agent rerouted; attempt 2: 0 |
| Gate-level sim | Icarus + SKY130 cell models | functional testbench passes; all 47 scan patterns pass through the real chain |
| Power, IR drop, EM | OpenROAD (VCD activity, PSM) | 0.40 mW, worst IR drop 0.004% of VDD |
| LVS | Netgen | Circuits match uniquely |
| KPIs | built in | measured silicon metrics + estimated KPIs for 6 segments |
| Tapeout collateral | built in | 27-file package + datasheet + signoff checklist (12 of 15 pass) |

The example uses a **replay model** (stored answers in `examples/mac8/replay/`) so it runs with no
API key and is reproducible. With a key, `--model anthropic` uses Claude (default `claude-opus-5-5`).

## Tapeout collateral

Every run that reaches signoff writes `runs/<design>/<run>/tapeout/` and a `.tar.gz` of it:

| Folder | Contents |
| --- | --- |
| `gds/`, `lef/`, `def/` | final GDSII, abstract LEF for macro integration, routed DEF |
| `netlist/` | post-route Verilog, powered Verilog (LVS), layout-extracted SPICE |
| `timing/` | SDC, SPEF (OpenRCX), SDF, Liberty timing model of the block, setup and hold reports |
| `signoff/` | Magic DRC by rule, LVS report, power report, IR drop and EM CSVs, synthesis stats |
| `dft/` | scan chain order, ATPG patterns with expected responses, fault report, scan testbench |
| `rtl/` | spec, final RTL, testbench |
| top level | `DATASHEET.md`, `SIGNOFF_CHECKLIST.md`, `MANIFEST.json`, `SHA256SUMS` |

Run status is `tapeout_ready` only when every checklist item passes. Antenna, density/fill and
multi-corner timing are not run yet, so today's clean runs report `core_signoff_clean`.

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
| Automotive | code and stuck-at fault coverage today; hot-corner timing, EM lifetime, FMEDA listed as needed |

Cost and scaling defaults (wafer cost, defect density, instance count) are placeholders: set your own.

## Layout

```
gptsilicon/
  cli.py           run | explore | dashboard
  orchestrator.py  the loops, run store (runs/<design>/<run>/run.json)
  agents.py        architect, verif, RTL, PD agents (prompts + parsers)
  llm.py           replay and Claude backends, JSONL transcript for fine-tuning
  tools.py         wrappers: lint, sim, coverage, synth, PnR, gate sim, power/IR/EM, GDS/DRC, LVS
  dft.py           scan insertion, stuck-at ATPG, scan pattern testbench
  collateral.py    tapeout package, datasheet, signoff checklist, checksums
  kpis.py          segment KPIs and cost model
  dashboard.py     static website
  flow/            OpenROAD and Magic Tcl scripts
examples/mac8/     spec, replay answers, an RTL change for floorplan reuse
results/           v0 run records and the generated dashboard
```

## Status and limits

v0 skeleton. Tool builds are from early 2024 (OpenROAD 2.0-12381, Yosys 0.38, Magic 8.3.465).
Not yet: live-model runs at scale, multi-corner STA, antenna and density fill checks, SRAM macros,
deterministic ATPG (PODEM) and transition-fault patterns, EM limit checks against PDK rules.
See the milestones in the design doc.

Licence: Apache-2.0.
