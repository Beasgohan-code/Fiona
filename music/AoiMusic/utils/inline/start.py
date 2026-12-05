"""
Start & Help inline keyboards — unified Nyxa home for Music, Collection,
Wallet, Help, Settings, and Privacy.
"""

from typing import Union

from config import GITHUB_REPO, SUPPORT_CHANNEL, SUPPORT_GROUP
from AoiMusic import app
from AoiMusic.utils.rich_msg import rich_button, rich_button_row, rich_url_button, rich_user_button


def _support_rows(_):
    rows = []
    if SUPPORT_CHANNEL and SUPPORT_GROUP:
        rows.append(
            rich_button_row(
                rich_url_button("Updates", SUPPORT_CHANNEL, style="success", emoji="MEGAPHONE"),
                rich_url_button("Support chat", SUPPORT_GROUP, style="success", emoji="CHAT_BUBBLE"),
            )
        )
    else:
        if SUPPORT_CHANNEL:
            rows.append(rich_button_row(rich_url_button("Updates", SUPPORT_CHANNEL, style="success", emoji="MEGAPHONE")))
        if SUPPORT_GROUP:
            rows.append(rich_button_row(rich_url_button("Support chat", SUPPORT_GROUP, style="success", emoji="CHAT_BUBBLE")))
    return "".join(rows)


def start_pannel(_):
    rows = rich_button_row(
        rich_url_button(_["S_B_5"], f"https://t.me/{app.username}?startgroup=true", style="primary", emoji="BOT"),
        rich_button(_["S_B_2"], callback_data="settings_helper", style="primary", emoji="SETTINGS"),
    )
    return rows + _support_rows(_)


def private_panel(_, BOT_USERNAME, OWNER: Union[bool, int] = None):
    """A single private-chat home for both halves of the merged bot."""
    rows = rich_button_row(
        rich_button("Music · play & queue", callback_data="nyxa:home:music", style="primary", emoji="PLAY"),
        rich_button("Collection · characters", callback_data="nyxa:home:collection", style="primary", emoji="USERS_GROUP"),
    )
    rows += rich_button_row(
        rich_button("Wallet · coins & rewards", callback_data="nyxa:home:wallet", style="success", emoji="WALLET"),
        rich_button("Help · all commands", callback_data="nyxa:home:help", style="primary", emoji="HELP_SUPPORT"),
    )
    rows += rich_button_row(
        rich_button("Settings · language & access", callback_data="nyxa:home:settings", style="primary", emoji="SETTINGS"),
        rich_button("Privacy · data controls", callback_data="nyxa:home:privacy", style="primary", emoji="LOCK"),
    )
    if BOT_USERNAME:
        rows += rich_button_row(
            rich_url_button("Add Nyxa to a group", f"https://t.me/{BOT_USERNAME}?startgroup=true", style="primary", emoji="BOT")
        )
    rows += _support_rows(_)
    dev_repo = []
    if OWNER:
        dev_repo.append(rich_user_button(_["S_B_7"], int(OWNER), style="primary", emoji="CROWN_OWNER"))
    if GITHUB_REPO:
        dev_repo.append(rich_url_button("Project source", GITHUB_REPO, style="primary", emoji="LINK"))
    if dev_repo:
        rows += rich_button_row(*dev_repo)
    return rows


def support_group_markup(_):
    if not SUPPORT_GROUP:
        return ""
    return rich_button_row(
        rich_url_button(_["S_B_3"], SUPPORT_GROUP, style="success", emoji="CHAT_BUBBLE"),
    )


def help_back_markup(_):
    return rich_button_row(
        rich_button(_["BACK_BUTTON"], callback_data="settings_back_helper", style="primary", emoji="BACK_ARROW"),
        rich_button(_["CLOSE_BUTTON"], callback_data="close", style="danger", emoji="CLOSE"),
    )


def private_help_panel(_):
    return rich_button_row(
        rich_url_button(_["S_B_1"], f"https://t.me/{app.username}?start=help", style="primary", emoji="GRID"),
    )
