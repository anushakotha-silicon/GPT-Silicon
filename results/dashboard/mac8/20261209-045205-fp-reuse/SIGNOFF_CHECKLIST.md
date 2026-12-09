# Signoff checklist: mac8 (20261209-045205-fp-reuse)

| Check | Result | Evidence |
| --- | --- | --- |
| RTL simulation passes | PASS | Icarus |
| Code coverage >= 90% | PASS | 100.0% |
| Gate-level functional sim passes | PASS | routed netlist, unit delay |
| Setup timing met | PASS | WNS 8.501 ns |
| Hold timing met | PASS | hold WNS 0.392 ns |
| Routing DRC clean | PASS | OpenROAD detailed router |
| Magic DRC clean | PASS | full deck |
| LVS clean | PASS | Circuits match uniquely. |
| IR drop < 5% VDD | PASS | 0.005% |
| Scan chain inserted | PASS | 25 flops |
| Stuck-at fault coverage >= 95% | PASS | 99.81% |
| Scan patterns pass on routed netlist | PASS | 43 patterns |
| Antenna check | OPEN | not run yet (milestone M2) |
| Density / fill check | OPEN | not run yet (milestone M2) |
| Multi-corner timing (ss/ff) | OPEN | typical corner only (milestone M2) |
