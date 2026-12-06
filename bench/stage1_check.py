#!/usr/bin/env python3
"""Verify an existing Stage 1 results directory against the golden values.

Usage:
  python3 bench/stage1_check.py <results-dir-or-json> [more...]
      [--require-raw] [--json-out PATH]

Nothing is rebuilt or rerun.  The tool reads ``results.json``, rechecks every
recorded run (UART bytes/sha/checksum, halt PC/code, cycles, trap, exit code),
checks that the A/G profile metrics are present and self-consistent, and
optionally recomputes the UART hashes from the raw UART files.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage1 import (  # noqa: E402
    GOLDEN,
    SCHEMA,
    check_record,
    fnv1a64,
    load_json,
    sha256_bytes,
)


def resolve_results(path: Path) -> Path:
    path = path.resolve()
    if path.is_dir():
        candidate = path / "results.json"
        if not candidate.is_file():
            raise SystemExit(f"{path}: no results.json")
        return candidate
    return path


def raw_checks(prefix: str, record: dict, require_raw: bool) -> list[dict]:
    checks: list[dict] = []
    uart_path = record.get("uart_path")
    exists = bool(uart_path) and Path(uart_path).is_file()
    if not exists:
        checks.append(
            {
                "check": f"{prefix}.raw_uart",
                "expected": "raw uart file",
                "observed": uart_path,
                "ok": not require_raw,
                "required": require_raw,
            }
        )
        return checks
    data = Path(uart_path).read_bytes()
    checks.append(
        {
            "check": f"{prefix}.raw_uart_bytes",
            "expected": record.get("uart_bytes"),
            "observed": len(data),
            "ok": len(data) == record.get("uart_bytes"),
        }
    )
    checks.append(
        {
            "check": f"{prefix}.raw_uart_sha256",
            "expected": record.get("uart_sha256"),
            "observed": sha256_bytes(data),
            "ok": sha256_bytes(data) == record.get("uart_sha256"),
        }
    )
    checksum = fnv1a64(data)
    checks.append(
        {
            "check": f"{prefix}.raw_uart_checksum",
            "expected": record.get("uart_checksum"),
            "observed": checksum,
            "ok": checksum == record.get("uart_checksum"),
        }
    )
    return checks


def verify(path: Path, require_raw: bool) -> dict:
    results_path = resolve_results(path)
    doc = load_json(results_path)
    checks: list[dict] = []

    def add(name: str, expected, observed) -> None:
        checks.append(
            {
                "check": name,
                "expected": expected,
                "observed": observed,
                "ok": expected == observed,
            }
        )

    add("schema", SCHEMA, doc.get("schema"))
    add("status", "PASS", doc.get("status"))
    runs = doc.get("runs") or []
    add("runs_present", True, bool(runs))
    for index, run in enumerate(runs):
        checks.extend(check_record(f"run{index + 1}", run))
        checks.extend(raw_checks(f"run{index + 1}", run, require_raw))

    ab = doc.get("ab")
    if ab:
        add("ab.checks_passed", True, ab.get("checks_passed"))
        for name in ("baseline", "gsim", "prototype"):
            candidate = (ab.get("candidates") or {}).get(name) or {}
            candidate_runs = candidate.get("runs") or []
            add(f"ab.{name}.runs_present", True, bool(candidate_runs))
            for index, run in enumerate(candidate_runs):
                checks.extend(check_record(f"ab.{name}.run{index + 1}", run))

    profile = doc.get("profile_run")
    if profile:
        checks.extend(check_record("profile", profile))

    metrics = doc.get("metrics") or {}
    add("metrics.present", True, bool(metrics))
    if metrics:
        cycles = metrics.get("cycles")
        add("metrics.cycles", GOLDEN["cycles"], cycles)
        for key in ("groups_checked", "groups_active", "ops_evaluated"):
            add(f"metrics.{key}", True, metrics.get(key) is not None)
        if cycles:
            recomputed = {
                "A": metrics["ops_evaluated"] / cycles,
                "G_checked_per_cycle": metrics["groups_checked"] / cycles,
                "G_active_per_cycle": metrics["groups_active"] / cycles,
            }
            for key, value in recomputed.items():
                observed = metrics.get(key)
                ok = (
                    observed is not None
                    and math.isclose(observed, value, rel_tol=1e-9, abs_tol=1e-9)
                )
                checks.append(
                    {
                        "check": f"metrics.{key}",
                        "expected": value,
                        "observed": observed,
                        "ok": ok,
                    }
                )

    ir = doc.get("ir") or {}
    for key in ("M", "C", "F"):
        add(f"ir.{key}.present", True, ir.get(key) is not None)
    add("build.text_bytes.present", True, (doc.get("build") or {}).get(
        "text_bytes") is not None)

    failures = [item for item in checks if not item["ok"]]
    return {
        "results": str(results_path),
        "label": doc.get("label"),
        "status": "PASS" if not failures else "FAIL",
        "checks": len(checks),
        "failures": failures,
        "metrics": metrics,
        "ir": {key: ir.get(key) for key in ("F", "M", "C", "groups", "cap")},
        "wall_s": runs[0].get("wall_s") if runs else None,
        "uart_sha256": runs[0].get("uart_sha256") if runs else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("results", nargs="+", type=Path)
    parser.add_argument("--require-raw", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    reports = [verify(path, args.require_raw) for path in args.results]
    failed = 0
    for report in reports:
        print(f"== {report['results']} ==")
        print(
            f"{report['status']}  {report['checks']} checks  "
            f"label={report['label']}  wall={report['wall_s']}  "
            f"uart={(report['uart_sha256'] or '-')[:16]}  "
            f"M={report['ir'].get('M')} C={report['ir'].get('C')}"
        )
        for item in report["failures"]:
            print(
                f"  FAIL {item['check']}: expected={item['expected']!r} "
                f"observed={item['observed']!r}"
            )
        if report["status"] != "PASS":
            failed += 1
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(reports, indent=2) + "\n", encoding="utf-8"
        )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
