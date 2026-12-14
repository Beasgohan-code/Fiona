# Nyxa

[![CI](https://github.com/Beasgohan-code/Fiona/actions/workflows/ci.yml/badge.svg)](https://github.com/Beasgohan-code/Fiona/actions/workflows/ci.yml)

**Nyxa** is one Telegram bot, two products, one process:

- 🎵 **Music** — group voice-chat playback (YouTube/Spotify/SoundCloud) driven by
  a pyrogram client and a `py-tgcalls` assistant userbot, with queues, loops,
  live streams, playlists, autoplay, lyrics and an owner-grade admin toolset.
- 🎴 **Collection** — an anime-character collecting economy in the style of the
  Summon bot: spawns, catching, harem, sets, auctions, market, daily/weekly
  rewards, shop, premium tiers (Telegram Stars), referrals, achievements —
  localized in 20+ languages, plus toggleable group-game, karma, social, and
  opt-in AI assistant plugins.

Both halves run on **one bot client** (`launcher.py`), so group chats and DMs
experience a single bot with a single command namespace.

## Repository layout

```
fiona_shared/runtime.py   Bot runtime — one process, one bot token
launcher.py               Single startup entrypoint for the bot
unified_commands.py       Curated BotFather command menus (validated at import)
keep_alive.py             Shim → music/AoiMusic/core/keep_alive.py (HTTP health)
music/                    AoiMusic package — music player + gate, strings, i18n
waifu/                    aoiwaifu package — collection economy (PTB + pyrogram)
  aoiwaifu/plugins/       Manifest-driven, owner-toggleable feature plugins
docs/                     Operations playbook, feature plugins, SUDO guide, changelog
tests/                    800+ unit/contract tests (CI gate)
requirements/             direct inputs + hash-locked runtime, test, and CI requirements
render.yaml, Dockerfile   Render blueprint + image build
```

## Running it

Configuration is via environment variables (see `.env.example`, `DEPLOY.txt`,
`render.yaml`): `API_ID`, `API_HASH`, `BOT_TOKEN` (+ legacy `TOKEN`),
`MONGO_DB_URI`, `OWNER_ID`, `STRING_SESSIONS` (assistant), and optionally
`MEDIA_API_URL` / `MEDIA_API_KEY` (the media API that powers reliable YouTube
playback from datacenter IPs).


### Install and start

From the repository root, with Python 3.11.5+ and FFmpeg installed:

```bash
python3 -m pip install --require-hashes -r requirements.txt
python3 launcher.py
```

The launcher is the single supported entrypoint; the code remains organized in
modules behind it. The owner can open `/musiccontrol` for a button panel with confirmation, or use
`/musiccontrol off` to stop playback and
disconnect the assistant without stopping collection and group features, and
`/musiccontrol on` to reconnect it. `/musiccontrol status` shows the current
state. The setting is stored in MongoDB and survives restarts. An assistant
session is required to turn music on; the rest of the bot can start without one.
Switching off ends current playback, rather than pausing the queue. If MongoDB
is unavailable, the bot starts with music off until the owner can retry.

The bot is deployed on **Render** (web service, port `PORT`/`10000`):

- `/` — browser-friendly status landing page (plain text for health probes)
- `/health` — 503 until the bot **and** assistant are connected and startup completed; includes best-effort CPU, memory, disk, and watchdog-sweep telemetry
- `/live`, `/ping` — liveness only
- `/selftest` — human-readable boot self-test (command-filter probes, DM
  catch-all regression probe, handler counts; `?format=json` for scripts)

## Development

Use Python **3.11.5 or newer**. The security-fixed SoupSieve pin requires
Python 3.11.5+, so earlier 3.11 patch releases are not supported. The Docker
image and CI's Python 3.11 selector use the latest 3.11 patch release.

```bash
python3 -m pip install --require-hashes -r requirements/test.lock.txt
python3 -m unittest discover -s tests -q
python3 -m pip install --require-hashes -r requirements/ci.lock.txt
python3 -m ruff check .
```

CI (GitHub Actions) runs unit tests on Python 3.11/3.12, an import rehearsal of
the deployment on Python 3.11, Ruff, and Bandit/pip-audit security gates on
every push/PR.

## Documentation

- [docs/CHANGELOG.md](docs/CHANGELOG.md) — what shipped and when
- [docs/OPERATIONS.md](docs/OPERATIONS.md) — incident playbook for production
- [docs/FEATURE_PLUGINS.md](docs/FEATURE_PLUGINS.md) — plugin lifecycle, commands, and chatbot configuration
- [docs/FEATURE_SOURCE_REVIEW.md](docs/FEATURE_SOURCE_REVIEW.md) — Master/Nobara/Kafka feature inventory and Fiona adaptations
- [docs/SUDO.md](docs/SUDO.md) — staff/sudo setup and owner commands
- [SUMMON_BOT_COMPATIBILITY.md](SUMMON_BOT_COMPATIBILITY.md) — collection feature map
- [DEPLOY.txt](DEPLOY.txt) — deployment walkthrough

### Live premium panels

Recently opened `/inv` and `/market` panels automatically reflect premium tier
changes and expiry, normally within about 10 seconds. Live tracking is best-effort
for 30 minutes, limited to the 256 most recent panels, and resets on bot restart;
open a new panel after that. Purchases always check current premium status.

### Prefix-free commands

The owner can use `/prefixcontrol` (or **Owner tools → Command prefixes**) to
turn prefix-free commands on or off. The setting is saved across restarts.
When off, configured prefixes such as `/`, `!`, and `nyxa ` still work.


Commands can also be typed without a prefix, including arguments (for example,
`play song`, `start`, or `market`) in private chats and groups. Ordinary messages
that begin with a command name can therefore trigger that command; existing
permission checks still apply. Telegram group privacy settings may prevent the
bot from receiving ordinary messages, including prefix-free commands.
