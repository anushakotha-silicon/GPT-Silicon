"""Fast unit tests (no EDA tools needed)."""
from pathlib import Path

from gptsilicon import kpis
from gptsilicon.agents import _block
from gptsilicon.tools import floorplan_only


def test_block_extraction():
    assert _block("x\n```verilog\nmodule m; endmodule\n```\n", "verilog").startswith("module m")


def test_floorplan_only_strips_netlist(tmp_path: Path):
    src = tmp_path / "a.def"
    src.write_text("DIEAREA ( 0 0 ) ( 10 10 ) ;\nCOMPONENTS 1 ;\n- u1 inv ;\nEND COMPONENTS\n"
                   "PINS 1 ;\n- a + NET a ;\nEND PINS\nNETS 1 ;\n- a ( PIN a ) ;\nEND NETS\nEND DESIGN\n")
    out = floorplan_only(src, tmp_path / "b.def").read_text()
    assert "COMPONENTS" not in out and "NETS 1" not in out and "PINS 1" in out


def test_kpis_all_segments_present():
    spec = {"targets": {"clock_period_ns": 20}, "product": {"segment": "gpu"}}
    metrics = {"pnr": {"wns_ns": 5.0, "die_w_um": 100, "die_h_um": 100},
               "signoff": {"power_total_w": 1e-3, "wns_ns": 5.0}}
    k = kpis.compute(metrics, spec)
    assert set(k["segments"]) == set(kpis.SEGMENTS)
    fmax = next(x for x in k["common"] if x["name"] == "Fmax (setup)")["value"]
    assert abs(fmax - 1000 / 15) < 0.1
