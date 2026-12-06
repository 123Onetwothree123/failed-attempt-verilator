#!/usr/bin/env python3
"""Golden checker for the MT prototype: 200k prefix and full image.

Every field in the program's G1 gate is compared against the frozen golden.
On a mismatch the checker stops, bisects the failing run with the prototype's
max-cycles argument to the first divergent cycle, and saves the first cycle
plus the expected/observed UART fragments.

    python3 bench/mt/check_mt.py
    python3 bench/mt/check_mt.py --bin 2=/path/npc_t2 --skip-full
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import common as mt


class CheckStopped(Exception):
    def __init__(self, status: str, reason: str, detail: dict | None = None):
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.detail = detail or {}


def first_diff(uart: bytes, golden: bytes) -> int | None:
    limit = min(len(uart), len(golden))
    for index in range(limit):
        if uart[index] != golden[index]:
            return index
    if len(uart) > len(golden):
        return len(golden)
    return None


def diverged(record: dict, golden: bytes) -> bool:
    if first_diff(record["uart"], golden) is not None:
        return True
    return record["trap"] is not None


def fragments(uart: bytes, golden: bytes, index: int | None) -> dict:
    if index is None:
        return {"first_uart_byte": None, "window": None}
    start = max(0, index - 16)
    end = min(len(golden), index + 16)
    window = {
        "start": start,
        "end": end,
        "expected_hex": golden[start:end].hex(),
        "observed_hex": uart[start:end].hex(),
        "expected_text": golden[start:end].decode("latin-1"),
        "observed_text": uart[start:end].decode("latin-1"),
    }
    return {"first_uart_byte": index, "window": window}


def full_checks(record: dict) -> list[dict]:
    checks = []
    for field in mt.CHECK_ORDER:
        expected = mt.GOLDEN[field]
        observed = record["fields"].get(field)
        checks.append(
            {
                "check": f"full.{field}",
                "expected": expected,
                "observed": observed,
                "ok": expected == observed,
            }
        )
    return checks


def prefix_checks(record: dict, ctx: dict) -> list[dict]:
    return [
        {
            "check": "prefix.uart_bytes",
            "expected": mt.PREFIX_BYTES,
            "observed": record["uart_bytes"],
            "ok": record["uart_bytes"] == mt.PREFIX_BYTES,
        },
        {
            "check": "prefix.uart_exact",
            "expected": ctx["prefix_sha"],
            "observed": record["uart_sha256"],
            "ok": record["uart_sha256"] == ctx["prefix_sha"],
        },
        {
            "check": "prefix.cycles",
            "expected": ctx["prefix_cycles"],
            "observed": record["cycles"],
            "ok": record["cycles"] == ctx["prefix_cycles"],
        },
        {
            "check": "prefix.exit_allowed",
            "expected": [0, 1],
            "observed": record["exit_code"],
            "ok": record["exit_code"] in (0, 1),
        },
        {
            "check": "prefix.no_halt",
            "expected": None,
            "observed": record["trap"],
            "ok": record["trap"] is None,
        },
    ]


def run_phase(ctx: dict, binary: Path, cycles: int | None, tag: str) -> dict:
    busy = mt.wait_quiet(
        [int(item) for item in ctx["cores"].split(",")], ctx["idle_timeout"]
    )
    if busy:
        raise CheckStopped(
            "blocked", f"cores {ctx['cores']} busy", {"busy": busy, "tag": tag}
        )
    record = mt.run_once(
        ctx["lock"],
        ctx["cores"],
        binary,
        Path(ctx["image"]),
        cycles,
        Path(ctx["out_dir"]) / "runs" / tag,
        ctx["timeout"],
        ctx["env"],
    )
    return record


def bisect(ctx: dict, binary: Path, golden: bytes, hi: int, tag: str) -> dict:
    lo = 0
    history = []
    while hi - lo > 1:
        mid = (lo + hi) // 2
        record = run_phase(ctx, binary, mid, f"{tag}-bisect-{mid}")
        bad = diverged(record, golden)
        record.pop("uart", None)
        history.append(
            {
                "cycles": mid,
                "diverged": bad,
                "trap": record["trap"],
                "uart_bytes": record["uart_bytes"],
                "uart_sha256": record["uart_sha256"],
            }
        )
        if bad:
            hi = mid
        else:
            lo = mid
    return {"enabled": True, "first_cycle": hi, "history": history}


def phase_result(
    ctx: dict,
    binary: Path,
    phase: str,
    golden: bytes,
    cycles: int | None,
) -> dict:
    tag = f"t{ctx['thread']}-{phase}"
    record = run_phase(ctx, binary, cycles, tag)
    uart = record.pop("uart")
    checks = (
        prefix_checks(record, ctx) if phase == "prefix" else full_checks(record)
    )
    mismatches = [item for item in checks if not item["ok"]]
    result = {
        "phase": phase,
        "run": record,
        "checks": checks,
        "mismatches": mismatches,
        "status": "PASS" if not mismatches else "FAIL",
    }
    if not mismatches:
        return result
    bad_uart = uart
    (Path(ctx["out_dir"]) / f"{tag}.uart.bin").write_bytes(bad_uart)
    index = first_diff(bad_uart, golden)
    result["first_diff"] = {
        "field": mismatches[0]["check"].split(".", 1)[1],
        "expected": mismatches[0]["expected"],
        "observed": mismatches[0]["observed"],
        **fragments(bad_uart, golden, index),
    }
    if not ctx["bisect"] or index is None:
        result["bisect"] = {
            "enabled": False,
            "reason": "no UART divergence; the difference is in the halt fields"
            if index is None else "bisect disabled",
        }
        return result
    hi = record["cycles"] if record["cycles"] else (cycles or mt.GOLDEN["cycles"])
    if phase == "prefix":
        hi = cycles or mt.PREFIX_CYCLES
    if hi <= 0:
        return result
    result["bisect"] = bisect(ctx, binary, golden, hi, tag)
    result["bisect"]["first_diff"] = result["first_diff"]
    result["bisect"]["uart_path"] = record["uart_path"]
    return result


def markdown(payload: dict) -> str:
    lines = [
        "# MT golden check",
        "",
        f"- status: **{payload['status']}**",
        f"- created: {payload['created']}",
        f"- image: `{payload['image']}` sha256 `{payload['image_sha256']}`",
        f"- prefix golden: {mt.PREFIX_BYTES} B sha256 `{mt.PREFIX_SHA256}`",
        "",
        "## Summary",
        "",
        "| T | binary sha256 | .text B | prefix | full | first mismatch |",
        "|---:|---|---:|---|---|---|",
    ]
    for entry in payload["bins"]:
        prefix = entry.get("prefix") or {}
        full = entry.get("full") or {}
        first = "-"
        for phase in (prefix, full):
            if phase.get("first_diff"):
                diff = phase["first_diff"]
                first = f"{phase['phase']}.{diff['field']}"
                if diff.get("first_uart_byte") is not None:
                    first += f" byte {diff['first_uart_byte']}"
                break
        lines.append(
            f"| {entry['thread']} | `{(entry['binary_sha256'] or '-')[:16]}` | "
            f"{entry['text'].get('text_bytes') or '-'} | "
            f"{prefix.get('status', 'skipped')} | {full.get('status', 'skipped')} | "
            f"{first} |"
        )
    for entry in payload["bins"]:
        lines += ["", f"## T={entry['thread']}", "", f"- binary: `{entry['binary']}`"]
        for phase in ("prefix", "full"):
            result = entry.get(phase)
            if not result:
                continue
            run = result["run"]
            lines += [
                "",
                f"### {phase}",
                "",
                f"- status: **{result['status']}**",
                f"- uart: {run['uart_bytes']} B sha256 `{run['uart_sha256'][:16]}`",
                f"- cycles: {run['cycles']}; trap: {run['trap']}; "
                f"halt pc: {run['halt_pc_hex']}; code: {run['halt_code']}; "
                f"exit: {run['exit_code']}",
                f"- wall: {run['wall_s']:.3f} s; user: {run['user_s']:.3f} s; "
                f"RSS: {run['rss_kb']} KiB; lock wait: {run['lock_wait_s']:.2f} s",
            ]
            bad = [item for item in result["checks"] if not item["ok"]]
            if bad:
                lines += ["", "| check | expected | observed |", "|---|---|---|"]
                for item in bad:
                    lines.append(
                        f"| {item['check']} | `{item['expected']}` | `{item['observed']}` |"
                    )
            diff = result.get("first_diff")
            if diff:
                lines += [
                    "",
                    f"First difference: field `{diff['field']}`, "
                    f"first UART byte {diff.get('first_uart_byte')}",
                ]
                if diff.get("window"):
                    window = diff["window"]
                    lines += [
                        f"- expected UART[{window['start']}:{window['end']}]: "
                        f"`{window['expected_hex']}`",
                        f"- observed UART[{window['start']}:{window['end']}]: "
                        f"`{window['observed_hex']}`",
                    ]
            bisect_result = result.get("bisect")
            if bisect_result:
                if bisect_result.get("first_cycle") is not None:
                    lines.append(
                        f"- first divergent cycle: **{bisect_result['first_cycle']}** "
                        f"({len(bisect_result['history'])} runs)"
                    )
                else:
                    lines.append(f"- bisect: {bisect_result.get('reason')}")
    if payload.get("options", {}).get("t8_single_run"):
        lines.append(
            "- T=8 is a G1-only single run (prefix + full once, 8 dedicated "
            "cores); it is not a 3-round timing point."
        )
    if payload.get("stop"):
        lines += ["", "## Stopped", "", json.dumps(payload["stop"], indent=2)]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", action="append", default=[], metavar="T=PATH")
    parser.add_argument("--image", type=Path, default=mt.DEFAULT_IMAGE)
    parser.add_argument("--golden", type=Path, default=mt.DEFAULT_GOLDEN)
    parser.add_argument("--prefix-cycles", type=int, default=mt.PREFIX_CYCLES)
    parser.add_argument("--cores", action="append", default=[], metavar="T=LIST")
    parser.add_argument("--lock", type=Path, default=mt.BENCH_LOCK)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--idle-timeout", type=float, default=600.0)
    parser.add_argument("--env", action="append", default=[], metavar="K=V")
    parser.add_argument("--skip-prefix", action="store_true")
    parser.add_argument("--skip-full", action="store_true")
    parser.add_argument("--no-bisect", action="store_true")
    args = parser.parse_args(argv)

    image = args.image.resolve()
    if not image.is_file():
        parser.error(f"image {image} does not exist")
    if args.prefix_cycles != mt.PREFIX_CYCLES:
        parser.error(f"--prefix-cycles must be {mt.PREFIX_CYCLES}")
    golden = args.golden.resolve().read_bytes()
    prefix_golden = golden[: mt.PREFIX_BYTES]
    prefix_sha = mt.sha256_bytes(prefix_golden)
    if prefix_sha != mt.PREFIX_SHA256:
        parser.error(f"prefix golden sha {prefix_sha} != {mt.PREFIX_SHA256}")

    bins = mt.parse_mapping(args.bin, "--bin") or {1: str(mt.DEFAULT_PROTO_T1)}
    cores = mt.parse_cores(args.cores)
    for thread in bins:
        mt.check_core_count(thread, cores[thread])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = (
        args.out_dir or mt.ROOT / "bench" / "results" / "mt" / f"check-{stamp}"
    ).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = {
        "image": str(image),
        "prefix_cycles": args.prefix_cycles,
        "prefix_sha": prefix_sha,
        "lock": str(args.lock),
        "out_dir": str(out_dir),
        "timeout": args.timeout,
        "idle_timeout": args.idle_timeout,
        "bisect": not args.no_bisect,
        "env": dict(item.split("=", 1) for item in args.env),
    }
    payload = {
        "schema": mt.SCHEMA + "-check",
        "created": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "image": str(image),
        "image_sha256": mt.sha256_file(image),
        "golden": dict(mt.GOLDEN),
        "prefix": {"bytes": mt.PREFIX_BYTES, "sha256": mt.PREFIX_SHA256},
        "options": {
            "prefix_cycles": args.prefix_cycles,
            "t8_single_run": any(thread >= 8 for thread in bins),
            "skip_prefix": args.skip_prefix,
            "skip_full": args.skip_full,
            "bisect": not args.no_bisect,
            "cores": cores,
            "lock": str(args.lock),
        },
        "bins": [],
    }

    try:
        for thread in sorted(bins):
            binary = Path(bins[thread]).resolve()
            if not binary.is_file():
                raise CheckStopped(
                    "blocked", f"missing binary T={thread}: {binary}", {"thread": thread}
                )
            ctx["thread"] = thread
            ctx["cores"] = cores[thread]
            entry = {
                "thread": thread,
                "binary": str(binary),
                "binary_sha256": mt.sha256_file(binary),
                "text": mt.text_bytes(binary),
                "model_source": None,
                "prefix": None,
                "full": None,
                "status": "PASS",
            }
            payload["bins"].append(entry)
            for phase, cycles, skip in (
                ("prefix", args.prefix_cycles, args.skip_prefix),
                ("full", None, args.skip_full),
            ):
                if skip:
                    continue
                result = phase_result(ctx, binary, phase, golden, cycles)
                entry[phase] = result
                if result["status"] != "PASS":
                    entry["status"] = "FAIL"
                    payload["status"] = "golden-mismatch"
                    payload["stop"] = {
                        "reason": f"T={thread} {phase} first differing field "
                        f"{result['first_diff']['field']}",
                        "first_diff": result["first_diff"],
                        "bisect": result.get("bisect"),
                    }
                    raise CheckStopped("golden-mismatch", payload["stop"]["reason"])
        payload["status"] = "PASS"
    except CheckStopped as stop:
        payload["status"] = stop.status
        if payload.get("stop") is None:
            payload["stop"] = {"reason": stop.reason, **stop.detail}
    (out_dir / "results.json").write_text(json.dumps(payload, indent=2) + "\n")
    (out_dir / "report.md").write_text(markdown(payload))
    print(markdown(payload))
    print(f"json:   {out_dir / 'results.json'}")
    print(f"report: {out_dir / 'report.md'}")
    if payload["status"] == "PASS":
        return 0
    return 2 if payload["status"] == "golden-mismatch" else 4


if __name__ == "__main__":
    sys.exit(main())
