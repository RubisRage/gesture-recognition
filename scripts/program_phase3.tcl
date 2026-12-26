# Program the PYNQ-Z2 with one Phase 3 variant bitstream + firmware ELF (xsdb).
# tclargs: <project>   e.g. gesture_cnn_raw_replay
if {$argc < 1} { puts "ERROR: usage: program_phase3.tcl <project>"; exit 1 }
set project [lindex $argv 0]
set root [file normalize [file join [file dirname [file normalize [info script]]] ..]]
set bit "$root/results/vivado/$project/$project.bit"
set elf "$root/results/firmware/$project.elf"
set ps7 "$root/vitis/${project}_platform/hw/sdt/ps7_init.tcl"
if {![file exists $bit]} { puts "ERROR: missing bitstream $bit"; exit 1 }
if {![file exists $elf]} { puts "ERROR: missing ELF $elf"; exit 1 }
if {![file exists $ps7]} { puts "ERROR: missing ps7_init.tcl $ps7"; exit 1 }

connect
puts "INFO: reset system"
targets -set -nocase -filter {name =~ "APU*"}
rst -system
after 2000
puts "INFO: program PL: $bit"
targets -set -nocase -filter {name =~ "xc7z020"}
fpga -file $bit
puts "INFO: PS initialisation"
targets -set -nocase -filter {name =~ "APU*"}
source $ps7
ps7_init
ps7_post_config
puts "INFO: download $elf"
targets -set -nocase -filter {name =~ "*Cortex-A9 MPCore #0*"}
rst -processor
dow $elf
con
after 500
puts "INFO: PC = [rrd pc]"
puts "INFO: PHASE3 BOARD PROGRAMMED: $project (UART /dev/ttyUSB1, 921600 baud)"
disconnect
exit
