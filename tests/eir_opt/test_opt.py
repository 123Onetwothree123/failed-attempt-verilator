#!/usr/bin/env python3
"""Flatten-equivalence and invariant tests for gen/eir/opt.py."""

import copy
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
from gen.eir import opt  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures")
HANDMADE = sorted(glob.glob(os.path.join(FIXTURES, "*.eir.json")))
E1 = sorted(glob.glob(os.path.join(
    "/home/abc/gsim-sv-proto-s2e1/out/eir/fixtures", "*.eir.json")))


class OptTests(unittest.TestCase):
    def _check(self, path, cycles=20, seeds=(1, 2)):
        eir = eir_ref.load(path)
        before = eir_ref.census(eir)
        out = opt.optimize(copy.deepcopy(eir))
        eir_ref.validate(out)
        for idx, node in enumerate(out["nodes"]):
            self.assertEqual(node["id"], idx)
        for node in out["nodes"]:
            self.assertLessEqual(opt.tree_ops(node.get("expr")), 64)
        after = eir_ref.census(out)
        ok = eir_ref.compare_eir(os.path.basename(path), eir, out,
                                 cycles=cycles, seeds=seeds)
        self.assertTrue(ok, "%s changed semantics" % path)
        return before, after, out

    def test_handmade_equivalence(self):
        for path in HANDMADE:
            self._check(path, cycles=25, seeds=(1, 2, 3))

    def test_e1_fixture_equivalence(self):
        for path in E1:
            self._check(path, cycles=30, seeds=(1, 2))

    def test_optcases_reduces(self):
        path = os.path.join(FIXTURES, "optcases.eir.json")
        before, after, _ = self._check(path)
        self.assertLess(after["F_tree"], before["F_tree"])
        self.assertLess(after["M_comb"], before["M_comb"])

    def test_optcases_constant_fold(self):
        path = os.path.join(FIXTURES, "optcases.eir.json")
        eir = eir_ref.load(path)
        out = opt.optimize(copy.deepcopy(eir))
        found = False
        for node in out["nodes"]:
            expr = node.get("expr")
            if isinstance(expr, dict) and "const" in expr:
                found = True
        self.assertTrue(found, "add(1,2) should fold")

    def test_simplify_only_equivalence(self):
        for path in HANDMADE + E1:
            eir = eir_ref.load(path)
            out = opt.optimize(copy.deepcopy(eir), inline=False,
                               extract=False, rounds=1)
            self.assertTrue(eir_ref.compare_eir(os.path.basename(path),
                                                eir, out, cycles=20,
                                                seeds=(1,)),
                            path)

    def test_deterministic(self):
        for path in HANDMADE:
            eir = eir_ref.load(path)
            a = opt.optimize(copy.deepcopy(eir))
            b = opt.optimize(copy.deepcopy(eir))
            self.assertEqual(json.dumps(a, sort_keys=True),
                             json.dumps(b, sort_keys=True))

    def test_validate_rejects_bad_tree(self):
        eir = eir_ref.load(os.path.join(FIXTURES, "simple.eir.json"))
        bad = copy.deepcopy(eir)
        bad["nodes"][5]["expr"]["args"][0] = {"node": 99}
        with self.assertRaises(ValueError):
            eir_ref.validate(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
