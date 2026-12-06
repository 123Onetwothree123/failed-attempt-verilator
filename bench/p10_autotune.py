#!/usr/bin/env python3
"""P10 compile-time autotuner: feature extraction, screen, selection, cache.

Subcommands:
  calibrate-caps  measure the group-cap curve with the frozen P7 defaults
  run             autotune one design within a wall-clock budget
  features        dump features for one model
"""

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
BENCH_LOCK = "/home/abc/gsim-probe/bench.lock"
BUILD_LOCK = "/home/abc/gsim-probe/build.lock"
AUTOTUNE_LOCK = "/home/abc/gsim-probe/autotune.lock"
CPU = "17"
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")
VARIANT_IMAGE = str(ROOT / "bench/data/microbench_variant_test4x.bin")
MAIN = str(ROOT / "bench/npc_main.cpp")
PREFIX_CYCLES = 200000
PREFIX_SHA = ("1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780"
              "a0d6f274")
PREFIX_SHA_VARIANT = ("1fca1af50e31a873d8b519292d7ad13fdf800f186df549b42d3"
                      "604f73a03a26d")
GOLDEN_SHA = ("0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506"
              "207b76e5e")
VARIANT_GOLDEN_SHA = ("9a43e64a78ab23ee6c36f93ca4fda679839021f64434787149e"
                      "801ecf4f47643")
VARIANT_CYCLES = 1685195
FULL_CYCLES = 1510403

DEFAULT = dict(max_expr=64, budget=6, fanout=8, cap=192, chunk=4,
               activation="maskor", commit="changed", lazy=True)
CAPS = [128, 160, 192, 224, 256]


def sha_text(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def param_key(params):
    return sha_text(json.dumps(params, sort_keys=True))


LOCK_TIMEOUT = 600.0
HELD = set()


class LockTimeout(Exception):
    pass


def _lock_alarm(signum, frame):
    raise LockTimeout()


class Locks:
    """One flock per lock file, never nested.

    flock is per open file description, so a second open+flock of the same
    file from this process deadlocks against itself.  The HELD set turns
    that mistake into an assertion instead of a hung benchmark that holds
    bench.lock for everyone else.
    """

    def __init__(self, path, timeout=LOCK_TIMEOUT):
        self.path = path
        self.timeout = timeout
        self.fh = None
        self.waited = 0.0

    def __enter__(self):
        global LOCK_WAIT
        if self.path in HELD:
            raise RuntimeError("nested lock on %s" % self.path)
        t = time.monotonic()
        self.fh = open(self.path, "w")
        # Blocking flock queues fairly, like `flock -w`; the timer bounds the
        # wait so a stuck holder cannot freeze every benchmark on the host.
        old = signal.signal(signal.SIGALRM, _lock_alarm)
        signal.setitimer(signal.ITIMER_REAL, self.timeout)
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        except LockTimeout:
            self.fh.close()
            raise TimeoutError("lock wait exceeded %.0fs: %s"
                               % (self.timeout, self.path))
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
        HELD.add(self.path)
        self.waited = time.monotonic() - t
        LOCK_WAIT += self.waited
        return self

    def __exit__(self, *exc):
        HELD.discard(self.path)
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


LOCK_WAIT = 0.0


def run_cmd(cmd, cwd=None, capture=True, check=True, timeout=None):
    proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True,
                          timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError("command failed (%d): %s\n%s\n%s"
                           % (proc.returncode, " ".join(map(str, cmd)),
                              proc.stdout[-2000:], proc.stderr[-2000:]))
    return proc


class Workspace:
    def __init__(self, root, cache_root=None):
        self.root = Path(root)
        self.cache = Path(cache_root or (self.root / "out/p10/cache"))
        self.cache.mkdir(parents=True, exist_ok=True)

    def path(self, *parts):
        p = self.cache.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def eir_for(self, ir, params):
        key = sha_text("%s:%d:%d:%d" % (
            sha_file(ir), params["max_expr"], params["budget"],
            params["fanout"]))
        out = self.path("eir", key, "eir.json")
        if out.exists():
            return out, True
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [PY, "-m", "gen.eir.build", "--ir", str(ir), "--out",
               str(out), "--policy", "cost", "--quiet",
               "--max-expr-ops", str(params["max_expr"])]
        if params["budget"] != DEFAULT["budget"]:
            cmd += ["--cost-budget", str(params["budget"])]
        if params["fanout"] != DEFAULT["fanout"]:
            cmd += ["--cost-max-fanout", str(params["fanout"])]
        with Locks(BUILD_LOCK):
            run_cmd(cmd, cwd=self.root)
        return out, False

    def groups_for(self, eir, params):
        key = sha_text("%s:%d" % (sha_file(eir), params["cap"]))
        out = self.path("groups", key, "groups.json")
        if out.exists():
            return out, True
        out.parent.mkdir(parents=True, exist_ok=True)
        with Locks(BUILD_LOCK):
            run_cmd([PY, "-m", "gen.eir.group", "--eir", str(eir),
                     "--out", str(out), "--cap", "35", "--cap-ops",
                     str(params["cap"])], cwd=self.root)
        return out, False

    def model_for(self, eir, groups, params, profile=False):
        key = sha_text("%s:%s:%s:%s" % (
            sha_file(eir), sha_file(groups), param_key(params),
            "profile" if profile else "plain"))
        out = self.path("model", key, "model")
        stats = out / "stats.json"
        if stats.exists():
            return out, True
        out.mkdir(parents=True, exist_ok=True)
        cmd = [PY, "-m", "gen.eir.codegen", "--eir", str(eir), "--groups",
               str(groups), "--cap", str(params["cap"]), "--out", str(out),
               "--dirty-regs", "--activation", params["activation"],
               "--settle-chunk", str(params["chunk"])]
        cmd.append("--lazy-pre" if params["lazy"]
                   else "--no-lazy-pre")
        cmd.append("--commit-changed" if params["commit"] == "changed"
                   else "--no-commit-changed")
        if profile:
            cmd.append("--pass-profile")
        with Locks(BUILD_LOCK):
            run_cmd(cmd, cwd=self.root)
        return out, False

    def binary_for(self, model, params, profile=False, cxx_flags=None):
        flags = cxx_flags or ["-O3", "-std=c++17"]
        tag = "profile" if profile else "plain"
        out = model / ("npc_%s_%s"
                       % (tag, sha_text(" ".join(flags))))
        if out.exists():
            return out, True
        with Locks(BUILD_LOCK):
            run_cmd(["clang++"] + flags + ["-I", str(model),
                     str(model / "model.cpp"), MAIN, "-o", str(out)],
                    cwd=self.root)
        return out, False


def run_prefix(binary, image=IMAGE, cpu=CPU, outdir=None, tag="p",
               timeout=180, golden=PREFIX_SHA):
    outdir = Path(outdir or "/tmp/opencode/p10run")
    outdir.mkdir(parents=True, exist_ok=True)
    uart = outdir / ("%s.uart" % tag)
    if uart.exists():
        uart.unlink()
    cmd = ["taskset", "-c", str(cpu), str(binary), image,
           str(PREFIX_CYCLES), "--uart-out", str(uart)]
    import resource
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.monotonic()
    proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=timeout)
    wall = time.monotonic() - t0
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    user = ((after.ru_utime - before.ru_utime) +
            (after.ru_stime - before.ru_stime))
    data = uart.read_bytes() if uart.exists() else b""
    sha = hashlib.sha256(data).hexdigest()
    return {"tag": tag, "wall": wall, "user": user,
            "ratio": wall / user if user else 99.0,
            "ok": sha == golden, "sha": sha,
            "stderr": proc.stderr}


def run_full(binary, image=IMAGE, cycles=FULL_CYCLES, golden=GOLDEN_SHA,
             cpu=CPU, outdir=None, tag="f", timeout=900):
    outdir = Path(outdir or "/tmp/opencode/p10run")
    outdir.mkdir(parents=True, exist_ok=True)
    uart = outdir / ("%s.uart" % tag)
    if uart.exists():
        uart.unlink()
    cmd = ["taskset", "-c", str(cpu), str(binary), image]
    if cycles:
        cmd.append(str(cycles))
    cmd += ["--uart-out", str(uart)]
    import resource
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.monotonic()
    proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=timeout)
    wall = time.monotonic() - t0
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    user = ((after.ru_utime - before.ru_utime) +
            (after.ru_stime - before.ru_stime))
    data = uart.read_bytes() if uart.exists() else b""
    sha = hashlib.sha256(data).hexdigest()
    ok = sha == golden
    return {"tag": tag, "wall": wall, "user": user,
            "ratio": wall / user if user else 99.0, "ok": ok, "sha": sha,
            "stdout": proc.stdout}


def measure_prefix_interleaved(binaries, rounds=3, cpu=CPU, image=IMAGE,
                               outdir=None, max_attempts=9,
                               golden=PREFIX_SHA):
    """Interleaved prefix timing of several binaries under bench.lock."""
    outdir = Path(outdir or "/tmp/opencode/p10run")
    outdir.mkdir(parents=True, exist_ok=True)
    rows = {name: [] for name in binaries}
    attempts = 0
    with Locks(BENCH_LOCK):
        while (any(len(v) < rounds for v in rows.values())
               and attempts < max_attempts):
            attempts += 1
            clean = True
            cur = {}
            order = list(binaries.items())
            shift = attempts % len(order)
            order = order[shift:] + order[:shift]
            for name, binary in order:
                r = len(rows[name])
                safe = str(name).replace("/", "_").replace(" ", "_")
                rec = run_prefix(binary, image=image, cpu=cpu, outdir=outdir,
                                 tag="r%d-%s-a%d" % (r, safe, attempts),
                                 golden=golden)
                cur[name] = rec
                if not rec["ok"] or rec["ratio"] >= 1.15:
                    clean = False
            if clean:
                for name, rec in cur.items():
                    rows[name].append(rec)
    summary = {}
    for name, recs in rows.items():
        walls = [x["wall"] for x in recs]
        summary[name] = {
            "rounds": recs,
            "median": statistics.median(walls) if walls else None,
            "min": min(walls) if walls else None,
            "max": max(walls) if walls else None,
            "ok": bool(walls) and all(x["ok"] for x in recs),
            "ratio_max": max((x["ratio"] for x in recs), default=99.0),
        }
    return summary, attempts


def feature_record(ws, eir, groups, params, profile_path=None):
    sys.path.insert(0, str(ROOT / "bench"))
    import p10_features as pf
    model = ws.path("model", sha_text("%s:%s:%s:%s" % (
        sha_file(eir), sha_file(groups), param_key(params), "plain")),
        "model")
    st = pf.structural(eir, groups, str(model))
    rec = {"params": dict(params), "structure": st}
    if profile_path:
        rec["dynamic"] = pf.dynamic(profile_path, params["chunk"])
    return rec


def build_point(ws, ir, params, image=IMAGE, want_profile=False,
                compile_only=False, cxx_flags=None):
    """Build one candidate; returns paths and cache flags."""
    t0 = time.monotonic()
    eir, eir_hit = ws.eir_for(ir, params)
    groups, groups_hit = ws.groups_for(eir, params)
    model, model_hit = ws.model_for(eir, groups, params, profile=False)
    binary, bin_hit = ws.binary_for(model, params, profile=False,
                                    cxx_flags=cxx_flags)
    rec = {"params": dict(params), "eir": str(eir),
           "groups": str(groups), "model": str(model),
           "binary": str(binary), "cache": {
               "eir": eir_hit, "groups": groups_hit,
               "model": model_hit, "binary": bin_hit},
           "build_s": round(time.monotonic() - t0, 2)}
    if want_profile:
        pmodel, pm_hit = ws.model_for(eir, groups, params, profile=True)
        pbinary, pb_hit = ws.binary_for(pmodel, params, profile=True,
                                        cxx_flags=cxx_flags)
        rec["profile_model"] = str(pmodel)
        rec["profile_binary"] = str(pbinary)
        rec["cache"].update({"profile_model": pm_hit,
                             "profile_binary": pb_hit})
    return rec


def _calibrate(args, points_spec, out_name):
    ws = Workspace(ROOT, os.environ.get("P10_CACHE"))
    ir = Path(args.ir)
    points = []
    built = []
    for name, over in points_spec:
        params = dict(DEFAULT, **over)
        print("build %s" % name, flush=True)
        rec = build_point(ws, ir, params, want_profile=True)
        rec["name"] = name
        built.append(rec)
        print("  build %.1fs cache=%s" % (rec["build_s"], rec["cache"]),
              flush=True)
    binaries = {r["name"]: r["binary"] for r in built}
    summary, attempts = measure_prefix_interleaved(
        binaries, rounds=args.rounds,
        outdir=Path("/tmp/opencode/p10cal"), max_attempts=12)
    print("prefix attempts", attempts, flush=True)
    for rec in built:
        name = rec["name"]
        s = summary[name]
        # Profile runs are not timed; keep them off bench.lock.
        prof = run_prefix(rec["profile_binary"],
                          outdir=Path("/tmp/opencode/p10cal"),
                          tag="prof-%s" % name)
        perr = ws.path("profile", "%s.err" % name)
        perr.write_text(prof["stderr"])
        sys.path.insert(0, str(ROOT / "bench"))
        import p10_features as pf
        st = pf.structural(rec["eir"], rec["groups"], rec["model"])
        dy = pf.dynamic(str(perr), rec["params"]["chunk"],
                        st["active_words"])
        point = {
            "name": name,
            "params": rec["params"],
            "wall": s["median"],
            "wall_min": s["min"],
            "wall_max": s["max"],
            "prefix_ok": s["ok"],
            "ratio_max": s["ratio_max"],
            "profile_ok": prof["ok"],
            "structure": st,
            "dynamic": dy,
        }
        points.append(point)
        print("%s wall=%.4f ok=%s A=%.1f checks=%.1f changes=%.1f calls=%.2f"
              % (name, s["median"], s["ok"], dy["A"], dy["checks"],
                 dy["changes"], dy["calls"]), flush=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(points, indent=1) + "\n")
    print("wrote", out)
    return 0


def calibrate_caps(args):
    caps = [int(x) for x in args.caps.split(",")]
    return _calibrate(args, [("g%d" % c, {"cap": c}) for c in caps],
                      "caps")


def calibrate_levers(args):
    spec = [
        ("default", {}),
        ("lazy_off", {"lazy": False}),
        ("commit_scan", {"commit": "scan"}),
        ("pre_p7", {"lazy": False, "commit": "scan"}),
        ("chunk2", {"chunk": 2}),
        ("chunk8", {"chunk": 8}),
        ("chunk16", {"chunk": 16}),
        ("branch", {"activation": "branch"}),
    ]
    return _calibrate(args, spec, "levers")


def build_structure(ws, ir, params):
    """Generate EIR/groups/model (no compile); return structural features."""
    eir, eir_hit = ws.eir_for(ir, params)
    groups, groups_hit = ws.groups_for(eir, params)
    model, model_hit = ws.model_for(eir, groups, params, profile=False)
    sys.path.insert(0, str(ROOT / "bench"))
    import p10_features as pf
    st = pf.structural(eir, groups, str(model))
    return {"params": dict(params), "eir": str(eir), "groups": str(groups),
            "model": str(model), "structure": st,
            "cache": {"eir": eir_hit, "groups": groups_hit,
                      "model": model_hit}}


def synth_dynamic(static_model, structure, template, params, anchor=None):
    """Predict dynamic counters for a candidate from structure + template."""
    sys.path.insert(0, str(ROOT / "bench"))
    import p10_model as pm
    dy = pm.predict_dynamic(static_model, structure, template)
    if anchor:
        dy["A"] *= anchor.get("A", 1.0)
        dy["checks"] *= anchor.get("checks", 1.0)
    w = structure["active_words"]
    settles = 1.019 if params["lazy"] else 2.0
    if not params["lazy"]:
        # The pre settle scans every word when not lazy.
        dy["checks"] += w
    dy.update({
        "pre_checks": (template.get("pre_checks", 0.0) if params["lazy"]
                       else float(w) + template.get("pre_checks", 0.0)),
        "post_checks": template.get("post_checks", 0.0),
        "changes": template.get("changes", 0.0),
        "evals": template.get("evals", 0.0),
        "commits": (template.get("changes", 0.0)
                    if params["commit"] == "changed"
                    else template.get("evals", 0.0)),
        "calls": settles,
        "chunk_calls": settles * max(1, math.ceil(w / params["chunk"])),
        "branches_est": template.get("branches_est", 0.0),
        "steps": template.get("steps", PREFIX_CYCLES),
    })
    return dy


def score_point(model, dy, params):
    t = dy["A"] * model["coef"]["A"]
    t += dy["checks"] * model["coef"]["checks"]
    t += dy["commits"] * model["coef"]["commits"]
    t += dy["chunk_calls"] * model["coef"]["calls"]
    t += model["coef"]["const"]
    if params["activation"] == "branch":
        t *= 1.14  # Stage 4b isolated maskor vs branch penalty
    return t


def candidate_label(p):
    return "%d/%d/%d-g%d-c%d-%s-%s-%s" % (
        p["max_expr"], p["budget"], p["fanout"], p["cap"], p["chunk"],
        "br" if p["activation"] == "branch" else "mask",
        "changed" if p["commit"] == "changed" else "scan",
        "lazy" if p["lazy"] else "nolazy")


def observed_dynamic(profile_path, structure, params):
    sys.path.insert(0, str(ROOT / "bench"))
    import p10_features as pf
    return pf.dynamic(profile_path, params["chunk"],
                      structure["active_words"])


def ab_full(baseline, candidate, image, cycles, golden, rounds=3,
            outdir=None, cpu=CPU, max_attempts=12):
    outdir = Path(outdir or "/tmp/opencode/p10ab")
    outdir.mkdir(parents=True, exist_ok=True)
    clean = []
    attempts = 0
    with Locks(BENCH_LOCK):
        while len(clean) < rounds and attempts < max_attempts:
            attempts += 1
            r = len(clean)
            if attempts % 2 == 0:
                c = run_full(candidate, image, cycles, golden, cpu, outdir,
                             "r%d-cand-a%d" % (r, attempts))
                b = run_full(baseline, image, cycles, golden, cpu, outdir,
                             "r%d-base-a%d" % (r, attempts))
            else:
                b = run_full(baseline, image, cycles, golden, cpu, outdir,
                             "r%d-base-a%d" % (r, attempts))
                c = run_full(candidate, image, cycles, golden, cpu, outdir,
                             "r%d-cand-a%d" % (r, attempts))
            ok = (b["ok"] and c["ok"] and b["ratio"] < 1.15
                  and c["ratio"] < 1.15)
            if ok:
                clean.append({"baseline": b, "candidate": c})
            else:
                print("  drop full round %d: base ok=%s ratio=%.3f "
                      "cand ok=%s ratio=%.3f"
                      % (attempts, b["ok"], b["ratio"], c["ok"], c["ratio"]),
                      flush=True)
    if not clean:
        return {"ok": False, "rounds": [], "attempts": attempts}
    bw = [x["baseline"]["wall"] for x in clean]
    cw = [x["candidate"]["wall"] for x in clean]
    return {
        "ok": True,
        "rounds": clean,
        "attempts": attempts,
        "baseline_median": statistics.median(bw),
        "candidate_median": statistics.median(cw),
        "speedup_median": statistics.median(
            [x["baseline"]["wall"] / x["candidate"]["wall"]
             for x in clean]),
        "all_ok": all(x["baseline"]["ok"] and x["candidate"]["ok"]
                      for x in clean),
        "wall_user_max": max([x["baseline"]["ratio"] for x in clean] +
                             [x["candidate"]["ratio"] for x in clean]),
    }


def load_model(path):
    with open(path) as f:
        return json.load(f)


def autotune(args):
    t0 = time.monotonic()
    def work_elapsed():
        # Lock waits caused by other experiments are not autotune work.
        return time.monotonic() - t0 - LOCK_WAIT
    ws = Workspace(ROOT, os.environ.get("P10_CACHE"))
    ir = Path(args.ir)
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    image = args.image
    cycles = args.cycles
    golden = args.golden
    prefix_golden = PREFIX_SHA
    if args.image_kind == "variant":
        image = VARIANT_IMAGE
        cycles = VARIANT_CYCLES
        golden = VARIANT_GOLDEN_SHA
        prefix_golden = PREFIX_SHA_VARIANT
    print("autotune image=%s kind=%s budget=%ds"
          % (image, args.image_kind, args.budget), flush=True)

    model_path = Path(args.model) if args.model else (
        ROOT / "bench/results/p10/model.json")
    calib = load_model(model_path)
    static = calib.get("full_static", calib["static"])
    lin = calib["full_model"] or calib["model"]
    model_key = sha_text(json.dumps(
        {"coef": lin["coef"], "static": static}, sort_keys=True))
    cached_report = outdir / "autotune.json"
    if not args.force and cached_report.exists():
        try:
            old = json.loads(cached_report.read_text())
        except (OSError, ValueError):
            old = {}
        if (old.get("ir_sha256") == sha_file(ir)
                and old.get("model_key") == model_key
                and old.get("budget_s") == args.budget
                and old.get("image_kind") == args.image_kind
                and old.get("image") == image):
            print("autotune cache hit: %s" % cached_report, flush=True)
            print(json.dumps({k: old.get(k) for k in (
                "work_s", "pool_size", "ranking", "selected",
                "reason")}, indent=1), flush=True)
            return 0
    print("model coef ns", {k: round(v * 1e9, 4)
                            for k, v in lin["coef"].items()}, flush=True)

    # Default point and template profile.
    default_params = dict(DEFAULT)
    dpoint = build_point(ws, ir, default_params, want_profile=True,
                         cxx_flags=args.cxx_flags_list)
    perr = ws.path("profile", "default.err")
    # Profile runs are not timed; keep them off bench.lock.
    prof = run_prefix(dpoint["profile_binary"],
                      image=image, cpu=args.cpu,
                      outdir=outdir / "profile", tag="default",
                      golden=prefix_golden)
    perr.write_text(prof["stderr"])
    sys.path.insert(0, str(ROOT / "bench"))
    import p10_features as pf
    dst = pf.structural(dpoint["eir"], dpoint["groups"],
                        dpoint["model"])
    template = pf.dynamic(str(perr), DEFAULT["chunk"],
                          dst["active_words"])
    if not prof["ok"]:
        print("WARNING: default profile run did not match prefix golden",
              flush=True)
    print("default profile A=%.1f checks=%.1f changes=%.1f calls=%.2f"
          % (template["A"], template["checks"], template["changes"],
             template["calls"]), flush=True)

    # Default prefix baseline, 3 isolated rounds.
    with Locks(BENCH_LOCK):
        drecs = [run_prefix(dpoint["binary"], image=image, cpu=args.cpu,
                            outdir=outdir / "prefix", tag="default-r%d" % r,
                            golden=prefix_golden)
                 for r in range(args.rounds)]
    dwalls = [x["wall"] for x in drecs if x["ok"] and x["ratio"] < 1.15]
    if not dwalls:
        print("default prefix failed golden; abort", flush=True)
        return 2
    default_prefix = statistics.median(dwalls)
    print("default prefix %.4f s (%d/%d clean)"
          % (default_prefix, len(dwalls), args.rounds), flush=True)

    # Model-based coordinate reduction.  Build structure only along each
    # axis (7 fusion points at g192, 5 group caps at default fusion), then
    # combine the axis features for the 7*5*6 = 210 full pool.  This keeps
    # the feature cost to 11 codegen runs while the model still ranks the
    # whole feasible pool.
    fusions = [
        (64, 6, 8), (64, 4, 8), (64, 8, 8), (64, 6, 4), (64, 4, 4),
        (128, 6, 8), (32, 6, 8),
    ]
    caps = [int(x) for x in args.caps.split(",")]
    codegens = [
        (4, "maskor", "changed", True),
        (2, "maskor", "changed", True),
        (8, "maskor", "changed", True),
        (4, "maskor", "scan", True),
        (4, "maskor", "changed", False),
        (4, "branch", "changed", True),
    ]
    base_st = build_structure(ws, ir, dict(DEFAULT))["structure"]
    import p10_model as pm
    base_pred = pm.predict_dynamic(static, base_st, template)
    anchor = {
        "A": (template["A"] / base_pred["A"]) if base_pred["A"] else 1.0,
        "checks": (template["checks"] / base_pred["checks"])
        if base_pred["checks"] else 1.0,
    }
    print("static anchor A=%.3f checks=%.3f"
          % (anchor["A"], anchor["checks"]), flush=True)
    fusion_struct = {}
    for (mx, budget, fanout) in fusions:
        p = dict(DEFAULT, max_expr=mx, budget=budget, fanout=fanout)
        fusion_struct[(mx, budget, fanout)] = build_structure(
            ws, ir, p)["structure"]
    cap_struct = {}
    for cap in caps:
        p = dict(DEFAULT, cap=cap)
        cap_struct[cap] = build_structure(ws, ir, p)["structure"]

    def combine(fkey, cap):
        fs = fusion_struct[fkey]
        cs = cap_struct[cap]
        st = dict(base_st)
        st["M"] = fs["M"]
        st["F"] = fs["F"]
        st["wide_ops"] = fs["wide_ops"]
        st["op_hist"] = fs["op_hist"]
        st["width_class_hist"] = fs["width_class_hist"]
        st["groups"] = cs["groups"]
        st["active_words"] = cs["active_words"]
        st["C"] = cs["C"]
        st["n_fields"] = int(round(
            fs["n_fields"] * cs["n_fields"] / max(base_st["n_fields"], 1)))
        st["group_ops"] = cs["group_ops"]
        st["group_in_fields"] = cs["group_in_fields"]
        st["group_out_fields"] = cs["group_out_fields"]
        return st

    pool = []
    for fkey in fusion_struct:
        for cap in caps:
            st = combine(fkey, cap)
            p = dict(DEFAULT, max_expr=fkey[0], budget=fkey[1],
                     fanout=fkey[2], cap=cap)
            for (chunk, act, commit, lazy) in codegens:
                c = dict(p, chunk=chunk, activation=act, commit=commit,
                         lazy=lazy)
                dy = synth_dynamic(static, st, template, c, anchor=anchor)
                pool.append({"params": c, "structure": st,
                             "dynamic": dy,
                             "score": score_point(lin, dy, c)})
    print("pool %d from %d fusion x %d caps x %d codegen "
          "(structure points: 1 default + %d fusion + %d caps, %.1fs)"
          % (len(pool), len(fusion_struct), len(caps), len(codegens),
             len(fusion_struct), len(cap_struct),
             work_elapsed()), flush=True)

    # Diversity-aware top-N selection.
    pool.sort(key=lambda x: x["score"])
    chosen = []
    used = {"fusion": {}, "cap": {}, "codegen": {}}
    for cand in pool:
        p = cand["params"]
        fk = (p["max_expr"], p["budget"], p["fanout"])
        ck = p["cap"]
        gk = (p["chunk"], p["activation"], p["commit"], p["lazy"])
        if used["fusion"].get(fk, 0) >= 3:
            continue
        if used["cap"].get(ck, 0) >= 3:
            continue
        if used["codegen"].get(gk, 0) >= 3:
            continue
        chosen.append(cand)
        used["fusion"][fk] = used["fusion"].get(fk, 0) + 1
        used["cap"][ck] = used["cap"].get(ck, 0) + 1
        used["codegen"][gk] = used["codegen"].get(gk, 0) + 1
        if len(chosen) >= args.max_candidates:
            break

    # Always measure the default-fusion chunk2/chunk8 points: the model has
    # no layout term, and LTO can invert the chunk-size ranking.
    seed_params = [dict(DEFAULT, chunk=2), dict(DEFAULT, chunk=8)]
    seed_keys = {param_key(x) for x in seed_params}
    by_key = {param_key(c["params"]): c for c in pool}
    seeds = [by_key[k] for k in seed_keys if k in by_key]
    chosen = seeds + [c for c in chosen
                      if param_key(c["params"]) not in seed_keys]
    chosen = chosen[:args.max_candidates]

    # Build all chosen candidates first, then time the whole set in one
    # rotating interleaved block.  Per-candidate blocks gave the default a
    # different neighbour each time and let session drift order the results.
    results = []
    binaries = {"default": dpoint["binary"]}
    for idx, cand in enumerate(chosen):
        if work_elapsed() > args.budget:
            print("budget reached before candidate %d" % idx, flush=True)
            break
        p = cand["params"]
        label = candidate_label(p)
        print("candidate %d %s predicted %.4f s"
              % (idx, label, cand["score"] * PREFIX_CYCLES), flush=True)
        rec = build_point(ws, ir, p, want_profile=True,
                          cxx_flags=args.cxx_flags_list)
        # Profile run is not timed; do not hold bench.lock.
        prof = run_prefix(rec["profile_binary"], image=image,
                          cpu=args.cpu, outdir=outdir / "profile",
                          tag="cand%d" % idx, golden=prefix_golden)
        perr = ws.path("profile", "cand%d.err" % idx)
        perr.write_text(prof["stderr"])
        st = cand["structure"]
        dy = observed_dynamic(str(perr), st, p)
        binaries[label] = rec["binary"]
        results.append({
            "label": label, "params": p, "profile_ok": prof["ok"],
            "dynamic": {k: dy[k] for k in (
                "A", "checks", "changes", "evals", "calls",
                "chunk_calls", "exec", "active_group_frac")},
            "predicted_prefix": cand["score"] * PREFIX_CYCLES,
            "structure": {k: st[k] for k in (
                "M", "F", "n_fields", "groups", "active_words", "C",
                "wide_ops", "model_bytes")},
            "binary": rec["binary"],
            "model": rec["model"],
            "cache": rec["cache"],
        })
    if results:
        summary, attempts = measure_prefix_interleaved(
            binaries, rounds=args.rounds, image=image, cpu=args.cpu,
            outdir=outdir / "prefix", golden=prefix_golden,
            max_attempts=args.rounds + 6)
        dmed = summary["default"]["median"]
        kept = []
        for r in results:
            s = summary.get(r["label"], {})
            if not s.get("ok") or s.get("median") is None:
                print("  dropped %s: golden/contention" % r["label"],
                      flush=True)
                continue
            r["prefix_wall"] = s["median"]
            r["prefix_vs_default"] = dmed / s["median"]
            r["prefix_vs_session_default"] = default_prefix / s["median"]
            r["prefix_rounds"] = len(s["rounds"])
            kept.append(r)
            print("  %s prefix %.4f s (%.4fx block default)"
                  % (r["label"], s["median"], dmed / s["median"]),
                  flush=True)
        results = kept

    if not results:
        report = {"fallback": "no-candidate", "default_prefix": default_prefix,
                  "model": lin,
                  "work_s": round(work_elapsed(), 2),
                  "elapsed_s": round(time.monotonic() - t0, 2)}
        (outdir / "autotune.json").write_text(
            json.dumps(report, indent=1) + "\n")
        return 1

    # Model prediction error over the screened set.
    for r in results:
        r["pred_err"] = ((r["predicted_prefix"] - r["prefix_wall"])
                         / r["prefix_wall"])
    best_actual = min(results, key=lambda r: r["prefix_wall"])["label"]
    order = [r["label"] for r in sorted(results,
                                        key=lambda r: r["predicted_prefix"])]
    ranking = {"actual_best": best_actual, "pred_order": order,
               "top1": order[0] == best_actual,
               "top2": best_actual in order[:2]}

    # Full A/B the top measured candidates.  The prefix only ranks; the
    # >=1% gate is applied to the full-image result, so a candidate that
    # looks flat on 200k still gets a decision on the whole image.
    results.sort(key=lambda r: -r["prefix_vs_default"])
    finalists = results[:args.finalists]
    abs_results = []
    selected = None
    for f in finalists:
        if work_elapsed() >= args.budget:
            break
        print("full A/B vs default: %s" % f["label"], flush=True)
        a = ab_full(dpoint["binary"], f["binary"], image, cycles,
                    golden, rounds=args.rounds,
                    outdir=outdir / ("ab-" + candidate_label(
                        f["params"]).replace("/", "_")))
        abs_results.append({"label": f["label"], "ab": a})
        if a.get("ok") and a["speedup_median"] >= 1.01 and a["all_ok"]:
            if selected is None or a["speedup_median"] > \
                    selected[1]["speedup_median"]:
                selected = (f, a)
    ab = selected[1] if selected else (abs_results[0]["ab"]
                                       if abs_results else None)

    report = {
        "image": image,
        "image_kind": args.image_kind,
        "budget_s": args.budget,
        "work_s": round(work_elapsed(), 2),
        "lock_wait_s": round(LOCK_WAIT, 2),
        "elapsed_s": round(time.monotonic() - t0, 2),
        "ir": str(ir),
        "ir_sha256": sha_file(ir),
        "default": {
            "params": default_params,
            "prefix_wall": default_prefix,
            "binary": dpoint["binary"],
            "dynamic": {k: template[k] for k in (
                "A", "checks", "changes", "evals", "calls",
                "chunk_calls", "exec", "active_group_frac")},
        },
        "model_key": model_key,
        "model": {"coef": lin["coef"], "terms": lin["terms"],
                  "static_A_features": static["A_features"],
                  "static_checks_features": static["checks_features"],
                  "static_A_coef": static["A_coef"],
                  "static_checks_coef": static["checks_coef"]},
        "pool_size": len(pool),
        "candidates": results,
        "ranking": ranking,
        "ab": ab,
        "ab_all": abs_results,
        "selected": selected[0]["label"] if selected else "default",
        "selected_binary": selected[0]["binary"] if selected else
        dpoint["binary"],
        "selected_model": selected[0]["model"] if selected else
        dpoint["model"],
        "reason": ("candidate beats default by >=1%% full A/B"
                   if selected else
                   "no candidate cleared +1% full A/B; keep default"),
    }
    (outdir / "autotune.json").write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({k: report[k] for k in (
        "elapsed_s", "pool_size", "ranking", "selected", "reason")},
        indent=1), flush=True)
    return 0


def validate(args):
    """Held-out tail check: full minus 200k prefix, default vs candidate."""
    ws = Workspace(ROOT, os.environ.get("P10_CACHE"))
    ir = Path(args.ir)
    default_params = dict(DEFAULT)
    if args.default_binary:
        dbin = args.default_binary
    else:
        dpoint = build_point(ws, ir, default_params,
                             cxx_flags=args.cxx_flags_list)
        dbin = dpoint["binary"]
    image = args.image
    cycles = args.cycles
    golden = args.golden
    prefix_golden = PREFIX_SHA
    if args.image_kind == "variant":
        image = VARIANT_IMAGE
        cycles = VARIANT_CYCLES
        golden = VARIANT_GOLDEN_SHA
        prefix_golden = PREFIX_SHA_VARIANT
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    recs = {"default_full": [], "cand_full": [],
            "default_prefix": [], "cand_prefix": []}
    attempts = 0
    with Locks(BENCH_LOCK):
        while (min(len(v) for v in recs.values()) < args.rounds
               and attempts < args.rounds + 8):
            attempts += 1
            order = ["default_full", "cand_full",
                     "default_prefix", "cand_prefix"]
            shift = attempts % len(order)
            order = order[shift:] + order[:shift]
            cur = {}
            for name in order:
                if name.endswith("_full"):
                    binp = dbin if name.startswith("default") else \
                        args.candidate_binary
                    rec = run_full(binp, image, cycles, golden, args.cpu,
                                   outdir, "%s-a%d" % (name, attempts))
                else:
                    binp = dbin if name.startswith("default") else \
                        args.candidate_binary
                    rec = run_prefix(binp, image=image, cpu=args.cpu,
                                     outdir=outdir,
                                     tag="%s-a%d" % (name, attempts),
                                     golden=prefix_golden)
                cur[name] = rec
            if all(r["ok"] and r["ratio"] < 1.15 for r in cur.values()):
                for name, rec in cur.items():
                    recs[name].append(rec)
            else:
                print("  drop validation round %d" % attempts, flush=True)
    if not all(recs.values()):
        print("validation did not collect clean rounds", flush=True)
        return 1
    med = {k: statistics.median([x["wall"] for x in v])
           for k, v in recs.items()}
    tail_default = med["default_full"] - med["default_prefix"]
    tail_cand = med["cand_full"] - med["cand_prefix"]
    result = {
        "image_kind": args.image_kind,
        "image": image,
        "rounds": args.rounds,
        "full_median": {"default": med["default_full"],
                        "candidate": med["cand_full"],
                        "speedup": med["default_full"] / med["cand_full"]},
        "prefix_median": {"default": med["default_prefix"],
                          "candidate": med["cand_prefix"],
                          "speedup": med["default_prefix"] /
                          med["cand_prefix"]},
        "heldout_tail_s": {"default": tail_default,
                           "candidate": tail_cand,
                           "speedup": tail_default / tail_cand},
        "all_ok": all(x["ok"] for v in recs.values() for x in v),
        "wall_user_max": max(x["ratio"] for v in recs.values() for x in v),
    }
    (outdir / "validate.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1), flush=True)
    return 0


def confirm(args):
    """Re-run the selected candidate with more rounds; downgrade if <1%."""
    outdir = Path(args.out)
    report = json.loads((outdir / "autotune.json").read_text())
    selected = report.get("selected", "default")
    if selected == "default":
        print("nothing to confirm (default selected)", flush=True)
        return 0
    cand = None
    for c in report.get("candidates", []):
        if c["label"] == selected:
            cand = c
            break
    if cand is None:
        print("selected candidate not in report", flush=True)
        return 1
    image = report["image"]
    kind = report["image_kind"]
    cycles = VARIANT_CYCLES if kind == "variant" else FULL_CYCLES
    golden = VARIANT_GOLDEN_SHA if kind == "variant" else GOLDEN_SHA
    res = ab_full(report["default"]["binary"], cand["binary"], image,
                  cycles, golden, rounds=args.rounds, cpu=args.cpu,
                  outdir=outdir / "confirm", max_attempts=args.rounds + 10)
    report["confirmation"] = {
        "rounds_requested": args.rounds,
        "rounds_clean": len(res.get("rounds", [])),
        "speedup_median": res.get("speedup_median"),
        "all_ok": res.get("all_ok"),
        "wall_user_max": res.get("wall_user_max"),
    }
    if (not res.get("ok") or res.get("speedup_median", 0) < 1.01
            or not res.get("all_ok")):
        report["selected"] = "default"
        report["selected_binary"] = report["default"]["binary"]
        # The default model path is the default binary's parent.
        report["selected_model"] = str(
            Path(report["default"]["binary"]).parent)
        report["reason"] = (
            "confirmation %d rounds gave %.4fx (<1%%); keep default"
            % (args.rounds, res.get("speedup_median") or 0))
    else:
        report["reason"] = ("confirmation %d rounds gave %.4fx (>=1%%)"
                            % (args.rounds, res["speedup_median"]))
    (outdir / "autotune.json").write_text(
        json.dumps(report, indent=1) + "\n")
    print(json.dumps(report["confirmation"], indent=1), flush=True)
    print("selected", report["selected"], "-", report["reason"], flush=True)
    return 0


def single_instance():
    """Take the autotune lock, or report an already-running tuner.

    The lock is held for the whole process, so two tuners cannot interleave
    their timing blocks.  pgrep is a second check for an instance started
    before this lock existed, or under a wrapper with a different argv.
    """
    fh = open(AUTOTUNE_LOCK, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another autotune holds %s" % AUTOTUNE_LOCK, flush=True)
        return None
    skip = set()
    pid = os.getpid()
    while pid > 1:
        skip.add(pid)
        try:
            stat = Path("/proc/%d/stat" % pid).read_text()
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    others = []
    for p in Path("/proc").iterdir():
        if not p.name.isdigit() or int(p.name) in skip:
            continue
        try:
            argv = (p / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        argv = [a.decode(errors="replace") for a in argv if a]
        if not argv or "python" not in os.path.basename(argv[0]):
            continue
        if any("p10_autotune.py" in a for a in argv[1:]):
            others.append(int(p.name))
    if others:
        print("another p10_autotune is running: pid %s"
              % " ".join(map(str, others)), flush=True)
        return None
    return fh


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calibrate-caps")
    c.add_argument("--ir", default=str(ROOT / "out/stage1/npc-n1.ir.json"))
    c.add_argument("--caps", default="64,96,128,160,192,224,256,320")
    c.add_argument("--rounds", type=int, default=3)
    c.add_argument("--out",
                   default=str(ROOT / "bench/results/p10/"
                               "calibration-caps.json"))
    c.set_defaults(func=calibrate_caps)

    l = sub.add_parser("calibrate-levers")
    l.add_argument("--ir", default=str(ROOT / "out/stage1/npc-n1.ir.json"))
    l.add_argument("--rounds", type=int, default=3)
    l.add_argument("--out",
                   default=str(ROOT /
                               "bench/results/p10/calibration-levers.json"))
    l.set_defaults(func=calibrate_levers)

    f = sub.add_parser("features")
    f.add_argument("--eir", required=True)
    f.add_argument("--groups", required=True)
    f.add_argument("--model", default=None)
    f.add_argument("--profile", default=None)
    f.add_argument("--cap", type=int, default=192)
    f.set_defaults(func=lambda a: (_features_cmd(a)))

    r = sub.add_parser("run")
    r.add_argument("--ir", default=str(ROOT / "out/stage1/npc-n1.ir.json"))
    r.add_argument("--image-kind", choices=("primary", "variant"),
                   default="primary")
    r.add_argument("--image", default=IMAGE)
    r.add_argument("--cycles", type=int, default=FULL_CYCLES)
    r.add_argument("--golden", default=GOLDEN_SHA)
    r.add_argument("--budget", type=int, default=600)
    r.add_argument("--rounds", type=int, default=3)
    r.add_argument("--cpu", default=CPU)
    r.add_argument("--caps", default="128,160,192,224,256")
    r.add_argument("--max-candidates", type=int, default=8)
    r.add_argument("--finalists", type=int, default=2)
    r.add_argument("--cxx-flags", default="-O3 -std=c++17 -flto")
    r.add_argument("--force", action="store_true",
                   help="ignore a cached autotune.json")
    r.add_argument("--model", default=None)
    r.add_argument("--out", default=str(ROOT / "out/p10/autotune"))
    r.set_defaults(func=autotune)

    cf = sub.add_parser("confirm")
    cf.add_argument("--out", required=True)
    cf.add_argument("--rounds", type=int, default=15)
    cf.add_argument("--cpu", default=CPU)
    cf.set_defaults(func=confirm)

    v = sub.add_parser("validate")
    v.add_argument("--ir", default=str(ROOT / "out/stage1/npc-n1.ir.json"))
    v.add_argument("--candidate-binary", required=True)
    v.add_argument("--default-binary", default=None)
    v.add_argument("--image-kind", choices=("primary", "variant"),
                   default="primary")
    v.add_argument("--image", default=IMAGE)
    v.add_argument("--cycles", type=int, default=FULL_CYCLES)
    v.add_argument("--golden", default=GOLDEN_SHA)
    v.add_argument("--rounds", type=int, default=3)
    v.add_argument("--cpu", default=CPU)
    v.add_argument("--cxx-flags", default="-O3 -std=c++17 -flto")
    v.add_argument("--out", default=str(ROOT / "out/p10/validate"))
    v.set_defaults(func=validate)

    args = ap.parse_args(argv)
    if hasattr(args, "cxx_flags"):
        args.cxx_flags_list = args.cxx_flags.split()
    if args.cmd != "features":
        guard = single_instance()
        if guard is None:
            return 3
    return args.func(args)


def _features_cmd(args):
    sys.path.insert(0, str(ROOT / "bench"))
    import p10_features as pf
    out = {"structure": pf.structural(args.eir, args.groups, args.model)}
    if args.profile:
        out["dynamic"] = pf.dynamic(args.profile, 4)
    print(json.dumps(out, sort_keys=True, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
