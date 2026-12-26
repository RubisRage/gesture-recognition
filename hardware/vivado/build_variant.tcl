# build_variant.tcl - parameterised Phase 3 Vivado project generator.
#
# Invocation (one single-purpose project):
#   vivado -mode batch -nojournal -nolog -source hardware/vivado/build_variant.tcl \
#       -tclargs <project> <model> <filter> <source> <stage> <jobs>
#
#   project : gesture_{cnn|snn}_{raw|fir|iir}_{live|replay}
#   model   : cnn | snn
#   filter  : raw | fir | iir
#   source  : live | replay
#   stage   : bd | full   (bd = build/validate/save BD only; full = synth+impl+bitstream+XSA)
#   jobs    : parallel jobs for Vivado runs (default 4)
#
# Each project instantiates exactly one model core, at most one filter and
# exactly one source front end.  No runtime model/filter/source mux exists.
# The frozen contract is in docs/13-phase3-plan.md.

if {[llength $argv] < 5} {
    error "usage: build_variant.tcl <project> <model> <filter> <source> <stage> ?jobs?"
}
set project_name [lindex $argv 0]
set model        [string tolower [lindex $argv 1]]
set filter       [string tolower [lindex $argv 2]]
set source       [string tolower [lindex $argv 3]]
set stage        [string tolower [lindex $argv 4]]
set jobs         [expr {[llength $argv] >= 6 ? [lindex $argv 5] : 4}]

if {![string match "gesture_*" $project_name]} {
    error "unexpected project name: $project_name"
}
set script_dir [file dirname [file normalize [info script]]]
set root       [file normalize [file join $script_dir ../..]]
set project_dir [file join $root hardware vivado projects $project_name]
set results_dir [file join $root results vivado $project_name]
file mkdir $project_dir
file mkdir $results_dir
file mkdir [file join $root results vivado logs]

# ---------------------------------------------------------------------------
# Project setup
# ---------------------------------------------------------------------------
close_project -quiet
create_project $project_name $project_dir -part xc7z020clg400-1 -force
set_property target_language VHDL [current_project]

# PYNQ-Z2 board part (board store installed with Vivado 2026.1)
set board_store [file normalize [file join $::env(HOME) .Xilinx/Vivado/2026.1/xhub/board_store/xilinx_board_store]]
if {[file exists $board_store]} {
    set_param board.repoPaths [list $board_store]
    set_property board_part_repo_paths [list $board_store] [current_project]
}
set_property board_part tul.com.tw:pynq-z2:part0:1.0 [current_project]

# HLS IP catalogue: exactly the selected model/filter condition (plus IIR HLS
# block only for iir variants).  No superset catalogue is used.
set repo_paths [list [file join $root hardware/hls/${model}_accel/build_${filter}/hls/impl/ip]]
if {$filter eq "iir"} {
    lappend repo_paths [file join $root hardware/hls/iir_filter/build_syn/hls/impl/ip]
}
set_property ip_repo_paths $repo_paths [current_project]
update_ip_catalog -rebuild

# Phase 3 PL source/filter/ring/control RTL (including all six thin wrappers;
# only the selected one is instantiated in the block design).
set rtl_files [glob -nocomplain [file join $root hardware/rtl *.vhd]]
add_files -norecurse $rtl_files
# Phase 3 RTL is compiled as VHDL-2008 in simulation (xvhdl -2008); match it
# here so out-port reads and 2008 constructs synthesize identically.
foreach f $rtl_files {
    set_property file_type {VHDL 2008} [get_files $f]
}

# Physical pin constraints only exist on live variants.
if {$source eq "live"} {
    add_files -fileset constrs_1 -norecurse [file join $root hardware/constraints/pynq_z2_live_io.xdc]
}

# ---------------------------------------------------------------------------
# Block design
# ---------------------------------------------------------------------------
create_bd_design design_1

# ---- PS7 configured by the PYNQ-Z2 board preset --------------------------
# FCLK0 = 100 MHz, UART0 MIO14/15, DDR and fixed IO from the preset.
create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7 processing_system7_0
apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 \
    -config {make_external "FIXED_IO, DDR" apply_board_preset "1" Master "Disable" Slave "Disable"} \
    [get_bd_cells processing_system7_0]
set_property -dict [list \
    CONFIG.PCW_USE_M_AXI_GP0 {1} \
    CONFIG.PCW_EN_CLK0_PORT {1} \
    CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ {100} \
    CONFIG.PCW_USE_FABRIC_INTERRUPT {0} \
] [get_bd_cells processing_system7_0]

# ---- 100 MHz AXI domain reset --------------------------------------------
create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset rst_ps7_0_100M
connect_bd_net [get_bd_pins processing_system7_0/FCLK_CLK0] [get_bd_pins rst_ps7_0_100M/slowest_sync_clk]
connect_bd_net [get_bd_pins processing_system7_0/FCLK_RESET0_N] [get_bd_pins rst_ps7_0_100M/ext_reset_in]

# ---- Live-only 5 MHz acquisition clock and reset -------------------------
if {$source eq "live"} {
    create_bd_cell -type ip -vlnv xilinx.com:ip:clk_wiz clk_wiz_0
    set_property -dict [list \
        CONFIG.PRIM_IN_FREQ {100.000} \
        CONFIG.PRIM_SOURCE {No_buffer} \
        CONFIG.CLKOUT1_USED {true} \
        CONFIG.CLKOUT1_REQUESTED_OUT_FREQ {5.000} \
        CONFIG.USE_RESET {false} \
        CONFIG.USE_LOCKED {true} \
    ] [get_bd_cells clk_wiz_0]
    connect_bd_net [get_bd_pins processing_system7_0/FCLK_CLK0] [get_bd_pins clk_wiz_0/clk_in1]

    create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset rst_imu_5M
    connect_bd_net [get_bd_pins clk_wiz_0/clk_out1] [get_bd_pins rst_imu_5M/slowest_sync_clk]
    connect_bd_net [get_bd_pins processing_system7_0/FCLK_RESET0_N] [get_bd_pins rst_imu_5M/ext_reset_in]
    connect_bd_net [get_bd_pins clk_wiz_0/locked] [get_bd_pins rst_imu_5M/dcm_locked]
}

# ---- Variant-specific PL control/source/filter/ring wrapper ---------------
set pl_entity gesture_pl_${filter}_${source}
create_bd_cell -type module -reference $pl_entity u_pl
set model_id [expr {$model eq "snn" ? 1 : 0}]
if {[llength [get_property -quiet CONFIG.MODEL_ID [get_bd_cells u_pl]]] > 0} {
    set_property -dict [list CONFIG.MODEL_ID $model_id] [get_bd_cells u_pl]
} else {
    # Some Vivado releases expose module generics without the CONFIG. prefix.
    if {[llength [get_property -quiet MODEL_ID [get_bd_cells u_pl]]] > 0} {
        set_property MODEL_ID $model_id [get_bd_cells u_pl]
    } else {
        puts "WARNING: MODEL_ID property not found on u_pl; checking available properties"
        report_property [get_bd_cells u_pl]
        error "cannot set MODEL_ID generic on $pl_entity"
    }
}
puts "PL wrapper $pl_entity MODEL_ID=$model_id"

set fclk [get_bd_pins processing_system7_0/FCLK_CLK0]
set aresetn [get_bd_pins rst_ps7_0_100M/peripheral_aresetn]

# ---- One model core, its input BRAM and control ---------------------------
set model_vlnv "xilinx.com:hls:${model}_accel_${filter}:1.0"
create_bd_cell -type ip -vlnv $model_vlnv model_core
puts "Model core $model_vlnv instantiated as model_core"

# Model input BRAM: 2048 x 32 = 8 KB, byte-addressed, single AXI BRAM port.
# The quantized 150x6 int16 window starts at byte offset 0x100.
create_bd_cell -type ip -vlnv xilinx.com:ip:blk_mem_gen model_input_bram
set_property -dict [list \
    CONFIG.Memory_Type {Single_Port_RAM} \
    CONFIG.Write_Width_A {32} \
    CONFIG.Write_Depth_A {2048} \
    CONFIG.Read_Width_A {32} \
    CONFIG.Enable_32bit_Address {true} \
    CONFIG.Use_Byte_Write_Enable {true} \
    CONFIG.Enable_A {Use_ENA_Pin} \
    CONFIG.EN_SAFETY_CKT {false} \
] [get_bd_cells model_input_bram]

create_bd_cell -type ip -vlnv xilinx.com:ip:axi_bram_ctrl input_bram_ctrl
set_property -dict [list \
    CONFIG.SINGLE_PORT_BRAM {1} \
    CONFIG.DATA_WIDTH {32} \
    CONFIG.PROTOCOL {AXI4} \
] [get_bd_cells input_bram_ctrl]
connect_bd_intf_net [get_bd_intf_pins input_bram_ctrl/BRAM_PORTA] [get_bd_intf_pins model_input_bram/BRAM_PORTA]

# ---- Ring 0 BRAM (16 KB, 1024 slots x 4 words) ----------------------------
# True dual-port: port A native write from the PL ring writer, port B AXI.
create_bd_cell -type ip -vlnv xilinx.com:ip:blk_mem_gen ring0_bram
set_property -dict [list \
    CONFIG.Memory_Type {True_Dual_Port_RAM} \
    CONFIG.Write_Width_A {32} \
    CONFIG.Write_Depth_A {4096} \
    CONFIG.Read_Width_A {32} \
    CONFIG.Write_Width_B {32} \
    CONFIG.Read_Width_B {32} \
    CONFIG.Enable_32bit_Address {true} \
    CONFIG.Use_Byte_Write_Enable {true} \
    CONFIG.Enable_A {Use_ENA_Pin} \
    CONFIG.Enable_B {Use_ENB_Pin} \
    CONFIG.EN_SAFETY_CKT {false} \
] [get_bd_cells ring0_bram]
create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant const_zero_1b
set_property -dict [list CONFIG.CONST_VAL {0} CONFIG.CONST_WIDTH {1}] [get_bd_cells const_zero_1b]
connect_bd_net $fclk [get_bd_pins ring0_bram/clka]
connect_bd_net [get_bd_pins const_zero_1b/dout] [get_bd_pins ring0_bram/rsta]
connect_bd_net [get_bd_pins u_pl/ring0_bram_en] [get_bd_pins ring0_bram/ena]
connect_bd_net [get_bd_pins u_pl/ring0_bram_we] [get_bd_pins ring0_bram/wea]
connect_bd_net [get_bd_pins u_pl/ring0_bram_addr] [get_bd_pins ring0_bram/addra]
connect_bd_net [get_bd_pins u_pl/ring0_bram_din] [get_bd_pins ring0_bram/dina]

create_bd_cell -type ip -vlnv xilinx.com:ip:axi_bram_ctrl ring0_bram_ctrl
set_property -dict [list \
    CONFIG.SINGLE_PORT_BRAM {1} \
    CONFIG.DATA_WIDTH {32} \
    CONFIG.PROTOCOL {AXI4} \
] [get_bd_cells ring0_bram_ctrl]
connect_bd_intf_net [get_bd_intf_pins ring0_bram_ctrl/BRAM_PORTA] [get_bd_intf_pins ring0_bram/BRAM_PORTB]

# ---- Live filtered variants also keep a raw (unfiltered) ring 1 -----------
set has_ring1 0
if {$source eq "live" && $filter ne "raw"} {
    set has_ring1 1
    create_bd_cell -type ip -vlnv xilinx.com:ip:blk_mem_gen ring1_bram
    set_property -dict [list \
        CONFIG.Memory_Type {True_Dual_Port_RAM} \
        CONFIG.Write_Width_A {32} \
        CONFIG.Write_Depth_A {4096} \
        CONFIG.Read_Width_A {32} \
        CONFIG.Write_Width_B {32} \
        CONFIG.Read_Width_B {32} \
        CONFIG.Enable_32bit_Address {true} \
        CONFIG.Use_Byte_Write_Enable {true} \
        CONFIG.Enable_A {Use_ENA_Pin} \
        CONFIG.Enable_B {Use_ENB_Pin} \
        CONFIG.EN_SAFETY_CKT {false} \
    ] [get_bd_cells ring1_bram]
    create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant const_zero_1b_r1
    set_property -dict [list CONFIG.CONST_VAL {0} CONFIG.CONST_WIDTH {1}] [get_bd_cells const_zero_1b_r1]
    connect_bd_net $fclk [get_bd_pins ring1_bram/clka]
    connect_bd_net [get_bd_pins const_zero_1b_r1/dout] [get_bd_pins ring1_bram/rsta]
    connect_bd_net [get_bd_pins u_pl/ring1_bram_en] [get_bd_pins ring1_bram/ena]
    connect_bd_net [get_bd_pins u_pl/ring1_bram_we] [get_bd_pins ring1_bram/wea]
    connect_bd_net [get_bd_pins u_pl/ring1_bram_addr] [get_bd_pins ring1_bram/addra]
    connect_bd_net [get_bd_pins u_pl/ring1_bram_din] [get_bd_pins ring1_bram/dina]

    create_bd_cell -type ip -vlnv xilinx.com:ip:axi_bram_ctrl ring1_bram_ctrl
    set_property -dict [list \
        CONFIG.SINGLE_PORT_BRAM {1} \
        CONFIG.DATA_WIDTH {32} \
        CONFIG.PROTOCOL {AXI4} \
    ] [get_bd_cells ring1_bram_ctrl]
    connect_bd_intf_net [get_bd_intf_pins ring1_bram_ctrl/BRAM_PORTA] [get_bd_intf_pins ring1_bram/BRAM_PORTB]
}

# ---- Optional filter: FIR Compiler or IIR HLS block ------------------------
if {$filter eq "fir"} {
    # Deterministic derived real COE (frozen Q15 coefficients / 32768).
    set coe_src [file join $root results fir_compiler fir_real.coe]
    set coe_dst [file join $project_dir fir_real.coe]
    file copy -force $coe_src $coe_dst
    file copy -force $coe_src [file join $results_dir fir_real.coe]

    create_bd_cell -type ip -vlnv xilinx.com:ip:fir_compiler:7.2 fir_compiler_0
    set fircell [get_bd_cells fir_compiler_0]
    set_property -dict [list \
        CONFIG.CoefficientSource {COE_File} \
        CONFIG.Coefficient_File $coe_dst \
    ] $fircell
    foreach {k v} {
        Filter_Type Single_Rate
        Rate_Change_Type Integer
        Coefficient_Sign Signed
        Coefficient_Structure Symmetric
        Coefficient_Sets 1
        Quantization Quantize_Only
        Coefficient_Width 16
        Coefficient_Fractional_Bits 15
        Data_Width 16
        Data_Fractional_Bits 0
        Output_Rounding_Mode Convergent_Rounding_to_Even
        Output_Width 17
        Number_Channels 6
        Channel_Sequence Basic
        Clock_Frequency 100
        Has_ARESETn true
        M_DATA_Has_TREADY true
        DATA_Has_TLAST Not_Required
    } {
        set_property CONFIG.$k $v $fircell
    }
    connect_bd_net $fclk [get_bd_pins fir_compiler_0/aclk]
    connect_bd_net [get_bd_pins u_pl/fir_aresetn] [get_bd_pins fir_compiler_0/aresetn]
    connect_bd_net [get_bd_pins u_pl/fir_s_tvalid] [get_bd_pins fir_compiler_0/s_axis_data_tvalid]
    connect_bd_net [get_bd_pins fir_compiler_0/s_axis_data_tready] [get_bd_pins u_pl/fir_s_tready]
    connect_bd_net [get_bd_pins u_pl/fir_s_tdata] [get_bd_pins fir_compiler_0/s_axis_data_tdata]
    connect_bd_net [get_bd_pins fir_compiler_0/m_axis_data_tvalid] [get_bd_pins u_pl/fir_m_tvalid]
    connect_bd_net [get_bd_pins u_pl/fir_m_tready] [get_bd_pins fir_compiler_0/m_axis_data_tready]
    connect_bd_net [get_bd_pins fir_compiler_0/m_axis_data_tdata] [get_bd_pins u_pl/fir_m_tdata]
}

if {$filter eq "iir"} {
    create_bd_cell -type ip -vlnv xilinx.com:hls:iir_filter:1.0 iir_filter_0
    connect_bd_net $fclk [get_bd_pins iir_filter_0/ap_clk]
    connect_bd_net [get_bd_pins u_pl/iir_ap_rst_n] [get_bd_pins iir_filter_0/ap_rst_n]
    connect_bd_net [get_bd_pins u_pl/iir_ap_start] [get_bd_pins iir_filter_0/ap_start]
    connect_bd_net [get_bd_pins iir_filter_0/ap_done] [get_bd_pins u_pl/iir_ap_done]
    connect_bd_net [get_bd_pins iir_filter_0/ap_idle] [get_bd_pins u_pl/iir_ap_idle]
    connect_bd_net [get_bd_pins iir_filter_0/ap_ready] [get_bd_pins u_pl/iir_ap_ready]
    connect_bd_net [get_bd_pins u_pl/iir_in_tdata] [get_bd_pins iir_filter_0/in_stream_TDATA]
    connect_bd_net [get_bd_pins u_pl/iir_in_tvalid] [get_bd_pins iir_filter_0/in_stream_TVALID]
    connect_bd_net [get_bd_pins iir_filter_0/in_stream_TREADY] [get_bd_pins u_pl/iir_in_tready]
    connect_bd_net [get_bd_pins u_pl/iir_in_tkeep] [get_bd_pins iir_filter_0/in_stream_TKEEP]
    connect_bd_net [get_bd_pins u_pl/iir_in_tstrb] [get_bd_pins iir_filter_0/in_stream_TSTRB]
    connect_bd_net [get_bd_pins u_pl/iir_in_tlast] [get_bd_pins iir_filter_0/in_stream_TLAST]
    connect_bd_net [get_bd_pins iir_filter_0/out_stream_TDATA] [get_bd_pins u_pl/iir_out_tdata]
    connect_bd_net [get_bd_pins iir_filter_0/out_stream_TVALID] [get_bd_pins u_pl/iir_out_tvalid]
    connect_bd_net [get_bd_pins u_pl/iir_out_tready] [get_bd_pins iir_filter_0/out_stream_TREADY]
    connect_bd_net [get_bd_pins iir_filter_0/out_stream_TKEEP] [get_bd_pins u_pl/iir_out_tkeep]
    connect_bd_net [get_bd_pins iir_filter_0/out_stream_TSTRB] [get_bd_pins u_pl/iir_out_tstrb]
    connect_bd_net [get_bd_pins iir_filter_0/out_stream_TLAST] [get_bd_pins u_pl/iir_out_tlast]
    connect_bd_net [get_bd_pins u_pl/iir_reset_arm] [get_bd_pins iir_filter_0/reset_arm]
    connect_bd_net [get_bd_pins u_pl/iir_warm_start] [get_bd_pins iir_filter_0/warm_start]
    connect_bd_net [get_bd_pins iir_filter_0/framing_error] [get_bd_pins u_pl/iir_framing_error]
}

# ---- Live external SPI/LED pins and 5 MHz connections ---------------------
if {$source eq "live"} {
    connect_bd_net [get_bd_pins clk_wiz_0/clk_out1] [get_bd_pins u_pl/clk5]
    connect_bd_net [get_bd_pins rst_imu_5M/peripheral_aresetn] [get_bd_pins u_pl/rst5_n]

    create_bd_port -dir I miso
    connect_bd_net [get_bd_ports miso] [get_bd_pins u_pl/miso]
    foreach {port pin} {
        mosi          u_pl/mosi
        sclk          u_pl/sclk
        cs            u_pl/cs
        cfg_done      u_pl/cfg_done
        timeout_error u_pl/timeout_error
        busy          u_pl/busy
    } {
        create_bd_port -dir O $port
        connect_bd_net [get_bd_ports $port] [get_bd_pins $pin]
    }
}

# ---- Single AXI SmartConnect ----------------------------------------------
# SI0 = PS M_AXI_GP0, SI1 = model m_axi_gmem.
# MI0 = model input BRAM, MI1 = model control, MI2 = gesture_axi_ctrl,
# MI3 = ring0 BRAM, MI4 (live filtered only) = ring1 BRAM.
set num_mi [expr {$has_ring1 ? 5 : 4}]
create_bd_cell -type ip -vlnv xilinx.com:ip:smartconnect smartconnect_0
set_property -dict [list CONFIG.NUM_SI {2} CONFIG.NUM_MI $num_mi] [get_bd_cells smartconnect_0]

connect_bd_intf_net [get_bd_intf_pins processing_system7_0/M_AXI_GP0] [get_bd_intf_pins smartconnect_0/S00_AXI]
connect_bd_intf_net [get_bd_intf_pins model_core/m_axi_gmem] [get_bd_intf_pins smartconnect_0/S01_AXI]
connect_bd_intf_net [get_bd_intf_pins smartconnect_0/M00_AXI] [get_bd_intf_pins input_bram_ctrl/S_AXI]
connect_bd_intf_net [get_bd_intf_pins smartconnect_0/M01_AXI] [get_bd_intf_pins model_core/s_axi_control]
connect_bd_intf_net [get_bd_intf_pins smartconnect_0/M02_AXI] [get_bd_intf_pins u_pl/s_axi]
connect_bd_intf_net [get_bd_intf_pins smartconnect_0/M03_AXI] [get_bd_intf_pins ring0_bram_ctrl/S_AXI]
if {$has_ring1} {
    connect_bd_intf_net [get_bd_intf_pins smartconnect_0/M04_AXI] [get_bd_intf_pins ring1_bram_ctrl/S_AXI]
}

# ---- AXI-domain clocks and resets -----------------------------------------
connect_bd_net $fclk [get_bd_pins processing_system7_0/M_AXI_GP0_ACLK]
connect_bd_net $fclk [get_bd_pins smartconnect_0/aclk]
connect_bd_net $fclk [get_bd_pins input_bram_ctrl/s_axi_aclk]
connect_bd_net $fclk [get_bd_pins ring0_bram_ctrl/s_axi_aclk]
connect_bd_net $fclk [get_bd_pins model_core/ap_clk]
connect_bd_net $fclk [get_bd_pins u_pl/s_axi_aclk]
if {$has_ring1} {
    connect_bd_net $fclk [get_bd_pins ring1_bram_ctrl/s_axi_aclk]
}

connect_bd_net $aresetn [get_bd_pins smartconnect_0/aresetn]
connect_bd_net $aresetn [get_bd_pins input_bram_ctrl/s_axi_aresetn]
connect_bd_net $aresetn [get_bd_pins ring0_bram_ctrl/s_axi_aresetn]
connect_bd_net $aresetn [get_bd_pins model_core/ap_rst_n]
connect_bd_net $aresetn [get_bd_pins u_pl/s_axi_aresetn]
if {$has_ring1} {
    connect_bd_net $aresetn [get_bd_pins ring1_bram_ctrl/s_axi_aresetn]
}

# ---------------------------------------------------------------------------
# Address map (contract in docs/13-phase3-plan.md)
# ---------------------------------------------------------------------------
set ps_space /processing_system7_0/Data
set hls_space /model_core/Data_m_axi_gmem

set model_ctrl_seg [lindex [get_bd_addr_segs -of_objects [get_bd_intf_pins model_core/s_axi_control]] 0]
set pl_ctrl_segs   [get_bd_addr_segs -of_objects [get_bd_intf_pins u_pl/s_axi]]
if {[llength $pl_ctrl_segs] != 1} {
    puts "u_pl/s_axi address segments: $pl_ctrl_segs"
    error "expected exactly one address segment on u_pl/s_axi"
}
set pl_ctrl_seg [lindex $pl_ctrl_segs 0]

# PS PS7 data space covers every slave in the variant.
assign_bd_address -target_address_space $ps_space -offset 0x40000000 -range 8K \
    [get_bd_addr_segs input_bram_ctrl/S_AXI/Mem0]
assign_bd_address -target_address_space $ps_space -offset 0x40004000 -range 16K \
    [get_bd_addr_segs ring0_bram_ctrl/S_AXI/Mem0]
if {$has_ring1} {
    assign_bd_address -target_address_space $ps_space -offset 0x40008000 -range 16K \
        [get_bd_addr_segs ring1_bram_ctrl/S_AXI/Mem0]
}
assign_bd_address -target_address_space $ps_space -offset 0x43C00000 -range 64K \
    $model_ctrl_seg
assign_bd_address -target_address_space $ps_space -offset 0x43C10000 -range 4K \
    $pl_ctrl_seg

# HLS master sees only the model input BRAM; all other slaves are excluded.
assign_bd_address -target_address_space $hls_space -offset 0x40000000 -range 8K \
    [get_bd_addr_segs input_bram_ctrl/S_AXI/Mem0]
set other_segs [list \
    $model_ctrl_seg \
    $pl_ctrl_seg \
    [get_bd_addr_segs ring0_bram_ctrl/S_AXI/Mem0]]
if {$has_ring1} {
    lappend other_segs [get_bd_addr_segs ring1_bram_ctrl/S_AXI/Mem0]
}
foreach seg $other_segs {
    exclude_bd_addr_seg -target_address_space $hls_space $seg
}

validate_bd_design
save_bd_design

# Dump the resolved address map for the build summary and non-overlap check.
set fp [open [file join $results_dir ${project_name}_address_map.txt] w]
puts $fp "# segment,offset,range"
foreach space [get_bd_addr_spaces -quiet] {
    foreach seg [get_bd_addr_segs -quiet -of_objects $space] {
        set pa [get_property PATH $seg]
        if {$pa eq ""} { continue }
        set of [get_property OFFSET $seg]
        set rg [get_property RANGE $seg]
        puts $fp "$pa,$of,$rg"
    }
}
close $fp

puts "BD_VALIDATED project=$project_name model=$model filter=$filter source=$source has_ring1=$has_ring1"

if {$stage eq "bd"} {
    puts "BUILD_VARIANT_BD_DONE $project_name"
    close_project
    return
}

# ---------------------------------------------------------------------------
# Wrapper and top-level
# ---------------------------------------------------------------------------
make_wrapper -files [get_files design_1.bd] -top
set wrapper_file [file join $project_dir ${project_name}.gen sources_1 bd design_1 hdl design_1_wrapper.vhd]
if {![file exists $wrapper_file]} {
    set wrapper_candidates [get_files -quiet -filter {NAME =~ "design_1_wrapper.vhd"}]
    if {[llength $wrapper_candidates] > 0} {
        set wrapper_file [lindex $wrapper_candidates 0]
    } else {
        error "design_1_wrapper.vhd not found after make_wrapper"
    }
}
add_files -norecurse $wrapper_file
set_property top design_1_wrapper [current_fileset]
update_compile_order -fileset sources_1
save_bd_design

# Copy the generated FIR MIF for bit-exact coefficient verification.
if {$filter eq "fir"} {
    set mif_found [glob -nocomplain [file join $project_dir ${project_name}.gen sources_1 bd design_1 ip design_1_fir_compiler_0_0 *.mif]]
    if {[llength $mif_found] == 0} {
        set mif_found [glob -nocomplain [file join $project_dir ${project_name}.gen sources_1 bd design_1 ip design_1_fir_compiler_0_0 *.mif]]
    }
    if {[llength $mif_found] == 0} {
        puts "WARNING: FIR MIF not found under generated BD IP directory yet"
    } else {
        set mif_src [lindex $mif_found 0]
        file copy -force $mif_src [file join $results_dir ${project_name}.mif]
        puts "FIR_MIF_FOUND $mif_src"
    }
}

# ---------------------------------------------------------------------------
# Synthesis, implementation, bitstream, reports and XSA
# ---------------------------------------------------------------------------
if {[llength [get_runs -quiet synth_1]] == 0} {
    create_run synth_1 -flow {Vivado Synthesis 2026} -constrset constrs_1
}
launch_runs synth_1 -jobs $jobs
wait_on_run synth_1
if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} {
    error "Synthesis failed for $project_name (status: [get_property STATUS [get_runs synth_1]])"
}

open_run synth_1 -name synth_1
report_utilization -file [file join $results_dir ${project_name}_synth_utilization.rpt]
report_utilization -hierarchical -file [file join $results_dir ${project_name}_synth_utilization_hierarchical.rpt]
report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 \
    -file [file join $results_dir ${project_name}_synth_timing_summary.rpt]
close_design

# Re-copy the FIR MIF after synthesis if the IP output was generated later.
if {$filter eq "fir"} {
    set mif_found [glob -nocomplain [file join $project_dir ${project_name}.gen sources_1 bd design_1 ip design_1_fir_compiler_0_0 *.mif]]
    if {[llength $mif_found] > 0} {
        file copy -force [lindex $mif_found 0] [file join $results_dir ${project_name}.mif]
    }
}

if {[llength [get_runs -quiet impl_1]] == 0} {
    create_run impl_1 -parent_run synth_1 -flow {Vivado Implementation 2026}
} else {
    reset_run impl_1
}
launch_runs impl_1 -to_step write_bitstream -jobs $jobs
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {
    error "Implementation/bitstream failed for $project_name (status: [get_property STATUS [get_runs impl_1]])"
}

open_run impl_1 -name impl_1
report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 \
    -file [file join $results_dir ${project_name}_timing_summary.rpt]
report_timing -delay_type max -max_paths 10 -nworst 1 \
    -file [file join $results_dir ${project_name}_timing_setup.rpt]
report_timing -delay_type min -max_paths 10 -nworst 1 \
    -file [file join $results_dir ${project_name}_timing_hold.rpt]
report_utilization -file [file join $results_dir ${project_name}_utilization.rpt]
report_utilization -hierarchical -file [file join $results_dir ${project_name}_utilization_hierarchical.rpt]
report_clock_utilization -file [file join $results_dir ${project_name}_clock_utilization.rpt]
report_route_status -file [file join $results_dir ${project_name}_route_status.rpt]
report_drc -file [file join $results_dir ${project_name}_drc.rpt]
report_power -file [file join $results_dir ${project_name}_power.rpt]

set wns [get_property SLACK [get_timing_paths -delay_type max -max_paths 1 -nworst 1]]
set whs [get_property SLACK [get_timing_paths -delay_type min -max_paths 1 -nworst 1]]
set fp [open [file join $results_dir ${project_name}_timing_slack.txt] w]
puts $fp "WNS=$wns"
puts $fp "WHS=$whs"
close $fp

set bit_src [file join $project_dir ${project_name}.runs impl_1 design_1_wrapper.bit]
if {![file exists $bit_src]} {
    set bit_candidates [glob -nocomplain [file join $project_dir ${project_name}.runs impl_1 *.bit]]
    if {[llength $bit_candidates] == 0} {
        error "bitstream not found under impl_1"
    }
    set bit_src [lindex $bit_candidates 0]
}
file copy -force $bit_src [file join $results_dir ${project_name}.bit]

set xsa_dst [file join $results_dir ${project_name}.xsa]
write_hw_platform -fixed -include_bit -force -file $xsa_dst
puts "XSA_EXPORTED $xsa_dst"
puts "BUILD_VARIANT_DONE $project_name WNS=$wns WHS=$whs"
close_project
