// Synthetic command/result fixture. The interface and arithmetic are local to this example.
module job_mmio (
    input logic clk, rst, go,
    input logic [7:0] operand,
    output logic accept, busy, done,
    output logic [15:0] result
);
    logic [7:0] saved;
    assign accept = go && !busy && !rst;

    always_ff @(posedge clk) begin
        if (rst) begin
            saved <= 0;
            busy <= 0;
            done <= 0;
            result <= 0;
        end else if (accept) begin
            saved <= operand;
            busy <= 1;
            done <= 0;
        end else if (busy) begin
            busy <= 0;
            done <= 1;
            result <= 16'(saved) * 16'd3;
        end
    end
endmodule
