# mac8 datasheet

8-bit unsigned multiply-accumulate unit, the smallest building block of a matrix-multiply engine (the kind of unit Jalapeno-class accelerators tile).

Run `20261209-045205-fp-reuse`: 12 of 15 signoff checks pass (see SIGNOFF_CHECKLIST.md). Process sky130A / sky130_fd_sc_hd.

| Parameter | Value |
| --- | --- |
| Die size | 125.92 x 125.92 um |
| Standard-cell area | 4347.0 um2 (40% core utilisation) |
| Target clock | 50.0 MHz |
| Fmax (typical corner) | 87.0 MHz |
| Setup / hold WNS | 8.501 / 0.392 ns |
| Power at target clock | 0.000449 W (vcd activity) |
| Leakage | 4.4e-09 W |
| Worst static IR drop | 0.005% of VDD |
| Supply | VPWR 1.8 V, VGND 0 V (met4 pins) |
| Scan | 25 flops in 1 chain, 43 patterns, 99.81% stuck-at coverage |

## Pins

| Pin | Dir | Width | Description |
| --- | --- | --- | --- |
| clk | in | 1 | rising-edge clock |
| rst_n | in | 1 | active-low synchronous reset, clears acc and valid |
| clr | in | 1 | when 1, acc <= a*b if en else 0 (start a new dot product) |
| en | in | 1 | when 1, accumulate a*b this cycle |
| a | in | 8 | unsigned operand |
| b | in | 8 | unsigned operand |
| acc | out | 24 | registered accumulator, wraps modulo 2^24 |
| valid | out | 1 | registered; 1 in the cycle after any en=1 |
| scan_en | in | 1 | scan shift enable (DFT) |
| scan_in | in | 1 | scan chain input (DFT) |
| scan_out | out | 1 | scan chain output (DFT) |
