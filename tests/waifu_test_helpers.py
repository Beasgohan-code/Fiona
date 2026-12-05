"""Load selected production functions without starting Telegram or Mongo clients."""
import ast
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

WAIFU = Path(__file__).resolve().parents[1] / "waifu/aoiwaifu"


def load_symbols(path, namespace, *names):
    source = WAIFU / path
    tree = ast.parse(source.read_text(encoding="utf-8"))
    nodes = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            node.decorator_list = []
            nodes.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in node.targets):
            nodes.append(node)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), namespace)
    return namespace


def callback_for(path, handler, data, uid):
    """Match real callback literals against the handler's registered regex."""
    tree = ast.parse((WAIFU / path).read_text(encoding="utf-8"))
    fn = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == handler)
    pattern = next(
        ast.literal_eval(node.args[0]) for decorator in fn.decorator_list for node in ast.walk(decorator)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "regex"
    )
    match = re.search(pattern, data)
    if match is None:
        raise AssertionError(f"{handler} doesn't handle {data!r}")
    return SimpleNamespace(from_user=SimpleNamespace(id=uid), message=object(), matches=[match], answer=AsyncMock())
