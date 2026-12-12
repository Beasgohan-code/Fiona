"""Regression tests for the narrowly scoped eval allowlist and output handling."""

import ast
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fiona_shared.eval_capture import _BoundedStringIO, capture_eval_output

ROOT = Path(__file__).resolve().parents[1]
WAIFU_EVAL = ROOT / "waifu/aoiwaifu/admin/eval.py"
WAIFU_CONFIG = ROOT / "waifu/aoiwaifu/config.py"
MUSIC_DEV = ROOT / "music/AoiMusic/plugins/sudo/dev.py"


def load_function(path, name, namespace):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), namespace)
    return namespace[name]


class EvalOutputSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_capture_serializes_both_handlers_and_restores_on_cancel(self):
        async def print_with_pause(label, _client, _message):
            print(f"{label}: start")
            await asyncio.sleep(0.01)
            print(f"{label}: end")

        results = await asyncio.gather(
            capture_eval_output(print_with_pause, "first", None, None),
            capture_eval_output(print_with_pause, "second", None, None),
        )
        self.assertEqual({result[0] for result in results}, {
            "first: start\nfirst: end\n",
            "second: start\nsecond: end\n",
        })
        self.assertEqual([result[1:] for result in results], [("", None), ("", None)])

        original_stdout, original_stderr = sys.stdout, sys.stderr

        async def cancel_during_eval(_code, _client, _message):
            print("cancelled eval output")
            await asyncio.sleep(0)
            raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await capture_eval_output(cancel_during_eval, "cancel", None, None)
        self.assertIs(sys.stdout, original_stdout)
        self.assertIs(sys.stderr, original_stderr)

        async def close_redirected_stdout(_code, _client, _message):
            print("captured before close")
            sys.stdout.close()

        stdout, stderr, error = await capture_eval_output(
            close_redirected_stdout, "close stream", None, None
        )
        self.assertEqual(stdout, "[stdout capture unavailable]")
        self.assertEqual(stderr, "")
        self.assertIsNone(error)
        self.assertIs(sys.stdout, original_stdout)
        self.assertIs(sys.stderr, original_stderr)

        async def fail_during_eval(_code, _client, _message):
            print("captured before exception")
            raise ValueError("expected eval failure")

        stdout, stderr, error = await capture_eval_output(
            fail_during_eval, "failure", None, None
        )
        self.assertEqual(stdout, "captured before exception\n")
        self.assertEqual(stderr, "")
        self.assertIn("ValueError: expected eval failure", error)

        async def fail_with_large_message(_code, _client, _message):
            raise ValueError("x" * 70_000)

        _, _, large_error = await capture_eval_output(
            fail_with_large_message, "large failure", None, None
        )
        self.assertLess(len(large_error), 66_000)
        self.assertIn("eval output truncated after 65536 characters", large_error)

        for source_path in (WAIFU_EVAL, MUSIC_DEV):
            source_tree = ast.parse(source_path.read_text(encoding="utf-8"))
            imports_shared_capture = any(
                isinstance(node, ast.ImportFrom)
                and node.module == "fiona_shared.eval_capture"
                and any(alias.name == "capture_eval_output" for alias in node.names)
                for node in source_tree.body
            )
            self.assertTrue(imports_shared_capture, source_path)
            self.assertTrue(
                any(
                    isinstance(node, ast.Import)
                    and any(alias.name == "sys" for alias in node.names)
                    for node in source_tree.body
                ),
                f"{source_path} must preserve sys in the dynamic eval namespace",
            )
            self.assertTrue(
                any(
                    isinstance(node, ast.ImportFrom)
                    and node.module == "io"
                    and any(alias.name == "StringIO" for alias in node.names)
                    for node in source_tree.body
                ),
                f"{source_path} must preserve StringIO in the dynamic eval namespace",
            )

    def test_shared_helpers_are_importable_from_component_entrypoints(self):
        for entrypoint in (
            ROOT / "music/AoiMusic/__main__.py",
            ROOT / "waifu/aoiwaifu/__main__.py",
        ):
            source = entrypoint.read_text(encoding="utf-8")
            self.assertIn("_REPOSITORY_ROOT", source)
            self.assertIn("sys.path.insert(0, _REPOSITORY_ROOT)", source)

    def test_eval_capture_is_bounded_and_marks_truncation(self):
        output = _BoundedStringIO(limit=10)
        self.assertEqual(output.write("0123456789ABCDE"), 15)
        self.assertEqual(
            output.getvalue(),
            "0123456789\n[eval output truncated after 10 characters]",
        )

    def test_eval_users_are_an_explicit_allowlist_not_admin_powers(self):
        configure_users = load_function(WAIFU_EVAL, "_configured_eval_users", {})
        self.assertEqual(
            configure_users("123", [123, "456", 0, -1, "invalid", None]),
            [123, 456],
        )
        self.assertEqual(configure_users(0, []), [])

        parse_bool = load_function(WAIFU_CONFIG, "_parse_bool", {})
        self.assertFalse(parse_bool(None))
        self.assertFalse(parse_bool("false"))
        self.assertFalse(parse_bool("invalid"))
        self.assertTrue(parse_bool("true"))
        self.assertTrue(parse_bool("YES"))
        self.assertTrue(parse_bool("invalid", default=True))

        config_tree = ast.parse(WAIFU_CONFIG.read_text(encoding="utf-8"))
        eval_users_assignment = next(
            node
            for node in config_tree.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "EVAL_USERS"
        )
        self.assertEqual(
            ast.unparse(eval_users_assignment.value),
            "_parse_int_list(os.getenv('EVAL_USERS', ''))",
        )
        execution_gate = next(
            node
            for node in config_tree.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "ENABLE_TRUSTED_EXECUTION"
        )
        self.assertEqual(
            ast.unparse(execution_gate.value),
            "_parse_bool(os.getenv('ENABLE_TRUSTED_EXECUTION', 'false'))",
        )

        tree = ast.parse(WAIFU_EVAL.read_text(encoding="utf-8"))
        eval_assignment = next(
            node
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "EVAL" for target in node.targets)
        )
        self.assertEqual(
            ast.unparse(eval_assignment.value),
            "_configured_eval_users(CONFIG_OWNER_ID, [EXTRA_ADMIN_ID, *EVAL_USERS]) "
            "if ENABLE_TRUSTED_EXECUTION else []",
        )
        eval_expression = compile(
            ast.Expression(body=eval_assignment.value), str(WAIFU_EVAL), "eval"
        )
        eval_namespace = {
            "_configured_eval_users": configure_users,
            "CONFIG_OWNER_ID": 123,
            "EXTRA_ADMIN_ID": 456,
            "EVAL_USERS": [789],
            "ENABLE_TRUSTED_EXECUTION": False,
        }
        self.assertEqual(eval(eval_expression, eval_namespace), [])
        eval_namespace["ENABLE_TRUSTED_EXECUTION"] = True
        self.assertEqual(eval(eval_expression, eval_namespace), [123, 456, 789])
        rehearsal = (ROOT / "scripts/rehearse_deploy_imports.py").read_text(encoding="utf-8")
        self.assertIn('"ENABLE_TRUSTED_EXECUTION": "false"', rehearsal)
        self.assertIn("trusted /eval and /sh disabled by default", rehearsal)
        render_blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")
        self.assertRegex(
            render_blueprint,
            r"key: ENABLE_TRUSTED_EXECUTION\s+value: \"false\"",
        )
        for handler_name in ("executor", "shellrunner"):
            handler = next(
                node
                for node in tree.body
                if isinstance(node, ast.AsyncFunctionDef) and node.name == handler_name
            )
            matching_decorators = [
                ast.unparse(decorator)
                for decorator in handler.decorator_list
                if "filters.user(EVAL)" in ast.unparse(decorator)
            ]
            self.assertEqual(len(matching_decorators), 2, handler_name)

    async def test_large_output_files_are_unique_and_removed_on_success_or_failure(self):
        class FakeMessage:
            def __init__(self, *, send_error=None, delete_error=None):
                self.send_error = send_error
                self.delete_error = delete_error
                self.path = None
                self.content = None
                self.deleted = False

            async def reply_document(self, *, document, caption, reply_markup=None):
                self.path = document
                self.content = Path(document).read_text(encoding="utf-8")
                self.caption = caption
                self.reply_markup = reply_markup
                await asyncio.sleep(0)
                if self.send_error:
                    raise self.send_error

            async def delete(self):
                self.deleted = True
                if self.delete_error:
                    raise self.delete_error

        for source_path in (WAIFU_EVAL, MUSIC_DEV):
            send_output = load_function(
                source_path,
                "_send_eval_output_document",
                {"os": os, "tempfile": tempfile},
            )
            first, second = FakeMessage(), FakeMessage()
            await asyncio.gather(
                send_output(first, "first output", "caption one"),
                send_output(second, "second output", "caption two"),
            )
            self.assertNotEqual(first.path, second.path)
            self.assertEqual(first.content, "first output")
            self.assertEqual(second.content, "second output")
            self.assertTrue(first.deleted)
            self.assertTrue(second.deleted)
            self.assertFalse(Path(first.path).exists())
            self.assertFalse(Path(second.path).exists())

            send_failure = FakeMessage(send_error=RuntimeError("send failed"))
            with self.assertRaisesRegex(RuntimeError, "send failed"):
                await send_output(send_failure, "unsent output", "caption")
            self.assertIsNotNone(send_failure.path)
            self.assertFalse(Path(send_failure.path).exists())

            delete_failure = FakeMessage(delete_error=RuntimeError("delete failed"))
            with self.assertRaisesRegex(RuntimeError, "delete failed"):
                await send_output(delete_failure, "sent output", "caption")
            self.assertIsNotNone(delete_failure.path)
            self.assertTrue(delete_failure.deleted)
            self.assertFalse(Path(delete_failure.path).exists())


if __name__ == "__main__":
    unittest.main()
