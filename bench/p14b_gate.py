#!/usr/bin/env python3
"""P14b final gate: GSIM against the g128 plain/BOLT/PGO binaries.

Interleaved rounds under one bench.lock.  Prototype binaries write UART to a
file and must match the golden; GSIM is checked for halt PC/code and cycles.
"""

import argparse
import fcntl
import hashlib
import json
import statistics
from pathlib import Path

import run_one

GSIM = (
    "/home/abc/npc-gsim-bench/npc/build/"
    "0650165e4f68385655df3c6d7219a0decd1d10619f74aabcf9276c63cab9b51b/"
    "623860e501fffcb05485c6bc8ffe465aafcef5b0e85eea5dd67c04dd426a0b85/gsim")
PLAIN = ("/home/abc/gsim-sv-proto-p14b/out/p14b/sweep/models/"
         "g128-c4-maskor/npc")
BOLT = "/home/abc/gsim-sv-proto-p14b/out/p14b/gate/bolt-g128/npc"
PGO = "/home/abc/gsim-sv-proto-p14b/out/p14b/pgo/g128-c4/npc"

BINARIES = {"gsim": GSIM, "plain": PLAIN, "bolt": BOLT, "pgo": PGO}
PROTOTYPES = frozenset(("plain", "bolt", "pgo"))
LOCK = "/home/abc/gsim-probe/bench.lock"
MEMGUARD = "/home/abc/gsim-probe/memguard.sh"


def run_once(name, binary, outdir, image, cpu):
    uart_path = outdir / ("%s.uart" % name)
    if uart_path.exists():
        uart_path.unlink()
    cmd = [MEMGUARD, "6", "--", binary, "{image}"]
    if name in PROTOTYPES:
        cmd += ["--uart-out", str(uart_path)]
    result = run_one.run_sim(
        name, image, cmd, runs=1, cpus=str(cpu), timeout=900,
        out_dir=outdir / name, sim_exe=Path(binary))
    run = result["runs"][0]
    if name in PROTOTYPES:
        data = uart_path.read_bytes() if uart_path.exists() else b""
        run["uart_sha256"] = hashlib.sha256(data).hexdigest()
        run["uart_bytes"] = len(data)
    run["name"] = name
    run["sim_text"] = result["sim_exe"]["text_bytes"]
    run["binary_sha256"] = result["sim_exe"].get("sha256")
    run["ratio"] = run["wall_s"] / run["user_s"] if run["user_s"] else 99.0
    return run


def ok(run, golden, cycles, name):
    base = (run["trap"] == "good" and run["halt_code"] == 0 and
            run["cycles"] == cycles and run["exit_code"] == 0 and
            run["ratio"] < 1.15)
    if name in PROTOTYPES:
        return base and run["uart_sha256"] == golden
    return base


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", default="gsim,plain,bolt,pgo")
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--attempts", type=int, default=4)
    ap.add_argument("--cpu", default="23")
    ap.add_argument("--image", required=True)
    ap.add_argument("--golden", required=True)
    ap.add_argument("--cycles", type=int, required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--plain", default=PLAIN)
    ap.add_argument("--bolt", default=BOLT)
    ap.add_argument("--pgo", default=PGO)
    args = ap.parse_args()
    BINARIES.update(plain=args.plain, bolt=args.bolt, pgo=args.pgo)
    names = [n for n in args.names.split(",") if n]
    args.out.mkdir(parents=True, exist_ok=True)
    image = Path(args.image)
    rows = {name: [] for name in names}
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            for name in names:
                out = args.out / ("warm-" + name)
                out.mkdir(parents=True, exist_ok=True)
                run_once(name, BINARIES[name], out, image, args.cpu)
            for r in range(args.rounds):
                order = names[r % len(names):] + names[:r % len(names)]
                for name in order:
                    out = args.out / ("r%d-%s" % (r, name))
                    out.mkdir(parents=True, exist_ok=True)
                    run = None
                    for _ in range(args.attempts):
                        run = run_once(name, BINARIES[name], out, image,
                                       args.cpu)
                        if ok(run, args.golden, args.cycles, name):
                            break
                    rows[name].append(run)
                    print("r%d %-6s wall %.4f user %.4f ratio %.3f "
                          "cycles %s pc %s uart %s %s"
                          % (r, name, run["wall_s"], run["user_s"],
                             run["ratio"], run["cycles"],
                             run["halt_pc_hex"],
                             (run.get("uart_sha256") or "")[:12],
                             "ok" if ok(run, args.golden, args.cycles, name)
                             else "BAD"), flush=True)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)

    summary = {}
    for name in names:
        good = [x for x in rows[name]
                if ok(x, args.golden, args.cycles, name)]
        walls = [x["wall_s"] for x in good]
        summary[name] = {
            "median": statistics.median(walls) if walls else None,
            "min": min(walls) if walls else None,
            "max": max(walls) if walls else None,
            "runs": len(good),
            "all_ok": len(good) == args.rounds,
            "uart_matches": all(
                x.get("uart_sha256") == args.golden for x in good),
            "binary_sha256": hashlib.sha256(
                Path(BINARIES[name]).read_bytes()).hexdigest(),
            "text": good[0]["sim_text"] if good else None,
        }
        walls_all = [x["wall_s"] for x in rows[name]]
        summary[name]["wall_all"] = walls_all
        summary[name]["cycles_all"] = [x["cycles"] for x in rows[name]]
        summary[name]["halt_pc_all"] = [x["halt_pc_hex"] for x in rows[name]]
        summary[name]["uart_all"] = [x.get("uart_sha256") for x in rows[name]]
    gsim = summary.get("gsim", {}).get("median")
    for name in names:
        if name != "gsim" and gsim and summary[name]["median"]:
            summary[name]["vs_gsim"] = gsim / summary[name]["median"]
    payload = {
        "image": str(image),
        "golden": args.golden,
        "cycles": args.cycles,
        "rounds": args.rounds,
        "binaries": BINARIES,
        "summary": summary,
        "rows": rows,
    }
    (args.out / "gate.json").write_text(json.dumps(payload, indent=1) + "\n")
    print(json.dumps({k: {kk: vv for kk, vv in v.items()
                          if kk not in ("wall_all", "cycles_all",
                                        "halt_pc_all", "uart_all")}
                      for k, v in summary.items()}, indent=1))


if __name__ == "__main__":
    main()
