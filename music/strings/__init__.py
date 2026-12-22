

import re
import os
import sys
import yaml
from typing import Dict, List, Union

from pyrogram import filters
from pyrogram.types import Message
from pyrogram import Client
from pyrogram.enums import ChatType

from fiona_shared.plain_commands import plain_command_control, register_commands

from AoiMusic.misc import SUDOERS


from AoiMusic.utils.database import get_lang, is_maintenance_active
from AoiMusic.utils.premium import normalize_text

import logging

LOGGER = logging.getLogger(__name__)

languages = {}
commands = {}
helpers = {}
languages_present = {}


def load_yaml_file(file_path: str) -> dict:
    with open(file_path, "r", encoding="utf8") as file:
        return yaml.safe_load(file)


def normalize_strings(data):
    """Replace every emoji in the strings with premium-db-available ones."""
    if isinstance(data, dict):
        return {k: normalize_strings(v) for k, v in data.items()}
    if isinstance(data, list):
        return [normalize_strings(v) for v in data]
    if isinstance(data, str):
        return normalize_text(data)
    return data


def get_command(lang: str = "en") -> Union[str, List[str]]:
    if lang not in commands:
        lang = "en"
    return commands[lang]


def get_string(lang: str):
    return languages[lang]


def get_helpers(lang: str):
    return helpers[lang]


# Load English commands first and set English keys
commands["en"] = load_yaml_file(r"./strings/cmds/en.yml")
english_keys = set(commands["en"].keys())

for filename in os.listdir(r"./strings/cmds/"):
    if filename.endswith(".yml") and filename != "en.yml":
        language_code = filename[:-4]
        commands[language_code] = load_yaml_file(
            os.path.join(r"./strings/cmds/", filename)
        )

        missing_keys = english_keys - set(commands[language_code].keys())
        if missing_keys:
            print(
                f"Error: Missing keys in strings/cmds/{language_code}.yml: {', '.join(missing_keys)}"
            )
            sys.exit(1)

for filename in os.listdir(r"./strings/helpers/"):
    if filename.endswith(".yml"):
        language_code = filename[:-4]
        helpers[language_code] = load_yaml_file(
            os.path.join(r"./strings/helpers/", filename)
        )

if "en" not in languages:
    languages["en"] = load_yaml_file(r"./strings/langs/en.yml")
    languages_present["en"] = languages["en"]["name"]

for filename in os.listdir(r"./strings/langs/"):
    if filename.endswith(".yml") and filename != "en.yml":
        language_name = filename[:-4]
        languages[language_name] = load_yaml_file(
            os.path.join(r"./strings/langs/", filename)
        )

        for item in languages["en"]:
            if item not in languages[language_name]:
                languages[language_name][item] = languages["en"][item]

        try:
            languages_present[language_name] = languages[language_name]["name"]
        except KeyError:
            print(
                "Nyxa could not load a language file. Check the files in strings/langs/."
            )
            sys.exit()

# Replace every emoji with a premium-database-available equivalent
for _lang_code in languages:
    _lang_name = languages[_lang_code].get("name")
    languages[_lang_code] = normalize_strings(languages[_lang_code])
    if _lang_name is not None:
        # language display names use tag-sequence flags - keep them intact
        languages[_lang_code]["name"] = _lang_name
for _helper_code in helpers:
    helpers[_helper_code] = normalize_strings(helpers[_helper_code])
for _command_code in commands:
    commands[_command_code] = normalize_strings(commands[_command_code])

if not commands:
    print(
        "Nyxa could not load command definitions. Check the files in strings/cmds/."
    )
    sys.exit()


# Extra prefixes accepted by every music command, in addition to "/".
# The word prefix lets users address the bot by name, e.g. "nyxa play believer".
EXTRA_COMMAND_PREFIXES = (
    ".", "!", "?", ",", ";", "-", "+", "*",
    "nyxa ", "Nyxa ", "NYXA ",
)


def command(
    commands: Union[str, List[str]],
    prefixes: Union[str, List[str], None] = "/",
    case_sensitive: bool = False,
):
    command_keys = [commands] if isinstance(commands, str) else commands
    for translations in globals()["commands"].values():
        for key in command_keys:
            aliases = translations.get(key, [])
            register_commands([aliases] if isinstance(aliases, str) else aliases)

    async def func(flt, client: Client, message: Message):
        raw = message.text or message.caption or ""
        if not plain_command_control.enabled and not any(
            raw.startswith(prefix) for prefix in flt.prefixes if prefix
        ):
            return False
        # Blocking Mongo reads must never kill a command silently: if the
        # database is unreachable, degrade to English strings and fail open on
        # maintenance mode, so the owner/sudo can still diagnose live. When
        # the database is healthy this behaves exactly as before.
        try:
            lang_code = await get_lang(message.chat.id)
        except Exception as exc:
            LOGGER.warning("command(): get_lang failed (%s); using en", exc)
            lang_code = "en"
        try:
            _ = get_string(lang_code)
        except Exception:
            _ = get_string("en")

        try:
            maintenance_active = await is_maintenance_active()
        except Exception as exc:
            # Unknown is not permission to lock everyone out. The state helper
            # normally handles Mongo outages; keep this guard fail-open if an
            # unexpected failure escapes it.
            LOGGER.warning("command(): maintenance check failed (%s); allowing command", exc)
            maintenance_active = False
        if maintenance_active:
            if (
                message.from_user and message.from_user.id not in SUDOERS
            ) or not message.from_user:
                LOGGER.info(
                    "command(): maintenance mode — dropping %r from user %s in chat %s (sudo=%s)",
                    (message.text or "").split(maxsplit=1)[0],
                    getattr(message.from_user, "id", None),
                    message.chat.id,
                    sorted(SUDOERS) if SUDOERS else "[]",
                )
                if message.chat.type == ChatType.PRIVATE:
                    try:
                        await message.reply_text(_["maint_4"])
                        LOGGER.info("command(): maintenance notice delivered to %s", message.chat.id)
                    except Exception as send_exc:
                        LOGGER.warning(
                            "command(): maintenance notice FAILED for chat %s: %s: %s",
                            message.chat.id, type(send_exc).__name__, send_exc,
                        )
                    return False
                return False

        if isinstance(commands, str):
            commands_list = [commands]
        else:
            commands_list = commands

        # Get localized and English commands
        localized_commands = []
        en_commands = []
        for cmd in commands_list:
            localized_cmd = get_command(lang_code)[cmd]
            if isinstance(localized_cmd, str):
                localized_commands.append(localized_cmd)
            elif isinstance(localized_cmd, list):
                localized_commands.extend(localized_cmd)

            en_cmd = get_command("en")[cmd]
            if isinstance(en_cmd, str):
                en_commands.append(en_cmd)
            elif isinstance(en_cmd, list):
                en_commands.extend(en_cmd)

        username = client.me.username or ""
        text = message.text or message.caption
        message.command = None

        if not text:
            return False

        def match_command(cmd, text, with_prefix=True):
            if with_prefix and flt.prefixes:
                for prefix in flt.prefixes:
                    if text.startswith(prefix):
                        without_prefix = text[len(prefix) :]
                        if re.match(
                            rf"^(?:{re.escape(cmd)}(?:@{re.escape(username)})?)(?:\s|$)",
                            without_prefix,
                            flags=re.IGNORECASE if not flt.case_sensitive else 0,
                        ):
                            return cmd
            else:
                # Match without prefix
                if re.match(
                    rf"^(?:{re.escape(cmd)}(?:@{re.escape(username)})?)(?:\s|$)",
                    text,
                    flags=re.IGNORECASE if not flt.case_sensitive else 0,
                ):
                    return cmd
            return None

        all_commands = []

        # English and localized commands can also be typed without a prefix.
        if lang_code == "en":
            all_commands.extend((cmd, True) for cmd in en_commands)
            all_commands.extend((cmd, False) for cmd in en_commands)
        else:
            # For non-English languages, add commands both with and without prefix
            all_commands.extend(
                (cmd, True) for cmd in en_commands
            )  # English commands with prefix
            all_commands.extend((cmd, False) for cmd in en_commands)
            all_commands.extend(
                (cmd, True) for cmd in localized_commands
            )  # Non-English commands with prefix
            all_commands.extend(
                (cmd, False) for cmd in localized_commands
            )  # Non-English commands without prefix

        def finish(matched_cmd, with_prefix, via_fallback=False):
            without_command = text
            stripped_by_prefix = False
            if with_prefix and flt.prefixes:
                for prefix in flt.prefixes:
                    if without_command.startswith(prefix):
                        without_command = without_command[len(prefix) :]
                        stripped_by_prefix = True
                        break
            if via_fallback and not stripped_by_prefix:
                # Token-fallback matches must still shed leading punctuation
                # so the args parse sees only the words after the command.
                without_command = without_command.lstrip("/.!?,;-+*")
            try:
                without_command = re.sub(
                    rf"^{re.escape(matched_cmd)}(?:@{re.escape(username)})?\s?",
                    "",
                    without_command,
                    count=1,
                    flags=re.IGNORECASE if not flt.case_sensitive else 0,
                )
            except Exception:  # noqa: BLE001 - never let arg-stripping kill a match
                pass
            try:
                message.command = [matched_cmd] + [
                    re.sub(r"\\([\"'])", r"\1", m.group(1) or m.group(2) or m.group(3) or "")
                    for m in re.finditer(
                        r'([^\s"\']+)|"([^"]*)"|\'([^\']*)\'', without_command
                    )
                ]
            except Exception:  # noqa: BLE001 - fall back to plain whitespace split
                message.command = [matched_cmd] + without_command.split()
            LOGGER.info(
                "command(): matched %r from user %s in chat %s",
                matched_cmd,
                getattr(message.from_user, "id", None),
                message.chat.id,
            )
            return True

        for cmd, with_prefix in all_commands:
            matched_cmd = match_command(cmd, text, with_prefix)
            if matched_cmd:
                return finish(matched_cmd, with_prefix)

        # Last resort: raw token comparison, no regex anywhere. A deployed
        # build once answered nothing to any command while the identical code
        # passed everywhere offline; this path deliberately avoids every
        # mechanism that could misbehave there (prefix sets, regex flags).
        parts = (text or "").split()
        if parts:
            head = parts[0]
            if head.lower() == "nyxa" and len(parts) > 1:
                head = parts[1]
            head = head.lstrip("/.!?,;-+*")
            token, separator, mention = head.partition("@")
            token = token.strip().lower() if not separator or mention.lower() == username.lower() else ""
        else:
            token = ""

        if token:
            for cmd, with_prefix in all_commands:
                if cmd and str(cmd).lower() == token:
                    LOGGER.warning(
                        "command(): matched %r via token fallback (text=%r, chat=%s)",
                        cmd,
                        text[:80],
                        message.chat.id,
                    )
                    return finish(cmd, with_prefix, via_fallback=True)

        LOGGER.debug(
            "command(): no match for text=%r (lang=%s, chat=%s)",
            text,
            lang_code,
            message.chat.id,
        )
        return False

    if prefixes == "" or prefixes is None:
        prefixes = set()
    else:
        prefixes = set(prefixes) if isinstance(prefixes, list) else {prefixes}
        prefixes |= set(EXTRA_COMMAND_PREFIXES)

    return filters.create(
        func,
        "MultilingualCommandFilter",
        commands=commands,
        prefixes=prefixes,
        case_sensitive=case_sensitive,
    )
