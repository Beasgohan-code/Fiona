# Repository Audit Report

**Audit date:** 2026-11-26<br>
**Branch:** `arena/e3de040b-fiona`<br>
**Status:** Remediations and hash-locked dependency inputs are implemented and verified by GitHub Actions run [48725999564](https://github.com/Beasgohan-code/Fiona/actions/runs/48725999564), including Python 3.11/3.12 tests and the deployment-import rehearsal. Local Python 3.11.2 remains below the supported 3.11.5 floor. Live Telegram delivery remains a staging-operator check. Waifu eval/shell is now enabled for the owner only and is not sandboxed. This report records the current branch.

> **Later change:** By owner request, `/eval` and `/sh` are now enabled for
> `OWNER_ID` only, with explicit `/` prefixes. The earlier opt-in/allowlist
> descriptions below are historical and no longer describe current behavior.
> These commands are not sandboxed and can access secrets and host resources.

## Executive summary

The audit covered the repository's localized `/start` message, Python runtime and deployment configuration, dependency pins, CI security checks, subprocess/network entry points, and the current unit-test suite. The existing changes already close the reported SoupSieve and setuptools advisories, remove shell interpolation from updater/restart/YouTube paths, and add regression tests and CI gates.

The unclosed-file warning and unbounded subprocess lifetimes in both `/sh` handlers and the optional external-plugin loader have been fixed. Large eval outputs use unique temporary files and bounded, cancellation-safe capture. In the merged runtime, Waifu `/eval` and `/sh` are disabled unless `ENABLE_TRUSTED_EXECUTION=true`; enabling them also requires the `OWNER_ID`, `EXTRA_ADMIN_ID`, and `EVAL_USERS` trusted-user boundary. The Music SUDOERS developer module remains disabled. `/ping` CPU sampling is non-blocking and timing is monotonic. Runtime, test, and CI-tool dependency locks pin transitive artifacts with hashes; Docker, CI import rehearsal, audit, tests, and security tooling use their corresponding locks. Self-pinging defaults on when a Render or operator-supplied public URL is present, unless explicitly disabled. The supported-runtime CI and import rehearsal now pass; `/save` and `/filter` delivery still needs live staging verification (see `docs/LIVE_TELEGRAM_CHECKLIST.md`). The local interpreter is Python 3.11.2, below the declared Python >=3.11.5 floor, so local execution cannot independently verify deployment compatibility.

## Scope and method

- Reviewed tracked Python sources in `music/`, `waifu/`, `scripts/`, and repository-root scripts, plus `requirements/`, Docker/Render configuration, CI, and all locale YAML files.
- Searched for subprocess/shell execution, dynamic `exec`/`eval`, network clients, common credential patterns, and weak hash usage; manually inspected high-risk and Bandit-reported paths.
- Ran Bandit at medium/high severity, Ruff, `compileall`, locale/workflow YAML parsing, the unittest suite, and dependency audits. Detailed results and limitations are below.
- This is a repository-level static/reliability audit, not a production penetration test. It does not exercise live Telegram, MongoDB, Heroku, media hosts, or third-party plugin repositories.

## Findings and remediation status

### AUD-01 — Vulnerable SoupSieve pin

**Priority:** High · **Status:** Fixed<br>
The resolved `soupsieve==2.10` was reported by `pip-audit` with CVE-2026-126190, CVE-2026-126193, and CVE-2026-126191. `requirements/merged.txt` now pins `soupsieve==4.1.4`, the patched release. PyPI metadata for 4.1.4 requires Python >=3.11.5; see AUD-07.

### AUD-02 — Vulnerable base-environment setuptools

**Priority:** Medium · **Status:** Fixed<br>
The audit environment contained setuptools 66.1.1, reported with PYSEC-2025-49, PYSEC-2026-1918, PYSEC-2026-3447, and GHSA-xmj3-9gf7-h52w. The merged requirements now pin setuptools 84.1.0. A local audit of the patched environment reported no known vulnerabilities.

### AUD-03 — Shell interpolation in updater, restart, deployment, and playlist paths

**Priority:** High · **Status:** Fixed<br>
The updater/restart/deployment helpers and YouTube playlist/mix subprocesses previously formed shell commands from configuration or URLs. They now use argv-based subprocess APIs, validate branch/app names, use fast-forward-only pulls, scope Git authentication through the child environment, and clean up timed-out/cancelled processes. Regression tests cover argument boundaries and unsafe values.

### AUD-04 — Thumbnail cache hash and Chromium temporary storage/process cleanup

**Priority:** Medium · **Status:** Fixed<br>
Thumbnail cache identifiers now use SHA-256. Chromium CLI rendering uses a private temporary profile directory for `HOME` and `TMPDIR`; its process is killed and reaped after timeout or cancellation, and temporary files are removed. A cancellation-cleanup regression test passes.

### AUD-05 — Unbounded privileged `/sh` subprocesses

**Priority:** Medium · **Status:** Fixed<br>
Both privileged `/sh` handlers are bounded: the Music `SUDOERS` handler in `music/AoiMusic/plugins/sudo/dev.py` (disabled in the merged runtime) and the Waifu `EVAL` handler in `waifu/aoiwaifu/admin/eval.py` use asynchronous process APIs, enforce a 120-second command timeout, and kill/reap the POSIX process group on timeout or cancellation. Each captured stream is capped at 64 KiB, each request is limited to 10 commands, and long transcripts are capped and sent through temporary files cleaned in `finally`. Regression tests cover timeout, cancellation, child-process cleanup, output caps, and argv execution. The Waifu handlers additionally require `ENABLE_TRUSTED_EXECUTION=true` and the `OWNER_ID`/`EXTRA_ADMIN_ID`/`EVAL_USERS` allowlist; see AUD-09 for the residual risk when an operator enables them.

### AUD-06 — Optional external-plugin install runs during import

**Priority:** Medium · **Status:** Mitigated; opt-in trust risk accepted<br>
When `EXTRA_PLUGINS=true`, `music/AoiMusic/plugins/__init__.py` can clone the configured repository and install its requirements during import. The feature remains disabled by default, and the checkout path is now confined beneath the project root. A missing repository URL disables cloning when no checkout exists; clone/install failures and timeouts disable optional plugins. Clone and install are limited to 120/300 seconds, pip runs via `sys.executable -m pip --no-input`, and stderr is not logged. The deployment import rehearsal now overwrites plugin toggles, bot tokens, and Mongo URIs with inert fixtures before imports, so a caller's shell cannot unexpectedly trigger external-plugin installation or hand the imported clients production credentials. The configured repository and its dependencies still execute third-party code and are not hash-locked; enable only for a trusted source (see AUD-11).

### AUD-07 — Python minimum and deployment-import rehearsal

**Priority:** Medium · **Status:** Verified on supported CI runtimes<br>
SoupSieve 4.1.4 requires Python >=3.11.5. The Docker build asserts that floor; CI requests the latest Python 3.11 patch plus Python 3.12 and asserts the floor in test, deployment-import, and security jobs. Run [48725999564](https://github.com/Beasgohan-code/Fiona/actions/runs/48725999564) passes both test jobs and the deployment import rehearsal with the complete hash-locked runtime set; the rehearsal also asserts trusted execution stays disabled. This sandbox only has Python 3.11.2, so local tests do not replace that supported-runtime evidence.

### AUD-08 — Unclosed file in a test

**Priority:** Low · **Status:** Fixed<br>
`tests/test_command_guard.py` used `open(...).read()` without closing the file, causing a `ResourceWarning`. Replaced it with `Path.read_text()`; all 12 focused tests pass with `ResourceWarning` promoted to an error.

### AUD-09 — Admin-only arbitrary code and shell execution

**Priority:** High impact if the authorization boundary is compromised · **Status:** Mitigated by default-off gate; residual risk documented<br>
The `/eval` handlers use Python `exec`; the `/sh` handlers run administrator-supplied shell commands. In the merged bot, both Waifu handlers are disabled unless `ENABLE_TRUSTED_EXECUTION=true`; when enabled, they are restricted to `OWNER_ID`, `EXTRA_ADMIN_ID`, and `EVAL_USERS`. The Music SUDOERS developer module remains disabled. The environment variable is off by default, and the import rehearsal forces it off. This is a deliberate, visible opt-in—not a sandbox: enabled commands can call privileged bot APIs and access process resources. Treat every allowed ID as fully trusted with process-level execution. Narrow Bandit suppressions document the intended `exec` sites. Keep the gate disabled unless an operator explicitly accepts this risk.

### AUD-10 — Public health listener and self-ping URL

**Priority:** Medium · **Status:** Defaults hardened; public bind is intentional<br>
The health listener binds to `0.0.0.0` so Render/container probes can reach it; `/health` is readiness and `/live` is liveness. As a best-effort guard against idle spin-down, self-pinging defaults on when `RENDER_EXTERNAL_URL` or `KEEP_ALIVE_PING_URL` is present, unless `KEEP_ALIVE_SELF_PING` explicitly disables it. The example and Render Blueprint enable it explicitly. Targets must be absolute HTTP(S), have a valid host/port, contain no whitespace/control characters or embedded credentials, and are reduced to the liveness path. The configured host remains operator-controlled (there is no DNS/IP allowlist), so only enable it with a trusted target. Self-ping does not replace an always-on hosting plan. Shutdown logs now include the pre-cleanup readiness, heartbeat age, unhealthy components, and self-ping failure count as health context; this does not identify who sent SIGTERM. Narrow Bandit suppressions explain the public bind and validated URL.

### AUD-11 — Dependency and CI supply-chain reproducibility

**Priority:** Low · **Status:** Hash-locked and CI-verified<br>
GitHub Actions use verified immutable SHAs for checkout v7.0.1 and setup-python v7.1.0; both use Node 24, avoiding the deprecation warning observed with the older pinned actions. `requirements/merged.txt` is the direct runtime input and `requirements/merged.lock.txt` pins the universal resolved Python set—including transitive dependencies and pip—with hashes. Docker, the deployment-import rehearsal, and `pip-audit` consume this lock. Test dependencies and the Ruff/Bandit/pip-audit toolchain have separate generated hash locks, installed with `--require-hashes` in CI. Run [48725999564](https://github.com/Beasgohan-code/Fiona/actions/runs/48725999564) passes hash-locked installation, Ruff, and the full dependency audit. `requirements/README.md` records lock regeneration commands. Residual supply-chain inputs are the rolling Python Docker base image, OS packages installed with `apt`, and explicitly opt-in third-party plugin code; none are covered by the Python locks.

### AUD-12 — Localization structure and secrets scan

**Priority:** Informational · **Status:** Passed<br>
All 25 locale YAML files parse; the `/start` value keeps one `{0}` bot-name placeholder, the required section markers/divider, and balanced tested HTML tags. The tracked-source credential-pattern scan produced only false positives in Swahili text and test fixtures; no live credential was identified.

### AUD-13 — Reply-based notes/filter content handling

**Priority:** Low · **Status:** App-side handling hardened; live delivery unverified<br>
The `/save` and `/filter` handlers already accept replies, but inline extraction assumed text updates and saved user content was sent with the client's default markup parser. Reply extraction now supports text or captions, including caption commands; arbitrary saved content is sent with parsing disabled; media-send failures fall back to accompanying text and are logged. Management-response failures are logged and retried as plain-text non-replies. Seven focused tests cover reply text, captions, inline precedence, media, literal HTML characters, and that fallback. Unit tests cannot establish that Telegram delivered an update, bot permissions/privacy settings are correct, or MongoDB persisted a live record. No live Telegram call was made. An operator should run the private staging checklist in `docs/LIVE_TELEGRAM_CHECKLIST.md`, including an explicitly addressed `/filter@BotUsername keyword` probe if normal commands are not received.

### AUD-14 — Eval output races and incomplete cleanup

**Priority:** Medium · **Status:** Fixed; trusted execution remains an accepted risk<br>
Both eval handlers previously wrote long responses to the same `output.txt` and redirected process-global `sys.stdout`/`sys.stderr` across an `await`. They now use unique private temporary files removed in `finally` even when sending or deleting the source message fails. Output capture is centralized in `fiona_shared.eval_capture`, so both packages share one lock; captured output is capped at 64 KiB, and the original streams are restored on exceptions and cancellation. Regression tests cover concurrent captures, cancellation, truncation, unique paths, and cleanup after send/delete failures. Waifu `/eval` and `/sh` now also require `ENABLE_TRUSTED_EXECUTION=true` (off by default) in addition to the explicit ID allowlist; enabling them still grants process-level execution (AUD-09).

### AUD-15 — Blocking CPU measurement inflates `/ping` latency

**Priority:** Medium · **Status:** Fixed<br>
The `/ping` handler's status collection synchronously called `psutil.cpu_percent(interval=0.5)`, blocking the shared event loop for 500 ms. That directly matches the user's reported ~505 ms latency while cbgram latency was ~4.8 ms. CPU sampling now uses the non-blocking `interval=None` pattern seen in the supplied Videl1 `core/sysinfo.py`, and elapsed time uses `time.perf_counter()` instead of wall-clock `.microseconds` (which wrapped each second). The first non-blocking CPU sample may be `0.0`; later readings are measured since the previous sample. Focused tests pin the non-blocking call and monotonic timer.

### AUD-16 — Group-admin command scope hides shared group commands

**Priority:** Medium · **Status:** Fixed<br>
Telegram applies `AllChatAdministrators` ahead of `AllGroupChats`. The merged bot previously installed a moderation-only admin scope, so a group administrator's BotFather menu hid the ordinary group commands such as `/play`, `/harem`, and `/help`. The admin scope now includes the complete group command menu plus the highest-use moderation actions, staying within Telegram's 100-command limit. The complete admin command catalog remains separate; regression tests ensure scope coverage and command registration.

### AUD-17 — Plugin transient state growth and queue-panel collisions

**Priority:** Medium · **Status:** Fixed for the audited hotspots; broader plugin review remains in progress<br>
At the time of this audit, the arcade, wordgame, and wordseek plugins used bounded TTL caches and fixed lock stripes; wordgame score rows are capped globally rather than hiding an unbounded per-chat user dictionary inside a bounded outer cache. Music queue refresh state is keyed by chat, track, and message (so the same video in two chats cannot cancel the other chat's panel timer) and expires. Music markup, call-presence, mute, and auto-leave schedules have explicit size/TTL limits. Regression tests cover capacity, expiry policy, panel-key isolation, and the callback paths.

### AUD-18 — Blocking quota lookup and worker-thread progress edits

**Priority:** Medium · **Status:** Fixed<br>
The SUDOERS Heroku quota command performed `heroku3` and `requests` network calls synchronously inside an async handler. It now performs the bounded (5-second connect / 15-second read) request in a worker thread, closes the response, validates the returned quota shape, and returns a controlled status on failure. Speedtest progress emitted from a worker now uses `loop.call_soon_threadsafe` and tracked tasks before touching Pyrogram; fire-and-forget play/seeker/cleanmode/autoleave tasks also use the shared task tracker. Tests exercise the event-loop handoff and network timeout/cleanup contract.

### AUD-19 — Harem rarity filtering on native video captions

**Priority:** Medium · **Status:** Fixed<br>
The rarity picker and the filtered collection page previously went through the generic rich-panel editor even when the current panel was a native video or other captioned media message. Harem edits now detect media and start with the dedicated native caption editor; text/Richgram panels retain the existing edit path. The picker, selection, empty-result, page, and error updates all share that media-aware route. Unit tests cover video-caption routing and keep ordinary text panels on the shared renderer; live Telegram delivery remains an operator verification.

### AUD-20 — Unbounded moderation duration parsing

**Priority:** Low · **Status:** Fixed<br>
The shared `/tban`, `/tmute`, and timed flood-mode parser could let huge user-provided durations raise during integer/timedelta conversion, and its 35-second minimum was displayed as the shorter requested value. It now bounds input parsing, rejects durations above 366 days, catches invalid/overflowing values, and reports the actual enforced minimum. Regression tests cover normal, subminimum, malformed, and pathological values.

## Validation evidence

- Clean test-only environment installed exclusively from `requirements/test.lock.txt` (PyYAML and Pillow): **877 tests run, 869 passed, 8 skipped**. `ResourceWarning` was promoted to an error. This ran on Python 3.11.2, below the declared >=3.11.5 floor; it validates unit behavior and the test lock, not deployment compatibility.
- The prior GitHub run `48723980434` failed both Python 3.11 and 3.12 unit-test jobs; detailed logs were unavailable. A dependency-free clean run reproduced a missing-PyYAML import, making the test-dependency gap a plausible cause, but the exact old failure is unconfirmed. The new workflow explicitly installs hash-locked PyYAML and Pillow; the supported-runtime rerun now passes.
- GitHub Actions run [48725999564](https://github.com/Beasgohan-code/Fiona/actions/runs/48725999564) passed all five jobs: unit tests on Python 3.11 and 3.12, deployment import rehearsal with the runtime lock and default-off execution assertion, Ruff, and Bandit plus the full hash-locked `pip-audit`. The CI actions were also upgraded to SHA-pinned Node 24 releases.
- Focused eval-output suite: **5 passed**, covering the fail-closed execution gate, shared capture/cancellation, truncation, component import paths, and temporary-file cleanup. Health suite: **12 passed**, including self-ping defaults and invalid-target rejection. System-stats latency suite: **2 passed**. Process-safety suite: **17 passed**. Notes/filter reply-content suite: **7 passed**. Command-guard suite: **12 passed** with `ResourceWarning` treated as an error.
- Ruff, bytecode compilation, all 66 tracked YAML files, and `git diff --check`: passed locally. The hash-locked CI tool environment also passed Ruff and the Bandit medium/high gate locally. The runtime lock's package hashes were generated with uv 0.13.14.
- Latest current-branch validation after AUD-17 through AUD-20: **949 tests passed, 11 skipped**; full Ruff and `compileall` passed; Render/workflow YAML parsing and `git diff --check` passed. Tests ran on this sandbox's Python 3.11.2, below the declared >=3.11.5 floor; the earlier supported-runtime CI evidence remains the deployment-compatibility check.
- No live Telegram or production database calls were made. The real reply-command delivery and video-caption interaction still need operator-run staging verification documented in `docs/LIVE_TELEGRAM_CHECKLIST.md`.

## Remediation order

1. **Complete:** close the test file/resource warning (AUD-08), bound privileged subprocesses (AUD-05), and contain optional plugin import/install failures (AUD-06).
2. **Complete and CI-verified:** install unit-test, runtime, and CI-tool dependencies from separate hash-locked files; supported Python 3.11/3.12 tests, deployment imports, Ruff, and security audit all pass (AUD-07/AUD-11).
3. **Complete in code:** keep Waifu arbitrary execution default-off; self-ping is enabled by default for a configured public URL as a best-effort guard. Document the remaining trusted-admin and operator-configured-target boundaries (AUD-09/AUD-10).
4. **Complete in code:** harden `/save`/`/filter` content handling and add an actionable staging checklist; **pending operator verification:** confirm actual Telegram delivery and persistence (AUD-13).
5. **Complete and CI-verified:** fix eval output races and restore process streams safely; import rehearsal asserts the default-off gate (AUD-14).
6. **Complete:** remove the synchronous half-second CPU sample from `/ping` (AUD-15) and expose the full group command menu to group administrators (AUD-16); verify deployed latency after release.
7. **In progress:** continue the plugin-by-plugin reliability review. The current pass fixes bounded transient state, tracked tasks, thread-safe progress updates, timed moderation input, Heroku quota I/O, and harem video-caption edits (AUD-17 through AUD-20); it is not a claim that all 81 plugin modules have received a complete manual review.
