`timescale 1ns/1ps

module tb_job_mmio;
    bit clk, rst, go;
    bit [7:0] operand;
    logic accept, busy, done;
    logic [15:0] result;
    int cycle;
    job_mmio dut (.*);

    task automatic expect_result(input bit condition, input string checker_id,
                                 input int expected, input int observed);
        if (!condition) $display("CHECK %s %0d %0d %0d", checker_id, cycle, expected, observed);
    endtask

    task automatic step(input bit reset, start, input bit [7:0] value, input bit accepted, occupied, complete,
                        input int expected_result);
        rst = reset;
        go = start;
        operand = value;
        #5;
        expect_result(accept == accepted, "command_acceptance", 32'(accepted), 32'(accept));
        clk = 1;
        #1;
        expect_result(busy == occupied, "busy", 32'(occupied), 32'(busy));
        expect_result(done == complete, "completion", 32'(complete), 32'(done));
        expect_result(32'(result) == expected_result, "result_readback", expected_result, 32'(result));
        #4;
        clk = 0;
        cycle++;
    endtask

    initial begin
        $dumpfile("trace.vcd");
        $dumpvars(0, tb_job_mmio);
        step(1, 0, 0, 0, 0, 0, 0);
        step(0, 1, 9, 1, 1, 0, 0);
        step(0, 1, 5, 0, 0, 1, 27);
        step(0, 1, 5, 1, 1, 0, 27);
        step(1, 1, 5, 0, 0, 0, 0);
        step(0, 1, 255, 1, 1, 0, 0);
        step(0, 0, 0, 0, 0, 1, 765);
        $display("END %0d", cycle);
        $finish;
    end
endmodule
