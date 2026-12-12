import asyncio
import html
from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr
import os
import shlex
import signal
import sys
import tempfile
import traceback
from io import StringIO
from time import time

from fiona_shared.eval_capture import capture_eval_output
from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup, Message
from pyrogram import enums
from aoiwaifu import EXTRA_ADMIN_ID, ZYRO as app
from aoiwaifu.config import (
    ENABLE_TRUSTED_EXECUTION,
    EVAL_USERS,
    OWNER_ID as CONFIG_OWNER_ID,
)
from aoiwaifu.unit.rich_ui import premium_button


def _configured_eval_users(owner_id, extra_users):
    """Build the explicit trusted /eval and /sh allowlist without baked-in IDs."""
    users = []
    for value in (owner_id, *(extra_users or ())):
        try:
            user_id = int(value)
        except (TypeError, ValueError):
            continue
        if user_id > 0 and user_id not in users:
            users.append(user_id)
    return users


EVAL = (
    _configured_eval_users(CONFIG_OWNER_ID, [EXTRA_ADMIN_ID, *EVAL_USERS])
    if ENABLE_TRUSTED_EXECUTION
    else []
)


async def aexec(code, client, message):
    # This implements /eval; its Telegram handler accepts only configured EVAL IDs.
    exec('async def __aexec(client, message): ' + ''.join((f'\n {a}' for a in code.split('\n'))))  # nosec B102
    return await locals()['__aexec'](client, message)

async def edit_or_reply(msg: Message, **kwargs):
    func = msg.edit_text if msg.from_user and msg.from_user.is_self else msg.reply_text
    await func(parse_mode=enums.ParseMode.HTML, **kwargs)


_SHELL_COMMAND_TIMEOUT = 120
_SHELL_OUTPUT_LIMIT_BYTES = 64 * 1024
_MAX_SHELL_COMMANDS = 10


async def _send_eval_output_document(message, content, caption, reply_markup=None):
    """Send a unique 0600 temp file and remove it even when Telegram rejects it."""
    output_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8"
        ) as output_file:
            output_file.write(str(content))
            output_path = output_file.name
        await message.reply_document(
            document=output_path,
            caption=caption,
            reply_markup=reply_markup,
        )
        await message.delete()
    finally:
        if output_path:
            try:
                os.remove(output_path)
            except FileNotFoundError:
                pass


async def _read_admin_shell_output(stream):
    captured = bytearray()
    truncated = False
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        remaining = max(0, _SHELL_OUTPUT_LIMIT_BYTES - len(captured))
        if remaining:
            captured.extend(chunk[:remaining])
        if len(chunk) > remaining:
            truncated = True
    text = captured.decode("utf-8", "replace")
    if truncated:
        text += "\n[output truncated at 64 KiB]"
    return text.strip()


def _kill_admin_shell_process_tree(process):
    if process is None:
        return
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        elif process.returncode is None:
            process.kill()
    except ProcessLookupError:
        pass
    except OSError:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass


async def _stop_admin_shell_process(process, tasks):
    _kill_admin_shell_process_tree(process)
    wait_task = tasks[2] if len(tasks) > 2 else None
    if process is not None:
        if wait_task is None:
            wait_task = asyncio.create_task(process.wait())
        try:
            await asyncio.wait_for(asyncio.shield(wait_task), timeout=5)
        except asyncio.TimeoutError:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(asyncio.shield(wait_task), timeout=5)
            except asyncio.TimeoutError:
                wait_task.cancel()

    pending = [task for task in tasks if task is not wait_task and not task.done()]
    if pending:
        _, pending = await asyncio.wait(pending, timeout=5)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    if wait_task is not None and not wait_task.done():
        wait_task.cancel()
        await asyncio.gather(wait_task, return_exceptions=True)


def _finished_admin_shell_output(task):
    if task.done() and not task.cancelled():
        try:
            return task.result()
        except Exception:
            pass
    return ""


async def _run_admin_shell_command(command):
    try:
        args = shlex.split(command)
    except ValueError as exc:
        return "", f"Invalid command quoting: {exc}"
    if not args:
        return "", ""

    process = None
    tasks = []
    try:
        spawn_options = {"start_new_session": True} if os.name == "posix" else {}
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **spawn_options,
        )
        tasks.append(asyncio.create_task(_read_admin_shell_output(process.stdout)))
        tasks.append(asyncio.create_task(_read_admin_shell_output(process.stderr)))
        tasks.append(asyncio.create_task(process.wait()))
        _, pending = await asyncio.wait(tasks, timeout=_SHELL_COMMAND_TIMEOUT)
        if pending:
            await _stop_admin_shell_process(process, tasks)
            stdout = _finished_admin_shell_output(tasks[0])
            stderr = _finished_admin_shell_output(tasks[1])
            timeout_message = f"Command timed out after {_SHELL_COMMAND_TIMEOUT} seconds."
            return stdout, "\n".join(part for part in (stderr, timeout_message) if part)
        return tasks[0].result(), tasks[1].result()
    except asyncio.CancelledError:
        await _stop_admin_shell_process(process, tasks)
        raise
    except Exception as exc:
        await _stop_admin_shell_process(process, tasks)
        return None, f"Command failed: {type(exc).__name__}"


@app.on_edited_message(filters.command('eval') & filters.user(EVAL) & ~filters.forwarded & ~filters.via_bot)
@app.on_message(filters.command('eval') & filters.user(EVAL) & ~filters.forwarded & ~filters.via_bot)
async def executor(client: app, message: Message):
    if len(message.command) < 2:
        return await edit_or_reply(message, text='<b>What do you want to execute?</b>')
    try:
        cmd = message.text.split(' ', maxsplit=1)[1]
    except IndexError:
        return await message.delete()
    t1 = time()
    stdout, stderr, exc = await capture_eval_output(aexec, cmd, client, message)
    evaluation = '\n'
    if exc:
        evaluation += exc
    elif stderr:
        evaluation += stderr
    elif stdout:
        evaluation += stdout
    else:
        evaluation += 'Success'
    final_output = f'<b>Result</b>\n<pre>{html.escape(evaluation)}</pre>'
    if len(final_output) > 4096:
        t2 = time()
        keyboard = InlineKeyboardMarkup([[premium_button('Runtime', emoji='HOURGLASS', style='PRIMARY', callback_data=f'runtime {t2 - t1} Seconds')]])
        await _send_eval_output_document(
            message,
            evaluation,
            f'<b>Eval</b>\n<code>{html.escape(cmd[0:980])}</code>\n\n<b>Result</b>\nAttached document',
            reply_markup=keyboard,
        )
    else:
        t2 = time()
        keyboard = InlineKeyboardMarkup([[premium_button('Runtime', emoji='HOURGLASS', style='PRIMARY', callback_data=f'runtime {round(t2 - t1, 3)} Seconds'), premium_button('Delete', emoji='TRASH', style='DANGER', callback_data=f'forceclose abc|{message.from_user.id}')]])
        await edit_or_reply(message, text=final_output, reply_markup=keyboard)

@app.on_callback_query(filters.regex('runtime'))
async def runtime_func_cq(_, cq):
    lang = await get_effective_lang(cq)
    runtime = cq.data.split(None, 1)[1]
    await cq.answer(tr(runtime, lang), show_alert=True)

@app.on_callback_query(filters.regex('forceclose'))
async def forceclose_command(_, CallbackQuery):
    lang = await get_effective_lang(CallbackQuery)
    callback_data = CallbackQuery.data.strip()
    callback_request = callback_data.split(None, 1)[1]
    query, user_id = callback_request.split('|')
    if CallbackQuery.from_user.id != int(user_id):
        try:
            return await CallbackQuery.answer(tr("These aren't your limits to test.", lang), show_alert=True)
        except Exception:
            return
    await CallbackQuery.message.delete()
    try:
        await CallbackQuery.answer()
    except Exception:
        return

@app.on_edited_message(filters.command('sh') & filters.user(EVAL) & ~filters.forwarded & ~filters.via_bot)
@app.on_message(filters.command('sh') & filters.user(EVAL) & ~filters.forwarded & ~filters.via_bot)
async def shellrunner(_, message: Message):
    if len(message.command) < 2:
        return await edit_or_reply(message, text='<b>Example</b>\n/sh git pull')
    text = message.text.split(None, 1)[1]
    multiline = "\n" in text
    commands = [line for line in text.splitlines() if line.strip()]
    if len(commands) > _MAX_SHELL_COMMANDS:
        return await edit_or_reply(
            message,
            text=f"<b>Limit each /sh request to {_MAX_SHELL_COMMANDS} commands.</b>",
        )

    transcript = ""
    for command in commands:
        stdout, stderr = await _run_admin_shell_command(command)
        if multiline:
            transcript += f"Command: {command}\n"
        if stdout:
            transcript += f"Output:\n{stdout}\n"
        if stderr:
            transcript += f"Error:\n{stderr}\n"
        if len(transcript) > 1_000_000:
            transcript = transcript[:1_000_000] + "\n[transcript truncated]"
            break

    if not transcript.strip():
        transcript = "None"

    if len(transcript) > 4096:
        output_file = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".txt", delete=False, encoding="utf-8"
            ) as file:
                file.write(transcript)
                output_file = file.name
            await app.send_document(
                message.chat.id,
                output_file,
                reply_to_message_id=message.id,
                caption="<code>Output</code>",
            )
        finally:
            if output_file and os.path.exists(output_file):
                os.remove(output_file)
    else:
        await edit_or_reply(
            message,
            text=f"<b>OUTPUT :</b>\n<pre>{html.escape(transcript)}</pre>",
        )

    await message.stop_propagation()
