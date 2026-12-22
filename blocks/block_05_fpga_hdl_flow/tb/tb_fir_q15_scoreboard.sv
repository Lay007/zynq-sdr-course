`timescale 1ns/1ps

// Randomized scoreboard for fir_q15_stream, independent of the vector files.
// The reference model filters exactly the samples the DUT accepted. It works on
// 64-bit integers and rounds by magnitude and remainder, not by shifting.
// Default stimulus obeys ready/valid: an offered sample stays until accepted.
// +violate withdraws or changes waiting samples, which the protocol forbids;
// that run only shows how the design reacts and is reported separately.
//
// A directed phase comes first. Random resets rarely let a long folded filter
// fill its history, so this phase passes 2*TAPS + 4 samples without a reset and
// counts the outputs that would differ without the oldest coefficient.
module tb_fir_q15_scoreboard;
    parameter integer TAPS = 4;
    parameter integer ARCH = 0;
    parameter integer ROUNDING = 0;
    parameter integer ACC_W = 31 + $clog2(TAPS + 1);
    localparam integer LATENCY = ARCH == 1 ? TAPS + 4 : ARCH == 2 ? $clog2(TAPS) + 2 : 1;
    localparam integer DEPTH = 256;

    reg clk = 0;
    always #5 clk = !clk;
    reg rst = 1, s_valid = 0, m_ready = 0;
    reg signed [15:0] s_data = 0;
    reg [16*TAPS-1:0] coeff = 0;
    wire s_ready, m_valid;
    wire signed [15:0] m_data;
    fir_q15_stream #(.TAPS(TAPS), .ARCH(ARCH), .ROUNDING(ROUNDING), .ACC_W(ACC_W)) dut (.*);

    // Reference state since the last reset.
    longint h [0:TAPS-1], x [0:TAPS-1];
    integer expected [0:DEPTH-1];
    reg oldest_matters [0:DEPTH-1];
    integer written = 0, read = 0;

    integer accepted = 0, delivered = 0, discarded = 0, mismatches = 0, simultaneous = 0;
    integer resets_idle = 0, resets_busy = 0, resets_stalled = 0, drains = 0, violations = 0;
    integer stall = 0, longest_stall = 0, silent = 0, blocked = 0, saturated = 0, ties = 0;
    integer longest_run = 0, oldest_visible = 0;
    integer cycle = 0;
    reg held = 0;
    reg signed [15:0] held_data = 0;
    reg [31:0] state = 32'h5005cafe;

    function automatic integer below(input integer limit);
        begin
            state = state ^ (state << 13);
            state = state ^ (state >> 17);
            state = state ^ (state << 5);
            below = (state >> 4) % limit;
        end
    endfunction

    function automatic integer sample(input integer style);
        begin
            case (style)
                0: sample = below(65536) - 32768;
                1: sample = below(2) == 0 ? -32768 : 32767;
                2: sample = below(512) - 256;
                default: sample = (below(5) - 2) * 16384;  // products end in exact ties
            endcase
            if (sample > 32767) sample = 32767;
        end
    endfunction

    reg overflow;  // of the last requantized() call
    function automatic integer requantized(input longint sum);
        longint magnitude, whole, rest;
        begin
            magnitude = sum < 0 ? -sum : sum;
            whole = magnitude / 32768;
            rest = magnitude % 32768;
            case (ROUNDING)
                0: if (rest >= 16384) whole = whole + 1;
                1: if (rest > 16384 || (rest == 16384 && whole % 2 == 1)) whole = whole + 1;
                2: if (rest > 16384 || (rest == 16384 && sum > 0)) whole = whole + 1;
                default: if (sum < 0 && rest != 0) whole = whole + 1;
            endcase
            if (sum < 0) whole = -whole;
            overflow = whole > 32767 || whole < -32768;
            requantized = whole > 32767 ? 32767 : whole < -32768 ? -32768 : whole;
        end
    endfunction

    // Store the expected output of the newest sample and update the coverage.
    task expect_output;
        longint sum;
        integer k;
        begin
            sum = 0;
            for (k = 0; k < TAPS; k = k + 1) sum = sum + h[k] * x[k];
            if ((sum < 0 ? -sum : sum) % 32768 == 16384) ties = ties + 1;
            expected[written % DEPTH] = requantized(sum);
            if (overflow) saturated = saturated + 1;
            // x[TAPS-1] is zero until the history is full.
            oldest_matters[written % DEPTH] = requantized(sum - h[TAPS-1] * x[TAPS-1]) != requantized(sum);
        end
    endtask

    reg fire_in, fire_out;
    integer k;
    task step(input reg reset, input reg valid, input integer data, input reg ready);
        begin
            @(negedge clk);
            if (reset && !rst) begin
                if (held) resets_stalled = resets_stalled + 1;
                else if (written != read) resets_busy = resets_busy + 1;
                else resets_idle = resets_idle + 1;
                discarded = discarded + written - read;
                written = 0;
                read = 0;
                for (k = 0; k < TAPS; k = k + 1) x[k] = 0;
            end
            rst = reset;
            s_valid = valid;
            s_data = data[15:0];
            m_ready = ready;
            #4;  // settled before the rising edge
            cycle = cycle + 1;
            fire_in = s_valid && s_ready && !rst;
            fire_out = m_valid && m_ready && !rst;
            if (rst) begin
                if (s_ready !== 1'b0) $fatal(1, "ready during reset");
                held = 0;
                stall = 0;
                silent = 0;
                blocked = 0;
            end else begin
                if ((s_ready ^ s_ready) !== 1'b0 || (m_valid ^ m_valid) !== 1'b0)
                    $fatal(1, "unknown handshake at cycle %0d", cycle);
                if (held && (m_valid !== 1'b1 || m_data !== held_data))
                    $fatal(1, "stalled result changed at cycle %0d", cycle);
                held = m_valid && !m_ready;
                held_data = m_data;
                stall = held ? stall + 1 : 0;
                if (stall > longest_stall) longest_stall = stall;
                if (m_valid && read == written) $fatal(1, "result without a sample at cycle %0d", cycle);
                // With a ready sink nothing may take longer than the pipeline.
                silent = m_ready && !m_valid && read != written ? silent + 1 : 0;
                if (silent > LATENCY) $fatal(1, "lost result at cycle %0d", cycle);
                blocked = m_ready && s_valid && !s_ready ? blocked + 1 : 0;
                if (blocked > LATENCY + 1) $fatal(1, "input blocked at cycle %0d", cycle);
                if (fire_in && fire_out) simultaneous = simultaneous + 1;
                if (fire_out) begin
                    if (m_data !== expected[read % DEPTH][15:0]) begin
                        if (mismatches == 0)
                            $display("FIRST MISMATCH cycle=%0d output=%0d expected=%0d actual=%0d",
                                     cycle, read, expected[read % DEPTH], m_data);
                        mismatches = mismatches + 1;
                    end else if (oldest_matters[read % DEPTH]) oldest_visible = oldest_visible + 1;
                    read = read + 1;
                    delivered = delivered + 1;
                end
                if (fire_in) begin
                    for (k = TAPS - 1; k > 0; k = k - 1) x[k] = x[k-1];
                    x[0] = s_data;
                    expect_output;
                    written = written + 1;
                    if (written > longest_run) longest_run = written;
                    accepted = accepted + 1;
                    if (written - read > DEPTH) $fatal(1, "too many samples in flight");
                end
            end
        end
    endtask

    // A small filter that cannot saturate, except for a large oldest tap.
    function automatic integer long_history_tap(input integer index);
        long_history_tap = index == TAPS - 1 ? (below(2) == 0 ? -8192 : 8192) : sample(0) / (2 * TAPS);
    endfunction

    task restart(input reg long_history);
        integer i, style, length;
        begin
            style = below(4);
            length = 1 + below(3);
            for (i = 0; i < length; i = i + 1) begin
                // Taps change only while reset is active. The input may be valid.
                step(1, below(2) == 0, sample(0), below(2) == 0);
                if (i == 0) begin
                    for (k = 0; k < TAPS; k = k + 1) begin
                        h[k] = long_history ? long_history_tap(k) : sample(style);
                        coeff[16*k +: 16] = h[k][15:0];
                    end
                end else if (m_valid !== 1'b0) $fatal(1, "result survived reset");
            end
        end
    endtask

    task drain;
        begin
            while (read != written) step(0, 0, 0, 1);
            for (k = 0; k < LATENCY + 2; k = k + 1) begin
                step(0, 0, 0, 1);
                if (m_valid !== 1'b0) $fatal(1, "extra result after drain");
            end
            drains = drains + 1;
        end
    endtask

    integer data = 0, directed_cycles = 0;
    // Every address of the folded sample memory is written at least twice.
    task long_history;
        integer target;
        begin
            restart(1);
            data = sample(0);
            target = accepted + 2 * TAPS + 4;
            while (accepted < target) begin
                step(0, 1, data, below(8) != 0);
                if (fire_in) data = sample(0);
            end
            drain;
            if (longest_run < 2 * TAPS + 4 || oldest_visible < TAPS)
                $fatal(1, "long history: run %0d, oldest tap visible in %0d outputs", longest_run, oldest_visible);
            directed_cycles = cycle;
        end
    endtask

    integer cycles, seed, phase, in_rate, out_rate, style, action;
    reg offered = 0, violate = 0;
    initial begin
        if (!$value$plusargs("cycles=%d", cycles)) cycles = 20000;
        if ($value$plusargs("seed=%d", seed)) state = state ^ (seed * 32'h9e3779b9);
        if (state == 0) state = 1;
        violate = $test$plusargs("violate") != 0;
        for (k = 0; k < TAPS; k = k + 1) x[k] = 0;
        long_history;
        restart(0);
        while (cycle - directed_cycles < cycles) begin
            phase = 8 + below(4 * LATENCY + 64);
            in_rate = below(9);
            out_rate = below(9);   // 0 blocks the output for the whole phase
            style = below(4);
            while (phase > 0) begin
                phase = phase - 1;
                if (!offered && below(8) < in_rate) begin
                    offered = 1;
                    data = sample(style);
                end else if (violate && offered && below(4) == 0) begin
                    violations = violations + 1;
                    if (below(2) == 0) offered = 0;
                    else data = sample(style);
                end
                step(0, offered, data, below(8) < out_rate);
                if (fire_in) offered = 0;
            end
            action = below(8);
            if (action < 3) begin
                // Wait for the requested state so that rare resets are hit.
                k = 0;
                while (action == 0 && !held && k < 4 * LATENCY + 8) begin
                    step(0, 1, data, 0);
                    if (fire_in) data = sample(style);
                    k = k + 1;
                end
                offered = 0;
                restart(0);
            end else if (action == 3) begin
                while (offered) begin
                    step(0, 1, data, 1);
                    if (fire_in) offered = 0;
                end
                drain;
            end
        end
        while (offered) begin
            step(0, 1, data, 1);
            if (fire_in) offered = 0;
        end
        drain;
        if (accepted != delivered + discarded) $fatal(1, "sample count");
        if (mismatches != 0) $fatal(1, "%0d mismatches", mismatches);
        if (resets_busy == 0 || resets_stalled == 0 || simultaneous == 0 || drains < 2 ||
            longest_stall < 2 * LATENCY || saturated == 0 || (ROUNDING != 3 && ties == 0) ||
            (violate && violations == 0))
            $fatal(1, "stimulus did not reach every required situation");
        $display("DONE taps=%0d arch=%0d rounding=%0d acc_w=%0d cycles=%0d accepted=%0d delivered=%0d discarded=%0d mismatches=%0d resets_idle=%0d resets_busy=%0d resets_stalled=%0d simultaneous=%0d longest_stall=%0d drains=%0d saturated=%0d ties=%0d violations=%0d directed_cycles=%0d longest_run=%0d oldest_visible=%0d",
                 TAPS, ARCH, ROUNDING, ACC_W, cycle, accepted, delivered, discarded, mismatches,
                 resets_idle, resets_busy, resets_stalled, simultaneous, longest_stall, drains,
                 saturated, ties, violations, directed_cycles, longest_run, oldest_visible);
        $finish;
    end
endmodule
