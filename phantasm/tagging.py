"""M2: walk each tool body (and repo helpers, depth 2) and attach R2/R3/R4 tags with evidence.

Taint here is deliberately simple ("taint-lite"): names holding tool-argument data start as the
tool's parameters and spread through assignments, loops and `with` targets inside one function.
Arguments passed to a repo helper carry the taint into the helper's matching parameters.
"""

from __future__ import annotations

import ast
from urllib.parse import urlsplit

from . import signatures as sig
from .index import Module, RepoIndex
from .model import Evidence, Tool

MAX_DEPTH = 2


def tag_tools(tools: list[Tool], idx: RepoIndex, max_depth: int = MAX_DEPTH) -> None:
    for tool in tools:
        mod = idx.modules.get(tool.file)
        if mod is None or tool.node is None:
            continue
        func = idx.func_for_node(tool.node)
        roots = tool.inputs if tool.inputs is not None else tool.params
        _walk(tool, tool.node, mod, func.cls if func else None, set(roots), [tool.name],
              0, max_depth, idx, frozenset())


def _walk(tool, node, mod: Module, cls, tainted, via, depth, max_depth, idx: RepoIndex, on_path):
    scope = idx.scope(mod, cls, node)
    tainted = _propagate(node, tainted)
    for call in _calls(node):
        name = idx.resolve(call.func, scope)
        if not name:
            continue
        entry = sig.SIGNATURES.get(name)
        if entry is not None:
            if _condition(entry.get("when"), call, tainted, mod):
                ev = Evidence(mod.rel, call.lineno, mod.lines[call.lineno - 1], list(via), entry["why"])
                for tag in entry["tags"]:
                    _add(tool, tag, ev)
            continue
        callee = idx.functions.get(name)
        if callee is not None and depth < max_depth and name not in on_path:
            _walk(tool, callee.node, callee.module, callee.cls, _taint_args(call, callee.node, tainted),
                  via + [callee.node.name], depth + 1, max_depth, idx, on_path | {name})


def _add(tool: Tool, tag: str, ev: Evidence) -> None:
    items = tool.tags.setdefault(tag, [])
    if not any(e.file == ev.file and e.line == ev.line for e in items):
        items.append(ev)


def _body(node: ast.AST) -> list[ast.stmt]:
    return node.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)) else [node]


def _calls(node: ast.AST) -> list[ast.Call]:
    """Calls in the body (not in decorators or default arguments), in source order."""
    found = [n for stmt in _body(node) for n in ast.walk(stmt) if isinstance(n, ast.Call)]
    return sorted(found, key=lambda c: (c.lineno, c.col_offset))


# --- taint-lite ------------------------------------------------------------

def _uses(expr: ast.AST | None, tainted: set[str]) -> bool:
    return expr is not None and any(isinstance(n, ast.Name) and n.id in tainted for n in ast.walk(expr))


def _target_names(target: ast.expr) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for elt in target.elts for n in _target_names(elt)]
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    if isinstance(target, (ast.Subscript, ast.Attribute)):  # msg["To"] = to taints msg
        return _target_names(target.value)
    return []


def _propagate(node: ast.AST, tainted: set[str]) -> set[str]:
    tainted = set(tainted)
    stmts = [n for stmt in _body(node) for n in ast.walk(stmt)]
    changed = True
    while changed:
        changed = False
        for n in stmts:
            pairs: list[tuple[ast.expr, ast.expr | None]] = []
            if isinstance(n, ast.Assign):
                pairs = [(t, n.value) for t in n.targets]
            elif isinstance(n, (ast.AugAssign, ast.AnnAssign)):
                pairs = [(n.target, n.value)]
            elif isinstance(n, (ast.For, ast.AsyncFor)):
                pairs = [(n.target, n.iter)]
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                pairs = [(i.optional_vars, i.context_expr) for i in n.items if i.optional_vars is not None]
            elif isinstance(n, ast.NamedExpr):
                pairs = [(n.target, n.value)]
            for target, value in pairs:
                if _uses(value, tainted):
                    new = set(_target_names(target)) - tainted
                    if new:
                        tainted |= new
                        changed = True
    return tainted


def _taint_args(call: ast.Call, callee: ast.AST, tainted: set[str]) -> set[str]:
    params = [a.arg for a in callee.args.posonlyargs + callee.args.args]
    if params and params[0] in ("self", "cls") and isinstance(call.func, ast.Attribute):
        params = params[1:]
    out = {params[i] for i, arg in enumerate(call.args) if i < len(params) and _uses(arg, tainted)}
    out |= {kw.arg for kw in call.keywords if kw.arg and _uses(kw.value, tainted)}
    return out


# --- conditions ------------------------------------------------------------

def _condition(when: str | None, call: ast.Call, tainted: set[str], mod: Module) -> bool:
    if when is None:
        return True
    if when == "url_controlled":
        return _uses(_url_arg(call), tainted)
    if when == "not_local":
        host = _literal_host(_url_arg(call), mod)
        return host is None or host not in sig.LOCAL_HOSTS
    if when == "path_read":
        return bool(call.args) and _uses(call.args[0], tainted) and not _is_write_mode(call)
    raise ValueError(f"unknown signature condition: {when}")


def _url_arg(call: ast.Call) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == "url":
            return kw.value
    return call.args[0] if call.args else None


def _literal_prefix(expr: ast.expr | None, mod: Module) -> str | None:
    """The literal start of a URL expression: "x", f"x{...}", "x" + ..., or a module constant."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if isinstance(expr, ast.JoinedStr) and expr.values and isinstance(expr.values[0], ast.Constant):
        return str(expr.values[0].value)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        return _literal_prefix(expr.left, mod)
    if isinstance(expr, ast.Name) and expr.id in mod.constants:
        return mod.constants[expr.id]
    return None


def _literal_host(expr: ast.expr | None, mod: Module) -> str | None:
    prefix = _literal_prefix(expr, mod)
    if not prefix or "://" not in prefix:
        return None
    try:
        return urlsplit(prefix).hostname
    except ValueError:
        return None


def _is_write_mode(call: ast.Call) -> bool:
    mode = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "mode"), None)
    return isinstance(mode, ast.Constant) and isinstance(mode.value, str) and any(c in mode.value for c in "wax")
