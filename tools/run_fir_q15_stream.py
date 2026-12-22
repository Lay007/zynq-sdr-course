#!/usr/bin/env python3
"""Simulate fir_q15_stream against the shared FIR Q15 rounding-profile vectors."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BLOCK = ROOT / "blocks/block_05_fpga_hdl_flow"
RTL = BLOCK / "rtl/fir_q15_stream.sv"
BENCH = BLOCK / "tb/tb_fir_q15_stream.sv"
VECTORS = BLOCK / "tb/fir_q15_profiles"
ARCHS = ("parallel", "folded", "pipelined")
ROUNDING = ("half_away", "half_even", "half_up", "floor")
MODES = 4  # handshake patterns per case in the testbench


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(source=None):
    lock = json.loads((VECTORS / "vectors.lock.json").read_text(encoding="ascii"))
    for name, expected in lock["sha256"].items():
        if digest(VECTORS / name) != expected:
            raise SystemExit(f"{name}: differs from vectors.lock.json")
        if source and digest(source / lock["path"] / name) != expected:
            raise SystemExit(f"{name}: source checkout differs from vectors.lock.json")
    cases = {}
    for entry in json.loads((VECTORS / "manifest.json").read_text(encoding="ascii"))["cases"]:
        with (VECTORS / f"{entry['name']}.csv").open(encoding="ascii", newline="") as stream:
            rows = list(csv.DictReader(stream))
        case = {c: [int(r[c]) for r in rows] for c in ("x", "acc", *ROUNDING)}
        case["taps"] = [int(r["tap"]) for r in rows if r["tap"]]
        cases[entry["name"]] = case
    return lock, cases


def check_course_reference(cases):
    """The Python exercise rounds ties to even; compare it with that profile."""
    path = ROOT / "practice/fir-q15/reference.py"
    spec = importlib.util.spec_from_file_location("fir_q15_reference", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name, case in cases.items():
        if module.fir_q15(case["x"], case["taps"]) != case["half_even"]:
            raise SystemExit(f"{name}: practice reference differs from the half_even profile")


def rtl_model(acc, width, rounding):
    """Requantize with every sum wrapped to `width` bits, as the RTL does."""
    def wrap(v):
        return (v + (1 << (width - 1))) % (1 << width) - (1 << (width - 1))
    acc = wrap(acc)
    bias = (16384 - (acc < 0), 16384 - (not acc >> 15 & 1), 16384, 0)[rounding]
    return max(-32768, min(32767, wrap(acc + bias) >> 15))


def write_vectors(path, cases, profile):
    lines = [str(len(cases))]
    for case in cases:
        lines.append(str(len(case["x"])))
        lines += [f"{x} {y}" for x, y in zip(case["x"], case[profile])]
        lines.append(" ".join(map(str, case["taps"])))
    path.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")


def tool_version(simulator):
    command = {"iverilog": ["iverilog", "-V"], "verilator": ["verilator", "--version"],
               "xsim": ["xelab", "-version"]}[simulator]
    command[0] = shutil.which(command[0]) or command[0]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.splitlines()[0]


class BuildError(RuntimeError):
    """The simulator did not accept the sources."""


def run_bench(simulator, build, config, plusargs, rtl=RTL, bench=BENCH):
    """Compile and run one testbench; return the fields of its DONE line and the log."""
    params = dict(zip(("TAPS", "ARCH", "ROUNDING", "ACC_W"), config))
    top = bench.stem
    if simulator == "iverilog":
        steps = [["iverilog", "-g2012", "-Wall", "-Wno-timescale", "-s", top,
                  *(f"-P{top}.{k}={v}" for k, v in params.items()),
                  "-o", "sim.vvp", str(rtl), str(bench)],
                 ["vvp", "sim.vvp", *(f"+{a}" for a in plusargs)]]
    elif simulator == "verilator":
        steps = [["verilator", "--binary", "--timing", "-CFLAGS", "-O0", "-Wno-fatal", "-Wno-WIDTH", "--top-module", top,
                  *(f"-G{k}={v}" for k, v in params.items()), "-Mdir", "obj", str(rtl), str(bench)],
                 [str(build / "obj" / f"V{top}"), *(f"+{a}" for a in plusargs)]]
    else:
        # The Windows wrapper splits arguments at "=", so use an options file.
        (build / "xelab.f").write_text("".join(f'-generic_top "{k}={v}"\n' for k, v in params.items()),
                                       encoding="ascii")
        # The same splitting affects plusargs with a value.
        (build / "xsim.f").write_text("".join(f'-testplusarg "{a}"\n' for a in plusargs), encoding="ascii")
        steps = [["xvlog", "--sv", str(rtl), str(bench)],
                 ["xelab", top, "-s", "sim", "--timescale", "1ns/1ps", "-f", "xelab.f"],
                 ["xsim", "sim", "-R", "-f", "xsim.f"]]
    log = ""
    for step in steps:
        # Windows resolves vendor tools through PATH extensions.
        step[0] = shutil.which(step[0]) or step[0]
        result = subprocess.run(step, cwd=build, capture_output=True, text=True, timeout=600)
        log += result.stdout + result.stderr
        (build / "log.txt").write_text(log, encoding="utf-8", newline="\n")
        if result.returncode:
            kind = RuntimeError if step is steps[-1] else BuildError
            raise kind(f"{build.name}: {step[0]} failed\n{log[-3000:]}")
    done = re.search(r"DONE (.*)", log)
    if not done or "Fatal" in log:
        raise RuntimeError(f"{build.name}: no completion record\n{log[-3000:]}")
    fields = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", done.group(1))}
    if (fields["taps"], fields["arch"], fields["rounding"], fields["acc_w"]) != tuple(config):
        raise RuntimeError(f"{build.name}: simulated parameters differ")
    return fields, log


def simulate(simulator, work, config, vectors):
    taps, arch, rounding, width = config
    build = work / f"t{taps}_{ARCHS[arch]}_{ROUNDING[rounding]}_w{width}"
    build.mkdir()
    shutil.copyfile(vectors, build / "vectors.txt")
    fields, log = run_bench(simulator, build, config, ["count_mismatches"])
    first = re.search(r"FIRST MISMATCH (.*)", log)
    return {**fields, "arch": ARCHS[arch], "rounding": ROUNDING[rounding],
            "first_mismatch": first.group(1).strip() if first else None}


def plan(cases, quick):
    """Yield configuration, reference profile, cases and predicted mismatches."""
    sizes = sorted({len(c["taps"]) for c in cases.values()})
    for taps in sizes:
        group = [c for c in cases.values() if len(c["taps"]) == taps]
        width = 31 + taps.bit_length()
        for arch in range(3):
            for rounding, profile in enumerate(ROUNDING):
                if quick and rounding and taps not in (1, 4):
                    continue
                yield (taps, arch, rounding, width), profile, group
            # Negative controls: the course rounding rule and one missing
            # accumulator bit, both judged against the reference contract.
            yield (taps, arch, 2, width), "half_away", group
            yield (taps, arch, 0, width - 1), "half_away", group


def predicted(config, profile, group):
    _, _, rounding, width = config
    return MODES * sum(rtl_model(a, width, rounding) != y
                       for c in group for a, y in zip(c["acc"], c[profile]))


def run(simulator, work, cases, quick, jobs):
    tasks = []
    for number, (config, profile, group) in enumerate(plan(cases, quick)):
        folder = work / f"run{number:03d}"
        folder.mkdir()
        write_vectors(folder / "vectors.in", group, profile)
        tasks.append((config, profile, group, folder))

    def one(task):
        config, profile, group, folder = task
        result = simulate(simulator, folder, config, folder / "vectors.in")
        expected = predicted(config, profile, group)
        outputs = MODES * sum(len(c["x"]) for c in group)
        if result["compared"] != outputs or result["mismatches"] != expected:
            raise RuntimeError(f"{config} against {profile}: {result}, expected {expected} mismatches")
        contract = ROUNDING[config[2]] == profile and config[3] == 31 + config[0].bit_length()
        if contract and expected:
            raise RuntimeError(f"{config}: model predicts a contract violation")
        # The vectors must show that the documented minimum width is necessary.
        if config[3] < 31 + config[0].bit_length() and config[0] in (4, 9, 31, 63, 127) and not expected:
            raise RuntimeError(f"{config}: no vector needs the full accumulator width")
        return {**result, "reference": profile, "kind": "contract" if contract else "negative_control",
                "predicted_mismatches": expected}

    with ThreadPoolExecutor(jobs) as pool:
        return list(pool.map(one, tasks))


def check_course_rtl(work, cases):
    """Drive the unchanged four-tap IQ lab RTL and testbench with shared vectors."""
    short = {n: c for n, c in cases.items() if len(c["taps"]) <= 4 and len(c["x"]) <= 512}
    rtl, bench = BLOCK / "rtl/fir_iq_architectures.sv", BLOCK / "tb/tb_fir_iq_architectures.sv"

    def execute(arch, profile, names):
        folder = work / f"course_{arch}_{profile}"
        folder.mkdir()
        rows = [str(len(names))]
        for name in names:
            case = short[name]
            taps = case["taps"] + [0] * (4 - len(case["taps"]))
            rows.append(" ".join(map(str, [*taps, len(case["x"])])))
            # Periodic gaps and equal I and Q inputs satisfy the lab testbench.
            rows += [f"{7 if n % 13 == 12 else 0} {x} {x} {y} {y}"
                     for n, (x, y) in enumerate(zip(case["x"], case[profile]))]
        (folder / "fir_vectors.txt").write_text("\n".join(rows) + "\n", encoding="ascii", newline="\n")
        top = "tb_fir_iq_architectures"
        subprocess.run(["iverilog", "-g2012", "-s", top, f"-P{top}.ARCH={arch}", "-o", "sim.vvp",
                        str(rtl), str(bench)], cwd=folder, check=True)
        return subprocess.run(["vvp", "sim.vvp"], cwd=folder, capture_output=True, text=True, timeout=60)

    results = []
    for arch, name in enumerate(ARCHS):
        passed = execute(arch, "half_up", list(short))
        compared = re.search(r"PASS ARCH=\d compared=(\d+)", passed.stdout)
        if passed.returncode or not compared:
            raise RuntimeError(f"course {name} RTL differs from half_up:\n{passed.stdout}")
        # Against the reference contract it must stop at the first negative tie.
        failed = execute(arch, "half_away", ["legacy_ties"])
        difference = re.search(r"sample 1 got \(0,0\), expected \(-1,-1\)", failed.stdout)
        if failed.returncode == 0 or not difference:
            raise RuntimeError(f"course {name} RTL: unexpected contract difference")
        results.append({"arch": name, "half_up_outputs": int(compared.group(1)),
                        "half_away_first_difference": difference.group(0)})
    return results


def save_report(directory, text):
    """Replace report.json in one step, so a reader never sees half of it."""
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / "report.json.tmp"
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, directory / "report.json")


@contextmanager
def verdict(directory):
    """Never leave the PASS of an earlier run beside a failed or stopped one."""
    if not directory:
        yield
        return
    save_report(directory, json.dumps({"status": "INCOMPLETE", "reason": "run started, no verdict"}) + "\n")
    try:
        yield
    except (Exception, SystemExit) as error:
        save_report(directory, json.dumps({"status": "FAIL", "reason": str(error)[:3000]}, indent=1) + "\n")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulator", choices=("iverilog", "verilator", "xsim"), default="iverilog")
    parser.add_argument("--quick", action="store_true", help="alternative rounding rules at 1 and 4 taps only")
    parser.add_argument("--taps", type=int, nargs="+", help="limit the run to these filter lengths")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--source", type=Path, help="cpp-dsp-showcase checkout to compare with the snapshot")
    parser.add_argument("--artifacts-dir", type=Path, help="keep logs and write report.json here")
    args = parser.parse_args()
    with verdict(args.artifacts_dir):
        lock, cases = load(args.source)
        check_course_reference(cases)
        selected = {n: c for n, c in cases.items() if not args.taps or len(c["taps"]) in args.taps}
        if not selected:
            parser.error("no vector case has the requested length")
        with tempfile.TemporaryDirectory(prefix="fir-q15-") as temporary:
            results = run(args.simulator, Path(temporary), selected, args.quick, args.jobs)
            course = check_course_rtl(Path(temporary), cases) if args.simulator == "iverilog" else None
        contract = [r for r in results if r["kind"] == "contract"]
        controls = [r for r in results if r["kind"] != "contract"]
        report = {"status": "PASS", "evidence_level": "RTL simulation",
                  "simulator": tool_version(args.simulator),
                  "vector_commit": lock["commit"], "rtl_sha256": digest(RTL), "testbench_sha256": digest(BENCH),
                  "contract_outputs_compared": sum(r["compared"] for r in contract), "course_rtl": course}
        if args.artifacts_dir:
            # One configuration per line keeps the report reviewable in a diff.
            rows = ",\n  ".join(json.dumps(r) for r in results)
            head = json.dumps(report, indent=1).rstrip("}\n")
            save_report(args.artifacts_dir, f'{head},\n "results": [\n  {rows}\n ]\n}}\n')
    print(f"PASS {report['simulator']}: {len(contract)} configurations, "
          f"{sum(r['compared'] for r in contract)} outputs exact; {len(controls)} negative controls, "
          f"{sum(r['mismatches'] > 0 for r in controls)} with mismatches, all as predicted")


if __name__ == "__main__":
    main()
