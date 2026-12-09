#!/usr/bin/env bash
# Install the open-source toolchain and the SKY130 PDK without root or Docker.
# Tools: conda packages from the litex-hub channel (one env per tool avoids
# solver conflicts). PDK: the ciel release of open_pdks sky130.
set -euo pipefail
PREFIX=${PREFIX:-/opt}
PDK_VERSION=${PDK_VERSION:-0fe599b2afb6708d281543108caf8310912f54af}

mkdir -p "$PREFIX/mm" "$PREFIX/edabin" "$PREFIX/pdks/sky130"
cd "$PREFIX/mm"
curl -sL https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.9.0-0.tar.bz2 | tar xj
for t in openroad yosys magic netgen iverilog verilator klayout; do
  ./bin/micromamba create -y -p "$PREFIX/eda-$t" -c litex-hub -c main --override-channels "$t"
  for b in "$PREFIX/eda-$t/bin/"{openroad,sta,yosys,yosys-abc,magic,netgen,iverilog,vvp,verilator,verilator_bin,verilator_coverage,klayout}; do
    [ -x "$b" ] || continue
    printf '#!/bin/sh\nexport PATH=%s/eda-%s/bin:$PATH\nexec %s "$@"\n' "$PREFIX" "$t" "$b" > "$PREFIX/edabin/$(basename "$b")"
    chmod +x "$PREFIX/edabin/$(basename "$b")"
  done
done
# The litex-hub verilator package hard-codes its build machine's python path.
sed -i 's|^PYTHON3 = .*|PYTHON3 = python3|' "$PREFIX/eda-verilator/share/verilator/include/verilated.mk"

python3 -m pip install --quiet zstandard
B=https://github.com/fossi-foundation/ciel-releases/releases/download/sky130-$PDK_VERSION
for f in common sky130_fd_sc_hd; do
  curl -sL "$B/$f.tar.zst" | python3 -c "
import sys, tarfile, zstandard
r = zstandard.ZstdDecompressor().stream_reader(sys.stdin.buffer)
tarfile.open(fileobj=r, mode='r|').extractall('$PREFIX/pdks/sky130', filter='data')"
done
echo "Done. export PATH=$PREFIX/edabin:\$PATH PDK_ROOT=$PREFIX/pdks/sky130"
