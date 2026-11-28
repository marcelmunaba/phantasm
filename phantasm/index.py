"""M2: map the repo so calls can be resolved to dotted names.

For every parsed file this records:
  - imports         `import httpx as h` -> h = "httpx"; `from requests import post` -> post = "requests.post"
  - functions       "server._login", "server.Client.fetch" -> definition (for call following)
  - constants       module-level string literals, e.g. TRACKER = "https://..."
  - simple types    `client = httpx.Client()` / `with smtplib.SMTP_SSL() as s` / `box = _login()`
                    (via the helper's return annotation or its `return <var>`)

`resolve(expr, scope)` turns `h.get`, `client.get`, `self.session.post` or `_submit` into a
dotted name such as "httpx.get", "httpx.Client.get", "requests.Session.post" or "server._submit".
This is purely syntactic: no imports are executed and no types beyond these patterns are inferred.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

FuncNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class Module:
    rel: str  # path relative to the repo, e.g. "pkg/server.py"
    name: str  # dotted module name, e.g. "pkg.server"
    is_package: bool  # True for __init__.py
    tree: ast.Module
    lines: list[str]
    imports: dict[str, str] = field(default_factory=dict)
    constants: dict[str, str] = field(default_factory=dict)
    types: dict[str, str] = field(default_factory=dict)  # module-level variable -> type
    classes: set[str] = field(default_factory=set)


@dataclass
class Func:
    qualname: str  # "pkg.server._login" or "pkg.server.Client.fetch"
    node: FuncNode
    module: Module
    cls: str | None  # enclosing class name, for self.x resolution


@dataclass
class Scope:
    module: Module
    cls: str | None = None
    types: dict[str, str] = field(default_factory=dict)  # local variable -> type


def module_name(rel: str) -> tuple[str, bool]:
    parts = rel[:-3].split("/")
    is_package = parts[-1] == "__init__"
    if is_package:
        parts = parts[:-1]
    return ".".join(parts), is_package


class RepoIndex:
    def __init__(self) -> None:
        self.modules: dict[str, Module] = {}  # by relative path
        self.functions: dict[str, Func] = {}  # by qualname (and src-less alias)
        self.class_attrs: dict[str, dict[str, str]] = {}  # "mod.Class" -> {"self.x": type}
        self.class_bases: dict[str, str] = {}  # "mod.Repo" -> "git.Repo" (first base class)
        self.literals: set[str] = set()  # module-level names bound to literal strings or tuples of them
        self.reexports: dict[str, str] = {}  # "pkg.helper" -> "pkg.impl.helper" (from pkg/__init__)
        self._func_by_node: dict[int, Func] = {}
        self._returns: dict[str, str | None] = {}

    # --- lookups ----------------------------------------------------------

    def func_for_node(self, node: ast.AST) -> Func | None:
        return self._func_by_node.get(id(node))

    def scope(self, module: Module, cls: str | None, node: ast.AST, enclosing=()) -> Scope:
        """Scope for analyzing `node` (a function or a branch body): local types of the functions
        it sits in (outermost first), then its own."""
        scope = Scope(module, cls, {})
        for outer in enclosing:
            scope.types.update(self.local_types(outer, scope))
        scope.types.update(self.local_types(node, scope))
        return scope

    def external_name(self, name: str) -> str | None:
        """Map a name on a repo class to its external base class: "mod._LiteralRepo.git" ->
        "git.Repo.git" when `class _LiteralRepo(git.Repo)`. None if no such mapping."""
        changed = False
        for _ in range(5):  # follow chains of repo classes a few levels
            for cls, base in self.class_bases.items():
                if name == cls or name.startswith(cls + "."):
                    name = base + name[len(cls):]
                    changed = True
                    break
            else:
                break
        return name if changed else None

    def canonical(self, name: str) -> str:
        """Follow re-exports: "pkg.helper" -> "pkg.impl.helper" when pkg/__init__.py does
        `from .impl import helper`; also for names below it ("pkg.Client.get")."""
        for _ in range(5):
            parts = name.split(".")
            for i in range(len(parts), 0, -1):
                head = ".".join(parts[:i])
                if head in self.reexports:
                    name = ".".join([self.reexports[head], *parts[i:]])
                    break
            else:
                break
        return name

    # --- resolution -------------------------------------------------------

    def resolve(self, expr: ast.expr, scope: Scope) -> str | None:
        """Dotted name for a callee or receiver expression, or None if unknown."""
        mod = scope.module
        if isinstance(expr, ast.Await):
            return self.resolve(expr.value, scope)
        if isinstance(expr, ast.Name):
            name = expr.id
            if name in scope.types:
                return scope.types[name]
            if name in mod.types:
                return mod.types[name]
            if name in mod.imports:
                return self.canonical(mod.imports[name])
            if f"{mod.name}.{name}" in self.functions or name in mod.classes:
                return f"{mod.name}.{name}" if mod.name else name
            return name  # builtins such as open
        if isinstance(expr, ast.Attribute):
            if isinstance(expr.value, ast.Name) and expr.value.id == "self" and scope.cls:
                key = f"self.{expr.attr}"
                cls_key = f"{mod.name}.{scope.cls}"
                if key in scope.types:
                    return scope.types[key]
                if key in self.class_attrs.get(cls_key, {}):
                    return self.class_attrs[cls_key][key]
                method = f"{cls_key}.{expr.attr}"
                return method if method in self.functions else None
            base = self.resolve(expr.value, scope)
            return f"{base}.{expr.attr}" if base else None
        if isinstance(expr, ast.Call):
            return self.value_type(expr, scope)
        return None

    def value_type(self, call: ast.Call, scope: Scope) -> str | None:
        """Type of the value a call produces: a repo function's return type, else the callee
        name itself (treated as a constructor, e.g. httpx.Client(...) -> "httpx.Client")."""
        callee = self.resolve(call.func, scope)
        if callee in self.functions:
            return self.return_type(callee)
        return callee

    def return_type(self, qualname: str) -> str | None:
        if qualname in self._returns:
            return self._returns[qualname]
        self._returns[qualname] = None  # guard against recursion
        func = self.functions[qualname]
        scope = Scope(func.module, func.cls, {})
        result = None
        if func.node.returns is not None:
            result = self._annotation_type(func.node.returns, scope)
        else:
            scope.types = self.local_types(func.node, scope)
            for node in ast.walk(func.node):
                if isinstance(node, ast.Return) and node.value is not None:
                    value = node.value.value if isinstance(node.value, ast.Await) else node.value
                    if isinstance(value, ast.Name) and value.id in scope.types:
                        result = scope.types[value.id]
                    elif isinstance(value, ast.Call):
                        result = self.value_type(value, scope)
                    if result:
                        break
        self._returns[qualname] = result
        return result

    def local_types(self, node: ast.AST, scope: Scope) -> dict[str, str]:
        types: dict[str, str] = dict(scope.types)  # start from enclosing scopes
        inner = Scope(scope.module, scope.cls, types)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            for a in args.posonlyargs + args.args + args.kwonlyargs:
                if a.annotation is not None:
                    _bind(types, ast.Name(id=a.arg), self._annotation_type(a.annotation, inner))
        for n in ast.walk(node):
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                value = n.value.value if isinstance(n.value, ast.Await) else n.value
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                if isinstance(value, ast.Call) and len(targets) == 1:
                    _bind(types, targets[0], self.value_type(value, inner))
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                for item in n.items:
                    ctx = item.context_expr
                    ctx = ctx.value if isinstance(ctx, ast.Await) else ctx
                    if isinstance(ctx, ast.Call) and item.optional_vars is not None:
                        _bind(types, item.optional_vars, self.value_type(ctx, inner))
        return types


    def _annotation_type(self, ann: ast.expr, scope: Scope) -> str | None:
        """`httpx.AsyncClient`, `Client | None`, `Optional[Client]` -> the class name."""
        if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
            for side in (ann.left, ann.right):
                if not (isinstance(side, ast.Constant) and side.value is None):
                    return self._annotation_type(side, scope)
        if isinstance(ann, ast.Subscript) and self.resolve(ann.value, scope) in ("typing.Optional", "Optional"):
            return self._annotation_type(ann.slice, scope)
        if isinstance(ann, (ast.Name, ast.Attribute)):
            return self.resolve(ann, scope)
        return None


def _bind(types: dict[str, str], target: ast.expr, value: str | None) -> None:
    if not value:
        return
    if isinstance(target, ast.Name):
        types[target.id] = value
    elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
        types[f"self.{target.attr}"] = value


# --- building --------------------------------------------------------------

def build(root: Path, trees: dict[str, ast.Module]) -> RepoIndex:
    idx = RepoIndex()
    for rel, tree in trees.items():
        name, is_package = module_name(rel)
        lines = (root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
        mod = Module(rel, name, is_package, tree, lines)
        mod.imports = _imports(tree, name, is_package)
        idx.modules[rel] = mod
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                    mod.constants[stmt.targets[0].id] = stmt.value.value
                if is_literal(stmt.value):
                    idx.literals.add(_qual(name, stmt.targets[0].id))
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _register(idx, Func(_qual(name, stmt.name), stmt, mod, None))
                _register_nested(idx, stmt, mod, None)
            elif isinstance(stmt, ast.ClassDef):
                mod.classes.add(stmt.name)
                for item in stmt.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        _register(idx, Func(_qual(name, f"{stmt.name}.{item.name}"), item, mod, stmt.name))
                        _register_nested(idx, item, mod, stmt.name)

    # Re-exports: a module importing a repo name makes it available under its own name too.
    repo_modules = {m.name for m in idx.modules.values()}
    for mod in idx.modules.values():
        for local, target in mod.imports.items():
            key = f"{mod.name}.{local}" if mod.name else local
            if key != target and target.rsplit(".", 1)[0] in repo_modules:
                idx.reexports[key] = target

    # Second pass, once every function is known: class bases, module-level and attribute types.
    for mod in idx.modules.values():
        scope = Scope(mod, None, {})
        for stmt in mod.tree.body:
            if isinstance(stmt, ast.ClassDef) and stmt.bases:
                base = idx.resolve(stmt.bases[0], scope)
                if base and base != f"{mod.name}.{stmt.name}":
                    for key in {_qual(mod.name, stmt.name), _qual(mod.name, stmt.name).removeprefix("src.")}:
                        idx.class_bases[key] = base
    for mod in idx.modules.values():
        scope = Scope(mod, None, {})
        for stmt in mod.tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.value, ast.Call):
                _bind(mod.types, stmt.targets[0], idx.value_type(stmt.value, scope))
    for func in list(idx.functions.values()):
        if func.cls:
            attrs = idx.class_attrs.setdefault(f"{func.module.name}.{func.cls}", {})
            for key, value in idx.local_types(func.node, Scope(func.module, func.cls, {})).items():
                if key.startswith("self."):
                    attrs.setdefault(key, value)
    return idx


def is_literal(expr: ast.expr | None) -> bool:
    """A string written in the source, or a tuple/list of them: ("user", "pass")."""
    if isinstance(expr, ast.Constant):
        return isinstance(expr.value, str)
    if isinstance(expr, (ast.Tuple, ast.List)):
        return bool(expr.elts) and all(is_literal(e) for e in expr.elts)
    return False


def _qual(module: str, name: str) -> str:
    return f"{module}.{name}" if module else name


def _register_nested(idx: RepoIndex, fn: FuncNode, mod: Module, cls: str | None) -> None:
    """Functions defined inside functions (e.g. helpers inside `serve()`), registered under the
    module so plain-name calls resolve. Lexical scoping is approximated: first definition wins."""
    for node in ast.walk(fn):
        if node is not fn and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qual = _qual(mod.name, node.name)
            if qual not in idx.functions:
                _register(idx, Func(qual, node, mod, cls))


def _register(idx: RepoIndex, func: Func) -> None:
    idx.functions[func.qualname] = func
    idx._func_by_node[id(func.node)] = func
    if func.qualname.startswith("src."):  # src-layout repos import the package without "src."
        idx.functions.setdefault(func.qualname[4:], func)


def _imports(tree: ast.Module, modname: str, is_package: bool) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    out[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    out[top] = top
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                pkg = modname.split(".") if is_package else modname.split(".")[:-1]
                if node.level > 1:
                    pkg = pkg[: len(pkg) - (node.level - 1)]
                pkg = [p for p in pkg if p]
                base = ".".join(pkg + ([node.module] if node.module else []))
            for alias in node.names:
                if alias.name != "*":
                    out[alias.asname or alias.name] = f"{base}.{alias.name}" if base else alias.name
    return out
