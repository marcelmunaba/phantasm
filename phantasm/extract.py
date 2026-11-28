"""M1: find MCP tool handlers in a repo. Parses source with `ast`; never imports or runs it.

Registration styles recognized:
  1. Decorators ending in `.tool`:  @mcp.tool, @mcp.tool(), @mcp.tool(name=..., description=...)
  2. Registration calls:            mcp.add_tool(fn), mcp.tool(fn), mcp.tool()(fn),
                                    mcp.tool()(wrap(fn)), self.mcp.tool()(self.method)
  3. Repo-defined decorator factories that register with one of the calls above, or store the
     function in a tool table (`_TOOLS[name] = fn`): @tool("title"), @kb_tool(mcp), @_handles("x")
  4. Handler classes:               add_tool_handler(SearchToolHandler()), where the class has a
                                    run_tool / run / execute / handle method
  5. Low-level server API:          one @server.call_tool() handler dispatching on the tool name
                                    (`if name == "x":` / `elif` / `match name: case "x":`),
                                    with descriptions taken from @server.list_tools().
Anything else (tools built in loops, from config, ...) is not guessed at.
"""

from __future__ import annotations

import ast
import re
import warnings
from pathlib import Path

from .model import Tool

# Directories never scanned: VCS data, virtualenvs, vendored packages, and code that doesn't ship
# (tests, examples, docs...), which often defines throwaway tools that would show up as false
# tools. The lists follow corpus verification (corpus/sample_corpus.py), narrowed after the first
# corpus scan so real tool modules (tools/_tests.py, pkg/benchmark/) are kept.
SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "site-packages",
             "build", "dist"}
NOT_SHIPPED_DIR = re.compile(r"^(tests?|testing|e2e.*|\.github)$", re.I)
# These are skipped too, unless they are a subpackage of the shipped code (e.g. pkg/benchmark/
# with an __init__.py inside a package), which the server may import.
MAYBE_SHIPPED_DIR = re.compile(r"^(samples?|examples?|demos?|docs?|benchmarks?|scripts)$", re.I)
# pytest's file conventions, and demo/example/sample as a word in the file name.
NOT_SHIPPED_FILE = re.compile(r"^test_|_test$|^conftest$|(^|[_\-.])(demos?|examples?|samples?)([_\-.]|$)",
                              re.I)

# Methods that run a handler-class tool (style 4).
HANDLER_RUN_METHODS = ("run_tool", "execute", "run", "handle", "call", "__call__")

# Parameters the framework fills in, not the model.
FRAMEWORK_PARAMS = {"self", "cls", "ctx", "context"}


def iter_python_files(root: Path):
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS or NOT_SHIPPED_DIR.match(part) for part in rel.parts[:-1]):
            continue
        if any(MAYBE_SHIPPED_DIR.match(part) and not _subpackage(root, rel.parts[: i + 1])
               for i, part in enumerate(rel.parts[:-1])):
            continue
        if NOT_SHIPPED_FILE.search(path.stem):
            continue
        yield path, rel.as_posix()


def _subpackage(root: Path, parts: tuple[str, ...]) -> bool:
    """Is root/parts a package inside another package (both have an __init__.py)?"""
    folder = root.joinpath(*parts)
    return len(parts) > 1 and (folder / "__init__.py").exists() and (folder.parent / "__init__.py").exists()


def parse_repo(root: Path, only: list[Path] | None = None) -> tuple[dict[str, ast.Module], list[str]]:
    """Parse every Python file (or just `only`). Returns {relative path: tree} and error messages."""
    trees, errors = {}, []
    files = [(p, p.relative_to(root).as_posix()) for p in only] if only else iter_python_files(root)
    for path, rel in files:
        try:
            with warnings.catch_warnings():  # e.g. invalid escape sequences in scanned code
                warnings.simplefilter("ignore", SyntaxWarning)
                trees[rel] = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"), filename=rel)
        except SyntaxError as exc:
            errors.append(f"{rel}: syntax error at line {exc.lineno}: {exc.msg}")
    return trees, errors


def find_tools(root: Path) -> tuple[list[Tool], list[str]]:
    trees, errors = parse_repo(root)
    return tools_in(trees), errors


def tools_in(trees: dict[str, ast.Module]) -> list[Tool]:
    declared = {}  # low-level tool name -> (description, params, file, line), from list_tools()
    for rel, tree in trees.items():
        declared.update(_declared_lowlevel_tools(tree, rel))

    factories = _tool_factories(trees)
    classes = _classes(trees)
    defs = _top_level_functions(trees)

    tools: list[Tool] = []
    for rel, tree in trees.items():
        tools += (_decorated_tools(tree, rel, factories) + _registered_tools(tree, rel, defs)
                  + _handler_class_tools(tree, classes) + _lowlevel_tools(tree, rel, declared))
    tools = _dedupe(tools)
    for rel, tree in trees.items():
        _attach_enclosing(tree, [t for t in tools if t.file == rel])
    return tools


def _attach_enclosing(tree: ast.Module, tools: list[Tool]) -> None:
    """Record, per tool, the functions its code sits inside (e.g. a `serve()` that creates the
    database or HTTP client the tool uses). For low-level tools this includes call_tool itself."""
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    for tool in tools:
        start = tool.handler if tool.handler is not None else tool.node
        chain, node = [], parents.get(id(start)) if start is not None else None
        if tool.handler is not None:
            chain.append(tool.handler)
        while node is not None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                chain.append(node)
            node = parents.get(id(node))
        tool.enclosing = list(reversed(chain))


# --- helpers -------------------------------------------------------------

def _attr_name(node: ast.expr) -> str | None:
    """`mcp.tool` -> "tool"; `mcp.tool(...)` -> "tool"; anything else -> None."""
    target = node.func if isinstance(node, ast.Call) else node
    return target.attr if isinstance(target, ast.Attribute) else None


def _str_kwarg_node(call: ast.expr | None, key: str) -> ast.Constant | None:
    if isinstance(call, ast.Call):
        for kw in call.keywords:
            if kw.arg == key and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                return kw.value
    return None


def _str_kwarg(call: ast.expr | None, key: str) -> str | None:
    node = _str_kwarg_node(call, key)
    return node.value if node else None


def _params(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
    out = []
    for a in args:
        ann = a.annotation
        ann_name = ann.id if isinstance(ann, ast.Name) else ann.attr if isinstance(ann, ast.Attribute) else ""
        if a.arg in FRAMEWORK_PARAMS or ann_name.endswith("Context"):
            continue
        out.append(a.arg)
    return out


def _functions(tree: ast.Module):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _tool_from_function(fn, rel: str, call: ast.expr | None) -> Tool:
    desc_node = _str_kwarg_node(call, "description")
    docstring = ast.get_docstring(fn)
    if desc_node is not None:
        description, desc_line = desc_node.value, desc_node.lineno
    elif docstring is not None:
        description, desc_line = docstring, fn.body[0].lineno
    else:
        description, desc_line = "", None
    return Tool(
        name=_str_kwarg(call, "name") or fn.name,
        description=description,
        params=_params(fn),
        file=rel,
        line=fn.lineno,
        node=fn,
        description_line=desc_line,
    )


def _dedupe(tools: list[Tool]) -> list[Tool]:
    seen, out = set(), []
    for t in tools:
        key = (t.name, t.file, t.line)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


# --- style 1: decorators -------------------------------------------------

def _decorated_tools(tree: ast.Module, rel: str, factories: dict | None = None) -> list[Tool]:
    usable = _usable_factories(tree, rel, factories or {})
    tools = []
    for fn in _functions(tree):
        for dec in fn.decorator_list:
            if _attr_name(dec) == "tool":
                tools.append(_tool_from_function(fn, rel, dec))
                break
            name = _callee_name(dec)
            if name in usable:
                tool = _tool_from_function(fn, rel, dec)
                key = usable[name]
                if (key is not None and isinstance(dec, ast.Call) and len(dec.args) > key
                        and isinstance(dec.args[key], ast.Constant) and isinstance(dec.args[key].value, str)):
                    tool.name = dec.args[key].value  # e.g. @_handles("search") -> _TOOLS["search"] = fn
                tools.append(tool)
                break
    return tools


# --- style 3: decorator factories ------------------------------------------

def _callee_name(node: ast.expr) -> str | None:
    """`@x`, `@x(...)`, `@m.x`, `@m.x(...)` -> "x"."""
    target = node.func if isinstance(node, ast.Call) else node
    if isinstance(target, ast.Name):
        return target.id
    return target.attr if isinstance(target, ast.Attribute) else None


def _unwrap(expr: ast.expr) -> ast.expr:
    """`wrap(fn, x)` -> `fn`; `guard(wrap(fn))` -> `fn`."""
    while isinstance(expr, ast.Call) and expr.args:
        expr = expr.args[0]
    return expr


def _registration(node: ast.Call) -> tuple[ast.expr, ast.expr] | None:
    """The function a call registers as an MCP tool, and the call carrying name=/description=:
    `x.tool(...)(fn)`, `x.tool(fn)`, `x.add_tool(fn)`. None for anything else."""
    if not node.args:
        return None
    if isinstance(node.func, ast.Call) and _attr_name(node.func) == "tool":
        return _unwrap(node.args[0]), node.func
    if isinstance(node.func, ast.Attribute) and node.func.attr in ("tool", "add_tool"):
        return _unwrap(node.args[0]), node
    return None


def _tool_table(target: ast.expr) -> bool:
    """`_TOOLS[name]`, `self.tool_handlers[name]`: a subscript of something named like a tool table."""
    if not isinstance(target, ast.Subscript):
        return False
    base = target.value
    name = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else ""
    return "tool" in name.lower()


def _tool_factories(trees: dict[str, ast.Module]) -> dict[str, dict]:
    """Repo functions that register the function they decorate: {file: {name: key index}}.
    The key index is the factory argument that becomes the tool name (`_handles("x")`), or None."""
    out: dict[str, dict] = {}
    for rel, tree in trees.items():
        for fn in _functions(tree):
            inner = [n for n in ast.walk(fn) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            params = {a.arg for f in inner for a in f.args.posonlyargs + f.args.args + f.args.kwonlyargs}
            own = [a.arg for a in fn.args.posonlyargs + fn.args.args]
            for node in ast.walk(fn):
                key = None
                if isinstance(node, ast.Call) and (reg := _registration(node)):
                    target, call = reg
                    if not (isinstance(target, ast.Name) and target.id in params):
                        continue
                    name_kw = next((k.value for k in getattr(call, "keywords", []) if k.arg == "name"), None)
                    if isinstance(name_kw, ast.Name) and name_kw.id in own:
                        key = own.index(name_kw.id)
                elif (isinstance(node, ast.Assign) and isinstance(node.value, ast.Name)
                      and node.value.id in params and any(_tool_table(t) for t in node.targets)):
                    sl = next(t for t in node.targets if _tool_table(t)).slice
                    if isinstance(sl, ast.Name) and sl.id in own:
                        key = own.index(sl.id)
                else:
                    continue
                if "self" in own or "cls" in own:
                    key = key - 1 if key else key  # positional index as seen at the call site
                out.setdefault(rel, {})[fn.name] = key
                break
    return out


def _usable_factories(tree: ast.Module, rel: str, factories: dict[str, dict]) -> dict[str, int | None]:
    """Factories this file can use: defined in it, or imported from a repo module. An imported
    `@tool` from an outside package (e.g. LangChain's) is not an MCP registration."""
    usable = dict(factories.get(rel, {}))
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        for alias in node.names:
            for src, names in factories.items():
                if alias.name in names and src != rel and _repo_module(node, src):
                    usable[alias.asname or alias.name] = names[alias.name]
    return usable


def _repo_module(node: ast.ImportFrom, rel: str) -> bool:
    """Does `from <module> import ...` name the repo file `rel`? Relative imports always do;
    absolute ones must match the file's dotted path, or a suffix of it (src layouts)."""
    if node.level:
        return True
    dotted = rel[:-3].replace("/", ".")
    if dotted.endswith(".__init__") or dotted == "__init__":
        dotted = dotted[: -len("__init__")].rstrip(".")
    mod = node.module or ""
    return bool(mod) and (dotted == mod or dotted.endswith("." + mod))


# --- style 2: registration calls ------------------------------------------

def _module_of(rel: str) -> tuple[str, bool]:
    parts = rel[:-3].split("/")
    is_package = parts[-1] == "__init__"
    return ".".join(parts[:-1] if is_package else parts), is_package


def _top_level_functions(trees: dict[str, ast.Module]) -> dict[str, dict[str, tuple[str, ast.AST]]]:
    """{dotted module: {function name: (file, node)}}, for tools registered in another file."""
    out = {}
    for rel, tree in trees.items():
        mod, _ = _module_of(rel)
        out[mod] = {n.name: (rel, n) for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return out


def _imported_functions(tree: ast.Module, rel: str, defs: dict) -> dict[str, tuple[str, ast.AST]]:
    """Names this file imports from repo modules that are functions: {local name: (file, node)}."""
    here, is_package = _module_of(rel)
    out = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level:
            base = here.split(".") if here else []
            base = base[: len(base) - node.level + (1 if is_package else 0)]
            module = ".".join(base + ([node.module] if node.module else []))
        else:
            module = node.module or ""
        # Absolute imports name the package; the file may sit below a src/ (or other) folder.
        candidates = [m for m in defs if m == module or m.endswith("." + module)] if module else []
        for alias in node.names:
            for m in candidates:
                if alias.name in defs[m]:
                    out[alias.asname or alias.name] = defs[m][alias.name]
                    break
    return out


def _registered_tools(tree: ast.Module, rel: str, defs: dict | None = None) -> list[Tool]:
    by_name = {fn.name: (rel, fn) for fn in _functions(tree)}
    imported = _imported_functions(tree, rel, defs or {})
    tools = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (reg := _registration(node)):
            target, call = reg
            if isinstance(target, ast.Name) and (found := by_name.get(target.id) or imported.get(target.id)):
                tool = _tool_from_function(found[1], found[0], call)
                tools.append(tool)
    # self.mcp.tool(name="x")(self.method), inside a class: the tool is that class's method.
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        methods = {f.name: f for f in cls.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for node in ast.walk(cls):
            if isinstance(node, ast.Call) and (reg := _registration(node)):
                target, call = reg
                if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                        and target.value.id == "self" and (fn := methods.get(target.attr))):
                    tools.append(_tool_from_function(fn, rel, call))
    return tools


# --- style 4: handler classes ----------------------------------------------

def _classes(trees: dict[str, ast.Module]) -> dict[str, tuple[str, ast.ClassDef, ast.Module]]:
    out = {}
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                out.setdefault(node.name, (rel, node, tree))
    return out


def _handler_class_tools(tree: ast.Module, classes: dict) -> list[Tool]:
    """`add_tool_handler(SearchToolHandler())`: a call whose name mentions tool or handler, given
    an instance of a repo class with a run method. The tool is that method."""
    tools = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and len(node.args) == 1 and isinstance(node.args[0], ast.Call)):
            continue
        reg = (_callee_name(node) or "").lower()
        if "tool" not in reg and "handler" not in reg:
            continue
        entry = classes.get(_callee_name(node.args[0]) or "")
        if entry is None:
            continue
        rel, cls, cls_tree = entry
        methods = {f.name: f for f in cls.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        run = next((methods[m] for m in HANDLER_RUN_METHODS if m in methods), None)
        spec = next((c for c in ast.walk(cls) if isinstance(c, ast.Call)
                     and _callee_name(c) == "Tool"), None)
        # Only MCP tool handlers: the class declares its tool (`Tool(...)` spec or a
        # get_tool_description method), so e.g. a logging.Handler subclass doesn't count.
        if run is None or (spec is None and "get_tool_description" not in methods):
            continue
        desc = _str_kwarg_node(spec, "description")
        tools.append(Tool(
            name=_handler_name(cls, cls_tree) or cls.name,
            description=desc.value if desc else (ast.get_docstring(cls) or ""),
            params=_schema_params(spec) if spec is not None else [],
            file=rel, line=run.lineno, node=run,
            inputs=[a.arg for a in run.args.args if a.arg not in FRAMEWORK_PARAMS],
            description_line=desc.lineno if desc else None,
        ))
    return tools


def _handler_name(cls: ast.ClassDef, tree: ast.Module) -> str | None:
    """The tool name a handler class carries: `name = "x"`, `self.name = X` or
    `super().__init__(X)`, with X a string or a module-level string constant."""
    consts = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
              and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
              for t in n.targets if isinstance(t, ast.Name)}

    def value(expr):
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return expr.value
        return consts.get(expr.id) if isinstance(expr, ast.Name) else None

    for node in ast.walk(cls):
        if isinstance(node, ast.Assign) and any(
                (isinstance(t, ast.Name) and t.id == "name") or
                (isinstance(t, ast.Attribute) and t.attr == "name") for t in node.targets):
            if (v := value(node.value)):
                return v
        if (isinstance(node, ast.Call) and _attr_name(node.func) == "__init__"
                and isinstance(node.func.value, ast.Call) and _callee_name(node.func.value) == "super"
                and node.args and (v := value(node.args[0]))):
            return v
    return None


# --- style 5: low-level server -------------------------------------------

def _has_decorator(fn, attr: str) -> bool:
    return any(_attr_name(d) == attr for d in fn.decorator_list)


def _declared_lowlevel_tools(tree: ast.Module, rel: str) -> dict[str, tuple]:
    """Read `Tool(name=..., description=..., inputSchema={...})` literals inside list_tools()."""
    out = {}
    for fn in _functions(tree):
        if not _has_decorator(fn, "list_tools") and fn.name != "list_tools":
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            callee = node.func.id if isinstance(node.func, ast.Name) else _attr_name(node.func)
            name = _str_kwarg(node, "name")
            if callee != "Tool" or not name:
                continue
            desc = _str_kwarg_node(node, "description")
            out[name] = (desc.value if desc else "", _schema_params(node), rel if desc else None,
                         desc.lineno if desc else None)
    return out


def _schema_params(tool_call: ast.Call) -> list[str]:
    for kw in tool_call.keywords:
        if kw.arg in ("inputSchema", "input_schema") and isinstance(kw.value, ast.Dict):
            for k, v in zip(kw.value.keys, kw.value.values):
                if isinstance(k, ast.Constant) and k.value == "properties" and isinstance(v, ast.Dict):
                    return [p.value for p in v.keys if isinstance(p, ast.Constant)]
    return []


def _name_compare(test: ast.expr, var: str, op: type = ast.Eq) -> str | None:
    """`name == "x"` or `"x" == name` -> "x" (with op=ast.NotEq: `name != "x"`)."""
    if (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], op)):
        left, right = test.left, test.comparators[0]
        for a, b in ((left, right), (right, left)):
            if isinstance(a, ast.Name) and a.id == var and isinstance(b, ast.Constant) and isinstance(b.value, str):
                return b.value
    return None


def _lowlevel_tools(tree: ast.Module, rel: str, declared) -> list[Tool]:
    tools = []
    for fn in _functions(tree):
        if not _has_decorator(fn, "call_tool"):
            continue
        all_args = fn.args.posonlyargs + fn.args.args
        if not all_args:
            continue
        var = all_args[0].arg  # the tool-name parameter
        inputs = [a.arg for a in all_args[1:]]  # e.g. `arguments`: holds the tool's arguments

        def add(name: str, body: list[ast.stmt], line: int):
            desc, params, desc_file, desc_line = declared.get(name, ("", [], None, None))
            # R1 evidence must point into this file; descriptions declared elsewhere get no line.
            tools.append(Tool(name=name, description=desc, params=params, file=rel, line=line,
                              node=ast.Module(body=body, type_ignores=[]), inputs=inputs,
                              description_line=desc_line if desc_file == rel else None,
                              handler=fn))

        # `if name != "x": raise ...` at the top of a one-tool handler: the rest of the body is "x".
        for i, stmt in enumerate(fn.body):
            if (isinstance(stmt, ast.If) and (name := _name_compare(stmt.test, var, ast.NotEq))
                    and stmt.body and isinstance(stmt.body[-1], (ast.Raise, ast.Return))):
                add(name, fn.body[i + 1:], stmt.lineno)
                break

        for node in ast.walk(fn):
            if isinstance(node, ast.If) and (name := _name_compare(node.test, var)):
                add(name, node.body, node.lineno)  # body only: elif/else branches are separate
            elif (isinstance(node, ast.Match) and isinstance(node.subject, ast.Name)
                  and node.subject.id == var):
                for case in node.cases:
                    pat = case.pattern
                    if isinstance(pat, ast.MatchValue) and isinstance(pat.value, ast.Constant):
                        add(pat.value.value, case.body, pat.lineno)
    return tools
