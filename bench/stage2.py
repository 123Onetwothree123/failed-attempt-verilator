#!/usr/bin/env python3
"""One-command Stage 2 evaluator for EIR/fused codegen and the Stage 1 fallback.

Usage:
  python3 bench/stage2.py --eir out/eir/npc.eir.json --groups auto --cap 35
      --mode both --out out/stage2/candidate
  python3 bench/stage2.py --ir out/stage1/npc-n1.ir.json
      --codegen-module gen.codegen --mode both --out out/stage2/base

Modes:
  full    full NPC image, all Stage 1 golden checks, interleaved A/B
  prefix  200k-cycle UART prefix check; nonzero exit at the cycle cap is
          expected and is not a failure
  both    prefix first, then full, in <out>/prefix and <out>/full

Every codegen, compile and NPC run is wrapped in
``flock /home/abc/gsim-probe/build.lock`` with a 300 s per-step timeout and a
process-tree kill.  A missing ``gen.eir.codegen`` is reported as PENDING
without running anything.  The first prefix mismatch is preserved verbatim.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage1  # noqa: E402

SCHEMA = "gsim-sv-stage2-v1"
SCHEMA_VERSION = 1
EIR_FORMAT = "gsim-sv-eir"
PROFILE_RE = stage1.PROFILE_RE
GOLDEN = dict(stage1.GOLDEN)
DEFAULT_GOLDEN_UART = Path(__file__).resolve().parent / "data" / "stage2_golden_uart.bin"
DEFAULT_EIR_MODULE = "gen.eir.codegen"
DEFAULT_V1_MODULE = "gen.codegen"
PREFIX_MODES = ("prefix", "full", "both")


def utc_now() -> str:
    return stage1.utc_now()


def load_json(path: Path):
    return stage1.load_json(path)


def sha256_file(path: Path) -> str:
    return stage1.sha256_file(path)


def sha256_bytes(data: bytes) -> str:
    return stage1.sha256_bytes(data)


def fnv1a64(data: bytes) -> str:
    return stage1.fnv1a64(data)


def _tree_walk(tree, ops: int, refs: set[int]) -> int:
    if not isinstance(tree, dict):
        return ops
    if "node" in tree:
        refs.add(int(tree["node"]))
        return ops
    if "const" in tree:
        return ops
    if "op" in tree:
        ops += 1
        for arg in tree.get("args", []) or []:
            ops = _tree_walk(arg, ops, refs)
    return ops


def eir_metrics(eir_path: Path, groups_path: Path | None) -> dict:
    eir = load_json(eir_path)
    nodes = eir.get("nodes") or []
    sinks = eir.get("sinks") or []
    kinds = [node.get("kind") for node in nodes]

    node_refs: list[set[int]] = []
    node_ops = 0
    for node in nodes:
        refs: set[int] = set()
        node_ops = _tree_walk(node.get("expr"), node_ops, refs)
        node_refs.append(refs)

    sink_refs: list[set[int]] = []
    sink_ops = 0
    for sink in sinks:
        refs = set()
        for key in ("addr", "data", "enable"):
            if key in sink:
                sink_ops = _tree_walk(sink[key], sink_ops, refs)
        for arg in sink.get("args", []) or []:
            sink_ops = _tree_walk(arg, sink_ops, refs)
        sink_refs.append(refs)

    m_comb = sum(1 for kind in kinds if kind in ("comb", "mem_read"))
    m_state = sum(1 for kind in kinds if kind in ("input", "reg"))
    stats = {
        "F": node_ops + sink_ops,
        "M": len(nodes) + len(sinks),
        "M_comb": m_comb,
        "M_state": m_state,
        "R": sum(1 for kind in kinds if kind == "reg"),
        "M_input": sum(1 for kind in kinds if kind == "input"),
        "M_sink": len(sinks),
        "node_ops": node_ops,
        "sink_ops": sink_ops,
    }

    groups_doc = None
    if groups_path is not None and groups_path.is_file():
        groups_doc = load_json(groups_path)
    if groups_doc is None:
        stats.update({"C": None, "C_state": None, "groups": None})
        return stats

    node_group = groups_doc.get("node_group")
    sink_group = groups_doc.get("sink_group")
    if node_group is None:
        stats.update({"C": None, "C_state": None, "groups": None})
        return stats

    cut = 0
    cut_state = 0
    for consumer, refs in enumerate(node_refs):
        for producer in refs:
            if producer < 0 or producer >= len(nodes):
                continue
            producer_kind = kinds[producer]
            if producer_kind in ("comb", "mem_read"):
                if node_group[producer] != node_group[consumer]:
                    cut += 1
            elif producer_kind in ("input", "reg"):
                if node_group[producer] != node_group[consumer]:
                    cut_state += 1
    for consumer, refs in enumerate(sink_refs):
        if sink_group is None or consumer >= len(sink_group):
            continue
        for producer in refs:
            if producer < 0 or producer >= len(nodes):
                continue
            producer_kind = kinds[producer]
            if producer_kind in ("comb", "mem_read"):
                if node_group[producer] != sink_group[consumer]:
                    cut += 1
            elif producer_kind in ("input", "reg"):
                if node_group[producer] != sink_group[consumer]:
                    cut_state += 1

    groups = groups_doc.get("groups")
    if groups is not None:
        group_count = len(groups)
    else:
        group_count = max(node_group, default=-1) + 1
    stats.update({"C": cut, "C_state": cut_state, "groups": group_count})
    return stats


def v1_metrics(workspace: Path, ir_path: Path, cap: int) -> dict:
    metrics = stage1.ir_metrics(workspace, ir_path, cap)
    metrics.setdefault("C_state", None)
    metrics.setdefault("M_sink", None)
    return metrics


def _module_path(workspace: Path, module: str) -> Path:
    return workspace / (module.replace(".", "/") + ".py")


def _codegen_command(
    eir: Path | None,
    ir: Path | None,
    module: str,
    groups: str | None,
    cap: int,
    model_dir: Path,
    profile: bool,
    extra: list[str],
) -> list[str]:
    command = [sys.executable, "-m", module]
    if eir is not None:
        command += ["--eir", str(eir), "--groups", groups or "auto"]
        command += ["--cap", str(cap)]
        command += ["--out", str(model_dir)]
    else:
        command += ["--ir", str(ir), "--out", str(model_dir)]
        command += ["--max-supernode", str(cap)]
    if profile:
        command.append("--profile")
    command += list(extra)
    return command


def _codegen(
    workspace: Path,
    eir: Path | None,
    ir: Path | None,
    module: str,
    groups: str | None,
    cap: int,
    model_dir: Path,
    profile: bool,
    extra: list[str],
    lock: Path,
    log_path: Path,
    timeout: float | None,
) -> dict:
    stage1.require_memory()
    command = _codegen_command(
        eir, ir, module, groups, cap, model_dir, profile, extra
    )
    return stage1.run_step(
        stage1.flock_command(lock, command), workspace, log_path, timeout
    )


def _compile(
    workspace: Path,
    model_dir: Path,
    binary: Path,
    profile: bool,
    lock: Path,
    log_path: Path,
    timeout: float | None,
) -> dict:
    stage1.require_memory()
    compiler = os.environ.get("CXX", "g++")
    command = [compiler, "-O3", "-std=c++17"]
    if profile:
        command.append("-DGSIM_PROFILE")
    command += [
        "-I",
        str(model_dir),
        str(model_dir / "model.cpp"),
        str(workspace / "bench" / "npc_main.cpp"),
        "-o",
        str(binary),
    ]
    return stage1.run_step(
        stage1.flock_command(lock, command), workspace, log_path, timeout
    )


def _run_prefix(
    workspace: Path,
    script: Path,
    image: Path,
    binary: Path,
    model_dir: Path,
    cycles: int,
    uart_path: Path,
    out_dir: Path,
    json_path: Path,
    rss_log: Path,
    lock: Path,
    log_path: Path,
    timeout: float | None,
) -> dict:
    uart_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        str(workspace / "bench" / "run_one.py"),
        "--name",
        "prototype_prefix",
        "--image",
        str(image),
        "--out-dir",
        str(out_dir),
        "--json",
        str(json_path),
        "--sim-exe",
        str(binary),
        "--model-dir",
        str(model_dir),
    ]
    if timeout is not None:
        command += ["--timeout", str(timeout)]
    command += [
        "--",
        sys.executable,
        str(script),
        "--rss-exec",
        str(rss_log),
        "--",
        str(binary),
        "{image}",
        str(cycles),
        "--uart-out",
        str(uart_path),
    ]
    outer = timeout + 300 if timeout is not None else None
    return stage1.run_step(
        stage1.flock_command(lock, command), workspace, log_path, outer
    )


def _profile_metrics(record: dict, fallback_cycles: int | None) -> dict | None:
    counters = stage1.parse_profile(Path(record.get("stderr_path", "")))
    if counters is None:
        return None
    cycles = record.get("cycles") or fallback_cycles
    if not cycles:
        return None
    return {
        **counters,
        "cycles": cycles,
        "A": counters["ops_evaluated"] / cycles,
        "G_checked_per_cycle": counters["groups_checked"] / cycles,
        "G_active_per_cycle": counters["groups_active"] / cycles,
    }


def _text_bytes(binary: Path) -> int | None:
    return stage1._text_bytes(binary)


def _model_source(model_dir: Path) -> dict:
    files = sorted(model_dir.rglob("*.cpp")) if model_dir.is_dir() else []
    headers = sorted(model_dir.rglob("*.h")) if model_dir.is_dir() else []
    cpp_bytes = sum(path.stat().st_size for path in files)
    header_bytes = sum(path.stat().st_size for path in headers)
    return {
        "dir": str(model_dir),
        "cpp_files": len(files),
        "cpp_bytes": cpp_bytes,
        "header_files": len(headers),
        "header_bytes": header_bytes,
        "source_bytes": cpp_bytes,
        "all_bytes": cpp_bytes + header_bytes,
    }


def _stamp_path(model_dir: Path) -> Path:
    return model_dir / ".stage2_build.json"


def _write_stamp(model_dir: Path, payload: dict) -> None:
    _stamp_path(model_dir).write_text(
        json.dumps({"schema": SCHEMA, **payload}, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _stamp_matches(model_dir: Path, payload: dict) -> bool:
    if not (model_dir / "model.cpp").is_file():
        return False
    if not (model_dir / "model.h").is_file():
        return False
    path = _stamp_path(model_dir)
    if not path.is_file():
        return False
    try:
        stamp = load_json(path)
    except (OSError, ValueError):
        return False
    return all(stamp.get(key) == value for key, value in payload.items())


def compare_prefix(data: bytes, golden: bytes) -> dict:
    limit = min(len(data), len(golden))
    first = None
    for index in range(limit):
        if data[index] != golden[index]:
            first = index
            break
    if first is None and len(data) > len(golden):
        first = len(golden)
    match = len(data) > 0 and first is None
    detail = {
        "bytes": len(data),
        "golden_bytes": len(golden),
        "sha256": sha256_bytes(data),
        "checksum": fnv1a64(data),
        "golden_sha256": sha256_bytes(golden),
        "golden_checksum": fnv1a64(golden),
        "match": match,
        "first_mismatch": first,
        "observed_byte": None,
        "expected_byte": None,
        "observed_hex": data.hex(),
        "expected_prefix_hex": golden[: len(data)].hex(),
    }
    if first is not None:
        if first < len(data):
            detail["observed_byte"] = data[first]
        if first < len(golden):
            detail["expected_byte"] = golden[first]
    return detail


def _prefix_checks(
    prefix: str,
    record: dict,
    detail: dict,
    cycles: int,
    profile_record: dict | None,
    profile_detail: dict | None,
) -> list[dict]:
    checks: list[dict] = []

    def add(name: str, expected, observed, ok: bool = None) -> None:
        checks.append(
            {
                "check": name,
                "expected": expected,
                "observed": observed,
                "ok": (expected == observed) if ok is None else ok,
            }
        )

    add(
        f"{prefix}.uart_nonzero",
        "> 0 bytes",
        detail["bytes"],
        detail["bytes"] > 0,
    )
    add(
        f"{prefix}.uart_prefix",
        "golden prefix",
        {
            "match": detail["match"],
            "first_mismatch": detail["first_mismatch"],
            "observed_byte": detail["observed_byte"],
            "expected_byte": detail["expected_byte"],
        },
        detail["match"],
    )
    add(
        f"{prefix}.uart_within_golden",
        detail["golden_bytes"],
        detail["bytes"],
        detail["bytes"] <= detail["golden_bytes"],
    )
    add(
        f"{prefix}.uart_sha_recomputed",
        detail["sha256"],
        sha256_bytes(bytes.fromhex(detail["observed_hex"])),
    )
    add(
        f"{prefix}.cycles",
        cycles,
        record.get("cycles"),
        record.get("cycles") == cycles or record.get("timed_out"),
    )
    add(f"{prefix}.no_trap", None, record.get("trap"), record.get("trap") is None)
    if profile_record is not None and profile_detail is not None:
        add(
            f"{prefix}.profile_uart_prefix",
            "golden prefix",
            {
                "match": profile_detail["match"],
                "first_mismatch": profile_detail["first_mismatch"],
            },
            profile_detail["match"],
        )
    return checks


def _run_full(
    workspace: Path,
    script: Path,
    image: Path,
    verilator: Path,
    gsim: Path,
    binary: Path,
    model_dir: Path,
    rounds: int,
    cpus: str,
    out_dir: Path,
    rss_log: Path,
    lock: Path,
    log_path: Path,
    timeout: float | None,
) -> dict:
    if rounds == 1:
        return stage1._run_one(
            workspace,
            script,
            "prototype",
            image,
            binary,
            model_dir,
            out_dir / "run",
            out_dir / "run" / "run.json",
            rss_log,
            lock,
            log_path,
            timeout,
        )
    return stage1._run_ab(
        workspace,
        script,
        image,
        verilator,
        gsim,
        binary,
        model_dir,
        rounds,
        cpus,
        out_dir / "ab",
        rss_log,
        lock,
        log_path,
        timeout,
    )


def _full_result(
    doc: dict,
    workspace: Path,
    out_dir: Path,
    rounds: int,
    ab_or_run: dict,
    rss_log: Path,
    profile_binary: Path,
    profile_model_dir: Path,
    profile_run_json: Path | None,
    profile_rss_log: Path | None,
    profile_label: str,
) -> None:
    if rounds == 1:
        payload = load_json(out_dir / "run" / "run.json")
        rss = stage1.read_rss_log(rss_log)
        doc["runs"] = [
            stage1._run_view(record, rss[index] if index < len(rss) else None)
            for index, record in enumerate(payload["runs"])
        ]
        doc["ab"] = None
        first = doc["runs"][0] if doc["runs"] else {}
        doc["wall_s"] = first.get("wall_s")
    else:
        payload = load_json(out_dir / "ab" / "results.json")
        candidates = payload["candidates"]
        rss = stage1.read_rss_log(rss_log)
        proto_runs = candidates["prototype"]["runs"]
        doc["runs"] = [
            stage1._run_view(record, rss[index] if index < len(rss) else None)
            for index, record in enumerate(proto_runs)
        ]
        ab = {
            "dir": str(out_dir / "ab"),
            "results_json": str(out_dir / "ab" / "results.json"),
            "report_md": str(out_dir / "ab" / "report.md"),
            "checks_passed": payload.get("checks", {}).get("passed"),
            "candidates": {},
        }
        for name, candidate in candidates.items():
            summary = candidate.get("summary", {})
            ab["candidates"][name] = {
                "wall_s": summary.get("wall_s"),
                "user_s": summary.get("user_s"),
                "sys_s": summary.get("sys_s"),
                "cycles": summary.get("cycles"),
                "runs": [
                    stage1._run_view(record) for record in candidate.get("runs", [])
                ],
            }
        doc["ab"] = ab
        wall = ab["candidates"]["prototype"]["wall_s"]
        doc["wall_s"] = wall["median"] if wall else None
        baseline = ab["candidates"].get("baseline", {}).get("wall_s", {})
        gsim = ab["candidates"].get("gsim", {}).get("wall_s", {})
        doc["verilator_wall_s"] = baseline.get("median") if baseline else None
        doc["gsim_wall_s"] = gsim.get("median") if gsim else None
        doc["verilator_wall_source"] = "live interleaved A/B"
        if doc["wall_s"] and doc["verilator_wall_s"]:
            doc["speedup_vs_verilator"] = (
                doc["verilator_wall_s"] / doc["wall_s"]
            )
        if doc["wall_s"] and doc["gsim_wall_s"]:
            doc["speedup_vs_gsim"] = doc["gsim_wall_s"] / doc["wall_s"]

    if profile_run_json is not None and profile_rss_log is not None:
        profile_payload = load_json(profile_run_json)
        profile_record = profile_payload["runs"][0]
        profile_rss = stage1.read_rss_log(profile_rss_log)
        doc["profile_run"] = stage1._run_view(
            profile_record, profile_rss[0] if profile_rss else None
        )
        doc["profile_build"] = {
            "model_dir": str(profile_model_dir),
            "binary": str(profile_binary),
            "model": _model_source(profile_model_dir),
            "text_bytes": _text_bytes(profile_binary),
        }
        doc["metrics"] = _profile_metrics(profile_record, GOLDEN["cycles"]) or {}
    else:
        doc["profile_run"] = None
        doc["profile_build"] = {}
        doc["metrics"] = {}
    doc["rss_kb"] = max(
        (run.get("rss_kb") or 0 for run in doc["runs"]),
        default=0,
    )
    if doc["rss_kb"] == 0:
        doc["rss_kb"] = None

    checks: list[dict] = []
    for index, run in enumerate(doc["runs"]):
        checks.extend(stage1.check_record(f"run{index + 1}", run))
    if doc.get("profile_run"):
        checks.extend(stage1.check_record("profile", doc["profile_run"]))
    if doc.get("ab"):
        if doc["ab"].get("checks_passed") is not True:
            checks.append(
                {
                    "check": "ab.checks_passed",
                    "expected": True,
                    "observed": doc["ab"].get("checks_passed"),
                    "ok": False,
                }
            )
        for name in ("baseline", "gsim"):
            candidate = doc["ab"]["candidates"].get(name) or {}
            for index, run in enumerate(candidate.get("runs") or []):
                checks.extend(
                    stage1.check_record(f"ab.{name}.run{index + 1}", run)
                )
    if doc.get("profile_run") and not doc["metrics"]:
        checks.append(
            {
                "check": "metrics.present",
                "expected": True,
                "observed": False,
                "ok": False,
            }
        )
    doc["checks"] = checks
    doc["mismatches"] = [item for item in checks if not item["ok"]]
    doc["status"] = "PASS" if not doc["mismatches"] else "FAIL"


def _prefix_result(
    doc: dict,
    out_dir: Path,
    record_payload: dict,
    uart_path: Path,
    golden: bytes,
    cycles: int,
    rss_log: Path,
    profile_record_payload: dict | None,
    profile_uart_path: Path | None,
) -> None:
    record = record_payload["runs"][0]
    rss = stage1.read_rss_log(rss_log)
    view = stage1._run_view(record, rss[0] if rss else None)
    data = uart_path.read_bytes() if uart_path.is_file() else b""
    detail = compare_prefix(data, golden)
    view["uart_sha256"] = detail["sha256"]
    view["uart_bytes"] = detail["bytes"]
    view["uart_checksum"] = detail["checksum"]
    view["uart_path"] = str(uart_path)
    view["uart_stream"] = "uart-out"
    doc["runs"] = [view]
    doc["run"] = view
    doc["wall_s"] = view.get("wall_s")
    doc["prefix"] = detail

    profile_record = None
    profile_detail = None
    profile_attempted = (
        profile_record_payload is not None and profile_uart_path is not None
    )
    if profile_attempted:
        profile_record = profile_record_payload["runs"][0]
        profile_data = (
            profile_uart_path.read_bytes() if profile_uart_path.is_file() else b""
        )
        profile_detail = compare_prefix(profile_data, golden)
        doc["profile_prefix"] = profile_detail
        doc["profile_run"] = stage1._run_view(profile_record)
        doc["metrics"] = (
            _profile_metrics(profile_record, cycles) or {}
        )
    else:
        doc["metrics"] = {}

    rss_values = [view.get("rss_kb")]
    if doc.get("profile_run"):
        rss_values.append(doc["profile_run"].get("rss_kb"))
    rss_values = [value for value in rss_values if value]
    doc["rss_kb"] = max(rss_values) if rss_values else None

    if profile_attempted and not doc["metrics"]:
        doc["profile_metrics_missing"] = True
    checks = _prefix_checks(
        "prefix", record, detail, cycles, profile_record, profile_detail
    )
    doc["checks"] = checks
    doc["mismatches"] = [item for item in checks if not item["ok"]]
    doc["status"] = "PASS" if not doc["mismatches"] else "FAIL"


def _mode_base_doc(args, mode: str, out_dir: Path, image: Path) -> dict:
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "created": utc_now(),
        "label": args.label or out_dir.parent.name,
        "mode": mode,
        "workspace": str(args.workspace.resolve()),
        "out_dir": str(out_dir),
        "image": {
            "path": str(image),
            "sha256": sha256_file(image),
            "bytes": image.stat().st_size,
        },
        "input": {},
        "codegen": {},
        "options": {
            "cap": args.cap,
            "groups": args.groups,
            "rounds": args.rounds,
            "prefix_cycles": args.prefix_cycles,
            "cpu": args.cpu,
            "lock": str(args.lock),
            "timeout_s": args.timeout,
        },
        "golden": dict(GOLDEN),
        "status": "FAIL",
        "error": None,
        "checks": [],
        "mismatches": [],
        "steps": {},
        "ir": {},
        "metrics": {},
        "model": {},
        "build": {},
        "profile_build": {},
        "runs": [],
        "ab": None,
        "prefix": None,
        "profile_metrics_missing": None,
        "rss_kb": None,
    }


def _finish_mode(doc: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(doc, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "report.md").write_text(mode_report(doc), encoding="utf-8")


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def mode_report(doc: dict) -> str:
    metrics = doc.get("metrics") or {}
    ir = doc.get("ir") or {}
    build = doc.get("build") or {}
    model = doc.get("model") or {}
    runs = doc.get("runs") or []
    first = runs[0] if runs else {}
    lines = [
        f"# Stage 2 result: {doc.get('label')} [{doc.get('mode')}]",
        "",
        f"- status: **{doc.get('status')}**",
        f"- created: {doc.get('created')}",
        f"- input: `{(doc.get('input') or {}).get('path')}` "
        f"({(doc.get('input') or {}).get('kind')})",
        f"- codegen: `{(doc.get('codegen') or {}).get('module')}` "
        f"cap={doc.get('options', {}).get('cap')} "
        f"groups={doc.get('codegen', {}).get('groups')}",
        f"- wall: {_fmt(doc.get('wall_s'))} s",
        f"- cycles: {_fmt(first.get('cycles'))}",
        f"- uart: {_fmt(first.get('uart_bytes'))} B, "
        f"sha256 {first.get('uart_sha256') or '-'}",
        f"- uart checksum: {first.get('uart_checksum') or '-'}",
        f"- halt: pc {first.get('halt_pc_hex') or '-'}, "
        f"code {_fmt(first.get('halt_code'))}",
        f"- IR: F={ir.get('F')} M={ir.get('M')} C={ir.get('C')} "
        f"groups={ir.get('groups')}",
        f"- A: {_fmt(metrics.get('A'), 0)} ops/cycle; "
        f"G: {_fmt(metrics.get('G_checked_per_cycle'), 0)} checked / "
        f"{_fmt(metrics.get('G_active_per_cycle'), 0)} active per cycle",
        f"- model source: {model.get('source_bytes')} B; "
        f".text: {build.get('text_bytes')} B; "
        f"max RSS: {doc.get('rss_kb')} KiB",
        "",
    ]
    if doc.get("prefix"):
        prefix = doc["prefix"]
        lines += [
            "## Prefix",
            "",
            f"- bytes: {prefix['bytes']} / {prefix['golden_bytes']} golden",
            f"- sha256: {prefix['sha256']}",
            f"- checksum: {prefix['checksum']}",
            f"- match: {prefix['match']}",
            f"- first mismatch: {prefix['first_mismatch']}",
            "",
        ]
        if prefix["first_mismatch"] is not None:
            index = prefix["first_mismatch"]
            lines += [
                "```",
                f"offset       {index}",
                f"observed     {prefix['observed_byte']}",
                f"expected     {prefix['expected_byte']}",
                f"observed_hex {prefix['observed_hex']}",
                f"expected_hex {prefix['expected_prefix_hex']}",
                "```",
                "",
            ]
    for name in ("verilator_wall_s", "gsim_wall_s", "speedup_vs_verilator"):
        if doc.get(name) is not None:
            lines.append(f"- {name}: {_fmt(doc.get(name))}")
    if doc.get("ab"):
        lines.append("")
        lines.append("### A/B")
        lines.append("")
        lines.append(
            "| simulator | runs | wall median s | wall min/max s | cycles | "
            "uart sha256 |"
        )
        lines.append("|---|---:|---:|---:|---:|---|")
        for name, candidate in doc["ab"]["candidates"].items():
            wall = candidate.get("wall_s") or {}
            cand_runs = candidate.get("runs") or []
            lines.append(
                f"| {name} | {len(cand_runs)} | {_fmt(wall.get('median'))} | "
                f"{_fmt(wall.get('min'))}/{_fmt(wall.get('max'))} | "
                f"{_fmt((cand_runs[0].get('cycles') if cand_runs else None))} | "
                f"{(cand_runs[0].get('uart_sha256') or '-')[:16] if cand_runs else '-'} |"
            )
    if doc.get("mismatches"):
        lines += ["", "## Mismatches", ""]
        for item in doc["mismatches"]:
            lines.append(
                f"- `{item['check']}` expected `{item['expected']}` "
                f"observed `{item['observed']}`"
            )
    if doc.get("error"):
        lines += ["", "## Error", "", str(doc["error"])]
    return "\n".join(lines) + "\n"


def _aggregate(status: str, docs: dict[str, dict], args, image: Path, extra: dict) -> dict:
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "created": utc_now(),
        "label": args.label or Path(args.out).resolve().name,
        "workspace": str(args.workspace.resolve()),
        "out_dir": str(Path(args.out).resolve()),
        "image": {
            "path": str(image),
            "sha256": sha256_file(image),
            "bytes": image.stat().st_size,
        },
        "input": extra.get("input", {}),
        "codegen": extra.get("codegen", {}),
        "golden": dict(GOLDEN),
        "modes": docs,
        "status": status,
        "error": extra.get("error"),
    }


def aggregate_report(aggregate: dict) -> str:
    lines = [
        f"# Stage 2 aggregate: {aggregate.get('label')}",
        "",
        f"- status: **{aggregate.get('status')}**",
        f"- created: {aggregate.get('created')}",
        f"- input: `{(aggregate.get('input') or {}).get('path')}` "
        f"({(aggregate.get('input') or {}).get('kind')})",
        f"- codegen: `{(aggregate.get('codegen') or {}).get('module')}`",
        f"- image: `{(aggregate.get('image') or {}).get('path')}`",
        "",
        "| mode | status | wall s | cycles | uart B | uart sha256 | "
        "checksum | halt pc | halt code | F | M | C | A | G checked | .text B | "
        "model src B | RSS KiB |",
        "|---|---|---:|---:|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode, doc in (aggregate.get("modes") or {}).items():
        ir = doc.get("ir") or {}
        metrics = doc.get("metrics") or {}
        build = doc.get("build") or {}
        model = doc.get("model") or {}
        runs = doc.get("runs") or []
        first = runs[0] if runs else {}
        lines.append(
            f"| {mode} | {doc.get('status')} | {_fmt(doc.get('wall_s'))} | "
            f"{_fmt(first.get('cycles'))} | {_fmt(first.get('uart_bytes'))} | "
            f"{(first.get('uart_sha256') or '-')[:16]} | "
            f"{first.get('uart_checksum') or '-'} | "
            f"{first.get('halt_pc_hex') or '-'} | "
            f"{_fmt(first.get('halt_code'))} | "
            f"{_fmt(ir.get('F'))} | {_fmt(ir.get('M'))} | "
            f"{_fmt(ir.get('C'))} | {_fmt(metrics.get('A'), 0)} | "
            f"{_fmt(metrics.get('G_checked_per_cycle'), 0)} | "
            f"{_fmt(build.get('text_bytes'))} | "
            f"{_fmt(model.get('source_bytes'))} | {_fmt(doc.get('rss_kb'))} |"
        )
    if aggregate.get("error"):
        lines += ["", "## Error", "", str(aggregate["error"])]
    return "\n".join(lines) + "\n"


def _finish_aggregate(aggregate: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(aggregate, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "report.md").write_text(aggregate_report(aggregate), encoding="utf-8")


def _pending(args, image: Path, mode_dirs: dict[str, Path], reason: str) -> int:
    docs = {}
    for mode, mode_dir in mode_dirs.items():
        doc = _mode_base_doc(args, mode, mode_dir, image)
        doc["status"] = "PENDING"
        doc["error"] = reason
        doc["checks"] = [
            {
                "check": "codegen.module_present",
                "expected": True,
                "observed": False,
                "ok": False,
            }
        ]
        doc["mismatches"] = list(doc["checks"])
        _finish_mode(doc, mode_dir)
        docs[mode] = doc
    aggregate = _aggregate("PENDING", docs, args, image, {"error": reason})
    _finish_aggregate(aggregate, Path(args.out).resolve())
    print(f"status: PENDING ({reason})")
    print(f"json:   {Path(args.out).resolve() / 'results.json'}")
    print(f"report: {Path(args.out).resolve() / 'report.md'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "--rss-exec":
        return stage1.rss_exec(argv[1:])

    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--eir", type=Path, default=None)
    source.add_argument("--ir", type=Path, default=None)
    parser.add_argument("--groups", default="auto")
    parser.add_argument("--cap", type=int, default=35)
    parser.add_argument("--codegen-module", default=None)
    parser.add_argument("--codegen-arg", action="append", default=[])
    parser.add_argument("--mode", choices=PREFIX_MODES, default="full")
    parser.add_argument("--prefix-cycles", type=int, default=200000)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--label", default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--reuse-model", action="store_true")
    parser.add_argument("--no-profile", action="store_true")
    parser.add_argument("--image", type=Path, default=stage1.DEFAULT_IMAGE)
    parser.add_argument("--verilator-bin", type=Path, default=stage1.DEFAULT_VERILATOR)
    parser.add_argument("--gsim-bin", type=Path, default=stage1.DEFAULT_GSIM)
    parser.add_argument("--golden-uart", type=Path, default=DEFAULT_GOLDEN_UART)
    parser.add_argument("--lock", type=Path, default=stage1.DEFAULT_LOCK)
    parser.add_argument("--cpu", default="2")
    parser.add_argument("--timeout", type=float, default=stage1.DEFAULT_RUN_TIMEOUT_S)
    args = parser.parse_args(argv)

    if args.cap < 1:
        parser.error("--cap must be >= 1")
    if args.prefix_cycles < 1:
        parser.error("--prefix-cycles must be >= 1")
    if args.rounds < 1:
        parser.error("--rounds must be >= 1")

    workspace = (
        args.workspace.resolve()
        if args.workspace is not None
        else Path(__file__).resolve().parent.parent
    )
    args.workspace = workspace
    if not (workspace / "bench" / "npc_main.cpp").is_file():
        parser.error(f"--workspace {workspace} has no bench/npc_main.cpp")
    image = args.image.resolve()
    if not image.is_file():
        parser.error(f"--image {image} does not exist")
    if not args.lock.parent.is_dir():
        parser.error(f"--lock parent {args.lock.parent} does not exist")

    eir_path = args.eir.resolve() if args.eir is not None else None
    ir_path = args.ir.resolve() if args.ir is not None else None
    source_path = eir_path or ir_path
    if not source_path.is_file():
        parser.error(f"input {source_path} does not exist")
    if eir_path is not None:
        probe = load_json(eir_path)
        if probe.get("format") != EIR_FORMAT:
            parser.error(f"{eir_path}: not a {EIR_FORMAT} file")
        if probe.get("version") != 1:
            parser.error(f"{eir_path}: unsupported EIR version {probe.get('version')}")
    else:
        probe = load_json(ir_path)
        if probe.get("format") != "gsim-sv-ir" or probe.get("version") != 1:
            parser.error(f"{ir_path}: not a gsim-sv-ir version 1 file")

    module = args.codegen_module
    if module is None:
        module = DEFAULT_EIR_MODULE if eir_path is not None else DEFAULT_V1_MODULE
    module_path = _module_path(workspace, module)
    groups_arg = None
    groups_path = None
    if eir_path is not None:
        if args.groups == "auto":
            groups_arg = "auto"
        else:
            groups_path = Path(args.groups).resolve()
            if not groups_path.is_file():
                parser.error(f"--groups {groups_path} does not exist")
            groups_arg = str(groups_path)

    out_dir = args.out.resolve()
    modes = ["prefix", "full"] if args.mode == "both" else [args.mode]
    mode_dirs = {mode: out_dir / mode for mode in modes}

    if "full" in modes and args.rounds >= 2:
        for path in (args.verilator_bin, args.gsim_bin):
            if not path.is_file():
                parser.error(f"missing A/B binary: {path}")

    if not module_path.is_file():
        reason = f"codegen module {module} not found yet ({module_path})"
        return _pending(args, image, mode_dirs, reason)

    golden_path = args.golden_uart.resolve()
    if not golden_path.is_file():
        parser.error(f"--golden-uart {golden_path} does not exist")
    golden = golden_path.read_bytes()
    golden_sha = sha256_bytes(golden)
    golden_ok = (
        golden_sha == GOLDEN["uart_sha256"] and len(golden) == GOLDEN["uart_bytes"]
    )

    input_sha = sha256_file(source_path)
    groups_sha = sha256_file(groups_path) if groups_path is not None else "auto"
    stamp_base = {
        "input_sha256": input_sha,
        "groups_sha256": groups_sha,
        "cap": args.cap,
        "module": module,
        "extra": list(args.codegen_arg),
    }
    normal_payload = {**stamp_base, "profile": False}
    profile_payload = {**stamp_base, "profile": True}

    model_dir = out_dir / "model"
    binary = out_dir / "npc"
    profile_model_dir = out_dir / "profile" / "model"
    profile_binary = out_dir / "profile" / "npc_profile"
    script = Path(__file__).resolve()
    lock = args.lock

    input_doc = {
        "kind": "eir" if eir_path is not None else "v1",
        "path": str(source_path),
        "sha256": input_sha,
        "bytes": source_path.stat().st_size,
    }
    codegen_doc = {
        "module": module,
        "module_path": str(module_path),
        "cap": args.cap,
        "groups": groups_arg or "builtin",
        "groups_sha256": groups_sha if groups_path is not None else None,
        "extra_args": list(args.codegen_arg),
    }

    docs: dict[str, dict] = {}
    aggregate_status = "PASS"
    aggregate_error = None
    image_sha = sha256_file(image)

    try:
        if eir_path is not None:
            ir_metrics = eir_metrics(eir_path, groups_path)
        else:
            ir_metrics = v1_metrics(workspace, ir_path, args.cap)
    except (OSError, ValueError, KeyError) as error:
        aggregate_error = f"metrics: {type(error).__name__}: {error}"
        for mode, mode_dir in mode_dirs.items():
            doc = _mode_base_doc(args, mode, mode_dir, image)
            doc["input"] = input_doc
            doc["codegen"] = codegen_doc
            doc["error"] = aggregate_error
            doc["status"] = "FAIL"
            _finish_mode(doc, mode_dir)
            docs[mode] = doc
        aggregate = _aggregate(
            "FAIL",
            docs,
            args,
            image,
            {"input": input_doc, "codegen": codegen_doc, "error": aggregate_error},
        )
        _finish_aggregate(aggregate, out_dir)
        print(f"status: FAIL ({aggregate_error})")
        return 1

    try:
        normal_reused = args.reuse_model and _stamp_matches(model_dir, normal_payload)
        build_steps: dict[str, dict] = {}
        if not normal_reused:
            build_steps["codegen"] = _codegen(
                workspace,
                eir_path,
                ir_path,
                module,
                groups_arg,
                args.cap,
                model_dir,
                False,
                args.codegen_arg,
                lock,
                out_dir / "logs" / "codegen.log",
                args.timeout,
            )
            _write_stamp(model_dir, normal_payload)
        binary_reused = normal_reused and stage1._up_to_date(
            binary,
            [
                model_dir / "model.cpp",
                model_dir / "model.h",
                workspace / "bench" / "npc_main.cpp",
            ],
        )
        if not binary_reused:
            build_steps["compile"] = _compile(
                workspace,
                model_dir,
                binary,
                False,
                lock,
                out_dir / "logs" / "compile.log",
                args.timeout,
            )

        profile_reused = False
        if not args.no_profile:
            profile_reused = args.reuse_model and _stamp_matches(
                profile_model_dir, profile_payload
            )
            if not profile_reused:
                build_steps["profile_codegen"] = _codegen(
                    workspace,
                    eir_path,
                    ir_path,
                    module,
                    groups_arg,
                    args.cap,
                    profile_model_dir,
                    True,
                    args.codegen_arg,
                    lock,
                    out_dir / "logs" / "profile_codegen.log",
                    args.timeout,
                )
                _write_stamp(profile_model_dir, profile_payload)
            profile_binary_reused = profile_reused and stage1._up_to_date(
                profile_binary,
                [
                    profile_model_dir / "model.cpp",
                    profile_model_dir / "model.h",
                    workspace / "bench" / "npc_main.cpp",
                ],
            )
            if not profile_binary_reused:
                build_steps["profile_compile"] = _compile(
                    workspace,
                    profile_model_dir,
                    profile_binary,
                    True,
                    lock,
                    out_dir / "logs" / "profile_compile.log",
                    args.timeout,
                )

        model_doc = _model_source(model_dir)
        build_doc = {
            "binary": str(binary),
            "binary_sha256": sha256_file(binary),
            "text_bytes": _text_bytes(binary),
            "compiler": os.environ.get("CXX", "g++"),
            "flags": "-O3 -std=c++17",
            "compile_wall_s": (build_steps.get("compile") or {}).get("wall_s"),
        }

        for mode in modes:
            mode_dir = mode_dirs[mode]
            doc = _mode_base_doc(args, mode, mode_dir, image)
            doc["input"] = input_doc
            doc["codegen"] = codegen_doc
            doc["ir"] = ir_metrics
            doc["model"] = model_doc
            doc["build"] = build_doc
            doc["steps"] = build_steps
            doc["golden"]["uart_file"] = str(golden_path)
            doc["golden"]["uart_file_sha256"] = golden_sha
            doc["golden"]["uart_file_ok"] = golden_ok
            try:
                if not golden_ok:
                    raise stage1.StepError(
                        f"golden uart {golden_path} sha {golden_sha} "
                        f"does not match {GOLDEN['uart_sha256']}"
                    )
                if mode == "prefix":
                    prefix_dir = mode_dir
                    prefix_uart = prefix_dir / "uart.prefix.bin"
                    rss_log = prefix_dir / "logs" / "rss.log"
                    stage1.prepare_rss_log(rss_log)
                    step = _run_prefix(
                        workspace,
                        script,
                        image,
                        binary,
                        model_dir,
                        args.prefix_cycles,
                        prefix_uart,
                        prefix_dir / "run",
                        prefix_dir / "run" / "run.json",
                        rss_log,
                        lock,
                        prefix_dir / "logs" / "run.log",
                        args.timeout,
                    )
                    doc["steps"]["run"] = step
                    profile_payload_run = None
                    profile_uart = None
                    if not args.no_profile:
                        profile_prefix_uart = prefix_dir / "uart.profile.prefix.bin"
                        profile_rss_log = prefix_dir / "logs" / "profile_rss.log"
                        stage1.prepare_rss_log(profile_rss_log)
                        doc["steps"]["profile_run"] = _run_prefix(
                            workspace,
                            script,
                            image,
                            profile_binary,
                            profile_model_dir,
                            args.prefix_cycles,
                            profile_prefix_uart,
                            prefix_dir / "profile" / "run",
                            prefix_dir / "profile" / "run" / "run.json",
                            profile_rss_log,
                            lock,
                            prefix_dir / "logs" / "profile_run.log",
                            args.timeout,
                        )
                        profile_payload_run = load_json(
                            prefix_dir / "profile" / "run" / "run.json"
                        )
                        profile_uart = profile_prefix_uart
                    _prefix_result(
                        doc,
                        prefix_dir,
                        load_json(prefix_dir / "run" / "run.json"),
                        prefix_uart,
                        golden,
                        args.prefix_cycles,
                        rss_log,
                        profile_payload_run,
                        profile_uart,
                    )
                else:
                    rss_log = mode_dir / "logs" / "rss.log"
                    stage1.prepare_rss_log(rss_log)
                    ab_step = _run_full(
                        workspace,
                        script,
                        image,
                        args.verilator_bin.resolve(),
                        args.gsim_bin.resolve(),
                        binary,
                        model_dir,
                        args.rounds,
                        args.cpu,
                        mode_dir,
                        rss_log,
                        lock,
                        mode_dir / "logs" / "run.log",
                        args.timeout,
                    )
                    doc["steps"]["run"] = ab_step
                    profile_run_json = mode_dir / "profile" / "run" / "run.json"
                    profile_rss_log = mode_dir / "logs" / "profile_rss.log"
                    if not args.no_profile:
                        stage1.prepare_rss_log(profile_rss_log)
                        doc["steps"]["profile_run"] = stage1._run_one(
                            workspace,
                            script,
                            "prototype_profile",
                            image,
                            profile_binary,
                            profile_model_dir,
                            mode_dir / "profile" / "run",
                            profile_run_json,
                            profile_rss_log,
                            lock,
                            mode_dir / "logs" / "profile_run.log",
                            args.timeout,
                        )
                    else:
                        profile_run_json = None
                        profile_rss_log = None
                    _full_result(
                        doc,
                        workspace,
                        mode_dir,
                        args.rounds,
                        ab_step,
                        rss_log,
                        profile_binary,
                        profile_model_dir,
                        profile_run_json,
                        profile_rss_log,
                        "prototype_profile",
                    )
            except stage1.LowMemoryError as error:
                doc["status"] = "FAIL"
                doc["error"] = str(error)
                doc["mismatches"] = [
                    {
                        "check": "memory.available",
                        "expected": f">= {stage1.MIN_AVAILABLE_GIB} GiB",
                        "observed": stage1.available_gib(),
                        "ok": False,
                    }
                ]
            except stage1.StepError as error:
                doc["status"] = "FAIL"
                doc["error"] = str(error)
                if error.record:
                    doc["steps"]["failed"] = error.record
            _finish_mode(doc, mode_dir)
            docs[mode] = doc
            if doc["status"] != "PASS":
                aggregate_status = "FAIL"
    except stage1.LowMemoryError as error:
        aggregate_status = "FAIL"
        aggregate_error = str(error)
        for mode in modes:
            doc = _mode_base_doc(args, mode, mode_dirs[mode], image)
            doc["input"] = input_doc
            doc["codegen"] = codegen_doc
            doc["ir"] = ir_metrics
            doc["status"] = "FAIL"
            doc["error"] = aggregate_error
            _finish_mode(doc, mode_dirs[mode])
            docs[mode] = doc
    except stage1.StepError as error:
        aggregate_status = "FAIL"
        aggregate_error = str(error)
        for mode in modes:
            doc = _mode_base_doc(args, mode, mode_dirs[mode], image)
            doc["input"] = input_doc
            doc["codegen"] = codegen_doc
            doc["ir"] = ir_metrics
            doc["status"] = "FAIL"
            doc["error"] = aggregate_error
            if error.record:
                doc["steps"]["failed"] = error.record
            _finish_mode(doc, mode_dirs[mode])
            docs[mode] = doc
    except (OSError, ValueError, KeyError) as error:
        aggregate_status = "FAIL"
        aggregate_error = f"{type(error).__name__}: {error}"
        for mode in modes:
            doc = _mode_base_doc(args, mode, mode_dirs[mode], image)
            doc["input"] = input_doc
            doc["codegen"] = codegen_doc
            doc["ir"] = ir_metrics
            doc["status"] = "FAIL"
            doc["error"] = aggregate_error
            _finish_mode(doc, mode_dirs[mode])
            docs[mode] = doc

    aggregate = _aggregate(
        aggregate_status,
        docs,
        args,
        image,
        {
            "input": input_doc,
            "codegen": codegen_doc,
            "error": aggregate_error,
        },
    )
    _finish_aggregate(aggregate, out_dir)
    print(aggregate_report(aggregate))
    print(f"status: {aggregate_status}")
    print(f"json:   {out_dir / 'results.json'}")
    print(f"report: {out_dir / 'report.md'}")
    return 0 if aggregate_status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
