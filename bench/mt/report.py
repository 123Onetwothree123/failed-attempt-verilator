#!/usr/bin/env python3
"""Render the M1 measurement tables from bench/results/mt artifacts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def load(path: Path):
    return json.loads(path.read_text())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path,
                    default=Path("bench/results/mt"))
    args = ap.parse_args(argv)
    root = args.root
    dag = load(root / "dag_g192.json") if (
        root / "dag_g192.json").is_file() else load(root / "dag.json")
    sim = load(root / "partition_sim.json")
    pre = load(root / "trace_summary_g192_prefix.json") if (
        root / "trace_summary_g192_prefix.json").is_file() else load(
        root / "trace_summary_prefix.json")
    full = load(root / "trace_summary_g192_full.json") if (
        root / "trace_summary_g192_full.json").is_file() else load(
        root / "trace_summary_full.json")
    fields = load(root / "partition_fields_g192.json") if (
        root / "partition_fields_g192.json").is_file() else (
        load(root / "partition_fields.json") if (
            root / "partition_fields.json").is_file() else {})

    print("# M1 measurement tables\n")
    print("## Settle phases (full image)\n")
    print("| phase | calls | groups/call | ops/call | ops share | leftover |")
    print("|---|---:|---:|---:|---:|---:|")
    for s in full["settle"]:
        print(f"| {s['phase']} | {s['calls']} | "
              f"{s['eval_per_call']['mean']:.2f} | "
              f"{s['ops_per_call']['mean']:.1f} | "
              f"{100 * s['ops_share']:.4f}% | {s['leftover_words']} |")
    print("\n## DAG\n")
    print(f"- groups {dag['n_groups']}, levels {dag['levels']}, "
          f"max level width {dag['level_width_max']}, components "
          f"{dag['components']}")
    print(f"- value edges {dag['value_edges']}, max fanout "
          f"{dag['fanout']['max']} (group {dag['fanout']['group']}), "
          f"max fanin {dag['fanin']['max']} (group {dag['fanin']['group']})")
    print(f"- static chain {dag['chain_len']} groups / {dag['chain_ops']} ops")
    print("- waves: " + ", ".join(
        f"{k}={v['wave_count']}" for k, v in dag["waves"].items()))

    print("\n## Partitions\n")
    print("| key | passes (1/2/3/4/5) | cross/phase | work ops | ideal | "
          "imb | barriers/cyc | wall s | speedup |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for key, s in sorted(sim["results"].items()):
        if key.endswith(":gates"):
            continue
        hist = s["pass_hist_post"]
        h = "/".join(str(hist.get(str(i), 0)) for i in range(1, 6))
        p = s["prediction"]
        print(f"| {key} | {h} | {s['cross_mean_per_phase']:.0f} | "
              f"{s['work_slowest_slice_ops_per_cycle']:.0f} | "
              f"{s['ideal_slowest_slice_ops_per_cycle']:.0f} | "
              f"{s['imbalance_max_over_mean']:.2f} | "
              f"{p['barriers_per_cycle']:.2f} | "
              f"{p['predicted_wall_s']:.2f} | {p['speedup_vs_t1']:.2f} |")
    print("\n## One-pass wavefront bound (gates)\n")
    print("| key | work ops/cycle | barriers/cyc | wall s | speedup |")
    print("|---|---:|---:|---:|---:|")
    for key, s in sorted(sim["results"].items()):
        if not key.endswith(":gates"):
            continue
        p = s["prediction"]
        print(f"| {key} | {s['work_slowest_slice_ops_per_cycle']:.0f} | "
              f"{p['barriers_per_cycle']:.2f} | {p['predicted_wall_s']:.2f} | "
              f"{p['speedup_vs_t1']:.2f} |")
    print("\n## Cross-slice fields (selected)\n")
    for key in ("static_ops_t4:optimistic", "active_bal_t4:optimistic"):
        if key in fields:
            f = fields[key]
            print(f"- {key}: {f['cross_fields']} fields "
                  f"{f['cross_fields_cls']}, {f['cross_field_reads']} reads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
