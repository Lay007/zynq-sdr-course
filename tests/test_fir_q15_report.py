"""A failed FIR simulation must not leave the PASS report of an earlier run."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/run_fir_q15_stream.py"
spec = importlib.util.spec_from_file_location("run_fir_q15_stream", SCRIPT)
stream = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stream)


def stored(directory):
    return json.loads((directory / "report.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("error", [RuntimeError("mismatch"), SystemExit("bad lock")])
def test_failure_replaces_an_old_pass(tmp_path, error):
    stream.save_report(tmp_path, '{"status": "PASS"}\n')
    with pytest.raises(type(error)):
        with stream.verdict(tmp_path):
            assert stored(tmp_path)["status"] == "INCOMPLETE"
            raise error
    assert stored(tmp_path) == {"status": "FAIL", "reason": str(error)}


def test_interruption_leaves_incomplete(tmp_path):
    stream.save_report(tmp_path, '{"status": "PASS"}\n')
    with pytest.raises(KeyboardInterrupt):
        with stream.verdict(tmp_path):
            raise KeyboardInterrupt
    assert stored(tmp_path)["status"] == "INCOMPLETE"


def test_success_keeps_the_written_report(tmp_path):
    with stream.verdict(tmp_path):
        stream.save_report(tmp_path, '{"status": "PASS"}\n')
    assert stored(tmp_path) == {"status": "PASS"}
    assert [p.name for p in tmp_path.iterdir()] == ["report.json"]
