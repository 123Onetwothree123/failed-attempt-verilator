#!/usr/bin/env python3
"""Verify existing Stage 2 results against the golden values and prefix.

Usage:
  python3 bench/stage2_check.py <results-dir-or-json> [more...]
      [--require-raw] [--json-out PATH]

Nothing is rebuilt or rerun.  The tool accepts either an aggregate results
file (with a ``modes`` map) or one per-mode results file.  Prefix runs must
have a nonzero byte stream that is a prefix of the golden UART; full runs must
pass every Stage 1 golden check.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage1  # noqa: E402
import stage2  # noqa: E402


def resolve_results(path: Path) -> Path:
    path = path.resolve()
    if path.is_dir():
        candidate = path / "results.json"
        if not candidate.is_file():
            raise SystemExit(f"{path}: no results.json")
        return candidate
    return path


def _raw_prefix_checks(doc: dict, require_raw: bool) -> tuple[list[dict], dict]:
    checks: list[dict] = []
    out_dir = Path(doc.get("out_dir", "."))
    uart_path = out_dir / "uart.prefix.bin"

    def add(name: str, expected, observed, ok: bool = None) -> None:
        checks.append(
            {
                "check": name,
                "expected": expected,
                "observed": observed,
                "ok": (expected == observed) if ok is None else ok,
            }
        )

    if not uart_path.is_file():
        add(
            "prefix.raw_uart",
            "uart.prefix.bin",
            str(uart_path),
            not require_raw,
        )
        return checks, {}
    data = uart_path.read_bytes()
    golden_path = Path((doc.get("golden") or {}).get("uart_file", ""))
    golden = golden_path.read_bytes() if golden_path.is_file() else b""
    detail = stage2.compare_prefix(data, golden)
    add("prefix.raw_nonzero", "> 0 bytes", len(data), len(data) > 0)
    add("prefix.raw_match", "golden prefix", detail["first_mismatch"], detail["match"])
    add("prefix.raw_sha256", doc.get("prefix", {}).get("sha256"), detail["sha256"])
    add("prefix.raw_checksum", doc.get("prefix", {}).get("checksum"), detail["checksum"])
    return checks, detail


def _full_checks(doc: dict) -> tuple[list[dict], dict]:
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

    runs = doc.get("runs") or []
    add("runs_present", True, bool(runs))
    for index, run in enumerate(runs):
        checks.extend(stage1.check_record(f"run{index + 1}", run))
    profile = doc.get("profile_run")
    if profile:
        checks.extend(stage1.check_record("profile", profile))
    ab = doc.get("ab")
    if ab:
        add("ab.checks_passed", True, ab.get("checks_passed"))
        for name in ("baseline", "gsim", "prototype"):
            candidate = (ab.get("candidates") or {}).get(name) or {}
            candidate_runs = candidate.get("runs") or []
            add(f"ab.{name}.runs_present", True, bool(candidate_runs))
            for index, run in enumerate(candidate_runs):
                checks.extend(stage1.check_record(f"ab.{name}.run{index + 1}", run))
    metrics = doc.get("metrics") or {}
    add("metrics.present", True, bool(metrics))
    if metrics:
        cycles = metrics.get("cycles")
        add("metrics.cycles", stage1.GOLDEN["cycles"], cycles)
        if cycles:
            recomputed = {
                "A": metrics["ops_evaluated"] / cycles,
                "G_checked_per_cycle": metrics["groups_checked"] / cycles,
                "G_active_per_cycle": metrics["groups_active"] / cycles,
            }
            for key, value in recomputed.items():
                observed = metrics.get(key)
                checks.append(
                    {
                        "check": f"metrics.{key}",
                        "expected": value,
                        "observed": observed,
                        "ok": observed is not None
                        and math.isclose(observed, value, rel_tol=1e-9, abs_tol=1e-9),
                    }
                )
    ir = doc.get("ir") or {}
    for key in ("F", "M"):
        add(f"ir.{key}.present", True, ir.get(key) is not None)
    add(
        "build.text_bytes.present",
        True,
        (doc.get("build") or {}).get("text_bytes") is not None,
    )
    return checks, {"metrics": metrics, "ir": ir}


def verify_mode(doc: dict, require_raw: bool) -> dict:
    mode = doc.get("mode", doc.get("schema", "?"))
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

    add("schema", stage2.SCHEMA, doc.get("schema"))
    checks.append(
        {
            "check": "status",
            "expected": "PASS",
            "observed": doc.get("status"),
            "ok": doc.get("status") in ("PASS", "PENDING"),
        }
    )
    if doc.get("status") == "PENDING":
        failures = [item for item in checks if not item["ok"]]
        return {
            "mode": mode,
            "status": "PENDING" if not failures else "FAIL",
            "checks": len(checks),
            "failures": failures,
            "wall_s": None,
            "uart_sha256": None,
            "uart_bytes": None,
            "prefix_match": None,
            "prefix_first_mismatch": None,
            "ir": {},
            "detail": {},
        }
    add("input.kind", True, (doc.get("input") or {}).get("kind") in ("eir", "v1"))
    add(
        "golden.uart_file_ok",
        True,
        (doc.get("golden") or {}).get("uart_file_ok"),
    )
    if mode == "prefix":
        extra, detail = _raw_prefix_checks(doc, require_raw)
        checks.extend(extra)
    else:
        extra, detail = _full_checks(doc)
        checks.extend(extra)
    failures = [item for item in checks if not item["ok"]]
    prefix = doc.get("prefix") or {}
    ir = doc.get("ir") or {}
    runs = doc.get("runs") or []
    if failures:
        status = "FAIL"
    elif doc.get("status") == "PENDING":
        status = "PENDING"
    else:
        status = "PASS"
    return {
        "mode": mode,
        "status": status,
        "checks": len(checks),
        "failures": failures,
        "wall_s": doc.get("wall_s"),
        "uart_sha256": (runs[0].get("uart_sha256") if runs else None),
        "uart_bytes": (runs[0].get("uart_bytes") if runs else None),
        "prefix_match": prefix.get("match"),
        "prefix_first_mismatch": prefix.get("first_mismatch"),
        "ir": {key: ir.get(key) for key in ("F", "M", "C", "groups", "cap")},
        "detail": detail,
    }


def verify(path: Path, require_raw: bool) -> list[dict]:
    results_path = resolve_results(path)
    doc = stage1.load_json(results_path)
    reports: list[dict] = []
    if isinstance(doc.get("modes"), dict):
        aggregate_checks = []
        aggregate_checks.append(
            {
                "check": "aggregate.schema",
                "expected": stage2.SCHEMA,
                "observed": doc.get("schema"),
                "ok": doc.get("schema") == stage2.SCHEMA,
            }
        )
        aggregate_checks.append(
            {
                "check": "aggregate.status",
                "expected": "PASS",
                "observed": doc.get("status"),
                "ok": doc.get("status") in ("PASS", "PENDING"),
            }
        )
        failures = [item for item in aggregate_checks if not item["ok"]]
        if failures:
            aggregate_status = "FAIL"
        elif doc.get("status") == "PENDING":
            aggregate_status = "PENDING"
        else:
            aggregate_status = "PASS"
        reports.append(
            {
                "mode": "aggregate",
                "results": str(results_path),
                "status": aggregate_status,
                "checks": len(aggregate_checks),
                "failures": failures,
                "wall_s": None,
                "uart_sha256": None,
                "uart_bytes": None,
                "prefix_match": None,
                "prefix_first_mismatch": None,
                "ir": {},
                "detail": {},
            }
        )
        for mode, mode_doc in doc["modes"].items():
            report = verify_mode(mode_doc, require_raw)
            report["results"] = str(results_path)
            report["mode"] = mode
            reports.append(report)
    else:
        report = verify_mode(doc, require_raw)
        report["results"] = str(results_path)
        reports.append(report)
    return reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("results", nargs="+", type=Path)
    parser.add_argument("--require-raw", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    reports: list[dict] = []
    for path in args.results:
        reports.extend(verify(path, args.require_raw))

    failed = 0
    for report in reports:
        print(
            f"{report['status']}  {report['mode']:<9} "
            f"{report['checks']:>3} checks  "
            f"wall={stage2._fmt(report['wall_s'])}  "
            f"uart={(report['uart_sha256'] or '-')[:16]}  "
            f"M={report['ir'].get('M')} C={report['ir'].get('C')}  "
            f"{report['results']}"
        )
        if report["mode"] == "prefix" and report["prefix_match"] is not None:
            print(
                f"      prefix match={report['prefix_match']} "
                f"first_mismatch={report['prefix_first_mismatch']} "
                f"bytes={report['uart_bytes']}"
            )
        for item in report["failures"]:
            print(
                f"  FAIL {item['check']}: expected={item['expected']!r} "
                f"observed={item['observed']!r}"
            )
        if report["status"] == "FAIL":
            failed += 1
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(reports, indent=2) + "\n", encoding="utf-8"
        )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
