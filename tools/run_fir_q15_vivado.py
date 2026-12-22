#!/usr/bin/env python3
"""Route fir_q15_stream variants out of context and tabulate the reports."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from run_fir_q15_stream import ARCHS, ROOT, ROUNDING, RTL, digest
from summarize_fir_architectures import read_routed

XDC = ROOT / "tools/fir_architectures_ooc.xdc"
TCL = ROOT / "tools/vivado_fir_q15_stream.tcl"


def minimum_width(taps):
    return 31 + taps.bit_length()


def matrix():
    """Return (taps, arch, rounding, accumulator width) without repeats."""
    configs = [(taps, arch, 0, minimum_width(taps)) for taps in (4, 31, 127) for arch in range(3)]
    configs += [(31, arch, 0, width) for arch in (1, 2) for width in (40, 48, 64)]
    configs += [(31, 1, rounding, minimum_width(31)) for rounding in (1, 2, 3)]
    return configs


def name(config):
    return "t{}_a{}_r{}_w{}".format(*config)


def route(vivado, reports, timeout, config):
    if (reports / f"{name(config)}_route.rpt").is_file():
        return name(config), "kept"
    with tempfile.TemporaryDirectory(prefix="fir-q15-vivado-") as work:
        command = [vivado, "-mode", "batch", "-nojournal", "-notrace", "-source", str(TCL),
                   "-tclargs", str(reports), *map(str, config)]
        try:
            result = subprocess.run(command, cwd=work, capture_output=True, text=True,
                                    errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            return name(config), "timeout"
        if result.returncode:
            (reports / f"{name(config)}_failed.log").write_text(result.stdout, encoding="utf-8")
            return name(config), "failed"
    return name(config), "routed"


def summarize(reports, configs):
    rows, metadata = [], None
    for config in configs:
        if not (reports / f"{name(config)}_route.rpt").is_file():
            continue
        found, resources = read_routed(reports, name(config))
        if metadata not in (None, found):
            raise ValueError("reports use different tools, devices or clocks")
        metadata = found
        taps, arch, rounding, width = config
        levels = (taps - 1).bit_length()
        interval = taps + 4 if arch == 1 else 1
        rows.append({"taps": taps, "arch": ARCHS[arch], "rounding": ROUNDING[rounding], "acc_w": width,
                     "latency_clocks": (1, taps + 4, levels + 2)[arch], "interval_clocks": interval,
                     **resources,
                     # Meaningful as a rate only when setup timing is met.
                     "schedule_msps_at_constraint": 1000 / (metadata["clock_period_ns"] * interval)
                     if resources["wns_ns"] >= 0 else None})
    return {"evidence_level": "post-route, out of context", **metadata,
            "sources_sha256": {p.relative_to(ROOT).as_posix(): digest(p) for p in (RTL, XDC, TCL)},
            "missing": [name(c) for c in configs if not (reports / f"{name(c)}_route.rpt").is_file()],
            "variants": rows}


def table(result):
    lines = ["| Taps | Architecture | Rounding | ACC_W | Latency | II | LUT | FF | DSP48E1 | BRAM | WNS, ns | WHS, ns |",
             "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for r in result["variants"]:
        lines.append("| {taps} | {arch} | {rounding} | {acc_w} | {latency_clocks} | {interval_clocks} | {slice_luts} | "
                     "{slice_flip_flops} | {dsp48e1} | {bram_tiles:g} | {wns_ns:+.3f} | {whs_ns:+.3f} |".format(**r))
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path)
    parser.add_argument("--vivado", help="vivado executable; omit to summarize existing reports")
    parser.add_argument("--jobs", type=int, default=2, help="each Vivado process can use several GB of RAM")
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--summary", type=Path, help="write JSON here and a Markdown table beside it")
    args = parser.parse_args()
    reports = args.reports.resolve()
    reports.mkdir(parents=True, exist_ok=True)
    configs = matrix()
    if args.vivado:
        vivado = shutil.which(args.vivado) or args.vivado
        with ThreadPoolExecutor(args.jobs) as pool:
            for label, status in pool.map(lambda c: route(vivado, reports, args.timeout, c), configs):
                print(label, status, flush=True)
    result = summarize(reports, configs)
    if args.summary:
        args.summary.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")
        args.summary.with_suffix(".md").write_text(table(result), encoding="utf-8", newline="\n")
    print(table(result), end="")


if __name__ == "__main__":
    main()
