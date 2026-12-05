# Nyxa

[![CI](https://github.com/Beasgohan-code/Fiona/actions/workflows/ci.yml/badge.svg)](https://github.com/Beasgohan-code/Fiona/actions/workflows/ci.yml)

**Nyxa** is one Telegram bot, two products, one process:

- 🎵 **Music** — group voice-chat playback (YouTube/Spotify/SoundCloud) driven by
  a pyrogram client and a `py-tgcalls` assistant userbot, with queues, loops,
  live streams, playlists, autoplay, lyrics and an owner-grade admin toolset.
- 🎴 **Collection** — an anime-character collecting economy in the style of the
  Summon bot: spawns, catching, harem, sets, auctions, market, daily/weekly
  rewards, shop, premium tiers (Telegram Stars), referrals, achievements —
  localized in 20+ languages.

Both halves run on **one bot client** (`merged.py`), so group chats and DMs
experience a single bot with a single command namespace.

## Repository layout

```
merged.py                 Unified launcher — one process, one bot token
launcher.py               Import rehearsal / maintenance entrypoints
unified_commands.py       Curated BotFather command menus (validated at import)
keep_alive.py             Shim → music/AoiMusic/core/keep_alive.py (HTTP health)
music/                    AoiMusic package — music player + gate, strings, i18n
waifu/                    aoiwaifu package — collection economy (PTB + pyrogram)
docs/                     Operations playbook, SUDO guide, changelog
tests/                    600+ unit/contract tests (CI gate)
requirements/             merged.txt (full deps), music/, waifu/ subsets
render.yaml, Dockerfile   Render blueprint + image build
```

## Running it

Configuration is via environment variables (see `.env.example`, `DEPLOY.txt`,
`render.yaml`): `API_ID`, `API_HASH`, `BOT_TOKEN` (+ legacy `TOKEN`),
`MONGO_DB_URI`, `OWNER_ID`, `STRING_SESSIONS` (assistant), and optionally
`MEDIA_API_URL` / `MEDIA_API_KEY` (the media API that powers reliable YouTube
playback from datacenter IPs).

The bot is deployed on **Render** (web service, port `PORT`/`10000`):

- `/health` — 503 until the bot **and** assistant are connected and startup completed
- `/live`, `/ping` — liveness only
- `/selftest` — human-readable boot self-test (command-filter probes, DM
  catch-all regression probe, handler counts; `?format=json` for scripts)

## Development

```bash
python3 -m unittest discover -s tests -q   # full test suite
python3 -m ruff check .                    # lint (CI enforces F821/F811/F541)
```

CI (GitHub Actions) runs unit tests on Python 3.11/3.12, an import rehearsal of
the deployment on Python 3.11, and the ruff gate on every push/PR.

## Documentation

- [docs/CHANGELOG.md](docs/CHANGELOG.md) — what shipped and when
- [docs/OPERATIONS.md](docs/OPERATIONS.md) — incident playbook for production
- [docs/SUDO.md](docs/SUDO.md) — staff/sudo setup and owner commands
- [SUMMON_BOT_COMPATIBILITY.md](SUMMON_BOT_COMPATIBILITY.md) — collection feature map
- [DEPLOY.txt](DEPLOY.txt) — deployment walkthrough
