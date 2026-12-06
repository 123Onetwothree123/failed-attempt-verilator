#!/usr/bin/env python3
"""Prove the differential harness detects the semantic bugs it guards."""

import contextlib
import copy
import io
import json
import os
import sys

import irs
import run_diff


class PreEdgeModel(irs.Model):
    """Wrong boundary: commit but do not post-edge settle."""

    def step(self) -> None:
        pending_regs, pending_writes = self._settle(True, True)
        for reg, value in pending_regs:
            var = self.vars[reg]
            self.regs[reg] = value & irs.bitmask(var["width"])
        for mem, addr, data in pending_writes:
            depth = self.vars[mem]["array"]["depth"]
            if addr < depth:
                self.mems[mem][addr] = data & irs.bitmask(self.vars[mem]["width"])
        self.cycle += 1


def var_id(model, name):
    return model.by_name[name]["id"]


def find_op(doc, predicate):
    for op in doc["ops"]:
        if predicate(op):
            return op
    raise KeyError("op not found")


def mut_nba_new_value(doc, model):
    r_id = var_id(model, "r")
    q_id = var_id(model, "q")
    r_next = find_op(doc, lambda op: op["op"] == "reg_next" and op["reg"] == r_id)
    q_next = find_op(doc, lambda op: op["op"] == "reg_next" and op["reg"] == q_id)
    r_next["args"][0] = q_next["args"][0]


def mut_reset_ignored(doc, model):
    cnt_id = var_id(model, "cnt")
    reg_next = find_op(doc, lambda op: op["op"] == "reg_next" and op["reg"] == cnt_id)
    mux = doc["ops"][reg_next["args"][0]]
    reg_next["args"][0] = mux["args"][2]


def mut_if_gt_to_lt(doc, model):
    op = find_op(doc, lambda item: item["op"] == "gt")
    op["op"] = "lt"


def mut_signed_lt_to_unsigned(doc, model):
    op = find_op(doc, lambda item: item["op"] == "lt" and item.get("signed"))
    op["signed"] = False


def mut_slice_lsb(doc, model):
    sl_id = var_id(model, "sl")
    op = find_op(doc, lambda item: item["op"] == "slice" and item.get("dst") == sl_id)
    op["lsb"] = 1


def mut_pipeline_new_p0(doc, model):
    p1_id = var_id(model, "p1")
    p0_new = find_op(
        doc,
        lambda item: item["op"] == "add"
        and len(item["args"]) == 2
        and doc["ops"][item["args"][0]]["op"] == "var"
        and doc["ops"][item["args"][1]]["op"] == "var",
    )
    reg_next = find_op(doc, lambda op: op["op"] == "reg_next" and op["reg"] == p1_id)
    mux = doc["ops"][reg_next["args"][0]]
    p1_value = doc["ops"][mux["args"][2]]
    p1_value["args"][0] = p0_new["id"]


def mut_dormant_mul_to_and(doc, model):
    op = find_op(doc, lambda item: item["op"] == "mul")
    op["op"] = "and"


def mut_casez_last_match(doc, model):
    c11 = find_op(
        doc, lambda item: item["op"] == "const" and int(item["value"]) == 0x11
    )
    winner = find_op(
        doc, lambda item: item["op"] == "mux" and item["args"][1] == c11["id"]
    )
    eq3 = find_op(
        doc,
        lambda item: item["op"] == "eq"
        and doc["ops"][item["args"][1]]["op"] == "const"
        and int(doc["ops"][item["args"][1]]["value"]) == 3,
    )
    winner["args"][0] = eq3["id"]


def mut_sext_to_zext(doc, model):
    op = find_op(doc, lambda item: item["op"] == "sext")
    op["op"] = "zext"


def mut_neg_to_not(doc, model):
    op = find_op(doc, lambda item: item["op"] == "neg")
    op["op"] = "not"


def mut_comb_first_write(doc, model):
    y_id = var_id(model, "y")
    driver = find_op(doc, lambda item: item.get("dst") == y_id)
    first = find_op(
        doc,
        lambda item: item["op"] == "add"
        and doc["ops"][item["args"][0]]["op"] == "var"
        and doc["ops"][item["args"][1]]["op"] == "var",
    )
    driver["args"][1] = first["id"]
    driver["args"][2] = first["id"]


def mut_star_and_to_or(doc, model):
    op = find_op(doc, lambda item: item["op"] == "and")
    op["op"] = "or"


MUTATIONS = {
    "blocking_nba": ("nba-new-value", mut_nba_new_value),
    "reset_mux": ("reset-ignored", mut_reset_ignored),
    "if_case": ("gt-to-lt", mut_if_gt_to_lt),
    "arith_signed": ("signed-lt-to-unsigned", mut_signed_lt_to_unsigned),
    "concat_slice": ("slice-lsb-offset", mut_slice_lsb),
    "pipeline": ("pipeline-new-p0", mut_pipeline_new_p0),
    "dormant_branch": ("dormant-mul-to-and", mut_dormant_mul_to_and),
    "casez_priority": ("casez-last-match", mut_casez_last_match),
    "sext_mixed": ("sext-to-zext", mut_sext_to_zext),
    "unary_reduce": ("neg-to-not", mut_neg_to_not),
    "comb_multiwrite": ("comb-first-write", mut_comb_first_write),
    "always_star": ("star-and-to-or", mut_star_and_to_or),
}


def load_actual(name):
    path = os.path.join(run_diff.BUILD_DIR, name, "actual.txt")
    with open(path, "r", encoding="utf-8") as handle:
        return [line for line in handle.read().splitlines() if line.strip()]


def check_mutation(name, label, mutate):
    case, fixture_path = run_diff.load_case(name)
    with open(fixture_path, "r", encoding="utf-8") as handle:
        doc = copy.deepcopy(json.load(handle))
    model = irs.Model(doc)
    mutate(doc, model)
    rows = irs.build_trace(case, model)
    expected = irs.run_trace(model, rows, case["compare"])
    actual = load_actual(name)
    mismatch = run_diff.compare(name, actual, expected)
    if mismatch is None:
        print(f"MISSED case={name} mutation={label}")
        return False
    first = mismatch.splitlines()[0]
    print(f"DETECTED case={name} mutation={label}: {first}")
    return True


def check_pre_edge(name):
    case, fixture_path = run_diff.load_case(name)
    model = PreEdgeModel(irs.load(fixture_path).document)
    rows = irs.build_trace(case, model)
    expected = irs.run_trace(model, rows, case["compare"])
    actual = load_actual(name)
    mismatch = run_diff.compare(name, actual, expected)
    if mismatch is None:
        print(f"MISSED case={name} mutation=pre-edge-sampling")
        return False
    first = mismatch.splitlines()[0]
    print(f"DETECTED case={name} mutation=pre-edge-sampling: {first}")
    return True


def main(argv):
    del argv
    try:
        run_diff.check_memory()
    except run_diff.HarnessError as error:
        print(f"STOP {error}", file=sys.stderr)
        return 2
    names = sorted(MUTATIONS) + ["mem_rw"]
    for name in names:
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink):
            ok = run_diff.run_case(name, no_g1_g2=True, keep=True)
        if not ok:
            print(f"BASELINE FAILED case={name}", file=sys.stderr)
            return 1
    failures = 0
    for name, (label, mutate) in sorted(MUTATIONS.items()):
        if not check_mutation(name, label, mutate):
            failures += 1
    if not check_pre_edge("mem_rw"):
        failures += 1
    if failures:
        print(f"SELFTEST FAILED {failures} missed mutations", file=sys.stderr)
        return 1
    print(f"SELFTEST PASSED {len(names)} mutations detected")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
