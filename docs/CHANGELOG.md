# Changelog

All notable changes on this branch, newest first. Dates are UTC; this project
was unified and released in late November – early December 2026.

## Unreleased

### Collection economy and progression

- **Coin flip and Lucky Hour** — `/flip <amount>` bets wallet coins on heads
  (minimum 10, win returns 1.8× rounded down). `/spin` and `/jackpot` display
  today's Lucky Hour in UTC, when their payouts double.
- **Bank and quests** — `/bank` pays 5% simple daily interest on coins held at
  UTC midnight; collect it once per UTC day. `/quests` pays 500 coins after a
  spin, a character claim, and a duplicate sale on the same UTC day.
- **Progression** — `/milestones` pays one-time rewards at 10, 50, 100 and 500
  unique characters. After 25 consecutive claims without a high rarity,
  `/hclaim` draws from the enabled high-rarity pool when available. `/fuse <id>`
  previews an exchange of three copies for a catalog character one rarity
  higher; `/fuse <id> confirm` completes the exchange.
- **Social** — `/reftop` shows the top 10 referrers. `/history` shows your
  last 10 recorded trades in private chat, starting with trades completed
  after this update; gift history is not stored.
- **Premium** — First-time collectors get a non-renewing, 24-hour Silver
  trial on their first private `/waifu` welcome. Active premium memberships
  are left alone. Premium tiers now also boost `/daily` coin payouts.

### UI, diagnostics and reliability

- **/spin redesign** — the daily spin card now ships with a generated prize
  wheel banner (`waifu/assets/nyxa_spin.jpg`, `WAIFU_SPIN_IMAGE` override)
  and a reward-wheel row showing every segment with the one that hit marked
  👉. Cooldown and race cards ride the same photo → panel fallback lane.
- **/jackpot redesign** — the dice card now ships with a generated casino
  banner (`waifu/assets/nyxa_jackpot.jpg`, `WAIFU_JACKPOT_IMAGE` override),
  a 10-block score meter toward the 16+ jackpot threshold, an "N away from
  the jackpot" nudge on near misses, and plays-left dots (●○). Photo lane
  falls back to the text panel; Roll-again edits the caption in place.
- **/pinfo redesign** — the premium card is now a photo banner (shop art) with
  a text-panel fallback, a 10-block progress bar for the remaining term, an
  all-tiers comparison table (your tier marked 👉), a distinct "Expired"
  state for lapsed members, and a Buy/Extend button that opens the real tier
  picker in place. The button only appears on your own card.
- **Character update → button wizard (again, safely)** — `/gupdate <id>` opens
  a button-driven flow: pick Name/Anime/Image/Video, or Rarity straight from a
  rarity grid. The bot asks for the value with a native ForceReply prompt and
  only accepts replies to that prompt, so random chatter is never swallowed as
  a "value"; invalid input gets a bounded, non-throwing hint; a catalog
  hiccup re-arms the wizard instead of stranding it; preview delivery has a
  photo → rich → plain-text fallback chain and never leaves a dangling
  Confirm button; nothing is persisted until Confirm. One wizard per admin
  per chat, 10-minute TTL, Cancel always available on the card. The one-shot
  `/gupdate <id> <field> <value>` is unchanged.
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
  py_yt/InnerTube kept as fallbacks and loud logging at each stage. The next
  related track is now prefetched while a single song is playing, so playback
  can hand off immediately; stale results are discarded if the queue or toggle
  changes, and queue-end discovery remains as a fallback.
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
