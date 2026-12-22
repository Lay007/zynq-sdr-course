#!/usr/bin/env python3
"""Randomized scoreboard and mutation test for fir_q15_stream.

The scoreboard computes its own reference, so it does not depend on the vector
files. With --mutation the same bench and the directed vector bench run on
temporary RTL copies with one injected defect each. Repository files stay
unchanged, and an RTL copy that does not compile never counts as detected.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import tempfile

import run_fir_q15_stream as stream

BENCH = stream.BLOCK / "tb/tb_fir_q15_scoreboard.sv"
FOLDED, PIPELINED, PARALLEL = 1, 2, 0

# id, architecture, original, mutated, expected effect
MUTANTS = (
    ("SV1", PARALLEL, "0: bias = sum[ACC_W-1] ? 16'sd16383 : 16'sd16384;", "0: bias = 16'sd16384;",
     "negative ties round up"),
    ("SV2", PIPELINED, "if (rounded > 32767)", "if (rounded > 32768)", "32768 wraps to -32768"),
    ("SV3", FOLDED, "tap < filled ? memory[read_at] : 16'sd0", "memory[read_at]",
     "samples from before the reset reach the sum"),
    ("SV4", FOLDED, "assign s_ready = !rst && !busy && output_free;", "assign s_ready = !rst && !busy;",
     "a new result overwrites a stalled one"),
    ("SV5", PIPELINED, "if (output_free) node[i] <= node[2*i] + node[2*i+1];", "node[i] <= node[2*i] + node[2*i+1];",
     "adder stages move during a stall"),
    ("SV6", PIPELINED, "valid <= (valid << 1) | accept;", "valid <= (valid << 1) | s_valid;",
     "equivalent while output_free implies s_ready"),
    ("SV7", PARALLEL, "else if (accept)\n                    line <=", "else if (s_valid)\n                    line <=",
     "a waiting sample enters the history repeatedly"),
    ("SV8", FOLDED, "issuing && tap == TAPS - 1;", "issuing && tap == TAPS - 2;", "the last product is lost"),
    ("SV9", PIPELINED, "if (rst) begin\n                    valid <= 0;", "if (rst) begin",
     "samples in flight survive the reset"),
    ("SV10", PARALLEL, "wire output_free = !m_valid || m_ready;", "wire output_free = 1'b1;",
     "backpressure is ignored"),
    ("SV11", FOLDED, "if (filled != TAPS)", "if (filled < TAPS - 1)", "the oldest coefficient never contributes"),
)
# A defect of a full history needs long filters, where random resets hide it.
SIZES = {"SV11": (31, 127)}
EQUIVALENT = {"SV6"}


def config(taps, arch, rounding=0):
    return taps, arch, rounding, 31 + taps.bit_length()


def scoreboard(simulator, folder, settings, cycles, seed, violate=False, rtl=stream.RTL):
    folder.mkdir()
    plusargs = [f"cycles={cycles}", f"seed={seed}"] + ["violate"] * violate
    fields, _ = stream.run_bench(simulator, folder, settings, plusargs, rtl, BENCH)
    return fields


def random_runs(simulator, work, sizes, cycles, seeds, jobs):
    tasks = [(config(taps, arch), seed, False) for taps in sizes for arch in range(3) for seed in seeds]
    # The other rounding rules share the datapath, so one short filter covers them.
    tasks += [(config(4, arch, rounding), seeds[0], False) for arch in range(3) for rounding in (1, 2, 3)]
    tasks += [(config(4, arch), seeds[0], True) for arch in range(3)]

    def one(item):
        number, (settings, seed, violate) = item
        fields = scoreboard(simulator, work / f"random{number:03d}", settings, cycles, seed, violate)
        return {**fields, "arch": stream.ARCHS[settings[1]], "rounding": stream.ROUNDING[settings[2]], "seed": seed,
                "source": "protocol violations" if violate else "compliant"}

    with ThreadPoolExecutor(jobs) as pool:
        return list(pool.map(one, enumerate(tasks)))


def mutation(simulator, work, cycles, jobs):
    _, cases = stream.load()
    original = stream.RTL.read_text(encoding="utf-8")

    def judge(run):
        try:
            run()
            return "passes", None
        except stream.BuildError as error:
            return "does not compile", str(error)[-300:]
        except RuntimeError as error:
            # Keep file names but drop directories of the machine that ran this.
            text = re.sub(r"[^\s:]*[/\\]([\w.]+)", r"\1", str(error))
            lines = [t for t in text.splitlines() if "FATAL" in t.upper() or "MISMATCH" in t]
            return "fails", lines[0].strip()[:160] if lines else text[-160:]

    def both(name, arch, text, sizes):
        folder = work / name
        folder.mkdir()
        rtl = folder / "fir_q15_stream.sv"
        rtl.write_text(text, encoding="utf-8", newline="\n")
        verdicts = {"scoreboard": [], "directed": []}
        for taps in sizes:
            settings = config(taps, arch)
            verdicts["scoreboard"].append(judge(
                lambda: scoreboard(simulator, folder / f"s{taps}", settings, cycles, 1, rtl=rtl)))
            build = folder / f"d{taps}"
            build.mkdir()
            group = [c for c in cases.values() if len(c["taps"]) == taps]
            stream.write_vectors(build / "vectors.txt", group, "half_away")
            verdicts["directed"].append(judge(lambda: stream.run_bench(simulator, build, settings, [], rtl)))
        return verdicts

    def one(mutant):
        name, arch, before, after, effect = mutant
        if original.count(before) != 1:
            raise SystemExit(f"{name}: expected one occurrence of {before!r}")
        sizes = SIZES.get(name, (4, 9))
        verdicts = both(name, arch, original.replace(before, after), sizes)
        outcomes = [o for v in verdicts.values() for o, _ in v]
        killed = [bench for bench, v in verdicts.items() if any(o == "fails" for o, _ in v)]
        # Each bench has to notice SV11 at both sizes: that is what the directed phase adds.
        if name in SIZES and any(o != "fails" for o in outcomes):
            killed = []
        status = "INVALID" if "does not compile" in outcomes else "KILLED" if killed else \
            "EQUIVALENT" if name in EQUIVALENT else "SURVIVED"
        first = {bench: next((m for o, m in v if o == "fails"), None) for bench, v in verdicts.items()}
        return {"id": name, "arch": stream.ARCHS[arch], "original": before, "mutated": after,
                "expected_effect": effect, "taps": list(sizes), "status": status, "detected_by": killed, "first_failure": first}

    with ThreadPoolExecutor(jobs) as pool:
        for arch, verdicts in enumerate(pool.map(lambda a: both(f"control{a}", a, original, (4, 9)), range(3))):
            if any(o != "passes" for v in verdicts.values() for o, _ in v):
                raise RuntimeError(f"unmodified {stream.ARCHS[arch]} copy: {verdicts}")
        return list(pool.map(one, MUTANTS))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--simulator", choices=("iverilog", "verilator", "xsim"), default="iverilog")
    parser.add_argument("--mutation", action="store_true", help="test injected defects instead of the original RTL")
    parser.add_argument("--taps", type=int, nargs="+", default=[1, 2, 4, 9, 31, 127])
    parser.add_argument("--cycles", type=int, default=20000, help="clock cycles for each configuration and seed")
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--artifacts-dir", type=Path, help="write report.json here")
    args = parser.parse_args()
    with stream.verdict(args.artifacts_dir):
        with tempfile.TemporaryDirectory(prefix="fir-q15-random-") as temporary:
            if args.mutation:
                results = mutation(args.simulator, Path(temporary), args.cycles, args.jobs)
                for r in results:
                    print(f"{r['id']}: {r['status']} by {', '.join(r['detected_by']) or '-'} ({r['expected_effect']})")
                executed = [r for r in results if r["status"] in ("KILLED", "SURVIVED")]
                killed = sum(r["status"] == "KILLED" for r in executed)
                summary = {"executed": len(executed), "killed": killed}
                if killed != len(executed) or any(r["status"] == "INVALID" for r in results):
                    raise SystemExit("a mutant survived or did not compile")
            else:
                results = random_runs(args.simulator, Path(temporary), args.taps, args.cycles, args.seeds, args.jobs)
                compliant = [r for r in results if r["source"] == "compliant"]
                summary = {key: sum(r[key] for r in compliant) for key in
                           ("cycles", "accepted", "delivered", "discarded", "resets_busy", "resets_stalled",
                            "oldest_visible")}
        report = {"status": "PASS", "evidence_level": "RTL simulation",
                  "simulator": stream.tool_version(args.simulator), "rtl_sha256": stream.digest(stream.RTL),
                  "testbench_sha256": stream.digest(BENCH), **summary}
        if args.artifacts_dir:
            rows = ",\n  ".join(json.dumps(r) for r in results)
            head = json.dumps(report, indent=1).rstrip("}\n")
            stream.save_report(args.artifacts_dir, f'{head},\n "results": [\n  {rows}\n ]\n}}\n')
    print(f"PASS {report['simulator']}: " + ", ".join(f"{k} {v}" for k, v in summary.items()))


if __name__ == "__main__":
    main()
