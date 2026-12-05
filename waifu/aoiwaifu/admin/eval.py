import html
import logging
from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr
import os
import re
import subprocess
import sys
import traceback
from io import StringIO
from time import time
from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup, Message
from pyrogram import enums
from aoiwaifu import OWNER_ID, ZYRO as app
from aoiwaifu.unit.rich_ui import premium_button

logger = logging.getLogger(__name__)
# Arbitrary code execution is intentionally limited to the configured owner.
EVAL = [int(OWNER_ID)] if int(OWNER_ID or 0) > 0 else []

async def aexec(code, client, message):
    exec('async def __aexec(client, message): ' + ''.join((f'\n {a}' for a in code.split('\n'))))
    return await locals()['__aexec'](client, message)

async def edit_or_reply(msg: Message, **kwargs):
    func = msg.edit_text if msg.from_user and msg.from_user.is_self else msg.reply_text
    await func(parse_mode=enums.ParseMode.HTML, **kwargs)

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
    old_stderr = sys.stderr
    old_stdout = sys.stdout
    redirected_output = sys.stdout = StringIO()
    redirected_error = sys.stderr = StringIO()
    stdout, stderr, exc = (None, None, None)
    try:
        await aexec(cmd, client, message)
    except Exception:
        exc = traceback.format_exc()
    stdout = redirected_output.getvalue()
    stderr = redirected_error.getvalue()
    sys.stdout = old_stdout
    sys.stderr = old_stderr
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
        filename = 'output.txt'
        with open(filename, 'w+', encoding='utf8') as out_file:
            out_file.write(evaluation)
        t2 = time()
        keyboard = InlineKeyboardMarkup([[premium_button('Runtime', emoji='HOURGLASS', style='PRIMARY', callback_data=f'runtime {t2 - t1} Seconds')]])
        await message.reply_document(document=filename, caption=f'<b>Eval</b>\n<code>{html.escape(cmd[0:980])}</code>\n\n<b>Result</b>\nAttached document', reply_markup=keyboard)
        await message.delete()
        os.remove(filename)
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
    if '\n' in text:
        code = text.split('\n')
        output = ''
        for x in code:
            shell = re.split(' (?=(?:[^\'"]|\'[^\']*\'|"[^"]*")*$)', x)
            try:
                process = subprocess.Popen(shell, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except Exception as err:
                await edit_or_reply(message, text=f'<b>ERROR :</b>\n<pre>{html.escape(str(err))}</pre>')
                continue
            output += f'<b>{html.escape(str(code))}</b>\n'
            output += process.stdout.read()[:-1].decode('utf-8')
            output += '\n'
    else:
        shell = re.split(' (?=(?:[^\'"]|\'[^\']*\'|"[^"]*")*$)', text)
        for a in range(len(shell)):
            shell[a] = shell[a].replace('"', '')
        try:
            process = subprocess.Popen(shell, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except Exception as err:
            logger.warning(err)
            return await edit_or_reply(message, text=f"<b>ERROR :</b>\n<pre>{html.escape(traceback.format_exc())}</pre>")
        output = process.stdout.read()[:-1].decode('utf-8')
    if str(output) == '\n':
        output = None
    if output:
        if len(output) > 4096:
            with open('output.txt', 'w+') as file:
                file.write(output)
            await app.send_document(message.chat.id, 'output.txt', reply_to_message_id=message.id, caption='<code>Output</code>')
            return os.remove('output.txt')
        await edit_or_reply(message, text=f'<b>OUTPUT :</b>\n<pre>{html.escape(str(output))}</pre>')
    else:
        await edit_or_reply(message, text='<b>OUTPUT :</b>\n<code>None</code>')
    await message.stop_propagation()
