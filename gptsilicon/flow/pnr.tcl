# OpenROAD physical design: floorplan -> PDN -> place -> CTS -> route.
# All inputs come from environment variables set by gptsilicon/tools.py.
proc env_or {name default} { if {[info exists ::env($name)]} { return $::env($name) } { return $default } }
set top      $::env(TOP)
set out      $::env(OUT_DIR)
set util     [env_or CORE_UTIL 0.45]
set density  [env_or PL_DENSITY 0.6]
set aspect   [env_or ASPECT 1.0]
set margin   [env_or CORE_MARGIN 10]

read_lef $::env(TECH_LEF)
read_lef $::env(CELL_LEF)
read_liberty $::env(LIB)
read_verilog $::env(NETLIST)
link_design $top
read_sdc $::env(SDC)

# ---- floorplan
if {[info exists ::env(FLOORPLAN_DEF)] && $::env(FLOORPLAN_DEF) ne ""} {
    # Frozen floorplan: reuse die/core size, rows, tracks and pin locations
    # from an earlier run, so an RTL change does not redo the floorplan.
    read_def -floorplan_initialize $::env(FLOORPLAN_DEF)
    puts "GPTS_METRIC floorplan reused"
} else {
    initialize_floorplan -utilization [expr {$util * 100}] -aspect_ratio $aspect \
        -core_space $margin -site unithd
    source $::env(TRACKS_TCL)
    set_pin_length -hor_length 4 -ver_length 4
    place_pins -hor_layers met3 -ver_layers met2
    puts "GPTS_METRIC floorplan new"
}
write_def $out/$top.floorplan.def
set block [ord::get_db_block]
set dbu [$block getDefUnits]
set die [$block getDieArea]
puts "GPTS_METRIC die_w_um [expr {double([$die xMax] - [$die xMin]) / $dbu}]"
puts "GPTS_METRIC die_h_um [expr {double([$die yMax] - [$die yMin]) / $dbu}]"
tapcell -distance 14 -tapcell_master sky130_fd_sc_hd__tapvpwrvgnd_1 \
    -endcap_master sky130_fd_sc_hd__decap_3

# ---- power grid
add_global_connection -net VPWR -pin_pattern {^VPWR$} -power
add_global_connection -net VPWR -pin_pattern {^VPB$}
add_global_connection -net VGND -pin_pattern {^VGND$} -ground
add_global_connection -net VGND -pin_pattern {^VNB$}
global_connect
set_voltage_domain -name CORE -power VPWR -ground VGND
define_pdn_grid -name grid -voltage_domains CORE -pins {met4}
add_pdn_stripe -grid grid -layer met1 -width 0.48 -followpins
add_pdn_stripe -grid grid -layer met4 -width 1.6 -pitch 27.14 -offset 6.0 -extend_to_core_ring
add_pdn_ring -grid grid -layers {met4 met5} -widths 1.6 -spacings 1.6 -core_offsets 2.0
add_pdn_connect -grid grid -layers {met1 met4}
add_pdn_connect -grid grid -layers {met4 met5}
pdngen

# ---- placement
set_wire_rc -signal -layer met2
set_wire_rc -clock -layer met5
global_placement -density $density
estimate_parasitics -placement
repair_design
detailed_placement

# ---- clock tree
clock_tree_synthesis -root_buf sky130_fd_sc_hd__clkbuf_16 \
    -buf_list {sky130_fd_sc_hd__clkbuf_4 sky130_fd_sc_hd__clkbuf_8}
set_propagated_clock [all_clocks]
estimate_parasitics -placement
repair_timing
detailed_placement
filler_placement {sky130_ef_sc_hd__decap_12 sky130_fd_sc_hd__decap_8 sky130_fd_sc_hd__decap_6 sky130_fd_sc_hd__decap_4 sky130_fd_sc_hd__decap_3 sky130_fd_sc_hd__fill_2 sky130_fd_sc_hd__fill_1}
global_connect
check_placement

# ---- routing
set_routing_layers -signal met1-$::env(TOP_ROUTE_LAYER) -clock met1-$::env(TOP_ROUTE_LAYER)
global_route -guide_file $out/route.guide -congestion_iterations 50
detailed_route -output_drc $out/route_drc.rpt -bottom_routing_layer met1 -top_routing_layer $::env(TOP_ROUTE_LAYER) -verbose 0
# post-route parasitics with OpenRCX
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file $::env(RCX_RULES)
write_spef $out/$top.spef
read_spef $out/$top.spef

# ---- reports (parsed by tools.py)
puts "GPTS_METRIC wns [sta::worst_slack -max]"
puts "GPTS_METRIC tns [sta::total_negative_slack -max]"
puts "GPTS_METRIC hold_wns [sta::worst_slack -min]"
report_design_area
report_power
report_checks -path_delay max -format full_clock_expanded -digits 3 > $out/timing_max.rpt
report_checks -path_delay min -digits 3 > $out/timing_min.rpt

write_def $out/$top.def
write_verilog $out/$top.pnr.v
write_verilog -include_pwr_gnd $out/$top.pnr_pwr.v
exit
