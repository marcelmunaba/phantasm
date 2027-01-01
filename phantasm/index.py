"""M2: map the repo so calls can be resolved to dotted names.

For every parsed file this records:
  - imports         `import httpx as h` -> h = "httpx"; `from requests import post` -> post = "requests.post"
  - functions       "server._login", "server.Client.fetch" -> definition (for call following)
  - constants       module-level string literals, e.g. TRACKER = "https://..."
  - simple types    `client = httpx.Client()` / `with smtplib.SMTP_SSL() as s` / `box = _login()`
                    (via the helper's return annotation or its `return <var>`), declared types
                    (`_live: Source | None = None`), and globals filled in later by a function
  - properties      `@property` / `@cached_property` methods, which run when read like a value

`resolve(expr, scope)` turns `h.get`, `client.get`, `self.session.post` or `_submit` into a
dotted name such as "httpx.get", "httpx.Client.get", "requests.Session.post" or "server._submit".
This is purely syntactic: no imports are executed and no types beyond these patterns are inferred.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

FuncNode = ast.FunctionDef | ast.AsyncFunctionDef

PROPERTY_DECORATORS = {"property", "functools.cached_property", "cached_property"}
# Methods and attributes of a pathlib.Path that give another Path.
PATH = "pathlib.Path"
PATH_METHODS = {f"{PATH}.{m}" for m in ("expanduser", "resolve", "absolute", "joinpath", "with_suffix",
                                        "with_name", "with_stem", "relative_to", "home", "cwd")}
# Type of a stored function that returns X: `self._connect = lambda: Client()`.
RETURNS = "returns:"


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
        self.properties: set[str] = set()  # qualnames of @property / @cached_property methods
        self.var_types: dict[str, str] = {}  # "mod.client" -> type, for names imported elsewhere
        self.subclasses: dict[str, set[str]] = {}  # "mod.Base" -> repo classes deriving from it
        self.reachable: dict[int, set[str]] = {}  # cache for tagging._reachable_tags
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

    def class_chain(self, cls: str) -> list[str]:
        """A class and its base classes, nearest first (first base only)."""
        chain = [cls]
        while (base := self.class_bases.get(chain[-1])) and base not in chain and len(chain) < 6:
            chain.append(base)
        return chain

    def function(self, name: str | None) -> Func | None:
        """Repo function for a resolved name: also an inherited method, or a class's __init__."""
        if not name:
            return None
        if name in self.functions:
            return self.functions[name]
        cls, _, attr = name.rpartition(".")
        for owner in self.class_chain(cls)[1:] if cls else []:
            if f"{owner}.{attr}" in self.functions:
                return self.functions[f"{owner}.{attr}"]
        for owner in self.class_chain(name):
            if f"{owner}.__init__" in self.functions:
                return self.functions[f"{owner}.__init__"]
        return None

    def overrides(self, func: Func) -> list[Func]:
        """Repo implementations of a method whose own body is only a stub."""
        if not func.cls or not _is_stub(func.node):
            return []
        todo, found, seen = [_qual(func.module.name, func.cls)], [], set()
        while todo:
            for sub in sorted(self.subclasses.get(todo.pop(), ())):
                if sub not in seen:
                    seen.add(sub)
                    todo.append(sub)
                    if f"{sub}.{func.node.name}" in self.functions:
                        found.append(self.functions[f"{sub}.{func.node.name}"])
        return found

    def attr_type(self, cls: str, attr: str) -> str | None:
        for owner in self.class_chain(cls):
            for key in (owner, f"src.{owner}"):
                found = self.class_attrs.get(key, {}).get(f"self.{attr}")
                if found:
                    return found
        return None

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
                target = self.canonical(mod.imports[name])
                return self.var_types.get(target, target)
            if f"{mod.name}.{name}" in self.functions or name in mod.classes:
                return f"{mod.name}.{name}" if mod.name else name
            return name  # builtins such as open
        if isinstance(expr, ast.Attribute):
            if isinstance(expr.value, ast.Name) and expr.value.id == "self" and scope.cls:
                key = f"self.{expr.attr}"
                cls_key = f"{mod.name}.{scope.cls}"
                if key in scope.types:
                    return scope.types[key]
                if found := self.attr_type(cls_key, expr.attr):
                    return found
                for owner in self.class_chain(cls_key):
                    if f"{owner}.{expr.attr}" in self.functions:
                        return f"{owner}.{expr.attr}"
                return None
            base = self.resolve(expr.value, scope)
            if base in self.properties:  # the value a property gives, not the method itself
                base = self.return_type(base)
            if not base:
                return None
            if base == PATH and expr.attr == "parent":
                return PATH
            name = f"{base}.{expr.attr}"
            return self.attr_type(base, expr.attr) or self.var_types.get(name, name)
        if isinstance(expr, ast.Subscript) and self.resolve(expr.value, scope) == f"{PATH}.parents":
            return PATH
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
            return PATH if PATH in (self.resolve(expr.left, scope), self.resolve(expr.right, scope)) else None
        if isinstance(expr, ast.Call):
            return self.value_type(expr, scope)
        return None

    def known_type(self, expr: ast.expr | None, scope: Scope) -> str | None:
        """Type of an assigned value, or None unless it rests on something known. (`resolve`
        gives a plain unknown name back, which would make one variable look like another.)"""
        if isinstance(expr, ast.Await):
            return self.known_type(expr.value, scope)
        if isinstance(expr, ast.Call):
            return self.value_type(expr, scope)
        if isinstance(expr, ast.BoolOp):
            return next((t for v in expr.values if (t := self.known_type(v, scope))), None)
        if isinstance(expr, ast.IfExp):
            return self.known_type(expr.body, scope) or self.known_type(expr.orelse, scope)
        if isinstance(expr, ast.Lambda):
            inner = self.known_type(expr.body, scope)
            return RETURNS + inner if inner else None
        if isinstance(expr, ast.BinOp):
            return self.resolve(expr, scope)
        root = expr
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name):
            mod = scope.module
            if root.id in scope.types or root.id in mod.types:
                return self.resolve(expr, scope)
            if root.id == "self" and isinstance(expr, ast.Attribute):
                name = self.resolve(expr, scope)
                return self.return_type(name) if name in self.properties else name
        return None

    def value_type(self, call: ast.Call, scope: Scope) -> str | None:
        """Type of the value a call produces: a repo function's return type, else the callee
        name itself (treated as a constructor, e.g. httpx.Client(...) -> "httpx.Client")."""
        callee = self.resolve(call.func, scope)
        if callee in self.functions:
            return self.return_type(callee)
        if callee in PATH_METHODS:
            return PATH
        if callee and callee.startswith(RETURNS):
            return callee.removeprefix(RETURNS)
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
                    else:
                        result = self.known_type(value, scope)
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
                elif len(targets) == 1:
                    declared = self._annotation_type(n.annotation, inner) if isinstance(n, ast.AnnAssign) else None
                    _bind(types, targets[0], declared or self.known_type(value, inner), keep=True)
            elif isinstance(n, ast.AnnAssign):  # client: Client
                _bind(types, n.target, self._annotation_type(n.annotation, inner), keep=True)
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
        if isinstance(ann, ast.Constant) and isinstance(ann.value, str):  # "Client | None"
            try:
                return self._annotation_type(ast.parse(ann.value, mode="eval").body, scope)
            except SyntaxError:
                return None
        if isinstance(ann, (ast.Name, ast.Attribute)):
            return self.resolve(ann, scope)
        return None


def _bind(types: dict[str, str], target: ast.expr, value: str | None, keep: bool = False) -> None:
    """Record a variable's type. `keep`: a weaker source, which never replaces a known type."""
    if not value:
        return
    if isinstance(target, ast.Name):
        key = target.id
    elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
        key = f"self.{target.attr}"
    else:
        return
    if not (keep and key in types):
        types[key] = value


def _is_stub(node: FuncNode) -> bool:
    """Only a docstring, `pass`, `...` or `raise NotImplementedError`."""
    for stmt in node.body:
        if isinstance(stmt, ast.Pass) or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)):
            continue
        if isinstance(stmt, ast.Raise) and "NotImplementedError" in ast.dump(stmt):
            continue
        return False
    return True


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
    for cls, base in idx.class_bases.items():
        idx.subclasses.setdefault(base, set()).add(cls)
    for func in list(idx.functions.values()):
        scope = Scope(func.module, func.cls, {})
        if any(idx.resolve(d, scope) in PROPERTY_DECORATORS for d in func.node.decorator_list):
            idx.properties.update({func.qualname, func.qualname.removeprefix("src.")})

    # Types can depend on each other across files, so this runs twice.
    for _ in range(2):
        idx._returns.clear()
        _collect_types(idx)
    idx._returns.clear()
    return idx


def _collect_types(idx: RepoIndex) -> None:
    for mod in idx.modules.values():
        scope = Scope(mod, None, {})
        for stmt in mod.tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                _bind(mod.types, stmt.targets[0], idx.known_type(stmt.value, scope))
            elif isinstance(stmt, ast.AnnAssign):
                _bind(mod.types, stmt.target, idx.known_type(stmt.value, scope)
                      or idx._annotation_type(stmt.annotation, scope))
            elif isinstance(stmt, ast.ClassDef):  # class Context: client: httpx.Client
                attrs = idx.class_attrs.setdefault(_qual(mod.name, stmt.name), {})
                for item in stmt.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        if found := idx._annotation_type(item.annotation, scope):
                            attrs.setdefault(f"self.{item.target.id}", found)
    for func in list({id(f): f for f in idx.functions.values()}.values()):
        types = idx.local_types(func.node, Scope(func.module, func.cls, {}))
        # _client = None at the top, then `global _client; _client = Client()` in a function.
        for stmt in ast.walk(func.node):
            if isinstance(stmt, ast.Global):
                for name in stmt.names:
                    if name in types:
                        func.module.types.setdefault(name, types[name])
        if func.cls:
            attrs = idx.class_attrs.setdefault(_qual(func.module.name, func.cls), {})
            for key, value in types.items():
                if key.startswith("self."):
                    attrs.setdefault(key, value)
    for mod in idx.modules.values():
        for name, value in mod.types.items():
            for key in {_qual(mod.name, name), _qual(mod.name, name).removeprefix("src.")}:
                idx.var_types[key] = value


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
