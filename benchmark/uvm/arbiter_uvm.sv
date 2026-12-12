`timescale 1ns/1ps
`include "uvm_macros.svh"

package arbiter_types;
    typedef struct packed {
        bit rst, ready;
        bit [15:0] level;
        bit scan;
        bit [31:0] scan_address;
        bit [7:0] length;
        bit wr;
        bit [31:0] wr_address;
        bit [15:0] data;
        bit refresh;
    } drive_t;

    typedef struct packed {
        bit valid;
        bit [1:0] op;
        bit [31:0] address;
        bit [15:0] data;
        bit [7:0] length;
    } request_t;
endpackage

interface arbiter_if(input bit clk);
    import arbiter_types::*;
    bit sampling;
    drive_t drive;
    request_t result;
    logic scan_ready, write_ready, refresh_ready;
endinterface

package arbiter_uvm;
    import uvm_pkg::*;
    import arbiter_types::*;

    class cycle_item extends uvm_sequence_item;
        `uvm_object_utils(cycle_item)
        drive_t stimulus;
        int cycle;
        bit [2:0] accepted;
        request_t consumed, registered;
        function new(string name = "cycle_item"); super.new(name); endfunction
    endclass

    class replay_sequence extends uvm_sequence #(cycle_item);
        `uvm_object_utils(replay_sequence)
        function new(string name = "replay_sequence"); super.new(name); endfunction
        task body();
            int file = $fopen("stimulus.txt", "r");
            int read_count;
            int unsigned reset, ready, level, scan, scan_address, length, wr, wr_address, data, refresh;
            cycle_item item;
            if (!file) `uvm_fatal("FILE", "Missing stimulus.txt")
            while (!$feof(file)) begin
                item = cycle_item::type_id::create("item");
                read_count = $fscanf(file, "%d %d %d %d %d %d %d %d %d %d\n",
                                     reset, ready, level, scan, scan_address, length, wr, wr_address, data, refresh);
                if (read_count == -1) break;
                if (read_count != 10) `uvm_fatal("FILE", "Invalid stimulus cycle")
                item.stimulus = '{1'(reset), 1'(ready), 16'(level), 1'(scan), scan_address, 8'(length),
                                  1'(wr), wr_address, 16'(data), 1'(refresh)};
                start_item(item);
                finish_item(item);
            end
            $fclose(file);
        endtask
    endclass

    class stimulus_driver extends uvm_driver #(cycle_item);
        `uvm_component_utils(stimulus_driver)
        virtual arbiter_if vif;
        function new(string name, uvm_component parent); super.new(name, parent); endfunction
        function void build_phase(uvm_phase phase);
            super.build_phase(phase);
            if (!uvm_config_db#(virtual arbiter_if)::get(this, "", "vif", vif))
                `uvm_fatal("VIF", "Driver virtual interface")
        endfunction
        task run_phase(uvm_phase phase);
            cycle_item item;
            forever begin
                seq_item_port.get_next_item(item);
                @(negedge vif.clk);
                vif.drive = item.stimulus;
                vif.sampling = 1;
                @(posedge vif.clk);
                #2;
                vif.sampling = 0;
                seq_item_port.item_done();
            end
        endtask
    endclass

    class boundary_monitor extends uvm_monitor;
        `uvm_component_utils(boundary_monitor)
        virtual arbiter_if vif;
        uvm_analysis_port #(cycle_item) analysis_port;
        int cycle;
        function new(string name, uvm_component parent);
            super.new(name, parent);
            analysis_port = new("analysis_port", this);
        endfunction
        function void build_phase(uvm_phase phase);
            super.build_phase(phase);
            if (!uvm_config_db#(virtual arbiter_if)::get(this, "", "vif", vif))
                `uvm_fatal("VIF", "Monitor virtual interface")
        endfunction
        task run_phase(uvm_phase phase);
            cycle_item item;
            forever begin
                @(posedge vif.clk);
                if (vif.sampling) begin
                    item = cycle_item::type_id::create("observation");
                    item.cycle = cycle++;
                    item.stimulus = vif.drive;
                    item.accepted = vif.drive.rst ? 0 : {vif.drive.refresh && vif.refresh_ready,
                                                        vif.drive.wr && vif.write_ready,
                                                        vif.drive.scan && vif.scan_ready};
                    item.consumed = !vif.drive.rst && vif.drive.ready && vif.result.valid ? vif.result : '0;
                    #1;
                    item.registered = vif.result.valid ? vif.result : '0;
                    analysis_port.write(item);
                end
            end
        endtask
    endclass

    class arbiter_scoreboard extends uvm_subscriber #(cycle_item);
        `uvm_component_utils(arbiter_scoreboard)
        localparam int WATERMARK = 4, CAP = 2;
        request_t queued;
        int writes, cycles;
        bit failed, previous_stall;
        int below_hits, equal_hits, above_hits, cap_hits, below_cap_hits, triple_hits;
        int stall_hits, release_hits, refill_hits, reset_hits, fallback_hits, refresh_release_hits, cap_read_hits;

        covergroup traffic with function sample(int level_bin, bit cap, bit stalled, bit triple, bit refill);
            option.per_instance = 1;
            watermark: coverpoint level_bin { bins below = {0}; bins equal = {1}; bins above = {2}; }
            write_cap: coverpoint cap;
            output_stall: coverpoint stalled;
            simultaneous: coverpoint triple;
            consume_refill: coverpoint refill;
        endgroup

        function new(string name, uvm_component parent);
            super.new(name, parent);
            traffic = new;
        endfunction

        function void write(cycle_item observed);
            drive_t tx = observed.stimulus;
            request_t consumed = '0;
            bit [2:0] accepted = 0;
            string checker_id = "registered_request";
            bit stalled = queued.valid && !tx.ready;
            bit triple = tx.scan && tx.wr && tx.refresh;
            int relation = 32'(tx.level) < WATERMARK ? 0 : (32'(tx.level) == WATERMARK ? 1 : 2);
            if (failed) return;
            cycles++;
            if (tx.rst) begin
                reset_hits += 32'(queued.valid);
                queued = '0;
                writes = 0;
                previous_stall = 0;
            end else begin
                if (tx.ready) consumed = queued;
                stall_hits += 32'(stalled && !previous_stall);
                release_hits += 32'(previous_stall && tx.ready);
                triple_hits += 32'(triple);
                traffic.sample(relation, writes >= CAP, stalled, triple, consumed.valid && (tx.scan || tx.wr || tx.refresh));
                if (!stalled) begin
                    cap_hits += 32'(writes >= CAP);
                    below_cap_hits += 32'(writes < CAP);
                    below_hits += 32'(tx.scan && tx.wr && !tx.refresh && relation == 0);
                    equal_hits += 32'(tx.scan && tx.wr && !tx.refresh && relation == 1);
                    above_hits += 32'(tx.scan && tx.wr && !tx.refresh && relation == 2);
                    queued = '0;
                    if (tx.refresh) begin
                        queued = '{1, 2'd2, 0, 0, 0};
                        accepted = 4;
                        refresh_release_hits += 32'(previous_stall);
                    end else if (tx.scan && (relation == 0 || writes >= CAP || !tx.wr)) begin
                        queued = '{1, 2'd0, tx.scan_address, 0, tx.length};
                        accepted = 1;
                        fallback_hits += 32'(relation != 0 && writes < CAP && !tx.wr);
                        cap_read_hits += 32'(relation != 0 && writes >= CAP && tx.wr);
                    end else if (tx.wr) begin
                        queued = '{1, 2'd1, tx.wr_address, tx.data, 0};
                        accepted = 2;
                    end
                    refill_hits += 32'(consumed.valid && accepted != 0);
                    if (accepted == 2) begin
                        if (writes < CAP) writes++;
                    end else if (accepted != 0) writes = 0;
                end
                previous_stall = stalled;
            end
            if (accepted != observed.accepted || consumed != observed.consumed || queued != observed.registered) begin
                failed = 1;
                if (consumed != observed.consumed)
                    checker_id = "downstream_transaction";
                else if (accepted != observed.accepted) begin
                    checker_id = "source_acceptance";
                    if (relation == 1 && accepted == 2 && tx.scan && tx.wr && !tx.refresh && !stalled)
                        checker_id = "watermark_equal_acceptance";
                end
                `uvm_error("SCOREBOARD", $sformatf("UVMCHECK %s %0d %0d %0d", checker_id, observed.cycle,
                                                  accepted, observed.accepted))
            end
        endfunction

        function void report_phase(uvm_phase phase);
            `uvm_info("RESULT", $sformatf("UVMRESULT %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                                         failed, cycles, below_hits, equal_hits, above_hits, below_cap_hits,
                                         cap_hits, triple_hits, stall_hits, release_hits, refill_hits, reset_hits,
                                         fallback_hits, refresh_release_hits, cap_read_hits), UVM_NONE)
        endfunction
    endclass

    class arbiter_env extends uvm_env;
        `uvm_component_utils(arbiter_env)
        uvm_sequencer #(cycle_item) sequencer;
        stimulus_driver driver;
        boundary_monitor monitor;
        arbiter_scoreboard scoreboard;
        function new(string name, uvm_component parent); super.new(name, parent); endfunction
        function void build_phase(uvm_phase phase);
            super.build_phase(phase);
            sequencer = new("sequencer", this);
            driver = stimulus_driver::type_id::create("driver", this);
            monitor = boundary_monitor::type_id::create("monitor", this);
            scoreboard = arbiter_scoreboard::type_id::create("scoreboard", this);
        endfunction
        function void connect_phase(uvm_phase phase);
            super.connect_phase(phase);
            driver.seq_item_port.connect(sequencer.seq_item_export);
            monitor.analysis_port.connect(scoreboard.analysis_export);
        endfunction
    endclass

    class arbiter_test extends uvm_test;
        `uvm_component_utils(arbiter_test)
        arbiter_env env;
        function new(string name, uvm_component parent); super.new(name, parent); endfunction
        function void build_phase(uvm_phase phase);
            super.build_phase(phase);
            env = arbiter_env::type_id::create("env", this);
        endfunction
        task run_phase(uvm_phase phase);
            replay_sequence sequence_to_run = replay_sequence::type_id::create("sequence_to_run");
            phase.raise_objection(this);
            sequence_to_run.start(env.sequencer);
            phase.drop_objection(this);
        endtask
    endclass
endpackage

`define CONNECT_DUT(TYPE, INST, N) \
    TYPE #(.READ_FIFO_LOW_WATER(4), .MAX_CONSECUTIVE_WRITES(2)) INST ( \
        .clk, .rst(bus.drive.rst), .memory_ready(bus.drive.ready), .read_fifo_level(bus.drive.level), \
        .scanout_valid(bus.drive.scan), .scanout_address(bus.drive.scan_address), \
        .scanout_data_len(bus.drive.length), .scanout_ready(scan_ready[N]), \
        .write_valid(bus.drive.wr), .write_address(bus.drive.wr_address), .write_data(bus.drive.data), \
        .write_ready(write_ready[N]), .refresh_valid(bus.drive.refresh), .refresh_ready(refresh_ready[N]), \
        .memory_valid(results[N].valid), .memory_operation(results[N].op), .memory_address(results[N].address), \
        .memory_write_data(results[N].data), .memory_data_len(results[N].length));

module arbiter_uvm_top;
    import uvm_pkg::*;
    import arbiter_types::*;
    import arbiter_uvm::*;
    bit clk, injected;
    request_t results[2];
    logic [1:0] scan_ready, write_ready, refresh_ready;
    arbiter_if bus(clk);
    always #5 clk = !clk;
    assign bus.result = results[injected];
    assign bus.scan_ready = scan_ready[injected];
    assign bus.write_ready = write_ready[injected];
    assign bus.refresh_ready = refresh_ready[injected];
    `CONNECT_DUT(framebuffer_arbiter, clean, 0)
    `CONNECT_DUT(framebuffer_arbiter_injected, faulty, 1)
    initial begin
        injected = $test$plusargs("injected");
        $dumpfile(injected ? "injected.vcd" : "clean.vcd");
        $dumpvars(0, arbiter_uvm_top);
        uvm_config_db#(virtual arbiter_if)::set(null, "*", "vif", bus);
        run_test("arbiter_test");
    end
endmodule
`undef CONNECT_DUT
