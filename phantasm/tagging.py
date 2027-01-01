"""M2: walk each tool body (and repo helpers, depth 3) and attach R2/R3/R4 tags with evidence.

Taint here is deliberately simple ("taint-lite"): names holding tool-argument data start as the
tool's parameters and spread through assignments, loops and `with` targets inside one function.
Arguments passed to a repo helper carry the taint into the helper's matching parameters.

Reading a property runs its code, so properties are followed like calls. When the trail is lost at
a call that could matter (see _lost_call), the tool records it in `unfollowed`: "nothing found" and
"could not look" must not read the same.
"""

from __future__ import annotations

import ast
import re
from urllib.parse import urlsplit

from . import signatures as sig
from .index import Module, RepoIndex, is_literal
from .model import Evidence, Tool
from .origins import Origins

MAX_DEPTH = 3

# Objects whose methods usually reach data outside the process, by variable name.
DATA_OBJECT = re.compile(r"(client|session|api|conn|connection|db|database|service|backend|gateway|sdk|store)$", re.I)


def tag_tools(tools: list[Tool], idx: RepoIndex, max_depth: int = MAX_DEPTH) -> None:
    origins = Origins(idx)
    for tool in tools:
        mod = idx.modules.get(tool.file)
        if mod is None or tool.node is None:
            continue
        func = idx.func_for_node(tool.node)
        roots = tool.inputs if tool.inputs is not None else tool.params
        _walk(tool, tool.node, mod, func.cls if func else None, set(roots), [tool.name],
              0, max_depth, idx, frozenset(), tool.enclosing, origins)
        # A lost trail matters only if it could add something the tool is not tagged with yet.
        tagged = {(e.file, e.line) for items in tool.tags.values() for e in items}
        tool.unfollowed = [e for e in tool.unfollowed
                           if (e.file, e.line) not in tagged and set(e.could_be) - set(tool.tags)]


def _walk(tool, node, mod: Module, cls, tainted, via, depth, max_depth, idx: RepoIndex, on_path,
          enclosing=(), origins: Origins | None = None):
    scope = idx.scope(mod, cls, node, enclosing)
    tainted = _propagate(node, tainted)
    origins = origins or Origins(idx)
    func = idx.func_for_node(node)

    def evidence(at: ast.AST, why: str, likely: bool = False) -> Evidence:
        return Evidence(mod.rel, at.lineno, mod.lines[at.lineno - 1], list(via), why, likely=likely)

    def follow(callee, name: str, taint: set[str], at: ast.AST) -> None:
        for target in idx.overrides(callee) or [callee]:
            if name in on_path or target.node is node:
                continue
            if depth < max_depth:
                _walk(tool, target.node, target.module, target.cls, taint, via + [target.node.name],
                      depth + 1, max_depth, idx, on_path | {name}, origins=origins)
            elif could_be := _reachable_tags(target, idx, origins):
                _lose(tool, evidence(at, f"more than {max_depth} calls deep"), could_be)

    for prop in _property_reads(node):
        name = idx.resolve(prop, scope)
        if name in idx.properties:
            follow(idx.functions[name], name, set(), prop)

    for call in _calls(node):
        name = idx.resolve(call.func, scope)
        call, name = _through(call, name, idx, scope)
        if name == "getattr" and call.args:
            target = idx.resolve(call.args[0], scope)
            if origins.signed_in(target):
                _add(tool, "R2", evidence(call, _signed_in_note(target), likely=True))
            elif lost := _lost_getattr(call, target, idx, origins):
                _lose(tool, evidence(call, lost))
            continue
        if lost := _lost_call(call, name, mod, scope, idx, origins):
            _lose(tool, evidence(call, lost))
        if not name:
            continue
        entry = sig.SIGNATURES.get(name)
        if entry is None and (external := idx.external_name(name)):
            entry = sig.SIGNATURES.get(external)  # subclass of an external class, e.g. git.Repo
        if entry is not None:
            owner = origins.private_path(_path_arg(entry, call), func, scope) \
                if entry.get("when") == "path_read" else None
            found = _tags_for(entry, _inline_url(call, entry, node), tainted, mod, idx, scope, owner == "private")
            for tag, why in found:
                _add(tool, tag, evidence(call, why))
            if owner == "unclear" and not found and not _is_write_mode(call, _mode_position(entry)):
                _lose(tool, evidence(call, "unclear whose file this is"), {"R2"})
            continue
        owner, _, method = name.rpartition(".")
        if method not in sig.NO_DATA_METHODS and origins.signed_in(owner):
            _add(tool, "R2", evidence(call, _signed_in_note(owner), likely=True))
            continue
        callee = idx.function(name)
        if callee is not None:
            follow(callee, name, _taint_args(call, callee.node, tainted), call)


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


# --- losing the trail --------------------------------------------------------

def _signed_in_note(cls: str | None) -> str:
    return f"likely: signed-in {cls}"


def _lose(tool: Tool, ev: Evidence, could_be=("R2", "R3", "R4")) -> None:
    ev.could_be = sorted(could_be)
    if not any(e.file == ev.file and e.line == ev.line for e in tool.unfollowed):
        tool.unfollowed.append(ev)


def _lost_getattr(call: ast.Call, target: str | None, idx: RepoIndex, origins: Origins) -> str | None:
    """getattr(obj, name) where the name is only known at run time and obj could reach data."""
    if len(call.args) < 2 or isinstance(call.args[1], ast.Constant):
        return None
    known = target and (origins.third_party(target) or f"{target}.__init__" in idx.functions
                        or any(f"{target}." in q for q in idx.functions))
    if known or DATA_OBJECT.search(_last_name(call.args[0])):
        return f"method on `{ast.unparse(call.args[0])}` chosen at run time"
    return None


def _lost_call(call: ast.Call, name: str | None, mod: Module, scope, idx: RepoIndex,
               origins: Origins) -> str | None:
    """A method call on a client or database (by its name or its class's) that is of unknown
    type, or from an outside library without a rule."""
    if not isinstance(call.func, ast.Attribute) or call.func.attr in sig.NO_DATA_METHODS:
        return None
    receiver = call.func.value
    owner = (name or "").rpartition(".")[0]
    if origins.third_party(owner) and owner.split(".")[0] not in sig.KNOWN_LIBRARIES:
        last = owner.rpartition(".")[2]
        if origins.signed_in(owner) or owner in sig.SIGNATURES:
            return None
        if last[:1].isupper() and DATA_OBJECT.search(last):
            return f"no rule for {owner}"
        if last[:1].islower() and "." in owner and isinstance(receiver, (ast.Name, ast.Attribute)) \
                and DATA_OBJECT.search(_last_name(receiver)):
            return f"no rule for {owner}()"
        return None
    if not isinstance(receiver, (ast.Name, ast.Attribute)) or not DATA_OBJECT.search(_last_name(receiver)):
        return None
    root = receiver
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name):
        return None
    typed = root.id in scope.types or root.id in mod.types or root.id in mod.imports
    if (name and typed) or idx.function(name):
        return None
    return f"unknown type: `{ast.unparse(receiver)}`"


def _last_name(expr: ast.expr) -> str:
    return expr.attr if isinstance(expr, ast.Attribute) else expr.id if isinstance(expr, ast.Name) else ""


def _reachable_tags(func, idx: RepoIndex, origins: Origins) -> set[str]:
    """Tags that following this function to the end could add. Keeps the depth limit from being
    reported for helpers that only compute."""
    if id(func.node) in idx.reachable:
        return idx.reachable[id(func.node)]
    found: set[str] = set()
    todo, seen = [func], {id(func.node)}
    while todo:
        current = todo.pop()
        scope = idx.scope(current.module, current.cls, current.node)
        names = [idx.resolve(p, scope) for p in _property_reads(current.node)]
        callees = [idx.functions[n] for n in names if n in idx.properties]
        for call in _calls(current.node):
            call, name = _through(call, idx.resolve(call.func, scope), idx, scope)
            if origins.signed_in(idx.resolve(call.args[0], scope) if name == "getattr" and call.args
                                 else (name or "").rpartition(".")[0]):
                found.add("R2")
                continue
            if entry := sig.SIGNATURES.get(name or ""):
                if entry.get("when") == "by_method":
                    found |= {"R3"} if _method_arg(call) in READ_METHODS else {"R4"}
                elif entry.get("when") != "path_read" or not _is_write_mode(
                        call, _mode_position(entry)):
                    found |= entry["tags"]
                continue
            if callee := idx.function(name):
                callees.append(callee)
        for callee in callees:
            for target in idx.overrides(callee) or [callee]:
                if id(target.node) not in seen:
                    seen.add(id(target.node))
                    todo.append(target)
    idx.reachable[id(func.node)] = found
    return found


def _property_reads(node: ast.AST) -> list[ast.Attribute]:
    return [n for stmt in _body(node) for n in ast.walk(stmt)
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load)]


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
    if expr is None:
        return False
    todo = [expr]
    while todo:
        n = todo.pop()
        if isinstance(n, ast.Name) and n.id in tainted:
            return True
        # A hash of tool data can't be steered to a chosen path or host.
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in ("hexdigest", "digest")):
            todo.extend(ast.iter_child_nodes(n))
    return False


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
              scope=None, private: bool = False) -> list[tuple[str, str]]:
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
    elif when == "path_read":
        if not _is_write_mode(call, _mode_position(entry)):
            if _uses(_path_arg(entry, call), tainted):
                out += [(tag, entry["why"]) for tag in sorted(entry["tags"])]
            elif private:
                out += [(tag, "reads a user-configured path") for tag in sorted(entry["tags"])]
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
    if when == "path_arg":
        return bool(call.args) and _uses(call.args[0], tainted)
    raise ValueError(f"unknown signature condition: {when}")


def _url_controlled(url: ast.expr | None, tainted: set[str], mod: Module) -> bool:
    """The model picks where the request goes: the URL carries tool data and no literal prefix
    pins the host (e.g. f"https://api.x.com/{id}") or leaves it to a base_url (f"issues/{id}")."""
    if isinstance(url, ast.JoinedStr) and len(url.values) > 1:
        # f"{self.base_url}/items/{id}": the host comes from the server's setup, not the model.
        host, rest = url.values[0], url.values[1]
        if isinstance(host, ast.FormattedValue) and not _uses(host, tainted) \
                and isinstance(rest, ast.Constant) and str(rest.value).startswith("/"):
            return False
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


def _mode_position(entry: dict) -> int:
    return 0 if entry.get("path") == "receiver" else 1  # p.open("w") / open(p, "w")


def _inline_url(call: ast.Call, entry: dict, node: ast.AST) -> ast.Call:
    """`url = f"{base}/x/{id}"; client.get(url)` -> the call with the f-string itself, so its host
    can be judged. Only for a name assigned once in this function."""
    url = _url_arg(call, 1 if entry.get("when") == "by_method" else 0) if entry.get("http") else None
    if not isinstance(url, ast.Name):
        return call
    values = [n.value for stmt in _body(node) for n in ast.walk(stmt) if isinstance(n, ast.Assign)
              and any(url.id in _target_names(t) for t in n.targets)]
    if len(values) != 1 or not isinstance(values[0], ast.JoinedStr):
        return call
    out = ast.Call(func=call.func, args=[values[0] if a is url else a for a in call.args],
                   keywords=[ast.keyword(k.arg, values[0]) if k.value is url else k for k in call.keywords])
    return ast.copy_location(out, call)


def _path_arg(entry: dict, call: ast.Call) -> ast.expr | None:
    if entry.get("path") == "receiver":
        return call.func.value if isinstance(call.func, ast.Attribute) else None
    return call.args[0] if call.args else next(
        (k.value for k in call.keywords if k.arg in ("file", "name")), None)


def _is_write_mode(call: ast.Call, position: int = 1) -> bool:
    if isinstance(call.func, ast.Attribute) and call.func.attr == "read_text":
        return False  # its first argument is an encoding
    mode = call.args[position] if len(call.args) > position else next((k.value for k in call.keywords if k.arg == "mode"), None)
    return isinstance(mode, ast.Constant) and isinstance(mode.value, str) and any(c in mode.value for c in "wax")
