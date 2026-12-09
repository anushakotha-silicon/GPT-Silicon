# mac8 datasheet

8-bit unsigned multiply-accumulate unit, the smallest building block of a matrix-multiply engine (the kind of unit Jalapeno-class accelerators tile).

Run `20261209-045544-u0.6-ddef-adef`: 12 of 15 signoff checks pass (see SIGNOFF_CHECKLIST.md). Process sky130A / sky130_fd_sc_hd.

| Parameter | Value |
| --- | --- |
| Die size | 111.73 x 111.73 um |
| Standard-cell area | 4677.0 um2 (57% core utilisation) |
| Target clock | 50.0 MHz |
| Fmax (typical corner) | 89.5 MHz |
| Setup / hold WNS | 8.826 / 0.351 ns |
| Power at target clock | 0.000407 W (vcd activity) |
| Leakage | 3.49e-09 W |
| Worst static IR drop | 0.009% of VDD |
| Supply | VPWR 1.8 V, VGND 0 V (met4 pins) |
| Scan | 25 flops in 1 chain, 47 patterns, 99.42% stuck-at coverage |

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
