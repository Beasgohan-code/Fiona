

import asyncio
import html
import os
import signal
import sys
import tempfile
import traceback
from inspect import getfullargspec
from io import StringIO
from time import time

from fiona_shared.eval_capture import capture_eval_output

from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup, Message

from AoiMusic import app
from AoiMusic.misc import SUDOERS
from AoiMusic.utils.premium import close_btn, nav_btn

## -------- end of required imports to run this script

## ------ Below are some optional Imports you can remove it if is imported  you don't need to import it when using eval command

from pyrogram.raw.functions import *
from pyrogram.raw.types import *

from AoiMusic import userbot
from AoiMusic.core.call import AoiCall

## end


_SHELL_COMMAND_TIMEOUT = 120
_SHELL_OUTPUT_LIMIT_BYTES = 64 * 1024
_MAX_SHELL_COMMANDS = 10


async def _send_eval_output_document(message, content, caption, reply_markup=None):
    """Send eval output from a unique temporary file, cleaning it on failures too."""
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


async def _read_shell_output(stream):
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


def _kill_shell_process_tree(process):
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


async def _run_shell_command(command):
    process = None
    tasks = []
    try:
        spawn_options = {"start_new_session": True} if os.name == "posix" else {}
        process = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **spawn_options,
        )
        tasks = [
            asyncio.create_task(_read_shell_output(process.stdout)),
            asyncio.create_task(_read_shell_output(process.stderr)),
            asyncio.create_task(process.wait()),
        ]
        _, pending = await asyncio.wait(
            tasks, timeout=_SHELL_COMMAND_TIMEOUT
        )
        if pending:
            _kill_shell_process_tree(process)
            await asyncio.gather(*tasks, return_exceptions=True)
            stdout = tasks[0].result() if not tasks[0].exception() else ""
            stderr = tasks[1].result() if not tasks[1].exception() else ""
            timeout_message = f"Command timed out after {_SHELL_COMMAND_TIMEOUT} seconds."
            return stdout, "\n".join(part for part in (stderr, timeout_message) if part)
        return tasks[0].result(), tasks[1].result()
    except asyncio.CancelledError:
        _kill_shell_process_tree(process)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        raise
    except Exception:
        _kill_shell_process_tree(process)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return None, traceback.format_exc()


async def aexec(code, client, message):
    local_vars = {}
    # This dynamic execution implements /eval; its Telegram handler is SUDOERS-gated.
    exec(  # nosec B102
        "async def __aexec(client, message): "
        + "".join(f"\n {a}" for a in code.split("\n")),
        globals(),
        local_vars,
    )
    __aexec_func = local_vars["__aexec"]
    return await __aexec_func(client, message)


async def edit_or_reply(msg: Message, **kwargs):
    func = msg.edit_text if msg.from_user.is_self else msg.reply
    spec = getfullargspec(func.__wrapped__).args
    await func(**{k: v for k, v in kwargs.items() if k in spec})


@app.on_edited_message(
    filters.command(["ev", "eval"]) & SUDOERS & ~filters.forwarded & ~filters.via_bot
)
@app.on_message(
    filters.command(["ev", "eval"]) & SUDOERS & ~filters.forwarded & ~filters.via_bot
)
async def executor(client: app, message: Message):
    if len(message.command) < 2:
        return await edit_or_reply(message, text="<b>Give me something to exceute</b>")
    try:
        cmd = message.text.split(" ", maxsplit=1)[1]
    except IndexError:
        return await message.delete()
    t1 = time()
    stdout, stderr, exc = await capture_eval_output(aexec, cmd, client, message)
    evaluation = "\n"
    if exc:
        evaluation += exc
    elif stderr:
        evaluation += stderr
    elif stdout:
        evaluation += stdout
    else:
        evaluation += "Success"
    final_output = f"<b>RESULTS:</b>\n<pre language='python'>{html.escape(evaluation)}</pre>"
    if len(final_output) > 4096:
        t2 = time()
        keyboard = InlineKeyboardMarkup(
            [[nav_btn(text="⏳", callback_data=f"runtime {t2-t1} Seconds")]]
        )
        await _send_eval_output_document(
            message,
            evaluation,
            f"<b>EVAL :</b>\n<code>{html.escape(cmd[0:980])}</code>\n\n<b>Results:</b>\nAttached Document",
            reply_markup=keyboard,
        )
    else:
        from AoiMusic.utils.rich_msg import (
            rich_button,
            rich_button_row,
            rich_esc,
            send_rich,
        )

        t2 = time()
        result_body = rich_button_row(
            rich_button("Runtime", callback_data=f"runtime {round(t2-t1, 3)} Seconds", style="primary", emoji="TIMER_COOLDOWN"),
            rich_button("Close", callback_data=f"forceclose abc|{message.from_user.id}", style="danger", emoji="CLOSE"),
        )
        mid = await send_rich(
            message.chat.id,
            f"<p><b>RESULTS:</b></p><p><pre language='python'>{rich_esc(evaluation)}</pre></p>"
            + result_body,
        )
        if not mid:
            keyboard = InlineKeyboardMarkup(
                [
                    [
                        nav_btn(
                            text="⏳",
                            callback_data=f"runtime {round(t2-t1, 3)} Seconds",
                        ),
                        close_btn(
                            text="🗑",
                            callback_data=f"forceclose abc|{message.from_user.id}",
                        ),
                    ]
                ]
            )
            await edit_or_reply(message, text=final_output, reply_markup=keyboard)


@app.on_callback_query(filters.regex(r"runtime"))
async def runtime_func_cq(_, cq):
    runtime = cq.data.split(None, 1)[1]
    await cq.answer(runtime, show_alert=True)


@app.on_callback_query(filters.regex("forceclose"))
async def forceclose_command(_, CallbackQuery):
    callback_data = CallbackQuery.data.strip()
    callback_request = callback_data.split(None, 1)[1]
    query, user_id = callback_request.split("|")
    if CallbackQuery.from_user.id != int(user_id):
        try:
            return await CallbackQuery.answer(
                "This is not for you stay away from here", show_alert=True
            )
        except Exception:
            return
    await CallbackQuery.message.delete()
    try:
        await CallbackQuery.answer()
    except Exception:
        return


@app.on_edited_message(
    filters.command("sh") & SUDOERS & ~filters.forwarded & ~filters.via_bot
)
@app.on_message(filters.command("sh") & SUDOERS & ~filters.forwarded & ~filters.via_bot)
async def shellrunner(_, message: Message):
    if len(message.command) < 2:
        return await edit_or_reply(
            message, text="<b>Give some commands like:</b>\n/sh git pull"
        )

    text = message.text.split(None, 1)[1]
    multiline = "\n" in text
    commands = [line for line in text.splitlines() if line.strip()]
    if len(commands) > _MAX_SHELL_COMMANDS:
        return await edit_or_reply(
            message,
            text=f"<b>Limit each /sh request to {_MAX_SHELL_COMMANDS} commands.</b>",
        )

    output = ""
    for command in commands:
        stdout, stderr = await _run_shell_command(command)
        if multiline:
            output += f"<b>Command:</b> {html.escape(command)}\n"
        if stdout:
            output += f"<b>Output:</b>\n<pre>{html.escape(stdout)}</pre>\n"
        if stderr:
            output += f"<b>Error:</b>\n<pre>{html.escape(stderr)}</pre>\n"
        if len(output) > 1_000_000:
            output = output[:1_000_000] + "\n[transcript truncated]"
            break

    if not output.strip():
        output = "<b>OUTPUT :</b>\n<code>None</code>"

    if len(output) > 4096:
        output_file = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".txt", delete=False, encoding="utf-8"
            ) as file:
                file.write(output)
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
        await edit_or_reply(message, text=output)

    await message.stop_propagation()
