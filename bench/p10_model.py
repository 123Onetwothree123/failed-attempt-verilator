#!/usr/bin/env python3
"""P10 cost-model fitting: NNLS, static prediction, holdout report."""

import argparse
import json
import math
import sys

import numpy as np

TERMS = ("const", "A", "checks", "commits", "calls")
TERM_LABEL = {
    "const": "c0 (us/step)",
    "A": "c_op (ns/op)",
    "checks": "c_check (ns/check)",
    "commits": "c_commit (ns/commit)",
    "calls": "c_call (ns/call)",
}


def nnls(A, y, max_iter=500, tol=1e-12):
    """Lawson-Hanson non-negative least squares (numpy only)."""
    A = np.asarray(A, dtype=float)
    y = np.asarray(y, dtype=float)
    n, m = A.shape
    x = np.zeros(m)
    passive = np.zeros(m, dtype=bool)
    w = A.T @ (y - A @ x)
    it = 0
    while np.any(~passive & (w > tol)) and it < max_iter:
        it += 1
        idx = np.argmax(np.where(passive, -np.inf, w))
        passive[idx] = True
        while True:
            Ap = A[:, passive]
            xp = np.linalg.lstsq(Ap, y, rcond=None)[0]
            if np.all(xp > 0):
                x[passive] = xp
                break
            neg = xp <= 0
            alpha = np.min(x[passive][neg] /
                           (x[passive][neg] - xp[neg]))
            x[passive] = x[passive] + alpha * (xp - x[passive])
            passive &= x > tol
            if not np.any(passive):
                x[:] = 0
                break
        w = A.T @ (y - A @ x)
    x[x < 0] = 0
    return x, it


def point_terms(point):
    st = point["structure"]
    dy = point["dynamic"]
    commits = dy["changes"] if point["params"].get("commit",
                                                   "changed") == "changed" \
        else dy["evals"]
    return {
        "const": 1.0,
        "A": dy["A"],
        "checks": dy["checks"],
        "commits": commits,
        "calls": dy.get("chunk_calls", dy["calls"]),
    }, st


def fit_linear(points, use_nnls=True):
    rows = []
    y = []
    for p in points:
        t, _ = point_terms(p)
        rows.append([t[k] for k in TERMS])
        y.append(p["wall"] / p["dynamic"]["steps"])
    A = np.array(rows, dtype=float)
    y = np.array(y, dtype=float)
    if use_nnls:
        coef, it = nnls(A, y)
    else:
        coef = np.linalg.lstsq(A, y, rcond=None)[0]
        it = 0
    pred = A @ coef
    return {
        "terms": list(TERMS),
        "coef": {k: float(v) for k, v in zip(TERMS, coef)},
        "nnls_iter": it,
        "train": {
            "n": len(points),
            "rmse_rel": float(np.sqrt(np.mean(((pred - y) / y) ** 2))),
            "max_rel": float(np.max(np.abs((pred - y) / y))),
            "r2": float(1 - np.sum((pred - y) ** 2) /
                        np.sum((y - np.mean(y)) ** 2)),
        },
    }


def apply_model(model, point):
    t, _ = point_terms(point)
    return sum(model["coef"][k] * t[k] for k in TERMS)


STATIC_A = ("F", "groups", "F_over_G")
STATIC_C = ("groups", "active_words", "F_over_C")


def _derived(st, name):
    if name == "F_over_G":
        return float(st["F"]) / max(float(st["groups"]), 1.0)
    if name == "F_over_C":
        return float(st["F"]) / max(float(st["C"]), 1.0)
    return float(st[name])


def static_rows(points):
    Xa, Xc = [], []
    yA, yC = [], []
    for p in points:
        st = p["structure"]
        Xa.append([1.0] + [_derived(st, k) for k in STATIC_A])
        Xc.append([1.0] + [_derived(st, k) for k in STATIC_C])
        yA.append(p["dynamic"]["A"])
        yC.append(p["dynamic"]["checks"])
    return np.array(Xa), np.array(Xc), np.array(yA), np.array(yC)


def fit_static(points, use_nnls=False):
    Xa, Xc, yA, yC = static_rows(points)
    if use_nnls:
        cA, _ = nnls(Xa, yA)
        cC, _ = nnls(Xc, yC)
    else:
        cA = np.linalg.lstsq(Xa, yA, rcond=None)[0]
        cC = np.linalg.lstsq(Xc, yC, rcond=None)[0]
    return {
        "A_features": list(STATIC_A),
        "checks_features": list(STATIC_C),
        "A_coef": {k: float(v) for k, v in
                   zip(["const"] + list(STATIC_A), cA)},
        "checks_coef": {k: float(v) for k, v in
                        zip(["const"] + list(STATIC_C), cC)},
        "train_A_rmse_rel": float(np.sqrt(np.mean(
            ((Xa @ cA - yA) / yA) ** 2))),
        "train_checks_rmse_rel": float(np.sqrt(np.mean(
            ((Xc @ cC - yC) / yC) ** 2))),
    }


def predict_dynamic(static, structure, template):
    A = static["A_coef"]["const"] + sum(
        static["A_coef"][k] * _derived(structure, k)
        for k in static["A_features"])
    checks = static["checks_coef"]["const"] + sum(
        static["checks_coef"][k] * _derived(structure, k)
        for k in static["checks_features"])
    dy = dict(template)
    dy["A"] = max(A, 0.0)
    dy["checks"] = max(checks, 0.0)
    w = structure["active_words"]
    settle = dy.get("calls", 1.0) or 1.0
    dy["chunk_calls"] = settle * max(1, math.ceil(w / 4))
    return dy


def report_holdout(points, train_idx, test_idx, use_nnls=True):
    train = [points[i] for i in train_idx]
    test = [points[i] for i in test_idx]
    model = fit_linear(train, use_nnls=use_nnls)
    out = {"train_n": len(train), "test_n": len(test), "points": []}
    for p in test:
        pred = apply_model(model, p)
        actual = p["wall"] / p["dynamic"]["steps"]
        out["points"].append({
            "name": p["name"],
            "actual_us_step": actual * 1e6,
            "pred_us_step": pred * 1e6,
            "rel_err": (pred - actual) / actual,
        })
    errs = np.array([abs(x["rel_err"]) for x in out["points"]])
    out["max_abs_rel_err"] = float(errs.max()) if len(errs) else 0.0
    out["mean_abs_rel_err"] = float(errs.mean()) if len(errs) else 0.0
    out["within_20pct"] = bool(np.all(errs <= 0.20)) if len(errs) else True
    out["model"] = model
    return out


def topk_hit(points, preds):
    actual_best = min(points, key=lambda p: p["wall"])["name"]
    order = [p["name"] for p in sorted(points,
                                       key=lambda p: preds[p["name"]])]
    return {"actual_best": actual_best, "pred_order": order,
            "top1": order[0] == actual_best,
            "top2": actual_best in order[:2],
            "top3": actual_best in order[:3]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True,
                    help="comma-separated JSON files, each a list of points")
    ap.add_argument("--holdout", default="",
                    help="comma-separated point names held out")
    ap.add_argument("--out", default=None)
    ap.add_argument("--ols", action="store_true")
    args = ap.parse_args(argv)
    points = []
    for path in args.dataset.split(","):
        with open(path) as f:
            points.extend(json.load(f))
    for p in points:
        p["name"] = p.get("name") or p["params"].get("name") or "?"
    hold = set(x for x in args.holdout.split(",") if x)
    test_idx = [i for i, p in enumerate(points) if p["name"] in hold]
    train_idx = [i for i, p in enumerate(points) if p["name"] not in hold]
    model = fit_linear([points[i] for i in train_idx],
                       use_nnls=not args.ols)
    static = fit_static([points[i] for i in train_idx])
    result = {"n": len(points), "model": model, "static": static}
    if test_idx:
        result["holdout"] = report_holdout(points, train_idx, test_idx,
                                           use_nnls=not args.ols)
        preds = {p["name"]: apply_model(model, p)
                 for p in points}
        result["holdout"]["ranking"] = topk_hit(
            [points[i] for i in test_idx], preds)
    # All-point model for reuse.
    result["full_model"] = fit_linear(points, use_nnls=not args.ols)
    result["full_static"] = fit_static(points)
    preds = {p["name"]: apply_model(result["full_model"], p) for p in points}
    result["full_ranking"] = topk_hit(points, preds)
    text = json.dumps(result, indent=1)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
