// Tang Nano 20K. Capture the seed-42 read path at full board clock speed,
// then send the complete trace over the onboard serial bridge.
module tang_read_path(input wire clk_27mhz, output wire uart_tx);
    localparam logic [31:0] BUILD_ID = 32'h00000000;
    localparam integer LAST_CYCLE = 37;
    wire clk;
    BUFG clock_buffer (.I(clk_27mhz), .O(clk));

    logic [7:0] startup = 0;
    logic [7:0] cycle = 0;
    wire rst = !startup[7];
    wire collecting = cycle <= LAST_CYCLE;

    always_ff @(posedge clk) begin
        if (rst) startup <= startup + 1'b1;
        else if (collecting) cycle <= cycle + 1'b1;
    end

    // Input schedule from the seed-42 bench. Cycle zero is the first
    // active rising edge following synchronous reset.
    wire start = cycle == 1;
    wire renderer_valid = cycle >= 2 && cycle <= 4;
    wire [1:0] offset = cycle[1:0] - 2'd2;
    wire refresh_valid = cycle >= 1 && cycle <= 3;
    wire refresh_release = cycle >= 3;
    wire busy_n = cycle <= 5 || cycle == 12 || cycle == 13 ||
                  cycle == 17 || cycle == 18 || cycle == 21 || cycle == 22 ||
                  cycle == 31 || cycle == 32 || cycle >= 35;
    wire ack = cycle == 9 || cycle == 16 || cycle == 20 || cycle == 24 || cycle == 34;
    wire beat = cycle == 10 || cycle == 11 || cycle == 27 || cycle == 30;

    wire scan_valid, scan_ready, fifo_valid, complete, response_valid, response_ready;
    wire [21:0] scan_address, queued_address;
    wire [7:0] scan_length, memory_length, command_length;
    wire [31:0] response_data, fifo_data, memory_address;
    wire [15:0] queued_data, memory_data;
    wire queued_valid, queued_ready, refresh_ready, committed, write_error, read_error;
    wire memory_valid, adapter_ready, read_n, write_n;
    wire [1:0] operation;
    wire [20:0] command_address;
    wire [3:0] command_mask;
    wire memory_ready = memory_valid && operation == 2 ? refresh_release : adapter_ready;
    logic [2:0] level;
    always_ff @(posedge clk) begin
        if (rst) level <= 0;
        else if (fifo_valid) level <= level + 1'b1;
    end

    framebuffer_read_prefetch #(
        .FRAME_PIXELS(8), .FIFO_DEPTH(8), .FIFO_LOW_WATER(4), .BURST_PIXELS(4)
    ) prefetch (
        .clk, .rst, .start_valid(start), .start_ready(), .start_pixel_address(22'd100),
        .active(), .complete, .fifo_write_level(level), .fifo_write_valid(fifo_valid),
        .fifo_write_ready(1'b1), .fifo_write_data(fifo_data),
        .request_valid(scan_valid), .request_ready(scan_ready),
        .request_pixel_address(scan_address), .request_data_len(scan_length),
        .response_valid, .response_ready, .response_read_data(response_data)
    );

    framebuffer_write_queue #(.FIFO_DEPTH(4), .MAX_OUTSTANDING_WRITES(2)) queue (
        .clk, .rst, .write_valid(renderer_valid), .write_ready(),
        .write_pixel_address(22'd1000 + 22'(offset)), .write_data(16'hb000 + 16'(offset)),
        .arbiter_valid(queued_valid), .arbiter_ready(queued_ready),
        .arbiter_pixel_address(queued_address), .arbiter_write_data(queued_data),
        .backend_write_committed(committed), .writes_committed(), .queue_count(),
        .outstanding_count(), .protocol_error(write_error)
    );

    framebuffer_arbiter #(.READ_FIFO_LOW_WATER(2), .MAX_CONSECUTIVE_WRITES(2)) arbiter (
        .clk, .rst, .read_fifo_level(16'(level)),
        .scanout_valid(scan_valid), .scanout_ready(scan_ready),
        .scanout_address(32'(scan_address)), .scanout_data_len(scan_length),
        .write_valid(queued_valid), .write_ready(queued_ready),
        .write_address(32'(queued_address)), .write_data(queued_data),
        .refresh_valid, .refresh_ready, .memory_valid, .memory_ready,
        .memory_operation(operation), .memory_address, .memory_write_data(memory_data),
        .memory_data_len(memory_length)
    );

    // Generate data from the actual registered adapter address, never the
    // expected address. Increment once for each accepted beat in a burst.
    logic [20:0] word_address;
    always_ff @(posedge clk) begin
        if (rst) word_address <= 0;
        else if (!read_n) word_address <= command_address;
        else if (beat) word_address <= word_address + 1'b1;
    end
    wire [15:0] pixel = 16'ha000 + {word_address[14:0], 1'b0} - 16'd100;
    sdram_pixel_adapter adapter (
        .clk, .rst, .request_valid(memory_valid && operation != 2),
        .request_ready(adapter_ready), .request_operation(operation),
        .request_pixel_address(memory_address[21:0]), .request_write_data(memory_data),
        .request_data_len(memory_length), .response_valid, .response_ready,
        .response_read_data(response_data), .write_committed(committed),
        .read_protocol_error(read_error), .controller_init_done(!rst),
        .controller_busy_n(busy_n), .controller_ack(ack), .controller_read_valid(beat),
        .controller_read_data({pixel + 16'd1, pixel}), .controller_write_n(write_n),
        .controller_read_n(read_n), .controller_address(command_address),
        .controller_data_len(command_length), .controller_data_mask(command_mask),
        .controller_write_data()
    );

    wire [15:0] flags = {operation, memory_valid, memory_ready, scan_valid, scan_ready,
                         refresh_valid, refresh_ready, read_n, write_n, ack, complete,
                         fifo_valid, committed, write_error, read_error};
    logic [191:0] samples [0:LAST_CYCLE];
    logic [5:0] row = 0;
    logic [191:0] sample;
    always_ff @(posedge clk) begin
        if (!rst && collecting)
            samples[cycle[5:0]] <= {
                16'h5254, BUILD_ID, cycle, flags, 2'b0, scan_address,
                memory_address[23:0], 3'b0, command_address, command_length,
                fifo_valid ? fifo_data : 32'b0, 4'b0, command_mask
            };
        sample <= samples[row];
    end

    // UART 8N1, 27 MHz / 234 ticks per bit. Repeat the capture so a
    // receiver opening after configuration can synchronize to cycle zero.
    logic [7:0] ticks = 0;
    logic [3:0] bits_left = 0;
    logic [4:0] byte_index = 0;
    logic [9:0] shift = '1;
    logic [23:0] pause_ticks = 24'd13500000;
    assign uart_tx = shift[0];
    always_ff @(posedge clk) begin
        if (!collecting) begin
            if (pause_ticks != 0)
                pause_ticks <= pause_ticks - 1'b1;
            else if (ticks != 0)
                ticks <= ticks - 1'b1;
            else if (bits_left != 0) begin
                shift <= {1'b1, shift[9:1]};
                bits_left <= bits_left - 1'b1;
                ticks <= 233;
                // Extend the stop bit between packets and leave a gap between frames.
                if (bits_left == 1 && byte_index == 0)
                    pause_ticks <= row == 0 ? 24'd2700000 : 24'd2700;
            end else begin
                shift <= {1'b1, sample[191 - 8 * byte_index -: 8], 1'b0};
                bits_left <= 9;
                ticks <= 233;
                if (byte_index == 23) begin
                    byte_index <= 0;
                    if (row == 6'(LAST_CYCLE)) row <= 6'd0;
                    else row <= row + 6'd1;
                end else byte_index <= byte_index + 1'b1;
            end
        end
    end
endmodule
