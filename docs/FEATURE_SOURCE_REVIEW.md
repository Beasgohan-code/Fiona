# Master, Nobara, and Kafka feature review

This review compares the requested repositories with Fiona's existing code and
records the compatible adaptations made here. It is intentionally a feature
comparison, not a wholesale code transplant: the sources use different bot
frameworks and have independent configuration and database assumptions.

## Source snapshots

| Source | Reviewed snapshot | Shape |
| --- | --- | --- |
| [Master](https://github.com/Eldian-Network/Master) | `dc95c3fbd8caa08d7f5bf5b2460c9a72b2e8012c` | PTB 22 group bot; moderation, Guardian, admin controls, and Rich Panels |
| [Nobara](https://github.com/Eldian-Network/Nobara) | `e711418700d34ef7ea651b483f9f76ac5345853c` | Pyrogram group bot with moderation, games, community utilities, and media tools |
| [Kafka](https://github.com/Eldian-Network/Kafka) | `79d447fb9ca3d7894154dc6dcebd5bfa598d6965` | Pyrogram Yumeko bot plus a separate Yumeko_Music playback bot |

Fiona is a merged bot with a cbgram/Pyrogram music and group-management stack and
a separate PTB-backed collection stack. PTB handlers, decorators, callbacks,
configuration, and database helpers are therefore not copied directly into
Fiona's Pyrogram plugins.

## Feature inventory and Fiona overlap

| Source area | Notable source features | Fiona status / decision |
| --- | --- | --- |
| Master — moderation | 34 granular message locks; exceptions under an `all` lock; approvals; Guardian delayed edits/media deletion; anti-flood; NSFW scanning; admin promotion and role assignment | Fiona already had 17 lock controls, approvals, immediate anti-edit, configurable delayed media/message deletion, anti-flood, NSFW/abuse controls, and group admin tools. Added the missing granular lock categories and per-type `all`-lock exceptions. Extended the existing deletion features with restart recovery and delayed anti-edit rather than adding a duplicate Guardian surface. |
| Nobara — group/community | AFK, anti-channel, antiflood, approve, locks/night mode, welcome/join requests, filters, games/imposter, karma, news, translation, and social-media utilities | Most group controls already exist in Fiona. Fiona's feature-plugin bundle already includes AFK shortcuts, word games/seek, karma, chatbot, stickers, word filtering, and previously included media downloading, which is currently removed. No duplicate implementation was added. |
| Kafka — music | Separate Yumeko_Music package with play/queue, playlists, live streams, playback controls, language/settings, and assistant lifecycle tools | Fiona's AoiMusic already has playback, queues, playlists, autoplay, live streams, lyrics, language/settings, and assistant tools; its playback and deployment paths have also diverged substantially. Kafka's speed handler depends on `speedup_stream`, which Fiona's current AoiCall engine does not provide, so the handler is not copied without a compatible stream-engine implementation. |

## Adaptations shipped

### Granular locks

`/locktypes` now lists Master’s 34 granular categories (album, anonymous
channel, bot/bot link, buttons, email, emoji/custom emoji, forwarded-message
subtypes, game, invite links, phone, right-to-left text, spoiler, video note,
and rich messages when cbgram exposes the content) while preserving Fiona's
existing `media` umbrella lock as a 35th compatibility entry. `/lock all`
resets the chat's lock state, `/unlock all` clears it, and `/unlock <type>`
creates a type exception while the catch-all is active. Approved users and group
admins remain exempt. Anonymous posts made on behalf of the group itself are
not treated as member content.

Message classification is isolated in `music/AoiMusic/utils/manage_lock_types.py`
so optional Telegram fields and content-entity edge cases can be tested without
starting a client.

### Restart-safe delayed deletion

The existing `/mediadelete` and `/msgdelete` controls now schedule persisted
deadlines; pending deletions resume after startup and stale entries older than
48 hours are discarded. Media coverage includes audio, voice, and video notes.
Approved users are exempt, matching the existing lock and anti-edit policy.

`/editdelay <seconds|off>` configures the optional delay used when
`/antiedit on` is active: `0` (or `off`) keeps Fiona's previous immediate-delete
behavior. The configured edit delay is capped at six hours. Deletion deadlines
are stored in the isolated `mgmt_scheduled_deletions` collection. MongoDB keeps
the earliest deadline atomically, cleanup is conditional on the completing
task's deadline, and transient Telegram failures receive bounded retries. If
retries are exhausted, the durable row is retained for the next startup rather
than silently losing the deletion request.

## Deliberately not transplanted

- Framework-specific PTB handlers, UI panels, decorators, and role hierarchies.
- Duplicate AFK, approval, night-mode, welcome, antiflood, games, music, or
  community utilities already present in Fiona.
- External database migration/bootstrap scripts and source-specific secrets or
  chat IDs.
- Kafka's playback-speed command until the Fiona call engine can safely change
  an active stream's speed.

## Focused regression coverage

- `tests/test_manage_locks.py` checks the feature inventory, message-type
  classification, per-type exceptions, and legacy `video`/`media` behavior.
- `tests/test_manage_db_cache.py` covers lock exception persistence and the
  scheduled-deletion collection helpers.
- `tests/test_deferred_deletions.py` covers deadline deduplication, restart
  restoration, stale-record cleanup, and cancellation safety.
