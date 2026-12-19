"""Vote-skip binds votes to a live player and a specific queue entry."""
import ast
import asyncio
import importlib.util
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / 'music/AoiMusic/plugins/admins/voteskip.py'
CALL = ROOT / 'music/AoiMusic/core/call.py'


class Filter:
    def __and__(self, _): return self
    def __invert__(self): return self


class Bot:
    def on_message(self, *args, **kwargs): return lambda f: f
    def on_callback_query(self, *args, **kwargs): return lambda f: f


def load_voteskip():
    pyrogram = types.ModuleType('pyrogram')
    pyrogram.filters = types.SimpleNamespace(regex=lambda _: Filter(), group=Filter())
    config = types.ModuleType('config'); config.BANNED_USERS = Filter(); config.VOTE_SKIP_LIMIT = 2
    strings = types.ModuleType('strings'); strings.command = lambda _: Filter()
    main = types.ModuleType('AoiMusic'); main.app = Bot()
    core = types.ModuleType('AoiMusic.core.call'); core.AoiCall = types.SimpleNamespace(change_stream=AsyncMock(return_value=True))
    misc = types.ModuleType('AoiMusic.misc'); misc.SUDOERS = {1}; misc.db = {}
    database = types.ModuleType('AoiMusic.utils.database'); database.group_assistant = AsyncMock(return_value=object())
    rich = types.ModuleType('AoiMusic.utils.rich_msg'); rich.pemoji = lambda _: ''; rich.send_note = AsyncMock(); rich.reply_note = AsyncMock()
    modules = {'pyrogram':pyrogram, 'config':config, 'strings':strings, 'AoiMusic':main,
               'AoiMusic.core.call':core, 'AoiMusic.misc':misc, 'AoiMusic.utils.database':database, 'AoiMusic.utils.rich_msg':rich}
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('voteskip_test', PATH)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def make_query(chat=-100, payload='VSkip|-100', mid=101, uid=8):
    return types.SimpleNamespace(data=payload, message=types.SimpleNamespace(id=mid, chat=types.SimpleNamespace(id=chat, type='supergroup')),
                                 from_user=types.SimpleNamespace(id=uid, is_bot=False), answer=AsyncMock())


def make_client(status='member', manage=False):
    member = types.SimpleNamespace(status=types.SimpleNamespace(value=status), is_member=True,
                                   privileges=types.SimpleNamespace(can_manage_video_chats=manage))
    return types.SimpleNamespace(get_chat_member=AsyncMock(return_value=member))


class VoteSkipTests(unittest.IsolatedAsyncioTestCase):
    async def test_cross_chat_old_card_and_non_members_are_denied(self):
        m = load_voteskip(); head={'title':'A','vidid':'same','rich_mid':101}; m.db[-100]=[head]
        c=make_client()
        forged=make_query(chat=-200); await m.vskip_callback(c, forged)
        c.get_chat_member.assert_not_awaited()
        stale=make_query(mid=99); await m.vskip_callback(c, stale)
        self.assertIn('out of date',stale.answer.await_args.args[0])
        left=make_query(); await m.vskip_callback(make_client(status='left'), left)
        self.assertIn('membership',left.answer.await_args.args[0])
        m.AoiCall.change_stream.assert_not_awaited()

    async def test_duplicate_votes_and_identical_tracks_are_separate(self):
        m=load_voteskip(); first={'title':'same','vidid':'id','rich_mid':101}; second=dict(first); second['rich_mid']=102
        m.db[-100]=[first, second]; c=make_client()
        first_vote=make_query(uid=8); await m.vskip_callback(c,first_vote)
        self.assertIn('1/2', first_vote.answer.await_args.args[0])
        duplicate=make_query(uid=8); await m.vskip_callback(c,duplicate)
        self.assertIn('1/2', duplicate.answer.await_args.args[0])
        m.db[-100].pop(0)
        new_vote=make_query(mid=102,uid=8); await m.vskip_callback(c,new_vote)
        self.assertIn('1/2',new_vote.answer.await_args.args[0])
        m.AoiCall.change_stream.assert_not_awaited()

    async def test_quorum_bypasses_natural_end_guard_with_expected_head(self):
        m=load_voteskip(); head={'title':'Track','vidid':'id','rich_mid':101}; m.db[-100]=[head]; c=make_client()
        await m.vskip_callback(c,make_query(uid=8))
        q=make_query(uid=9); await m.vskip_callback(c,q)
        self.assertIn('requested',q.answer.await_args.args[0])
        args=m.AoiCall.change_stream.await_args
        self.assertEqual(args.args[1],-100); self.assertTrue(args.kwargs['manual'])
        self.assertIs(args.kwargs['expected_head'],head)

    async def test_membership_lookup_failure_and_unaccepted_skip_do_not_report_success(self):
        m=load_voteskip(); m.db[-100]=[{'title':'Track','rich_mid':101}]
        c=make_client(); c.get_chat_member.side_effect=RuntimeError('unavailable')
        q=make_query(); await m.vskip_callback(c,q)
        self.assertIn('membership',q.answer.await_args.args[0])
        m.AoiCall.change_stream.return_value=False
        q=make_query(); await m.vskip_callback(make_client(status='administrator',manage=True),q)
        self.assertIn('unavailable',q.answer.await_args.args[0])

    async def test_concurrent_quorum_cannot_skip_two_tracks(self):
        m=load_voteskip(); head={'title':'Track','rich_mid':101}; m.db[-100]=[head]
        async def slow(*args, **kwargs):
            await asyncio.sleep(0); m.db[-100]=[{'title':'Next','rich_mid':102}]; return True
        m.AoiCall.change_stream.side_effect=slow
        await m.vskip_callback(make_client(),make_query(uid=7))
        q1,q2=make_query(uid=8),make_query(uid=9)
        await asyncio.gather(m.vskip_callback(make_client(),q1),m.vskip_callback(make_client(),q2))
        self.assertEqual(m.AoiCall.change_stream.await_count,1)
        self.assertIn('out of date', q2.answer.await_args.args[0])


class ManualAdvanceTests(unittest.IsolatedAsyncioTestCase):
    def load_method(self, queue, set_loop):
        tree=ast.parse(CALL.read_text()); cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Call')
        method=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='change_stream')
        ns={'asyncio':asyncio,'time':time,'_end_locks':{},'_end_last':{},'_END_DEDUP_WINDOW':2.5,
            '_track_started':{},'db':{-100:queue},'set_loop':set_loop,'LOGGER':lambda _:types.SimpleNamespace(info=lambda *args:None), '__name__':'test'}
        exec(compile(ast.Module(body=[method],type_ignores=[]),str(CALL),'exec'),ns)
        return ns['change_stream']

    async def test_manual_request_ignores_natural_end_window_but_requires_current_head(self):
        first={'title':'first','seconds':300}; queue=[first]; set_loop=AsyncMock()
        fn=self.load_method(queue,set_loop); obj=types.SimpleNamespace(_advance_queue=AsyncMock())
        mod=types.ModuleType('fiona_shared.music_control'); mod.music_control=types.SimpleNamespace(enabled=True)
        with patch.dict(sys.modules,{'fiona_shared.music_control':mod}):
            self.assertFalse(await fn(obj,object(),-100,manual=True,expected_head={'title':'first'}))
            self.assertTrue(await fn(obj,object(),-100,manual=True,expected_head=first))
        obj._advance_queue.assert_awaited_once(); set_loop.assert_awaited_once_with(-100,0)

    async def test_queue_change_during_loop_reset_prevents_advance(self):
        first={'title':'first'}; queue=[first]
        async def mutate(*_): queue[:]=[{'title':'next'}]
        fn=self.load_method(queue,AsyncMock(side_effect=mutate)); obj=types.SimpleNamespace(_advance_queue=AsyncMock())
        mod=types.ModuleType('fiona_shared.music_control'); mod.music_control=types.SimpleNamespace(enabled=True)
        with patch.dict(sys.modules,{'fiona_shared.music_control':mod}):
            self.assertFalse(await fn(obj,object(),-100,manual=True,expected_head=first))
        obj._advance_queue.assert_not_awaited()

class AdminCallbackScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_player_control_rejects_forged_cross_chat_before_permissions(self):
        path = ROOT / 'music/AoiMusic/plugins/admins/callback.py'
        tree = ast.parse(path.read_text())
        func = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'admin_callback')
        func.decorator_list = []
        active = AsyncMock(return_value=True)
        ns = {'re':__import__('re'), 'is_active_chat':active}
        exec(compile(ast.Module(body=[func], type_ignores=[]), str(path), 'exec'), ns)
        query = make_query(chat=-200, payload='ADMIN Stop|-100')
        await ns['admin_callback'](object(), query, {})
        active.assert_not_awaited()
        self.assertIn('not valid', query.answer.await_args.args[0])
