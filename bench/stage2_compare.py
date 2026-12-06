#!/usr/bin/env python3
"""Print the Stage 2 gate table for two or more stage2.py results.

Usage:
  python3 bench/stage2_compare.py <results-dir-or-json> [more...]

Each argument is an aggregate results.json (``modes`` map) or a per-mode
results.json.  Columns: wall, cycles, UART sha/bytes, checksum, halt PC/code,
F/M/C/A/G, .text, model source, RSS and status.
"""

from __future__ import annotations

import argparse
import json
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


def fmt(value, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def docs_from(path: Path) -> list[tuple[str, dict]]:
    doc = load(resolve_results(path))
    label = doc.get("label") or path.name
    if isinstance(doc.get("modes"), dict):
        return [
            (f"{label}:{mode}", mode_doc)
            for mode, mode_doc in doc["modes"].items()
        ]
    return [(f"{label}:{doc.get('mode', '?')}", doc)]


def row(label: str, doc: dict) -> list[str]:
    runs = doc.get("runs") or []
    first = runs[0] if runs else {}
    metrics = doc.get("metrics") or {}
    ir = doc.get("ir") or {}
    build = doc.get("build") or {}
    model = doc.get("model") or {}
    return [
        label,
        str(doc.get("input", {}).get("kind", "-")),
        fmt(doc.get("wall_s")),
        fmt(doc.get("speedup_vs_verilator"), 2)
        + ("x" if doc.get("speedup_vs_verilator") else ""),
        fmt(first.get("cycles")),
        fmt(first.get("uart_bytes")),
        (first.get("uart_sha256") or "-")[:16],
        first.get("uart_checksum") or "-",
        first.get("halt_pc_hex") or "-",
        fmt(first.get("halt_code")),
        fmt(ir.get("F")),
        fmt(ir.get("M")),
        fmt(ir.get("C")),
        fmt(metrics.get("A"), 0),
        fmt(metrics.get("G_checked_per_cycle"), 0),
        fmt(build.get("text_bytes")),
        fmt(model.get("source_bytes")),
        fmt(doc.get("rss_kb")),
        doc.get("status", "-"),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("results", nargs="+", type=Path)
    args = parser.parse_args(argv)

    entries: list[tuple[str, dict]] = []
    for path in args.results:
        entries.extend(docs_from(path))

    header = [
        "Label",
        "Input",
        "Wall s",
        "Speedup",
        "Cycles",
        "UART B",
        "UART sha256",
        "Checksum",
        "Halt PC",
        "Code",
        "F",
        "M",
        "C",
        "A",
        "G chk",
        ".text B",
        "Model src B",
        "RSS KiB",
        "Status",
    ]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
    ]
    for label, doc in entries:
        lines.append("| " + " | ".join(row(label, doc)) + " |")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
