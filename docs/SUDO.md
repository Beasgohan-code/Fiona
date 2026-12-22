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
| `OWNER_ID` for developer commands | `/eval` and `/sh` are enabled for the owner only and require `/` prefixes. They run with full bot-process privileges. Extra admins, staff, `EVAL_USERS` and legacy execution flags cannot grant access. |
| `sudo_users` Mongo collection | The real sudo system. `require_power('<power>')` checks each user's `powers` map after the owner bypass. |

### Managing sudo users

`/saddsudo`, `/sremovesudo`, and `/seditsudo` require the `VIP` power (or `OWNER_ID` / `EXTRA_ADMIN_ID`). `/waifusudolist` and the owner panel are restricted to `OWNER_ID`:

- **`/saddsudo <user_id>`** — reply to a user's message or pass a numeric ID.
  Opens a **Confirm / Cancel** card before granting full collector staff
  access (every power including `VIP`) and mirroring Music sudo. If the
  collector record already exists, its current power flags are preserved and
  the Music mirror is checked instead of silently widening its powers.
- **`/sremovesudo <user_id>`** — reply or pass a numeric ID. Also opens a
  confirmation before deleting the collector record and revoking the Music
  `sudoers` entry and its in-memory `SUDOERS` flag.
- **`/seditsudo <user_id>`** — reply or pass a numeric ID. Opens a token-bound
  editor with one Enabled/Disabled toggle per power (add_character,
  delete_character, update_character, approve_request,
  approve_inventory_request, VIP). Only the admin who opened it, in that
  chat, can use the buttons; sessions expire after ten minutes. Individual
  power toggles do **not** change Music sudo membership.
- **`/waifusudolist [page]`** — owner-only paginated roster, with inline Edit
  shortcuts to the same collector-only power editor. The owner panel also has
  a live staff count and roster view. (The music package owns `/sudolist` —
  it lists Music sudoers, so Nyxa keeps this command prefixed to avoid a
  command collision in the merged bot.)

Grant, revoke, and power-toggle actions are recorded in the owner panel's
shared **Audit log**. `OWNER_ID` and `EXTRA_ADMIN_ID` are protected targets.
Confirmation/editor/roster callbacks are bound to the initiating admin and
originating chat; write actions still re-check `VIP` at the point of the callback.

### What each power unlocks

| Power | Grants |
| --- | --- |
| `add_character` | `/add`, `/gupload`, `/find`, and the Approve/Cancel buttons on `/addchar` user submissions |
| `approve_request` | The Approve/Cancel buttons on `/addchar` user submissions (works as an **alternative** to `add_character`, so you can hand out approval rights without full upload rights) |
| `delete_character` | `/deletechar`, `/gdelete` (preview card with Confirm/Cancel; on confirmation removes a character and purges it from collections) |
| `update_character` | `/update`, `/gupdate <id>` (field wizard with rarity picker, reply-only values, preview, Confirm/Cancel, and Change value), `/gupdate <id> <field> <value>` (one-shot preview and confirmation; fields: name, anime, rarity, image, video), `/maxupdate <id1,id2,…> <field> <value>` (bulk preview with actor/chat-bound Confirm/Cancel; nothing changes before confirmation) |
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
2. **Guided upload from media:** Reply to a photo, GIF, video, or image/video
   document with `/gupload`. The wizard collects a name and anime title with
   ForceReply prompts, offers a rarity grid, shows a metadata review with
   Edit buttons, then asks for a host. Picking a host starts the upload;
   ImgBB is images-only, while Catbox and Endtrz accept videos/GIFs too.
   For quick entry, `/gupload <name> <anime> <rarity-id>` skips metadata
   prompts and opens host selection; it still requires replying to the source
   media. `/gupload`, `/u`, and `/upload` are
   aliases. Wizard replies and buttons are bound to the initiating admin and
   chat, and sessions expire after ten minutes.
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


### Music subsystem

Only `OWNER_ID` can open `/musiccontrol` for the button-based confirmation
wizard or use `/musiccontrol on`, `/musiccontrol off`, or `/musiccontrol status`.
Panels expire after 15 minutes; open the command again for fresh buttons. Turning music off ends active playback and disconnects
the assistant; the main bot and non-music commands continue running. The
setting is persisted in MongoDB. An assistant session is required to turn it
on again.

### `/sh` and `/eval`

These developer commands are available automatically to `OWNER_ID` only. No
additional users can be added via `EXTRA_ADMIN_ID`, `EVAL_USERS`, staff powers,
or legacy execution flags. For safety they require the explicit `/` prefix,
even when prefix-free commands are enabled. Use them in a private chat.

- `/sh pwd` runs the program `pwd` on the bot host. Arguments support normal
  quoting, but the command is executed directly without a shell: `|`, `&&`,
  redirects and shell expansions are not interpreted. Up to ten nonempty lines
  can be submitted; each program has a 120-second timeout and capped output.
- `/eval print(2 + 2)` executes Python in the running bot process. It is not a
  sandbox and can access secrets, the database and bot resources.

Both commands are dangerous: output can disclose credentials, and commands can
modify data or stop the bot. Use them in a private chat, not a group, and protect
the owner account.
