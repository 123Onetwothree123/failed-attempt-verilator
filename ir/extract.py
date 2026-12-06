#!/usr/bin/env python3
"""G1 graph extractor: Verilator --json-only netlist -> gsim-sv-ir JSON.

Reads one or more .tree.json files (optionally with a .tree.meta.json beside
them) and emits the frozen IR from docs/IR.md.  A --verilator-json mode runs
the verilator_bin frontend first.
"""

import argparse
import json
import os
import re
import resource
import subprocess
import sys
import time

FORMAT = "gsim-sv-ir"
VERSION = 1

COMPARE_OPS = {
    "EQ": ("eq", False), "NEQ": ("ne", False),
    "LT": ("lt", False), "LTS": ("lt", True),
    "LTE": ("le", False), "LTES": ("le", True),
    "GT": ("gt", False), "GTS": ("gt", True),
    "GTE": ("ge", False), "GTES": ("ge", True),
}

BINOPS = {
    "ADD": "add", "SUB": "sub", "MUL": "mul",
    "DIV": "div", "DIVS": "div",
    "MODDIV": "mod", "MODDIVS": "mod",
    "AND": "and", "OR": "or", "XOR": "xor",
    "SHIFTL": "shl", "SHIFTR": "shr", "SHIFTRS": "sar",
    "LOGAND": "logand", "LOGOR": "logor",
}

UNOPS = {"NOT": "not", "NEGATE": "neg", "LOGNOT": "lognot"}

REDOPS = {"REDOR": "redor", "REDAND": "redand", "REDXOR": "redxor"}

IGNORED_STMTS = {"DISPLAY", "STOP", "FINISH", "SFORMATF", "TIME",
                 "SCOPENAME", "COMMENT", "CCOMMENT"}

IGNORED_SKIP_KEYS = ("dtypep", "varp", "modp", "modVarp", "typep",
                     "refDTypep", "childDTypep")


class ExtractionError(Exception):
    pass


def parse_const(name):
    """Return (value, signed, has_unknown) for a Verilator CONST name."""
    s = name
    neg = False
    if s.startswith("-"):
        neg = True
        s = s[1:]
    m = re.match(r"^(\d+)?'([sS]?)([bodh])(.*)$", s)
    if m:
        width = int(m.group(1)) if m.group(1) else None
        sflag, base, digits = m.group(2), m.group(3), m.group(4)
    else:
        m2 = re.match(r"^'([sS]?)([bodh])(.*)$", s)
        if m2:
            width = None
            sflag, base, digits = m2.groups()
        else:
            m3 = re.match(r"^'([01xzXZ])(.*)$", s)
            if m3:
                return (0, False, m3.group(1).lower() in "xz")
            raise ExtractionError("unparseable constant: %r" % name)
    signed = bool(sflag)
    base = base.lower()
    has_unknown = False
    value = 0
    if base == "b":
        for ch in digits:
            if ch in "xXzZ?":
                has_unknown = True
                value = (value << 1) | 0
            elif ch in "01":
                value = (value << 1) | int(ch)
    elif base == "o":
        for ch in digits:
            if ch in "xXzZ?":
                has_unknown = True
                value = (value << 3) | 0
            elif ch in "01234567":
                value = (value << 3) | int(ch, 8)
    elif base == "d":
        for ch in digits:
            if ch in "xXzZ?":
                has_unknown = True
                value = value * 10
            elif ch in "0123456789":
                value = value * 10 + int(ch)
    elif base == "h":
        for ch in digits:
            if ch in "xXzZ?":
                has_unknown = True
                value = (value << 4) | 0
            elif ch in "0123456789abcdefABCDEF":
                value = (value << 4) | int(ch, 16)
    else:
        raise ExtractionError("bad base in %r" % name)
    if neg:
        if width is None:
            width = 32
        value = (-value) & ((1 << width) - 1)
    return value, signed, has_unknown


def const_wild_mask(name, wildcards):
    s = name
    if s.startswith("-"):
        s = s[1:]
    m = re.match(r"^(\d+)?'[sS]?([bodh])(.*)$", s)
    if not m:
        return 0, 0
    base = m.group(2).lower()
    digits = m.group(3)
    keep = 0
    seen = 0
    for ch in digits:
        if base == "b":
            step, full = 1, 1
        elif base == "o":
            step, full = 3, 7
        elif base == "d":
            step, full = 0, 9
        else:
            step, full = 4, 15
        if base == "d":
            keep = keep * 10 + (full if ch not in wildcards else 0)
        else:
            keep = (keep << step) | (full if ch not in wildcards else 0)
        seen += 1
    return keep, (1 << (len(digits) * {"b": 1, "o": 3, "d": 1,
                                       "h": 4}[base])) - 1


class TypeTable:
    def __init__(self, netlist):
        self.by_addr = {}
        misc = netlist.get("miscsp") or []
        for entry in misc:
            if entry.get("type") == "TYPETABLE":
                for t in entry.get("typesp") or []:
                    self.by_addr[t.get("addr")] = t

    def resolve(self, addr):
        if addr is None or addr not in self.by_addr:
            return {"width": 1, "signed": False, "mem": 0}
        t = self.by_addr[addr]
        ty = t.get("type")
        if ty == "UNPACKARRAYDTYPE":
            depth = 1
            rng = t.get("rangep") or t.get("declRangep")
            if rng:
                depth = self._range_size(rng[0])
            else:
                rng = t.get("declRange")
                if rng:
                    depth = self._range_size_str(rng)
            sub = self.resolve(t.get("refDTypep"))
            return {"width": sub["width"], "signed": sub["signed"],
                    "mem": depth, "elem": sub}
        if ty == "PACKARRAYDTYPE":
            sub = self.resolve(t.get("refDTypep"))
            width = sub["width"]
            rng = t.get("rangep")
            if rng:
                width = self._range_size(rng[0]) * width
            return {"width": width, "signed": sub["signed"], "mem": 0}
        rng = t.get("range")
        width = self._range_size_str(rng) if rng is not None else 1
        return {"width": width, "signed": "signed" in t, "mem": 0}

    @staticmethod
    def _range_size(rng):
        left = rng.get("leftp") or []
        right = rng.get("rightp") or []
        hi = lo = 0
        if left and left[0].get("type") == "CONST":
            hi, _, _ = parse_const(left[0]["name"])
        if right and right[0].get("type") == "CONST":
            lo, _, _ = parse_const(right[0]["name"])
        return abs(hi - lo) + 1

    @staticmethod
    def _range_size_str(rng):
        m = re.match(r"^\s*\[?\s*(-?\d+)\s*:\s*(-?\d+)\s*\]?\s*$", rng)
        if m:
            return abs(int(m.group(1)) - int(m.group(2))) + 1
        return 1


class UnionFind:
    def __init__(self):
        self.parent = {}

    def add(self, x):
        if x not in self.parent:
            self.parent[x] = x

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


class Signal:
    __slots__ = ("name", "width", "signed", "var_type", "direction",
                 "is_top", "is_mem", "depth")

    def __init__(self, name, node, typ):
        self.name = name
        self.var_type = node.get("varType")
        self.direction = (node.get("direction") or "NONE").upper()
        self.is_top = bool(node.get("isPrimaryIO"))
        self.is_mem = typ.get("mem", 0) > 0
        self.depth = typ.get("mem", 0)
        self.width = typ["width"]
        self.signed = typ["signed"]


class Netlist:
    def __init__(self, tree_path, meta_path=None, top=None, clock="clock",
                 reset="reset"):
        self.top = top
        self.clock = clock
        self.reset = reset
        self.files = {}
        with open(tree_path, "r", encoding="utf-8") as f:
            self.netlist = json.load(f)
        if meta_path and os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            for fid, info in (meta.get("files") or {}).items():
                self.files[fid] = info.get("filename") or info.get("realpath")
        self.types = TypeTable(self.netlist)
        self.mods = {}
        for m in self.netlist.get("modulesp") or []:
            self.mods[m["name"]] = m
        if self.top is None:
            self.top = self.netlist["modulesp"][0]["name"]

    def loc(self, locstr):
        if not locstr or "," not in locstr:
            return None
        fid, rest = locstr.split(",", 1)
        line = rest.split(":", 1)[0]
        fname = self.files.get(fid)
        if fname is None:
            return None
        return "%s:%s" % (os.path.basename(fname), line)

    def dtype(self, node):
        return self.types.resolve(node.get("dtypep"))


class Elaborator:
    def __init__(self, netlist):
        self.nl = netlist
        self.signals = []
        self.sig_index = {}
        self.uf = UnionFind()
        self.statements = []
        self.pin_conns = []
        self.var_instances = {}
        self.fwrite = None
        self.is_verif = set()
        self.initials = []
        self.timing = False
        self.always_fids = set()
        self.local_sig_idxs = set()

    @staticmethod
    def _verif(name):
        return ("Verification" in name) or ("Assert" in name)

    def elaborate(self):
        for name in self.nl.mods:
            if self._verif(name):
                self.is_verif.add(name)
        top = self.nl.mods.get(self.nl.top)
        if top is None:
            raise ExtractionError("unknown top module %s" % self.nl.top)
        self._module(top, "")
        self.timing = self._scan_timing()
        return self

    def _new_signal(self, path, var_node, suffix=""):
        name = var_node.get("name")
        if name.startswith("_RANDOM"):
            return None
        typ = self.nl.dtype(var_node)
        flat = ((path + "." + name) if path else name) + suffix
        if flat in self.sig_index:
            return self.sig_index[flat]
        idx = len(self.signals)
        self.signals.append(Signal(flat, var_node, typ))
        self.sig_index[flat] = idx
        self.uf.add(idx)
        return idx

    def _collect_local_vars(self, node, path, sigmap, out):
        if isinstance(node, dict):
            if node.get("type") == "VAR":
                addr = node.get("addr")
                sfx = "__L" + re.sub(r"[^A-Za-z0-9_]", "", addr or "")
                idx = self._new_signal(path, node, sfx)
                if idx is not None:
                    sigmap[addr] = idx
                    out.append(idx)
                    self.local_sig_idxs.add(idx)
                    self.var_instances.setdefault(addr, []).append(idx)
                return
            for k, v in node.items():
                if k in IGNORED_SKIP_KEYS:
                    continue
                self._collect_local_vars(v, path, sigmap, out)
        elif isinstance(node, list):
            for x in node:
                self._collect_local_vars(x, path, sigmap, out)

    @staticmethod
    def _loc_fid(locstr):
        if isinstance(locstr, str) and "," in locstr:
            return locstr.split(",", 1)[0]
        return None

    @staticmethod
    def _strip_source(text):
        out = []
        i = 0
        n = len(text)
        while i < n:
            c = text[i]
            if c == "/" and i + 1 < n and text[i + 1] == "/":
                j = text.find("\n", i)
                if j < 0:
                    break
                out.append("\n")
                i = j + 1
            elif c == "/" and i + 1 < n and text[i + 1] == "*":
                j = text.find("*/", i + 2)
                if j < 0:
                    break
                out.append("\n" * text.count("\n", i, j + 2))
                i = j + 2
            elif c == '"':
                i += 1
                while i < n:
                    if text[i] == "\\":
                        i += 2
                        continue
                    if text[i] == '"':
                        i += 1
                        break
                    if text[i] == "\n":
                        out.append("\n")
                    i += 1
            else:
                out.append(c)
                i += 1
        return "".join(out)

    def _scan_timing(self):
        delay_re = re.compile(r"#\s*(?:\d|'|\$|[A-Za-z_])")
        for fid in self.always_fids:
            fname = self.nl.files.get(fid)
            if not fname or not os.path.isfile(fname):
                continue
            try:
                with open(fname, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            for line in self._strip_source(text).splitlines():
                if line.lstrip().startswith("`"):
                    continue
                if delay_re.search(line):
                    return True
                if re.search(r"\$(?:time|stime|realtime)\b", line):
                    return True
        return False

    def _module(self, mod, path):
        if mod["name"] in self.is_verif:
            for stmt in mod.get("stmtsp") or []:
                if stmt.get("type") == "ALWAYS":
                    self._scan_fwrite(stmt, {})
            return {}
        sigmap = {}
        for stmt in mod.get("stmtsp") or []:
            if stmt.get("type") == "VAR":
                idx = self._new_signal(path, stmt)
                if idx is not None:
                    sigmap[stmt.get("addr")] = idx
                    self.var_instances.setdefault(stmt.get("addr"), []) \
                        .append(idx)
        for stmt in mod.get("stmtsp") or []:
            t = stmt.get("type")
            if t == "ALWAYS":
                fid = self._loc_fid(stmt.get("loc"))
                if fid:
                    self.always_fids.add(fid)
                bsigmap = dict(sigmap)
                locals_ = []
                self._collect_local_vars(stmt, path, bsigmap, locals_)
                self._scan_fwrite(stmt, bsigmap)
                self.statements.append((bsigmap, stmt, locals_))
            elif t == "CELL":
                child = self.nl.mods.get(stmt.get("modName"))
                if child is None:
                    raise ExtractionError("unknown module %s"
                                          % stmt.get("modName"))
                cpath = (path + "." + stmt["name"]) if path else stmt["name"]
                csigmap = self._module(child, cpath)
                for pin in stmt.get("pinsp") or []:
                    self._connect(sigmap, csigmap, pin)
            elif t == "INITIAL":
                self.initials.append((sigmap, stmt))
        return sigmap

    def _connect(self, sigmap, csigmap, pin):
        child_idx = csigmap.get(pin.get("modVarp"))
        ex = pin.get("exprp")
        if child_idx is None or not isinstance(ex, list) or not ex:
            return
        expr = ex[0]
        direction = self.signals[child_idx].direction
        if expr.get("type") == "VARREF":
            parent_idx = sigmap.get(expr.get("varp"))
            if parent_idx is not None:
                pw = self.signals[parent_idx].width
                cw = self.signals[child_idx].width
                if pw == cw:
                    self.uf.union(child_idx, parent_idx)
                    return
                self.pin_conns.append((child_idx, expr, sigmap, direction,
                                       "width"))
                return
        self.pin_conns.append((child_idx, expr, sigmap, direction, None))

    def _scan_fwrite(self, node, sigmap, found=None):
        if found is None:
            found = []
            self._scan_fwrite(node, sigmap, found)
            if found and self.fwrite is None:
                self.fwrite = found[0]
            return
        if isinstance(node, dict):
            if node.get("type") == "DISPLAY" and node.get("filep"):
                found.append((node, sigmap))
                return
            for k, v in node.items():
                if k in IGNORED_SKIP_KEYS:
                    continue
                self._scan_fwrite(v, sigmap, found)
        elif isinstance(node, list):
            for x in node:
                self._scan_fwrite(x, sigmap, found)


class IRBuilder:
    def __init__(self, elaborator):
        self.el = elaborator
        self.nl = elaborator.nl
        self.ops = []
        self.var_ops = {}
        self.driver_ops = {}
        self.reg_next_ops = {}
        self.const_cache = {}
        self.unsupported = []
        self._reported = set()
        self._comb_cache = {}
        self._ff_cache = {}
        self._building = set()
        self._var_ids = {}
        self._groups = {}
        self._rep = {}
        self._meta = {}
        self._kind = {}
        self.blocks = []
        self.comb_block = {}
        self.dly_block = {}
        self.cont_pieces = {}
        self.pin_rhs = {}
        self.pin_out = []
        self._sources = {}
        self.init_consts = {}
        self.latch_vars = set()


    def canonical(self):
        groups = {}
        for i in range(len(self.el.signals)):
            r = self.el.uf.find(i)
            groups.setdefault(r, []).append(i)
        order = []
        for r, members in groups.items():
            tops = [m for m in members if self.el.signals[m].is_top]
            rep = min(tops or members, key=lambda m: self.el.signals[m].name)
            order.append((self.el.signals[rep].name, rep, members))
        order.sort(key=lambda x: x[0])
        for vid, (_, rep, members) in enumerate(order):
            self._groups[vid] = sorted(members,
                                       key=lambda m: self.el.signals[m].name)
            self._rep[vid] = rep
            for m in members:
                self._var_ids[m] = vid

    def _vid(self, sigmap, varp):
        idx = sigmap.get(varp) if sigmap is not None else None
        if idx is None:
            return None
        return self._var_ids.get(idx)

    def var_id(self, sig_idx):
        return self._var_ids[sig_idx]

    def _members(self, vid):
        return self._groups.get(vid, [])

    def _width(self, vid):
        if vid in self._meta:
            return self._meta[vid]["width"]
        return self.el.signals[self._rep[vid]].width

    def _top_member(self, vid):
        tops = [m for m in self._members(vid) if self.el.signals[m].is_top]
        return tops[0] if tops else None

    def kind_of(self, vid):
        return self._kind[vid]

    def _classify(self):
        for vid, members in self._groups.items():
            top = self._top_member(vid)
            sig = self.el.signals[top if top is not None else self._rep[vid]]
            mem = any(self.el.signals[m].is_mem for m in members)
            if mem:
                kind = "mem"
            elif vid in self.dly_block:
                kind = "reg"
            elif top is not None and sig.direction == "INPUT":
                kind = "input"
            elif top is not None and sig.direction == "OUTPUT":
                kind = "output"
            else:
                kind = "wire"
            self._kind[vid] = kind
            self._meta[vid] = {
                "name": sig.name, "width": sig.width, "signed": sig.signed,
                "depth": max(self.el.signals[m].depth for m in members),
                "top": top is not None,
                "direction": sig.direction.lower() if top is not None else None,
            }


    def add_op(self, op, width, signed, args, **extra):
        d = {"op": op, "width": width, "signed": bool(signed),
             "args": list(args)}
        d.update(extra)
        self.ops.append(d)
        return len(self.ops) - 1

    def const_op(self, value, width, signed=False):
        key = (value, width, bool(signed))
        if key in self.const_cache:
            return self.const_cache[key]
        h = self.add_op("const", width, signed, [], value=str(value))
        self.const_cache[key] = h
        return h

    def unsupported_op(self, width, reason):
        self.unsupported.append(reason)
        return self.add_op("unsupported", width, False, [], reason=reason)

    def _report(self, reason):
        if reason in self._reported:
            return
        self._reported.add(reason)
        self.unsupported_op(1, reason)

    def var_op(self, vid):
        if vid in self.var_ops:
            return self.var_ops[vid]
        m = self._meta[vid]
        h = self.add_op("var", m["width"], m["signed"], [], var=vid)
        self.var_ops[vid] = h
        return h

    def _slice_op(self, src, lsb, width, signed=None):
        if width <= 0:
            return self.const_op(0, max(width, 0))
        s = self._meta_signed(src) if signed is None else signed
        if lsb == 0 and self.ops[src]["width"] == width:
            return src
        return self.add_op("slice", width, s, [src], lsb=lsb)

    def _meta_signed(self, oid):
        return bool(self.ops[oid].get("signed", False))

    def _zext_to(self, op, width):
        cur = self.ops[op]["width"]
        if cur == width:
            return op
        if cur > width:
            return self._slice_op(op, 0, width)
        return self.add_op("zext", width, self._meta_signed(op), [op])

    def _sext_to(self, op, width):
        cur = self.ops[op]["width"]
        if cur == width:
            return op
        if cur > width:
            return self._slice_op(op, 0, width)
        return self.add_op("sext", width, True, [op])

    def _cond1(self, op):
        if self.ops[op]["width"] == 1:
            return op
        if self.ops[op]["width"] == 0:
            return self.const_op(0, 1)
        return self.add_op("redor", 1, False, [op])

    def value_of(self, vid):
        kind = self.kind_of(vid)
        if kind in ("input", "reg"):
            return self.var_op(vid)
        if kind == "mem":
            return self.unsupported_op(self._meta[vid]["width"],
                                       "direct read of memory signal")
        return self.build_driver(vid)

    def _value_of_sig(self, sigmap, varp, width):
        vid = self._vid(sigmap, varp)
        if vid is None:
            return self.unsupported_op(width, "unresolved varref")
        return self.value_of(vid)


    def eval_expr(self, node, sigmap, local=None):
        t = node.get("type")
        dtype = self.nl.dtype(node)
        width = dtype["width"]
        signed = dtype["signed"]
        loc = self.nl.loc(node.get("loc"))
        local = local or {}

        if t == "CONST":
            val, sgn, _ = parse_const(node.get("name"))
            return self.const_op(val, width, sgn)

        if t == "CRESET":
            return self.const_op(0, width)

        if t == "VARREF":
            vid = self._vid(sigmap, node.get("varp"))
            if vid is None:
                return self.unsupported_op(width, "unresolved varref %s"
                                           % node.get("name"))
            if vid in local:
                return local[vid]
            return self.value_of(vid)

        if t == "VARXREF":
            vid = self._resolve_xref(node)
            if vid is None:
                return self.unsupported_op(width, "unresolved varxref %s"
                                           % node.get("name"))
            if vid in local:
                return local[vid]
            return self.value_of(vid)

        if t == "COND":
            c = self._cond1(self.eval_expr(node["condp"][0], sigmap, local))
            th = self.eval_expr(node["thenp"][0], sigmap, local)
            el = self.eval_expr(node["elsep"][0], sigmap, local)
            return self.add_op("mux", width, signed, [c, th, el], loc=loc)

        if t == "SEL":
            frm = self.eval_expr(node["fromp"][0], sigmap, local)
            if self._is_const(node.get("lsbp")):
                lsb = self._const_int(node.get("lsbp"))
                return self.add_op("slice", width, signed, [frm], lsb=lsb,
                                   loc=loc)
            lsb = self.eval_expr(node["lsbp"][0], sigmap, local)
            shifted = self.add_op("shr", self.ops[frm]["width"], False,
                                  [frm, lsb], loc=loc)
            return self.add_op("slice", width, signed, [shifted], lsb=0,
                               loc=loc)

        if t == "CONCAT":
            leaves = []
            self._collect_concat(node, sigmap, local, leaves)
            return self.add_op("concat", width, signed, leaves, loc=loc)

        if t == "REPLICATE":
            src = self.eval_expr(node["srcp"][0], sigmap, local)
            count = self._const_int(node.get("countp"))
            return self.add_op("replicate", width, signed, [src], count=count,
                               loc=loc)

        if t in ("EXTEND", "EXTENDS"):
            child = self.eval_expr(node["lhsp"][0], sigmap, local)
            op = "sext" if t == "EXTENDS" else "zext"
            sgn = True if op == "sext" else signed
            return self.add_op(op, width, sgn, [child], loc=loc)

        if t == "ARRAYSEL":
            frm = node["fromp"][0]
            mem_vid = self._vid(sigmap, frm.get("varp"))
            addr = self.eval_expr(node["bitp"][0], sigmap, local)
            if mem_vid is None or self.kind_of(mem_vid) != "mem":
                return self.unsupported_op(width, "arraysel on non-memory")
            h = self.add_op("mem_read", width, signed, [addr], mem=mem_vid,
                            loc=loc)
            return h

        if t in COMPARE_OPS:
            a = self.eval_expr(node["lhsp"][0], sigmap, local)
            b = self.eval_expr(node["rhsp"][0], sigmap, local)
            op, sgn = COMPARE_OPS[t]
            return self.add_op(op, 1, sgn, [a, b], loc=loc)

        if t in BINOPS:
            a = self.eval_expr(node["lhsp"][0], sigmap, local)
            b = self.eval_expr(node["rhsp"][0], sigmap, local)
            op = BINOPS[t]
            sgn = signed
            if t in ("DIVS", "MODDIVS", "SHIFTRS"):
                sgn = True
            return self.add_op(op, width, sgn, [a, b], loc=loc)

        if t in UNOPS:
            a = self.eval_expr(node["lhsp"][0], sigmap, local)
            return self.add_op(UNOPS[t], width, signed, [a], loc=loc)

        if t in REDOPS:
            a = self.eval_expr(node["lhsp"][0], sigmap, local)
            return self.add_op(REDOPS[t], 1, False, [a], loc=loc)

        if t in IGNORED_STMTS:
            return self.unsupported_op(width, "ignored construct %s" % t)

        return self.unsupported_op(width, "unknown expression %s" % t)

    def _collect_concat(self, node, sigmap, local, leaves):
        if node.get("type") == "CONCAT":
            self._collect_concat(node["lhsp"][0], sigmap, local, leaves)
            self._collect_concat(node["rhsp"][0], sigmap, local, leaves)
        else:
            leaves.append(self.eval_expr(node, sigmap, local))

    @staticmethod
    def _is_const(lst):
        return isinstance(lst, list) and lst and lst[0].get("type") == "CONST"

    def _const_int(self, lst):
        if self._is_const(lst):
            return parse_const(lst[0]["name"])[0]
        return 0

    def _resolve_xref(self, node):
        insts = self.el.var_instances.get(node.get("varp"))
        if not insts:
            return None
        if len(insts) == 1:
            return self._var_ids.get(insts[0])
        dotted = node.get("dotted")
        hits = []
        if dotted:
            hits = [i for i in insts
                    if dotted in self.el.signals[i].name]
        if len(hits) == 1:
            return self._var_ids.get(hits[0])
        if hits:
            return self._var_ids.get(hits[0])
        return None


    def _cond_of(self, node, sigmap, local):
        return self._cond1(self.eval_expr(node, sigmap, local))

    def _default_old(self, vid):
        kind = self.kind_of(vid)
        if kind == "reg":
            return self.var_op(vid)
        return self.const_op(0, self._meta[vid]["width"], self._meta[vid]["signed"])

    def _mux(self, vid, cond, then_op, else_op):
        m = self._meta[vid]
        return self.add_op("mux", m["width"], m["signed"],
                           [cond, then_op, else_op])

    def _merge(self, cond, then_map, else_map, base):
        out = {}
        for vid in set(then_map) | set(else_map):
            tv = then_map.get(vid, base.get(vid))
            ev = else_map.get(vid, base.get(vid))
            if tv is None:
                tv = self._default_old(vid)
            if ev is None:
                ev = self._default_old(vid)
            out[vid] = tv if tv == ev else self._mux(vid, cond, tv, ev)
        return out

    def _process_block(self, stmts, sigmap, mode, result, local, guards):
        for stmt in stmts:
            self._process_stmt(stmt, sigmap, mode, result, local, guards)

    def _process_stmt(self, stmt, sigmap, mode, result, local, guards):
        t = stmt.get("type")
        if t == "BEGIN":
            self._process_block(stmt.get("stmtsp") or [], sigmap, mode, result,
                                local, guards)
        elif t == "IF":
            self._process_if(stmt, sigmap, mode, result, local, guards)
        elif t == "CASE":
            self._process_case(stmt, sigmap, mode, result, local, guards)
        elif t in ("ASSIGN", "ASSIGNDLY"):
            self._process_assign(stmt, sigmap, mode, result, local, guards)
        elif t == "CASEITEM":
            self._process_block(stmt.get("stmtsp") or [], sigmap, mode, result,
                                local, guards)
        elif t == "INITIALAUTOMATICSTMT":
            self._process_block(stmt.get("stmtsp") or [], sigmap, mode, result,
                                local, guards)
        elif t in ("DISPLAY", "STOP", "FINISH", "SFORMATF", "TIME",
                   "SCOPENAME"):
            pass
        else:
            self.unsupported.append("unsupported statement %s" % t)

    def _process_if(self, stmt, sigmap, mode, result, local, guards):
        cond = self._cond_of(stmt["condp"][0], sigmap, local)
        then_result, then_local = {}, dict(local)
        else_result, else_local = {}, dict(local)
        guards.append((cond, True))
        self._process_block(stmt.get("thensp") or [], sigmap, mode,
                            then_result, then_local, guards)
        guards.pop()
        neg = self.add_op("not", 1, False, [cond])
        guards.append((neg, True))
        self._process_block(stmt.get("elsesp") or [], sigmap, mode,
                            else_result, else_local, guards)
        guards.pop()
        new_result = self._merge(cond, then_result, else_result, result)
        new_local = self._merge(cond, then_local, else_local, local)
        result.update(new_result)
        local.update(new_local)

    def _case_match(self, case_expr, condsp, case_type, sigmap, local):
        matches = []
        for cond_node in condsp:
            if cond_node.get("type") == "CONST":
                val, sgn, unknown = parse_const(cond_node["name"])
                w = self.nl.dtype(cond_node)["width"]
                if unknown and case_type in ("CASEZ", "CASEX"):
                    wild = "zZ?" if case_type == "CASEZ" else "xXzZ?"
                    keep, _ = const_wild_mask(cond_node["name"], wild)
                    masked = self.add_op(
                        "and", w, False,
                        [self._zext_to(case_expr, w), self.const_op(keep, w)])
                    matches.append(self.add_op(
                        "eq", 1, False, [masked,
                                         self.const_op(val & keep, w)]))
                else:
                    matches.append(self.add_op(
                        "eq", 1, False,
                        [case_expr, self.const_op(val, w, sgn)]))
            else:
                other = self.eval_expr(cond_node, sigmap, local)
                matches.append(self.add_op("eq", 1, False,
                                           [case_expr, other]))
        if not matches:
            return self.const_op(1, 1)
        m = matches[0]
        for x in matches[1:]:
            m = self.add_op("or", 1, False, [m, x])
        return m

    def _process_case(self, stmt, sigmap, mode, result, local, guards):
        case_expr = self.eval_expr(stmt["exprp"][0], sigmap, local)
        case_type = stmt.get("caseType") or "CASE"
        items = []
        default = None
        for item in stmt.get("itemsp") or []:
            condsp = item.get("condsp") or []
            if condsp:
                match = self._case_match(case_expr, condsp, case_type, sigmap,
                                         local)
                items.append((match, item))
            else:
                default = item
        base_result = dict(result)
        base_local = dict(local)
        if default is not None:
            dr, dl = {}, dict(local)
            self._process_block(default.get("stmtsp") or [], sigmap, mode, dr,
                                dl, guards)
            base_result.update(dr)
            base_local.update(dl)
        merged_result = {}
        merged_local = {}
        for match, item in reversed(items):
            r, l = {}, dict(local)
            guards.append((match, True))
            self._process_block(item.get("stmtsp") or [], sigmap, mode, r, l,
                                guards)
            guards.pop()
            merged_result = self._merge(match, r, merged_result, base_result)
            merged_local = self._merge(match, l, merged_local, base_local)
        result.update(merged_result)
        local.update(merged_local)

    def _assign_base(self, vid, mode, is_dly, result, local):
        if is_dly:
            base = result.get(vid)
        else:
            base = local.get(vid)
        if base is None:
            base = self._default_old(vid)
        return base

    def _write_target(self, vid, lsb, width, value, mode, is_dly, result,
                      local):
        m = self._meta[vid]
        tw = m["width"]
        if lsb == 0 and width == tw:
            if not is_dly:
                local[vid] = value
            result[vid] = value
            return
        base = self._assign_base(vid, mode, is_dly, result, local)
        parts = []
        if lsb + width != tw:
            parts.append(self._slice_op(base, lsb + width, tw - (lsb + width)))
        parts.append(self._zext_to(value, width))
        if lsb > 0:
            parts.append(self._slice_op(base, 0, lsb))
        merged = self.add_op("concat", tw, m["signed"], parts) if len(parts) > 1 \
            else parts[0]
        if is_dly:
            result[vid] = merged
        else:
            local[vid] = merged
            result[vid] = merged

    def _lvalue_pieces(self, lval, sigmap, msb_first, out):
        t = lval.get("type")
        if t == "CONCAT":
            self._lvalue_pieces(lval["lhsp"][0], sigmap, msb_first, out)
            self._lvalue_pieces(lval["rhsp"][0], sigmap, msb_first, out)
        elif t == "VARREF":
            vid = self._vid(sigmap, lval.get("varp"))
            if vid is not None:
                out.append(("whole", vid, 0, self._width(vid)))
        elif t == "SEL":
            vid = self._vid(sigmap, (lval.get("fromp") or [{}])[0].get("varp"))
            if vid is not None and self._is_const(lval.get("lsbp")):
                lsb = self._const_int(lval.get("lsbp"))
                w = self.nl.dtype(lval)["width"]
                out.append(("part", vid, lsb, w))

    def _lvalue_has_dynamic(self, lval):
        t = lval.get("type")
        if t == "SEL":
            return not self._is_const(lval.get("lsbp"))
        if t == "CONCAT":
            return (self._lvalue_has_dynamic(lval["lhsp"][0])
                    or self._lvalue_has_dynamic(lval["rhsp"][0]))
        return False

    def _process_assign(self, stmt, sigmap, mode, result, local, guards):
        lhsp = stmt.get("lhsp")
        rhsp = stmt.get("rhsp")
        if not isinstance(lhsp, list) or not lhsp:
            return
        if not isinstance(rhsp, list) or not rhsp:
            return
        is_dly = stmt.get("type") == "ASSIGNDLY"
        lval = lhsp[0]
        if lval.get("type") == "ARRAYSEL":
            mem_vid = self._vid(sigmap, (lval.get("fromp") or [{}])[0]
                                .get("varp"))
            if mem_vid is None:
                self.unsupported.append("mem write to unknown memory")
                return
            addr = self.eval_expr(lval["bitp"][0], sigmap, local)
            data = self.eval_expr(rhsp[0], sigmap, local)
            enable = self._conj_guards(guards)
            self.add_op("mem_write", self._meta[mem_vid]["width"], False,
                        [addr, data, enable], mem=mem_vid)
            return
        if self._lvalue_has_dynamic(lval):
            self._report("dynamic-lvalue")
            return
        value = self.eval_expr(rhsp[0], sigmap, local)
        pieces = []
        self._lvalue_pieces(lval, sigmap, True, pieces)
        if not pieces:
            self.unsupported.append("partial lvalue %s" % lval.get("type"))
            return
        total = sum(p[3] for p in pieces)
        offset = total
        for kind, vid, lsb, w in pieces:
            offset -= w
            if kind == "whole":
                sub = value
            elif total == w:
                sub = value
            else:
                sub = self._slice_op(value, offset, w)
            self._write_target(vid, lsb, w, sub, mode, is_dly, result, local)

    def _conj_guards(self, guards):
        result = None
        for op, positive in guards:
            g = op if positive else self.add_op("not", 1, False, [op])
            result = g if result is None else self.add_op("and", 1, False,
                                                          [result, g])
        return result if result is not None else self.const_op(1, 1)


    def _block_result(self, bidx):
        sigmap, always, _locals = self.blocks[bidx]
        mode = self._block_mode(always)
        cache = self._comb_cache if mode == "comb" else self._ff_cache
        if bidx in cache:
            return cache[bidx]
        result = {}
        local = {}
        self._process_block(always.get("stmtsp") or [], sigmap, mode, result,
                            local, [])
        cache[bidx] = result
        return result

    @staticmethod
    def _block_mode(always):
        kw = always.get("keyword")
        if kw == "always_comb":
            return "comb"
        if kw == "always" and not always.get("sentreep"):
            return "comb"
        return "ff"

    @staticmethod
    def _sense_edges(always):
        edges = []
        for tree in always.get("sentreep") or []:
            for item in tree.get("sensesp") or []:
                edges.append(item.get("edgeType"))
        return edges


    def _collect_cont(self):
        for sigmap, always, _locals in self.el.statements:
            if always.get("keyword") != "cont_assign":
                continue
            for st in always.get("stmtsp") or []:
                if st.get("type") != "ASSIGNW":
                    continue
                lhsp = st.get("lhsp")
                rhsp = st.get("rhsp")
                if not isinstance(lhsp, list) or not lhsp or \
                        not isinstance(rhsp, list) or not rhsp:
                    continue
                if self._lvalue_has_dynamic(lhsp[0]):
                    self._report("dynamic-lvalue")
                    continue
                pieces = []
                self._lvalue_pieces(lhsp[0], sigmap, True, pieces)
                total = sum(p[3] for p in pieces)
                offset = total
                for kind, vid, lsb, w in pieces:
                    offset -= w
                    self._sources.setdefault(vid, []).append(
                        ("expr", lsb, w, rhsp[0], sigmap, offset, total,
                         kind == "whole"))

    def _collect_pins(self):
        for child_idx, expr, sigmap, direction, problem in self.el.pin_conns:
            cvid = self._var_ids[child_idx]
            if problem == "width":
                self.unsupported.append("pin width mismatch for %s"
                                        % self.el.signals[child_idx].name)
                continue
            if direction in ("INPUT", "INOUT"):
                if direction == "INOUT":
                    self.unsupported.append("inout-driver")
                    continue
                if cvid in self.pin_rhs:
                    self.unsupported.append("multiple pin drivers for %s"
                                            % self.el.signals[child_idx].name)
                    continue
                self.pin_rhs[cvid] = (expr, sigmap)
            elif direction == "OUTPUT":
                if self._lvalue_has_dynamic(expr):
                    self._report("dynamic-lvalue")
                    continue
                pieces = []
                self._lvalue_pieces(expr, sigmap, True, pieces)
                total = sum(p[3] for p in pieces)
                offset = total
                for kind, vid, lsb, w in pieces:
                    offset -= w
                    self._sources.setdefault(vid, []).append(
                        ("pin", lsb, w, cvid, None, offset, total,
                         kind == "whole"))

    def _collect_inits(self):
        for sigmap, initial in self.el.initials:
            for st in initial.get("stmtsp") or []:
                if st.get("type") not in ("ASSIGN", "ASSIGNDLY"):
                    continue
                lhsp = st.get("lhsp")
                rhsp = st.get("rhsp")
                if not isinstance(lhsp, list) or not lhsp or \
                        not isinstance(rhsp, list) or not rhsp:
                    continue
                if lhsp[0].get("type") != "VARREF" or \
                        rhsp[0].get("type") != "CONST":
                    continue
                vid = self._vid(sigmap, lhsp[0].get("varp"))
                if vid is None:
                    continue
                self.init_consts.setdefault(vid,
                                            self.eval_expr(rhsp[0], sigmap))

    def _assemble(self, vid, pieces):
        m = self._meta[vid]
        tw = m["width"]
        segs = []
        for lsb, w, op in pieces:
            lo, hi = lsb, lsb + w
            kept = []
            for l, h, o in segs:
                if h <= lo or l >= hi:
                    kept.append((l, h, o))
                else:
                    if l < lo:
                        kept.append((l, lo, o))
                    if h > hi:
                        kept.append((hi, h, o))
            kept.append((lo, hi, op))
            segs = kept
        segs.sort(key=lambda s: s[0], reverse=True)
        parts = []
        cursor = tw
        for l, h, op in segs:
            if h < cursor:
                parts.append(self.const_op(0, cursor - h))
            parts.append(op)
            cursor = l
        if cursor > 0:
            parts.append(self.const_op(0, cursor))
        if not parts:
            return self.const_op(0, tw)
        if len(parts) == 1:
            return parts[0]
        return self.add_op("concat", tw, m["signed"], parts)

    def build_driver(self, vid):
        if vid in self.driver_ops:
            return self.driver_ops[vid]
        if vid in self._building:
            h = self.unsupported_op(self._meta[vid]["width"],
                                    "combinational loop at %s"
                                    % self._meta[vid]["name"])
            self.driver_ops[vid] = h
            return h
        self._building.add(vid)
        try:
            h = self._build_driver(vid)
        finally:
            self._building.discard(vid)
        self.driver_ops[vid] = h
        return h

    def _build_driver(self, vid):
        m = self._meta[vid]
        if vid in self.latch_vars:
            return self.unsupported_op(m["width"], "latch: %s" % m["name"])
        if vid in self.pin_rhs:
            expr, sigmap = self.pin_rhs[vid]
            return self.eval_expr(expr, sigmap)
        if vid in self._sources:
            pieces = []
            for kind, lsb, w, payload, sigmap, offset, total, whole in \
                    self._sources[vid]:
                if kind == "expr":
                    value = self.eval_expr(payload, sigmap)
                else:
                    value = self.value_of(payload)
                sub = value if (whole or total == w) \
                    else self._slice_op(value, offset, w)
                pieces.append((lsb, w, sub))
            return self._assemble(vid, pieces)
        if vid in self.init_consts:
            return self.init_consts[vid]
        if vid in self.comb_block:
            bidx = self.comb_block[vid]
            env = self._block_result(bidx)
            if vid in env:
                return env[vid]
            return self.unsupported_op(m["width"],
                                       "no assignment for %s" % m["name"])
        return self.unsupported_op(m["width"], "no driver for %s" % m["name"])

    def build_reg_next(self, vid):
        if vid in self.reg_next_ops:
            return self.reg_next_ops[vid]
        m = self._meta[vid]
        value = None
        bidx = self.dly_block.get(vid)
        if bidx is not None:
            env = self._block_result(bidx)
            value = env.get(vid)
        if value is None:
            value = self.unsupported_op(m["width"],
                                        "no next-state for %s" % m["name"])
        h = self.add_op("reg_next", m["width"], m["signed"], [value], reg=vid)
        self.reg_next_ops[vid] = h
        return h


    def build_fwrite(self):
        if self.el.fwrite is None:
            return
        node, sigmap = self.el.fwrite
        fd = 2
        filep = node.get("filep")
        if isinstance(filep, list) and filep and \
                filep[0].get("type") == "CONST":
            val, _, _ = parse_const(filep[0]["name"])
            fd = 2 if val == 0x80000002 else val
        fmt = "%c"
        fmt_args = []
        fmtp = node.get("fmtp")
        if isinstance(fmtp, list) and fmtp and \
                fmtp[0].get("type") == "SFORMATF":
            sfmt = fmtp[0]
            if sfmt.get("name"):
                fmt = sfmt["name"]
            for e in sfmt.get("exprsp") or []:
                if e.get("type") in ("TIME", "SCOPENAME"):
                    continue
                fmt_args.append(self.eval_expr(e, sigmap))
        if fmt != "%c":
            self.unsupported.append("fwrite-format")
            self.add_op("unsupported", 1, False, [], reason="fwrite-format")
            return
        self.add_op("fwrite", 1, False, [], fd=fd, format=fmt,
                    fmt_args=fmt_args)


    def _target_vids(self, lval, sigmap):
        pieces = []
        self._lvalue_pieces(lval, sigmap, True, pieces)
        return {vid for _k, vid, _l, _w in pieces}

    def _definite_stmts(self, stmts, sigmap):
        out = set()
        for st in stmts or []:
            out |= self._definite_stmt(st, sigmap)
        return out

    def _definite_stmt(self, stmt, sigmap):
        t = stmt.get("type")
        if t in ("ASSIGN", "ASSIGNDLY"):
            lhsp = stmt.get("lhsp")
            if isinstance(lhsp, list) and lhsp:
                return self._target_vids(lhsp[0], sigmap)
            return set()
        if t in ("BEGIN", "INITIALAUTOMATICSTMT"):
            return self._definite_stmts(stmt.get("stmtsp") or [], sigmap)
        if t == "IF":
            d = self._definite_stmts(stmt.get("thensp") or [], sigmap)
            if stmt.get("elsesp"):
                d &= self._definite_stmts(stmt.get("elsesp"), sigmap)
            else:
                d = set()
            return d
        if t == "CASE":
            item_defs = []
            default = None
            for item in stmt.get("itemsp") or []:
                if item.get("condsp"):
                    item_defs.append(self._definite_stmts(
                        item.get("stmtsp") or [], sigmap))
                else:
                    default = item
            if default is None:
                return set()
            d = self._definite_stmts(default.get("stmtsp") or [], sigmap)
            for x in item_defs:
                d &= x
            return d
        return set()

    def _collect_blocks(self):
        for sigmap, always, locals_ in self.el.statements:
            kw = always.get("keyword")
            if kw == "cont_assign":
                continue
            bidx = len(self.blocks)
            self.blocks.append((sigmap, always, locals_))
            mode = self._block_mode(always)
            local_vids = {self._var_ids[i] for i in locals_}
            targets = set()

            def rec(node):
                if isinstance(node, dict):
                    t = node.get("type")
                    if t in ("ASSIGN", "ASSIGNDLY"):
                        lhsp = node.get("lhsp")
                        if isinstance(lhsp, list) and lhsp:
                            if self._lvalue_has_dynamic(lhsp[0]):
                                self._report("dynamic-lvalue")
                            pieces = []
                            self._lvalue_pieces(lhsp[0], sigmap, True, pieces)
                            for _k, vid, _l, _w in pieces:
                                targets.add(vid)
                                if t == "ASSIGNDLY":
                                    self.dly_block.setdefault(vid, bidx)
                                else:
                                    self.comb_block.setdefault(vid, bidx)
                    for k, v in node.items():
                        if k in IGNORED_SKIP_KEYS:
                            continue
                        rec(v)
                elif isinstance(node, list):
                    for x in node:
                        rec(x)
            rec(always)
            edges = self._sense_edges(always)
            if any(e not in (None, "POS") for e in edges):
                self._report("negedge-clock")
            if len(edges) > 1:
                self._report("async-reset")
            if mode == "comb":
                definite = self._definite_stmts(always.get("stmtsp") or [],
                                                sigmap)
                for vid in targets:
                    if vid not in definite and vid not in local_vids and \
                            self.comb_block.get(vid) == bidx:
                        self.latch_vars.add(vid)

    def build(self):
        sys.setrecursionlimit(20000)
        self.canonical()
        self._collect_blocks()
        self._classify()
        self._collect_cont()
        self._collect_pins()
        self._collect_inits()

        for vid in self._groups:
            if self.kind_of(vid) in ("wire", "output"):
                self.build_driver(vid)
        for vid in self._groups:
            if self.kind_of(vid) == "reg":
                self.build_reg_next(vid)
        for bidx in range(len(self.blocks)):
            self._block_result(bidx)
        self.build_fwrite()
        if self.el.timing:
            self._report("timing")
        return self.emit()


    def emit(self):
        vars_list = []
        for vid in range(len(self._groups)):
            m = self._meta[vid]
            v = {"id": vid, "name": m["name"], "width": m["width"],
                 "signed": bool(m["signed"]), "kind": self.kind_of(vid),
                 "top": bool(m["top"])}
            if m["top"]:
                v["direction"] = m["direction"]
            if self.kind_of(vid) == "reg":
                v["init"] = "0"
            if self.kind_of(vid) == "mem":
                v["array"] = {"depth": m["depth"]}
            vars_list.append(v)

        drivers = []
        for vid in range(len(self._groups)):
            if self.kind_of(vid) in ("wire", "output"):
                h = self.driver_ops.get(vid)
                if h is not None:
                    drivers.append({"var": vid, "op": h})
        drivers.sort(key=lambda d: d["var"])

        outputs = [v["id"] for v in vars_list if v["top"]]

        n_ops = len(self.ops)
        for i, op in enumerate(self.ops):
            op["id"] = i
            for a in op.get("args") or []:
                if a >= i:
                    raise ExtractionError("non-topological op %d arg %d" % (i, a))
            for a in op.get("fmt_args") or []:
                if a >= i:
                    raise ExtractionError("non-topological fmt_arg %d -> %d"
                                          % (i, a))

        owners = {}
        for vid, hid in self.driver_ops.items():
            if hid in owners:
                owners[hid] = None
            else:
                owners[hid] = vid
        for hid, vid in owners.items():
            if vid is None:
                continue
            name = self.ops[hid]["op"]
            if name in ("var", "const", "unsupported"):
                continue
            self.ops[hid]["dst"] = vid

        n_regs = sum(1 for v in vars_list if v["kind"] == "reg")
        n_mems = sum(1 for v in vars_list if v["kind"] == "mem")
        n_inputs = sum(1 for v in vars_list if v["kind"] == "input")
        n_outputs = sum(1 for v in vars_list if v["kind"] == "output")
        max_width = max((v["width"] for v in vars_list), default=0)
        op_hist = {}
        for o in self.ops:
            op_hist[o["op"]] = op_hist.get(o["op"], 0) + 1

        return {
            "format": FORMAT, "version": VERSION,
            "design": self.nl.top, "clock": self.nl.clock,
            "reset": self.nl.reset, "reset_active_high": True,
            "vars": vars_list, "ops": self.ops, "drivers": drivers,
            "outputs": outputs,
            "stats": {"n_vars": len(vars_list), "n_ops": n_ops,
                      "n_regs": n_regs, "n_mems": n_mems,
                      "n_inputs": n_inputs, "n_outputs": n_outputs,
                      "n_drivers": len(drivers), "max_width": max_width,
                      "op_hist": op_hist,
                      "unsupported": sorted(set(self.unsupported))},
        }


def run_verilator(sv_files, top, out_dir, includes=()):
    bin_dir = os.environ.get("VERILATOR_ROOT", "/home/abc/verilator")
    verilator = os.path.join(bin_dir, "bin", "verilator_bin")
    if not os.path.exists(verilator):
        raise ExtractionError("verilator_bin not found at %s" % verilator)
    os.makedirs(out_dir, exist_ok=True)
    cmd = [verilator, "--json-only", "--no-timing", "-Wno-fatal",
           "--top-module", top]
    for inc in includes:
        cmd.append("-I%s" % inc)
    cmd += list(sv_files) + ["--Mdir", out_dir]
    env = dict(os.environ)
    env["VERILATOR_ROOT"] = bin_dir
    subprocess.run(cmd, check=True, env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return os.path.join(out_dir, "V%s.tree.json" % top)


def extract(tree_path, meta_path=None, top=None, clock="clock", reset="reset"):
    t0 = time.time()
    nl = Netlist(tree_path, meta_path, top=top, clock=clock, reset=reset)
    el = Elaborator(nl).elaborate()
    result = IRBuilder(el).build()
    wall = time.time() - t0
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    return result, wall, rss


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("inputs", nargs="*")
    ap.add_argument("--verilator-json", action="store_true")
    ap.add_argument("--top", default=None)
    ap.add_argument("--clock", default="clock")
    ap.add_argument("--reset", default="reset")
    ap.add_argument("--out", default=None)
    ap.add_argument("--stats-out", default=None)
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--include", action="append", default=[])
    args = ap.parse_args(argv)

    if args.verilator_json:
        outdir = args.outdir or os.path.join(os.getcwd(), "obj")
        files = []
        for f in args.inputs:
            files.append(f)
        tree = run_verilator(files, args.top, outdir, args.include)
        inputs = [tree]
    else:
        inputs = args.inputs
    if not inputs:
        ap.error("no input files")

    result = None
    wall = 0.0
    rss = 0.0
    for path in inputs:
        meta = path[:-len(".tree.json")] + ".tree.meta.json"
        res, wall, rss = extract(path, meta if os.path.exists(meta) else None,
                                 top=args.top, clock=args.clock,
                                 reset=args.reset)
        if result is None:
            result = res
        else:
            raise ExtractionError("multiple inputs not supported yet")
        sys.stderr.write("extracted %s: %d vars, %d ops in %.2fs (%.1f MB)\n"
                         % (path, res["stats"]["n_vars"],
                            res["stats"]["n_ops"], wall, rss))

    out = args.out or "design.ir.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, separators=(",", ":"))
    size = os.path.getsize(out)
    stats = dict(result["stats"])
    stats["extract_wall_s"] = round(wall, 3)
    stats["peak_rss_mb"] = round(rss, 1)
    stats["json_bytes"] = size
    stats["input"] = os.path.basename(inputs[0])
    stats_out = args.stats_out or (out[:-len(".ir.json")] + ".stats.json")
    with open(stats_out, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
