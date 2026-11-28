"""Mirror sudo identity between the two Fiona staff systems.

Fiona ships two sudo subsystems that this module keeps aligned:

- waifu collector: Mongo ``sudo_users`` docs with a granular ``powers`` map,
  plus the static ``SUDO`` env list and the owner/EXTRA_ADMIN_ID bypasses.
- music: the ``sudoers`` Mongo doc (``{"sudo": "sudo"}``) merged into the
  in-memory ``SUDOERS`` filter set at boot, plus owner-only ``/addsudo`` and
  ``/delsudo`` commands in the music package.

Mirror invariant: anyone granted staff access through either side is a full
staff member on both sides (every waifu power enabled, including VIP), and
revoking on either side revokes on both. Deliberate: granular power toggles
in ``/seditsudo`` do NOT mirror — music sudo status maps to the existence of
the waifu record, not to which individual powers it carries.

Everything degrades softly: when the other subsystem is not importable
(standalone runs) everything returns ``False`` and the local operation still
succeeds. Failures are logged, never raised into the caller's handler.
"""
import logging

logger = logging.getLogger(__name__)

try:  # merged runtime and waifu-standalone both have aoiwaifu importable
    from aoiwaifu import db as _waifu_db
except Exception as exc:  # standalone music run — collector side unavailable
    _waifu_db = None
    logger.info("aoiwaifu package unavailable; waifu mirror disabled: %s", exc)

ALL_POWERS = (
    "add_character",
    "delete_character",
    "update_character",
    "approve_request",
    "approve_inventory_request",
    "VIP",
)
_WAIFU_COLLECTION = "sudo_users"


async def mirror_to_music(user_id: int) -> bool:
    """Grant ``user_id`` a music sudo entry (idempotent)."""
    try:
        from AoiMusic.core.mongo import mongodb  # resolved in the merged runtime
        from AoiMusic.misc import SUDOERS
    except Exception as exc:
        logger.info("music mirror unavailable (standalone waifu run?): %s", exc)
        return False
    sudoersdb = mongodb.sudoers
    doc = await sudoersdb.find_one({"sudo": "sudo"})
    ids = list(doc.get("sudoers", [])) if doc else []
    if user_id not in ids:
        ids.append(user_id)
        await sudoersdb.update_one(
            {"sudo": "sudo"}, {"$set": {"sudoers": ids}}, upsert=True
        )
    try:
        SUDOERS.add(user_id)
    except Exception as exc:  # the runtime filter set is best-effort
        logger.warning("music SUDOERS filter set was not updated for %s: %s", user_id, exc)
    return True


async def unmirror_from_music(user_id: int) -> bool:
    """Revoke ``user_id`` from the music sudoers (idempotent)."""
    try:
        from AoiMusic.core.mongo import mongodb
        from AoiMusic.misc import SUDOERS
    except Exception as exc:
        logger.info("music mirror unavailable (standalone waifu run?): %s", exc)
        return False
    sudoersdb = mongodb.sudoers
    doc = await sudoersdb.find_one({"sudo": "sudo"})
    if doc:
        ids = [uid for uid in doc.get("sudoers", []) if uid != user_id]
        if ids != list(doc.get("sudoers", [])):
            await sudoersdb.update_one(
                {"sudo": "sudo"}, {"$set": {"sudoers": ids}}, upsert=True
            )
    try:
        SUDOERS.remove(user_id)
    except Exception as exc:
        logger.warning("music SUDOERS filter set was not updated for %s: %s", user_id, exc)
    return True


async def mirror_to_waifu(user_id: int) -> bool:
    """Grant ``user_id`` full collector staff access (all powers)."""
    if _waifu_db is None:
        return False
    try:
        await _waifu_db[_WAIFU_COLLECTION].update_one(
            {"_id": user_id},
            {"$set": {"powers": {power: True for power in ALL_POWERS}}},
            upsert=True,
        )
        return True
    except Exception as exc:
        logger.warning("waifu mirror failed for %s: %s", user_id, exc)
        return False


async def unmirror_from_waifu(user_id: int) -> bool:
    """Revoke ``user_id`` from the waifu sudo collection entirely."""
    if _waifu_db is None:
        return False
    try:
        await _waifu_db[_WAIFU_COLLECTION].delete_one({"_id": user_id})
        return True
    except Exception as exc:
        logger.warning("waifu unmirror failed for %s: %s", user_id, exc)
        return False
