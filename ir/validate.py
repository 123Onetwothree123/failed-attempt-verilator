#!/usr/bin/env python3
"""Strict validator for the frozen gsim-sv-ir schema (docs/IR.md, version 1)."""

import argparse
import json
import sys

FORMAT = "gsim-sv-ir"
VERSION = 1

VAR_KINDS = {"input", "output", "wire", "reg", "mem"}
ARITY = {
    "not": 1, "neg": 1, "lognot": 1,
    "redand": 1, "redor": 1, "redxor": 1,
    "sext": 1, "zext": 1, "slice": 1, "replicate": 1,
    "and": 2, "or": 2, "xor": 2,
    "add": 2, "sub": 2, "mul": 2, "div": 2, "mod": 2,
    "shl": 2, "shr": 2, "sar": 2,
    "eq": 2, "ne": 2, "lt": 2, "le": 2, "gt": 2, "ge": 2,
    "logand": 2, "logor": 2,
    "mux": 3,
}
SINKS = {"reg_next", "mem_write", "fwrite", "display", "finish",
         "unsupported"}
SOURCES = {"const", "var"}
COMPARE = {"eq", "ne", "lt", "le", "gt", "ge", "logand", "logor", "lognot",
           "redand", "redor", "redxor"}


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _dec(value):
    if not isinstance(value, str):
        return False
    try:
        v = int(value, 10)
    except ValueError:
        return False
    return v >= 0


def validate(ir, allow_unsupported=False):
    errs = []
    if ir.get("format") != FORMAT:
        errs.append("format is not %s" % FORMAT)
    if ir.get("version") != VERSION:
        errs.append("version is not %d" % VERSION)
    for key in ("design", "clock", "reset"):
        if not isinstance(ir.get(key), str) or not ir.get(key):
            errs.append("%s missing" % key)
    if not isinstance(ir.get("reset_active_high"), bool):
        errs.append("reset_active_high is not bool")

    vars_ = ir.get("vars")
    ops = ir.get("ops")
    drivers = ir.get("drivers")
    outputs = ir.get("outputs")
    if not isinstance(vars_, list):
        return ["vars is not a list"]
    if not isinstance(ops, list):
        return ["ops is not a list"]
    if not isinstance(drivers, list):
        return ["drivers is not a list"]
    if not isinstance(outputs, list):
        return ["outputs is not a list"]

    by_id = {}
    names = set()
    top_ids = set()
    for i, v in enumerate(vars_):
        if not isinstance(v, dict):
            errs.append("var %d is not an object" % i)
            continue
        if v.get("id") != i:
            errs.append("var %d id is %r" % (i, v.get("id")))
        vid = v.get("id")
        if not _is_int(vid):
            continue
        if vid in by_id:
            errs.append("duplicate var id %d" % vid)
        by_id[vid] = v
        name = v.get("name")
        if not isinstance(name, str) or not name:
            errs.append("var %d has no name" % vid)
        elif name in names:
            errs.append("duplicate var name %r" % name)
        else:
            names.add(name)
        w = v.get("width")
        if not _is_int(w) or w < 1:
            errs.append("var %d bad width %r" % (vid, w))
        if not isinstance(v.get("signed"), bool):
            errs.append("var %d signed is not bool" % vid)
        kind = v.get("kind")
        if kind not in VAR_KINDS:
            errs.append("var %d bad kind %r" % (vid, kind))
        if not isinstance(v.get("top"), bool):
            errs.append("var %d top is not bool" % vid)
        if v.get("top"):
            top_ids.add(vid)
            if v.get("direction") not in ("input", "output", "inout"):
                errs.append("top var %d bad direction %r"
                            % (vid, v.get("direction")))
            if kind == "wire":
                errs.append("top var %d is wire" % vid)
        else:
            if "direction" in v:
                errs.append("non-top var %d has direction" % vid)
        if kind == "input":
            if not v.get("top"):
                errs.append("var %d input not top" % vid)
            if v.get("direction") != "input":
                errs.append("var %d input direction mismatch" % vid)
            if "init" in v:
                errs.append("var %d input has init" % vid)
        if kind in ("wire", "output"):
            if kind == "output" and not v.get("top"):
                errs.append("var %d output not top" % vid)
            if kind == "wire" and v.get("top"):
                errs.append("var %d wire is top" % vid)
        if kind == "reg":
            if not _dec(v.get("init", "0")):
                errs.append("var %d reg bad init" % vid)
        if kind == "mem":
            arr = v.get("array")
            if not isinstance(arr, dict) or not _is_int(arr.get("depth")) \
                    or arr["depth"] < 1:
                errs.append("var %d bad array" % vid)
            if v.get("top"):
                errs.append("var %d mem is top" % vid)
        else:
            if "array" in v:
                errs.append("var %d non-mem has array" % vid)

    clock = ir.get("clock")
    reset = ir.get("reset")
    clock_ids = [vid for vid, v in by_id.items() if v.get("name") == clock]
    reset_ids = [vid for vid, v in by_id.items() if v.get("name") == reset]
    if len(clock_ids) != 1 or by_id[clock_ids[0]].get("kind") != "input":
        errs.append("clock %r is not a single top input" % clock)
    if len(reset_ids) != 1 or by_id[reset_ids[0]].get("kind") != "input":
        errs.append("reset %r is not a single top input" % reset)

    op_ids = {}
    op_hist = {}
    for i, o in enumerate(ops):
        if not isinstance(o, dict):
            errs.append("op %d is not an object" % i)
            continue
        if o.get("id") != i:
            errs.append("op %d id is %r" % (i, o.get("id")))
        oid = o.get("id")
        if not _is_int(oid):
            continue
        if oid in op_ids:
            errs.append("duplicate op id %d" % oid)
        op_ids[oid] = o
        name = o.get("op")
        op_hist[name] = op_hist.get(name, 0) + 1
        if not isinstance(name, str):
            errs.append("op %d has no op name" % oid)
            continue
        w = o.get("width")
        if not _is_int(w) or w < 1:
            errs.append("op %d bad width %r" % (oid, w))
        if not isinstance(o.get("signed", False), bool):
            errs.append("op %d signed is not bool" % oid)
        args = o.get("args")
        if not isinstance(args, list):
            errs.append("op %d args is not a list" % oid)
            args = []
        for a in args:
            if not _is_int(a) or a < 0 or a >= oid:
                errs.append("op %d bad arg %r" % (oid, a))
        dst = o.get("dst")
        if dst is not None:
            if not _is_int(dst) or dst not in by_id:
                errs.append("op %d bad dst %r" % (oid, dst))
            elif _is_int(w) and by_id[dst].get("width") != w:
                errs.append("op %d dst width mismatch" % oid)
        if "loc" in o and not isinstance(o["loc"], str):
            errs.append("op %d loc is not a string" % oid)

        if name == "const":
            if args:
                errs.append("op %d const has args" % oid)
            if not _dec(o.get("value")):
                errs.append("op %d const bad value %r"
                            % (oid, o.get("value")))
            if dst is not None:
                errs.append("op %d const has dst" % oid)
        elif name == "var":
            if args:
                errs.append("op %d var has args" % oid)
            vid = o.get("var")
            if not _is_int(vid) or by_id.get(vid, {}).get("kind") not in \
                    ("input", "reg"):
                errs.append("op %d var %r is not input/reg" % (oid, vid))
            if dst is not None:
                errs.append("op %d var has dst" % oid)
        elif name == "reg_next":
            if len(args) != 1:
                errs.append("op %d reg_next arity" % oid)
            vid = o.get("reg")
            if not _is_int(vid) or by_id.get(vid, {}).get("kind") != "reg":
                errs.append("op %d reg_next reg %r invalid" % (oid, vid))
            if dst is not None:
                errs.append("op %d reg_next has dst" % oid)
        elif name == "mem_read":
            if len(args) != 1:
                errs.append("op %d mem_read arity" % oid)
            vid = o.get("mem")
            v = by_id.get(vid)
            if not v or v.get("kind") != "mem":
                errs.append("op %d mem_read mem %r invalid" % (oid, vid))
            elif v.get("width") != w:
                errs.append("op %d mem_read width" % oid)
        elif name == "mem_write":
            if len(args) != 3:
                errs.append("op %d mem_write arity" % oid)
            vid = o.get("mem")
            v = by_id.get(vid)
            if not v or v.get("kind") != "mem":
                errs.append("op %d mem_write mem %r invalid" % (oid, vid))
            elif v.get("width") != w:
                errs.append("op %d mem_write width" % oid)
            if dst is not None:
                errs.append("op %d mem_write has dst" % oid)
        elif name in ("fwrite", "display"):
            if args:
                errs.append("op %d %s has args" % (oid, name))
            fa = o.get("fmt_args")
            if not isinstance(fa, list):
                errs.append("op %d %s fmt_args" % (oid, name))
            else:
                for a in fa:
                    if not _is_int(a) or a < 0 or a >= oid:
                        errs.append("op %d bad fmt_arg %r" % (oid, a))
            if not isinstance(o.get("format"), str):
                errs.append("op %d %s format" % (oid, name))
            if name == "fwrite":
                if not _is_int(o.get("fd")):
                    errs.append("op %d fwrite fd" % oid)
                en = o.get("enable")
                if en is not None:
                    if not _is_int(en) or en < 0 or en >= oid:
                        errs.append("op %d bad enable %r" % (oid, en))
                    elif op_ids.get(en, {}).get("width") != 1:
                        errs.append("op %d enable not 1 bit" % oid)
            if dst is not None:
                errs.append("op %d %s has dst" % (oid, name))
        elif name == "finish":
            if args or dst is not None:
                errs.append("op %d finish fields" % oid)
        elif name == "unsupported":
            if args or not isinstance(o.get("reason"), str) or \
                    not o.get("reason"):
                errs.append("op %d unsupported fields" % oid)
            elif not allow_unsupported:
                errs.append("op %d unsupported: %s" % (oid, o["reason"]))
        elif name == "concat":
            if not args:
                errs.append("op %d concat arity" % oid)
            if all(_is_int(a) and a in op_ids for a in args) and _is_int(w):
                total = sum(op_ids[a].get("width", 0) for a in args)
                if total != w:
                    errs.append("op %d concat width %d != %d"
                                % (oid, total, w))
        elif name == "replicate":
            if len(args) != 1:
                errs.append("op %d replicate arity" % oid)
            c = o.get("count")
            if not _is_int(c) or c < 1:
                errs.append("op %d replicate count" % oid)
            elif _is_int(w) and args and args[0] in op_ids and \
                    op_ids[args[0]].get("width", 0) * c != w:
                errs.append("op %d replicate width" % oid)
        elif name == "slice":
            if len(args) != 1:
                errs.append("op %d slice arity" % oid)
            lsb = o.get("lsb")
            if not _is_int(lsb) or lsb < 0:
                errs.append("op %d slice lsb" % oid)
            elif args and args[0] in op_ids and _is_int(w):
                aw = op_ids[args[0]].get("width", 0)
                if lsb + w > aw:
                    errs.append("op %d slice out of range" % oid)
        elif name in ("sext", "zext"):
            if len(args) != 1:
                errs.append("op %d %s arity" % (oid, name))
            elif args[0] in op_ids and _is_int(w) and \
                    op_ids[args[0]].get("width", 0) > w:
                errs.append("op %d %s shrinks width" % (oid, name))
            if name == "sext" and not o.get("signed", False):
                errs.append("op %d sext not signed" % oid)
        elif name in ARITY:
            if len(args) != ARITY[name]:
                errs.append("op %d %s arity %d != %d"
                            % (oid, name, len(args), ARITY[name]))
            if name == "mux" and args and args[0] in op_ids and \
                    op_ids[args[0]].get("width") != 1:
                errs.append("op %d mux cond not 1 bit" % oid)
            if name in COMPARE and _is_int(w) and w != 1:
                errs.append("op %d %s result width %d" % (oid, name, w))
        else:
            errs.append("op %d unknown op %r" % (oid, name))

        for a in args + (o.get("fmt_args") or []) + \
                ([o["enable"]] if _is_int(o.get("enable")) else []):
            if a in op_ids:
                an = op_ids[a].get("op")
                if an == "unsupported":
                    errs.append("op %d uses unsupported %d" % (oid, a))
                if an in ("reg_next", "mem_write", "fwrite", "display",
                          "finish"):
                    errs.append("op %d uses sink op %d" % (oid, a))

    driver_vars = set()
    for i, d in enumerate(drivers):
        if not isinstance(d, dict):
            errs.append("driver %d is not an object" % i)
            continue
        vid = d.get("var")
        oid = d.get("op")
        if not _is_int(vid) or vid not in by_id:
            errs.append("driver %d bad var %r" % (i, vid))
            continue
        if vid in driver_vars:
            errs.append("duplicate driver for var %d" % vid)
        driver_vars.add(vid)
        v = by_id[vid]
        if v.get("kind") not in ("wire", "output"):
            errs.append("driver %d target kind %r" % (i, v.get("kind")))
        if not _is_int(oid) or oid not in op_ids:
            errs.append("driver %d bad op %r" % (i, oid))
            continue
        if op_ids[oid].get("op") in SINKS:
            errs.append("driver %d op %d is sink" % (i, oid))
        if op_ids[oid].get("width") != v.get("width"):
            errs.append("driver %d op width mismatch" % i)
    for vid, v in by_id.items():
        if v.get("kind") in ("wire", "output") and vid not in driver_vars:
            errs.append("var %d %s has no driver" % (vid, v.get("kind")))
        if v.get("kind") in ("input", "reg", "mem") and vid in driver_vars:
            errs.append("var %d %s has a driver" % (vid, v.get("kind")))

    reg_next = {}
    for oid, o in op_ids.items():
        if o.get("op") == "reg_next":
            vid = o.get("reg")
            if vid in reg_next:
                errs.append("duplicate reg_next for var %r" % vid)
            reg_next[vid] = oid
    for vid, v in by_id.items():
        if v.get("kind") == "reg" and vid not in reg_next:
            errs.append("reg %d has no reg_next" % vid)

    for i, vid in enumerate(outputs):
        if not _is_int(vid) or vid not in by_id:
            errs.append("outputs[%d] bad var %r" % (i, vid))
        elif not by_id[vid].get("top"):
            errs.append("outputs[%d] var %d not top" % (i, vid))
    if outputs != sorted(outputs):
        errs.append("outputs not sorted")
    if len(set(outputs)) != len(outputs):
        errs.append("outputs has duplicates")
    if set(outputs) != top_ids:
        errs.append("outputs does not match top vars")

    stats = ir.get("stats")
    if not isinstance(stats, dict):
        errs.append("stats is not an object")
    else:
        if stats.get("n_vars") != len(vars_):
            errs.append("stats.n_vars mismatch")
        if stats.get("n_ops") != len(ops):
            errs.append("stats.n_ops mismatch")
        if stats.get("n_regs") != sum(1 for v in by_id.values()
                                      if v.get("kind") == "reg"):
            errs.append("stats.n_regs mismatch")
        if stats.get("n_mems") != sum(1 for v in by_id.values()
                                      if v.get("kind") == "mem"):
            errs.append("stats.n_mems mismatch")
        hist = stats.get("op_hist")
        if isinstance(hist, dict) and hist != op_hist:
            errs.append("stats.op_hist mismatch")

    return errs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("ir")
    ap.add_argument("--allow-unsupported", action="store_true")
    args = ap.parse_args(argv)
    with open(args.ir, "r", encoding="utf-8") as f:
        ir = json.load(f)
    errs = validate(ir, allow_unsupported=args.allow_unsupported)
    if errs:
        for e in errs[:50]:
            sys.stderr.write("IR-INVALID: %s\n" % e)
        sys.stderr.write("%d error(s)\n" % len(errs))
        return 1
    print("IR-OK %s: %d vars, %d ops, %d drivers"
          % (args.ir, len(ir["vars"]), len(ir["ops"]), len(ir["drivers"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
