import sys

import numpy as np
import pytest

from blocks.block_01_intro_sdr.python import iq_analysis_example as iq


@pytest.mark.parametrize("size", [0, 2, 5])
def test_reject_incomplete_capture(tmp_path, size):
    path = tmp_path / "tone.ci16"
    path.write_bytes(bytes(size))
    with pytest.raises(ValueError, match="complete IQ"):
        iq.load_iq_file(path, np.dtype("int16"))


@pytest.mark.parametrize("flag,value", [("--fs", "0"), ("--fs", "nan"), ("--fs", "inf"),
                                         ("--nfft", "0"), ("--nfft", "-1"), ("--dtype", "float32")])
def test_invalid_cli(monkeypatch, capsys, flag, value):
    monkeypatch.setattr(sys, "argv", ["iq", "tone.ci16", flag, value])
    with pytest.raises(SystemExit) as error:
        iq.main()
    assert error.value.code == 2
    assert flag in capsys.readouterr().err


def test_quarter_rate_tone(tmp_path, monkeypatch, capsys):
    path = tmp_path / "tone.ci16"
    np.array([100, 0, 0, 100, -100, 0, 0, -100] * 8, dtype=np.int16).tofile(path)
    monkeypatch.setattr(sys, "argv", ["iq", str(path), "--fs", "8000"])
    monkeypatch.setattr(iq.plt, "show", lambda: None)
    iq.main()
    iq.plt.close()
    assert "frequency: 2000.0 Hz" in capsys.readouterr().out
