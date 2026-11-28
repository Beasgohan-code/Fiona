"""Every static inline-button callback_data must be reachable.

Buttons are dead-ends if no on_callback_query handler accepts their data —
Telegram spins forever on tap. This scan pairs every static callback_data
literal with a handler: it matches filters.regex(...) anchors (including
keyword `pattern=`) or the substring of the callback_data appearing inside a
filters.create(...) predicate's source (e.g. lambdas dispatched on
`query.data == 'confirm_gift'`). Dynamic f-string button payloads are skipped;
prefix families built dynamically are covered by targeted tests instead.
"""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("waifu", "music")
SKIP_DIRS = {"__pycache__", "node_modules", ".venv", ".git"}


def _python_files():
    for source in SOURCES:
        for path in (ROOT / source).rglob("*.py"):
            if not any(part in SKIP_DIRS for part in path.parts):
                yield path


def _handler_regexes(path, tree):
    patterns = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "on_callback_query"):
            continue
        args = list(node.args) + [kw.value for kw in node.keywords]
        for arg in args:
            for sub in ast.walk(arg):
                if not (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "regex"
                ):
                    continue
                candidate = sub.args[0] if sub.args else next(
                    (kw.value for kw in sub.keywords if kw.arg == "pattern"), None
                )
                if candidate is None:
                    continue
                try:
                    pattern = ast.literal_eval(candidate)
                except Exception:
                    continue
                if isinstance(pattern, str):
                    patterns.append(compiled := re.compile(pattern))
    return patterns


def _create_predicate_sources(path, tree):
    sources = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "create"):
            continue
        if node.args:
            sources.append(ast.get_source_segment(path.read_text(encoding="utf-8"), node.args[0]) or "")
    return sources


class CallbackCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Handlers are visible across modules: collect them globally first.
        cls.regexes = []
        cls.predicates = []
        for path in _python_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            cls.regexes.extend(_handler_regexes(path, tree))
            cls.predicates.extend(_create_predicate_sources(path, tree))

    def test_every_static_callback_data_has_a_handler(self):
        offenders = []
        for path in _python_files():
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src)
            regexes, predicate_srcs = self.regexes, self.predicates
            for node in ast.walk(tree):
                if not isinstance(node, ast.keyword) or node.arg != "callback_data":
                    continue
                value = node.value
                if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
                    continue  # f-string payloads: covered by family tests instead
                data = value.value
                reachable = any(r.search(data) for r in regexes) or any(
                    data in predicate for predicate in predicate_srcs
                )
                if not reachable:
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno} {data!r}")
        self.assertEqual(offenders, [], "Callback buttons without handlers:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
