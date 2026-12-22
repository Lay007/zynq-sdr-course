# Out-of-context place and route of fir_q15_stream. Run from an empty directory:
#   vivado -mode batch -source vivado_fir_q15_stream.tcl -tclargs OUT TAPS ARCH ROUNDING ACC_W
if {[llength $argv] != 5} { error "Pass OUT TAPS ARCH ROUNDING ACC_W" }
lassign $argv out taps arch rounding width
set out [file normalize $out]
set root [file normalize [file join [file dirname [info script]] ..]]
set part xc7z020clg400-2
set name "t${taps}_a${arch}_r${rounding}_w${width}"
file mkdir $out
set_param general.maxThreads 2

create_project -in_memory -part $part
read_verilog -sv [file join $root blocks block_05_fpga_hdl_flow rtl fir_q15_stream.sv]
# Same 10 ns clock and zero external delays as the four-tap comparison.
read_xdc [file join $root tools fir_architectures_ooc.xdc]
synth_design -top fir_q15_stream -part $part -mode out_of_context \
    -generic TAPS=$taps -generic ARCH=$arch -generic ROUNDING=$rounding -generic ACC_W=$width
report_utilization -file [file join $out ${name}_synth_utilization.rpt]
report_timing_summary -delay_type min_max -file [file join $out ${name}_synth_timing.rpt]
opt_design
place_design
route_design
report_utilization -file [file join $out ${name}_utilization.rpt]
report_timing_summary -delay_type min_max -file [file join $out ${name}_timing.rpt]
report_route_status -file [file join $out ${name}_route.rpt]
