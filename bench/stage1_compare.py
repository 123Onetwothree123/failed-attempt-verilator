#!/usr/bin/env python3
"""Print the Stage 1 gate table for two or more stage1.py results.

Usage:
  python3 bench/stage1_compare.py <results-dir-or-json> [more...]

Each argument is a ``results.json`` file or a directory containing one.
Columns: wall, speedup vs Verilator, cycles, UART sha, A, C, M, .text.
A ``*`` after the speedup means the Verilator wall came from a recorded
reference rather than a live interleaved A/B run.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path


def resolve_results(path: Path) -> Path:
    path = path.resolve()
    if path.is_dir():
        candidate = path / "results.json"
        if not candidate.is_file():
            raise SystemExit(f"{path}: no results.json")
        return candidate
    return path


def load(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def median_wall(doc: dict) -> float | None:
    values = [
        run["wall_s"]
        for run in doc.get("runs") or []
        if run.get("wall_s") is not None
    ]
    return statistics.median(values) if values else None


def speedup(doc: dict, wall: float | None) -> tuple[float | None, bool]:
    reference = doc.get("verilator_wall_s")
    if reference is None or wall is None:
        return None, False
    live = "live" in str(doc.get("verilator_wall_source") or "")
    return reference / wall, not live


def fmt(value, digits: int = 3, dash: str = "-") -> str:
    if value is None:
        return dash
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def row(doc: dict) -> list[str]:
    wall = median_wall(doc)
    speed, starred = speedup(doc, wall)
    runs = doc.get("runs") or []
    first = runs[0] if runs else {}
    metrics = doc.get("metrics") or {}
    ir = doc.get("ir") or {}
    build = doc.get("build") or {}
    label = doc.get("label") or Path(doc.get("out_dir", "?")).name
    return [
        label,
        fmt(wall),
        (fmt(speed, 2) + "x" + ("*" if starred else ""))
        if speed is not None
        else "-",
        fmt(first.get("cycles"), dash="-"),
        (first.get("uart_sha256") or "-")[:16],
        fmt(metrics.get("A"), 0),
        fmt(ir.get("C")),
        fmt(ir.get("M")),
        fmt(build.get("text_bytes")),
        doc.get("status", "-"),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("results", nargs="+", type=Path)
    args = parser.parse_args(argv)

    docs = [load(resolve_results(path)) for path in args.results]
    header = [
        "Label",
        "Wall s",
        "Speedup vs Verilator",
        "Cycles",
        "UART sha256",
        "A",
        "C",
        "M",
        ".text B",
        "Status",
    ]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
    ]
    for doc in docs:
        lines.append("| " + " | ".join(row(doc)) + " |")
    print("\n".join(lines))
    if any(starred for doc in docs for starred in [speedup(doc, median_wall(doc))[1]]):
        print("\n* speedup against the recorded Stage 0 Verilator reference, not a live A/B run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
