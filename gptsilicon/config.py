"""Paths to tools and the PDK. Override any of these with environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

FLOW_DIR = Path(__file__).parent / "flow"


@dataclass
class PDK:
    root: Path
    name: str = "sky130A"
    lib_name: str = "sky130_fd_sc_hd"
    corner: str = "tt_025C_1v80"

    @property
    def ref(self) -> Path:
        return self.root / self.name / "libs.ref" / self.lib_name

    @property
    def tech(self) -> Path:
        return self.root / self.name / "libs.tech"

    @property
    def liberty(self) -> Path:
        return self.ref / "lib" / f"{self.lib_name}__{self.corner}.lib"

    @property
    def tech_lef(self) -> Path:
        return self.ref / "techlef" / f"{self.lib_name}__nom.tlef"

    @property
    def cell_lef(self) -> Path:
        return self.ref / "lef" / f"{self.lib_name}.lef"

    @property
    def cell_gds(self) -> Path:
        return self.ref / "gds" / f"{self.lib_name}.gds"

    @property
    def cell_spice(self) -> Path:
        return self.ref / "spice" / f"{self.lib_name}.spice"

    @property
    def cell_verilog(self) -> Path:
        return self.ref / "verilog"

    @property
    def tracks_info(self) -> Path:
        return self.tech / "openlane" / self.lib_name / "tracks.info"

    @property
    def no_synth_cells(self) -> Path:
        return self.tech / "openlane" / self.lib_name / "no_synth.cells"

    @property
    def magicrc(self) -> Path:
        return self.tech / "magic" / f"{self.name}.magicrc"

    @property
    def netgen_setup(self) -> Path:
        return self.tech / "netgen" / f"{self.name}_setup.tcl"


def get_pdk(name: str = "sky130A") -> PDK:
    root = Path(os.environ.get("PDK_ROOT", "/opt/pdks/sky130"))
    return PDK(root=root, name=name)


def tool(name: str) -> str:
    """Resolve a tool binary; GPTS_<NAME> env var wins, else PATH."""
    return os.environ.get(f"GPTS_{name.upper()}", name)
