"""Regressions for synthetic resolution and saved-IQ calibration experiments."""
import json
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "blocks/block_03_dsp_basics/python"))
sys.path.insert(0, str(ROOT / "blocks/block_06_rf_frontend_and_ad9363/python"))
sys.path.insert(0, str(ROOT / "tools"))

from lab_3_1_fft_resolution import experiment  # noqa: E402
from lab_3_1_fft_windows import spectrum_dbfs  # noqa: E402
from lab_6_11_calibration_sweep import analyze, synthetic_manifest  # noqa: E402
from run_all_labs import LABS  # noqa: E402


def test_lab_runner_entries_have_callable_validators_and_artifact_paths():
    for lab in LABS:
        assert all(isinstance(path, str) for path in lab.expected_artifacts), lab.name
        assert lab.validator is None or callable(lab.validator), lab.name
    resolution = [lab for lab in LABS if "lab_3_1_fft_resolution.py" in " ".join(lab.command)]
    assert len(resolution) == 1
    assert "docs/assets/lab31_resolution.json" in resolution[0].expected_artifacts


def test_padding_preserves_record_spectrum_and_window_bandwidth():
    short, padded, long = experiment()
    assert short["samples"] == padded["samples"]
    assert padded["enbw_hz"] == short["enbw_hz"]
    np.testing.assert_allclose(short["magnitude_dbfs"], padded["magnitude_dbfs"][::8], atol=1e-10)
    assert long["grid_spacing_hz"] == padded["grid_spacing_hz"]
    assert long["enbw_hz"] < padded["enbw_hz"] / 7
    for case, expected_dip in ((padded, False), (long, True)):
        frequencies, magnitudes = case["frequency_hz"], case["magnitude_dbfs"]
        center = magnitudes[np.argmin(abs(frequencies - 1006))]
        side = min(magnitudes[np.argmin(abs(frequencies - tone))] for tone in (1000, 1012))
        assert bool(center < side - 10) == expected_dip
    with pytest.raises(ValueError):
        spectrum_dbfs(np.ones(16), np.ones(16), 8)


def test_fit_recovers_known_offset_and_excludes_compressed_point(tmp_path):
    report = analyze(synthetic_manifest(tmp_path))
    assert report["fit"]["k_db"] == pytest.approx(-50, abs=1e-4)
    assert report["fit"]["slope_db_per_db"] == pytest.approx(1, abs=1e-5)
    assert report["fit"]["input_range_dbm"] == [-90, -55]
    assert report["fit"]["k_standard_uncertainty_db"] >= 0.25
    assert report["points"][-1]["clipping_fraction"] > 0.001
    assert report["points"][-1]["fit_used"] is False
    assert report["evidence"] == "synthetic"


def test_wrong_iq_scaling_changes_calibration_by_known_amount(tmp_path):
    manifest = synthetic_manifest(tmp_path)
    before = analyze(manifest)["fit"]["k_db"]
    meta = json.loads(manifest.read_text())
    for point in meta["points"]:
        path = tmp_path / point["iq_path"]
        (np.fromfile(path, dtype="<f4") / 2).astype("<f4").tofile(path)
    meta["points"][-1]["fit"] = False
    manifest.write_text(json.dumps(meta))
    assert analyze(manifest)["fit"]["k_db"] - before == pytest.approx(6.020599913, abs=1e-5)


@pytest.mark.parametrize("fault", ["agc", "too_few", "nan", "empty", "bad_bits"])
def test_invalid_calibration_inputs_fail(tmp_path, fault):
    manifest = synthetic_manifest(tmp_path)
    meta = json.loads(manifest.read_text())
    if fault == "agc":
        meta["configuration"]["gain_mode"] = "fast_attack"
    elif fault == "too_few":
        meta["points"] = meta["points"][:2]
    elif fault == "bad_bits":
        meta["configuration"]["stored_bits"] = 17
    else:
        path = tmp_path / meta["points"][0]["iq_path"]
        np.array([float("nan"), 0] if fault == "nan" else [], dtype="<f4").tofile(path)
    manifest.write_text(json.dumps(meta))
    with pytest.raises(ValueError):
        analyze(manifest)
