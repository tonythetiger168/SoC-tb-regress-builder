# SPDX-License-Identifier: Apache-2.0
"""Read the ANSI module header of a project's own RTL module (peripherals,
slaves and masters given with `rtl: {module, files}` in a socgen spec):
parameters with their defaults, and every port with direction and width.

Handles several modules per file, comments, `parameter int A = 1, B = 2`,
localparams in the parameter list, several ports per declaration
(`input logic a, b`), and widths that are expressions of the parameters
(`[NPAD-1:0]`, `[8*NL-1:0]`, `[63:2]`, `$clog2(..)`)."""
import math
import os
import re

from spec import Obj, SpecError

DIRS = ("input", "output", "inout")


def _strip_comments(src):
    src = re.sub(r"/\*.*?\*/", " ", src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def _split_top(s):
    """split on commas that are not inside (), [], {}"""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        out.append("".join(cur))
    return out


def _header(src, module):
    """(parameter text, port text) of `module <module>`"""
    m = re.search(rf"\bmodule\s+{module}\b", src)
    if not m:
        return None
    i = m.end()
    while src[i].isspace():
        i += 1
    ptxt = ""
    if src[i] == "#":
        i = src.index("(", i)
        j, depth = i, 0
        while True:
            if src[j] == "(":
                depth += 1
            elif src[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        ptxt = src[i + 1:j]
        i = j + 1
    i = src.index("(", i)
    j, depth = i, 0
    while True:
        if src[j] == "(":
            depth += 1
        elif src[j] == ")":
            depth -= 1
            if depth == 0:
                break
        j += 1
    return ptxt, src[i + 1:j]


def _eval(expr, env, what):
    e = expr.strip().replace("$clog2", "_clog2").replace("'", "")
    e = re.sub(r"(\d)_(?=\d)", r"\1", e)
    e = re.sub(r"\b\d+h([0-9a-fA-F]+)\b", lambda mm: str(int(mm.group(1), 16)), e)
    e = re.sub(r"\b\d+d(\d+)\b", r"\1", e)
    e = re.sub(r"\b\d+b([01]+)\b", lambda mm: str(int(mm.group(1), 2)), e)
    e = e.replace("/", "//")
    try:
        return int(eval(e, {"__builtins__": {}, "_clog2": lambda n: max(0, math.ceil(math.log2(n)))}, env))  # noqa: S307
    except Exception as ex:                                     # noqa: BLE001
        raise SpecError(f"{what}: can't evaluate {expr!r} ({ex})")


def parse(files, module, overrides=None, what="rtl"):
    """Obj(params, ports, path): ports = [Obj(dir, name, width, msb, lsb)]"""
    overrides = overrides or {}
    src, path = None, None
    for f in files:
        if not f.endswith((".sv", ".v", ".svh")) or not os.path.exists(f):
            continue
        text = _strip_comments(open(f).read())
        h = _header(text, module)
        if h:
            src, path = h, f
            break
    if src is None:
        raise SpecError(f"{what}: module {module!r} not found in {[os.path.basename(f) for f in files]}")
    ptxt, ports_txt = src
    params, env = {}, {}
    last_kind = "parameter"
    for decl in _split_top(ptxt):
        d = " ".join(decl.split())
        mm = re.match(r"(?:(parameter|localparam)\s+)?(?:(?:int|integer|logic|bit|string|real)\s*(?:unsigned\s*)?"
                      r"(?:\[[^\]]*\]\s*)?)?(\w+)\s*=\s*(.+)$", d)
        if not mm:
            continue
        kind = mm.group(1) or last_kind
        last_kind = kind
        name, val = mm.group(2), mm.group(3).strip()
        if kind == "parameter":
            params[name] = val
        if name in overrides and kind == "parameter":
            val = str(overrides[name])
        try:
            env[name] = _eval(val, env, f"{what}: parameter {name}")
        except SpecError:
            pass                                    # strings, files: not used in widths
    for k in overrides:
        if k not in params:
            raise SpecError(f"{what}: {module} has no parameter {k!r} (has {sorted(params)})")
    ports = []
    cur_dir, cur_rng = None, None
    for decl in _split_top(ports_txt):
        d = " ".join(decl.split())
        if not d:
            continue
        mm = re.match(r"(input|output|inout)\b\s*(.*)$", d)
        if mm:
            cur_dir = mm.group(1)
            rest = mm.group(2)
            rest = re.sub(r"^(?:var\s+)?(?:wire|logic|reg|tri1|tri0|tri|bit)?\s*(?:signed\s+|unsigned\s+)?", "", rest)
            rm = re.match(r"(\[[^\]]+\])\s*(\w+)\s*$", rest)
            if rm:
                cur_rng, name = rm.group(1), rm.group(2)
            else:
                cur_rng, name = None, rest.strip()
        else:
            name = d.strip()                        # continues the previous declaration
        if cur_dir is None or not re.fullmatch(r"\w+", name or ""):
            raise SpecError(f"{what}: can't parse port declaration {d!r} of {module}")
        if cur_rng:
            hi, lo = cur_rng[1:-1].split(":")
            msb, lsb = _eval(hi, env, f"{what}: {name}"), _eval(lo, env, f"{what}: {name}")
        else:
            msb = lsb = 0
        ports.append(Obj(dir=cur_dir, name=name, width=msb - lsb + 1, msb=msb, lsb=lsb))
    return Obj(params=params, env=env, ports=ports, path=path)
