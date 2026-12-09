# Magic: build GDS from DEF + cell GDS, run full DRC, extract for LVS.
set top $::env(TOP)
set out $::env(OUT_DIR)
drc off
gds readonly true
gds rescale false
gds read $::env(CELL_GDS)
lef read $::env(TECH_LEF_MAGIC)
def read $out/$top.def
load $top
select top cell
gds write $out/$top.gds
puts "GPTS_GDS_WRITTEN"
# DRC
drc euclidean on
drc style drc(full)
drc on
drc check
drc catchup
set n [drc list count total]
puts "GPTS_METRIC drc_count $n"
set fp [open $out/magic_drc.rpt w]
foreach {rule boxes} [drc listall why] { puts $fp "$rule [llength $boxes]" }
close $fp
# extraction for LVS
extract do local
extract all
ext2spice lvs
ext2spice -o $out/$top.ext.spice
quit -noprompt
