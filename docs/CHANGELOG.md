# Changelog

All notable changes on this branch, newest first. Dates are UTC; this project
was unified and released in late November – early December 2026.

## Unreleased — diagnostics & reliability hardening (2026-12-02)

- **Character update → another level** — `/gupdate <id>` now opens an
  interactive button wizard (no more memorizing syntax): pick Name/Anime/Image/
  Video, or Rarity straight from a rarity grid; send the value; get the usual
  preview card with Confirm/Cancel. One active wizard per admin per chat,
  10-minute TTL, same Confirm pipeline as before (`_pending_updates` →
  `_apply_character_update`). One-shot `/gupdate <id> <field> <value>` is
  unchanged, and `/gupdate <id> <field>` jumps straight to a field prompt (or
  the rarity grid). The wizard card shows the current image/video URLs, and a
  catalog hiccup mid-preview keeps the wizard armed instead of stranding it.
  The update flow also edits the preview message via the caption
  lane first (`edit_channel_card`), so confirming an update on a photo preview
  no longer blanks the card.
- **fix(spawn): auto-spawn survives a Mongo outage** — the per-group message
  counter no longer dies on the first `ctime` lookup failure (the lookup and
  its insert are individually guarded; the counter falls back to the default
  80 and counts anyway, with a 60s backoff so a dead DB isn't hit per message),
  and `/checkspawn` renders with "unknown — database unreachable" instead of
  crashing, so drop state stays diagnosable during an outage.
- **Character upload UI** — /gupload, /addchar and /add now render consistent
  rich cards: usage cards with syntax/example/rarity index, a shared upload-host
  picker with the pending character preview, upload-progress card, "Character
  added" success card (ID, rarity, host, channel) and actionable failure cards.
- **fix(uploads): channel captions no longer blanked** — the rarity-approve and
  cancel edits on the CHARA channel post now edit the caption lane first
  (`edit_channel_card`), so the character image stays and the caption is replaced
  with the "NEW CHARACTER UPLOADED" panel (now including Approved By) instead of
  degrading to a bare image. Rich-embedded (<img>) posts re-attach the image in
  the rich lane before falling back to a text-only edit.
- **fix(dm): group-0 catch-all swallowed every private command** — the collection
  quick-action DM handler (`owner_flow_message`) returned silently for any DM,
  ending the group-0 chain before music handlers ran. It now raises
  `ContinuePropagation` for anything it does not own. DM commands work again.
- **`/selftest`** — public, human-readable boot self-test page (badge + fields +
  raw JSON at `?format=json`), including a live regression probe for the
  DM catch-all bug, maintenance mode, plugin counts and uptime. Boot log noise
  from the self-test probes is suppressed.
- **Observability** — `command_guard` dropped the debug per-DM receipt log;
  token-fallback matcher added (regex-free) as a last resort in the command
  filter; boot-time self-test now reports languages, prefixes, handler counts,
  /start plugin registration, owner language and regex probes.
- **fix(autoplay): discovery via the media API** — YT Mix/search candidates come
  from `/v1/search` + `/v1/playlist/*` (the same API that powers `/play`), with
  py_yt/InnerTube kept as fallbacks and loud logging at each stage.
- Boot no longer dies on one bad plugin import; DM-command silence demoted to
  `DEBUG`; maintenance gate fails open; import-time event-loop guards.

## Unified release (2026-11-26 → 2026-12-02)

### Branding & community
- Renamed Fiona → **Nyxa**; multi-prefix commands (`/`, `!`, `.`, `nyxa play x`).
- Unified onboarding, help system and group management guide; command menus
  centralized in `unified_commands.py` (validated: ≤100 per scope, no dupes).

### Music platform
- Rich now-playing cards (Bot API 10.3 rich messages) with buttons,
  thumbnails, like/dislike, skip/vote-skip; queue/seek/loop/radio/player cards.
- Autoplay with related-song scoring (YT Mix, signed-title signatures,
  duration/flavour matching) — discovery now via the media API.
- YouTube reliability: API-first playback, yt-dlp fallback chains, cookie
  staging, InnerTube/py_yt fallbacks, media-API stream caching ("Store").
- Lyrics (rich panel), QC guards for assistant left-the-call, play prompts.

### Collection economy
- Premium tiers (silver/gold/diamond) via Telegram Stars; bio bonus (20k coins
  + 8 stars); Stars→coins exchange; referrals; daily/weekly streaks.
- Auctions (escrow), market, duplicates selling, wishlist alerts, sets
  (per-anime completion rewards), achievements, jackpot, spawns with
  percentage rarity weights, AMV/video character support.
- Localization into 20+ languages with key-parity tests; smart-hint guessing.

### Reliability & ops
- Boot resilience: one failing plugin never kills the process; sender-less
  update guard (group −200); catch-all error safety net behind every handler.
- Keep-alive HTTP server (`/health`, `/live`, `/ping`) with self-ping; Render
  health check wired; `/selftest` diagnostics added this week.
- Atomic file writes; bounded caches; hot-path projections; import-rehearsal
  CI job; Python 3.11/3.12 test matrix; ruff gate.

### Owner tooling
- Unified owner control center (economy, premium grants, audits, diagnostics),
  SUDO/VIP staff mirror across music and collection, eval/shell hardening,
  owner DM alerts for payment failures, quick-action DM flows.
