`timescale 1ns/1ps

// Scoreboard for fir_q15_stream. Each case runs four times: continuous, with
// input gaps, with output stalls, and with both. A reset during active
// processing precedes every run.
module tb_fir_q15_stream;
    parameter integer TAPS = 4;
    parameter integer ARCH = 0;
    parameter integer ROUNDING = 0;
    parameter integer ACC_W = 31 + $clog2(TAPS + 1);
    localparam integer LATENCY = ARCH == 1 ? TAPS + 4 : ARCH == 2 ? $clog2(TAPS) + 2 : 1;
    localparam integer II = ARCH == 1 ? TAPS + 4 : 1;
    localparam integer MAX_COUNT = 1024;

    reg clk = 0;
    always #5 clk = !clk;
    reg rst = 1, s_valid = 0, m_ready = 0;
    reg signed [15:0] s_data = 0;
    reg [16*TAPS-1:0] coeff = 0;
    wire s_ready, m_valid;
    wire signed [15:0] m_data;
    fir_q15_stream #(.TAPS(TAPS), .ARCH(ARCH), .ROUNDING(ROUNDING), .ACC_W(ACC_W)) dut (.*);

    integer x [0:MAX_COUNT-1], y [0:MAX_COUNT-1], accepted_at [0:MAX_COUNT-1];
    integer cycle = 0, compared = 0, mismatches = 0, gaps = 0, stalls = 0, resets = 0;
    reg fire_in, fire_out, held = 0;
    reg signed [15:0] held_data = 0;
    reg [31:0] lfsr = 32'h5005cafe;

    function automatic [31:0] next_random(input [31:0] s);
        reg [31:0] v;
        begin
            v = s ^ (s << 13);
            v = v ^ (v >> 17);
            next_random = v ^ (v << 5);
        end
    endfunction

    // Drive on the falling edge and sample settled signals before the rise.
    task step(input reg reset, input reg valid, input integer data, input reg ready);
        begin
            @(negedge clk);
            rst = reset;
            s_valid = valid;
            s_data = data[15:0];
            m_ready = ready;
            #4;
            cycle = cycle + 1;
            fire_in = s_valid && s_ready && !rst;
            fire_out = m_valid && m_ready && !rst;
            if (rst && s_ready !== 1'b0) $fatal(1, "ready during reset");
            if (!rst && ((s_ready ^ s_ready) !== 1'b0 || (m_valid ^ m_valid) !== 1'b0))
                $fatal(1, "unknown handshake at cycle %0d", cycle);
            if (held && !rst && (m_valid !== 1'b1 || m_data !== held_data))
                $fatal(1, "stalled result changed at cycle %0d", cycle);
            held = m_valid === 1'b1 && !m_ready && !rst;
            held_data = m_data;
        end
    endtask

    // Fill history with full-scale samples, then reset at a varying phase.
    task reset_during_work(input integer phase);
        integer i;
        begin
            step(1, 0, 0, 0);
            for (i = 0; i < 1 + phase; i = i + 1) step(0, 1, -32768, i[1]);
            step(1, 1, -32768, 0);
            resets = resets + 1;
            // Nothing accepted before reset may emerge afterwards.
            for (i = 0; i < LATENCY + 2; i = i + 1) begin
                step(0, 0, 0, 1);
                if (m_valid !== 1'b0) $fatal(1, "result survived reset");
            end
        end
    endtask

    task run_case(input integer index, input integer count, input reg gap, input reg stall);
        integer sent, got, idle, k;
        reg offer;
        begin
            sent = 0;
            got = 0;
            idle = 0;
            offer = 0;
            while (got < count) begin
                lfsr = next_random(lfsr);
                // An offered sample stays until it is accepted.
                if (!offer) offer = sent < count && (!gap || lfsr[1:0] == 0);
                if (!offer && sent < count) gaps = gaps + 1;
                step(0, offer, offer ? x[sent] : 32'sh5a5a, !stall || lfsr[9:8] == 0);
                if (m_valid && !m_ready) stalls = stalls + 1;
                if (fire_out) begin
                    if (got >= sent) $fatal(1, "result without a sample");
                    if (m_data !== y[got][15:0]) begin
                        if (mismatches == 0) begin
                            $display("FIRST MISMATCH case=%0d sample=%0d expected=%0d actual=%0d error_lsb=%0d",
                                     index, got, y[got], m_data,
                                     y[got] > m_data ? y[got] - m_data : m_data - y[got]);
                            for (k = 0; k < TAPS && k <= got; k = k + 1)
                                $display("  h[%0d]=%0d x=%0d", k, $signed(coeff[16*k +: 16]), x[got-k]);
                        end
                        mismatches = mismatches + 1;
                    end
                    if (!stall && cycle - accepted_at[got] != LATENCY)
                        $fatal(1, "latency %0d, expected %0d", cycle - accepted_at[got], LATENCY);
                    got = got + 1;
                    compared = compared + 1;
                    idle = 0;
                end
                if (fire_in) begin
                    if (!gap && !stall && sent > 0 && cycle - accepted_at[sent-1] != II)
                        $fatal(1, "interval %0d, expected %0d", cycle - accepted_at[sent-1], II);
                    accepted_at[sent] = cycle;
                    sent = sent + 1;
                    offer = 0;
                end
                idle = idle + 1;
                if (idle > 64 * (LATENCY + 4)) $fatal(1, "no progress in case %0d", index);
            end
            if (sent != count) $fatal(1, "sample count");
            for (k = 0; k < LATENCY + 2; k = k + 1) begin
                step(0, 0, 0, 1);
                if (m_valid !== 1'b0) $fatal(1, "extra result after case %0d", index);
            end
        end
    endtask

    reg [8*512-1:0] path;
    integer file, groups, count, g, i, mode, value, tolerate = 0;
    initial begin
        if (!$value$plusargs("vectors=%s", path)) path = "vectors.txt";
        if ($test$plusargs("count_mismatches")) tolerate = 1;
        file = $fopen(path, "r");
        if (file == 0 || $fscanf(file, "%d", groups) != 1 || groups < 1) $fatal(1, "missing vectors");
        for (g = 0; g < groups; g = g + 1) begin
            if ($fscanf(file, "%d", count) != 1 || count < 1 || count > MAX_COUNT) $fatal(1, "bad count");
            for (i = 0; i < count; i = i + 1)
                if ($fscanf(file, "%d %d", x[i], y[i]) != 2) $fatal(1, "bad sample");
            // Taps follow the samples; the next loop applies them during reset.
            step(1, 0, 0, 0);
            for (i = 0; i < TAPS; i = i + 1) begin
                if ($fscanf(file, "%d", value) != 1) $fatal(1, "bad tap");
                coeff[16*i +: 16] = value[15:0];
            end
            for (mode = 0; mode < 4; mode = mode + 1) begin
                reset_during_work((5 * g + mode) % (LATENCY + 3));
                run_case(g, count, mode[0], mode[1]);
            end
        end
        $fclose(file);
        if (gaps == 0 || stalls == 0) $fatal(1, "handshake patterns were not exercised");
        if (mismatches != 0 && tolerate == 0) $fatal(1, "%0d mismatches", mismatches);
        $display("DONE taps=%0d arch=%0d rounding=%0d acc_w=%0d cases=%0d compared=%0d mismatches=%0d latency=%0d ii=%0d gaps=%0d stalls=%0d resets=%0d",
                 TAPS, ARCH, ROUNDING, ACC_W, groups, compared, mismatches, LATENCY, II, gaps, stalls, resets);
        $finish;
    end
endmodule
