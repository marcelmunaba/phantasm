"""M1: find MCP tool handlers in a repo. Parses source with `ast`; never imports or runs it.

Registration styles recognized:
  1. Decorators ending in `.tool`:  @mcp.tool, @mcp.tool(), @mcp.tool(name=..., description=...)
  2. Registration calls:            mcp.add_tool(fn), mcp.tool()(fn)
  3. Low-level server API:          one @server.call_tool() handler dispatching on the tool name
                                    (`if name == "x":` / `elif` / `match name: case "x":`),
                                    with descriptions taken from @server.list_tools().
Anything else (tools built in loops, from config, ...) is not guessed at.
"""

from __future__ import annotations

import ast
from pathlib import Path

from .model import Tool

# Directories never scanned: VCS data, virtualenvs, vendored packages, and test suites
# (tests often define throwaway tools that would show up as false tools).
SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "site-packages",
             "build", "dist", "tests", "test"}

# Parameters the framework fills in, not the model.
FRAMEWORK_PARAMS = {"self", "cls", "ctx", "context"}


def iter_python_files(root: Path):
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if not any(part in SKIP_DIRS for part in rel.parts[:-1]):
            yield path, rel.as_posix()


def parse_repo(root: Path, only: list[Path] | None = None) -> tuple[dict[str, ast.Module], list[str]]:
    """Parse every Python file (or just `only`). Returns {relative path: tree} and error messages."""
    trees, errors = {}, []
    files = [(p, p.relative_to(root).as_posix()) for p in only] if only else iter_python_files(root)
    for path, rel in files:
        try:
            trees[rel] = ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=rel)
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

    tools: list[Tool] = []
    for rel, tree in trees.items():
        found = _decorated_tools(tree, rel) + _registered_tools(tree, rel) + _lowlevel_tools(tree, rel, declared)
        _attach_enclosing(tree, found)
        tools += found
    return _dedupe(tools)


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

def _decorated_tools(tree: ast.Module, rel: str) -> list[Tool]:
    tools = []
    for fn in _functions(tree):
        for dec in fn.decorator_list:
            if _attr_name(dec) == "tool":
                tools.append(_tool_from_function(fn, rel, dec))
                break
    return tools


# --- style 2: mcp.add_tool(fn) and mcp.tool()(fn) ------------------------

def _registered_tools(tree: ast.Module, rel: str) -> list[Tool]:
    by_name = {fn.name: fn for fn in _functions(tree)}
    tools = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args or not isinstance(node.args[0], ast.Name):
            continue
        fn = by_name.get(node.args[0].id)
        if fn is None:
            continue
        if _attr_name(node.func) == "add_tool" and not isinstance(node.func, ast.Call):
            tools.append(_tool_from_function(fn, rel, node))  # mcp.add_tool(fn, name=..., ...)
        elif isinstance(node.func, ast.Call) and _attr_name(node.func) == "tool":
            tools.append(_tool_from_function(fn, rel, node.func))  # mcp.tool(...)(fn)
    return tools


# --- style 3: low-level server -------------------------------------------

def _has_decorator(fn, attr: str) -> bool:
    return any(_attr_name(d) == attr for d in fn.decorator_list)


def _declared_lowlevel_tools(tree: ast.Module, rel: str) -> dict[str, tuple]:
    """Read `Tool(name=..., description=..., inputSchema={...})` literals inside list_tools()."""
    out = {}
    for fn in _functions(tree):
        if not _has_decorator(fn, "list_tools"):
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
