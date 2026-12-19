# OPERATIONS — Nyxa on Render

Incident playbook for the merged bot (music + collection, one process, one bot token).
Read this top-down when the bot goes quiet — it maps each symptom to the exact log
line to search for. Verify the deployed commit and source branch in Render before
comparing logs with the current checkout; the configured deployment branch can change.

## First response: is it even running?

1. Render → service **fiona** → **Deploys** — newest deploy must say **Live**.
   A Docker rebuild takes minutes and the bot is **completely offline** until
   it flips to Live. Testing mid-rebuild = silence everywhere.
2. Hit **Restart** on the service once. This clears the classic
   Telegram **`409 Conflict`** double-instance flap (old + new container
   both polling the same token) which mutes the bot for everyone.
3. `/health` on the service URL returns 200 only when the bot client **and**
   the assistant session are connected and startup completed; otherwise it
   returns 503 with the reason in JSON. `/live` only says the process is up.
   `Received SIGTERM; beginning graceful shutdown.` means the host or operator
   requested this process to stop; Nyxa cannot cancel a platform SIGTERM. The
   `Shutdown signal context` log records readiness, heartbeat age, unhealthy
   components, and self-ping failures immediately before cleanup; it helps
   assess process health but does not identify who sent the signal. A clean stop
   logs `Shutdown cleanup completed` after its cleanup steps; failures are
   reported with the step names. If this repeats after almost
   exactly 15 minutes, check the Render service's plan and Events first: Free
   web services sleep after inactivity. The checked-in Blueprint explicitly
   opts into a five-minute `/live` self-ping using the service's current
   `RENDER_EXTERNAL_URL`. When no explicit flag is set, the Render URL or a
   configured public URL enables pinging; `KEEP_ALIVE_SELF_PING=false` disables
   it. The stop notification
   reports whether pings were enabled, the last success, and failures. For an
   existing web service, set `KEEP_ALIVE_SELF_PING=true` in the service's actual
   environment and redeploy/restart; `render.yaml` does not automatically
   update services not managed by that Blueprint. Leave `KEEP_ALIVE_PING_URL`
   blank on Render to use `RENDER_EXTERNAL_URL`, or provide the service's own
   trusted public URL on another host. Check `/live` → `keepalive.mode`: `local`
   means the ping never leaves the instance and does not generate public traffic.
   Transient failures retry at 30, 60, 120 seconds and so on, capped at the
   configured normal interval; `/live` reports the last attempt, failure and
   next delay. Self-ping is best-effort, cannot restart a stopped process or
   override hosting policy, and should only be enabled where permitted; an
   always-on plan is the reliable option.
4. `/selftest` renders the boot-time self-test as a small dark status page
   (overall HEALTHY/DEGRADED badge, every recorded field, collapsible raw
   JSON). Add `?format=json` for the machine-readable snapshot: languages,
   `START_COMMAND` list, prefixes, handler count, /start plugin registration,
   owner-chat language, regex probe, plugin counts (`music_plugins_loaded`,
   `collection_plugins_loaded`, `feature_plugins_loaded`), `maintenance_mode`,
   `uptime_seconds`, and
   `dm_catchall_pass_through` — the live regression probe for the group-0
   catch-all bug (must be `true`; anything else means DMs are being swallowed
   before the music command handlers run). `maintenance_mode: true` means the
   gate is enabled (non-sudo commands are intentionally restricted); `false`
   means normal access, and `unknown` means Mongo could not be checked. This
   field is informational and does not make a healthy boot degraded. Content
   is public and non-secret; when DM commands are silent for no visible reason
   this is the single
   decisive thing to look at.

## "Commands are dead in DM" — triage by log line

Search the logs bottom-up after the last restart:

| Log line | Meaning | Fix |
|---|---|---|
| `MUSIC MODULES FAILED TO LOAD (n/m): <modules>` | One or more music plugins crashed at import on the live box (works in CI, fails here — env difference) | The bot stays up; the listed commands stay down. Paste the module name — it identifies the import that failed (e.g. a missing env var at import time). |
| `COLLECTION MODULES FAILED TO LOAD (n/m): <modules>` | Same for the collection side | Same — paste the names. |
| `Plugin <name> was not started` / `Built-in feature plugin initialization failed` | A manifest-driven feature failed to register; the core bot continues | Open `/plugins` for that plugin's diagnostic and inspect the matching traceback. The self-test's `feature_plugins_loaded` count shows how many started. |
| *(no such line, and no `Loaded … plugins` line at all)* | Boot died before plugins loaded (e.g. Mongo unreachable at import, invalid `MONGO_DB_URI`) | Check Atlas is not **paused** (free tier auto-pauses), check the URI, restart. |
| `Could not preload bans` | Non-fatal; bot continues | Ignore unless bans matter right now. |
| `send_rich (normal message) failed …` then `plain last-resort also failed` | Telegram rejected even a plain message — MTProto session/token problem | Check BOT_TOKEN validity / bot was kicked/blocked; redeploy; check for two instances (409). |
| `get_maintenance_state: Mongo read failed` | Mongo hiccup while checking the gate (commands stay available — fail-open; the self-test reports `unknown`) | Check Atlas latency; usually self-heals. |
| A DM reply shows a **maintenance notice** | Maintenance mode is ON — non-sudo users are intentionally gated | Clear the `{"on_off": 1}` doc in the `onoffdb` collection (or run `/maintenance disable` as sudo). |
| `409 Conflict` | Two instances polling the same token | Restart the service; make sure no second deployment of the same repo is running. |
| Group commands answer, **DM commands are dead** (matcher never fires for DMs) | A group-0 handler registered before the music plugins is consuming every private text message. The collection-side `owner_flow_message` quick-action flow used to do exactly that (pyrogram runs the first matching group-0 handler, then stops the group-0 chain) | Check `/selftest` first: `dm_catchall_pass_through: false` (or an error string) means it regressed. The fix raises `ContinuePropagation` for anything the flow does not own (non-owner sender, no pending state, command-looking text). If the symptom ever returns, grep `aoiwaifu/modules/owner.py` for handlers matching `filters.private & filters.text` and apply the same rule. |
| User sees **`⚠️ Something went wrong on my side`** | A command handler raised (Mongo hiccup, bug) — Nyxa's catch-all replies with one line instead of silence | Find `Unhandled exception in …` in the logs with a full traceback; fix the underlying handler path. This replaces the old silent dead-end for every music and collection command. |
| `ChatWriteForbidden` / `ChannelPrivate` | Bot lacks permission in that chat — DM/group reply blocked by Telegram, not by code | Fix permissions; nothing to deploy. |

## Autoplay keeps not playing the next song

Autoplay discovery runs through the same media API as `/play` (since the
scraper-based discovery broke from datacenter IPs). Playback itself is unchanged.
Triage by log line:

| Log line | Meaning | Fix |
|---|---|---|
| `[autoplay] chat=… \| discovery pool after mix: 0 candidates` then `after smart search: 0` | No candidates from API or fallback search — media API down/misconfigured | Check `MEDIA_API_URL`/`MEDIA_API_KEY`; `/selftest` shows nothing about this — watch `track() OK via media API` lines for whether /play itself still resolves |
| `media API /v1/search answered 404; discovery falls back to py_yt` | API has no `/v1/search` route on this deployment | Search falls back to py_yt for the rest of the process; if that also fails autoplay yields nothing (see warning below) |
| `[autoplay] … NOTHING suitable was found …` | End-to-end discovery failure | Autoplay is on but produced no candidate — check media API + outbound network for Render |
| `Autoplay failed for chat …` | Exception in the enqueue path | Read the traceback on this line |
| `autoplay: could not enqueue a suggested track` | DB write failed after a suggestion was picked | Mongo hiccup; check Atlas |

If autoplay is enabled and everything above is green, the next stream_end
event should enqueue and play the suggested track automatically.

## Environment variables that must be right

- `OWNER_ID` — numeric Telegram ID of the owner (e.g. `6265999542`). If empty,
  `SUDOERS` may end up **empty** and maintenance-mode blocks *everyone*
  (the DM blackout). Check this first when *all* commands die in DM.
- `MONGO_DB_URI` — must be reachable from the container. Atlas free tier
  **pauses automatically** — an unreachable Atlas is Mongo-error, and Mongo
  errors make every Mongo-touching command fail or degrade.
- `BOT_TOKEN` — must be the current token; a revoked token = **everything**
  dead with no in-bot error (Telegram API unreachable).
- `STRING_SESSIONS` — assistant sessions; without them, music playback is
  unavailable but the rest of the bot works.
- `YT_COOKIES` — path to cookies for YouTube; without it, some music lookups fail.

## Mongo collections that matter for DMs

- `onoffdb` — `{on_off: 1}` means **maintenance ON** (sudo-only). Delete the
  doc to return to normal.
- `sudoers` — `{sudo: "sudo"}` with the `sudoers` list; the owner is added
  automatically at boot when `OWNER_ID` is set.
- `langdb` / user lang caches — languages fall back to `en` on failure.
- `users` (user_collection) — balances, streaks, claim gates (`last_weekly`,
  `last_daily`). Wallet commands answer with a notice when Mongo is down.

## Failure semantics in one line

Any handler exception is logged with a full traceback (`Nyxa.ErrorSafety`) and
the chat receives `⚠️ Something went wrong on my side — please try again in a
moment.` Silence is never the expected outcome of a command anymore.

## Proof of life: tracing a test /start in the logs

After redeploy, DM the bot `/start` and watch the log stream. A healthy run
prints, in order:

1. `command(): matched 'start' from user <id> in chat <id>` — the multilingual
   filter saw and matched the command. (Nothing here? The message never made
   it into the dispatcher: check the **deploy flipped to Live**, the token,
   and no `409 Conflict` double instance.)
2. `/start received: user=<id> username=@<name> chat=<id> type=<type> args=''`
   — the handler actually entered.
3. `/start: home panel sent to chat <id>` — the reply path completed.

Variants tell you exactly where it stopped:

- `command(): maintenance mode — dropped '/start' from user …` → maintenance is
  ON and the user is not sudo (clear the `{"on_off": 1}` doc in `onoffdb`).
- `dropped sender-less command message in chat …` → the update carried no
  sender (channel post / anonymous admin); correctly ignored.
- `/start received` with no `home panel sent` **and** a
  `Nyxa.ErrorSafety` traceback → the handler threw; the user got the one-line
  apology. Fix the underlying error in the traceback.
- `command(): matched` never appears but the home panel does → impossible;
  if you see odd orderings report them.

The same trace works for group `/start` (`/start received in group: chat=…`)
and for the collection side (`collection /start (/waifu) received: …`).
Every other command gets at least step 1 and, on any failure, a
`Nyxa.ErrorSafety` apology — silence is never the expected end state.

## Smoke test after any deploy or restart

In the bot's DM:

1. `/start` — must answer within a few seconds with the home card (or, worst
   case, a plain-text fallback bubble — never silence).
2. `/me` — profile card.
3. `/weekly` — a claim card or the "wallet unreachable" notice — never silence.
4. `/song believer` — a download card or a lookup error — never silence.
5. In a group: `/play <song>` — voice-chat features require the assistant
   session; group-only by design.

## What CI covers (and what it cannot)

CI (GitHub Actions, on every push/PR):

- `deployment-imports` rehearses the exact import phase (patches + all plugin
  imports, deployed order, no network) — catches import-time crashes.
- Unit tests (581+) — handler/gate logic pins.
- Ruff (F821/F811/F541) — high-signal syntax/name classes.

CI **cannot** see the live environment: Mongo reachability, Atlas pause state,
token validity, Telegram-side blocks, Render rebuild timing. Every outage
that happens with a green CI has a log line in this file's table.

## Source and deployment tracking

- Render deploys the Git branch configured in the service settings. Confirm the
  latest deploy's branch and commit before assuming a PR change is live.
- A pull request being open or merged does not itself prove which revision the
  running Render service has deployed; compare the deploy record with GitHub.

## New Year / Festival rarity replacement

IDs 12 and 13 now represent Divine and Prismatic. No startup migration or
other automatic database conversion is performed: existing New Year and
Festival characters and owned copies retain their old rarity names. They are
legacy records, not automatically available under the new rarity filters or
shop categories, and excluded from automatic spawn. They retain a 600,000-coin
reference value for collection estimates and the existing 10% duplicate resale
rule. Back up MongoDB before any separate conversion of the catalog, owned
copies, escrow, filters or shop snapshots.

Old spawn/claim overrides for the retired names do not transfer to the new
rarities. Defaults are 0.5 weight each; use `/chance` and `/setclaim` with IDs
12 and 13 to configure new overrides.

## Local deployment preflight

The bot owner can privately send `/doctor` to run a read-only check of the
running Nyxa environment. It reports missing or placeholder core settings,
assistant sessions, Python version, FFmpeg and expected deployment files. It
never returns configuration values or sends the report to an AI provider.
It does not inspect arbitrary repositories or scan for exposed secrets, and it
cannot verify credentials, service connectivity, or playback. A clean result
is not a guarantee of a successful deployment. The command requires the
chatbot plugin to be loaded.
