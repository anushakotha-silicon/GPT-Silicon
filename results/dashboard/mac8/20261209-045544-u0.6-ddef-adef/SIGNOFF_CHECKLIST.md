# Signoff checklist: mac8 (20261209-045544-u0.6-ddef-adef)

| Check | Result | Evidence |
| --- | --- | --- |
| RTL simulation passes | PASS | Icarus |
| Code coverage >= 90% | PASS | 100.0% |
| Gate-level functional sim passes | PASS | routed netlist, unit delay |
| Setup timing met | PASS | WNS 8.826 ns |
| Hold timing met | PASS | hold WNS 0.351 ns |
| Routing DRC clean | PASS | OpenROAD detailed router |
| Magic DRC clean | PASS | full deck |
| LVS clean | PASS | Circuits match uniquely. |
| IR drop < 5% VDD | PASS | 0.009% |
| Scan chain inserted | PASS | 25 flops |
| Stuck-at fault coverage >= 95% | PASS | 99.42% |
| Scan patterns pass on routed netlist | PASS | 47 patterns |
| Antenna check | OPEN | not run yet (milestone M2) |
| Density / fill check | OPEN | not run yet (milestone M2) |
| Multi-corner timing (ss/ff) | OPEN | typical corner only (milestone M2) |
