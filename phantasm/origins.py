"""Where a file path comes from, and which outside libraries are signed in as the user.

Both answer "is this private?" for code whose source is not a tool argument:

  private_path   the path comes from an environment variable or the home directory, so it points
                 at the user's files. Not private: files bundled with the server, and files that
                 look like the server's own (settings, cache, saved tokens).
  signed_in      a third-party class that is given a login or token somewhere in the repo. What
                 its methods return is probably the user's data. An API key alone does not count:
                 it often only unlocks public data.

Paths are traced backwards through assignments, attributes, parameters and return values. When
the trail ends in something unknown, the path is not called private. A file with a fixed name in a
folder the user can set (DATA_DIR / "state.json") could be either side's: that is "unclear".
"""

from __future__ import annotations

import ast
import re
import sys

from . import signatures as sig
from .index import PATH, Func, RepoIndex, Scope

MAX_STEPS = 12


class Origins:
    def __init__(self, idx: RepoIndex) -> None:
        self.idx = idx
        self._sites: dict[int, list[tuple[ast.Call, Func | None, Scope]]] | None = None
        self._assigned: dict[int, dict[str, list[ast.expr]]] = {}
        self._scopes: dict[int, Scope] = {}
        self._signed_in: set[str] | None = None
        self._imports = {t.split(".")[0] for m in idx.modules.values() for t in m.imports.values()}
        self._own = {part for m in idx.modules.values() for part in m.name.split(".")[:2]}

    # --- paths ----------------------------------------------------------------

    def private_path(self, expr: ast.expr | None, func: Func | None, scope: Scope) -> str | None:
        """"private", "unclear", or None when nothing says the file is the user's."""
        kinds, words = self._trace(expr, func, scope, 0, set())
        if any(w.rsplit("/", 1)[-1] == ".env" for w in words):
            return "private"
        if not kinds & {"env", "home"}:
            return None
        text = "/".join(words)
        tokens = set(re.split(r"[^a-z]+", text.lower()))
        if tokens & sig.SENSITIVE_PATH_WORDS:
            return "private"
        if tokens & sig.OWN_PATH_WORDS or re.search(r"\.(toml|ini|cfg|ya?ml)\b", text):
            return None
        # ~/.some-server/ is where a program keeps its own files.
        if "home" in kinds and re.search(r"(^|/)\.[A-Za-z]", text):
            return None
        if "env" in kinds and any(re.search(r"\w\.[A-Za-z]{2,5}$", w) for w in words):
            return "unclear"
        return "private"

    def _trace(self, expr, func, scope: Scope, steps: int, seen: set) -> tuple[set[str], list[str]]:
        """(kinds, literal words) that feed a path expression. Kinds: env, home, bundled."""
        kinds: set[str] = set()
        words: list[str] = []
        if expr is None or steps > MAX_STEPS or (id(expr), id(func)) in seen:
            return kinds, words
        seen.add((id(expr), id(func)))

        def add(other, f=func, s=scope):
            k, w = self._trace(other, f, s, steps + 1, seen)
            kinds.update(k)
            words.extend(w)

        idx, mod = self.idx, scope.module
        if isinstance(expr, ast.Constant):
            if isinstance(expr.value, str):
                words.append(expr.value)
                if expr.value.startswith("~"):
                    kinds.add("home")
        elif isinstance(expr, ast.Name):
            if expr.id == "__file__":
                kinds.add("bundled")
                return kinds, words
            local = self._assignments(func.node).get(expr.id, []) if func else []
            for value in local:
                add(value)
            if local:
                return kinds, words
            if func and expr.id in _params(func.node):
                for call, caller, caller_scope in self.call_sites(func):
                    add(_argument(call, func, expr.id), caller, caller_scope)
                return kinds, words
            target = mod.imports.get(expr.id)
            owner = mod if target is None else self._module(target.rpartition(".")[0])
            name = expr.id if target is None else target.rpartition(".")[2]
            if owner is not None:
                for value in self._assignments(owner.tree).get(name, []):
                    add(value, None, Scope(owner))
        elif isinstance(expr, ast.Attribute):
            cls = None
            if isinstance(expr.value, ast.Name) and expr.value.id == "self" and scope.cls:
                cls = f"{mod.name}.{scope.cls}" if mod.name else scope.cls
            else:
                cls = idx.resolve(expr.value, scope)
            found = False
            for owner in idx.class_chain(cls) if cls else []:
                for method in self._methods(owner):
                    for value in self._assignments(method.node).get(f"self.{expr.attr}", []):
                        found = True
                        add(value, method, self.scope_of(method))
            if not found:
                add(expr.value)  # path.parent
        elif isinstance(expr, ast.Call):
            name = idx.resolve(expr.func, scope)
            if name in sig.CREDENTIAL_SOURCES:
                kinds.add("env")
                for arg in expr.args:
                    add(arg)
            elif name in (f"{PATH}.home", "os.path.expanduser"):
                kinds.add("home")
                for arg in expr.args:
                    add(arg)
            elif name and (callee := idx.functions.get(name)):
                inner = self.scope_of(callee)
                for node in ast.walk(callee.node):
                    if isinstance(node, ast.Return):
                        add(node.value, callee, inner)
            elif name == PATH or (name or "").startswith((f"{PATH}.", "os.path.")) or name in ("str", "os.fspath"):
                if isinstance(expr.func, ast.Attribute):
                    add(expr.func.value)
                for arg in expr.args:
                    add(arg)
            elif isinstance(expr.func, ast.Attribute) and expr.func.attr in ("strip", "rstrip", "format"):
                add(expr.func.value)
        elif isinstance(expr, ast.Subscript):
            if idx.resolve(expr.value, scope) == "os.environ":
                kinds.add("env")
                add(expr.slice)
            else:
                add(expr.value)
        elif isinstance(expr, ast.BinOp):
            add(expr.left)
            add(expr.right)
        elif isinstance(expr, ast.BoolOp):
            for value in expr.values:
                add(value)
        elif isinstance(expr, ast.IfExp):
            add(expr.body)
            add(expr.orelse)
        elif isinstance(expr, ast.JoinedStr):
            for value in expr.values:
                add(value.value if isinstance(value, ast.FormattedValue) else value)
        elif isinstance(expr, ast.NamedExpr):
            add(expr.value)
        return kinds, words

    def scope_of(self, func: Func) -> Scope:
        key = id(func.node)
        if key not in self._scopes:
            self._scopes[key] = self.idx.scope(func.module, func.cls, func.node)
        return self._scopes[key]

    def call_sites(self, func: Func) -> list[tuple[ast.Call, Func | None, Scope]]:
        """Every call in the repo that reaches `func`."""
        if self._sites is None:
            self._sites = {}
            for call, caller, scope in self._all_calls():
                callee = self.idx.function(self.idx.resolve(call.func, scope))
                if callee is not None:
                    self._sites.setdefault(id(callee.node), []).append((call, caller, scope))
        return self._sites.get(id(func.node), [])

    def _all_calls(self):
        for func in {id(f.node): f for f in self.idx.functions.values()}.values():
            scope = self.scope_of(func)
            for node in ast.walk(func.node):
                if isinstance(node, ast.Call):
                    yield node, func, scope
        for mod in self.idx.modules.values():
            scope = Scope(mod)
            for stmt in mod.tree.body:
                if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    for node in ast.walk(stmt):
                        if isinstance(node, ast.Call):
                            yield node, None, scope

    def _assignments(self, node: ast.AST) -> dict[str, list[ast.expr]]:
        if id(node) not in self._assigned:
            out: dict[str, list[ast.expr]] = {}
            body = node.body if isinstance(node, ast.Module) else [node]
            nodes = body if isinstance(node, ast.Module) else ast.walk(node)
            for n in nodes:
                targets = n.targets if isinstance(n, ast.Assign) else [n.target] \
                    if isinstance(n, (ast.AnnAssign, ast.NamedExpr)) else []
                for t in targets:
                    if isinstance(t, ast.Name):
                        key = t.id
                    elif isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                        key = f"self.{t.attr}"
                    else:
                        continue
                    if n.value is not None:
                        out.setdefault(key, []).append(n.value)
            self._assigned[id(node)] = out
        return self._assigned[id(node)]

    def _methods(self, cls: str) -> list[Func]:
        mod, _, name = cls.rpartition(".")
        return [f for q, f in self.idx.functions.items() if f.cls == name and q.rpartition(".")[0] == cls] if name else []

    def _module(self, name: str):
        return next((m for m in self.idx.modules.values() if name and m.name in (name, f"src.{name}")), None)

    # --- signed-in libraries ------------------------------------------------------

    def third_party(self, name: str | None) -> bool:
        """A name from an installed library: imported, and neither the repo's nor Python's own."""
        root = (name or "").split(".")[0]
        return bool(root) and root in self._imports and root not in self._own \
            and root not in sys.stdlib_module_names

    def signed_in(self, cls: str | None) -> bool:
        if self._signed_in is None:
            self._signed_in = set()
            for call, _, scope in self._all_calls():
                name = self.idx.resolve(call.func, scope)
                if not self.third_party(name) or name.split(".")[0] in sig.NOT_ACCOUNT_LIBRARIES:
                    continue
                owner, _, method = name.rpartition(".")
                if method in sig.LOGIN_METHODS and owner and owner.rpartition(".")[2][:1].isupper():
                    self._signed_in.add(owner)
                elif method[:1].isupper() and _has_login(call, scope, self.idx):
                    self._signed_in.add(name)
        return cls in self._signed_in


def _has_login(call: ast.Call, scope: Scope, idx: RepoIndex) -> bool:
    """Is the constructor given a password, token or saved session (not just an API key)?"""
    if any(kw.arg and kw.arg.lower() in sig.LOGIN_ARGUMENTS and not isinstance(kw.value, ast.Constant)
           for kw in call.keywords):
        return True
    for arg in [*call.args, *(kw.value for kw in call.keywords)]:
        for node in ast.walk(arg):
            named = None
            if isinstance(node, ast.Call) and idx.resolve(node.func, scope) in sig.CREDENTIAL_SOURCES and node.args:
                named = node.args[0]
            elif isinstance(node, ast.Subscript) and idx.resolve(node.value, scope) == "os.environ":
                named = node.slice
            if isinstance(named, ast.Constant) and isinstance(named.value, str) \
                    and set(named.value.lower().split("_")) & sig.LOGIN_WORDS:
                return True
    return False


def _params(node) -> list[str]:
    return [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]


def _argument(call: ast.Call, func: Func, param: str) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == param:
            return kw.value
    names = [a.arg for a in func.node.args.posonlyargs + func.node.args.args]
    if names and names[0] in ("self", "cls"):
        names = names[1:]
    if param in names and names.index(param) < len(call.args):
        return call.args[names.index(param)]
    args = func.node.args  # not given: the default
    positional = args.posonlyargs + args.args
    for a, default in zip(reversed(positional), reversed(args.defaults)):
        if a.arg == param:
            return default
    return None
