set_device -name GW2AR-18C GW2AR-LV18QN88C8/I7
foreach name {sync_fifo framebuffer_read_prefetch framebuffer_write_queue framebuffer_arbiter sdram_pixel_adapter tang_read_path} {
    add_file [file normalize "$name.sv"]
}
add_file [file normalize tang_read_path.cst]
add_file [file normalize tang_read_path.sdc]
set_option -synthesis_tool gowinsynthesis
set_option -top_module tang_read_path
set_option -verilog_std sysv2017
set_option -output_base_name tang_read_path
run all
