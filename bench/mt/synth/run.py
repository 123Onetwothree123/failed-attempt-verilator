#!/usr/bin/env python3
"""Build, check and time the synthetic independent-bank MT benchmark.

Usage (from the worktree root):

    python3 bench/mt/synth/run.py                 # 32 x 1024, 3 rounds
    python3 bench/mt/synth/run.py --levels 512
    python3 bench/mt/synth/run.py --skip-bench    # build only

Builds happen under /home/abc/gsim-probe/build.lock on cores 3,4,5.  Timed
runs happen under /home/abc/gsim-probe/bench.lock on the per-T core set.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import resource
import shutil
import statistics
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
import gen_synth  # noqa: E402

BUILD_LOCK = Path("/home/abc/gsim-probe/build.lock")
BENCH_LOCK = Path("/home/abc/gsim-probe/bench.lock")
BUILD_CORES = "3,4,5"
CORES = {
    1: "3",
    2: "3,4",
    4: "3,4,5,8",
    8: "3,4,5,8,9,10,11,12",
}
MIN_AVAIL_GB = 6

CODEGEN_FLAGS = (
    "--activation", "maskor",
    "--dirty-regs",
    "--lazy-pre",
    "--commit-changed",
    "--mt-absorb", "poll",
)


@contextmanager
def lock(path: Path):
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def check_memory():
    out = subprocess.check_output(["free", "-g"], text=True)
    for line in out.splitlines():
        if line.startswith("Mem:"):
            available = int(line.split()[6])
            if available < MIN_AVAIL_GB:
                raise SystemExit("available memory %d GB < %d GB; stopping"
                                 % (available, MIN_AVAIL_GB))
            return available
    raise SystemExit("cannot parse free -g")


def run_taskset(cores, cmd, cwd=ROOT, capture=True):
    full = ["taskset", "-c", cores] + [str(c) for c in cmd]
    start = time.perf_counter()
    proc = subprocess.run(full, cwd=str(cwd), text=True,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None)
    wall = time.perf_counter() - start
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout or "")
        sys.stderr.write(proc.stderr or "")
        raise SystemExit("command failed (%d): %s"
                         % (proc.returncode, " ".join(full)))
    return wall, (proc.stdout or ""), (proc.stderr or "")


def timed_run(cores, cmd):
    full = ["taskset", "-c", cores] + [str(c) for c in cmd]
    env = dict(os.environ)
    # Pin worker q to the q-th allocated core.  Without this the scheduler can
    # migrate workers off the reserved set and T=8 develops a bimodal wall.
    if "," in cores:
        env["GSIM_MT_PIN"] = cores
    start = time.perf_counter()
    proc = subprocess.Popen(full, cwd=str(ROOT), text=True, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pid, status, ru = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    out, err = proc.communicate()
    wall = time.perf_counter() - start
    return {
        "wall_s": wall,
        "user_s": ru.ru_utime,
        "sys_s": ru.ru_stime,
        "rss_kb": ru.ru_maxrss,
        "exit": proc.returncode,
        "stdout": out.strip(),
        "stderr": err.strip(),
    }


def text_bytes(path: Path):
    try:
        out = subprocess.check_output(["size", str(path)], text=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    for line in out.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 2 and fields[-1] == str(path):
            return int(fields[0])
    return None


def parse_checksum(stdout: str):
    fields = dict(item.split("=", 1) for item in stdout.split()
                  if "=" in item)
    return fields.get("checksum"), fields.get("stream"), fields.get("final")


def build(models_dir: Path, threads_list, eir_path: Path,
          groups_path: Path, cxx: str):
    models = {}
    with lock(BUILD_LOCK):
        for threads in threads_list:
            model_dir = models_dir / ("model_t%d" % threads)
            model_dir.mkdir(parents=True, exist_ok=True)
            owner_path = models_dir / ("owner_t%d.json" % threads)
            cmd = [sys.executable, "-m", "gen.eir.codegen",
                   "--eir", str(eir_path), "--groups", str(groups_path),
                   "--out", str(model_dir), "--threads", str(threads),
                   "--partition", str(owner_path)] + list(CODEGEN_FLAGS)
            codegen_wall, codegen_out, _ = run_taskset(BUILD_CORES, cmd)
            stats = json.loads((model_dir / "stats.json").read_text())
            binary = models_dir / ("synth_t%d" % threads)
            cmd = [cxx, "-O3", "-std=c++17", "-pthread", "-latomic",
                   "-I", str(model_dir), str(model_dir / "model.cpp"),
                   str(HERE / "synth_main.cpp"), "-o", str(binary)]
            compile_wall, _, _ = run_taskset(BUILD_CORES, cmd)
            models[threads] = {
                "model_dir": str(model_dir),
                "binary": str(binary),
                "codegen_wall_s": codegen_wall,
                "compile_wall_s": compile_wall,
                "model_cpp_bytes": (model_dir / "model.cpp").stat().st_size,
                "model_h_bytes": (model_dir / "model.h").stat().st_size,
                "text_bytes": text_bytes(binary),
                "binary_bytes": binary.stat().st_size,
                "stats": stats,
            }
            mt = stats.get("mt", {})
            print("built T=%d codegen %.2fs compile %.2fs text=%s "
                  "cross_fields=%s slice_ops=%s"
                  % (threads, codegen_wall, compile_wall,
                     models[threads]["text_bytes"],
                     mt.get("cross_fields", 0),
                     mt.get("slice_static_ops", [])),
                  flush=True)
    return models


def bench(models, cycles, rounds):
    results = {t: [] for t in models}
    with lock(BENCH_LOCK):
        for _round in range(rounds):
            for threads in models:
                run = timed_run(CORES[threads],
                                [models[threads]["binary"], cycles])
                checksum, stream, final = parse_checksum(run["stdout"])
                run["checksum"] = checksum
                run["stream"] = stream
                run["final"] = final
                results[threads].append(run)
    return results


def verify(models, cycles):
    """Untimed per-cycle output hash on every T (bit-identical check)."""
    results = {}
    with lock(BENCH_LOCK):
        for threads in models:
            run = timed_run(CORES[threads],
                            [models[threads]["binary"], cycles, "--stream"])
            checksum, stream, final = parse_checksum(run["stdout"])
            results[threads] = {
                "checksum": checksum,
                "stream": stream,
                "final": final,
                "stdout": run["stdout"],
            }
    return results


def summarize(models, runs):
    summary = {}
    for threads in models:
        walls = [r["wall_s"] for r in runs[threads]]
        summary[threads] = {
            "wall_s": statistics.median(walls),
            "wall_min_s": min(walls),
            "wall_max_s": max(walls),
            "wall_runs_s": walls,
            "user_s": statistics.median(r["user_s"] for r in runs[threads]),
            "sys_s": statistics.median(r["sys_s"] for r in runs[threads]),
            "rss_kb": statistics.median(r["rss_kb"] for r in runs[threads]),
            "checksum": runs[threads][0]["checksum"],
            "stream": runs[threads][0]["stream"],
            "final": runs[threads][0]["final"],
            "text_bytes": models[threads]["text_bytes"],
            "compile_wall_s": models[threads]["compile_wall_s"],
            "codegen_wall_s": models[threads]["codegen_wall_s"],
            "model_cpp_bytes": models[threads]["model_cpp_bytes"],
            "mt": models[threads]["stats"].get("mt", {}),
            "cycles": int(runs[threads][0]["stdout"].split()[0].split("=")[1])
            if runs[threads][0]["stdout"] else None,
        }
    base = summary[min(summary)]["wall_s"]
    for threads in summary:
        summary[threads]["speedup"] = base / summary[threads]["wall_s"]
    return summary


def write_markdown(path: Path, config, summary, memory_gb):
    if config.get("group_ops"):
        grouping = "groups capped at %d ops on bank boundaries" % (
            config["group_ops"])
    else:
        grouping = "one group per bank"
    lines = [
        "# Synthetic independent-bank MT scaling",
        "",
        "Design: %d banks x %d clocked combinational levels, %d primitive "
        "ops/cycle, %s, contiguous owner maps. The only state "
        "is one 32-bit register per bank; banks share only the clock/reset "
        "ports and neither is read by the logic." % (
            config["banks"], config["levels"], config["ops_per_cycle"],
            grouping),
        "",
        "Host available memory at start: %d GB. Build cores 3,4,5 under "
        "`build.lock`; timed on the per-T core sets under `bench.lock`. "
        "%d interleaved rounds, median wall. `%s`." % (
            memory_gb, config["rounds"], config["compiler"]),
        "",
        "| T | cores | median wall (s) | min | max | speedup vs T=1 | "
        "user (s) | RSS (MB) | .text (KB) | cross fields | slice ops | "
        "checksum | stream |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for threads in sorted(summary):
        row = summary[threads]
        mt = row["mt"]
        lines.append(
            "| %d | %s | %.4f | %.4f | %.4f | %.2fx | %.3f | %.1f | %.1f | "
            "%d | %s | %s | %s |" % (
                threads, CORES[threads], row["wall_s"], row["wall_min_s"],
                row["wall_max_s"], row["speedup"], row["user_s"],
                row["rss_kb"] / 1024.0,
                (row["text_bytes"] or 0) / 1024.0,
                mt.get("cross_fields", 0),
                mt.get("slice_static_ops", []),
                row["checksum"], row["stream"]))
    lines += [
        "",
        "`checksum` XORs every output every 64 cycles; `stream` is FNV-1a",
        "over every output on every cycle.  Both, and `final`, must be",
        "identical for all T; a mismatch aborts the runner before this table",
        "is written.",
        "",
    ]
    path.write_text("\n".join(lines) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--banks", type=int, default=32)
    ap.add_argument("--levels", type=int, default=1024)
    ap.add_argument("--group-ops", type=int, default=0,
                    help="0 = one group per bank; >0 = op cap per group")
    ap.add_argument("--cycles", type=int, default=100000)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--threads", nargs="+", type=int, default=[1, 2, 4, 8])
    ap.add_argument("--out-dir", default="out/mt/synth")
    ap.add_argument("--results-dir", default="bench/results/mt/synth")
    ap.add_argument("--compiler", default="clang++")
    ap.add_argument("--skip-build", action="store_true")
    ap.add_argument("--skip-bench", action="store_true")
    args = ap.parse_args(argv)

    memory_gb = check_memory()
    cxx = shutil.which(args.compiler)
    if cxx is None:
        raise SystemExit("compiler not found: %s" % args.compiler)
    out_dir = ROOT / args.out_dir
    results_dir = ROOT / args.results_dir
    results_dir.mkdir(parents=True, exist_ok=True)

    eir, groups, ops_per_cycle = gen_synth.build_eir(
        args.banks, args.levels, group_ops=args.group_ops)
    from gen.eir import schema
    errors = schema.validate(eir)
    if errors:
        raise SystemExit("EIR schema errors: %s" % errors[:5])
    gen_synth.main(["--banks", str(args.banks), "--levels", str(args.levels),
                    "--group-ops", str(args.group_ops),
                    "--threads"] + [str(t) for t in args.threads]
                   + ["--out-dir", str(out_dir)])
    eir_path = out_dir / "synth.eir.json"
    groups_path = out_dir / "synth.groups.json"

    if args.skip_build:
        models = {}
        for threads in args.threads:
            model_dir = out_dir / ("model_t%d" % threads)
            models[threads] = {
                "model_dir": str(model_dir),
                "binary": str(out_dir / ("synth_t%d" % threads)),
                "codegen_wall_s": None, "compile_wall_s": None,
                "model_cpp_bytes": (model_dir / "model.cpp").stat().st_size,
                "model_h_bytes": (model_dir / "model.h").stat().st_size,
                "text_bytes": text_bytes(out_dir / ("synth_t%d" % threads)),
                "binary_bytes": (out_dir /
                                 ("synth_t%d" % threads)).stat().st_size,
                "stats": json.loads((model_dir / "stats.json").read_text()),
            }
    else:
        models = build(out_dir, args.threads, eir_path, groups_path, cxx)

    config = {
        "banks": args.banks,
        "levels": args.levels,
        "group_ops": args.group_ops,
        "ops_per_cycle": ops_per_cycle,
        "cycles": args.cycles,
        "rounds": args.rounds,
        "threads": args.threads,
        "compiler": args.compiler,
        "compiler_path": cxx,
        "cores": {str(t): CORES[t] for t in args.threads},
        "codegen_flags": list(CODEGEN_FLAGS),
        "memory_avail_gb": memory_gb,
    }

    if args.skip_bench:
        models_meta = {str(t): {k: v for k, v in m.items() if k != "stats"}
                       for t, m in models.items()}
        payload = {"config": config, "models": models_meta}
        (results_dir / "synth_build.json").write_text(
            json.dumps(payload, indent=1, sort_keys=True) + "\n")
        print(json.dumps(payload["config"], sort_keys=True))
        return 0

    verification = verify(models, args.cycles)
    checksums = {v["checksum"] for v in verification.values()}
    streams = {v["stream"] for v in verification.values()}
    finals = {v["final"] for v in verification.values()}
    if (len(checksums) != 1 or len(streams) != 1 or len(finals) != 1
            or None in checksums or None in streams):
        raise SystemExit("checksum mismatch across T: checksum=%s stream=%s "
                         "final=%s" % (sorted(checksums), sorted(streams),
                                       sorted(finals)))
    runs = bench(models, args.cycles, args.rounds)
    timed_checksums = {r["checksum"] for rs in runs.values() for r in rs}
    timed_finals = {r["final"] for rs in runs.values() for r in rs}
    if timed_checksums != checksums or timed_finals != finals:
        raise SystemExit("timed checksum %s/%s != verified %s/%s"
                         % (sorted(timed_checksums), sorted(timed_finals),
                            sorted(checksums), sorted(finals)))
    summary = summarize(models, runs)
    for threads in summary:
        summary[threads]["stream"] = verification[threads]["stream"]
    payload = {
        "config": config,
        "summary": {str(t): v for t, v in summary.items()},
        "runs": {str(t): rs for t, rs in runs.items()},
        "verification": {str(t): v for t, v in verification.items()},
        "checksums": sorted(checksums),
        "streams": sorted(streams),
        "finals": sorted(finals),
    }
    (results_dir / "synth.json").write_text(
        json.dumps(payload, indent=1, sort_keys=True) + "\n")
    write_markdown(results_dir / "synth.md", config, summary, memory_gb)

    print("T=%s" % sorted(summary))
    for threads in sorted(summary):
        row = summary[threads]
        print("T=%d wall=%.4fs speedup=%.2fx text=%s checksum=%s"
              % (threads, row["wall_s"], row["speedup"],
                 row["text_bytes"], row["checksum"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
