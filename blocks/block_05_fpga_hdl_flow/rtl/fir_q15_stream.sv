`timescale 1ns/1ps

// Signed Q1.15 FIR with ready/valid on both sides and three schedules.
// y[n] = sat16(round(sum(h[k] * x[n-k]) / 2^15)), one rounding after the sum.
// h[0] multiplies the newest sample and occupies the low 16 bits of `coeff`.
// Hold `coeff` stable from reset until the last result.
//
// Unstalled latency (input transfer to output transfer) and initiation interval:
//   ARCH 0 parallel   1                  1
//   ARCH 1 folded     TAPS + 4           TAPS + 4
//   ARCH 2 pipelined  $clog2(TAPS) + 2   1
module fir_q15_stream #(
    parameter integer TAPS = 31,
    parameter integer ARCH = 2,
    // 0: ties away from zero, 1: ties to even, 2: ties up, 3: floor
    parameter integer ROUNDING = 0,
    // TAPS products reach +TAPS * 2^30: 32 + floor(log2(TAPS)) signed bits.
    parameter integer ACC_W = 31 + $clog2(TAPS + 1)
) (
    input  wire                      clk,
    input  wire                      rst,
    input  wire [16*TAPS-1:0]        coeff,
    input  wire                      s_valid,
    output wire                      s_ready,
    input  wire signed [15:0]        s_data,
    output reg                       m_valid,
    input  wire                      m_ready,
    output reg  signed [15:0]        m_data
);
    wire accept = s_valid && s_ready;
    wire output_free = !m_valid || m_ready;

    function automatic signed [15:0] requantize(input signed [ACC_W-1:0] sum);
        reg signed [ACC_W-1:0] rounded;
        reg signed [15:0] bias;
        begin
            case (ROUNDING)
                0: bias = sum[ACC_W-1] ? 16'sd16383 : 16'sd16384;
                1: bias = sum[15] ? 16'sd16384 : 16'sd16383;
                2: bias = 16'sd16384;
                default: bias = 16'sd0;
            endcase
            // TAPS * 2^30 + 2^14 still fits, so the bias needs no extra bit.
            rounded = (sum + bias) >>> 15;
            if (rounded > 32767)
                requantize = 16'sh7fff;
            else if (rounded < -32768)
                requantize = 16'sh8000;
            else
                requantize = rounded[15:0];
        end
    endfunction

    if (ARCH == 1) begin : folded
        localparam integer INDEX_W = $clog2(TAPS + 1);
        // A circular buffer cannot be cleared in one clock. `filled` counts the
        // samples since reset and masks older contents with zero.
        reg signed [15:0] memory [0:TAPS-1];
        reg [INDEX_W-1:0] newest, read_at, filled, tap;
        reg busy, issuing;
        reg operand_valid, operand_first, operand_last;
        reg product_valid, product_first, product_last, sum_done;
        reg signed [15:0] operand_x, operand_h;
        reg signed [31:0] product;
        reg signed [ACC_W-1:0] acc;
        wire [INDEX_W-1:0] write_at = newest == TAPS - 1 ? {INDEX_W{1'b0}} : newest + 1'b1;

        // The result register is free before a sample enters. The MAC pipeline
        // therefore never stalls and needs no enable.
        assign s_ready = !rst && !busy && output_free;

        always @(posedge clk) begin
            if (accept)
                memory[write_at] <= s_data;
            operand_x <= tap < filled ? memory[read_at] : 16'sd0;
            operand_h <= coeff[16*tap +: 16];
            product <= operand_x * operand_h;
            if (product_valid)
                acc <= product_first ? product : acc + product;
        end

        always @(posedge clk) begin
            if (rst) begin
                newest <= 0;
                read_at <= 0;
                filled <= 0;
                tap <= 0;
                busy <= 0;
                issuing <= 0;
                {operand_valid, operand_first, operand_last} <= 0;
                {product_valid, product_first, product_last} <= 0;
                sum_done <= 0;
                m_valid <= 0;
                m_data <= 0;
            end else begin
                if (m_ready)
                    m_valid <= 0;
                operand_valid <= issuing;
                operand_first <= issuing && tap == 0;
                operand_last <= issuing && tap == TAPS - 1;
                {product_valid, product_first, product_last} <=
                    {operand_valid, operand_first, operand_last};
                sum_done <= product_last;
                if (accept) begin
                    busy <= 1;
                    issuing <= 1;
                    tap <= 0;
                    newest <= write_at;
                    read_at <= write_at;
                    if (filled != TAPS)
                        filled <= filled + 1'b1;
                end else if (issuing) begin
                    tap <= tap + 1'b1;
                    read_at <= read_at == 0 ? TAPS - 1 : read_at - 1'b1;
                    if (tap == TAPS - 1)
                        issuing <= 0;
                end
                if (sum_done) begin
                    busy <= 0;
                    m_valid <= 1;
                    m_data <= requantize(acc);
                end
            end
        end
    end else begin : full_rate
        // Newest sample in the low bits, aligned with coeff.
        wire [16*TAPS-1:0] window;
        assign window[15:0] = s_data;
        assign s_ready = !rst && output_free;
        if (TAPS > 1) begin : history
            reg [16*(TAPS-1)-1:0] line;
            always @(posedge clk) begin
                if (rst)
                    line <= 0;
                else if (accept)
                    line <= window[16*(TAPS-1)-1:0];
            end
            assign window[16*TAPS-1:16] = line;
        end

        if (ARCH == 2) begin : pipelined
            localparam integer LEVELS = $clog2(TAPS);
            localparam integer LEAVES = 1 << LEVELS;
            // Heap order: node 1 is the root and node i adds 2i and 2i+1.
            reg signed [ACC_W-1:0] node [1:2*LEAVES-1];
            reg [LEVELS:0] valid;
            for (genvar i = 0; i < LEAVES; i = i + 1) begin : leaf
                if (i < TAPS) begin : used
                    wire signed [31:0] product =
                        $signed(window[16*i +: 16]) * $signed(coeff[16*i +: 16]);
                    always @(posedge clk)
                        if (output_free) node[LEAVES+i] <= product;
                end else begin : unused
                    always @(posedge clk) node[LEAVES+i] <= 0;
                end
            end
            for (genvar i = 1; i < LEAVES; i = i + 1) begin : adder
                always @(posedge clk)
                    if (output_free) node[i] <= node[2*i] + node[2*i+1];
            end
            // One enable stops every stage when the output is blocked. Data
            // registers need no reset because `valid` qualifies them.
            always @(posedge clk) begin
                if (rst) begin
                    valid <= 0;
                    m_valid <= 0;
                    m_data <= 0;
                end else if (output_free) begin
                    valid <= (valid << 1) | accept;
                    m_valid <= valid[LEVELS];
                    if (valid[LEVELS])
                        m_data <= requantize(node[1]);
                end
            end
        end else begin : parallel
            reg signed [ACC_W-1:0] sum;
            reg signed [31:0] product;
            integer k;
            always @* begin
                sum = 0;
                product = 0;
                for (k = 0; k < TAPS; k = k + 1) begin
                    product = $signed(window[16*k +: 16]) * $signed(coeff[16*k +: 16]);
                    sum = sum + product;
                end
            end
            always @(posedge clk) begin
                if (rst) begin
                    m_valid <= 0;
                    m_data <= 0;
                end else if (output_free) begin
                    m_valid <= accept;
                    if (accept)
                        m_data <= requantize(sum);
                end
            end
        end
    end
endmodule
