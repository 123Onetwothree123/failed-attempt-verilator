#!/usr/bin/env python3
"""EIR build/validate/flatten equivalence tests.

Usage:
  python3 tests/eir/run_tests.py
  python3 tests/eir/run_tests.py --write
  python3 tests/eir/run_tests.py --npc /path/to/npc-n1.ir.json --npc-cycles 2000
"""

import argparse
import contextlib
import io
import json
import os
import sys
import zlib

REPO = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from gen import interp
from gen.ir import IR
from gen.eir import build, census, flatten, schema


def _seed(name):
    return zlib.crc32(name.encode("utf-8")) & 0x7FFFFFFF


def _mask(value, width):
    if width <= 0:
        return 0
    return value & ((1 << width) - 1)


def _inputs(doc, cycles, seed):
    inputs = [v for v in doc["vars"] if v["kind"] == "input"]
    rows = []
    state = seed or 1
    for cycle in range(cycles):
        row = {}
        for index, var in enumerate(inputs):
            state = (state * 1103515245 + 12345) & 0x7FFFFFFF
            limit = (1 << min(var["width"], 30)) - 1
            value = (state >> (index * 3)) & limit
            if var["name"] == "clock":
                value = cycle & 1
            elif var["name"] == "reset":
                value = 1 if cycle < 2 else 0
            row[var["name"]] = _mask(value, var["width"])
        rows.append(row)
    return rows


def _ids_by_name(doc, kind=None):
    return {v["name"]: v["id"] for v in doc["vars"]
            if kind is None or v["kind"] == kind}


def _state_mismatch(original, lowered, doc, flat):
    flat_ids = _ids_by_name(flat)
    for var in doc["vars"]:
        if var["kind"] == "reg":
            if original.regs[var["id"]] != lowered.regs[flat_ids[var["name"]]]:
                return "reg %s" % var["name"]
    for var in doc["vars"]:
        if var["kind"] == "mem":
            if original.mems[var["id"]] != lowered.mems[flat_ids[var["name"]]]:
                return "mem %s" % var["name"]
    return None


def _compare_trace(doc, flat, cycles, seed):
    original = interp.Interp(IR(doc))
    lowered = interp.Interp(IR(flat))
    orig_input = _ids_by_name(doc, "input")
    flat_input = _ids_by_name(flat, "input")
    orig_top = [(v["name"], v["id"]) for v in doc["vars"] if v.get("top")]
    orig_regs = [(v["name"], v["id"]) for v in doc["vars"]
                 if v["kind"] == "reg"]
    flat_by_name = _ids_by_name(flat)
    orig_mems = [(v["name"], v["id"]) for v in doc["vars"]
                 if v["kind"] == "mem"]
    rows = _inputs(doc, cycles, seed)
    buffer = io.StringIO()
    for cycle, row in enumerate(rows):
        for name, value in row.items():
            original.set_input(orig_input[name], value)
            lowered.set_input(flat_input[name], value)
        with contextlib.redirect_stdout(buffer), \
                contextlib.redirect_stderr(buffer):
            original.step()
            lowered.step()
        for name, vid in orig_top:
            expected = original.read_output(vid)
            actual = lowered.read_output(flat_by_name[name])
            if expected != actual:
                return "cycle %d top %s expected %d actual %d" % (
                    cycle, name, expected, actual)
        for name, vid in orig_regs:
            expected = original.regs[vid]
            actual = lowered.regs[flat_by_name[name]]
            if expected != actual:
                return "cycle %d reg %s expected %d actual %d" % (
                    cycle, name, expected, actual)
        for name, vid in orig_mems:
            expected = original.mems[vid]
            actual = lowered.mems[flat_by_name[name]]
            if expected != actual:
                return "cycle %d mem %s mismatch" % (cycle, name)
        if original.output_lines != lowered.output_lines:
            return "cycle %d side-effect text mismatch" % cycle
        if original.finished != lowered.finished:
            return "cycle %d finish mismatch" % cycle
    return None


def _accounting_ok(eir, doc):
    stats = eir["stats"]
    if stats["v1_ops"] != len(doc["ops"]):
        return "v1_ops mismatch"
    if stats["represented_ops"] != len(doc["ops"]):
        return "represented_ops mismatch"
    if sum(stats["accounting"].values()) != len(doc["ops"]):
        return "accounting sum mismatch"
    nodes = eir["nodes"]
    flat = flatten.flatten(eir)
    reg_next = sum(1 for op in flat["ops"] if op["op"] == "reg_next")
    mem_read = sum(1 for op in flat["ops"] if op["op"] == "mem_read")
    expected_reg = sum(1 for node in nodes if node["kind"] == "reg")
    expected_mem = sum(1 for node in nodes if node["kind"] == "mem_read")
    if reg_next != expected_reg:
        return "reg_next count %d != %d" % (reg_next, expected_reg)
    if mem_read != expected_mem:
        return "mem_read count %d != %d" % (mem_read, expected_mem)
    if len(eir["sinks"]) != stats["M_sink"]:
        return "sink count mismatch"
    return None


def _mutations(eir):
    def clone():
        return json.loads(json.dumps(eir))

    cases = []
    bad = clone()
    bad["nodes"][-1]["id"] += 1
    cases.append(("node id gap", bad))
    bad = clone()
    for node in bad["nodes"]:
        if node["kind"] == "comb":
            node["expr"] = {"node": node["id"]}
            cases.append(("self reference", bad))
            break
    bad = clone()
    for node in bad["nodes"]:
        if node["kind"] == "comb":
            node["expr"] = {"node": len(bad["nodes"])}
            cases.append(("bad node reference", bad))
            break
    bad = clone()
    for node in bad["nodes"]:
        if node["kind"] == "reg":
            node["expr"] = None
            cases.append(("null reg expr", bad))
            break
    bad = clone()
    for node in bad["nodes"]:
        if node["kind"] == "mem_read":
            node["mem"] = -1
            cases.append(("bad memory", bad))
            break
    bad = clone()
    for node in bad["nodes"]:
        if node["kind"] == "input":
            bad["nodes"].append(json.loads(json.dumps(node)))
            bad["nodes"][-1]["id"] = len(bad["nodes"]) - 1
            cases.append(("duplicate input node", bad))
            break
    bad = clone()
    if bad["sinks"]:
        bad["sinks"][0]["kind"] = "bogus"
        cases.append(("bad sink kind", bad))
    bad = clone()
    bad["outputs"] = list(bad["outputs"])[:-1]
    cases.append(("missing output", bad))
    bad = clone()
    for node in bad["nodes"]:
        if node["kind"] == "comb" and node.get("var") is not None:
            bad["nodes"].append({"id": len(bad["nodes"]), "kind": "comb",
                                 "width": 1, "signed": False,
                                 "var": node.get("var"), "mem": None,
                                 "expr": {"const": "0", "width": 1,
                                          "signed": False}})
            cases.append(("duplicate comb driver", bad))
            break
    bad = clone()
    for node in bad["nodes"]:
        if node["kind"] == "input":
            node["kind"] = "comb"
            cases.append(("missing input node", bad))
            break
    bad = clone()
    for node in bad["nodes"]:
        if node["kind"] == "reg":
            node["kind"] = "comb"
            cases.append(("missing reg node", bad))
            break
    bad = clone()
    comb_ids = [node["id"] for node in bad["nodes"]
                if node["kind"] == "comb"]
    if len(comb_ids) >= 2:
        bad["nodes"][comb_ids[0]]["expr"] = {"node": comb_ids[-1]}
        if comb_ids[-1] > comb_ids[0]:
            cases.append(("forward reference", bad))
    bad = clone()
    if bad["sinks"]:
        bad["sinks"][-1]["id"] += 1
        cases.append(("bad sink id", bad))
    bad = clone()
    if bad["sinks"]:
        sink = bad["sinks"][0]
        for key in ("addr", "data", "enable"):
            if key in sink:
                sink[key] = {"node": len(bad["nodes"])}
                cases.append(("bad sink node ref", bad))
                break
    return cases


def _validator_checks(name, eir):
    failures = []
    if schema.validate(eir):
        failures.append("%s: built EIR does not validate" % name)
    if schema.validate(schema.loads(schema.dumps(eir))):
        failures.append("%s: round-trip does not validate" % name)
    for label, mutated in _mutations(eir):
        if not schema.validate(mutated):
            failures.append("%s: validator accepted %s" % (name, label))
    return failures


def _fixture_case(path, args):
    name = os.path.basename(path)[:-len(".ir.json")]
    doc = build.load_v1(path)
    failures = []
    for policy in ("none", "cheap", "cost"):
        eir = build.build(doc, policy=policy)
        failures.extend(_validator_checks("%s/%s" % (name, policy), eir))
        try:
            flat = flatten.flatten(eir)
        except ValueError as error:
            failures.append("%s/%s: flatten failed: %s" % (name, policy, error))
            continue
        mismatch = _compare_trace(doc, flat, args.cycles, _seed(name))
        if mismatch:
            failures.append("%s/%s: %s" % (name, policy, mismatch))
    for cap in (8, 16, 64):
        eir = build.build(doc, policy="cost", max_expr_ops=cap)
        failures.extend(_validator_checks("%s/cap%d" % (name, cap), eir))
        try:
            flat = flatten.flatten(eir)
        except ValueError as error:
            failures.append("%s/cap%d: flatten failed: %s" % (name, cap, error))
            continue
        mismatch = _compare_trace(doc, flat, args.cycles, _seed(name))
        if mismatch:
            failures.append("%s/cap%d: %s" % (name, cap, mismatch))
    first = schema.dumps(build.build(doc, policy="cost"))
    second = schema.dumps(build.build(doc, policy="cost"))
    if first != second:
        failures.append("%s: nondeterministic serialization" % name)
    cost = build.build(doc, policy="cost")
    error = _accounting_ok(cost, doc)
    if error:
        failures.append("%s: %s" % (name, error))
    if args.write:
        out_dir = os.path.join(REPO, "out", "eir", "fixtures")
        os.makedirs(out_dir, exist_ok=True)
        build.write_eir(os.path.join(out_dir, name + ".eir.json"), cost)
    if name == "alu":
        if cost["stats"]["M_comb"] != 1:
            failures.append("alu: M_comb is %d, expected 1"
                            % cost["stats"]["M_comb"])
    if name == "bits":
        drivers = {node["var"] for node in cost["nodes"]
                   if node["kind"] == "comb" and node["var"] is not None}
        tops = {v["id"] for v in doc["vars"]
                if v["kind"] == "output" and v.get("top")}
        missing = tops - drivers
        if missing:
            failures.append("bits: missing output drivers %s" % sorted(missing))
        if cost["stats"]["M_comb"] != len(tops):
            failures.append("bits: M_comb %d != %d output drivers"
                            % (cost["stats"]["M_comb"], len(tops)))
        replicate = [node for node in cost["nodes"]
                     if node["kind"] == "comb"
                     and node.get("expr", {}).get("op") == "replicate"]
        if len(replicate) != 1:
            failures.append("bits: expected one replicate root")
    return name, failures


def _npc_case(path, cycles, args):
    doc = build.load_v1(path)
    eir = build.build(doc, policy="cost")
    failures = _validator_checks("npc", eir)
    flat = flatten.flatten(eir)
    original = interp.Interp(IR(doc))
    lowered = interp.Interp(IR(flat))
    orig_input = _ids_by_name(doc, "input")
    flat_input = _ids_by_name(flat, "input")
    orig_top = [(v["name"], v["id"]) for v in doc["vars"] if v.get("top")]
    flat_ids = _ids_by_name(flat)
    rows = _inputs(doc, cycles, 12345)
    buffer = io.StringIO()
    for cycle, row in enumerate(rows):
        for name, value in row.items():
            original.set_input(orig_input[name], value)
            lowered.set_input(flat_input[name], value)
        with contextlib.redirect_stdout(buffer), \
                contextlib.redirect_stderr(buffer):
            original.step()
            lowered.step()
        for name, vid in orig_top:
            if original.read_output(vid) != lowered.read_output(flat_ids[name]):
                failures.append("npc: cycle %d top %s mismatch" % (cycle, name))
                return failures
        mismatch = _state_mismatch(original, lowered, doc, flat)
        if mismatch:
            failures.append("npc: cycle %d state mismatch: %s"
                            % (cycle, mismatch))
            return failures
        if original.output_lines != lowered.output_lines:
            failures.append("npc: cycle %d side-effect mismatch" % cycle)
            return failures
    return failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--cycles", type=int, default=32)
    parser.add_argument("--npc")
    parser.add_argument("--npc-cycles", type=int, default=0)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    fixture_dir = os.path.join(REPO, "tests", "fixtures")
    paths = sorted(os.path.join(fixture_dir, name)
                   for name in os.listdir(fixture_dir)
                   if name.endswith(".ir.json"))
    failures = []
    for path in paths:
        name, errors = _fixture_case(path, args)
        failures.extend(errors)
        if not args.quiet:
            print("%-16s %s" % (name, "PASS" if not errors else "FAIL"))
    if args.npc and args.npc_cycles > 0:
        errors = _npc_case(args.npc, args.npc_cycles, args)
        failures.extend(errors)
        print("npc-prefix %s cycles=%d"
              % ("FAIL" if errors else "PASS", args.npc_cycles))
    if failures:
        for failure in failures[:40]:
            print("FAIL %s" % failure, file=sys.stderr)
        print("%d failure(s)" % len(failures), file=sys.stderr)
        return 1
    print("PASS %d fixtures" % len(paths))
    return 0


if __name__ == "__main__":
    sys.exit(main())
