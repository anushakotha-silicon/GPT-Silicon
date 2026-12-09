# GPT-Silicon: agentic spec-to-GDSII flow (design doc v0.1)

2026-12-09. Living version: the GPT-Silicon design doc in Claude Docs; this file is a snapshot.

GPT-Silicon is an open-source take on the idea behind GPT-Synopsys: agents that run the EDA tools
themselves and iterate until results are verified, from architecture spec to a signoff-clean GDSII.
It doubles as an exploration tool for floorplans, power, IR/EM, coverage and product KPIs.

## What we are copying

The "GPT for EDA" deal is called **GPT-Synopsys**. Synopsys and OpenAI announced it on
September 30, 2026 as a multi-year partnership to build a model that operates Synopsys EDA tools.
Jalapeño is OpenAI's chip, not Google's.

| Item | What it is | What matters for us |
| --- | --- | --- |
| [GPT-Synopsys](https://www.globalsources.com/sourcing-digest/synopsys-confirms-partnership-with-openai-for-ai-driven-chip-design/) | Model co-developed by OpenAI and Synopsys, trained with licensed Synopsys tools, hosted by OpenAI; plugs into Synopsys.ai, Autopilot and customer agent harnesses. | Engineers set goals (PPA, timing closure); agents run tools, change the design and iterate toward verified results for human review. Claimed up to 50x faster verification closure, 20% more coverage, 30% productivity. No GA date or pricing. |
| [OpenAI Jalapeño](https://thenextweb.com/news/openai-jalapeno-chip-broadcom-nvidia) | OpenAI's first custom inference chip, unveiled June 24, 2026, built with Broadcom. | Internal chip-tuned LLMs wrote Verilog and sped up concept, RTL and verification. AI-guided physical design cut matrix-unit area 10% versus a tuned human baseline; AI helped less on back-end optimisation. |

Takeaway: the value is the closed loop (spec, generate, run tool, read reports, fix, repeat). RTL and
verification are where LLMs already pay off; physical design is mostly smart tuning of a
deterministic flow.

Sources were found by web search on 2026-12-09; full articles (including
[IEEE Spectrum](https://spectrum.ieee.org/llms-for-chip-design)) could not be opened from the build
environment, so treat the numbers as company-reported and unverified. More:
[Analytics India Mag](https://analyticsindiamag.com/ai-news/openai-synopsys-announce-gpt-synopsys-for-ai-chip-design/),
[engineering.com](https://www.engineering.com/synopsys-and-openai-partner-on-semiconductor-design-ai/),
[Jon Peddie Research](https://www.jonpeddie.com/news/openais-jalapeno-update/).

## Goals and principles

Goals
- Spec in, GDSII out: spec, micro-architecture, RTL, testbench, simulation, lint, synthesis,
  floorplan, place and route, STA, DRC, LVS, GDSII.
- Iterate on its own: rewrite RTL when tests, lint, timing or area fail; retune physical design when
  timing or DRC fails.
- Only open-source tools and PDKs.
- A human approves at a few gates (spec freeze, RTL freeze, tapeout) and sees every report.

Non-goals for now: training our own model (we collect transcripts for that), big SoCs, analog.

Principles
1. Tools are the source of truth. The LLM never claims a pass; a simulator, STA or DRC report does.
2. Every agent action is a tool call with a logged input and output, so runs are replayable.
3. Deterministic flow, LLM on top: the agent edits RTL, constraints and config knobs.
4. Budgets on every loop (iterations, time, tokens), escalating to a human when exhausted.

## Architecture

```mermaid
flowchart LR
  spec[Architecture spec<br/>YAML + product segment] --> arch[Architect + verif agents<br/>micro-arch, testbench]
  arch --> rtl[RTL agent]
  rtl --> sim[Lint + simulation<br/>Verilator, Icarus]
  sim -- "fail: lint errors, mismatches" --> rtl
  sim -- pass --> syn[Synth + coverage<br/>Yosys, Verilator]
  syn --> dft[DFT<br/>scan insertion + ATPG]
  dft --> pd[PD agent<br/>floorplan knobs]
  pd --> pnr[Place and route + GDS/DRC<br/>OpenROAD, Magic]
  pnr -- "retry: WNS < 0, DRC, density" --> pd
  fp[(Floorplan library<br/>die, rows, pins)] -. reuse .-> pnr
  pnr --> gls[Gate-level + scan pattern sim<br/>Icarus]
  gls --> pwr[Power, IR, EM<br/>OpenROAD PSM + VCD]
  pwr --> so[LVS<br/>Netgen]
  so --> kpi[KPI engine<br/>6 segments]
  kpi --> col[Tapeout collateral<br/>package + checklist]
  col --> web[Dashboard website]
```

- **Two modes.** Agent mode (`gptsilicon run`) goes from spec to GDS with an LLM. Exploration mode
  (`gptsilicon explore`) needs no LLM: it sweeps floorplan knobs on fixed RTL, or re-runs changed
  RTL on a frozen floorplan.
- **Run store.** Each run is a folder with `run.json` (every step, knobs, metrics, KPIs), RTL
  versions, reports and GDS. The LLM transcript is a JSONL file for later fine-tuning.
- **Dashboard.** A static website compares all runs and shows each run's layout, IR-drop map,
  signoff results and KPIs, with a tab per product segment.

## Tools per stage

| Stage | Open-source tool | What the agent reads back |
| --- | --- | --- |
| Lint | Verilator `--lint-only` | warnings and errors with line numbers |
| Simulation | Icarus Verilog (cocotb planned) | pass/fail, first mismatches |
| Coverage | Verilator `--coverage` | line and toggle coverage of the DUT |
| Formal (M1) | SymbiYosys | proof or counterexample |
| Synthesis | Yosys + ABC, PDK Liberty | cells, area, latches |
| Floorplan, PDN, place, CTS, route | OpenROAD | utilisation, WNS/TNS, route DRC |
| Parasitics | OpenRCX | SPEF |
| DFT | built in: mux-D scan insertion, bit-parallel stuck-at fault simulation | chain length, fault coverage, patterns |
| Gate-level sim | Icarus + SKY130 cell models | same testbench, VCD for power; scan patterns through the real chain |
| Power, IR, EM | OpenROAD `report_power`, PSM | power split, worst IR drop, max segment current |
| GDS, DRC | Magic (full deck), KLayout for images | violation count |
| LVS | Netgen | match or mismatches |

PDK: SKY130 `sky130_fd_sc_hd` first; GF180MCU and IHP SG13G2 behind the same interface later.
Tools come from the `litex-hub` conda channel, the PDK from the ciel release `0fe599b2`.

## LLM choice

One small interface, so the provider is a config setting. Default (a guess to confirm): Claude Opus
5.5 via the Anthropic SDK. A replay backend returns stored answers so the flow and CI run without
an API key. Agents get tool summaries, not raw logs. Every prompt, tool result and outcome is
stored for later fine-tuning. Keys stay in the user's environment; the project stores no
credentials.

## Floorplan exploration and product KPIs

- **Frozen floorplans.** Every run saves its floorplan (die, rows, tracks, pins).
  `--floorplan-from <run>` places and routes new RTL inside it.
- **Sweeps.** `--util`, `--density`, `--aspect` take lists; each combination is a run.
- **Signoff per run.** Coverage, activity-based power, static IR drop map, PDN segment currents,
  DRC, LVS.

KPIs are tagged *measured*, *estimated* (measured x stated assumptions) or *needs*.

| Segment | KPIs shown today | Still missing |
| --- | --- | --- |
| AI accelerator | sustained TOPS, TOPS/W, TOPS/mm2, TOPS/$, decode tokens/s, tokens/J, tokens/s per MW | memory bandwidth per TOPS |
| GPU | throughput, perf/W, perf/mm2, perf/$ | FP32/FP16 TFLOPS |
| CPU | MIPS from assumed IPC, MIPS/W, core area | SPECint or CoreMark |
| Server | wall power with PUE, perf per server, perf per TCO dollar | rack density |
| SoC | active and leakage power, pJ/op, area | power domains, DVFS |
| Automotive | code coverage, stuck-at fault coverage | hot-corner timing, EM lifetime, transition-fault coverage, FMEDA |

## DFT

DFT runs on the gate-level netlist right after synthesis, so placement and routing see the scan
logic.

1. **Scan insertion.** Every flop gets a scan mux (sky130 `mux2`); flops are stitched into one chain
   with new ports `scan_en`, `scan_in`, `scan_out`.
2. **ATPG.** Full-scan stuck-at test generation: flops become pseudo inputs and outputs, every net is
   faulted stuck-at-0 and stuck-at-1, and random patterns are kept only when they detect a new
   fault. Example: 1,032 faults, 99.42% detected with 47 patterns.
3. **Pattern check.** A generated testbench shifts every pattern through the scan chain of the
   routed netlist and compares outputs and captured bits. It passes on the clean netlist and fails
   (12 mismatches) when one gate is swapped, so the patterns catch real defects.

Next (M2/M3): deterministic ATPG (PODEM) for the leftover faults, transition-delay faults, multiple
chains with compression for large designs.

## Tapeout collateral

Each clean run writes a `tapeout/` package and a `.tar.gz`: GDS, abstract LEF, DEF, post-route and
powered netlists, extracted SPICE, SDC, SPEF, SDF, a Liberty timing model of the block, timing,
DRC, LVS, power, IR and EM reports, scan chain, ATPG patterns and fault report, RTL and spec, plus
`DATASHEET.md`, `SIGNOFF_CHECKLIST.md`, `MANIFEST.json` and `SHA256SUMS`.

The checklist has 15 items. A run is `tapeout_ready` only when all pass; antenna, density/fill and
multi-corner timing are not implemented yet, so clean runs today are `core_signoff_clean` (12 of 15).

## v0 results on the example spec

With DFT and collateral, the 8-bit MAC spec reaches a DRC- and LVS-clean SKY130 GDS plus a tapeout
package in about 3 minutes. The RTL agent rewrote its RTL once after the testbench caught a
truncated product (2,142 mismatches). The scan logic then exposed 3 metal-3 minimum-area DRC errors;
the PD agent read the Magic report and rerouted signals on met1-met3, which cleared them. The example
used the replay model.

| Run | Floorplan | Core util | Die (um) | Setup / hold WNS (ns) | Power (mW) | Worst IR drop (% VDD) | Stuck-at coverage | PnR attempts | Est. TOPS/W at 4,096 MACs |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Agent run | new | 0.45 | 125.9 x 125.9 | 8.81 / 0.37 | 0.400 | 0.004 | 99.42% (47 patterns) | 2 | 0.096 |
| Changed RTL | reused from agent run | 0.45 | 125.9 x 125.9 | 8.50 / 0.39 | 0.449 | 0.005 | 99.81% (43 patterns) | 2 | 0.086 |
| Sweep | new | 0.60 | 111.7 x 111.7 | 8.83 / 0.35 | 0.407 | 0.009 | 99.42% (47 patterns) | 3 | 0.095 |

All three: 0 Magic DRC violations, LVS clean, gate-level and scan pattern simulation pass, 100% line
and toggle coverage, 12 of 15 signoff checks.

## Milestones

1. **M0 Skeleton (done).**
2. **M1 Live agents** on 5 to 10 specs (FIFO, UART, 4x4 systolic array, small RISC-V core); cocotb, SymbiYosys.
3. **M2 Hard blocks:** RTL agent pipelines paths the PD agent cannot close; multi-corner STA, antenna, fill (closes the 3 open checklist items).
4. **M3 Exploration product:** hosted dashboard, run diffs, floorplan editor, PDK EM limits, deterministic and transition-fault ATPG, GF180 and IHP.
5. **M4 Tapeout:** multi-block AI accelerator tile with OpenRAM SRAM on an open shuttle.
6. **M5 Learned models:** fine-tune an open model on collected transcripts.

## Guesses and open questions

Guesses: Claude Opus 5.5 default model; SKY130 at 50 MHz; cost placeholders ($3,000 per 200 mm
wafer, 0.1 defects/cm2, 1.6x uncore); tokens/s is a compute-bound upper bound; Apache-2.0 licence.

Open questions: first real target; static site vs hosted app; which model/API access; licence;
real wafer cost and defect density.
