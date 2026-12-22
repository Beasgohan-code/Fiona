import asyncio

from pyrogram import Client, enums
from pyrogram.errors import ChatWriteForbidden
import config

from ..logging import LOGGER

assistants = []
assistantids = []


class Userbot(Client):
    def __init__(self):
        self.clients = []
        self.sessions = config.STRING_SESSIONS

        for i, session in enumerate(self.sessions, start=1):
            client = Client(
                f"AoiMusicString{i}",
                api_id=config.API_ID,
                api_hash=config.API_HASH,
                in_memory=True,
                no_updates=True,
                workers=config.ASSISTANT_WORKERS,
                max_concurrent_transmissions=config.ASSISTANT_MAX_TRANSMISSIONS,
                session_string=session.strip(),
            )
            self.clients.append(client)

    async def _start(self, client, index):
        LOGGER(__name__).info("Starting Assistant Client #%d...", index)
        try:
            await asyncio.wait_for(client.start(), timeout=45)
            get_me = await asyncio.wait_for(client.get_me(), timeout=20)
            client.username = get_me.username
            client.id = get_me.id
            client.mention = get_me.mention
            client.name = f"{get_me.first_name or ''} {get_me.last_name or ''}".strip()
            assistants.append(index)
            assistantids.append(get_me.id)
            LOGGER(__name__).info("Assistant #%d Started as %s (@%s)", index, client.name, client.username)

            if config.LOGGER_ID:
                import html as _html
                safe_name = _html.escape(str(client.name))
                safe_username = _html.escape(str(client.username))
                safe_mention = f"<a href='tg://user?id={int(client.id)}'>{safe_name}</a>"
                assistant_msg = f"""
🤖 <b>Assistant started</b>

🧑 <b>Name:</b> {safe_mention}
🔑 <b>ID:</b> <code>{int(client.id)}</code>
🔗 <b>Username:</b> @{safe_username}
🔢 <b>Instance:</b> <code>#{index}</code>
📡 <b>Status:</b> Active
🎵 <b>Role:</b> Voice chat assistant

⚡ Ready to join voice chats
💎 Premium streaming active
"""
                try:
                    await asyncio.wait_for(client.send_message(config.LOGGER_ID, assistant_msg, parse_mode=enums.ParseMode.HTML), timeout=15)
                except ChatWriteForbidden:
                    try:
                        await asyncio.wait_for(client.join_chat(config.LOGGER_ID), timeout=15)
                        await asyncio.wait_for(client.send_message(config.LOGGER_ID, assistant_msg, parse_mode=enums.ParseMode.HTML), timeout=15)
                    except Exception as ex:
                        LOGGER(__name__).warning(
                            "Assistant Account %d could not access log group (non-fatal): %s",
                            index,
                            type(ex).__name__,
                        )
                except Exception as ex:
                    LOGGER(__name__).warning(
                        "Assistant Account %d could not send log message (non-fatal): %s",
                        index,
                        type(ex).__name__,
                    )

        except Exception as e:
            LOGGER(__name__).error(
                "Assistant Account %d failed to start: %s: %s", index, type(e).__name__, e
            )

    async def start(self):
        if not self.clients:
            LOGGER(__name__).warning("No Assistant Clients configured.")
            return
        tasks = [self._start(client, i) for i, client in enumerate(self.clients, start=1)]
        await asyncio.gather(*tasks)

    async def stop(self):
        """Gracefully stop all clients."""
        # PyTgCalls registers handlers on these clients. Retain them across
        # owner off/on cycles so restarting music can reuse the call objects.
        clients = [client for client in self.clients if getattr(client, "is_connected", True)]
        results = await asyncio.gather(
            *(client.stop(clear_handlers=False) for client in clients), return_exceptions=True
        )
        failures = [result for result in results if isinstance(result, BaseException)]
        if failures:
            LOGGER(__name__).error("Failed to stop %d assistant session(s).", len(failures))
            raise RuntimeError("One or more assistant sessions could not be stopped.") from failures[0]

    def __getattr__(self, name):
        if not self.clients:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
        first_client = self.clients[0]
        if hasattr(first_client, name):
            return getattr(first_client, name)
        raise AttributeError(f"'{type(first_client).__name__}' object has no attribute '{name}'")
