# Nyxa feature plugins

Nyxa's group games and social add-ons run as built-in plugins. The lifecycle design follows Videl1's manifest and initialize/enable/disable/reload pattern, adapted to this repository's cbgram client, MongoDB stores, and existing Richgram helpers. Feature research also covered Eldian-Network's Master, Nobara, and Kafka repositories: Nyxa now has native WordSeek/WordFilter and sticker tools, reuses the existing AFK plugin, and builds on the group's social/game ideas. Plugin source ships with Fiona; the manager does **not** download or execute repository URLs or other remote code.

## Owner controls

Only the configured `OWNER_ID` can manage plugins:

- `/plugins` — opens a Videl1-inspired owner dashboard: a 12-per-page rich table of plugin, version, state, and commands, with load diagnostics, inline plugin toggles, Info buttons, pagination, Refresh, and Close controls.
- `/plugins info <name>` — inspect manifest details, lifecycle, commands, tags, settings, and diagnostics in a detail table with Enable/Disable, Reload, All plugins, and Close controls.
- `/plugins start <name>` — load handlers and persist the enabled state
- `/plugins stop <name>` — remove handlers, run the shutdown hook, and persist the stopped state
- `/plugins reload <name>` — stop and re-import an enabled plugin

`/plugin` is an alias. Dashboard callbacks re-check the owner and reject malformed or stale controls; the text commands remain available as a fallback. Plugin state is stored in MongoDB's `feature_plugins` collection. Manifest defaults are used when no saved state is available. A failed database write does not silently claim a change was persisted; start/stop operations roll back where possible. If a plugin fails during initial startup, the rest of Nyxa continues and the owner can inspect the error in `/plugins`.

The merged `merged.py` runtime calls the manager before starting the shared Telegram client and unloads plugins during graceful shutdown. `/selftest` reports the number of successfully loaded built-in feature plugins as `feature_plugins_loaded`. After the service is Live, an enabled plugin should show **🟢 Running**; **🟡 Enabled · not loaded** indicates initialization has not completed or the manager could not start it, while a load error includes a diagnostic in `/plugins`.

The manager discovers `plugin.yaml` files under `waifu/aoiwaifu/plugins/<name>/`. Each manifest is validated before any plugin module is imported. Only the bundled `plugin.py` entrypoint is accepted. Handlers are declared using cbgram's unbound `Client` decorators, then registered or removed by the manager. Plugins can expose async `startup(client)` and `shutdown(client)` hooks; shutdown hooks must release transient resources without deleting persisted game data.

## Reference repositories and adaptation decisions

The comparison covered all four supplied projects; their bot frameworks and trust boundaries differ, so Fiona ports behavior and operating patterns rather than handler code.

| Reference | Relevant patterns reviewed | Fiona decision |
| --- | --- | --- |
| [Eldian-Network/Master](https://github.com/Eldian-Network/Master) | WordFilter, WordSeek, sticker inspection/export, Instagram downloader, Guardian delayed edit/media deletion, role assignment, and group announcements | Adapted the shared WordSeek puzzle concept, added a bounded group-admin-managed literal WordFilter, sticker metadata/static-PNG tools, and a general yt-dlp downloader. Guardian's scope overlaps Fiona's existing anti-edit/media-delete controls; role hierarchy and announcement workflows remain separate policy/audit decisions. The large language-specific profanity corpus and pack-writing/memify/ffmpeg features were not copied because they need language policy or heavier media/resource boundaries. |
| [Eldian-Network/Nobara](https://github.com/Eldian-Network/Nobara) | AFK/return notices, anti-channel moderation, games, karma voting, Unicode font utilities, and a shared-folder yt-dlp downloader | Reused Fiona's existing AoiMusic AFK storage/watcher (including the `/brb` slash-command return-path fix), and adapted the useful group moderation/game/karma/font patterns to Fiona's MongoDB, Richgram, wallet, and plugin conventions. The downloader was rebuilt around per-request temporary workspaces instead of blocking handlers and deleting a shared downloads folder. |
| [Eldian-Network/Kafka](https://github.com/Eldian-Network/Kafka) | A similar Pyrogram bot with AFK, anti-channel, games, karma, stickers, translation, TTS, and a shared-folder downloader | Used it as a second implementation to cross-check recurring feature and persistence patterns instead of duplicating Nobara's near-identical handlers. The generic downloader replaces its synchronous shared-directory implementation. Translation/TTS remain deferred because they require a provider/dependency choice and add external-service data handling. |
| [Beasgohan-code/Videl1](https://github.com/Beasgohan-code/Videl1) | YAML plugin manifests, lifecycle hooks, isolated load errors, staged plugin review, and an installable plugin ecosystem | Adapted manifest validation, bounded lifecycle hooks, handler registration/rollback, and owner controls for reviewed **in-tree** code. Fiona deliberately does not import Videl1's remote installer: local manifests are metadata, not a sandbox, and remote Python execution is outside this task's trust boundary. |

Repeated concepts (games, karma, AFK, and anti-channel moderation) were compared across projects and implemented once in the most relevant Fiona subsystem. Unique ideas were accepted only where they fit Fiona's existing permission, database, and runtime model. The comparison does not imply that every upstream feature was ported.

### Remaining reference-feature inventory

This is a feature adaptation, not a wholesale replacement of the three upstream bots. The repository already has music/group moderation, welcome/join-request controls, group backup/import, and controlled member-tagging, so overlapping modules were reviewed instead of duplicated. Not added by this feature bundle: provider-dependent services such as anime schedules, news/sports feeds, Pokedex lookups, translation, and TTS; heavy media transformations such as upscale/reverse/memify; and upstream global-action/backup automation or arbitrary role-assignment workflows beyond Fiona's existing controls. These need separate provider/licensing choices, dependency and data-retention review, or explicit owner/audit policy. The upstream repositories also contain many bot-specific aliases, menus, and deployment helpers that do not map to Fiona's combined runtime. Review and port these in small, isolated requests rather than claiming feature parity.

## General media downloader

`/download <URL>` (`/dl` alias) accepts a public HTTP(S) URL or a reply to a message with a plain/hidden URL, inspects available metadata, then opens a picker for video quality or audio format. Direct forms include `/download <URL> video 720 mp4` and `/download <URL> audio mp3`; `/download now` uses saved defaults when replying to a link. The settings panel chooses media type, quality, output container, caption metadata, and opt-in automatic link detection. Auto-download is off by default and watches only links posted by the opted-in user in that chat; `/download auto on|off` toggles it. Metadata previews include available title, creator, duration, size, resolution, upload date, view count, source, and description; caption details can be turned off. For MP4 video delivery, the bot probes the final file for dimensions and duration and attempts to generate a Telegram thumbnail from a video frame with ffprobe/ffmpeg; missing binaries or invalid media do not prevent delivery. The preview card's source thumbnail is independent of this generated upload thumbnail. With `MEDIA_API_KEY` configured, single YouTube links requesting best-quality MP4 video or MP3 audio try AoiNetwork's Music API first; other formats, requested resolutions and sites continue using yt-dlp. Aoi failures fall back to yt-dlp, while the existing size, timeout and cancellation limits still apply. The Music API may use its free quota or paid coin balance; set the key privately and check the provider's billing settings.

The downloader uses the installed yt-dlp extractor set, so it supports many public sites but cannot promise every site, private/login-only pages, or future source changes. `/song` remains the existing music/YouTube path. Each request downloads one item; playlists/albums are rejected. Files run in a unique temporary directory, network work runs off the asyncio event loop, and throttled progress updates accompany a 45 MiB file cap, short socket/request timeouts, two concurrent downloads, per-user cooldowns, public-address checks, and cleanup after upload/failure. It does not use cookies or clear the shared music downloads folder. The upload cap stays below the cloud Bot API limit; larger files require different Telegram Bot API infrastructure and are not promised by this plugin.

## Bundled plugins

| Plugin | Features |
| --- | --- |
| `wordseek` | Shared 4/5/6-letter dictionary puzzles, hints, group progress, score tables, and moderated answer suggestions |
| `wordgame` | Word scramble and two-player Tic-Tac-Toe |
| `arcade` | Timed trivia, coin-flip and Telegram-dice wagers, and coin leaderboard |
| `karma` | Group-scoped member karma, replaceable votes, and leaderboard |
| `wordfilter` | Up to 100 per-group literal terms/phrases, normalized safely, admin-configurable and reversible |
| `stickers` | Sticker metadata, pack links, file IDs, and safe static-sticker PNG export |
| `fun` | Consent-first `/hug`, `/kiss`, and `/cuddle` invitation cards with recipient-only accept/pass buttons; `/pat`, `/highfive`, `/slap`, `/bonk`, and `/couple` match cards (reply to a member for a personal pairing) |
| `chatbot` | Stateless one-shot questions and optional group mention/reply assistance; per-group opt-in checks use a short fail-closed cache, and `/ask` can use one explicitly replied-to text message |
| `media_downloader` | Guided metadata preview and video-quality/audio/container picker; persistent per-chat defaults; opt-in auto-link downloads; public yt-dlp extractors, isolated workspaces, and guarded uploads |

`/afk [reason]` and `brb [reason]` are available through the existing AoiMusic feature loader. AFK status is global per user, replies to mentions/replies, and clears when the user next speaks in a group.

The games reuse Fiona's existing word-game logic, karma/game stores, wallet data, and leaderboard records. Stopping a plugin clears only its transient in-memory sessions and timers; it does not delete scores, balances, karma, or MongoDB documents.

## Chatbot configuration and privacy

Set `CHATBOT_API_URL` in the bot environment to an OpenAI-compatible chat-completions endpoint. `CHATBOT_API_KEY` and `CHATBOT_MODEL` are optional. The provider URL is configured by the bot operator; no provider is enabled by default in code. Group admins must opt in with `/chatbot on`, then can turn it off with `/chatbot off`. The group setting defaults to off and is cached briefly with fail-closed behavior to reduce repeated database reads. `/ask <question>` is explicit; in an opted-in group, Nyxa also answers a reply or mention. Replying to text with `/ask` uses only that one replied-to message as the prompt; no surrounding chat history is added or stored. Responses are rate-limited; provider bodies are streamed with a 64 KiB cap, and escaped replies are clipped to Telegram's UTF-16 message limit. Requests use short network timeouts.

## Adding a plugin

1. Add a lowercase folder under `waifu/aoiwaifu/plugins/` with `__init__.py`, `plugin.yaml`, and `plugin.py`.
2. Give the manifest a matching `name`, a version, a short description, and `entry: plugin.py`; list public commands and any optional environment settings.
3. Declare handlers with `@Client.on_message(...)` or `@Client.on_callback_query(...)`. Do not register them through the global app at import time.
4. Keep startup/shutdown reversible and idempotent. Never delete user data during unload.
5. Add focused unit tests for the plugin's handlers and verify start/stop/reload using `tests/test_plugin_manager.py`.

The manager accepts only reviewed, in-tree Python modules. Manifest metadata is descriptive and is not treated as a sandbox for arbitrary code.