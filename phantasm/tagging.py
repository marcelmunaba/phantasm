"""M2: walk each tool body (and repo helpers, depth 3) and attach R2/R3/R4 tags with evidence.

Taint here is deliberately simple ("taint-lite"): names holding tool-argument data start as the
tool's parameters and spread through assignments, loops and `with` targets inside one function.
Arguments passed to a repo helper carry the taint into the helper's matching parameters.
"""

from __future__ import annotations

import ast
from urllib.parse import urlsplit

from . import signatures as sig
from .index import Module, RepoIndex, is_literal
from .model import Evidence, Tool

MAX_DEPTH = 3


def tag_tools(tools: list[Tool], idx: RepoIndex, max_depth: int = MAX_DEPTH) -> None:
    for tool in tools:
        mod = idx.modules.get(tool.file)
        if mod is None or tool.node is None:
            continue
        func = idx.func_for_node(tool.node)
        roots = tool.inputs if tool.inputs is not None else tool.params
        _walk(tool, tool.node, mod, func.cls if func else None, set(roots), [tool.name],
              0, max_depth, idx, frozenset(), tool.enclosing)


def _walk(tool, node, mod: Module, cls, tainted, via, depth, max_depth, idx: RepoIndex, on_path,
          enclosing=()):
    scope = idx.scope(mod, cls, node, enclosing)
    tainted = _propagate(node, tainted)
    for call in _calls(node):
        name = idx.resolve(call.func, scope)
        call, name = _through(call, name, idx, scope)
        if not name:
            continue
        entry = sig.SIGNATURES.get(name)
        if entry is None and (external := idx.external_name(name)):
            entry = sig.SIGNATURES.get(external)  # subclass of an external class, e.g. git.Repo
        if entry is not None:
            for tag, why in _tags_for(entry, call, tainted, mod, idx, scope):
                _add(tool, tag, Evidence(mod.rel, call.lineno, mod.lines[call.lineno - 1], list(via), why))
            continue
        callee = idx.functions.get(name)
        if callee is not None and depth < max_depth and name not in on_path:
            _walk(tool, callee.node, callee.module, callee.cls, _taint_args(call, callee.node, tainted),
                  via + [callee.node.name], depth + 1, max_depth, idx, on_path | {name})


def _through(call: ast.Call, name: str | None, idx: RepoIndex, scope) -> tuple[ast.Call, str | None]:
    """`asyncio.to_thread(fn, a, b)` and `loop.run_in_executor(None, fn, a)` call `fn(a, b)`:
    analyze that inner call instead."""
    # wrap(fn)(a, b): a repo wrapper (e.g. an error guard) returns fn, which is then called.
    if (isinstance(call.func, ast.Call) and call.func.args and name not in idx.functions
            and name not in sig.SIGNATURES):
        wrapper = idx.resolve(call.func.func, scope)
        if wrapper in idx.functions:
            inner = ast.Call(func=call.func.args[0], args=call.args, keywords=call.keywords)
            ast.copy_location(inner, call)
            return inner, idx.resolve(inner.func, scope)
    pos = sig.CALL_THROUGH.get(name or "")
    if pos is None and isinstance(call.func, ast.Attribute):
        pos = sig.CALL_THROUGH_METHODS.get(call.func.attr)
    if pos is None or len(call.args) <= pos:
        return call, name
    inner = ast.Call(func=call.args[pos], args=call.args[pos + 1:], keywords=call.keywords)
    ast.copy_location(inner, call)
    return inner, idx.resolve(inner.func, scope)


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

READ_METHODS = {"GET", "HEAD"}


def _tags_for(entry: dict, call: ast.Call, tainted: set[str], mod: Module, idx: RepoIndex | None = None,
              scope=None) -> list[tuple[str, str]]:
    """(tag, why) pairs this call provides, given its signature entry."""
    out: list[tuple[str, str]] = []
    when = entry.get("when")
    if when == "by_method":
        method = _method_arg(call)
        url = _url_arg(call, position=1)
        if method in READ_METHODS or method is None:
            if _url_controlled(url, tainted, mod):
                out.append(("R3", "fetches a model-chosen URL"))
        if method not in READ_METHODS:
            if _not_local(url, mod):
                out.append(("R4", f"sends data to a remote host (HTTP {method or 'request'})"))
    elif _condition(when, call, tainted, mod):
        out += [(tag, entry["why"]) for tag in sorted(entry["tags"])]
    if entry.get("http") and _sends_credentials(call, idx, scope):
        out.append(("R2", "sends the user's credentials (auth header)"))
    return out


def _condition(when: str | None, call: ast.Call, tainted: set[str], mod: Module) -> bool:
    if when is None:
        return True
    if when == "url_controlled":
        return _url_controlled(_url_arg(call), tainted, mod)
    if when == "not_local":
        return _not_local(_url_arg(call), mod)
    if when == "path_read":
        return bool(call.args) and _uses(call.args[0], tainted) and not _is_write_mode(call)
    if when == "path_arg":
        return bool(call.args) and _uses(call.args[0], tainted)
    raise ValueError(f"unknown signature condition: {when}")


def _url_controlled(url: ast.expr | None, tainted: set[str], mod: Module) -> bool:
    """The model picks where the request goes: the URL carries tool data and no literal prefix
    pins the host (e.g. f"https://api.x.com/{id}") or leaves it to a base_url (f"issues/{id}")."""
    return _uses(url, tainted) and not _host_fixed(url, mod)


def _not_local(url: ast.expr | None, mod: Module) -> bool:
    host = _literal_host(url, mod)
    return host is None or host not in sig.LOCAL_HOSTS


def _host_fixed(url: ast.expr | None, mod: Module) -> bool:
    prefix = _literal_prefix(url, mod)
    if not prefix:
        return False
    if "://" not in prefix:
        return not prefix.startswith("//")  # relative path: the client's base_url sets the host
    after_scheme = prefix.split("://", 1)[1]
    # The host must be complete: "https://api.x.com" + data could still become api.x.com.evil.com
    return any(c in after_scheme for c in "/?#")


def _method_arg(call: ast.Call) -> str | None:
    node = next((k.value for k in call.keywords if k.arg == "method"), call.args[0] if call.args else None)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.upper()
    return None


def _url_arg(call: ast.Call, position: int = 0) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == "url":
            return kw.value
    return call.args[position] if len(call.args) > position else None


def _sends_credentials(call: ast.Call, idx: RepoIndex | None = None, scope=None) -> bool:
    """auth= or a credential header, unless the credential is written in the source itself (a
    shared public key, like search.nixos.org's): that is the author's, not the user's."""
    def hardcoded(expr: ast.expr) -> bool:
        if is_literal(expr):
            return True
        if isinstance(expr, ast.Name) and idx is not None and scope is not None:
            return idx.resolve(expr, scope) in idx.literals
        return False

    for kw in call.keywords:
        if kw.arg == "auth" and not (isinstance(kw.value, ast.Constant) and kw.value.value is None):
            if not hardcoded(kw.value):
                return True
        if kw.arg == "headers" and isinstance(kw.value, ast.Dict):
            for key, value in zip(kw.value.keys, kw.value.values):
                if (isinstance(key, ast.Constant) and isinstance(key.value, str)
                        and key.value.lower() in sig.CREDENTIAL_HEADERS and not hardcoded(value)):
                    return True
    return False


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
