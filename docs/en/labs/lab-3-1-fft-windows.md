--8<-- "blocks/block_03_dsp_basics/lab_3_1_fft_windows_and_leakage.md"

## FFT padding and a longer observation

Run the deterministic two-tone extension from the repository root.

```bash
python blocks/block_03_dsp_basics/python/lab_3_1_fft_resolution.py
```

![Synthetic two-tone resolution](../../assets/lab31_resolution_en.png)

The tones are 1000 and 1012 Hz at 4096 samples/s, each with amplitude 0.4.
The first 256 samples are identical in both short-record cases. Padding changes
FFT length from 256 to 2048 and grid spacing from 16 to 2 Hz. The symmetric Hann
window ENBW stays 24.094 Hz. Acquiring 2048 samples extends the observation from
62.5 to 500 ms and reduces ENBW to 3.001 Hz. Compare the dip between the tones.
The amplitude spectrum uses the sum of the acquired window for normalization.
The JSON records synthetic evidence, observation length, FFT length and ENBW.
Explain which change supplies additional signal information and why a denser
FFT grid alone cannot reproduce the long-record spectrum.
