--8<-- "blocks/block_06_rf_frontend_and_ad9363/lab_6_11_zynq_tx_power_calibration.md"

## Offline fixed-gain RX calibration sweep

The saved-IQ extension supports WP1 of [issue #98](https://github.com/Lay007/zynq-sdr-course/issues/98).
Run its synthetic check from the repository root.

```bash
python blocks/block_06_rf_frontend_and_ad9363/python/lab_6_11_calibration_sweep.py --self-test
```

![Synthetic RX calibration and residuals](../../assets/lab611_synthetic_sweep_en.png)

The known synthetic relationship is input level = RMS dBFS - 50 dB. The analyzer
recovers K=-50 dB and a slope near one over -90 to -55 dBm of declared input.
The -45 dBm point clips and is excluded. These levels describe the synthetic
fixture. For saved measurements, fill `templates/rx-power-sweep.template.json`,
including input levels, IQ paths relative to the manifest, manual RX gain,
firmware, frequency, bandwidth, sample rate, scaling and reference plane.
Set `fit` explicitly for each point after inspecting the sweep. At least three
distinct unclipped levels are required. Keep each frequency/gain/bandwidth
configuration in a separate manifest.

```bash
python blocks/block_06_rf_frontend_and_ad9363/python/lab_6_11_calibration_sweep.py --manifest path/to/private-sweep.json --output path/to/private-result.json
```

The command writes JSON and EN/RU plots alongside it. Keep measured captures
and outputs in the private archive. The power convention is
`10 log10(mean(abs(I+jQ)**2))` with component full scale one and DC retained.
For CI16 use right-aligned signed samples and the actual stored bit count;
convert other layouts before analysis. Use a steady tone with sufficient SNR.
The measurement includes noise and DC, so their bias must be evaluated before
interpreting a result as signal power.

The result includes sample counts, capture and manifest SHA-256, clipping,
slope/intercept, the constant K and per-point residuals. The reported input
range is the operator-selected range. Inspect residuals and slope for noise
bias and compression even when no samples clip. `level_basis=relative` retains
a relative calibration; `absolute_calibrated` requires independently calibrated
input levels at the declared DUT plane. The analyzer consumes that declaration.

The K standard uncertainty combines the declared common input-level standard
uncertainty with independent offset-residual scatter divided by sqrt(n).
Common source/path uncertainty is retained in full. Record its derivation from
source accuracy, measured cable/attenuator loss and drift. Correlated receiver
errors, model bias and extrapolation require additional assessment. Report the
valid range and repeatability before applying `P_dBm = P_dBFS + K` to a capture.
Use the existing RF safety and gain-plan procedure to acquire data at verified
input levels, including gain, frequency plan, attenuation and IQ metadata.
