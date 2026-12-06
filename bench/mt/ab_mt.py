#!/usr/bin/env python3
"""Fair interleaved A/B of the MT prototype against Verilator MT.

Every point is run once per round in a fixed order, one simulator at a time,
inside ``flock /home/abc/gsim-probe/bench.lock`` and ``taskset`` on the core
set of its thread count.  Wall/user/sys come from timestamps taken after the
bench lock is acquired; RSS is ``wait4 ru_maxrss``.  A golden mismatch stops
the run and records the first differing field.

Examples::

    python3 bench/mt/ab_mt.py --rounds 2 --cycles 200000
    python3 bench/mt/ab_mt.py --rounds 3
    python3 bench/mt/ab_mt.py --rounds 3 \
        --proto 1=out/mt/npc_t1 --proto 2=/path/npc_t2 \
        --proto-model 1=out/mt/model_t1 --proto-model 2=/path/model_t2
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

import common as mt


class RunStopped(Exception):
    def __init__(self, status: str, reason: str, detail: dict | None = None):
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.detail = detail or {}


def fmt(value, digits: int = 3) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}"


def wall_stats(values: list[float]) -> dict:
    vals = [value for value in values if value is not None]
    if not vals:
        return {"median": None, "min": None, "max": None}
    return {
        "median": statistics.median(vals),
        "min": min(vals),
        "max": max(vals),
    }


def spread_pct(values: list[float]) -> float | None:
    vals = [value for value in values if value is not None]
    if len(vals) < 2:
        return None
    median = statistics.median(vals)
    if median == 0:
        return None
    return (max(vals) - min(vals)) / median * 100.0



def parse_points(items: list[str], default_tag: str) -> list[tuple[str, int, str]]:
    result = []
    for item in items:
        lhs, sep, value = item.partition("=")
        if not sep or not value:
            raise SystemExit(f"expected [TAG:]T=PATH, got {item!r}")
        tag = default_tag
        if ":" in lhs:
            tag, _, lhs = lhs.partition(":")
        result.append((tag, int(lhs), value))
    return result


def read_meta(path: Path) -> dict:
    data = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            data[key] = value
    return data


def compiler_from_meta(binary_sha: str | None, meta_dir: Path) -> tuple:
    if binary_sha is None or not meta_dir.is_dir():
        return None, None, None, None
    for meta in sorted(meta_dir.glob("*.build.meta")):
        data = read_meta(meta)
        if data.get("binary_sha256") == binary_sha and data.get("cxx"):
            return data["cxx"], data.get("cxx_version"), str(meta), data
    return None, None, None, None


def p7_source(data: dict | None) -> str | None:
    if not data:
        return None
    parts = [str(data.get(key, "")) for key in ("generator", "flags", "model_flags")]
    text = " ".join(part for part in parts if part)
    return text or None


def build_points(args, cores: dict[int, str]) -> list[dict]:
    proto_items = parse_points(args.proto, "prototype") or [
        ("prototype", 1, str(mt.DEFAULT_PROTO_T1))
    ]
    verilator_items = parse_points(args.verilator, "verilator")
    if not verilator_items and args.cycles is None and not args.no_verilator:
        verilator_items = [
            ("verilator", 1, str(mt.DEFAULT_VERILATOR_T1)),
            ("verilator", 2, str(mt.DEFAULT_VERILATOR_ROOT / "t2" / "npc_t2")),
            ("verilator", 4, str(mt.DEFAULT_VERILATOR_ROOT / "t4" / "npc_t4")),
            ("verilator", 8, str(mt.DEFAULT_VERILATOR_ROOT / "t8" / "npc_t8")),
        ]
    if args.cycles is not None and verilator_items:
        raise SystemExit(
            "the Verilator NPC has no cycle limit, so --cycles is prototype-only; "
            "do not pass --verilator with --cycles"
        )
    proto_models = {
        (tag, thread): value
        for tag, thread, value in parse_points(args.proto_model, "prototype")
    }
    verilator_models = {
        (tag, thread): value
        for tag, thread, value in parse_points(args.verilator_model, "verilator")
    }
    proto_meta = {}
    for item in args.proto_meta:
        lhs, _, value = item.partition("=")
        tag = "prototype"
        if ":" in lhs:
            tag, _, lhs = lhs.partition(":")
        proto_meta[(tag, int(lhs))] = value
    proto_stats = {}
    for item in args.proto_stats:
        lhs, _, value = item.partition("=")
        tag = "prototype"
        if ":" in lhs:
            tag, _, lhs = lhs.partition(":")
        proto_stats[(tag, int(lhs))] = value
    compilers = dict(item.split("=", 1) for item in args.compiler)
    pgo_tags = set(args.pgo)
    p7_flags: dict[tuple[str, int], str] = {}
    for item in args.p7_flags:
        lhs, _, value = item.partition("=")
        tag = "prototype"
        if ":" in lhs:
            tag, _, lhs = lhs.partition(":")
        p7_flags[(tag, int(lhs))] = value
    env_all = dict(item.split("=", 1) for item in args.env)
    proto_env: dict[tuple[str, int], dict[str, str]] = {}
    for item in args.proto_env:
        lhs, _, assignment = item.partition("=")
        tag = "prototype"
        if ":" in lhs:
            tag, _, lhs = lhs.partition(":")
        key, _, value = assignment.partition("=")
        proto_env.setdefault((tag, int(lhs)), {})[key] = value

    points: list[dict] = []
    labels: set[str] = set()

    def add(point: dict) -> None:
        if point["label"] in labels:
            raise SystemExit(f"duplicate point label {point['label']}")
        labels.add(point["label"])
        if point["binary_sha256"] is None:
            raise SystemExit(f"missing simulator binary {point['binary']}")
        points.append(point)

    for tag, thread, path in proto_items:
        binary = Path(path).resolve()
        model = None
        if (tag, thread) in proto_models:
            model = Path(proto_models[(tag, thread)]).resolve()
        elif tag == "prototype" and thread == 1 and binary == mt.DEFAULT_PROTO_T1.resolve():
            model = mt.DEFAULT_PROTO_MODEL_T1
        sha = mt.sha256_file(binary) if binary.is_file() else None
        model_from_meta = None
        compiler = compilers.get(tag)
        version = None
        meta = None
        source_flags = None
        ez_meta = {}
        data = None
        if (tag, thread) in proto_meta:
            ez_path = Path(proto_meta[(tag, thread)])
            ez_meta = mt.load_meta_any(ez_path)
            if ez_meta:
                meta = str(ez_path)
                compiler = compiler or ez_meta.get("cxx") or ez_meta.get("compiler")
                version = ez_meta.get("cxx_version") or ez_meta.get("compiler_version")
                source_flags = p7_source({
                    "generator": ez_meta.get("generator", ""),
                    "flags": ez_meta.get("flags", ""),
                    "model_flags": ez_meta.get("model_flags", ""),
                })
        if compiler is None or args.build_meta_dir.is_dir():
            found, found_version, found_meta, data = compiler_from_meta(
                sha, args.build_meta_dir
            )
            version = found_version
            meta = found_meta
            source_flags = p7_source(data)
            if compiler is None:
                compiler = found
            if data and data.get("model"):
                model_from_meta = data["model"]
        if model is None and model_from_meta:
            model = Path(model_from_meta)
        if (tag, thread) in p7_flags:
            source_flags = p7_flags[(tag, thread)]
        if ez_meta:
            compiler = compilers.get(tag) or ez_meta.get("cxx") or ez_meta.get("compiler") or compiler
            source_flags = source_flags or p7_source({
                "generator": ez_meta.get("generator", ""),
                "flags": ez_meta.get("flags", ""),
                "model_flags": ez_meta.get("model_flags", ""),
            })
            if model is None and ez_meta.get("model"):
                model = Path(str(ez_meta["model"]))
            meta = str(ez_path)
        meta_blob = " ".join(
            str((ez_meta or data or {}).get(key, ""))
            for key in ("kind", "pgo", "flags", "generator", "model_flags")
        ).lower()
        meta_pgo = str(ez_meta.get("pgo", "")).lower() in ("1", "true", "yes")
        pgo = (
            tag in pgo_tags
            or tag.lower().endswith("-pgo")
            or (data is not None and str(data.get("pgo", "")).lower()
                in ("1", "true", "yes"))
            or meta_pgo
            or any(marker in meta_blob for marker in mt.PGO_MARKERS)
        )
        pgo_training = None
        meta_info = ez_meta or data or {}
        if meta_info:
            pgo_training = (
                meta_info.get("train_cycles")
                or meta_info.get("pgo_train_cycles")
                or meta_info.get("profile_dir")
            )
        stats_path = None
        if (tag, thread) in proto_stats:
            stats_path = mt.find_stats(Path(proto_stats[(tag, thread)]))
        if stats_path is None and model is not None:
            stats_path = mt.find_stats(model)
        stats = mt.load_json(stats_path) if stats_path else {}
        add(
            {
                "kind": "prototype",
                "tag": tag,
                "thread": thread,
                "label": f"{tag}-t{thread}",
                "compiler": compiler,
                "compiler_version": version,
                "build_meta": meta,
                "binary": str(binary),
                "binary_sha256": sha,
                "text": mt.text_bytes(binary) if binary.is_file() else {},
                "model_source": mt.model_source_size(model),
                "stats_path": str(stats_path) if stats_path else None,
                "decomposition": mt.extract_decomposition(stats) if stats else None,
                "source_flags": source_flags,
                "p7_ok": mt.has_p7_flags(source_flags),
                "pgo": pgo,
                "pgo_training": pgo_training,
                "meta": ez_meta or data,
                "env": {**env_all, **proto_env.get((tag, thread), {})},
                "cores": cores[thread],
            }
        )
    for tag, thread, path in verilator_items:
        binary = Path(path).resolve()
        model = (
            Path(verilator_models[(tag, thread)]).resolve()
            if (tag, thread) in verilator_models
            else None
        )
        add(
            {
                "kind": "verilator",
                "tag": tag,
                "thread": thread,
                "label": f"verilator-t{thread}",
                "compiler": "Verilator",
                "compiler_version": None,
                "build_meta": None,
                "binary": str(binary),
                "binary_sha256": mt.sha256_file(binary) if binary.is_file() else None,
                "text": mt.text_bytes(binary) if binary.is_file() else {},
                "model_source": mt.model_source_size(model),
                "stats_path": None,
                "decomposition": None,
                "source_flags": None,
                "p7_ok": None,
                "pgo": False,
                "pgo_training": None,
                "meta": None,
                "env": {},
                "cores": cores[thread],
            }
        )
    return sorted(
        points,
        key=lambda p: (p["thread"], p["kind"] != "prototype", p["tag"]),
    )


def check_golden(record: dict, ctx: dict) -> dict | None:
    fields = record["fields"]
    if ctx["cycles"] is None:
        return mt.compare_fields(fields, mt.GOLDEN)
    checks = (
        ("uart_bytes", mt.PREFIX_BYTES, fields["uart_bytes"]),
        ("uart_sha256", ctx["prefix_sha"], fields["uart_sha256"]),
        ("cycles", ctx["cycles"], fields["cycles"]),
        ("trap", None, fields["trap"]),
    )
    for field, expected, observed in checks:
        if expected != observed:
            return {"field": field, "expected": expected, "observed": observed}
    if fields["exit_code"] not in (0, 1):
        return {
            "field": "exit_code",
            "expected": [0, 1],
            "observed": fields["exit_code"],
        }
    return None


def execute(ctx: dict, point: dict, batch: int, index: int) -> dict:
    run_dir = (
        Path(ctx["out_dir"]) / f"batch-{batch}" / point["label"] / f"run{index}"
    )
    cores = [int(item) for item in point["cores"].split(",")]
    attempts: list[dict] = []
    for attempt in range(1, 4):
        busy = mt.wait_quiet(cores, ctx["idle_timeout"])
        if busy:
            raise RunStopped(
                "blocked",
                f"{point['label']}: cores {point['cores']} busy",
                {"busy": busy},
            )
        record = mt.run_once(
            ctx["lock"],
            point["cores"],
            Path(point["binary"]),
            Path(ctx["image"]),
            ctx["cycles"],
            run_dir,
            ctx["timeout"],
            point["env"],
            uart_from_stderr=point["kind"] == "verilator",
        )
        record.pop("uart", None)
        record["batch"] = batch
        record["index"] = index
        record["attempt"] = attempt
        wall = record["wall_s"]
        user = record["user_s"] or 0.0
        wall_over_user = wall / user if user > 0 else None
        user_over_wall = user / wall if wall > 0 else None
        threads = point["thread"]
        record["sanity"] = {
            "wall_over_user": wall_over_user,
            "user_over_wall": user_over_wall,
            "wall_user_ok": wall_over_user is not None and wall_over_user <= 1.15,
            "cpu_width_ok": user_over_wall is not None
            and user_over_wall <= threads + 0.15,
            "parallel_used": None if threads == 1 else (user_over_wall or 0) >= 1.0,
        }
        attempts.append(record)
        mismatch = check_golden(record, ctx)
        record["golden_ok"] = mismatch is None
        record["golden_mismatch"] = mismatch
        if mismatch is not None:
            raise RunStopped(
                "golden-mismatch",
                f"{point['label']}: first differing field {mismatch['field']}",
                {"point": point["label"], "run": record, "mismatch": mismatch,
                 "attempts": attempts},
            )
        if record["sanity"]["wall_user_ok"] and record["sanity"]["cpu_width_ok"]:
            break
        if attempt == 3:
            record["invalid"] = True
    record["attempts"] = len(attempts)
    return record


def run_rounds(
    ctx: dict,
    points: list[dict],
    round_count: int,
    batch: int,
    batches: dict[str, list[list[dict]]],
) -> None:
    for _ in range(round_count):
        for point in points:
            label = point["label"]
            while len(batches[label]) < batch:
                batches[label].append([])
            runs = batches[label][batch - 1]
            runs.append(execute(ctx, point, batch, len(runs) + 1))


def point_summary(ctx: dict, point: dict, batches: list[list[dict]]) -> dict:
    def valid(run: dict) -> bool:
        return not run.get("invalid") and not run.get("timed_out")

    if not any(batches):
        return {
            "batches": 0,
            "runs": [],
            "wall_s": wall_stats([]),
            "variance_pct": None,
            "variance_ok": False,
            "valid": False,
            "discarded_batches": [],
        }
    chosen = batches[-1]
    chosen_spread = spread_pct([run["wall_s"] for run in chosen])
    for candidate in batches:
        candidate_spread = spread_pct([run["wall_s"] for run in candidate])
        if all(valid(run) for run in candidate) and (
            chosen_spread is None or (candidate_spread or 0) <= chosen_spread
        ):
            chosen = candidate
            chosen_spread = candidate_spread
    walls = [run["wall_s"] for run in chosen if valid(run)]
    return {
        "batches": len(batches),
        "runs": chosen,
        "wall_s": wall_stats(walls),
        "variance_pct": chosen_spread,
        "variance_ok": chosen_spread is not None
        and chosen_spread <= ctx["variance"] * 100.0,
        "valid": bool(walls) and all(valid(run) for run in chosen),
        "discarded_batches": batches[:-1] if len(batches) > 1 else [],
    }


def markdown(payload: dict) -> str:
    ctx = payload["context"]
    points = payload["points"]
    by_label = {point["label"]: point for point in points}
    summaries = payload["summary"]
    published = ctx["published"]

    def wall_for(kind: str, thread: int, compiler, tag=None) -> float | None:
        values = []
        for point in points:
            summary = summaries.get(point["label"])
            if summary is None or point["kind"] != kind or point["thread"] != thread:
                continue
            if tag is not None and point["tag"] != tag:
                continue
            if tag is None and compiler is not None and point["compiler"] != compiler:
                continue
            median = summary["wall_s"]["median"]
            if median is not None:
                values.append(median)
        return statistics.median(values) if values else None

    def compiler_label(point: dict) -> str:
        name = point["compiler"] or "-"
        if point.get("pgo"):
            return f"{name} (PGO, workload-specific)"
        return name

    any_proto_t1 = wall_for("prototype", 1, None)
    any_verilator_t1 = wall_for("verilator", 1, None)

    def published_for(point) -> float | None:
        for key in (point["tag"], point["compiler"],
                    Path(point["compiler"]).name if point["compiler"] else None):
            if key and key in published:
                return published[key]
        return None

    def ratio(value, base) -> str:
        if value is None or base in (None, 0):
            return "-"
        return f"{base / value:.3f}x"

    scope = f"{ctx['cycles']} cycles" if ctx["cycles"] else "full image"
    lines = [
        "# MT fair A/B",
        "",
        f"- status: **{payload['status']}**",
        f"- created: {payload['created']}",
        f"- image: `{ctx['image']}` sha256 `{payload['image_sha256']}`",
        f"- lock: `{ctx['lock']}`; one simulator at a time",
        f"- rounds: {ctx['rounds']}; {scope}",
        "- published T=1 references: "
        + ", ".join(
            f"{name} {value:.3f} s"
            + (" (Gate)" if name == "clang++" else "")
            + (" (workload-specific)" if "pgo" in name else "")
            for name, value in published.items()
        ),
        f"- references: GSIM {ctx['gsim']:.3f} s, "
        f"Verilator T=4 {ctx['verilator_t4']:.3f} s",
        "",
        "## Verilator build verification",
        "",
        "| T | binary sha256 | declared --threads | meta sha256 | ok |",
        "|---:|---|---|---|---|",
    ]
    for check in payload["verilator_checks"]:
        lines.append(
            f"| {check['thread']} | `{(check['binary_sha256'] or '-')[:16]}` | "
            f"{check['declared']} | `{(check['meta_sha256'] or '-')[:16]}` | "
            f"{'yes' if check['ok'] else 'NO'} |"
        )
    lines += [
        "",
        "## P7 flag verification",
        "",
        "| point | source flags | lazy-pre | commit-changed | ok |",
        "|---|---|---|---|---|",
    ]
    for check in payload.get("p7_checks", []):
        flags = check["source_flags"] or ""
        lines.append(
            f"| {check['label']} | `{flags or '-'}` | "
            f"{'yes' if '--lazy-pre' in flags else 'no'} | "
            f"{'yes' if '--commit-changed' in flags else 'no'} | "
            f"{'yes' if check['ok'] else 'NO'} |"
        )
    decomp = [point for point in points if point.get("decomposition")]
    if decomp:
        lines += [
            "",
            "## Decomposition (M2 stats)",
            "",
            "| point | T | cross fields | cross pairs | classes | inbox words/pad | "
            "exchange | fetch_or/RMW | pending line | barrier ns | passes | pass hist |",
            "|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---|---|",
        ]
        for point in decomp:
            d = point["decomposition"]
            lines.append(
                f"| {point['label']} | {point['thread']} | "
                f"{d.get('cross_fields', '-')} | {d.get('cross_pairs', '-')} | "
                f"{json.dumps(d.get('cross_field_classes'), separators=(',', ':')) if d.get('cross_field_classes') else '-'} | "
                f"{d.get('inbox_words', '-')}/{d.get('inbox_pad', '-')} | "
                f"{d.get('exchange', '-')} | {d.get('fetch_or', '-')} | "
                f"{d.get('pending_line', '-')} | {d.get('barrier_ns', '-')} | "
                f"{d.get('passes', '-')} | "
                f"{json.dumps(d.get('pass_hist'), separators=(',', ':')) if d.get('pass_hist') else '-'} |"
            )
    lines += [
        "",
        "## Timing",
        "",
        "| point | compiler | T | cores | wall min | wall median | wall max | "
        "var % | user s | sys s | RSS KiB | vs V T1 | vs V same T | vs published | "
        "scaling | user/wall | wall/user | lock wait | golden |",
        "|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for point in points:
        label = point["label"]
        if label not in summaries:
            continue
        summary = summaries[label]
        wall = summary["wall_s"]
        runs = summary["runs"]
        user = wall_stats([run["user_s"] for run in runs])["median"]
        sys_ = wall_stats([run["sys_s"] for run in runs])["median"]
        rss = wall_stats([run["rss_kb"] for run in runs])["median"]
        user_wall = wall_stats([run["sanity"]["user_over_wall"] for run in runs])["median"]
        wall_user = wall_stats([run["sanity"]["wall_over_user"] for run in runs])["median"]
        lock_wait = wall_stats([run["lock_wait_s"] for run in runs])["median"]
        median = wall["median"]
        own_base = wall_for(point["kind"], 1, None, tag=point["tag"])
        if own_base is None:
            own_base = wall_for(point["kind"], 1, point["compiler"])
        same = wall_for("verilator", point["thread"], None)
        published_base = (
            published_for(point) if ctx["cycles"] is None else None
        )
        golden = "ok" if all(run["golden_ok"] for run in runs) else "MISMATCH"
        lines.append(
            f"| {label} | {compiler_label(point)} | {point['thread']} | "
            f"{point['cores']} | {fmt(wall['min'])} | {fmt(median)} | "
            f"{fmt(wall['max'])} | {fmt(summary['variance_pct'], 2)} | "
            f"{fmt(user)} | {fmt(sys_)} | {fmt(rss, 0)} | "
            f"{fmt(point['text'].get('text_bytes'), 0)} | "
            f"{fmt((point['model_source'] or {}).get('bytes'), 0)} | "
            f"{ratio(median, any_verilator_t1)} | {ratio(median, same)} | "
            f"{ratio(median, published_base)} | "
            f"{ratio(median, own_base)} | "
            f"{fmt(user_wall, 2)} | {fmt(wall_user)} | {fmt(lock_wait, 2)} | {golden} |"
        )

    lines += ["", "## Gate view", ""]
    for point in points:
        if point["kind"] != "prototype":
            continue
        summary = summaries.get(point["label"])
        if not summary or summary["wall_s"]["median"] is None:
            continue
        median = summary["wall_s"]["median"]
        compiler = compiler_label(point)
        parts = [f"{compiler} T={point['thread']}: {fmt(median)} s"]
        base = (
            wall_for("prototype", 1, None, tag=point["tag"])
            or wall_for("prototype", 1, point["compiler"])
            or any_proto_t1
        )
        if base:
            parts.append(f"{base / median:.3f}x vs same-compiler T=1")
        same = wall_for("verilator", point["thread"], None)
        if same:
            parts.append(f"{same / median:.3f}x vs Verilator T={point['thread']}")
        pub = published_for(point)
        if pub and ctx["cycles"] is None:
            parts.append(f"{pub / median:.3f}x vs published {pub:.3f} s")
        if ctx["gsim"] and ctx["cycles"] is None:
            parts.append(f"{ctx['gsim'] / median:.3f}x vs GSIM {ctx['gsim']:.3f} s")
        lines.append("- " + "; ".join(parts))
    for point in points:
        if point["kind"] != "verilator":
            continue
        summary = summaries.get(point["label"])
        if not summary or summary["wall_s"]["median"] is None:
            continue
        median = summary["wall_s"]["median"]
        parts = [f"Verilator T={point['thread']}: {fmt(median)} s"]
        for proto in points:
            if proto["kind"] != "prototype" or proto["thread"] != point["thread"]:
                continue
            proto_summary = summaries.get(proto["label"])
            proto_median = (
                proto_summary["wall_s"]["median"] if proto_summary else None
            )
            if proto_median:
                parts.append(
                    f"{median / proto_median:.3f}x vs {proto['label']} "
                    f"({compiler_label(proto)})"
                )
        lines.append("- " + "; ".join(parts))
    if ctx["cycles"] is None:
        pgo_points = [point for point in points if point.get("pgo")]
        if pgo_points:
            src = ", ".join(
                f"{point['label']} trained on {point['pgo_training']}"
                if point.get("pgo_training") else point["label"]
                for point in pgo_points
            )
            lines.append(
                "- PGO points are workload-specific (same image, 200k-cycle "
                f"training): {src}"
            )
            if not any(
                point.get("pgo") and point["kind"] == "prototype"
                and point["thread"] == 1
                for point in points
            ):
                lines.append(
                    "- no T=1 PGO point in this run; the PGO column uses the "
                    "published 2.9758 s from P6's same-day cross-validation"
                )
        pub_clang = published.get("clang++")
        if pub_clang:
            lines.append(
                f"- Gate (clang plain): T=4 <= {pub_clang:.4f}/"
                f"{mt.GATE_RATIO:.1f} = {pub_clang / mt.GATE_RATIO:.3f} s"
            )
        clang_t1 = (
            wall_for("prototype", 1, None, tag="clang")
            or wall_for("prototype", 1, "clang++")
            or any_proto_t1
        )
        if clang_t1:
            ladder = ", ".join(
                f"{ratio_value:.2f}x -> {clang_t1 / ratio_value:.3f} s"
                for ratio_value in ctx["gate_ratios"]
            )
            lines.append(
                f"- gate ladder vs measured clang T=1 ({clang_t1:.3f} s): {ladder}"
            )
        lines.append(
            f"- GSIM single-thread reference: {ctx['gsim']:.3f} s; "
            f"Verilator T=4 reference: {ctx['verilator_t4']:.3f} s"
        )

    best = ctx.get("best_t")
    pub_clang = published.get("clang++")
    pub_pgo = published.get("gcc-pgo")
    measured = {
        point["label"]: point for point in points
        if point["label"] in summaries
        and summaries[point["label"]]["wall_s"]["median"] is not None
    }

    def final_row(
        label, compiler, thread, median, lo, hi, rss, text, golden, note,
        verilator_override=None,
    ):
        vs_t1 = f"{pub_clang / median:.3f}x" if pub_clang and median else "-"
        vt = (
            verilator_override
            if verilator_override is not None
            else (mt.VERILATOR_REF.get(thread) if thread else None)
        )
        for point in points:
            if point["kind"] == "verilator" and point["thread"] == thread:
                summary = summaries.get(point["label"])
                if summary and summary["wall_s"]["median"]:
                    vt = summary["wall_s"]["median"]
        vs_v = f"{vt / median:.3f}x" if vt and median else "-"
        return (
            f"| {label} | {compiler} | {thread} | {fmt(lo)}/{fmt(median)}/{fmt(hi)} | "
            f"{vs_t1} | {vs_v} | {fmt(rss, 0)} | {fmt(text, 0)} | {golden} | {note} |"
        )

    lines += [
        "",
        "## Final table",
        "",
        "Only the M2-selected thread count is in the main table; other T>1 "
        "points are in the appendix.  `vs T=1` uses the published clang plain "
        f"{pub_clang:.4f} s; `vs V` uses the measured Verilator point at the "
        "same T or the published reference (12.76 / 9.68 / 7.01 s).",
        "",
        "| build | compiler | T | wall min/med/max s | vs T=1 | vs V same T | "
        "RSS KiB | .text B | golden | note |",
        "|---|---|---:|---|---:|---:|---:|---:|---|---|",
    ]
    if pub_clang:
        meta = mt.PUBLISHED_META["clang++"]
        lines.append(final_row(
            "frozen T=1 clang plain (published)", "clang++", 1, pub_clang,
            pub_clang, pub_clang, meta["rss_kb"], meta["text_bytes"],
            "published", "Gate baseline, P6",
        ))
    if pub_pgo:
        meta = mt.PUBLISHED_META["gcc-pgo"]
        lines.append(final_row(
            "frozen T=1 GCC PGO (published)", "g++ (PGO, workload-specific)", 1,
            pub_pgo, pub_pgo, pub_pgo, meta["rss_kb"], meta["text_bytes"],
            "published", "release alt, P6 same-day",
        ))
    for label, point in measured.items():
        if point["kind"] != "prototype":
            continue
        if point["thread"] != 1 and best is not None and point["thread"] != best:
            continue
        summary = summaries[label]
        wall = summary["wall_s"]
        runs = summary["runs"]
        lines.append(final_row(
            label, compiler_label(point), point["thread"], wall["median"],
            wall["min"], wall["max"],
            wall_stats([run["rss_kb"] for run in runs])["median"],
            point["text"].get("text_bytes"),
            "ok" if all(run["golden_ok"] for run in runs) else "MISMATCH",
            "best T" if point["thread"] == best else "",
        ))
    if best is not None:
        verilator_rows = [
            point for point in points
            if point["kind"] == "verilator" and point["thread"] == best
            and point["label"] in measured
        ]
        for point in verilator_rows:
            summary = summaries[point["label"]]
            wall = summary["wall_s"]
            runs = summary["runs"]
            lines.append(final_row(
                "Verilator", "Verilator", best, wall["median"], wall["min"],
                wall["max"], wall_stats([run["rss_kb"] for run in runs])["median"],
                point["text"].get("text_bytes"),
                "ok" if all(run["golden_ok"] for run in runs) else "MISMATCH",
                "same T",
            ))
    lines.append(final_row(
        "GSIM", "GSIM", 1, ctx["gsim"], ctx["gsim"], ctx["gsim"], None, None,
        "reference", "P6", verilator_override=ctx["verilator_t4"],
    ))

    if best is not None:
        clang_med = wall_for("prototype", best, "clang++")
        pgo_med = (
            wall_for("prototype", best, None, tag="gcc-pgo")
            or wall_for("prototype", best, "g++", tag="gcc-pgo")
        )
        lines.append("")
        if clang_med and pgo_med:
            pgo_ratio = clang_med / pgo_med
            verdict = (
                "release alternative (>=5%)"
                if pgo_ratio >= 1.05 else "not >=5%, keep clang plain"
            )
            lines.append(
                f"- GCC PGO + MT at T={best}: {fmt(pgo_med)} s vs clang+MT "
                f"{fmt(clang_med)} s = {pgo_ratio:.3f}x; {verdict}.  "
                "PGO is workload-specific."
            )
        elif pgo_med is None:
            lines.append(
                f"- GCC PGO + MT at T={best}: **not produced** (no PGO MT "
                "binary); release alt not evaluated."
            )

    if best is not None:
        others = [
            point for point in points
            if point["kind"] == "prototype" and point["thread"] > 1
            and point["thread"] != best and point["label"] in measured
        ]
        if others:
            lines += [
                "",
                f"## Appendix: other thread counts (best is T={best})",
                "",
                "| point | compiler | T | wall median | vs T=1 | RSS KiB | .text B | golden |",
                "|---|---|---:|---:|---:|---:|---:|---|",
            ]
            for point in others:
                summary = summaries[point["label"]]
                runs = summary["runs"]
                wall = summary["wall_s"]
                lines.append(
                    f"| {point['label']} | {compiler_label(point)} | "
                    f"{point['thread']} | {fmt(wall['median'])} | "
                    f"{ratio(wall['median'], pub_clang)} | "
                    f"{fmt(wall_stats([run['rss_kb'] for run in runs])['median'], 0)} | "
                    f"{fmt(point['text'].get('text_bytes'), 0)} | "
                    f"{'ok' if all(run['golden_ok'] for run in runs) else 'MISMATCH'} |"
                )

    lines += [
        "",
        "## Sanity and retries",
        "",
        f"- variance threshold: {ctx['variance'] * 100:.1f}%; "
        f"retries per point: {ctx['retries']}",
        "- accepted only when wall/user <= 1.15 and user/wall <= T + 0.15",
    ]
    for point in points:
        label = point["label"]
        if label not in summaries:
            lines.append(f"- {label}: not run (stopped early)")
            continue
        summary = summaries[label]
        notes = []
        if summary["batches"] > 1:
            notes.append(f"{summary['batches']} batches")
        if not summary["variance_ok"]:
            notes.append("variance above threshold")
        if not summary["valid"]:
            notes.append("invalid runs")
        if notes:
            lines.append(f"- {label}: {', '.join(notes)}")
    if payload.get("stop"):
        lines += ["", "## Stopped", "", json.dumps(payload["stop"], indent=2)]
    lines += ["", "## Order", ""]
    lines.append(", ".join(point["label"] for point in points))
    lines += ["", "## Reproduce", "", "```sh"]
    for point in points:
        if point["label"] not in summaries:
            continue
        sample = summaries[point["label"]]["runs"]
        if sample:
            lines.append(shlex.join(sample[0]["command"]))
    lines += ["```", ""]
    return "\n".join(lines)


def write_outputs(payload: dict) -> None:
    out_dir = Path(payload["context"]["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(payload, indent=2) + "\n")
    (out_dir / "report.md").write_text(markdown(payload))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, default=mt.DEFAULT_IMAGE)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--cycles", type=int, default=None)
    parser.add_argument("--proto", action="append", default=[], metavar="[TAG:]T=PATH")
    parser.add_argument("--verilator", action="append", default=[], metavar="[TAG:]T=PATH")
    parser.add_argument(
        "--no-verilator",
        action="store_true",
        help="prototype-only run; do not add the default Verilator points",
    )
    parser.add_argument("--proto-model", action="append", default=[], metavar="[TAG:]T=DIR")
    parser.add_argument(
        "--proto-meta",
        action="append",
        default=[],
        metavar="[TAG:]T=PATH",
        help="M2 build meta (key=value) or JSON manifest for this point",
    )
    parser.add_argument(
        "--proto-stats",
        action="append",
        default=[],
        metavar="[TAG:]T=PATH",
        help="M2 stats.json (or model dir) for the decomposition table",
    )
    parser.add_argument("--verilator-model", action="append", default=[], metavar="[TAG:]T=DIR")
    parser.add_argument("--compiler", action="append", default=[], metavar="TAG=CXX")
    parser.add_argument(
        "--p7-flags",
        action="append",
        default=[],
        metavar="[TAG:]T=FLAGS",
        help="declare the codegen flags when no build meta records them",
    )
    parser.add_argument(
        "--pgo",
        action="append",
        default=[],
        metavar="TAG",
        help="mark a point tag as GCC PGO (workload-specific)",
    )
    parser.add_argument(
        "--allow-t8-rounds",
        action="store_true",
        help="allow multi-round T=8 A/B (G1 only needs one run)",
    )
    parser.add_argument(
        "--skip-p7-check",
        action="store_true",
        help="diagnostics only: do not refuse points without --lazy-pre/--commit-changed",
    )
    parser.add_argument(
        "--best-t",
        type=int,
        default=None,
        help="thread count M2 selected; other T>1 points go to the appendix",
    )
    parser.add_argument(
        "--gate-ratios",
        default=",".join(str(value) for value in mt.GATE_RATIOS),
    )
    parser.add_argument(
        "--build-meta-dir",
        type=Path,
        default=mt.ROOT / "bench" / "results" / "mt",
        help="directory of *.build.meta used to label the compiler",
    )
    parser.add_argument("--cores", action="append", default=[], metavar="T=LIST")
    parser.add_argument("--lock", type=Path, default=mt.BENCH_LOCK)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--idle-timeout", type=float, default=600.0)
    parser.add_argument("--variance", type=float, default=0.03)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--env", action="append", default=[], metavar="K=V")
    parser.add_argument("--proto-env", action="append", default=[], metavar="T=K=V")
    parser.add_argument("--published", action="append", default=[], metavar="NAME=SECONDS")
    parser.add_argument(
        "--published-t1",
        type=float,
        default=None,
        help="override the clang++ published T=1 reference",
    )
    parser.add_argument("--gsim-seconds", type=float, default=mt.GSIM_WALL)
    parser.add_argument(
        "--verilator-t4-seconds", type=float, default=mt.VERILATOR_T4_WALL
    )
    parser.add_argument(
        "--verilator-results",
        type=Path,
        default=mt.ROOT / "bench" / "results" / "mt" / "verilator",
    )
    parser.add_argument(
        "--verilator-objdir-root",
        type=Path,
        default=Path("/home/abc/gsim-sv-proto-m1/out/mt/verilator"),
    )
    parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)

    image = args.image.resolve()
    if not image.is_file():
        parser.error(f"image {image} does not exist")
    if args.cycles is not None and args.cycles != mt.PREFIX_CYCLES:
        parser.error(f"--cycles must be {mt.PREFIX_CYCLES}: only that golden exists")
    if args.rounds < 1:
        parser.error("--rounds must be >= 1")

    golden = mt.DEFAULT_GOLDEN.read_bytes()
    prefix_golden = golden[: mt.PREFIX_BYTES]
    prefix_sha = mt.sha256_bytes(prefix_golden)
    if prefix_sha != mt.PREFIX_SHA256:
        parser.error(f"prefix golden sha {prefix_sha} != {mt.PREFIX_SHA256}")

    cores = mt.parse_cores(args.cores)
    published = dict(mt.PUBLISHED_T1)
    if args.published_t1 is not None:
        published["clang++"] = args.published_t1
    for item in args.published:
        name, _, value = item.partition("=")
        published[name] = float(value)
    points = build_points(args, cores)
    for point in points:
        mt.check_core_count(point["thread"], point["cores"])
    if (
        any(
            point["thread"] >= 8 and point["kind"] == "prototype"
            for point in points
        )
        and args.rounds > 1
        and not args.allow_t8_rounds
    ):
        raise SystemExit(
            "T=8 is a G1-only single-run check (check_mt.py); use --rounds 1 "
            "or --allow-t8-rounds for an explicit experiment"
        )
    for point in points:
        if point["kind"] == "verilator" and point["model_source"] is None:
            obj_root = args.verilator_objdir_root / f"t{point['thread']}"
            candidates = sorted(obj_root.glob("obj_dir*"))
            if candidates:
                point["model_source"] = mt.model_source_size(candidates[0])

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = (
        args.out_dir
        or mt.ROOT / "bench" / "results" / "mt" / f"ab-{stamp}"
    ).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ctx = {
        "image": str(image),
        "rounds": args.rounds,
        "cycles": args.cycles,
        "lock": str(args.lock),
        "out_dir": str(out_dir),
        "variance": args.variance,
        "retries": args.retries,
        "idle_timeout": args.idle_timeout,
        "timeout": args.timeout,
        "published": published,
        "gsim": args.gsim_seconds,
        "verilator_t4": args.verilator_t4_seconds,
        "gate_ratios": [
            float(value) for value in args.gate_ratios.split(",") if value
        ],
        "best_t": args.best_t,
        "prefix_sha": prefix_sha,
        "notes": args.notes,
    }
    payload = {
        "schema": mt.SCHEMA,
        "created": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "context": ctx,
        "host": {
            "nproc": os.cpu_count(),
            "loadavg": list(os.getloadavg()),
        },
        "image": str(image),
        "image_sha256": mt.sha256_file(image),
        "golden": dict(mt.GOLDEN),
        "published": published,
        "prefix": {"bytes": mt.PREFIX_BYTES, "sha256": mt.PREFIX_SHA256},
        "cores": cores,
        "order": [point["label"] for point in points],
        "points": points,
        "verilator_checks": [],
        "p7_checks": [
            {"label": point["label"], "source_flags": point["source_flags"],
             "ok": point["p7_ok"]}
            for point in points if point["kind"] == "prototype"
        ],
        "summary": {},
        "stop": None,
    }

    violations = [
        point for point in points
        if point["kind"] == "prototype" and not point["p7_ok"]
    ]
    if violations and not args.skip_p7_check:
        payload["status"] = "refused"
        payload["stop"] = {
            "reason": "prototype build declares no --lazy-pre/--commit-changed",
            "points": [
                {"label": point["label"], "binary": point["binary"],
                 "source_flags": point["source_flags"]}
                for point in violations
            ],
        }
        write_outputs(payload)
        print("REFUSED: " + payload["stop"]["reason"])
        for point in violations:
            print(f"  {point['label']}: flags={point['source_flags']!r}")
        print(f"report: {out_dir / 'report.md'}")
        return 3

    for point in points:
        if point["kind"] != "verilator":
            continue
        detail = mt.verilator_threads_check(
            point["thread"], Path(point["binary"]), args.verilator_results
        )
        payload["verilator_checks"].append(detail)
    refused = [item for item in payload["verilator_checks"] if not item["ok"]]
    if refused:
        payload["status"] = "refused"
        payload["stop"] = {
            "reason": "Verilator build meta/log does not match the requested --threads",
            "checks": refused,
        }
        write_outputs(payload)
        print(f"REFUSED: {payload['stop']['reason']}")
        for item in refused:
            print(f"  T={item['thread']}: declared {item['declared']} "
                  f"meta_sha={item['meta_sha256']} binary_sha={item['binary_sha256']}")
        print(f"report: {out_dir / 'report.md'}")
        return 3

    batches: dict[str, list[list[dict]]] = {point["label"]: [] for point in points}
    try:
        run_rounds(ctx, points, args.rounds, 1, batches)
        for point in points:
            payload["summary"][point["label"]] = point_summary(
                ctx, point, batches[point["label"]]
            )
        for attempt in range(1, args.retries + 1):
            pending = [
                point
                for point in points
                if not payload["summary"][point["label"]]["variance_ok"]
                or not payload["summary"][point["label"]]["valid"]
            ]
            if not pending:
                break
            run_rounds(ctx, pending, args.rounds, attempt + 1, batches)
            for point in pending:
                payload["summary"][point["label"]] = point_summary(
                    ctx, point, batches[point["label"]]
                )
    except RunStopped as stop:
        payload["status"] = stop.status
        payload["stop"] = {
            "reason": stop.reason,
            **stop.detail,
        }
        for label, point_batches in batches.items():
            if point_batches:
                payload["summary"][label] = point_summary(
                    ctx, next(p for p in points if p["label"] == label), point_batches
                )
        write_outputs(payload)
        print(f"STOPPED ({stop.status}): {stop.reason}")
        if stop.detail.get("mismatch"):
            print(json.dumps(stop.detail["mismatch"], indent=2))
        print(f"report: {out_dir / 'report.md'}")
        return 2 if stop.status == "golden-mismatch" else 4

    all_ok = True
    for label, summary in payload["summary"].items():
        if not summary["valid"]:
            all_ok = False
        if not summary["variance_ok"]:
            all_ok = False
    payload["status"] = "ok" if all_ok else "variance"
    write_outputs(payload)
    print((out_dir / "report.md").read_text())
    print(f"json:   {out_dir / 'results.json'}")
    print(f"report: {out_dir / 'report.md'}")
    return 0 if all_ok else 5


if __name__ == "__main__":
    sys.exit(main())
