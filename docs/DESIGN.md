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
  syn --> pd[PD agent<br/>floorplan knobs]
  pd --> pnr[Place and route<br/>OpenROAD]
  pnr -- "retry: WNS < 0, DRC, density" --> pd
  fp[(Floorplan library<br/>die, rows, pins)] -. reuse .-> pnr
  pnr --> pwr[Power, IR, EM<br/>OpenROAD PSM + VCD]
  pwr --> so[GDS, DRC, LVS<br/>Magic, Netgen, KLayout]
  so --> kpi[KPI engine<br/>6 segments]
  kpi --> web[Dashboard website]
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
| Gate-level sim | Icarus + SKY130 cell models | same testbench, VCD for power |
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
| Automotive | code coverage | hot-corner timing, EM lifetime, stuck-at fault coverage, FMEDA |

## v0 results on the example spec

The 8-bit MAC spec reached a DRC- and LVS-clean SKY130 GDS in 98 s; the RTL agent rewrote its RTL
once after the testbench caught a truncated product (2,142 mismatches). The example used the replay
model.

| Run | Floorplan | Core util | Die (um) | Setup WNS (ns) | Power (mW) | Worst IR drop (% VDD) | Est. TOPS/W at 4,096 MACs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Agent run | new | 0.45 | 122.9 x 122.9 | 9.25 | 0.396 | 0.008 | 0.097 |
| Sweep | new | 0.30 | 146.0 x 146.0 | 8.91 | 0.402 | 0.005 | 0.096 |
| Sweep | new | 0.60 | 109.1 x 109.1 | 9.34 | 0.397 | 0.007 | 0.097 |
| Changed RTL | reused | 0.45 | 122.9 x 122.9 | 8.19 | 0.440 | 0.005 | 0.087 |

All four: 0 DRC violations, LVS clean, gate-level sim passes, 100% line and toggle coverage.

## Milestones

1. **M0 Skeleton (done).**
2. **M1 Live agents** on 5 to 10 specs (FIFO, UART, 4x4 systolic array, small RISC-V core); cocotb, SymbiYosys.
3. **M2 Hard blocks:** RTL agent pipelines paths the PD agent cannot close; multi-corner STA, antenna, fill.
4. **M3 Exploration product:** hosted dashboard, run diffs, floorplan editor, PDK EM limits, scan/ATPG, GF180 and IHP.
5. **M4 Tapeout:** multi-block AI accelerator tile with OpenRAM SRAM on an open shuttle.
6. **M5 Learned models:** fine-tune an open model on collected transcripts.

## Guesses and open questions

Guesses: Claude Opus 5.5 default model; SKY130 at 50 MHz; cost placeholders ($3,000 per 200 mm
wafer, 0.1 defects/cm2, 1.6x uncore); tokens/s is a compute-bound upper bound; Apache-2.0 licence.

Open questions: first real target; static site vs hosted app; which model/API access; licence;
real wafer cost and defect density.
