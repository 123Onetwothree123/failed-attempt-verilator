#!/usr/bin/env python3
"""P14 combined gate: three casefold configs against the three references."""

import argparse
import fcntl
import hashlib
import json
import statistics
import time
from pathlib import Path

import run_one

GOLDEN = "0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e"
CYCLES = 1510403
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")
LOCK = "/home/abc/gsim-probe/bench.lock"
MEMGUARD = "/home/abc/gsim-probe/memguard.sh"
VERILATOR_GCC = (
    "/home/abc/ysyx-workbench/npc/build/"
    "2390146dbcae3f23617931c5a8489f5555c2a382b1572a5efdd1aad59ff86969/"
    "0fc5d1b93d3c840088647a593c4db0ccac37e79a8723a681f97bb5a8d674e991/"
    "ysyx_26030103_npc")
VERILATOR_CLANG = "/home/abc/gsim-sv-proto-p14/out/vfair-clang/ysyx_npc_clang"
GSIM = (
    "/home/abc/npc-gsim-bench/npc/build/"
    "0650165e4f68385655df3c6d7219a0decd1d10619f74aabcf9276c63cab9b51b/"
    "623860e501fffcb05485c6bc8ffe465aafcef5b0e85eea5dd67c04dd426a0b85/gsim")
PLAIN = "/home/abc/gsim-sv-proto-p14/out/release-casefold/npc"
BOLT = "/home/abc/gsim-sv-proto-p14/out/bolt-casefold/npc"
PGO = "/home/abc/gsim-sv-proto-p14/out/pgo-casefold/npc"

BINARIES = {
    "v-gcc": VERILATOR_GCC,
    "v-clang": VERILATOR_CLANG,
    "gsim": GSIM,
    "plain": PLAIN,
    "bolt": BOLT,
    "pgo": PGO,
}
PROTOTYPES = frozenset(("plain", "bolt", "pgo"))


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_once(name, outdir, image):
    binary = BINARIES[name]
    uart_path = outdir / ("%s.uart" % name)
    if uart_path.exists():
        uart_path.unlink()
    cmd = [MEMGUARD, "6", "--", binary, "{image}"]
    if name in PROTOTYPES:
        cmd += ["--uart-out", str(uart_path)]
    result = run_one.run_sim(
        name, image, cmd, runs=1, cpus="23", timeout=900,
        out_dir=outdir / name, sim_exe=Path(binary))
    run = result["runs"][0]
    if name in PROTOTYPES:
        data = uart_path.read_bytes() if uart_path.exists() else b""
        run["uart_sha256"] = hashlib.sha256(data).hexdigest()
        run["uart_bytes"] = len(data)
    run["name"] = name
    run["sim_text"] = result["sim_exe"]["text_bytes"]
    run["binary_sha256"] = result["sim_exe"].get("sha256")
    return run


def ok(run, golden, cycles, name, check_ref_uart):
    if name not in PROTOTYPES and not check_ref_uart:
        return (run["trap"] == "good" and run["halt_code"] == 0 and
                run["cycles"] == cycles and run["exit_code"] == 0 and
                run["ratio"] < 1.15)
    return (run["trap"] == "good" and run["halt_code"] == 0 and
            run["cycles"] == cycles and run["exit_code"] == 0 and
            run["uart_sha256"] == golden and run["ratio"] < 1.15)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--attempts", type=int, default=4)
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--golden", default=GOLDEN)
    ap.add_argument("--cycles", type=int, default=CYCLES)
    ap.add_argument("--no-ref-uart", action="store_true")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    image = Path(args.image)
    names = list(BINARIES)
    rows = {name: [] for name in names}
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            for name in names:
                out = args.out / ("warm-" + name)
                out.mkdir(parents=True, exist_ok=True)
                run_once(name, out, image)
            for r in range(args.rounds):
                order = names[r % len(names):] + names[:r % len(names)]
                for name in order:
                    out = args.out / ("r%d-%s" % (r, name))
                    out.mkdir(parents=True, exist_ok=True)
                    run = None
                    for _ in range(args.attempts):
                        run = run_once(name, out, image)
                        run["ratio"] = run["wall_s"] / run["user_s"]
                        if ok(run, args.golden, args.cycles, name, not args.no_ref_uart):
                            break
                    rows[name].append(run)
                    print("r%d %-8s wall %.4f user %.4f ratio %.3f %s"
                          % (r, name, run["wall_s"], run["user_s"],
                             run["ratio"],
                             "ok" if ok(run, args.golden, args.cycles, name, not args.no_ref_uart)
                             else "BAD"),
                          flush=True)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    med = {}
    for name in names:
        walls = [x["wall_s"] for x in rows[name]
                 if ok(x, args.golden, args.cycles, name, not args.no_ref_uart)]
        med[name] = statistics.median(walls) if walls else None
    ratios = {}
    for name in names:
        ratios[name] = {}
        for ref in ("v-gcc", "v-clang", "gsim"):
            if med[name] and med[ref]:
                ratios[name][ref] = med[ref] / med[name]
    payload = {
        "image": str(image),
        "rounds": args.rounds,
        "binaries": BINARIES,
        "median": med,
        "ratios": ratios,
        "rows": {k: v for k, v in rows.items()},
        "golden": args.golden,
        "cycles": args.cycles,
    }
    (args.out / "gate.json").write_text(json.dumps(payload, indent=1) + "\n")
    print(json.dumps({"median": med, "ratios": ratios}, indent=1))


if __name__ == "__main__":
    main()
