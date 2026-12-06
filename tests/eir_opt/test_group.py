#!/usr/bin/env python3
"""Contract, determinism and topology tests for gen/eir/group.py."""

import glob
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import eir_ref  # noqa: E402
from gen.eir import group as group_mod  # noqa: E402


def value_edges(eir):
    nodes = eir["nodes"]
    node_by_id = {n["id"]: n for n in nodes}
    edges = set()

    def collect(tree, consumer):
        for leaf in eir_ref.tree_leaves(tree):
            n = node_by_id.get(leaf)
            if n is not None and n.get("kind") in ("comb", "mem_read"):
                edges.add((("n", leaf), consumer))

    for node in nodes:
        if node.get("kind") == "input":
            continue
        collect(node.get("expr"), ("n", node["id"]))
    for sink in eir.get("sinks", []):
        for tree in eir_ref._sink_trees(sink):
            if tree is not None:
                collect(tree, ("s", sink["id"]))
    return edges


def group_lookup(result):
    node_g = list(result["node_group"])
    sink_g = list(result["sink_group"])
    out = {}
    for nid, gid in enumerate(node_g):
        out[("n", nid)] = gid
    for sid, gid in enumerate(sink_g):
        out[("s", sid)] = gid
    return out


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.eir = eir_ref.load(os.path.join(HERE, "fixtures",
                                             "simple.eir.json"))

    def test_contract(self):
        result = group_mod.partition(self.eir, cap=35)
        self.assertEqual(set(result), {"format", "version", "cap",
                                       "node_group", "sink_group", "groups",
                                       "stats"})
        self.assertEqual(result["format"], "gsim-sv-eir-groups")
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["cap"], 35)
        self.assertEqual(len(result["node_group"]), len(self.eir["nodes"]))
        self.assertEqual(len(result["sink_group"]), len(self.eir["sinks"]))
        self.assertEqual(set(result["stats"]),
                         {"groups", "cut_edges", "max_ops"})
        self.assertEqual(result["stats"]["groups"], len(result["groups"]))
        input_ids = {n["id"] for n in self.eir["nodes"]
                     if n.get("kind") == "input"}
        expected_nodes = [n["id"] for n in self.eir["nodes"]
                          if n["id"] not in input_ids]
        seen_nodes = []
        seen_sinks = []
        for gid, group in enumerate(result["groups"]):
            self.assertEqual(group["id"], gid)
            self.assertEqual(group["nodes"], sorted(group["nodes"]))
            self.assertEqual(group["sinks"], sorted(group["sinks"]))
            self.assertFalse(input_ids & set(group["nodes"]))
            seen_nodes.extend(group["nodes"])
            seen_sinks.extend(group["sinks"])
        self.assertEqual(sorted(seen_nodes), sorted(expected_nodes))
        self.assertEqual(sorted(seen_sinks),
                         list(range(len(self.eir["sinks"]))))
        for nid in input_ids:
            self.assertIsNotNone(result["node_group"][nid])

    def test_cut_count(self):
        result = group_mod.partition(self.eir, cap=2)
        lookup = group_lookup(result)
        expected = sum(1 for u, v in value_edges(self.eir)
                       if lookup[u] != lookup[v])
        self.assertEqual(result["stats"]["cut_edges"], expected)
        self.assertGreater(expected, 0)

    def test_topological(self):
        result = group_mod.partition(self.eir, cap=2)
        lookup = group_lookup(result)
        for u, v in value_edges(self.eir):
            self.assertLessEqual(lookup[u], lookup[v],
                                 "%s feeds %s backwards" % (u, v))

    def test_deterministic(self):
        a = group_mod.partition(self.eir, cap=3)
        b = group_mod.partition(self.eir, cap=3)
        self.assertEqual(json.dumps(a, sort_keys=True),
                         json.dumps(b, sort_keys=True))

    def test_cap_respected_ignoring_inputs(self):
        input_ids = {n["id"] for n in self.eir["nodes"]
                     if n.get("kind") == "input"}
        for cap in (2, 3, 5, 8, 35):
            result = group_mod.partition(self.eir, cap=cap)
            for group in result["groups"]:
                members = [x for x in group["nodes"] if x not in input_ids]
                members.extend(group["sinks"])
                self.assertLessEqual(len(members), cap,
                                     "cap %d exceeded by %r" % (cap, group))

    def test_cap_sweep_fewer_groups(self):
        counts = []
        for cap in (2, 3, 5, 8, 35):
            result = group_mod.partition(self.eir, cap=cap)
            counts.append(result["stats"]["groups"])
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertLessEqual(counts[-1], counts[0])

    def test_cap_ops(self):
        result = group_mod.partition(self.eir, cap=35, cap_ops=3)
        ops = group_mod.group_ops(self.eir, result)
        for gid, value in enumerate(ops):
            if len(result["groups"][gid]["nodes"]) + len(
                    result["groups"][gid]["sinks"]) == 1:
                continue
            self.assertLessEqual(value, 3)

    def test_objectives(self):
        cut = group_mod.partition(self.eir, cap=2, objective="cut")
        amp = group_mod.partition(self.eir, cap=2, objective="amp")
        for result in (cut, amp):
            self.assertGreaterEqual(result["stats"]["groups"], 1)
            self.assertEqual(result["format"], "gsim-sv-eir-groups")

    def test_report(self):
        result = group_mod.partition(self.eir, cap=2)
        info = group_mod.report(self.eir, result)
        self.assertEqual(info["groups"], result["stats"]["groups"])
        self.assertEqual(info["cut_edges"], result["stats"]["cut_edges"])
        self.assertGreater(info["max_ops"], 0)

    def test_e1_artifacts_if_present(self):
        paths = []
        for directory in eir_ref.OUTPUT_DIRS:
            paths.extend(sorted(glob.glob(os.path.join(directory,
                                                       "*.eir.json"))))
        paths = [p for p in paths if os.path.isfile(p)]
        for path in paths:
            eir = eir_ref.load(path)
            for cap in (8, 35):
                result = group_mod.partition(eir, cap=cap)
                lookup = group_lookup(result)
                for u, v in value_edges(eir):
                    self.assertLessEqual(lookup[u], lookup[v],
                                         "%s %s" % (path, (u, v)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
