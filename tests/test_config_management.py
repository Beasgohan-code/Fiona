"""Unified launcher and local variable management regression tests."""
import ast
import html
import logging
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import dotenv
from launcher import _read_env_file, normalize_environment

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'music/AoiMusic/plugins/sudo/heroku.py'


def load_functions(names, scope):
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    for node in nodes:
        node.decorator_list = []
        node.returns = None
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), 'exec'), scope)
    return scope


class LocalEnvironmentTests(unittest.TestCase):
    def test_root_path_created_securely_independent_of_cwd(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake_source = root / 'music/AoiMusic/plugins/sudo/heroku.py'
            scope = load_functions({'_local_env_path'}, {'Path': Path, 'os': os, '__file__': str(fake_source)})
            self.assertIsNone(scope['_local_env_path']())
            path = Path(scope['_local_env_path'](create=True))
            self.assertEqual(path, root / '.env')
            self.assertEqual(path.read_text(), '')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.write_text('EXISTING=1\n')
            scope['_local_env_path'](create=True)
            self.assertEqual(path.read_text(), 'EXISTING=1\n')

    def test_dotenv_set_key_roundtrips_quoted_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.env'
            dotenv.set_key(str(path), 'TEST_VALUE', "it's a \\ test # and =")
            self.assertEqual(_read_env_file(path)['TEST_VALUE'], "it's a \\ test # and =")

    def test_env_name_validation_and_unified_restart(self):
        scope = load_functions({'_valid_var_name', '_restart_cmd'}, {'re': re, 'Path': Path,
            '__file__': str(SOURCE), 'config': SimpleNamespace(SERVICE_NAME=''),
            'shutil': SimpleNamespace(which=lambda _: None), 'sys': SimpleNamespace(executable='/python')})
        self.assertTrue(scope['_valid_var_name']('RICH_IMAGE_MESSAGES'))
        for name in ('1bad', 'A-B', 'a\nB', 'VAR=OTHER', ''):
            self.assertFalse(scope['_valid_var_name'](name))
        self.assertEqual(scope['_restart_cmd'](), ['/python', str(ROOT / 'launcher.py')])


class SetVarTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_file_created_and_direct_restart_gets_new_value(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            fake = Path(directory) / 'music/AoiMusic/plugins/sudo/heroku.py'
            replies, restart = AsyncMock(), AsyncMock()
            scope = {'Path': Path, 'os': os, 're': re, 'dotenv': dotenv, 'html': html, '__file__': str(fake),
                     'is_heroku': AsyncMock(return_value=False), 'reply_note': replies, '_restart_after_config': restart,
                     '_LOCAL_ENV_NOTICE': 'host may override', 'logger': logging.getLogger('test')}
            load_functions({'_local_env_path', '_valid_var_name', 'set_var'}, scope)
            msg = SimpleNamespace(command=['set_var', 'TEST_SETTING', 'new value'], text='/set_var TEST_SETTING new value')
            translations = {'heroku_8': 'usage', 'heroku_9': 'updated {}', 'heroku_10': 'added {}'}
            await scope['set_var'](None, msg, translations)
            path = Path(directory) / '.env'
            self.assertEqual(_read_env_file(path)['TEST_SETTING'], 'new value')
            self.assertEqual(os.environ['TEST_SETTING'], 'new value')
            self.assertIn('host may override', replies.await_args.args[1])
            restart.assert_awaited_once_with(msg)

    async def test_unwritable_or_unsupported_setting_does_not_restart(self):
        replies, restart = AsyncMock(), AsyncMock()
        scope = {'_valid_var_name': lambda _: True, 'is_heroku': AsyncMock(return_value=False),
                 '_local_env_path': lambda **kwargs: (_ for _ in ()).throw(PermissionError()),
                 'reply_note': replies, '_restart_after_config': restart, 'logger': logging.getLogger('test'),
                 'dotenv': dotenv, 'html': html, 'os': os}
        load_functions({'set_var'}, scope)
        translations = {'heroku_8': 'usage', 'heroku_9': 'updated {}', 'heroku_10': 'added {}'}
        msg = SimpleNamespace(command=['set_var', 'TEST', 'yes'], text='/set_var TEST yes')
        await scope['set_var'](None, msg, translations)
        self.assertIn('hosting panel', replies.await_args.args[1])
        msg = SimpleNamespace(command=['set_var', 'RICH_IMAGE_MESSAGES', 'True'], text='/set_var RICH_IMAGE_MESSAGES True')
        await scope['set_var'](None, msg, translations)
        self.assertIn('does not support', replies.await_args.args[1])
        restart.assert_not_awaited()

    async def test_restart_failure_notifies_user_without_disclosing_error(self):
        note = AsyncMock()
        scope = {'_restart_process': AsyncMock(side_effect=RuntimeError('secret detail')),
                 'reply_note': note, 'logger': logging.getLogger('test')}
        load_functions({'_restart_after_config'}, scope)
        await scope['_restart_after_config'](object())
        self.assertIn('restart failed', note.await_args.args[1])
        self.assertNotIn('secret detail', note.await_args.args[1])
