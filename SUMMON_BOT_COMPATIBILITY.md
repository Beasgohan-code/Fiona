# Summon-bot feature map for Nyxa

Source inspected with the user's permission: `Beasgohan-code/Summon-bot` at
`504fe3635df2024e3f7ee901db91ab1e676b054a`. Nyxa stays a single Pyrogram /
Mongo-backed combined bot; Summon-bot's standalone PTB handlers and SQL schema
are not copied wholesale.

## Available in Nyxa

| Summon-bot command/feature | Nyxa command or equivalent |
| --- | --- |
| `/start`, `/ping`, `/help`, `/menu`, `/commands` | `/start`, `/ping`, `/help`, `/menu`, `/commands` |
| `/balance`, `/bal`, `/daily`, `/givemoney`, `/rmmoney` | `/balance`, `/bal`, `/daily` and `/dailygift`; owner-only `/givemoney <user_id> <amount>` and `/rmmoney <user_id> <amount>` adjust collector coins |
| `/spin` | `/spin` — Nyxa-sized daily coin rewards; one atomic 24-hour claim per user |
| `/jackpot` | `/jackpot` — 3 jackpot dice; score 16+ (6-6-4 or better) wins 2,000 coins, otherwise 5× dice score; max 2 plays per UTC day (atomic, Mongo-tracked) |
| `/collection`, `/harem`, `/claimlist` | `/harem`, `/collection`, `/claimlist`; accepts an optional case-insensitive anime-title fragment, keeps it while paging, and renders the card in Summon-bot's layout — `🎒 <b>Name's Collection</b> (Total: N)` header, per-anime `<b>Anime</b>  owned/total` groups, `◈ <code>id</code> ⌠emoji⌡ name ×copies` rows, a `<b>Page: x/y</b>` footer, and `🌐` / `🎬` inline-switch plus `⬅️`/`🚫`/`➡️` nav buttons |
| Wishlist management | Nyxa's `/wishlist` / `/wish` views or adds to a character wishlist (up to 20 catalog IDs); `/unwish <id>` removes one |
| Duplicate selling | Nyxa's `/sell <character_id>` sells one spare copy while preserving your last copy; `/sellall` first previews duplicate-sale value and only sells duplicates with `/sellall confirm` |
| `/auction`, `/bid`, `/auctionlist`, `/mybids`, `/cancelauction` | Nyxa-native live character auctions backed by `db["character_auctions"]`; bids are escrowed atomically, previous high bidders are refunded after a CAS, and ended auctions settle idempotently (winner receives the escrowed copy, seller is paid once) |
| `/auctionhistory`, `/auctionstats` | Nyxa-only auction follow-ups showing closed auction activity, live bids, escrowed coins, and net auction profit |
| `/collectionvalue` | Nyxa shop-price estimate with unique/duplicate counts, a capped rarity-value breakdown, and the highest-priced card; the Harem panel also has an owner-only quick summary button |
| Nyxa collection pins | `/pincharacter`, `/unpincharacter`, `/pinnedcharacters` (legacy aliases `/hpin`, `/hunpin`, `/pinlist`); the pinned list provides owner-scoped one-tap unpin controls |
| `/check`, `/info` | `/check` |
| `/search`, `/find` | `/search`, `/sips` or the bot's inline search |
| `/summon`, `/guess` | `/summon`, `/guess` and related Nyxa catch aliases (`/hunt`, `/protecc`, `/collect`, `/grab`). Auto- and manual-spawn cards carry a premium Hint button that answers ephemerally with a masked-name clue (e.g. Goku → G__u); stale or already-caught spawns reject the hint |
| `/fav`, `/pay`, `/shop`, `/gift`, `/hmode` | Same Nyxa commands — `/gift` also posts a celebration card in the chat (character media + From→To mentions) and DMs the receiver an 'A gift arrived!' card with a 'Say thanks' button that relays a private thank-you to the giver; best effort, never persisted |
| `/top`, `/rank` | `/top`, `/rank` |
| `/market` | Nyxa-native coin store (`/market`) selling Summon-parity gear: Bomb, Lucky Ticket, Skip Ticket, Coin Magnet, Steal Shield, Bomb Shield and XP Boost — per-purchase uses, 24h expiry, per-item caps, premium members pay nothing on every tier; items live in the dedicated `user_inventory` collection, cooldowns in `cooldowns`, legacy embedded documents are migrated lazily on first use |
| `/inv`, `/inventory` | `/inv` and `/inventory` — bag contents with uses + hours left, premium status, and collection totals; back button returns to the market |
| `/bomb` | `/bomb <reply/ID/@username>` — hijack one random character copy from another collector's harem (24h cooldown; a target's Bomb Shield blocks and both items are consumed) |
| `/steal` | `/steal <reply/ID/@username>` — heist coins with balance-tiered ranges (20–70% under 1k, 10–30% under 100k, 5–20% under 1M, flat 1k–50k above; 1h cooldown; Steal Shield blocks and is consumed) |
| `/skip` | `/skipticket <1\|2\|3>` (renamed — the music side already owns `/skip`): 1 resets the `/daily` cooldown, 2 loads a Bomb Shield, 3 loads a Steal Shield; consumes a Skip Ticket |
| `/premium`, `/unpremium` | Owner-only `/premium <h/d/w> [silver|gold|diamond] [target]` (reply, ID or @username) grants/extends premium stored in the dedicated `premium` collection (`tier` field; terms stack, higher tier wins, legacy tierless members count as Gold); `/unpremium [target]` revokes it. Members can self-serve via `/buypremium` — a Telegram Stars (XTR) invoice (🥈 60 / 🥇 120 / 💎 240 ⭐ for 30 days) handled by the native pyrogram invoice/pre-checkout/successful-payment flow in `modules/buypremium.py`; payment grants automatically |
| `/pinfo`, `/buypremium` | `/pinfo` — premium membership card: tier, time remaining, expiry and per-tier perks (owners may pass a target); `/buypremium` opens the Telegram ⭐ tier picker |
| Item effects | `/daily` consumes a Coin Magnet for +2,000 coins; `/guess` & co. consume XP Boost (2× catch coins) and Lucky Ticket (double the caught copy, +50 coins); premium members' daily claims draw from high rarities only (Legendary/Mythic/Celestial/Luxury/Limited/Special) — unowned copies first, high-rarity dupes after, falling back to the normal pool only when no high-rarity character is drawable at all — and the high-rarity weight scales by tier: 🥈 Silver 2 claims/2× weight, 🥇 Gold 3/3×, 💎 Diamond 4/4× — plus +10%/+25%/+50% coins on `/spin` and `/weekly` payouts |
| `/stats`, `/server` | `/server` or `/st` for community totals; `/stats` remains the music statistics command |
| `/profile`, `/hstats`, `/me` | `/profile`, `/hstats`, `/me` |
| `/achievements`, `/ach`, `/badges` | `/achievements` and aliases; milestones are derived from Nyxa's Mongo user data |
| Rarity catalog | IDs 12 and 13 are `⚜️ Divine Edition` and `💠 Prismatic Edition`; ID 15 is `🔞 Ecchi` and ID 19 is `🎬 Cinematic Edition`. Cinematic, like AMV, is excluded from shop sales and supports video media. Existing New Year and Festival records are not automatically changed or deleted; `/rarity` and `/rarities` group unconfigured rarities as legacy. See `docs/OPERATIONS.md` for rollout precautions. |
| `/claim`, `/hclaim`, `/redeem`, `/setclaim` | Nyxa's `/claim`, `/hclaim`, `/redeem`; AMV Edition characters are video files (`vid_url`); claims, the shop, auctions, gifts, favourites and `/check` now auto-detect `.mp4`/`.webm`/`.mov`/`.mkv`/`.m4v`/`.gif` URLs and send them as video/animation instead of a broken photo, video and GIF submissions are accepted by `/addchar` and `/gupload` (videos go to Catbox — ImgBB is image-only), and shop purchases keep `vid_url`. `/hclaim` is gated to a single owner-configured group set with `/allowclaim` (in-group use registers it; `/allowclaim off` clears; falls back to legacy `SUPPORT_CHAT_ID` when unset). The claim card shows today's quota (1/day for free users, 2/3/4 for Silver/Gold/Diamond) and a lifetime claim counter; owner-only `/setclaim <rarity_id> <weight>` persists daily-claim weights as percentages (0.1–100; 0 disables a rarity; rarity 14 🎥 AMV Edition defaults to 0.5%, Winter Edition 0.1%; legacy Summon-scale stored weights above 100 are clamped to 100 with a warning — re-run /setclaim to tune), shown with configured odds in `/claimweights` (rarities unavailable for a particular draw are excluded; Nyxa keeps `/claimlist` for a user's collected characters) |
| `/transfer`, `/addchar`, `/give` | Nyxa's `/transfer`, `/addchar`; owner-only `/give <character_id>` replies to a user and grants the catalog character |
| `/removeall` | Owner-only `/removeall <user_id>` clears only the target's character copies after a one-use confirmation; economy and profile data are preserved |
| `/add`, `/update`, `/deletechar` | Nyxa's `/add`, `/update`, `/deletechar`, with existing aliases `/gupload`, `/gupdate`, and `/gdelete` retained |
| Admin character uploads | `/add` accepts direct Catbox, ImgBB, or Endtrz HTTPS image URLs; `/gupload` asks per upload whether to use ImgBB or Catbox, then posts image and metadata to `CHARA_CHANNEL_ID` (falls back to `GLOG`) |
| `/checkspawn`, `/changetime` | `/checkspawn` shows a Richgram blockquote dashboard with a chat-bound live refresh button, group threshold, progress, and catch-round state; `/changetime <count>` aliases Nyxa's admin-authorized `/ctime <count>` |
| `/spawn`, `/chance`, `/chancelist` | Manual group spawn for owner & VIP staff; persistent percentage rarity weights for automatic drops (0.1–100; 0 disables; AMV Edition 0.5%; legacy stored weights above 100 clamp to 100 with a warning), configurable with `/chance <rarity_id> <weight>`; `/chancelist` displays current weights and estimated odds |
| `/ban`, `/unban`, `/warn` | Existing Nyxa group moderation commands |
| `/broadcast` | Owner/Sudo-only `/waifubcast` and `/waifubroadcast` |
| `/owner`, `/panel` | Private, `OWNER_ID`-gated interactive owner **control center**, fully button-driven with coloured buttons (green = execute, blue = view/navigate, red = destructive, always two-tap). Live Mongo overview landing page (collectors/groups/catalog/active premium/maintenance/logger/last backup/uptime) with Refresh; docs pages for characters, economy, premium, spawn/claim, safety, music & voice (sudo) and system/backups; **economy control center** — inspect any user (coins/stars/characters/premium) and adjust coins/stars with signed amounts (removals can never drive a wallet negative); **premium control** — grant (duration → tier → target), revoke (confirm-gated), check, plus a live per-tier stats view; **read-only diagnostics** — runtime health (RSS/CPU/threads/Python/service/Mongo ping) and recent backup snapshots; an in-panel audit log of executed actions; a two-tap-confirmed Danger Zone (maintenance toggle, logger toggle, full backup now, process restart) |
| Loading flash on `/start` and `/summon` | Summon-bot's `loading_animation` (⏳ Loading… → ⚡ Connecting… → 🚀 Ready!, then auto-delete) ported as `unit/loading.py::loading_sequence`; plays on the collector home (`/waifu` private+group and waifu /start deep links), on plain music `/start` (private+group), and on `/summon` catch attempts once bail-outs answer. Cosmetic only — every step is best-effort and never raises |

Nyxa reserves `/claimlist` for a user's character collection, so Summon's claim-weight listing is available as `/claimweights`. `/addchar` also asks the submitter to choose ImgBB or Catbox before posting a pending approval request to `CHARA_CHANNEL_ID`. Nyxa's old `/reupload` command is removed as requested. Endtrz direct HTTPS image URLs are accepted by `/add` and `/update image`; Endtrz is not offered as an upload destination in `/gupload` or `/addchar` because this link alone does not establish its upload API.

The command menu and `/help` describe the supported commands. Nyxa's music
`/stats` already exists, so the collector profile intentionally uses
`/profile`, `/hstats`, and `/me` rather than registering a conflicting `/stats`.

## Not copied as separate commands

These features need Summon-bot's SQL tables, market state, callback workflows,
or semantics that Nyxa does not currently have. They are not safe to attach as
thin aliases to unrelated Nyxa commands:

- Summon-bot's player-to-player *item* marketplace is not copied; Nyxa has the
  coin-priced `/market` store above, direct duplicate sales via `/sell` and
  `/sellall confirm`, and live character auctions with escrowed bids.
- Streak-dependent reward bonuses/achievements are not copied. Nyxa now tracks
  a daily-reward streak and longest streak with `/streak`, while retaining its
  existing fixed daily payout and achievement model.
- Claim-code administration beyond Nyxa's existing `/cgen` and `/redeem` flows.
- `/font`/`/style`, `/nguess`, `/restart`, and
  database-specific `/savegroup` tooling.

## ShizuMusic YouTube downloader/playback adaptation

Reference reviewed: `Badmunda05/ShizuMusic` at commit
`83def61f73de7efd8c19cf451cf2937886c74652`. Nyxa adapts its documented
`GET /download` contract rather than copying ShizuMusic's whole Telegram bot:

- Configure `SHIZUMUSIC_API_URL` and `SHIZUMUSIC_API_KEY` privately. Legacy
  `API_URL`/`API_BASE`/`YT_API_URL` and `API_KEY`/`YT_API_KEY` aliases map to
  this provider, not Aoi Hosting's different API.
- Standard audio/video downloads and voice-chat playback try ShizuMusic first,
  cache validated media under `downloads/shizumusic/`, then fall back to the
  separate Aoi Hosting API (if configured) and Nyxa's existing yt-dlp client
  fallback ladder.
- Playback uses the downloaded local file for stable voice-chat reads. Nyxa
  retains direct yt-dlp URL resolution when no API file is available.
- ShizuMusic's endpoint only accepts `type=audio|video`, so Nyxa keeps
  format-specific downloads on its existing yt-dlp path rather than silently
  ignoring the user's selected format.
- Credentials are not committed or logged. The downloader rejects text/JSON
  error responses and incomplete files before caching them.

## Videl1 / Videl0 keep-alive adaptation

Videl1's liveness/readiness separation and stale-heartbeat watchdog were
adapted to Nyxa's standard-library health server. Videl0's low-rate public
self-ping pattern was also adapted safely: on Render, Nyxa uses the platform's
`RENDER_EXTERNAL_URL` to request `/live` every five minutes by default. The
`/health` and `/ready` endpoints report startup, heartbeat freshness, Telegram
client states, and ping health; `/live` and `/ping` stay liveness probes during
startup or stale event-loop periods. The watchdog logs heartbeat and client
state transitions without force-restarting the bot. Self-pinging is best-effort
and does not replace an always-on service plan or override provider sleep limits.
