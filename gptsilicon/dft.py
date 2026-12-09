"""Design for test on the gate-level netlist.

1. Scan insertion: every flop gets a mux-D scan mux (sky130 mux2) and the flops
   are stitched into one chain with new ports scan_en, scan_in, scan_out.
2. ATPG: full-scan stuck-at test generation. Flops become pseudo inputs/outputs,
   the combinational core is simulated bit-parallel (one Python int carries many
   patterns), every net is faulted stuck-at-0 and stuck-at-1, and random patterns
   are kept only if they detect a new fault (fault dropping + compaction).
3. Pattern validation: a generated testbench shifts every pattern through the
   real scan chain of the routed netlist in gate-level simulation and compares
   primary outputs and captured scan-out bits with the expected values.

Deterministic ATPG (PODEM/D-algorithm) for the faults random patterns miss is a
later milestone; the report lists those faults.
"""
from __future__ import annotations

import json
import random
import re
import subprocess
from collections import defaultdict, deque
from pathlib import Path

from .config import PDK, tool

FLOP_RE = re.compile(
    r"(sky130_fd_sc_hd__dfxtp_\d+)\s+(\S+)\s*\(\s*\.CLK\(([^)]*)\),\s*\.D\(([^)]*)\),\s*\.Q\(([^)]*)\)\s*\);",
    re.S)


# ------------------------------------------------------------------ scan insertion
def insert_scan(netlist: Path, top: str, out: Path) -> dict:
    text = netlist.read_text()
    matches = list(FLOP_RE.finditer(text))
    if not matches:
        out.write_text(text)
        return {"ok": True, "flops": 0, "chain": [], "netlist": str(out)}
    chain, extra, prev = [], [], "scan_in"
    for i, m in enumerate(matches):
        cell, inst, clk, d, q = (x.strip() for x in m.groups())
        sd = f"_scan_d_{i}_"
        new = (f"{cell} {inst} (\n    .CLK({clk}),\n    .D({sd}),\n    .Q({q})\n  );\n"
               f"  sky130_fd_sc_hd__mux2_1 _scan_mux_{i}_ (\n    .A0({d}),\n    .A1({prev}),\n"
               f"    .S(scan_en),\n    .X({sd})\n  );")
        text = text.replace(m.group(0), new, 1)
        extra.append(f"  wire {sd};")
        chain.append({"index": i, "inst": inst, "d": d, "q": q})
        prev = q
    # ports
    head = re.search(rf"module {re.escape(top)}\((.*?)\);", text, re.S)
    text = text.replace(head.group(0), f"module {top}({head.group(1)}, scan_en, scan_in, scan_out);", 1)
    decl = "\n  input scan_en;\n  input scan_in;\n  output scan_out;\n" + "\n".join(extra) + "\n"
    tail = (f"  sky130_fd_sc_hd__buf_2 _scan_out_buf_ (\n    .A({prev}),\n    .X(scan_out)\n  );\n")
    text = text.replace(f"module {top}({head.group(1)}, scan_en, scan_in, scan_out);",
                        f"module {top}({head.group(1)}, scan_en, scan_in, scan_out);" + decl, 1)
    text = text[: text.rindex("endmodule")] + tail + "endmodule\n"
    out.write_text(text)
    return {"ok": True, "flops": len(chain), "chain_length": len(chain), "chain": chain,
            "scan_ports": ["scan_en", "scan_in", "scan_out"], "netlist": str(out)}


# ------------------------------------------------------------------ liberty functions
def liberty_functions(lib: Path, cells: set[str]) -> dict[str, dict]:
    text = lib.read_text()
    out: dict[str, dict] = {}
    for c in cells:
        m = re.search(rf'cell \("{re.escape(c)}"\)\s*\{{', text)
        if not m:
            continue
        nxt = text.find('\n    cell ("', m.end())
        body = text[m.end(): nxt if nxt > 0 else len(text)]
        pins = {}
        for pm in re.finditer(r'pin \("(\w+)"\)\s*\{', body):
            seg_end = body.find('pin ("', pm.end())
            seg = body[pm.end(): seg_end if seg_end > 0 else len(body)]
            dirm = re.search(r'direction\s*:\s*"(\w+)"', seg)
            fm = re.search(r'(?<![\w])function\s*:\s*"([^"]*)"', seg)
            pins[pm.group(1)] = {"dir": dirm.group(1) if dirm else "?", "func": fm.group(1) if fm else None}
        out[c] = pins
    return out


def _compile(expr: str, inputs: list[str]):
    py = expr.replace("!", "~")
    for name in sorted(inputs, key=len, reverse=True):
        py = re.sub(rf"\b{name}\b", f"v[{name!r}]", py)
    return compile(py, "<lib>", "eval")


# ------------------------------------------------------------------ netlist model
class Model:
    """Full-scan combinational model of a mapped netlist (from Yosys JSON)."""

    def __init__(self, netlist: Path, top: str, pdk: PDK, work: Path):
        js = work / "dft_netlist.json"
        subprocess.run([tool("yosys"), "-q", "-p",
                        f"read_liberty -lib {pdk.liberty}; read_verilog {netlist}; hierarchy -top {top}; write_json {js}"],
                       check=True, capture_output=True, text=True)
        mod = json.loads(js.read_text())["modules"][top]
        self.ports = {n: p for n, p in mod["ports"].items()}
        cells = mod["cells"]
        types = {c["type"] for c in cells.values()}
        self.lib = liberty_functions(pdk.liberty, types)
        self.pis = [(n, i, b) for n, p in self.ports.items() if p["direction"] == "input" and n != "clk"
                    for i, b in enumerate(p["bits"])]
        self.pos = [(n, i, b) for n, p in self.ports.items() if p["direction"] == "output"
                    for i, b in enumerate(p["bits"])]
        self.flops, self.gates = [], []
        for name, c in cells.items():
            conn = c["connections"]
            if "dfxtp" in c["type"]:
                self.flops.append({"inst": name, "d": conn["D"][0], "q": conn["Q"][0]})
                continue
            pins = self.lib.get(c["type"], {})
            ins = [p for p, d in pins.items() if d["dir"] == "input"]
            outs = [(p, d["func"]) for p, d in pins.items() if d["dir"] == "output" and d["func"] is not None]
            if not outs:
                continue                       # tap / fill / decap
            self.gates.append({"inst": name, "type": c["type"],
                               "ins": {p: conn[p][0] for p in ins if p in conn},
                               "outs": [(conn[p][0], f, _compile(f, ins)) for p, f in outs if p in conn]})
        self._levelize()

    def _levelize(self):
        driver = {}
        for gi, g in enumerate(self.gates):
            for b, _, _ in g["outs"]:
                driver[b] = gi
        deps = defaultdict(set); users = defaultdict(set)
        for gi, g in enumerate(self.gates):
            for b in g["ins"].values():
                if b in driver:
                    deps[gi].add(driver[b]); users[driver[b]].add(gi)
        indeg = {gi: len(deps[gi]) for gi in range(len(self.gates))}
        q = deque(gi for gi, d in indeg.items() if d == 0)
        order = []
        while q:
            gi = q.popleft(); order.append(gi)
            for u in users[gi]:
                indeg[u] -= 1
                if indeg[u] == 0:
                    q.append(u)
        if len(order) != len(self.gates):
            raise RuntimeError("combinational loop in netlist")
        self.order = order
        self.pos_of = {gi: k for k, gi in enumerate(order)}
        self.readers = defaultdict(list)       # net -> gates reading it
        for gi, g in enumerate(self.gates):
            for b in g["ins"].values():
                self.readers[b].append(gi)
        self.nets = sorted({b for g in self.gates for b in list(g["ins"].values()) + [o[0] for o in g["outs"]]
                            if isinstance(b, int)} | {b for _, _, b in self.pis if isinstance(b, int)}
                           | {f["q"] for f in self.flops if isinstance(f["q"], int)}, key=str)

    def observe(self) -> list:
        return [b for _, _, b in self.pos] + [f["d"] for f in self.flops]

    def simulate(self, stim: dict, mask: int, fault: tuple | None = None, base: dict | None = None) -> dict:
        v = dict(base) if base else {"0": 0, "1": mask, "x": 0}
        if base is None:
            v.update(stim)
        order = self.order
        if fault is not None:
            net, sv = fault
            v[net] = mask if sv else 0
            start = min((self.pos_of[g] for g in self.readers.get(net, [])), default=len(order))
            order = order[start:]
        for gi in order:
            g = self.gates[gi]
            ins = {p: v.get(b, 0) for p, b in g["ins"].items()}
            for b, func, code in g["outs"]:
                if fault is not None and b == fault[0]:
                    continue
                if func in ("0", "1"):
                    v[b] = mask if func == "1" else 0
                else:
                    v[b] = eval(code, {}, {"v": ins}) & mask
        return v


# ------------------------------------------------------------------ ATPG
def atpg(model: Model, batch: int = 256, rounds: int = 16, seed: int = 1) -> dict:
    rnd = random.Random(seed)
    faults = [(n, s) for n in model.nets for s in (0, 1)]
    undetected = set(faults)
    inputs = [b for _, _, b in model.pis if isinstance(b, int)] + [f["q"] for f in model.flops]
    obs = model.observe()
    kept = []
    for r in range(rounds):
        if not undetected:
            break
        mask = (1 << batch) - 1
        stim = {b: rnd.getrandbits(batch) for b in inputs}
        good = model.simulate(stim, mask)
        chosen = set()
        for f in sorted(undetected, key=str):
            bad = model.simulate(stim, mask, fault=f, base=good)
            diff = 0
            for o in obs:
                diff |= good.get(o, 0) ^ bad.get(o, 0)
            if diff:
                undetected.discard(f)
                chosen.add((diff & -diff).bit_length() - 1)   # first detecting pattern
        for p in sorted(chosen):
            kept.append({b: (stim[b] >> p) & 1 for b in inputs})
        if not chosen and r >= 3:
            break
    total = len(faults)
    return {"faults": total, "detected": total - len(undetected),
            "coverage_pct": round(100.0 * (total - len(undetected)) / total, 2) if total else None,
            "patterns": kept, "undetected": sorted(map(str, undetected))[:50]}


def expected_responses(model: Model, patterns: list[dict]) -> list[dict]:
    res = []
    for pat in patterns:
        v = model.simulate(dict(pat), 1)
        res.append({"po": {f"{n}[{i}]": v.get(b, 0) if isinstance(b, int) else int(b == "1") for n, i, b in model.pos},
                    "capture": [v.get(f["d"], 0) if isinstance(f["d"], int) else int(f["d"] == "1") for f in model.flops]})
    return res


# ------------------------------------------------------------------ scan testbench
def scan_testbench(model: Model, chain: list[dict], patterns: list[dict], top: str, out: Path) -> Path:
    """Verilog testbench that loads, captures and unloads every pattern through the chain."""
    flop_by_inst = {f["inst"]: f for f in model.flops}
    order = [flop_by_inst[c["inst"]] for c in chain]       # chain position k -> flop
    exp = expected_responses(model, patterns)
    model_cap_index = {f["inst"]: k for k, f in enumerate(model.flops)}
    widths = {n: len(p["bits"]) for n, p in model.ports.items()}
    lines = ["`timescale 1ns/1ps", "module scan_tb;"]
    for n, p in model.ports.items():
        if n in ("scan_en", "scan_in", "scan_out"):
            continue
        w = f"[{widths[n] - 1}:0] " if widths[n] > 1 else ""
        lines.append(f"  {'reg' if p['direction'] == 'input' else 'wire'} {w}{n};")
    lines += ["  reg scan_en = 0, scan_in = 0; wire scan_out;", "  integer errors = 0;",
              f"  {top} dut (" + ", ".join(f".{n}({n})" for n in list(model.ports) + ["scan_en", "scan_in", "scan_out"]) + ");",
              "  task pulse; begin #50 clk = 1; #50 clk = 0; end endtask",
              "  task chk(input got, input expv, input [8*24-1:0] what); begin",
              "    if (got !== expv) begin errors = errors + 1;",
              "      if (errors <= 5) $display(\"SCAN MISMATCH %0s got=%b exp=%b t=%0t\", what, got, expv, $time); end",
              "  end endtask", "  initial begin", "    clk = 0;"]
    for k, (pat, e) in enumerate(zip(patterns, exp)):
        load = [pat[f["q"]] for f in order]
        lines.append(f"    // pattern {k}")
        lines.append("    scan_en = 1;")
        for bit in reversed(load):
            lines.append(f"    scan_in = 1'b{bit}; pulse;")
        lines.append("    scan_en = 0;")
        for n, i, b in model.pis:
            if n in ("scan_en", "scan_in"):
                continue
            sel = f"[{i}]" if widths[n] > 1 else ""
            lines.append(f"    {n}{sel} = 1'b{pat.get(b, 0) if isinstance(b, int) else int(b == '1')};")
        lines.append("    #50;")
        for name, val in e["po"].items():
            n, i = name.split("[")[0], int(name.split("[")[1][:-1])
            if n == "scan_out":
                continue
            sel = f"[{i}]" if widths[n] > 1 else ""
            lines.append(f"    chk({n}{sel}, 1'b{val}, \"p{k} {name}\");")
        lines.append("    pulse; scan_en = 1; #50;")
        cap = [e["capture"][model_cap_index[f["inst"]]] for f in order]
        for j, bit in enumerate(reversed(cap)):
            lines.append(f"    chk(scan_out, 1'b{bit}, \"p{k} so{j}\"); pulse; #50;")
    lines += ["    if (errors == 0) $display(\"SCAN TEST PASSED\");",
              "    else $display(\"SCAN TEST FAILED: %0d mismatches\", errors);", "    $finish;", "  end", "endmodule"]
    out.write_text("\n".join(lines) + "\n")
    return out


def tie_off_file(out: Path) -> Path:
    """Holds scan_en and scan_in at 0 in the functional gate-level simulation."""
    out.write_text("module scan_tie_off;\n  initial begin\n    force tb.dut.scan_en = 1'b0;\n"
                   "    force tb.dut.scan_in = 1'b0;\n  end\nendmodule\n")
    return out
