#!/usr/bin/env python3
"""Compare FFT padding and observation time using deterministic synthetic IQ."""
import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from lab_3_1_fft_windows import spectrum_dbfs, windows

ROOT = Path(__file__).resolve().parents[3]


def experiment():
    fs, short_n, long_n = 4096.0, 256, 2048
    frequencies = (1000.0, 1012.0)
    time = (np.arange(long_n) - short_n / 2) / fs
    record = sum(0.4 * np.exp(2j * np.pi * f * time) for f in frequencies)
    cases = []
    for name, count, nfft in (("short", short_n, short_n),
                              ("short_padded", short_n, long_n),
                              ("long", long_n, long_n)):
        window = windows(count)["hann"]
        magnitude = spectrum_dbfs(record[:count], window, nfft)
        frequency = np.fft.fftfreq(nfft, 1 / fs)
        cases.append({"name": name, "samples": count, "nfft": nfft,
                      "duration_s": count / fs, "grid_spacing_hz": fs / nfft,
                      "enbw_hz": float(fs * np.sum(window**2) / np.sum(window)**2),
                      "frequency_hz": frequency, "magnitude_dbfs": magnitude})
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "docs/assets")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    cases = experiment()
    payload = {"evidence": "synthetic", "sample_rate_hz": 4096,
               "tones_hz": [1000, 1012], "window": "symmetric Hann",
               "cases": [{k: v for k, v in case.items() if k not in
                          {"frequency_hz", "magnitude_dbfs"}} for case in cases]}
    (args.output_dir / "lab31_resolution.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    for language in ("en", "ru"):
        labels = (["256 samples", "256 samples, FFT 2048", "2048 samples"] if language == "en" else
                  ["256 отсчётов", "256 отсчётов, БПФ 2048", "2048 отсчётов"])
        fig, ax = plt.subplots(figsize=(7, 4))
        for case, label in zip(cases, labels):
            selected = (case["frequency_hz"] >= 950) & (case["frequency_hz"] <= 1060)
            ax.plot(case["frequency_hz"][selected], case["magnitude_dbfs"][selected], label=label)
        ax.set(xlabel="Frequency, Hz" if language == "en" else "Частота, Гц",
               ylabel="Magnitude, dBFS" if language == "en" else "Амплитуда, dBFS",
               ylim=(-70, 0))
        ax.grid(alpha=0.3)
        ax.legend()
        fig.tight_layout()
        fig.savefig(args.output_dir / f"lab31_resolution_{language}.png", dpi=160)
        plt.close(fig)
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
