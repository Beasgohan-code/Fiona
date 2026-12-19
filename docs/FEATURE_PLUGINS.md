# Nyxa feature plugins

Nyxa's group games and social add-ons run as built-in plugins. The lifecycle design follows Videl1's manifest and initialize/enable/disable/reload pattern, adapted to this repository's cbgram client, MongoDB stores, and existing Richgram helpers. Feature research also covered Eldian-Network's Master, Nobara, and Kafka repositories: Nyxa reuses the existing AFK plugin, and builds on the group's social/game ideas. Plugin source ships with Fiona; the manager does **not** download or execute repository URLs or other remote code.

## Owner controls

Only the configured `OWNER_ID` can manage plugins:

- `/plugins` — opens a Videl1-inspired owner dashboard: a 12-per-page rich table of plugin, version, state, and commands, with load diagnostics, inline plugin toggles, Info buttons, pagination, Refresh, and Close controls.
- `/plugins info <name>` — inspect manifest details, lifecycle, commands, tags, settings, and diagnostics in a detail table with Enable/Disable, Reload, All plugins, and Close controls.
- `/plugins start <name>` — load handlers and persist the enabled state
- `/plugins stop <name>` — remove handlers, run the shutdown hook, and persist the stopped state
- `/plugins reload <name>` — stop and re-import an enabled plugin

`/plugin` is an alias. Dashboard callbacks re-check the owner and reject malformed or stale controls; the text commands remain available as a fallback. Plugin state is stored in MongoDB's `feature_plugins` collection. Manifest defaults are used when no saved state is available. A failed database write does not silently claim a change was persisted; start/stop operations roll back where possible. If a plugin fails during initial startup, the rest of Nyxa continues and the owner can inspect the error in `/plugins`.

The `fiona_shared/runtime.py` bot runtime calls the manager before starting the shared Telegram client and unloads plugins during graceful shutdown. `/selftest` reports the number of successfully loaded built-in feature plugins as `feature_plugins_loaded`. After the service is Live, an enabled plugin should show **🟢 Running**; **🟡 Enabled · not loaded** indicates initialization has not completed or the manager could not start it, while a load error includes a diagnostic in `/plugins`.

The manager discovers `plugin.yaml` files under `waifu/aoiwaifu/plugins/<name>/`. Each manifest is validated before any plugin module is imported. Only the bundled `plugin.py` entrypoint is accepted. Handlers are declared using cbgram's unbound `Client` decorators, then registered or removed by the manager. Plugins can expose async `startup(client)` and `shutdown(client)` hooks; shutdown hooks must release transient resources without deleting persisted game data.

## Reference repositories and adaptation decisions

The comparison covered all four supplied projects; their bot frameworks and trust boundaries differ, so Fiona ports behavior and operating patterns rather than handler code.

| Reference | Relevant patterns reviewed | Fiona decision |
| --- | --- | --- |
| [Eldian-Network/Master](https://github.com/Eldian-Network/Master) | WordFilter, WordSeek, sticker inspection/export, Instagram downloader, Guardian delayed edit/media deletion, role assignment, and group announcements | WordSeek has been adapted as a group puzzle. WordFilter and the general media downloader were removed for now; sticker inspection and export are available. Guardian's scope overlaps Fiona's existing anti-edit/media-delete controls; role hierarchy and announcement workflows remain separate policy/audit decisions. The large language-specific profanity corpus and pack-writing/memify/ffmpeg features were not copied because they need language policy or heavier media/resource boundaries. |
| [Eldian-Network/Nobara](https://github.com/Eldian-Network/Nobara) | AFK/return notices, anti-channel moderation, games, karma voting, Unicode font utilities, and a shared-folder yt-dlp downloader | Reused Fiona's existing AoiMusic AFK storage/watcher (including the `/brb` slash-command return-path fix), and adapted the useful group moderation/game/karma/font patterns to Fiona's MongoDB, Richgram, wallet, and plugin conventions. The general media downloader has been removed for now. |
| [Eldian-Network/Kafka](https://github.com/Eldian-Network/Kafka) | A similar Pyrogram bot with AFK, anti-channel, games, karma, stickers, translation, TTS, and a shared-folder downloader | Used it as a second implementation to cross-check recurring feature and persistence patterns instead of duplicating Nobara's near-identical handlers. The general media downloader has been removed for now. Translation/TTS remain deferred because they require a provider/dependency choice and add external-service data handling. |
| [Beasgohan-code/Videl1](https://github.com/Beasgohan-code/Videl1) | YAML plugin manifests, lifecycle hooks, isolated load errors, staged plugin review, and an installable plugin ecosystem | Adapted manifest validation, bounded lifecycle hooks, handler registration/rollback, and owner controls for reviewed **in-tree** code. Fiona deliberately does not import Videl1's remote installer: local manifests are metadata, not a sandbox, and remote Python execution is outside this task's trust boundary. |

Nobara's fun commands use reaction media and recipient-only acceptance for hugs. Fiona also supports media reactions, but retains accept/pass/withdraw controls with expiring, chat- and message-bound invitations. Nobara's couple picker enumerates members and includes hard-coded special users; Fiona uses recently active members and no special-cased accounts. Nobara's `/animequote` is an anime quotation feature, not Fiona's `/q` message-to-sticker command; Fiona's `/q` renders locally, supports one nested reply with `/qr` or `/q reply`, and accepts named, hex or random background colors. Unlike Nobara, it does not send quoted messages to a third-party quote API; multi-message `/q N` is not supported.

Repeated concepts (games, karma, AFK, and anti-channel moderation) were compared across projects and implemented once in the most relevant Fiona subsystem. Unique ideas were accepted only where they fit Fiona's existing permission, database, and runtime model. The comparison does not imply that every upstream feature was ported.

### Remaining reference-feature inventory

This is a feature adaptation, not a wholesale replacement of the three upstream bots. The repository already has music/group moderation, welcome/join-request controls, group backup/import, and controlled member-tagging, so overlapping modules were reviewed instead of duplicated. Not added by this feature bundle: provider-dependent services such as anime schedules, news/sports feeds, Pokedex lookups, translation, and TTS; heavy media transformations such as upscale/reverse/memify; and upstream global-action/backup automation or arbitrary role-assignment workflows beyond Fiona's existing controls. These need separate provider/licensing choices, dependency and data-retention review, or explicit owner/audit policy. The upstream repositories also contain many bot-specific aliases, menus, and deployment helpers that do not map to Fiona's combined runtime. Review and port these in small, isolated requests rather than claiming feature parity.

## Bundled plugins

| Plugin | Features |
| --- | --- |
| `wordseek` | Shared 4/5/6-letter word puzzles, hints, scoreboards, and owner-reviewed word suggestions |
| `stickers` | Text quote stickers, sticker details, static PNG/original file export, bounded MP4 conversion and static memify |
| `fun` | Consent-first `/hug`, `/kiss`, and `/cuddle` invitation cards with recipient-only accept/pass buttons; `/pat`, `/highfive`, `/slap`, `/bonk`, and `/couple` match cards (reply to a member for a personal pairing) |
| `chatbot` | Automatic private text replies and optional group mention/reply assistance; per-group opt-in checks use a short fail-closed cache, and `/ask` can use one explicitly replied-to text message |

`/afk [reason]` and `brb [reason]` are available through the existing AoiMusic feature loader. AFK status is global per user, replies to mentions/replies, and clears when the user next speaks in a group.

Arcade, WordFilter, WordGame and Karma are removed for now.
Their plugin handlers and menus are unavailable; existing MongoDB rules,
scores, karma records and wallet balances are not deleted or migrated.

### WordSeek

In a group, `/new` or `/new5` starts a 5-letter puzzle; `/new4` and `/new6`
select the other lengths. Send dictionary words as normal messages. 🟩 means
correct letter and position; 🟨 means the letter is elsewhere; 🟥 means absent.
Each puzzle has at most 30 valid guesses. The board shows earned positions and
the next-solve score. Tap **Hint · −5** or use `/hint` to reveal a letter at a
cost of 5 points; old hint buttons cannot charge a second hint. `/wordend`
ends the game. `/end` remains the existing music command, so WordSeek never
registers it. `/wordseek` starts the default game in groups
and shows the rules privately. `/leaderboard [today|week|month|year|all]`
shows group scores, and `/myscore` shows your total. Daily boundaries use UTC.

Use `/suggestword <word>` to submit a 4–6 letter ASCII word. Suggestions are
saved for the owner to approve or reject, not trusted automatically; the owner
can also open `/wordseek suggestions` privately. Approved words may appear in
future puzzles. Duplicate suggestions and existing answers are rejected. The
English dictionary is local; when the full word list is unavailable, a smaller
bundled list is used. Telegram group privacy can prevent the bot from seeing
ordinary guesses. Active puzzles are process-local and expire after one hour of
inactivity; scores and suggestions use MongoDB, with a bounded process-local
fallback for scores if storage is unavailable. Old WordSeek records are reused.

## Chatbot configuration and privacy

Set `CHATBOT_API_URL` in the bot environment to an OpenAI-compatible chat-completions endpoint. `CHATBOT_API_KEY` is optional; `CHATBOT_MODEL` applies to non-NVIDIA providers. The provider URL is configured by the bot operator; no provider is enabled by default in code. While the chatbot plugin is enabled, ordinary private text messages are automatically sent to the configured AI provider (no `/ask` required). Commands and active bot flows take priority; disable the chatbot plugin to stop automatic private AI replies. Group admins must opt in with `/chatbot on`, then can turn it off with `/chatbot off`. The group setting defaults to off and is cached briefly with fail-closed behavior to reduce repeated database reads. `/ask <question>` is explicit; in an opted-in group, Nyxa also answers a reply or mention. Replying to text with `/ask` uses only that one replied-to message as the prompt. Groups never use saved conversation history; private history is off by default and used only when explicitly enabled. Responses are rate-limited; at most 20 answer requests can be active or queued per process, and a model slot waits at most 10 seconds before reporting the queue is busy. Provider bodies are streamed with a 128 KiB cap, and long fallback replies are split to fit Telegram's UTF-16 message limit. Requests use short network timeouts.

### Telegram post composer

Use `/post` in private chat, or say `make a Telegram post`. In groups the bot
asks you to open a private chat; no draft is created in the group. Reply to each
prompt to add text (including Telegram's native formatting), an optional photo,
and buttons. Optional **AI write** sends only your brief to the configured AI
provider and replaces the draft text with its response; review it before use. One button per line uses `row | label | url/copy | value | color`,
for example `1 | Updates | url | https://t.me/Nyxa_official | blue`. Rows are
1–5, up to four buttons per row and twelve total. Colors are `default`, `blue`,
`green` and `red` where Telegram supports them. Telegram links use `https://t.me/`;
copy buttons copy the supplied text. Text-only posts allow up to 4,000 UTF-16
units; photo captions allow 1,024. Shorten a longer text before adding a photo.
The **Draft status** control summarizes the current draft, and **Back** closes
an active prompt without deleting it.

Preview sends a usable draft to your private chat, without publishing it. To
publish, select a group/channel by username or negative ID; both the requester
and bot must be admins and both need channel posting rights. A fresh preview
and confirmation are required and permissions are checked again before sending.
The bot cannot guarantee delivery if Telegram rejects a post, and a network
failure can leave delivery uncertain, so check the destination before retrying.
Drafts expire after 20 minutes and are lost on restart; draft content is not
sent to the AI provider unless you explicitly include it in an AI write brief. `/post` starts over and Cancel discards the draft. Telegram
client support affects button colors and copying. No scheduling or media albums
are included.

### Telegram identity skill

`/tginfo` looks up the replied-to sender or, without a reply, the requester.
Use `/tginfo @username`, `/tginfo https://t.me/username`, `/tginfo <numeric ID>`,
`/tginfo chat`, or `/tginfo self` for a specific target. In AI chat, a direct
request such as `telegram info @username` uses the same read-only skill and does
not send identity data to the AI provider. In groups, natural AI requests
still require `/chatbot on`; the explicit `/tginfo` command is available while
the plugin is enabled. Telegram must let the bot resolve the target.

When accessible, the bot sends the current profile photo as a separate image
and a rich card with the bio or description and Telegram-returned flags. It
also requests the visible profile-photo count for users and bots; a failed or
restricted count is omitted. The separate image keeps long bios and rich tables
from being truncated by Telegram's caption limit. Only photos visible to the bot
are used; if the large profile photo is unavailable, Nyxa tries an accessible
smaller version. Photo download or sending failure leaves the identity card available. Missing flags are **Unknown**, not assumed false. A returned DC number is
not interpreted as a location. The bot does not infer account creation dates,
region, phone numbers, lookup counts or a safety verdict; the visible photo count
is not necessarily the total number of photos in an account. A five-second per-user/chat cooldown limits lookups.

### Generated files

When a user explicitly asks to create a named supported text or code file (for
example, “create hello.py”), Nyxa can attach the content of one complete fenced
code block as a Telegram document after the answer. Supported extensions are
`.py`, `.js`, `.ts`, `.jsx`, `.tsx`, `.html`, `.css`, `.json`, `.md`, `.txt`,
`.yaml`, `.yml`, `.csv`, `.sql`, and `.sh`. Ambiguous multiple blocks, unsafe
names, truncated answers and large files are skipped. The file is built in
memory and never executed or saved on the bot host. Python and JSON files get a
syntax-only parse, including files inside ZIPs; the attachment caption reports
warnings, if any. A successful parse is not a test, security review, or proof
that the code works. Other languages are not checked. Review code before running
it. This is not general filesystem access or GitHub integration.

To request a ZIP, ask for a named archive, for example “create project.zip with
a Python script and README”. Nyxa asks the model for a structured list of file
names and contents, validates it, and builds a ZIP entirely in memory. It accepts
at most 10 supported text/code files, 32 KiB per file and 64 KiB total, with at
most five path components. Absolute paths, parent traversal, duplicate or file/directory-conflicting names,
unsupported file types and incomplete output are rejected. The AI response is
also capped by its model token/output limits, so large projects may need to be
requested in smaller parts.

**No execution sandbox is included.** Generated code is never run by this
feature. Real execution isolation requires a separately provisioned, hardened
runtime with resource, network and filesystem restrictions; temporary folders
alone do not provide this. Review generated files before running them.

### AI tools and optional memory

- `/agent plan <task>` asks the AI to select one read-only tool: a web search,
  a list of loaded feature plugins, or no tool. It makes an extra AI request;
  an invalid plan runs no tool. If it chooses web search, the original task (not
  a model-generated URL or command) is sent to Tavily. Plan tasks may therefore
  be sent to Tavily as well as the AI provider. `/agent research <question>`
  explicitly performs a single bounded Tavily search, then sends
  the search snippets and the question to the configured AI provider and appends
  a list of returned source URLs. Configure `TAVILY_API_KEY` and restart to enable
  it. A natural request like “search the web for Python tutorials” also triggers
  research without a command; the search phrase is sent to Tavily. Search is
  explicit, can consume credits, has a process-wide eight-second
  cooldown with at most one search in flight, and sends the question (not saved
  chat history) to Tavily. The AI provider receives the question, search results
  and any private history the user enabled. Group research requires `/chatbot on`.
  Results are untrusted and may be inaccurate; Nyxa never fetches the result URLs.
- `/agent github owner/repo [question]` reads public GitHub repository metadata
  and up to 4,000 characters of its default README, then sends that excerpt to
  the AI provider to answer the question. An HTTPS GitHub repository URL also
  works. A natural request like “review https://github.com/owner/repo” also
  triggers this read; append `file:src/main.py` immediately after the link to
  inspect a file. Plain links and requests without clear read intent do not
  trigger the fetch. Only explicitly requested public repositories are accessed; no GitHub
  account, token, arbitrary URLs or private repositories are used. To inspect one
  public UTF-8 text file on the default branch, use `/agent github owner/repo
  file:src/main.py [question]`. The path must be relative and contain no spaces
  or parent components; binary files, directories and symlinks are rejected.
  Only the first 4,000 characters are provided to the AI, not the full repository.
  GitHub content is untrusted and can contain misleading instructions. The
  reader is rate-limited, does not follow redirects and may fail due to GitHub
  API rate limits. Group use requires `/chatbot on`.
- `/agent features` reads and lists loaded Nyxa feature-plugin names; it doesn't
  expose configuration, user records or execute commands. `/agent status` reports
  whether the AI provider and search are configured, without exposing keys or
  claiming that either service is healthy. `/agent` shows usage.
  The planner is limited to these read-only tools; it has no browser, arbitrary
  code execution, connected-account access, purchases or external write actions.
- In private chat, `/aimemory on` enables temporary memory for that user only.
  Up to three exchanges (six messages, each clipped to 800 characters) are held
  in bot process memory and sent to the AI provider in later private requests.
  Each exchange is removed after 10 minutes, even without another message.
  Memory can disappear earlier on restart, plugin shutdown or cache eviction.
  The on/off preference (not conversation text) remains in MongoDB. On startup,
  this release removes conversation text saved in the old `chatbot_memory`
  documents, retaining opt-in settings; if this cleanup fails the chatbot plugin
  does not start. Existing database backups are not affected.
- `/aimemory status` checks the setting and saved message count; `/aimemory show`
  displays the current private memory. `/aimemory clear` deletes exchanges but
  keeps the setting, and `/aimemory off` disables and clears them. Group chats
  never read or store this memory. Clear/off or expiry cannot retract context
  already sent to a provider in an in-flight request. Provider retention is
  outside the bot's control. Separate bot processes do not share conversation
  text and each has its own bounded cache.

### NVIDIA-hosted chatbot

Set `CHATBOT_API_URL=https://integrate.api.nvidia.com/v1/chat/completions` and
`CHATBOT_API_KEY` in the hosting panel. NVIDIA models are selected automatically;
`CHATBOT_MODEL` is ignored for NVIDIA but remains available for other providers.
Nyxa fetches NVIDIA's model catalog, conservatively selects likely text-chat
models, and includes documented DeepSeek, Kimi, Qwen, Nemotron and Llama choices
even if the catalog does not list them. Unlisted choices may not be accessible to your account.
The combined list is capped at 200 and cached for 15 minutes. If the catalog
is unavailable it uses cached or built-in candidates. It tries at most three
models per question, prioritizes listed models over unverified choices in
automatic mode, and remembers the most recent successful one until restart. Authentication, payment and
rate-limit errors stop retries. Model filtering is conservative: catalog entries
without recognizable chat metadata or names may be excluded.

In private chat, the owner can use `/aiapi` to browse one model at a time with
Previous and Next buttons, or `/aiapi 2` to open a numbered candidate directly.
The current model is checked on opening or navigation when the five-second
probe cooldown allows; otherwise tap Check health after the cooldown. A check
also times out while waiting for request capacity. Each check sends at most one live request and may consume credits. Health is a point-in-time
result, and a short test may not produce usable text even for a working model.
The panel distinguishes catalog entries from unlisted, unverified choices. Being
listed or documented does not mean a model is free, accessible or working for
your account; check NVIDIA's current terms, quota and pricing.

The owner can use Set default to persist the current model in MongoDB, or Auto
mode to clear that preference. The selected model is tried first for NVIDIA
chat requests; if it fails with a retryable error, bounded fallback continues.
The default survives restarts; browser sessions and their health results are
process-local, expire after 30 minutes and reset on restart. Older controls are
rejected when a panel has expired or moved to another model. No provider
responses, API keys or prompts are shown in the panel. API access, quota and
pricing depend on the account. No live NVIDIA test has been performed.

During a private AI request, Nyxa attempts Telegram's temporary `<tg-thinking>`
rich draft, refreshing it while generation runs. If drafts are unavailable,
and in groups, it falls back to a typing indicator. The existing request
cooldown is eight seconds from the start of the request and is shown as a short
pause, not as active thinking. Structured or longer AI answers render Markdown
headings, lists, code, and tables as Telegram rich messages, without an added
heading. If rich messages are unavailable, a readable text fallback preserves
line breaks and table rows. Raw provider HTML is escaped and model-provided
images are not loaded. Short plain answers remain normal replies. Normal-text
fallbacks split at up to 4,000 UTF-16 units per message. The bot requests up
to 3,072 output tokens and caps provider text at 16,000 characters; a provider
may stop earlier, and truncated answers end with an ellipsis. Supported emoji
in AI replies use the bot's premium-emoji registry when available; unsupported
emoji stay ordinary, and code is not decorated. Telegram permissions and client
support affect custom-emoji display; an explicit entity rejection falls back to
ordinary emoji. Longer answers can take more time or provider quota.

## Adding a plugin

1. Add a lowercase folder under `waifu/aoiwaifu/plugins/` with `__init__.py`, `plugin.yaml`, and `plugin.py`.
2. Give the manifest a matching `name`, a version, a short description, and `entry: plugin.py`; list public commands and any optional environment settings.
3. Declare handlers with `@Client.on_message(...)` or `@Client.on_callback_query(...)`. Do not register them through the global app at import time.
4. Keep startup/shutdown reversible and idempotent. Never delete user data during unload.
5. Add focused unit tests for the plugin's handlers and verify start/stop/reload using `tests/test_plugin_manager.py`.

The manager accepts only reviewed, in-tree Python modules. Manifest metadata is descriptive and is not treated as a sandbox for arbitrary code.
Fun reactions include `/kickk` and `/mycouple`: the latter picks a playful daily partner from recently active members. Pairings and member observations are bounded in-memory data and reset on restart; group privacy settings limit which members the bot sees. `/waifu` remains the existing collection command.

Fun reactions use modern captions; `/pat` and `/slap` can fall back to public image links from Nobara, then to text. Consent invitations use text cards. `/poke` and `/wave` are additional friendly reactions. Hug, kiss and cuddle remain recipient-controlled invitations. External image links may stop working or be unavailable to Telegram.

Fun also supports Nobara-style SFW anime image categories, such as `/waifus`, `/neko`, and `/dance`. Reactions request a random image or GIF from `api.waifu.pics`; the provider receives the category and server IP, not Telegram user or chat details. Media availability and format depend on the provider, and reactions fall back to a text card if it is unavailable. Hug, kiss, and cuddle only fetch their reaction after acceptance. Fiona keeps its existing `/kill` and `/waifu` commands; Nobara's explicit `/sex` command is not included.

### Configuration and restarts

For non-Heroku installs, `/set_var NAME VALUE` writes to the unified bot's
repository-root `.env`, creating an initially empty, owner-readable file if
needed. It then attempts to restart the unified launcher. A hosting provider's
injected environment still takes precedence on a fresh host start, and a
container's local filesystem may be temporary: use the hosting dashboard for
settings that must survive redeploys. A read-only filesystem requires the
hosting dashboard. `/get_var` and `/del_var` only inspect the local file on
non-Heroku installs, not the provider's environment settings. Never post
credentials in group chats. Heroku config remains managed through its API.

The restored version does not implement the later experimental
`RICH_IMAGE_MESSAGES` switch; setting that name cannot enable rich photos.

### Sticker media tools

`/getvidsticker` converts a replied video sticker to MP4 and `/getvideo` converts
a replied Telegram animation or GIF. Exports require FFmpeg with H.264 support,
accept at most 10 MiB and are limited to 15 seconds and 512-pixel dimensions.
`/mmf top;bottom [-back color]` captions a replied photo or static sticker;
animated/video meme captions are not supported. These tools operate on
local temporary files, which are removed after sending.

## Global mute

Configured sudo users and owners can use `/gmute`, `/ungmute` (reply, user ID
or username), and `/gmuted`. Global mutes are stored in MongoDB and the bot
attempts to delete messages in groups where it can see them and has delete
permission. Owners, sudo users, the bot and each group's administrators are
protected. `/ungmuteall` is owner-only and requires a fresh confirmation.
Database or Telegram permission failures can prevent enforcement; cache changes
may take up to ten seconds to propagate across bot processes.

The existing `/gban` and `/ungban` remain available to sudo users, and
`/gbanned` is an alias for `/gbannedusers`. The existing global-ban mechanism
does not record exactly which groups it banned a user in; its `/ungban`
currently attempts an unban in all served groups. It is not equivalent to a
recorded-group-only reversal. `/ungbanall` is not implemented.

### Global ban tracking

`/gban` attempts group bans only where the current membership can be verified
and skips existing bans and administrators. Confirmed actions are recorded in
MongoDB; `/ungban` removes the bot-wide block and only attempts to undo those
recorded group actions. Failed unbans can be retried with `/ungban`. Bans from
before tracking and uncertain requests are not automatically undone; review
those groups manually. Results list up to 15 group IDs per category. Telegram
does not provide reliable attribution for a later manual re-ban, so a group
admin's subsequent ban cannot always be distinguished from the original one.
Tracking is process-local for command locking and assumes a single bot instance.

### Formatted notes and filters

Reply to a message with `/save name` or `/filter keyword` to preserve supported
Telegram text formatting, media captions, and HTTP(S) URL buttons. Only URL
buttons are copied: callback, login, and other interactive buttons are not.
Existing plain-text entries still work. Inline command responses remain plain
text; an inline response takes precedence over formatting from a replied message.
If Telegram rejects a formatted response, the bot attempts a plain-text fallback.

### Natural-language group automation

Group automation is separate from the assistant and defaults to off. A group
admin with change-info permission (or the bot owner) can use `/automation on`,
`/automation off`, and `/automation status`. `/automation` and `/chatbot` also
open interactive group settings panels with on/off, refresh and navigation
buttons; every button rechecks the tapping admin's permissions. `/chatbot on` is
also required.
Mention the bot or reply to it with `change group name to Friends`, or use
`/ask set group description to Welcome`. To set a photo, reply to a photo and
mention the bot with `set group photo`. These supported actions execute
immediately after checking the actor's and bot's group permissions. Only the
current group can be changed. Forwarded requests and protected photos are not
executed. This is a limited set of actions, not access to every bot command.
The bot handles common phrasings directly and, for other messages from an
authorized admin, sends the current message to the configured AI provider for
intent interpretation. The only AI-routed mutations are this group's title and
description; the new value must appear verbatim in the user's own message.
Photo changes still require an explicit request. No replies, group history,
model-generated code or arbitrary commands are executed. AI interpretation
may fail or consume additional provider requests; ordinary conversation can
also pass through the interpreter when automation is on.


### Opt-in AI secretary

Each user can send `/secretary on`, `/secretary off`, or `/secretary status` to
Nyxa in a private chat. Off is the default. While on, Nyxa may reply when a
person mentions the user in text or directly replies in text to the user's message in a group
with `/chatbot on`; it must be able to see the message and verify the target is
still a group member. In Nyxa's private chat, another user can explicitly send
`/secretary ask @username <message>` (a numeric user ID also works). Nyxa
answers there only if the target has opted in. Telegram privacy settings or
username resolution can prevent a response.

Responses are automatic, conversational and kept short, and visibly marked as
Nyxa's AI secretary rather than the user's own message. The assistant is asked
to answer honestly if directly questioned about its identity. In this group/bot-chat mode, Nyxa does not log in as the user, read their
personal inbox, use their conversation history, or relay the sender's message
to them. The
incoming message is sent to the configured AI provider; model output can be
wrong and should not be treated as the user's statement. Cooldowns limit spam.
Turning secretary mode off invalidates in-flight responses, including if it is
turned back on before those responses finish. Group admins can disable group
responses with `/chatbot off`.


### Personal DM auto-replies via Telegram Business

Use `/secretary` in the bot's private chat for a compact control panel. Buttons
independently switch group replies, Business replies, memory, typing indicators
and reply quoting; choose a tone and reply language; clear memory; and add or remove a sticker
pack. **Test chat** sends the next text to the shared configured AI provider
and displays the reply only in the bot's private chat; it never sends a personal
DM or uses saved memory. **Stats** shows process-local aggregate successful
sends and model/delivery errors, not message text or contact identities; the
counts expire after 24 hours of inactivity and disappear on restart. **Premium**
points to the existing `/pinfo` and `/buypremium` commands and does not create
a new secretary subscription. **Quick replies** lets the user add or
replace up to ten exact text matches and remove them individually or all with
confirmation. Matching ignores case and repeated spaces; triggers and replies
are stored in the database and sent only to the connected account's selected
Business chats. A matching message bypasses the AI provider and is not added to
the optional AI memory; it still respects Business opt-in, permissions,
cooldowns and reply-quote settings. Replies are literal plain text. Avoid
putting secrets in a quick reply, because matching contacts will receive it. The panel shows its shareable `https://t.me/<bot_username>?start=secretary`
link. Opening it goes directly to the caller's own private settings; it does
not turn anything on. Each selection is local to that user. Tone influences the
model but cannot guarantee style. Reply quoting references the incoming DM and
may be rejected by Telegram if it is no longer available; failed sends are not
retried. The panel shows local settings, not a live
Telegram connection check. To add a pack, tap **Add sticker pack**, then send
its `https://t.me/addstickers/PackName` link within five minutes. Send
`/secretary` to cancel. Only Telegram sticker packs are accepted; Nyxa asks
Telegram to resolve the short name and does not fetch arbitrary links.

When a pack is set, Nyxa may send one of its stickers after a successful text
reply when the incoming text contains a supported positive emoji matching a
sticker's emoji. There is a 10-minute per-chat sticker cooldown; stickers are
not sent for every message and no media-reading is implied. During response
generation the bot attempts a Telegram typing indicator, refreshing it while
needed; before a sticker it attempts Telegram's choosing-sticker indicator.
Indicators are best-effort and may not be visible in every Telegram client or
Business connection. Pack selection is per account; Telegram Business must
permit the send. Telegram delivery is not
retried after a failure, and live Business sticker delivery is not verified.

Telegram Business / Secretary Mode is a separate, optional connection; a normal
bot cannot access a personal inbox. The bot owner first enables **Secretary
Mode** for Nyxa in BotFather. The user connects Nyxa through Telegram Business
Chatbots (or Chat Automation), chooses the chats the bot can access, and grants
reply permission. Account eligibility and Telegram's 24-hour reply rules apply.
No phone number, login code, session string or music assistant is used.

In Nyxa's own private chat the user runs `/secretary business on`. This is
independent of the group/bot-chat secretary switch. `/secretary business status` shows the local opt-in,
not whether Telegram's connection is currently active. Turning it off with
`/secretary business off`, using `/secretary off`, or disconnecting the bot
in Telegram stops the feature. Turning the main switch back on does not
re-enable the Business opt-in.

For a fresh, incoming text message in a selected personal chat, Nyxa sends that
message to the configured AI provider and may automatically reply in the same
chat as the connected account. Replies are not prefixed with an AI label;
they are generated and may be wrong. The secretary is instructed to identify
itself truthfully if asked. Telegram history is not fetched. Optional memory is
off by default; `/secretary business memory on` enables up to three recent
successfully delivered exchanges per chat. These are held only in process for
10 minutes after the latest exchange and sent to the AI provider as context;
they disappear on restart. `/secretary business memory clear` erases them,
and `/secretary business memory off` erases and disables them. Turning off the
Business secretary also clears memory, but retains the memory setting for when
Business is enabled again. Forwarded, protected, bot-originated, outgoing, non-text,
and over-1000-character messages are skipped. For safety, messages older than
five minutes are skipped, replies have a 20-second per-chat cooldown and a
10-reply budget resetting after one hour of inactivity; extra messages are not
queued. Deduplication and rate limits are process-local. Connection ownership,
Telegram reply permission and the user's opt-in are checked before sending;
a failed or ambiguous send is not retried automatically.
