Attempt 1 met timing (WNS +8.7 ns) and routed with 0 router violations, but Magic
reports 3 "Metal3 minimum area < 0.24um^2 (met3.6)" errors. Those come from short
met3 jogs between stacked M2M3 and M3M4 vias on signal nets; this router build does
not patch min-area on via stacks. The block is small and uncongested, so keep the
floorplan and route signals on met1-met3 only (met4/met5 stay for the power grid).

```json
{"core_utilization": 0.45, "placement_density": 0.6, "aspect_ratio": 1.0,
 "core_margin_um": 10, "top_routing_layer": "met3",
 "reason": "remove met3 via-stack jogs that violate met3.6 min area"}
```
