## Micro-architecture: mac8

- One pipeline stage: inputs are combinational into a 8x8 unsigned multiplier,
  added to the 24-bit accumulator register; acc and valid are flops.
- Critical path: 8x8 multiplier (~16-bit partial product tree) + 24-bit adder.
  On sky130_fd_sc_hd this is roughly 6-9 ns, comfortably inside the 20 ns target,
  so no extra pipeline stage is needed.
- Expected size: ~400-700 standard cells, about 4,000-8,000 um^2 of cell area.
- Verification plan: self-checking testbench with a cycle-accurate reference
  model, directed tests (reset, clr with/without en, max operands, wrap-around)
  plus 2,000 random cycles.
