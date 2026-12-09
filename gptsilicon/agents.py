"""The agents. Each one is a role prompt + a parser; tools are run by the orchestrator.

Agents propose; tools decide. An agent never reports pass/fail itself.
"""
from __future__ import annotations

import json
import re

import yaml

from .llm import LLM

HOUSE_RULES = """You are part of GPT-Silicon, an autonomous chip design flow that uses only
open-source tools (Yosys, OpenROAD, Icarus, Verilator, Magic, Netgen) and the SKY130 PDK.
Write synthesizable Verilog-2005 unless told otherwise. No latches, no initial blocks in RTL,
one clock domain unless the spec says otherwise. Answer with exactly what is asked."""


def _block(text: str, lang: str) -> str:
    m = re.search(rf"```{lang}\s*\n(.*?)```", text, re.S)
    if not m:
        raise ValueError(f"model answer has no ```{lang} block")
    return m.group(1).strip() + "\n"


def spec_text(spec: dict) -> str:
    return yaml.safe_dump(spec, sort_keys=False)


class ArchitectAgent:
    role = "architect"

    def __init__(self, llm: LLM):
        self.llm = llm

    def run(self, spec: dict) -> str:
        prompt = (f"Architecture spec:\n{spec_text(spec)}\n"
                  "Write a short micro-architecture (markdown): pipeline, datapath widths, critical "
                  "path estimate vs the clock target, expected cell count, and a verification plan.")
        return self.llm.complete(self.role, HOUSE_RULES, prompt)


class VerifAgent:
    """Writes the testbench from the spec only, never from the RTL, so the two are independent."""
    role = "verif"

    def __init__(self, llm: LLM):
        self.llm = llm

    def run(self, spec: dict, plan: str) -> str:
        prompt = (f"Spec:\n{spec_text(spec)}\nVerification plan:\n{plan}\n"
                  f"Write a self-checking Verilog testbench `module tb` that instantiates `{spec['name']}` "
                  "as `dut`, contains a cycle-accurate reference model, dumps tb.vcd, and prints exactly "
                  "'TEST PASSED' or 'TEST FAILED: <n> mismatches'. Print at most 5 lines starting "
                  "with 'MISMATCH'. Return one ```verilog block.")
        return _block(self.llm.complete(self.role, HOUSE_RULES, prompt), "verilog")


class RTLAgent:
    role = "rtl"

    def __init__(self, llm: LLM):
        self.llm = llm

    def run(self, spec: dict, plan: str, previous: str | None, feedback: str | None) -> str:
        prompt = f"Spec:\n{spec_text(spec)}\nMicro-architecture:\n{plan}\n"
        if previous:
            prompt += (f"\nYour previous RTL:\n```verilog\n{previous}```\n"
                       f"Tool feedback (the tools are the source of truth):\n{feedback}\n"
                       "Explain the root cause in two sentences, then give the corrected RTL.\n")
        prompt += f"Return the full module `{spec['name']}` in one ```verilog block."
        return _block(self.llm.complete(self.role, HOUSE_RULES, prompt), "verilog")


class PDAgent:
    """Chooses physical design knobs; on retries it reads the previous metrics."""
    role = "pd"
    DEFAULTS = {"core_utilization": 0.45, "placement_density": 0.6,
                "aspect_ratio": 1.0, "core_margin_um": 10, "top_routing_layer": "met5"}

    def __init__(self, llm: LLM):
        self.llm = llm

    def run(self, spec: dict, synth: dict, history: list[dict]) -> dict:
        prompt = (f"Spec targets: {json.dumps(spec.get('targets', {}))}\n"
                  f"Synthesis result: {json.dumps(synth)}\n"
                  f"Earlier physical design attempts: {json.dumps(history)}\n"
                  "Choose OpenROAD knobs as one ```json block with keys core_utilization (0.2-0.8), "
                  "placement_density (0.3-0.9), aspect_ratio, core_margin_um, top_routing_layer (met3-met5), reason.")
        knobs = json.loads(_block(self.llm.complete(self.role, HOUSE_RULES, prompt), "json"))
        return {**self.DEFAULTS, **{k: v for k, v in knobs.items() if k in self.DEFAULTS or k == "reason"}}
