#!/usr/bin/env python3
"""One-command build/layout matrix for the GSIM EIR model.

Given a generated model directory (``model.cpp`` + ``model.h``) and a list of
named compiler configurations, this tool compiles every configuration,
checks the 200k-cycle UART prefix, checks the full NPC image, runs a 3-round
interleaved A/B against Verilator and GSIM, and records wall time, cycles,
``.text`` bytes, RSS, model source bytes and compile CPU time.  Everything is
written under ``<out-root>/<config>/`` as ``results.json``, ``report.md`` and
raw logs; a matrix summary is written at ``<out-root>/{results.json,report.md}``.

Usage
-----
Plain configurations on the command line (flags are shell-split)::

    python3 bench/build_matrix.py --model out/stage3/base \
        --config O3='-O3 -std=c++17' --config O2='-O2 -std=c++17' \
        --config LTO='-O3 -std=c++17 -flto' \
        --baseline O3 --out-root bench/results/stage3/p4

A JSON config file supports PGO and per-config options::

    {
      "configs": [
        {"name": "plain-O3", "flags": "-O3 -std=c++17"},
        {"name": "pgo-c4", "kind": "pgo", "flags": "-O3 -std=c++17",
         "train_cycles": 200000, "note": "profile is workload-specific"}
      ]
    }

    python3 bench/build_matrix.py --model out/stage3/base \
        --configs configs/plain-pgo.json --rounds 3

PGO configs build ``-fprofile-generate=<dir>``, train on the first
``train_cycles`` cycles of the same image, then build
``-fprofile-use=<dir> -fprofile-correction`` to the same output path (GCC
matches ``.gcda`` files by output-binary path, so generate and use must share
it).  The profile directory is per-config and derived from the output tree.

Options
-------
``--model DIR``          model source directory (required)
``--config NAME=FLAGS``  plain build config, repeatable
``--configs FILE``       JSON file with a ``configs`` list (or a bare list)
``--pgo NAME=FLAGS``     PGO build config shorthand, repeatable
``--rounds N``           A/B rounds for configs that do not override (default 3)
``--no-ab``              compile + prefix only (quick sweep)
``--baseline NAME``      config used as the report baseline (default: ``O3``,
                         ``plain-O3`` or the first config)
``--out-root DIR``       output root (default ``bench/results/stage3/p4``)
``--work-root DIR``      build artifacts (binaries, PGO profiles) (default
                         ``out/stage3/build_matrix``; ``out/`` is git-ignored)
``--workspace DIR``      repo root (default: parent of this file's directory)
``--image``, ``--verilator-bin``, ``--gsim-bin``, ``--lock``, ``--cpu``
``--prefix-cycles``      default 200000
``--prefix-golden FILE`` exact golden prefix bytes (default: first 80 bytes
                         of ``bench/data/stage2_golden_uart.bin``)
``--prefix-sha SHA``     required prefix sha256 (default: Stage 2 value)
``--timeout``            per-simulator timeout (default 300 s)
``--ab-attempts N``      re-run an A/B when any run is contended (default 3)
``--contention-ratio R`` wall/user threshold for contention (default 1.15)
``--allow-contended``    accept contended runs instead of failing ``ab.isolated``

All compiles and simulator runs go through ``flock <lock>`` and
``taskset -c <cpu>`` (builds included).  Before each A/B the tool waits until no
other ``npc``/``gsim``/``ysyx_*_npc`` process is visible, and any run whose
``wall/user`` reaches the contention ratio is re-run (up to ``--ab-attempts``).
Only isolated A/Bs are reported as absolute wall; contended results fail the
``ab.isolated`` check.  A failing config is recorded and the matrix continues.
Exit status is 0 only if every requested config passes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import resource
import shlex
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage1  # noqa: E402
import stage2  # noqa: E402

SCHEMA = "gsim-sv-stage3-p4-build-matrix-v1"
SCHEMA_VERSION = 1
GOLDEN = dict(stage1.GOLDEN)
GOLDEN_PREFIX_SHA256 = (
    "1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274"
)
GOLDEN_PREFIX_BYTES = 80
DEFAULT_GOLDEN_FULL = Path(__file__).resolve().parent / "data" / "stage2_golden_uart.bin"
DEFAULT_OUT_ROOT = Path("bench") / "results" / "stage3" / "p4"
COMPILE_TIMEOUT_S = 900.0
CONTENTION_RATIO = 1.15


def other_simulators() -> list[tuple[int, str]]:
    """Processes that look like another NPC/Verilator/GSIM invocation."""
    found: list[tuple[int, str]] = []
    me = os.getpid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == me:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        if not argv:
            continue
        base = Path(argv[0]).name
        if (
            base == "npc"
            or base.startswith("npc_")
            or base.endswith("_npc")
            or base == "gsim"
            or "verilator" in base
        ):
            found.append((pid, " ".join(argv)))
    return found


def wait_for_quiet(timeout: float = 300.0) -> tuple[bool, list[tuple[int, str]]]:
    """Wait until no other simulator process is running (isolation rule)."""
    deadline = time.monotonic() + timeout
    while True:
        busy = other_simulators()
        if not busy:
            return True, []
        if time.monotonic() >= deadline:
            return False, busy
        time.sleep(5)


def contended_runs(payload: dict, ratio: float) -> list[dict]:
    rows: list[dict] = []
    for name, candidate in (payload.get("candidates") or {}).items():
        for run in candidate.get("runs", []):
            wall = run.get("wall_s")
            user = run.get("user_s")
            if wall and user and user > 0 and wall / user >= ratio:
                rows.append(
                    {
                        "simulator": name,
                        "run": run.get("index"),
                        "wall_s": wall,
                        "user_s": user,
                        "wall_over_user": wall / user,
                    }
                )
    return rows


class ConfigError(RuntimeError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_timed(
    command: list[str],
    cwd: Path,
    log_path: Path,
    timeout: float | None,
    allowed_exit: tuple[int, ...] = (0,),
) -> dict:
    """Run a command under flock, timing wall and child CPU, tolerating exits."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    argv = command
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.monotonic()
    timed_out = False
    with open(log_path, "wb") as log:
        try:
            process = subprocess.Popen(
                argv,
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as error:
            raise stage1.StepError(f"{error}: {shlex.join(argv)}")
        try:
            exit_code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            stage1._kill_tree(process.pid)
            process.wait()
            exit_code = None
            timed_out = True
    wall = time.monotonic() - started
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    record = {
        "command": argv,
        "cwd": str(cwd),
        "log": str(log_path),
        "wall_s": wall,
        "user_s": after.ru_utime - before.ru_utime,
        "sys_s": after.ru_stime - before.ru_stime,
        "exit_code": exit_code,
        "timed_out": timed_out,
    }
    record["cpu_s"] = record["user_s"] + record["sys_s"]
    if timed_out:
        raise stage1.StepError(f"timeout after {timeout}s: {shlex.join(argv)}", record)
    if exit_code not in allowed_exit:
        raise stage1.StepError(
            f"command failed ({exit_code}): {shlex.join(argv)}; log {log_path}",
            record,
        )
    return record


def _flock(lock: Path, command: list[str]) -> list[str]:
    return ["flock", str(lock), *command]


def _config_flags(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return shlex.split(raw)
    return [str(item) for item in raw]


def _parse_cli_config(text: str, kind: str) -> dict:
    name, sep, flags = text.partition("=")
    name = name.strip()
    if not name:
        raise ConfigError(f"empty config name in {text!r}")
    if not sep:
        flags = "-O3 -std=c++17" if kind == "plain" else "-O3 -std=c++17"
    return {
        "name": name,
        "kind": kind,
        "flags": _config_flags(flags),
        "ab": True,
        "rounds": None,
        "train_cycles": 200000,
        "note": "",
    }


def load_configs(args) -> list[dict]:
    configs: list[dict] = []
    if args.configs is not None:
        doc = stage1.load_json(args.configs)
        items = doc.get("configs", doc) if isinstance(doc, dict) else doc
        if not isinstance(items, list):
            raise ConfigError(f"{args.configs}: expected a config list")
        for item in items:
            if isinstance(item, str):
                configs.append(_parse_cli_config(item, "plain"))
                continue
            if not isinstance(item, dict) or "name" not in item:
                raise ConfigError(f"{args.configs}: bad config entry {item!r}")
            cfg = {
                "name": str(item["name"]),
                "kind": str(item.get("kind", "plain")),
                "flags": _config_flags(item.get("flags")),
                "ab": bool(item.get("ab", True)),
                "rounds": item.get("rounds"),
                "train_cycles": int(item.get("train_cycles", 200000)),
                "note": str(item.get("note", "")),
            }
            if cfg["kind"] not in ("plain", "pgo"):
                raise ConfigError(f"unknown kind {cfg['kind']!r} for {cfg['name']}")
            configs.append(cfg)
    for text in args.config:
        configs.append(_parse_cli_config(text, "plain"))
    for text in args.pgo:
        configs.append(_parse_cli_config(text, "pgo"))

    if args.no_ab:
        for cfg in configs:
            cfg["ab"] = False

    names = [cfg["name"] for cfg in configs]
    if len(names) != len(set(names)):
        raise ConfigError(f"duplicate config names: {names}")
    if not configs:
        raise ConfigError("no configs; use --config, --pgo or --configs")
    return configs


def add_std(flags: list[str]) -> list[str]:
    if any(flag.startswith("-std=") for flag in flags):
        return list(flags)
    return [*flags, "-std=c++17"]


def compile_command(
    compiler: str, flags: list[str], model_dir: Path, npc_main: Path, out: Path
) -> list[str]:
    return [
        compiler,
        *flags,
        "-I",
        str(model_dir),
        str(model_dir / "model.cpp"),
        str(npc_main),
        "-o",
        str(out),
    ]


def compiler_version(compiler: str) -> str | None:
    try:
        proc = subprocess.run(
            [compiler, "--version"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return proc.stdout.splitlines()[0] if proc.stdout else None


def cpu_model() -> str | None:
    try:
        text = Path("/proc/cpuinfo").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        if line.lower().startswith("model name"):
            return line.split(":", 1)[1].strip()
    return None


def split_cycles(record: dict) -> int | None:
    if record.get("cycles") is not None:
        return record["cycles"]
    log = Path(record.get("log", ""))
    if log.is_file():
        text = log.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"cycles\s*=?\s*([0-9][0-9,]*)", text)
        if match:
            return int(match.group(1).replace(",", ""))
    return None


def run_prefix(
    binary: Path,
    image: Path,
    cycles: int,
    uart_path: Path,
    out_dir: Path,
    lock: Path,
    cpu: str,
    timeout: float,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    command = _flock(
        lock,
        [
            "taskset",
            "-c",
            cpu,
            str(binary),
            str(image),
            str(cycles),
            "--uart-out",
            str(uart_path),
        ],
    )
    try:
        record = run_timed(
            command,
            out_dir,
            out_dir / "run.log",
            timeout,
            allowed_exit=(0, 1),
        )
        record["status"] = "ok" if record["exit_code"] in (0, 1) else "bad_exit"
    except stage1.StepError as error:
        record = dict(error.record)
        record.setdefault("log", str(out_dir / "run.log"))
        record["status"] = "timeout" if record.get("timed_out") else "failed"
    record["cycles_observed"] = split_cycles(record)
    record["cycles_expected"] = cycles
    return record


def check_prefix(
    record: dict, uart_path: Path, golden: bytes
) -> dict:
    data = uart_path.read_bytes() if uart_path.is_file() else b""
    match = data == golden
    detail = {
        "path": str(uart_path),
        "bytes": len(data),
        "golden_bytes": len(golden),
        "sha256": stage1.sha256_bytes(data),
        "golden_sha256": stage1.sha256_bytes(golden),
        "checksum": stage1.fnv1a64(data),
        "match": match,
        "first_mismatch": None,
    }
    limit = min(len(data), len(golden))
    for index in range(limit):
        if data[index] != golden[index]:
            detail["first_mismatch"] = index
            break
    if detail["first_mismatch"] is None and len(data) != len(golden):
        detail["first_mismatch"] = min(len(data), len(golden))
    checks = [
        {
            "check": "prefix.exit_allowed",
            "expected": [0, 1],
            "observed": record.get("exit_code"),
            "ok": record.get("exit_code") in (0, 1),
        },
        {
            "check": "prefix.cycles",
            "expected": record.get("cycles_expected"),
            "observed": record.get("cycles_observed"),
            "ok": record.get("cycles_observed") == record.get("cycles_expected"),
        },
        {
            "check": "prefix.uart_exact",
            "expected": detail["golden_sha256"],
            "observed": detail["sha256"],
            "ok": match,
        },
    ]
    detail["checks"] = checks
    detail["mismatches"] = [item for item in checks if not item["ok"]]
    detail["status"] = "PASS" if not detail["mismatches"] else "FAIL"
    return detail


def prototype_runs(payload: dict) -> list[dict]:
    return (payload.get("candidates", {}).get("prototype", {}) or {}).get("runs", [])


def full_checks(payload: dict, rounds: int) -> tuple[list[dict], dict]:
    checks: list[dict] = []
    ab_checks = payload.get("checks") or {}
    checks.append(
        {
            "check": "ab.interleaved_checks",
            "expected": True,
            "observed": ab_checks.get("passed"),
            "ok": ab_checks.get("passed") is True,
        }
    )
    runs = prototype_runs(payload)
    checks.append(
        {
            "check": "ab.prototype_runs",
            "expected": rounds,
            "observed": len(runs),
            "ok": len(runs) == rounds,
        }
    )
    for index, run in enumerate(runs):
        checks.extend(stage1.check_record(f"run{index + 1}", run))
    candidates = payload.get("candidates", {})
    summary = {}
    for name in ("prototype", "baseline", "gsim"):
        candidate = candidates.get(name) or {}
        stats = candidate.get("summary", {})
        summary[name] = {
            "wall_s": stats.get("wall_s"),
            "user_s": stats.get("user_s"),
            "sys_s": stats.get("sys_s"),
            "cycles": stats.get("cycles"),
            "runs": [
                stage1._run_view(run) for run in candidate.get("runs", [])
            ],
        }
    return checks, summary


def build_config(
    cfg: dict,
    ctx: dict,
) -> dict:
    name = cfg["name"]
    cfg_dir = ctx["out_root"] / name
    work_dir = ctx["work_root"] / name
    for path in (cfg_dir, work_dir):
        if path.exists():
            shutil.rmtree(path)
    cfg_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    model_dir = ctx["model"]
    npc_main = ctx["workspace"] / "bench" / "npc_main.cpp"
    lock = ctx["lock"]
    compiler = ctx["compiler"]
    flags = add_std(cfg["flags"])
    binary = work_dir / "npc"

    def pinned(command: list[str]) -> list[str]:
        return ["taskset", "-c", ctx["cpu"], *command]
    doc: dict = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "created": utc_now(),
        "config": {
            "name": name,
            "kind": cfg["kind"],
            "flags": flags,
            "ab": cfg["ab"],
            "rounds": cfg.get("rounds") or ctx["rounds"],
            "train_cycles": cfg.get("train_cycles"),
            "note": cfg.get("note", ""),
        },
        "model": {
            "dir": str(model_dir),
            "source": stage2._model_source(model_dir),
            "sha256": {
                filename: stage1.sha256_file(model_dir / filename)
                for filename in ("model.cpp", "model.h")
                if (model_dir / filename).is_file()
            },
        },
        "build": {
            "binary": str(binary),
            "compiler": compiler,
            "compiler_version": compiler_version(compiler),
            "flags": flags,
            "steps": [],
            "text_bytes": None,
            "binary_bytes": None,
            "binary_sha256": None,
        },
        "prefix": None,
        "full": None,
        "metrics": {},
        "checks": [],
        "mismatches": [],
        "status": "FAIL",
        "error": None,
    }

    def steps_log(step: str) -> Path:
        return cfg_dir / "logs" / f"{step}.log"

    try:
        stage1.require_memory()
        if cfg["kind"] == "pgo":
            profile_dir = (work_dir / "pgo-profile").resolve()
            if profile_dir.exists():
                shutil.rmtree(profile_dir)
            profile_dir.mkdir(parents=True)
            gen_flags = [*flags, f"-fprofile-generate={profile_dir}"]
            gen_cmd = pinned(
                compile_command(compiler, gen_flags, model_dir, npc_main, binary)
            )
            gen_step = run_timed(
                _flock(lock, gen_cmd),
                ctx["workspace"],
                steps_log("compile-generate"),
                ctx["compile_timeout"],
            )
            gen_step["step"] = "compile-generate"
            doc["build"]["steps"].append(gen_step)

            train_uart = work_dir / "pgo-train.uart.bin"
            train_record = run_prefix(
                binary,
                ctx["image"],
                int(cfg["train_cycles"]),
                train_uart,
                cfg_dir / "pgo-train",
                lock,
                ctx["cpu"],
                ctx["timeout"],
            )
            train_record["step"] = "train"
            train_record["prefix"] = check_prefix(
                train_record, train_uart, ctx["golden_prefix"]
            )
            doc["build"]["steps"].append(train_record)
            if train_record["prefix"]["status"] != "PASS":
                raise ConfigError(
                    "PGO training run did not reproduce the golden prefix"
                )
            gcda = list(profile_dir.rglob("*.gcda"))
            if not gcda:
                raise ConfigError(f"PGO training produced no .gcda under {profile_dir}")
            doc["build"]["profile"] = {
                "dir": str(profile_dir),
                "gcda_files": [str(path) for path in gcda],
                "train_cycles": int(cfg["train_cycles"]),
            }
            use_flags = [
                *flags,
                f"-fprofile-use={profile_dir}",
                "-fprofile-correction",
            ]
            use_cmd = pinned(
                compile_command(compiler, use_flags, model_dir, npc_main, binary)
            )
            use_step = run_timed(
                _flock(lock, use_cmd),
                ctx["workspace"],
                steps_log("compile-use"),
                ctx["compile_timeout"],
            )
            use_step["step"] = "compile-use"
            doc["build"]["steps"].append(use_step)
            doc["build"]["flags"] = use_flags
        else:
            cmd = pinned(
                compile_command(compiler, flags, model_dir, npc_main, binary)
            )
            step = run_timed(
                _flock(lock, cmd),
                ctx["workspace"],
                steps_log("compile"),
                ctx["compile_timeout"],
            )
            step["step"] = "compile"
            doc["build"]["steps"].append(step)

        doc["build"]["binary_sha256"] = stage1.sha256_file(binary)
        doc["build"]["binary_bytes"] = binary.stat().st_size
        doc["build"]["text_bytes"] = stage1._text_bytes(binary)

        stage1.require_memory()
        prefix_record = run_prefix(
            binary,
            ctx["image"],
            ctx["prefix_cycles"],
            cfg_dir / "prefix" / "uart.prefix.bin",
            cfg_dir / "prefix",
            lock,
            ctx["cpu"],
            ctx["timeout"],
        )
        prefix = check_prefix(
            prefix_record, cfg_dir / "prefix" / "uart.prefix.bin", ctx["golden_prefix"]
        )
        doc["prefix"] = {"run": prefix_record, **prefix}
        doc["checks"].extend(prefix["checks"])
        doc["mismatches"] = [item for item in doc["checks"] if not item["ok"]]
        if prefix["status"] != "PASS":
            raise ConfigError("200k prefix check failed")

        if cfg["ab"]:
            stage1.require_memory()
            rounds = int(cfg.get("rounds") or ctx["rounds"])
            rss_log = cfg_dir / "logs" / "rss.log"
            ab_dir = cfg_dir / "ab"
            attempts = ctx["ab_attempts"]
            ratio = ctx["contention_ratio"]
            quiet_timeout = None
            payload = None
            contended: list[dict] = []
            for attempt in range(1, attempts + 1):
                quiet, busy = wait_for_quiet()
                if not quiet:
                    quiet_timeout = busy
                stage1.prepare_rss_log(rss_log)
                ab_step = stage1._run_ab(
                    ctx["workspace"],
                    Path(stage1.__file__).resolve(),
                    ctx["image"],
                    ctx["verilator"],
                    ctx["gsim"],
                    binary,
                    model_dir,
                    rounds,
                    ctx["cpu"],
                    ab_dir,
                    rss_log,
                    ctx["lock"],
                    cfg_dir / "logs" / f"ab-attempt{attempt}.log",
                    ctx["timeout"],
                )
                ab_step["step"] = f"ab-attempt{attempt}"
                doc["build"]["steps"].append(ab_step)
                payload = stage1.load_json(ab_dir / "results.json")
                contended = contended_runs(payload, ratio)
                if not contended:
                    break
                print(
                    f"    attempt {attempt}: {len(contended)} contended run(s), "
                    "re-running A/B"
                )
                time.sleep(5)
            checks, summary = full_checks(payload, rounds)
            if ctx["require_isolation"]:
                checks.append(
                    {
                        "check": "ab.isolated",
                        "expected": f"wall/user < {ratio}",
                        "observed": contended,
                        "ok": not contended,
                    }
                )
            doc["checks"].extend(checks)
            doc["mismatches"] = [item for item in doc["checks"] if not item["ok"]]
            rss_values = stage1.read_rss_log(rss_log)
            rss_kb = max(rss_values) if rss_values else None
            doc["full"] = {
                "rounds": rounds,
                "cpu": ctx["cpu"],
                "dir": str(ab_dir),
                "summary": summary,
                "rss_kb": rss_kb,
                "checks_passed": (payload.get("checks") or {}).get("passed"),
                "attempts": attempt,
                "contended_runs": contended,
                "timing_valid": not contended,
                "quiet_wait_timeout": quiet_timeout,
            }
            wall = summary["prototype"]["wall_s"]
            verilator = summary["baseline"]["wall_s"]
            gsim = summary["gsim"]["wall_s"]
            doc["metrics"] = {
                "wall_s": wall,
                "verilator_wall_s": verilator,
                "gsim_wall_s": gsim,
                "cycles": summary["prototype"]["cycles"],
                "rss_kb": rss_kb,
                "text_bytes": doc["build"]["text_bytes"],
                "binary_bytes": doc["build"]["binary_bytes"],
                "model_source_bytes": doc["model"]["source"]["source_bytes"],
                "compile_cpu_s": sum(
                    step.get("cpu_s", 0.0)
                    for step in doc["build"]["steps"]
                    if step.get("step", "").startswith("compile")
                ),
            }
            if wall and wall.get("median") and verilator and verilator.get("median"):
                doc["metrics"]["speedup_vs_verilator"] = (
                    verilator["median"] / wall["median"]
                )
            if wall and wall.get("median") and gsim and gsim.get("median"):
                doc["metrics"]["speedup_vs_gsim"] = gsim["median"] / wall["median"]

        doc["status"] = "PASS" if not doc["mismatches"] else "FAIL"
    except stage1.LowMemoryError as error:
        doc["error"] = f"low memory: {error}"
    except stage1.StepError as error:
        if error.record:
            doc.setdefault("build", {}).setdefault("failed_step", error.record)
        doc["error"] = str(error)
    except ConfigError as error:
        doc["error"] = str(error)
    except (OSError, ValueError, KeyError) as error:
        doc["error"] = f"{type(error).__name__}: {error}"

    if doc["status"] != "PASS":
        doc["status"] = "FAIL"
    (cfg_dir / "results.json").write_text(
        json.dumps(doc, indent=2) + "\n", encoding="utf-8"
    )
    (cfg_dir / "report.md").write_text(config_report(doc), encoding="utf-8")
    return doc


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _wall(summary: dict | None, key: str = "median"):
    if not summary:
        return None
    wall = summary.get("wall_s") or {}
    return wall.get(key)


def config_report(doc: dict) -> str:
    cfg = doc["config"]
    build = doc.get("build") or {}
    model = doc.get("model") or {}
    prefix = doc.get("prefix") or {}
    full = doc.get("full") or {}
    metrics = doc.get("metrics") or {}
    summary = full.get("summary") or {}
    lines = [
        f"# Stage 3 P4 build config: {cfg['name']}",
        "",
        f"- status: **{doc['status']}**",
        f"- created: {doc['created']}",
        f"- kind: {cfg['kind']}",
        f"- flags: `{' '.join(build.get('flags') or cfg['flags'])}`",
        f"- model: `{model.get('dir')}` "
        f"({(model.get('source') or {}).get('source_bytes')} source bytes, "
        f"{(model.get('source') or {}).get('cpp_files')} cpp / "
        f"{(model.get('source') or {}).get('header_files')} h)",
        f"- binary: `{build.get('binary')}` "
        f"({build.get('binary_bytes')} B, sha256 "
        f"{(build.get('binary_sha256') or '-')[:16]})",
        f"- .text: {build.get('text_bytes')} B",
        f"- compiler: {build.get('compiler')} -- {build.get('compiler_version')}",
    ]
    if cfg.get("note"):
        lines.append(f"- note: {cfg['note']}")
    compile_steps = [
        step
        for step in build.get("steps", [])
        if step.get("step", "").startswith("compile")
    ]
    if compile_steps:
        lines.append("")
        lines.append("## Compile")
        lines.append("")
        lines.append("| step | wall s | user s | sys s | exit | log |")
        lines.append("|---|---:|---:|---:|---:|---|")
        for step in compile_steps:
            lines.append(
                f"| {step.get('step')} | {_fmt(step.get('wall_s'))} | "
                f"{_fmt(step.get('user_s'))} | {_fmt(step.get('sys_s'))} | "
                f"{step.get('exit_code')} | `{step.get('log')}` |"
            )
        total = sum(step.get("cpu_s", 0.0) for step in compile_steps)
        lines.append("")
        lines.append(f"Compile CPU total: {_fmt(total)} s")
    if build.get("profile"):
        profile = build["profile"]
        lines += [
            "",
            "## PGO profile",
            "",
            f"- dir: `{profile.get('dir')}`",
            f"- training cycles: {profile.get('train_cycles')}",
            f"- gcda files: {len(profile.get('gcda_files') or [])}",
            "- the profile is workload-specific (same image, first "
            f"{profile.get('train_cycles')} cycles)",
        ]
    if prefix:
        lines += [
            "",
            "## 200k prefix",
            "",
            f"- status: **{prefix.get('status')}**",
            f"- bytes: {prefix.get('bytes')} / {prefix.get('golden_bytes')} golden",
            f"- sha256: {prefix.get('sha256')}",
            f"- expected: {prefix.get('golden_sha256')}",
            f"- first mismatch: {prefix.get('first_mismatch')}",
            f"- wall: {_fmt((prefix.get('run') or {}).get('wall_s'))} s "
            "(informational)",
        ]
    if full:
        isolated = full.get("timing_valid")
        if isolated is None:
            probe = {
                "candidates": {
                    name: {"runs": (candidate or {}).get("runs", [])}
                    for name, candidate in summary.items()
                }
            }
            isolated = not contended_runs(probe, CONTENTION_RATIO)
            isolation = (
                "uncontended screen run"
                if isolated
                else "CONTENDED screen run (ratios only)"
            )
        else:
            isolation = (
                f"timing_valid={isolated}, attempts={full.get('attempts')}"
            )
        lines += [
            "",
            "## Full-image A/B",
            "",
            f"- rounds: {full.get('rounds')} (interleaved, `taskset -c "
            f"{full.get('cpu', '-')}`, same image)",
            f"- checks passed: {full.get('checks_passed')}",
            f"- isolation: {isolation}",
            f"- max RSS: {full.get('rss_kb')} KiB",
            "",
            "| simulator | wall median s | wall min/max s | cycles | speedup |",
            "|---|---:|---:|---:|---:|",
        ]
        proto_wall = _wall(summary.get("prototype"))
        for name in ("baseline", "gsim", "prototype"):
            cand = summary.get(name) or {}
            wall = _wall(cand)
            speed = "-"
            if name != "baseline" and proto_wall and wall:
                speed = f"{wall / proto_wall:.2f}x"
            lo = _wall(cand, "min")
            hi = _wall(cand, "max")
            lines.append(
                f"| {name} | {_fmt(wall)} | {_fmt(lo)}/{_fmt(hi)} | "
                f"{_fmt((cand.get('cycles') or {}).get('median'))} | {speed} |"
            )
        lines += [
            "",
            f"- speedup vs Verilator: "
            f"{_fmt(metrics.get('speedup_vs_verilator'))}x",
            f"- speedup vs GSIM: {_fmt(metrics.get('speedup_vs_gsim'))}x",
            f"- raw A/B: `{full.get('dir')}`",
        ]
    mismatches = doc.get("mismatches") or []
    if mismatches:
        lines += ["", "## Mismatches", ""]
        for item in mismatches:
            lines.append(
                f"- `{item['check']}` expected `{item['expected']}` "
                f"observed `{item['observed']}`"
            )
    if doc.get("error"):
        lines += ["", "## Error", "", str(doc["error"])]
    lines += ["", "## Reproduce", "", "```sh"]
    for step in build.get("steps", []):
        command = step.get("command")
        if command:
            lines.append(shlex.join(command))
    lines += ["```", ""]
    return "\n".join(lines)


def matrix_report(docs: list[dict], baseline: str | None, out_root: Path) -> str:
    base_norm = None
    for doc in docs:
        if doc["config"]["name"] == baseline:
            verilator = _wall((doc.get("full") or {}).get("summary", {}).get("baseline"))
            wall = _wall((doc.get("full") or {}).get("summary", {}).get("prototype"))
            if verilator and wall:
                base_norm = wall / verilator
            break
    lines = [
        "# Stage 3 P4 build matrix",
        "",
        f"- created: {utc_now()}",
        f"- out root: `{out_root}`",
        f"- baseline config: `{baseline}`",
        f"- normalized baseline (wall / Verilator): {_fmt(base_norm, 4)}",
        "",
        "`norm` = prototype wall / Verilator wall in the same interleaved A/B; "
        "`vs base` uses the norm ratio and is blank when no baseline A/B is "
        "available.",
        "",
        "| config | kind | status | timing | wall s | min/max | vs Verilator | norm | vs base | cycles | .text B | RSS KiB | model src B | compile CPU s |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for doc in docs:
        cfg = doc["config"]
        full = doc.get("full") or {}
        summary = full.get("summary") or {}
        metrics = doc.get("metrics") or {}
        wall = _wall(summary.get("prototype"))
        lo = _wall(summary.get("prototype"), "min")
        hi = _wall(summary.get("prototype"), "max")
        verilator = _wall(summary.get("baseline"))
        norm = wall / verilator if wall and verilator else None
        delta = None
        if base_norm and norm:
            delta = f"{(base_norm - norm) / base_norm * 100:+.2f}%"
        timing = "-"
        if full:
            if full.get("timing_valid") is not None:
                timing = "isolated" if full.get("timing_valid") else "CONTENDED"
            else:
                probe = {
                    "candidates": {
                        n: {"runs": (c or {}).get("runs", [])}
                        for n, c in summary.items()
                    }
                }
                timing = (
                    "uncontended"
                    if not contended_runs(probe, CONTENTION_RATIO)
                    else "CONTENDED"
                )
        lines.append(
            f"| {cfg['name']} | {cfg['kind']} | {doc['status']} | "
            f"{timing} | "
            f"{_fmt(wall)} | {_fmt(lo)}/{_fmt(hi)} | "
            f"{_fmt(metrics.get('speedup_vs_verilator'))}x | "
            f"{_fmt(norm, 4)} | {delta or '-'} | "
            f"{_fmt((summary.get('prototype', {}).get('cycles') or {}).get('median'))} | "
            f"{_fmt((doc.get('build') or {}).get('text_bytes'))} | "
            f"{_fmt((full.get('rss_kb') or 0) or None)} | "
            f"{_fmt(metrics.get('model_source_bytes'))} | "
            f"{_fmt(metrics.get('compile_cpu_s'))} |"
        )
    lines += ["", "## Configs", ""]
    for doc in docs:
        cfg = doc["config"]
        lines.append(f"- `{cfg['name']}` ({cfg['kind']}): `{' '.join(cfg['flags'])}`")
        if cfg.get("note"):
            lines.append(f"  - {cfg['note']}")
    lines += ["", "## Per-config reports", ""]
    for doc in docs:
        name = doc["config"]["name"]
        lines.append(f"- `{name}/report.md`, `{name}/results.json`")
    lines += [""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--config", action="append", default=[])
    parser.add_argument("--configs", type=Path, default=None)
    parser.add_argument("--pgo", action="append", default=[])
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--no-ab", action="store_true")
    parser.add_argument("--baseline", default=None)
    parser.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument(
        "--work-root",
        type=Path,
        default=None,
        help="build artifacts (binaries, PGO profiles); default "
        "out/stage3/build_matrix under the workspace",
    )
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--image", type=Path, default=stage1.DEFAULT_IMAGE)
    parser.add_argument("--verilator-bin", type=Path, default=stage1.DEFAULT_VERILATOR)
    parser.add_argument("--gsim-bin", type=Path, default=stage1.DEFAULT_GSIM)
    parser.add_argument("--lock", type=Path, default=stage1.DEFAULT_LOCK)
    parser.add_argument("--cpu", default="2")
    parser.add_argument("--prefix-cycles", type=int, default=200000)
    parser.add_argument("--prefix-golden", type=Path, default=None)
    parser.add_argument("--prefix-sha", default=GOLDEN_PREFIX_SHA256)
    parser.add_argument("--golden-uart", type=Path, default=DEFAULT_GOLDEN_FULL)
    parser.add_argument("--timeout", type=float, default=stage1.DEFAULT_RUN_TIMEOUT_S)
    parser.add_argument("--compile-timeout", type=float, default=COMPILE_TIMEOUT_S)
    parser.add_argument(
        "--ab-attempts",
        type=int,
        default=3,
        help="re-run an A/B when any run has wall/user >= --contention-ratio",
    )
    parser.add_argument("--contention-ratio", type=float, default=CONTENTION_RATIO)
    parser.add_argument(
        "--allow-contended",
        action="store_true",
        help="accept contended runs instead of failing the ab.isolated check",
    )
    args = parser.parse_args(argv)

    if args.rounds < 1:
        parser.error("--rounds must be >= 1")
    if args.prefix_cycles < 1:
        parser.error("--prefix-cycles must be >= 1")

    workspace = (
        args.workspace.resolve()
        if args.workspace is not None
        else Path(__file__).resolve().parent.parent
    )
    model = args.model.resolve()
    if not (model / "model.cpp").is_file() or not (model / "model.h").is_file():
        parser.error(f"{model} is not a generated model directory")
    image = args.image.resolve()
    if not image.is_file():
        parser.error(f"image {image} does not exist")
    if not args.lock.parent.is_dir():
        parser.error(f"lock parent {args.lock.parent} does not exist")

    cfg_list = load_configs(args)

    if args.prefix_golden is not None:
        golden_prefix = args.prefix_golden.resolve().read_bytes()
    else:
        full_path = args.golden_uart.resolve()
        if not full_path.is_file():
            parser.error(f"golden UART {full_path} does not exist")
        golden_prefix = full_path.read_bytes()[:GOLDEN_PREFIX_BYTES]
    if args.prefix_sha and args.prefix_sha != "any":
        observed = stage1.sha256_bytes(golden_prefix)
        if observed != args.prefix_sha:
            parser.error(
                f"golden prefix sha256 {observed} != expected {args.prefix_sha}; "
                "refusing to validate against a different image"
            )

    out_root = args.out_root.resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    work_root = (
        args.work_root.resolve()
        if args.work_root is not None
        else workspace / "out" / "stage3" / "build_matrix"
    )
    work_root.mkdir(parents=True, exist_ok=True)
    ctx = {
        "workspace": workspace,
        "model": model,
        "out_root": out_root,
        "work_root": work_root,
        "image": image,
        "golden_prefix": golden_prefix,
        "prefix_cycles": args.prefix_cycles,
        "rounds": args.rounds,
        "cpu": args.cpu,
        "lock": args.lock,
        "verilator": args.verilator_bin.resolve(),
        "gsim": args.gsim_bin.resolve(),
        "timeout": args.timeout,
        "compile_timeout": args.compile_timeout,
        "ab_attempts": args.ab_attempts,
        "contention_ratio": args.contention_ratio,
        "require_isolation": not args.allow_contended,
        "compiler": os.environ.get("CXX", "g++"),
    }
    if cfg_list and cfg_list[0]["ab"]:
        for key, label in (("verilator", "Verilator"), ("gsim", "GSIM")):
            if not ctx[key].is_file():
                parser.error(f"missing {label} binary: {ctx[key]}")

    docs: list[dict] = []
    for cfg in cfg_list:
        print(f"==> {cfg['name']} ({cfg['kind']}): {' '.join(cfg['flags'])}")
        doc = build_config(cfg, ctx)
        docs.append(doc)
        print(f"    {doc['status']}" + (f": {doc['error']}" if doc.get("error") else ""))

    baseline = args.baseline
    if baseline is None:
        names = [cfg["name"] for cfg in cfg_list]
        for candidate in ("O3", "plain-O3"):
            if candidate in names:
                baseline = candidate
                break
        if baseline is None:
            baseline = names[0]

    matrix = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "created": utc_now(),
        "host": {
            "hostname": socket.gethostname(),
            "platform": sys.platform,
            "cpu": cpu_model(),
        },
        "workspace": str(workspace),
        "model": str(model),
        "out_root": str(out_root),
        "work_root": str(work_root),
        "image": {
            "path": str(image),
            "sha256": stage1.sha256_file(image),
            "bytes": image.stat().st_size,
        },
        "golden": GOLDEN,
        "golden_prefix": {
            "bytes": len(golden_prefix),
            "sha256": stage1.sha256_bytes(golden_prefix),
        },
        "options": {
            "rounds": args.rounds,
            "no_ab": args.no_ab,
            "baseline": baseline,
            "cpu": args.cpu,
            "prefix_cycles": args.prefix_cycles,
            "lock": str(args.lock),
            "timeout_s": args.timeout,
            "compile_timeout_s": args.compile_timeout,
        },
        "configs": docs,
        "status": "PASS"
        if all(doc["status"] == "PASS" for doc in docs)
        else "FAIL",
    }
    (out_root / "results.json").write_text(
        json.dumps(matrix, indent=2) + "\n", encoding="utf-8"
    )
    (out_root / "report.md").write_text(
        matrix_report(docs, baseline, out_root), encoding="utf-8"
    )
    print(f"matrix: {out_root / 'report.md'}")
    print(f"status: {matrix['status']}")
    return 0 if matrix["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
