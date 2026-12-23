# Ready/valid Q1.15 FIR and shared vectors

[Русский](fir_q15_stream_ru.md)

[`fir_q15_stream.sv`](rtl/fir_q15_stream.sv) extends the fixed four-tap examples of Labs 5.2 and 5.13 to any length. Those labs and their round-half-up rule are unchanged. The new module accepts output backpressure and makes the rounding rule and accumulator width explicit parameters.

| Parameter | Meaning |
| --- | --- |
| `TAPS` | Number of coefficients; `h[0]` is in the low 16 bits of `coeff` |
| `ARCH` | 0 parallel, 1 folded, 2 pipelined |
| `ROUNDING` | 0 ties away from zero (default), 1 ties to even, 2 ties up, 3 floor |
| `ACC_W` | Signed accumulator bits; default `32 + floor(log2(TAPS))` |

| Schedule | Latency, clocks | Initiation interval, clocks |
| --- | ---: | ---: |
| Parallel | 1 | 1 |
| Folded | `TAPS + 4` | `TAPS + 4` |
| Pipelined | `$clog2(TAPS) + 2` | 1 |

Latency runs from the input transfer to the output transfer with an always-ready sink. A sample transfers when `s_valid && s_ready`; history changes only then. A stalled result stays stable. Synchronous reset clears history and discards results in progress. Append `TAPS - 1` zeros to read the convolution tail.

Hold `coeff` stable from reset until the last result: the folded schedule reads it for the whole computation. Changing taps while samples are in flight is outside the contract and is not tested. An offered sample must stay unchanged with `s_valid` high until it is accepted.

## Simulation

```bash
python tools/run_fir_q15_stream.py --artifacts-dir build/fir-q15-stream
```

The default simulator is Icarus Verilog. `--simulator verilator` and `--simulator xsim` use the same testbench; `--quick` tests the alternative rounding rules only at 1 and 4 taps. The testbench reads the 40 shared cases and runs each one continuously, with input gaps, with output stalls and with both. It checks every value, latency, interval, order, stability under backpressure, silence after reset and the absence of extra results.

The runner also checks that:

- the wrong rounding rule and an accumulator one bit too narrow fail in exactly the number of outputs predicted by an integer model;
- `practice/fir-q15/reference.py` matches the ties-to-even profile;
- the unchanged `fir_iq_architectures.sv` matches the ties-up profile in 914 outputs and first differs from ties away from zero at a negative half LSB.

The [simulation report](../../reports/fpga/fir-q15-stream-simulation.json) lists every Icarus Verilog configuration. The [XSim](../../reports/fpga/fir-q15-stream-simulation-xsim.json) run is also complete; the [Verilator](../../reports/fpga/fir-q15-stream-simulation-verilator.json) run is `--quick`. These are RTL simulation results, not board measurements.

The runner first replaces `report.json` with `INCOMPLETE` and stores `FAIL` with the reason after an error. A PASS from an earlier run therefore cannot remain.

### Randomized scoreboard

```bash
python tools/run_fir_q15_scoreboard.py --artifacts-dir build/fir-q15-random
python tools/run_fir_q15_scoreboard.py --mutation --artifacts-dir build/fir-q15-mutation
```

[`tb_fir_q15_scoreboard.sv`](tb/tb_fir_q15_scoreboard.sv) does not use the vector files. It filters the samples that were really accepted with 64-bit integers and rounds by magnitude and remainder. Random phases vary the input rate, the output rate, long stalls, taps and data. Resets occur when idle, with samples in flight and during an output stall; coefficients change only during reset. Every run ends with a drain. The bench fails if it did not reach each of these situations.

Random resets hide defects of a full history. The folded schedule needs 131 clocks per sample at 127 taps, and 20,000 random clocks accepted 120 to 135 samples in total, split by resets. A copy that dropped the last coefficient passed with all three seeds. Each run therefore starts with a directed phase: 2 × TAPS + 4 samples without a reset, a small filter with a large oldest tap, random output stalls and a drain. The write pointer passes every address at least twice. The counter `oldest_visible` holds the checked outputs that would differ without the oldest coefficient; the run fails if there are fewer than TAPS. The number of accepted samples alone would not show this.

The [Icarus run](../../reports/fpga/fir-q15-stream-random.json) covers 1, 2, 4, 9, 31 and 127 taps, three schedules and three seeds. Runs with one seed in [Verilator](../../reports/fpga/fir-q15-stream-random-verilator.json) and [XSim](../../reports/fpga/fir-q15-stream-random-xsim.json) give the same counters in the configurations they share; XSim did not run 2 and 127 taps, Verilator did not run 2. Separate runs marked `protocol violations` withdraw or change a waiting sample. The outputs still match the accepted samples, but the contract does not promise this.

The [mutation report](../../reports/fpga/fir-q15-stream-mutation.json) lists eleven changes to temporary RTL copies. Ten are defects, and both testbenches detect each of them. `SV11` drops the oldest coefficient and runs at 31 and 127 taps. `SV6` is equivalent to the original logic and is excluded from the score.

The vectors in [`tb/fir_q15_profiles`](tb/fir_q15_profiles) are a snapshot from cpp-dsp-showcase. `vectors.lock.json` fixes the source commit and checksums; compare with a checkout using `--source ../cpp-dsp-showcase`.

## Out-of-context routing

```bash
python tools/run_fir_q15_vivado.py build/fir-q15-vivado --vivado vivado --jobs 2 --summary build/fir-q15-vivado/summary.json
```

Vivado 2020.1, `xc7z020clg400-2`, 10 ns clock, zero external delays: [table](../../reports/fpga/fir-q15-stream-table.md), [JSON](../../reports/fpga/fir-q15-stream.json).

The folded and pipelined variants meet setup at 4, 31 and 127 taps. The parallel schedule fails at all three lengths because the multipliers and the entire sum share one clock. All variants have hold violations at the inputs in this zero-delay model, so the results do not establish full timing closure. In the pipeline, one enable controls every stage; at 127 taps that net sets the critical path.

## State and next hardware experiment

Updated 2026-12-23. This module is the FPGA part of [Experiment 005](https://github.com/Lay007/embedded-dsp/blob/feat/exp005-bit-exact-fir/experiments/005_bit_exact_fir/status.md), which checks one FIR contract in C, C++, CMSIS-DSP and RTL.

| Level | State |
| --- | --- |
| RTL simulation | PASS in Icarus and XSim with all configurations, in Verilator with the reduced set |
| Questa | not run, no valid license on the test computer |
| Out-of-context routing | setup met by 15 of 18 variants, the parallel schedule fails at 4, 31 and 127 taps |
| Hold, real I/O delays, complete design | **not shown** |
| Board | **not run** |

Next experiment, one question: does the filter in the fabric return exactly the vectors at a clock for which setup and hold are closed?

1. Build a wrapper with registered inputs and outputs, so that no path depends on assumed external delays. An AXI4-Stream connection to a DMA, as in the OFDM loopback of Lab 8.14, is a candidate and has not been designed for this filter.
2. Start with the folded and the pipelined schedule at 31 taps and 100 MHz. The parallel one is kept as the example that misses timing.
3. Route the complete design. Accept it only with nonnegative setup **and** hold slack and no unconstrained paths.
4. Send the vectors through the board and compare every output. One difference is a failure; expected values are not changed.
5. Measure latency and interval with a counter in the fabric. Report transfer time to and from the processor separately.

Still open and to be decided in the plan of that experiment: which of the Zynq-7020 boards is used, how the coefficients are loaded, which vector cases are sent, and the Vivado version (the figures above come from 2020.1, the OFDM board image from 2021.1).

Only then a comparison with the STM32F767 makes sense. It must name the same contract, taps and sample rate, include the transfer overhead and keep out-of-context figures apart from board results.
