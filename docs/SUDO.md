# Sudo & staff powers in Nyxa

Nyxa has **two separate sudo systems** (one in the waifu collector package,
one in the music package). They do not share state. This page explains both.

---

## 1. Waifu (character collection) — MongoDB-backed powers

### Who is allowed?

| Check | What it grants |
| --- | --- |
| `OWNER_ID` env var | Full bypass: every `require_power()` gate and every owner check. |
| `EXTRA_ADMIN_ID` env var (optional) | Same bypass for a second account. `0`/unset disables it. |
| `SUDO` env var (static, comma-separated IDs) | **Not** a power bypass. Only gates `/list`, `/groups`, `/findani` and the owner+sudo broadcast `/waifubcast` / `/waifubroadcast`. |
| `sudo_users` Mongo collection | The real sudo system. `require_power('<power>')` checks each user's `powers` map after the owner bypass. |

### Owner control center

- Run **`/owner`** (or `/panel`) in the owner's private chat for the live
  dashboard, quick premium/economy flows, diagnostics, audit view, and danger
  actions. `OWNER_ID` must be configured; every callback is rechecked against
  both the owner ID and the private source chat. Dashboard stats are cached for
  15 seconds; **Refresh stats** forces a fresh read, while slow DB probes time
  out quickly and leave the affected metric unavailable rather than blocking
  the panel.
- Multi-step flows expire after 10 minutes without activity. Mutations and
  danger actions require a one-use confirmation that expires after 90 seconds.
- The audit view is an in-memory, last-12-actions log and resets on restart.
  The panel uses the Telegram owner ID as its gate; no separate panel password
  is configured.

### Managing sudo users

All four commands require the `VIP` power (or `OWNER_ID`):

- **`/saddsudo`** — *reply* to a user's message. Grants **full staff access**
  (every power including `VIP`) **and** mirrors the grant into the music
  `sudoers` doc, so the account is staff on both sides immediately. If the
  user is already a collector sudo the record is kept and the music mirror is
  re-synced instead.
- **`/sremovesudo`** — *reply* to a message or pass a user ID
  (`/sremovesudo 123456789`). Deletes their collector sudo record **and**
  revokes the music `sudoers` entry and its in-memory `SUDOERS` flag.
- **`/seditsudo`** — *reply* to a user's message. Opens a keyboard with one
  Enabled/Disabled toggle per power (add_character, delete_character,
  update_character, approve_request, approve_inventory_request, VIP).
  Toggling powers does **not** mirror into the music system — see the mirror
  invariant below.
- **`/waifusudolist`** — owner-only; lists every sudo user with their enabled
  powers. (The music package owns the name `/sudolist` — it lists music
  sudoers, so Nyxa keeps this one prefixed to avoid a command collision in
  the merged bot.)

### What each power unlocks

| Power | Grants |
| --- | --- |
| `add_character` | `/add`, `/gupload`, `/find`, and the Approve/Cancel buttons on `/addchar` user submissions |
| `approve_request` | The Approve/Cancel buttons on `/addchar` user submissions (works as an **alternative** to `add_character`, so you can hand out approval rights without full upload rights) |
| `delete_character` | `/deletechar`, `/gdelete` (preview card with Confirm/Cancel; on confirmation removes a character and purges it from collections) |
| `update_character` | `/update`, `/gupdate <id> <field> <value>` (rich preview with Confirm/Cancel; fields: name, anime, rarity, image, video), `/maxupdate <id1,id2,…> <field> <value>` (bulk, immediate) |
| `approve_inventory_request` | Declared in the schema; **no handler enforces it yet** (reserved — there is no inventory-request flow in the codebase) |
| `VIP` | `/saddsudo`, `/sremovesudo`, `/seditsudo`, `/spawn`, `/backup`, `/backupstatus`, `/listbackups`, `/blocklist`, `/removeblocklist`, `/addblocklistgc`, `/removeblocklistgc`, `/blocklistgc`, `/cgen`, `/kill`, `/add <user-id> <amount>` (economy, see the `/add` split note below), `/transfer`, `/backtransfer`, `/rdelete` |

Powers are **independent** — VIP does *not* imply `add_character`, and
`add_character` does not imply VIP. Toggle each one with `/seditsudo`.
`require_power` also accepts a list of powers and grants access when the
user holds **any** of them — that is how the submission-review buttons accept
either `add_character` or `approve_request`.

### The two systems are mirrored (full mirror, both ways)

Grant or revoke staff access through **either** side and the other side is
updated automatically:

| You run | Collector sudo record | Music sudoers entry |
| --- | --- | --- |
| `/saddsudo` | created with **all powers** (incl. VIP) | added (idempotent, incl. live `SUDOERS` set) |
| `/sremovesudo` | deleted | removed |
| `/addsudo` (music) | created with **all powers** | added by the music command |
| `/delsudo` (music) | deleted | removed by the music command |

Invariants and notes:

- `/seditsudo` power toggles are **collector-only** by design — music sudo
  status maps to "is a collector sudo full staff", not to which individual
  powers it carries. Narrowing powers on the collector side does **not**
  revoke music access; use `/sremovesudo` or music `/delsudo` for that.
- The mirror calls into the other subsystem lazily and never blocks the
  local operation; in a standalone music-only or waifu-only deployment (or if
  the other package fails to import) the command still succeeds and reports
  the mirror as unavailable in its confirmation message.
- `OWNER_ID` and `EXTRA_ADMIN_ID` always pass checks on both sides.

### Can a sudo add characters? Yes — with `add_character`

1. **One-shot from a URL:**
   `/add <name> <anime> <rarity-id> <image-url>`
   (e.g. `/add Muzan-Kibutsuji Demon-Slayer 16 https://i.ibb.co/xyz/muzan.jpg`).
   The image must be a Catbox/ImgBB-style HTTPS URL.
2. **Interactive upload from a photo:**
   Reply to a photo (or image document) with
   `/gupload <name> <anime> <rarity-id>` — you get an ImgBB/Catbox picker;
   the image is re-hosted and the character is posted to the character
   channel. `/gupload`, `/u` and `/upload` are the same command.
3. **Check the next free ID:** `/find` (and `/findani <query>` for the static
   `SUDO` list, owner tooling).
4. **Approving community submissions:** Any user can `/addchar <name> <anime>`
   replying to an image; a staff member with `add_character` **or**
   `approve_request` taps **Approve** on the review card and the character is
   inserted with a fresh ID.

Prerequisites for uploads: `CHARA_CHANNEL_ID` (or `GLOG`) must be set and the
bot must be able to post there. ImgBB uploads need `IMGBB_API_KEYS`, Endtrz
uploads need `ENDTRZ_API_KEY`; Catbox needs no key.

---

## 2. Music (voice chat) — MongoDB `sudoers` collection

The music package manages sudoers via bot commands, separate from the waifu
power system:

- **`/addsudo`** (owner only) — *reply* to a message or pass a username/ID;
  adds the user to the `sudoers` Mongo document and to the in-memory `SUDOERS`
  set immediately.
- **`/delsudo`** (owner only) — same form; removes the user from the document
  and the set.

Requires `MONGO_DB_URI` to be set; without it the commands refuse (the Aoi
production database won't accept sudo edits). At boot, `OWNER_ID` is merged
into the same `sudoers` document, so music sudoers persist across restarts.

Music sudoers can run the music admin commands (e.g. `/gban`,
`/blacklistchat`, `/auth`, `/lock`/`/unlock`, `/autoend`,
`/set_video_limit` … — the handlers decorated with the `SUDOERS` filter).
There is also `/dev` (development tools), which is disabled in the merged
bot launcher.

**Since the mirror shipped, `/addsudo` also grants the collector full staff
powers, `/delsudo` revokes them, and vice versa via `/saddsudo` /
`/sremovesudo`** — one command, both systems.

> The mirror is all-or-nothing: granting on either side makes the account
> full staff everywhere. If you want someone who should only approve
> collector submissions and may **not** moderate voice chats, use `/saddsudo`
> then `/seditsudo` to disable everything except `approve_request`, and do
> **not** also `/addsudo` them — the music grant is what they cannot get
> piecemeal. Conversely, there is no "voice-chat moderation but no collector
> powers" role: `/addsudo` includes full collector staff access by design.

---

> **`/spawn` (manual character round)** requires `VIP` (or the owner / EXTRA_ADMIN_ID bypass) — it is no longer owner-only.

> **`/add` collision, resolved:** the currency form (`/add c|b <amount>`) belongs to the VIP economy admin; the character form (`/add <name> <anime> <rarity-id> <url>`) belongs to the `add_character` admin. The handlers are disjoint by message shape — see `tests/test_add_command_split.py`.

## Quick answer

> “Sudo can add characters?”

**Yes.** In the waifu collector: `/saddsudo` the user (now a full staff grant
mirrored into the music system too), then they can `/add`, `/gupload`, approve
`/addchar` submissions and `/spawn`. If you want them to *only* approve
submissions, use `/seditsudo` and disable everything except `approve_request`
(note: that does not touch the music sudo entry). Members of the music sudo
list (`/sudolist`) are automatically full collector staff when granted via
`/addsudo`, and vice versa.
