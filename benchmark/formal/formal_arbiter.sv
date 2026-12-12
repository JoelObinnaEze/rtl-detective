module formal_arbiter (
    input logic clk, rst, memory_ready, scanout_valid, write_valid, refresh_valid,
    input logic [15:0] read_fifo_level, write_data,
    input logic [31:0] scanout_address, write_address,
    input logic [7:0] scanout_data_len
);
    localparam integer WATERMARK = 4;
    localparam integer WRITE_CAP = 2;
    logic memory_valid, scanout_ready, write_ready, refresh_ready;
    logic [1:0] memory_operation;
    logic [31:0] memory_address;
    logic [15:0] memory_write_data;
    logic [7:0] memory_data_len;
    logic past_valid = 0;
    logic [$clog2(WRITE_CAP+1)-1:0] missed_opportunities = 0;
    wire [2:0] accepted = {refresh_valid && refresh_ready, write_valid && write_ready,
                           scanout_valid && scanout_ready};
    wire slot_available = !memory_valid || memory_ready;
    wire selection_opportunity = slot_available && scanout_valid && !refresh_valid;

    framebuffer_arbiter #(.READ_FIFO_LOW_WATER(WATERMARK), .MAX_CONSECUTIVE_WRITES(WRITE_CAP)) dut (.*);

    always @(posedge clk) begin
        past_valid <= 1;
        // The witness starts with one reset edge. Source requests are idle during reset.
        assume(rst == !past_valid);
        if (rst) assume(!scanout_valid && !write_valid && !refresh_valid);
        if (past_valid && !rst && !$past(rst)) begin
            if ($past(scanout_valid && !scanout_ready))
                assume(scanout_valid && $stable({scanout_address, scanout_data_len}));
            if ($past(write_valid && !write_ready))
                assume(write_valid && $stable({write_address, write_data}));
            if ($past(refresh_valid && !refresh_ready)) assume(refresh_valid);
            if ($past(memory_valid && !memory_ready)) begin
                stalled_payload: assert(memory_valid && $stable({memory_operation, memory_address,
                                                                memory_write_data, memory_data_len}));
            end
        end
        if (!rst) begin
            one_source: assert($onehot0(accepted));
            no_stalled_acceptance: assert(slot_available || accepted == 0);
            if (selection_opportunity && missed_opportunities == WRITE_CAP)
                scanout_service: assert(accepted[0]);
            stall_reached: cover(memory_valid && !memory_ready);
            contention_reached: cover(selection_opportunity && write_valid);
            capped_service_reached: cover(selection_opportunity && write_valid &&
                                          missed_opportunities == WRITE_CAP && accepted[0]);
        end

        if (rst || !scanout_valid || accepted[0] || accepted[2])
            missed_opportunities <= 0;
        else if (selection_opportunity && missed_opportunities < WRITE_CAP)
            missed_opportunities <= missed_opportunities + 1;
    end
endmodule
