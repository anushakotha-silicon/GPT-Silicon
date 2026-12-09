# Post-route signoff analysis in OpenROAD: STA, activity-based power, IR drop and EM.
set top $::env(TOP)
set out $::env(OUT_DIR)
read_lef $::env(TECH_LEF)
read_lef $::env(CELL_LEF)
read_liberty $::env(LIB)
read_def $out/$top.def
read_sdc $::env(SDC)
set_propagated_clock [all_clocks]
read_spef $out/$top.spef

if {[info exists ::env(VCD)] && [file exists $::env(VCD)]} {
    read_power_activities -scope $::env(VCD_SCOPE) -vcd $::env(VCD)
    puts "GPTS_METRIC activity_source vcd"
} else {
    set_power_activity -input -activity 0.2
    puts "GPTS_METRIC activity_source default_0.2"
}
report_power > $out/power.rpt
set fp [open $out/power.rpt r]; set p [read $fp]; close $fp
regexp -line {^Total\s+([-+.eE0-9]+)\s+([-+.eE0-9]+)\s+([-+.eE0-9]+)\s+([-+.eE0-9]+)} $p -> pint psw pleak ptot
puts "GPTS_METRIC power_internal_w $pint"
puts "GPTS_METRIC power_switching_w $psw"
puts "GPTS_METRIC power_leakage_w $pleak"
puts "GPTS_METRIC power_total_w $ptot"
puts "GPTS_METRIC wns [sta::worst_slack -max]"
puts "GPTS_METRIC hold_wns [sta::worst_slack -min]"

set_pdnsim_net_voltage -net VPWR -voltage $::env(VDD)
set_pdnsim_net_voltage -net VGND -voltage 0
foreach net {VPWR VGND} {
    analyze_power_grid -net $net -outfile $out/ir_$net.csv -enable_em -em_outfile $out/em_$net.csv
}

# ---- tapeout collateral views
write_sdf -corner default -divider . $out/$top.sdf
write_timing_model -library_name ${top}_lib -cell_name $top $out/$top.lib
write_abstract_lef $out/$top.lef
puts "GPTS_METRIC collateral_views written"
exit
