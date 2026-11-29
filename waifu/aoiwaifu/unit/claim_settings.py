"""Pure helpers for the owner-configured /hclaim claim group.

The owner registers a single group with /allowclaim (owner-only). While a
claim group is configured, /hclaim works only there. The setting is stored
in ``db["bot_dynamic_settings"]`` as ``{"key": "claim_group", ...}``; a legacy
``SUPPORT_CHAT_ID`` environment variable is honoured as a fallback when no
database setting exists. Pure module — no I/O — so it can be unit-tested
without Mongo.
"""

CLAIMS_SETTINGS_KEY = "claim_group"


def parse_claim_group_id(value) -> int | None:
    """Parse a chat id from an env string or stored value; None when invalid."""
    raw = str(value if value is not None else "").strip()
    if not raw:
        return None
    if not raw.lstrip("-").isdigit():
        return None
    try:
        chat_id = int(raw)
    except ValueError:
        return None
    return chat_id or None


def resolve_claim_gate(db_doc, env_value: str | None) -> tuple[int | None, str | None]:
    """Work out the active claim gate.

    Returns ``(chat_id, title)``: the configured group's id and (when known)
    its display title. The database setting wins over the legacy env var;
    ``(None, None)`` means claims are not restricted to any group.
    """
    if isinstance(db_doc, dict):
        chat_id = parse_claim_group_id(db_doc.get("chat_id"))
        if chat_id is not None:
            raw_title = db_doc.get("title")
            title = raw_title.strip() if isinstance(raw_title, str) else None
            return chat_id, (title or None)
    return parse_claim_group_id(env_value), None


def is_claim_allowed(chat_id, configured_chat_id) -> bool:
    """True when no gate is configured or the chat matches it."""
    configured = parse_claim_group_id(configured_chat_id)
    if configured is None:
        return True
    try:
        return int(chat_id) == configured
    except (TypeError, ValueError):
        return False


def build_claim_setting(chat_id, title: str | None, set_by, now) -> dict:
    """Document upserted into the settings collection by /allowclaim."""
    return {
        "key": CLAIMS_SETTINGS_KEY,
        "chat_id": int(chat_id),
        "title": (str(title).strip() or None) if title else None,
        "set_by": int(set_by),
        "set_at": now,
    }
