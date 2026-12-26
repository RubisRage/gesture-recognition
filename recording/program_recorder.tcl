# Program the PYNQ-Z2 with the recorder bitstream and recorder firmware (xsdb).
#
#   1. reset the PS
#   2. configure the PL with recording/hw/design_1_wrapper.bit
#   3. initialise the PS (PLLs, clocks, DDR, MIO/UART) with ps7_init.tcl
#   4. download and start recorder_app.elf on Cortex-A9 #0
#
# Run through recording/program_recorder.sh (sources Vitis/settings64.sh first).
set root [file normalize [file join [file dirname [file normalize [info script]]] ..]]
set bit "$root/recording/hw/design_1_wrapper.bit"
set elf "$root/recording/vitis/recorder_app/build/recorder_app.elf"
set ps7 "$root/recording/vitis/recorder_app/_ide/psinit/ps7_init.tcl"
if {![file exists $ps7]} {
    set alt "$root/recording/vitis/recorder_platform/hw/ps7_init.tcl"
    if {[file exists $alt]} { set ps7 $alt }
}

if {![file exists $bit]} { puts "ERROR: missing bitstream $bit"; exit 1 }
if {![file exists $elf]} { puts "ERROR: missing ELF $elf (run: vitis -s recording/build_recorder.py)"; exit 1 }
if {![file exists $ps7]} { puts "ERROR: missing ps7_init.tcl"; exit 1 }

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
puts "INFO: RECORDER BOARD PROGRAMMED (UART /dev/ttyUSB1, 921600 baud)"
disconnect
exit
