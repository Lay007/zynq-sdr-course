#!/usr/bin/env python3
"""Fit a fixed-gain RX power calibration from saved IQ and declared input levels."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

import matplotlib.pyplot as plt
import numpy as np

from lab_6_9_compare_receivers import read_iq

ROOT = Path(__file__).resolve().parents[3]
CONFIG_FIELDS = ("device", "firmware", "frequency_hz", "sample_rate_hz", "bandwidth_hz",
                 "rx_gain_db", "reference_plane", "level_basis", "iq_format", "stored_bits")


def analyze(manifest: Path, max_clipping_fraction: float = 0.001):
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    if metadata.get("evidence") not in {"synthetic", "measured"}:
        raise ValueError("evidence must be synthetic or measured")
    config = metadata["configuration"]
    if any(key not in config for key in CONFIG_FIELDS):
        raise ValueError("configuration is missing required measurement metadata")
    if config["level_basis"] not in {"absolute_calibrated", "relative"}:
        raise ValueError("level_basis must be absolute_calibrated or relative")
    if config.get("gain_mode") != "manual":
        raise ValueError("fixed manual gain is required")
    for key in ("frequency_hz", "sample_rate_hz", "bandwidth_hz", "rx_gain_db"):
        if not np.isfinite(float(config[key])):
            raise ValueError(f"{key} must be finite")
    if min(config["frequency_hz"], config["sample_rate_hz"], config["bandwidth_hz"]) <= 0:
        raise ValueError("frequency, sample rate and bandwidth must be positive")
    bits = config["stored_bits"]
    if type(bits) is not int or not 2 <= bits <= 16:
        raise ValueError("stored_bits must be an integer from 2 to 16")
    if config["iq_format"] == "cu8" and bits != 8:
        raise ValueError("cu8 requires stored_bits=8")
    if config["iq_format"] == "ci8" and bits > 8:
        raise ValueError("ci8 cannot store more than eight bits")
    uncertainty = float(metadata["common_standard_uncertainty_db"])
    if not np.isfinite(uncertainty) or uncertainty < 0 or not 0 <= max_clipping_fraction < 1:
        raise ValueError("invalid uncertainty or clipping threshold")
    rows = []
    for point in metadata["points"]:
        level = float(point["input_level_dbm"])
        if not np.isfinite(level) or type(point["fit"]) is not bool:
            raise ValueError("each point requires finite input level and explicit boolean fit")
        path = manifest.parent / point["iq_path"]
        iq = read_iq(path, config["iq_format"], stored_bits=config["stored_bits"])
        if len(iq) < 2 or not np.all(np.isfinite(iq)):
            raise ValueError("IQ must contain at least two finite complex samples")
        # Component full scale is one. DC is retained in total mean-square power.
        components = np.column_stack((iq.real, iq.imag))
        upper = 1.0 if config["iq_format"] in {"cf32", "cu8"} else 1 - 2.0 ** (1 - config["stored_bits"])
        clipped = np.any((components <= -1) | (components >= upper), axis=1)
        power = float(np.mean(np.abs(iq)**2))
        if power <= 0:
            raise ValueError("zero-power IQ cannot be calibrated in dB")
        clipping = float(np.mean(clipped))
        rows.append({"iq_path": point["iq_path"], "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                     "input_level_dbm": level, "samples": len(iq),
                     "rms_dbfs": float(10 * np.log10(power)), "peak_component": float(np.max(np.abs(components))),
                     "clipping_fraction": clipping, "fit_requested": point["fit"],
                     "fit_used": point["fit"] and clipping <= max_clipping_fraction})
    selected = [row for row in rows if row["fit_used"]]
    if len(selected) < 3 or len({row["input_level_dbm"] for row in selected}) < 3:
        raise ValueError("select at least three distinct unclipped input levels for fitting")
    x = np.array([row["input_level_dbm"] for row in selected])
    y = np.array([row["rms_dbfs"] for row in selected])
    slope, intercept = np.polyfit(x, y, 1)
    k = float(np.mean(x - y))
    residual = x - (y + k)
    residual_sd = float(np.std(residual, ddof=1))
    for row in rows:
        row["offset_model_residual_db"] = row["input_level_dbm"] - (row["rms_dbfs"] + k)
    return {"schema_version": 1, "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(), "evidence": metadata["evidence"], "configuration": config,
            "power_convention": "10 log10(mean(|I+jQ|^2)), component full scale 1, DC retained",
            "max_clipping_fraction": max_clipping_fraction, "points": rows,
            "fit": {"slope_db_per_db": float(slope), "intercept_dbfs": float(intercept), "k_db": k,
                    "input_range_dbm": [float(x.min()), float(x.max())],
                    "offset_residual_sd_db": residual_sd,
                    "common_standard_uncertainty_db": uncertainty,
                    "k_standard_uncertainty_db": float(np.hypot(uncertainty, residual_sd / np.sqrt(len(x)))),
                    "uncertainty_model": "common input-level standard uncertainty plus independent offset residual scatter/sqrt(n)",
                    "validity": "operator-selected range; inspect slope and residuals for compression and noise bias"}}


def synthetic_manifest(directory: Path):
    config = dict(device="synthetic", firmware="synthetic", frequency_hz=915e6,
                  sample_rate_hz=1e6, bandwidth_hz=500e3, rx_gain_db=30, gain_mode="manual",
                  reference_plane="synthetic DUT input", level_basis="relative", iq_format="cf32", stored_bits=12)
    points = []
    phase = np.exp(2j * np.pi * np.arange(4096) * 0.125)
    for index, level in enumerate([-90, -85, -80, -75, -70, -65, -60, -55, -45]):
        # The fixture uses K=-50 dB, so digital level is input level + 50 dB.
        iq = 10 ** ((level + 50) / 20) * phase
        pairs = np.column_stack((np.clip(iq.real, -1, 1), np.clip(iq.imag, -1, 1)))
        name = f"point-{index}.cf32"
        pairs.astype("<f4").tofile(directory / name)
        points.append(dict(input_level_dbm=level, iq_path=name, fit=True))
    path = directory / "sweep.json"
    path.write_text(json.dumps(dict(evidence="synthetic", configuration=config,
                                   common_standard_uncertainty_db=0.25, points=points)), encoding="utf-8")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--manifest", type=Path)
    source.add_argument("--self-test", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-clipping-fraction", type=float, default=0.001)
    args = parser.parse_args()
    if args.output is None:
        if args.manifest:
            parser.error("saved measurements require an explicit --output path")
        args.output = ROOT / "docs/assets/lab611_synthetic_sweep.json"
    try:
        if args.self_test:
            with tempfile.TemporaryDirectory() as temporary:
                result = analyze(synthetic_manifest(Path(temporary)), args.max_clipping_fraction)
            if not np.isclose(result["fit"]["k_db"], -50, atol=1e-4) or result["points"][-1]["fit_used"]:
                raise ValueError("synthetic calibration regression failed")
        else:
            result = analyze(args.manifest, args.max_clipping_fraction)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for language in ("en", "ru"):
            fig, axes = plt.subplots(2, 1, figsize=(7, 6), sharex=True)
            for used, marker in ((True, "o"), (False, "x")):
                rows = [row for row in result["points"] if row["fit_used"] == used]
                x = [row["input_level_dbm"] for row in rows]
                label = ("fit" if used else "excluded") if language == "en" else ("аппроксимация" if used else "исключено")
                axes[0].scatter(x, [row["rms_dbfs"] for row in rows], marker=marker, label=label)
                axes[1].scatter(x, [row["offset_model_residual_db"] for row in rows], marker=marker)
            limits = result["fit"]["input_range_dbm"]
            axes[0].plot(limits, np.array(limits) - result["fit"]["k_db"], color="black")
            axes[0].set_ylabel("RMS, dBFS")
            axes[0].set_title(result["evidence"] if language == "en" else ("Синтетические данные" if result["evidence"] == "synthetic" else "Данные измерения"))
            axes[0].legend()
            axes[1].set_ylabel("Residual, dB" if language == "en" else "Остаток, дБ")
            axes[1].set_xlabel("Declared input level, dBm" if language == "en" else "Заданный входной уровень, dBm")
            for ax in axes:
                ax.grid(alpha=0.3)
            fig.tight_layout()
            fig.savefig(args.output.with_name(args.output.stem + f"_{language}.png"), dpi=160)
            plt.close(fig)
        print(json.dumps(result["fit"], indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
