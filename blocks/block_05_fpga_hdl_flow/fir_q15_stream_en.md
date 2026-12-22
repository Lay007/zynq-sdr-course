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

## Simulation

```bash
python tools/run_fir_q15_stream.py --artifacts-dir build/fir-q15-stream
```

The default simulator is Icarus Verilog. `--simulator verilator` and `--simulator xsim` use the same testbench; `--quick` tests the alternative rounding rules only at 1 and 4 taps. The testbench reads the 40 shared cases and runs each one continuously, with input gaps, with output stalls and with both. It checks every value, latency, interval, order, stability under backpressure, silence after reset and the absence of extra results.

The runner also checks that:

- the wrong rounding rule and an accumulator one bit too narrow fail in exactly the number of outputs predicted by an integer model;
- `practice/fir-q15/reference.py` matches the ties-to-even profile;
- the unchanged `fir_iq_architectures.sv` matches the ties-up profile in 914 outputs and first differs from ties away from zero at a negative half LSB.

The [simulation report](../../reports/fpga/fir-q15-stream-simulation.json) lists every Icarus Verilog configuration. Quick runs: [Verilator](../../reports/fpga/fir-q15-stream-simulation-verilator.json), [XSim](../../reports/fpga/fir-q15-stream-simulation-xsim.json). These are RTL simulation results, not board measurements.

The vectors in [`tb/fir_q15_profiles`](tb/fir_q15_profiles) are a snapshot from cpp-dsp-showcase. `vectors.lock.json` fixes the source commit and checksums; compare with a checkout using `--source ../cpp-dsp-showcase`.

## Out-of-context routing

```bash
python tools/run_fir_q15_vivado.py build/fir-q15-vivado --vivado vivado --jobs 2 --summary build/fir-q15-vivado/summary.json
```

Vivado 2020.1, `xc7z020clg400-2`, 10 ns clock, zero external delays: [table](../../reports/fpga/fir-q15-stream-table.md), [JSON](../../reports/fpga/fir-q15-stream.json).

The folded and pipelined variants meet setup at 4, 31 and 127 taps. The parallel schedule fails at all three lengths because the multipliers and the entire sum share one clock. All variants have hold violations at the inputs in this zero-delay model, so the results do not establish full timing closure. In the pipeline, one enable controls every stage; at 127 taps that net sets the critical path.
