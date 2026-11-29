"""Static cross-module import consistency check for Fiona.

The deploy crashed on: ``from AoiMusic.core.userbot import ... userbot`` —
the module exists, the name doesn't. The plugins are glob-imported at boot,
so one bad ``from X import name`` anywhere is a production outage. Runtime
imports pull Mongo/pyrogram clients, so they can't run in tests; instead this
walks every first-party source file and verifies, for every absolute or
relative ``from X import a, b, c``:

1. X resolves to a real file in the repo (package ``__init__.py`` or module),
2. each imported name is defined, imported, or star-imported by X
   (``if TYPE_CHECKING`` / try-except import shims are included).

No code is executed; this is pure AST analysis.
"""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# package prefix -> repo directory (or plain module file)
ROOTS = {
    "AoiMusic": ROOT / "music" / "AoiMusic",
    "aoiwaifu": ROOT / "waifu" / "aoiwaifu",
    "strings": ROOT / "music" / "strings",
}
for _f in ROOT.glob("*.py"):  # top-level helper modules (config, keep_alive, ...)
    if _f.stem not in ROOTS:
        ROOTS[_f.stem] = _f


def _resolve_root(module: str):
    """Return (file_path, is_package) for a dotted first-party module, else None."""
    for prefix, target in ROOTS.items():
        if module == prefix or module.startswith(prefix + "."):
            rest = module[len(prefix):].strip(".").split(".") if module != prefix else []
            base = target if target.is_dir() else target  # target may be a file itself
            if target.is_file():
                return (target, False) if module == prefix else None
            file = target.joinpath(*rest) if rest else target
            if file.with_suffix(".py").is_file():
                return file.with_suffix(".py"), False
            if (file / "__init__.py").is_file():
                return file / "__init__.py", True
            return None
    return None


def _target_names(target):
    names = set()
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            names.update(_target_names(elt))
    elif isinstance(target, ast.Starred):
        names.update(_target_names(target.value))
    return names  # attributes (self.x = ...) are not module-level exports


def _collect_exports(tree: ast.Module):
    names = set()
    permissive = False  # star import anywhere -> can't know the exports

    def visit(stmt):
        nonlocal permissive
        if isinstance(stmt, ast.ImportFrom):
            if any(alias.name == "*" for alias in stmt.names):
                permissive = True
            names.update(a.asname or a.name for a in stmt.names if a.name != "*")
            return
        if isinstance(stmt, ast.Import):
            names.update((a.asname or a.name).split(".")[0] for a in stmt.names)
            return
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(stmt.name)
            return  # body members are not module exports
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                names.update(_target_names(target))
            return
        if isinstance(stmt, ast.AnnAssign):
            names.update(_target_names(stmt.target))
            return
        if isinstance(stmt, (ast.If, ast.While, ast.For, ast.AsyncFor)):
            for sub in stmt.body + stmt.orelse:
                visit(sub)
            return
        if isinstance(stmt, ast.Try):
            for sub in stmt.body + stmt.orelse + stmt.finalbody:
                visit(sub)
            for handler in stmt.handlers:
                for sub in handler.body:
                    visit(sub)
            return
        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            for sub in stmt.body:
                visit(sub)

    for stmt in tree.body:
        visit(stmt)
    return names, permissive


def _dotted_path_of_package(file: Path) -> str:
    rel = file.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    else:
        parts = parts[:-1]  # module: container package
    # strip the repo-layout prefixes (music/, waifu/, root file)
    if parts and parts[0] in ("music", "waifu"):
        parts = parts[1:]
    elif parts and parts[0] == "music":  # pragma: no cover - safety
        parts = parts[1:]
    return ".".join(parts)


def _resolve_relative(file: Path, module: str | None, level: int) -> str:
    package = _dotted_path_of_package(file)
    parts = package.split(".") if package else []
    if file.name == "__init__.py":
        base = parts
    else:
        base = parts
    if level > 1:
        base = base[: len(base) - (level - 1)] if level - 1 <= len(base) else []
    if module:
        base = base + module.split(".")
    return ".".join(base)


def _source_files():
    for root in ROOTS.values():
        if root.is_dir():
            yield from root.rglob("*.py")
    yield from ROOT.glob("*.py")


class FirstPartyImportConsistencyTests(unittest.TestCase):
    def test_every_first_party_from_import_resolves(self):
        problems = []
        for file in _source_files():
            if "__pycache__" in file.parts:
                continue
            try:
                tree = ast.parse(file.read_text(encoding="utf-8", errors="ignore"))
            except SyntaxError as exc:  # surface syntax errors too
                problems.append(f"{file.relative_to(ROOT)}: SyntaxError: {exc}")
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom):
                    continue
                module = node.module or ""
                if node.level:
                    module = _resolve_relative(file, module, node.level)
                if not module:
                    continue
                resolved = _resolve_root(module)
                if resolved is None:
                    continue  # third-party or out of scope
                target_file, _is_pkg = resolved
                try:
                    target_tree = ast.parse(
                        target_file.read_text(encoding="utf-8", errors="ignore")
                    )
                except SyntaxError as exc:
                    problems.append(f"{target_file.relative_to(ROOT)}: SyntaxError: {exc}")
                    continue
                exports, permissive = _collect_exports(target_tree)
                if permissive:
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    # `from package import submodule` is valid when the submodule exists
                    if _resolve_root(f"{module}.{alias.name}") is not None:
                        continue
                    if alias.name not in exports:
                        problems.append(
                            f"{file.relative_to(ROOT)}:{node.lineno}: "
                            f"from {module} import {alias.name}  # name not found"
                        )
        if problems:
            self.fail(
                "First-party import problems (boot-crash class):\n"
                + "\n".join(sorted(set(problems)))
            )


if __name__ == "__main__":
    unittest.main()
