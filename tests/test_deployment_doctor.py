"""Owner-only deployment preflight never returns credentials or runs code."""
import ast
import html
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from fiona_shared.deployment_doctor import inspect_deployment

ROOT = Path(__file__).resolve().parents[1]


class DoctorChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ('launcher.py', 'requirements.txt', '.env.example'):
            (self.root / name).write_text('')
        self.env = {'API_ID': '123', 'API_HASH': 'secret-hash', 'TOKEN': 'secret-token',
                    'MONGO_URL': 'mongodb://user:secret-password@host/db', 'OWNER_ID': '5',
                    'STRING_SESSION2': 'secret-session'}

    def test_valid_legacy_names_and_assistant(self):
        self.assertEqual(inspect_deployment(self.env, self.root, version=(3,11,5), ffmpeg=True), [])

    def test_missing_invalid_and_placeholders_never_leak_values(self):
        self.env.update(API_ID='bad-private-value', OWNER_ID='0', API_HASH='your_hash', STRING_SESSION2=',,')
        issues = inspect_deployment(self.env, self.root, version=(3,10,0), ffmpeg=False)
        output = repr(issues)
        for secret in ('bad-private-value', 'secret-token', 'secret-password', 'your_hash'):
            self.assertNotIn(secret, output)
        for expected in ('Python', 'FFmpeg', 'API_ID', 'OWNER_ID', 'API_HASH', 'assistant'):
            self.assertIn(expected, output)

    def test_missing_files_and_session_only_report_names(self):
        (self.root / 'launcher.py').unlink(); del self.env['STRING_SESSION2']
        issues = repr(inspect_deployment(self.env, self.root, version=(3,11,5), ffmpeg=True))
        self.assertIn('launcher.py', issues); self.assertIn('assistant', issues)


class DoctorAccess(unittest.IsolatedAsyncioTestCase):
    async def test_only_owner_in_private_chat_and_results_not_sent_to_ai(self):
        path = ROOT / 'waifu/aoiwaifu/plugins/chatbot/plugin.py'
        tree = ast.parse(path.read_text())
        nodes = [next(n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
                 for name in ('_private_user_id', 'deployment_doctor_command')]
        nodes[1].decorator_list = []
        inspect = unittest.mock.Mock(return_value=[('warning', 'safe finding')])
        reply = AsyncMock()
        ns = {'Message': object, 'OWNER_ID': 5, 'inspect_deployment': inspect, 'os': os, 'html': html, 'reply_panel': reply,
              'rich_card': lambda title, body, icon: body}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), ns)
        def message(uid, chatid, typ):
            return types.SimpleNamespace(from_user=types.SimpleNamespace(id=uid), chat=types.SimpleNamespace(id=chatid, type=typ), command=['doctor'])
        for msg in (message(6,6,'private'), message(5,-100,'supergroup'), message(6,5,'private')):
            await ns['deployment_doctor_command'](None, msg)
        inspect.assert_not_called(); reply.assert_not_awaited()
        await ns['deployment_doctor_command'](None, message(5,5,'private'))
        inspect.assert_called_once(); self.assertIn('safe finding', reply.await_args.args[1])
