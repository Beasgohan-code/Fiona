# Repository Audit Report

**Audit date:** 2026-11-26<br>
**Branch:** `arena/e3de040b-fiona`<br>
**Status:** Code-level remediation is complete for reviewed findings; supported-runtime CI, live verification of reply-command delivery, and the documented low-priority supply-chain follow-up remain outstanding. The Waifu eval/shell module is enabled only behind an explicit trusted-user allowlist; these commands are not sandboxed. This report records the current worktree.

## Executive summary

The audit covered the repository's localized `/start` message, Python runtime and deployment configuration, dependency pins, CI security checks, subprocess/network entry points, and the current unit-test suite. The existing changes already close the reported SoupSieve and setuptools advisories, remove shell interpolation from updater/restart/YouTube paths, and add regression tests and CI gates.

The unclosed-file warning and unbounded subprocess lifetimes in both `/sh` handlers and the optional external-plugin loader have been fixed. Large eval outputs now use unique temporary files with cleanup on send/delete failures, and the two eval handlers share a bounded, cancellation-safe stdout capture lock. In the merged runtime, Waifu `/eval` and `/sh` are enabled behind `OWNER_ID`, `EXTRA_ADMIN_ID`, and `EVAL_USERS`; the Music SUDOERS developer module remains disabled. The reported ~505 ms `/ping` latency was traced to a synchronous 500 ms psutil CPU sample on the shared event loop; CPU sampling is now non-blocking and timing uses a monotonic clock. GitHub Actions are SHA-pinned. A follow-up hardens `/save` and `/filter` reply-content handling; confirmation that Telegram delivers those commands in the live group is still pending. Other remaining items are supported-runtime CI and the low-priority hash-lock follow-up. The available interpreter is Python 3.11.2, while SoupSieve 4.1.4 requires Python >=3.11.5.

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
Both privileged `/sh` handlers are bounded: the Music `SUDOERS` handler in `music/AoiMusic/plugins/sudo/dev.py` (disabled in the merged runtime) and the Waifu `EVAL` handler in `waifu/aoiwaifu/admin/eval.py` use asynchronous process APIs, enforce a 120-second command timeout, and kill/reap the POSIX process group on timeout or cancellation. Each captured stream is capped at 64 KiB, each request is limited to 10 commands, and long transcripts are capped and sent through temporary files cleaned in `finally`. Regression tests cover timeout, cancellation, child-process cleanup, output caps, and argv execution. The Waifu handler is loaded in the merged bot but only matches `OWNER_ID`, `EXTRA_ADMIN_ID`, and `EVAL_USERS`; see AUD-09 for the accepted process-execution risk.

### AUD-06 — Optional external-plugin install runs during import

**Priority:** Medium · **Status:** Mitigated; opt-in trust risk accepted<br>
When `EXTRA_PLUGINS=true`, `music/AoiMusic/plugins/__init__.py` can clone the configured repository and install its requirements during import. The feature remains disabled by default, and the checkout path is now confined beneath the project root. A missing repository URL disables cloning when no checkout exists; clone/install failures and timeouts disable optional plugins. Clone and install are limited to 120/300 seconds, pip runs via `sys.executable -m pip --no-input`, and stderr is not logged. The deployment import rehearsal now overwrites plugin toggles, bot tokens, and Mongo URIs with inert fixtures before imports, so a caller's shell cannot unexpectedly trigger external-plugin installation or hand the imported clients production credentials. The configured repository and its dependencies still execute third-party code and are not hash-locked; enable only for a trusted source (see AUD-11).

### AUD-07 — Python minimum not locally verifiable

**Priority:** Medium · **Status:** Guarded; CI execution pending<br>
SoupSieve 4.1.4 requires Python >=3.11.5. The Docker build now explicitly checks that floor; CI setup-python steps request the latest matching patch and test/deployment/security jobs assert the floor. README and deployment documentation state the minimum. The sandbox only has Python 3.11.2, so the merged-dependency test/import rehearsal used a temporary environment with the `Requires-Python` check bypassed. The GitHub Actions run must still be confirmed on a supported interpreter before release.

### AUD-08 — Unclosed file in a test

**Priority:** Low · **Status:** Fixed<br>
`tests/test_command_guard.py` used `open(...).read()` without closing the file, causing a `ResourceWarning`. Replaced it with `Path.read_text()`; all 12 focused tests pass with `ResourceWarning` promoted to an error.

### AUD-09 — Admin-only arbitrary code and shell execution

**Priority:** High impact if the authorization boundary is compromised · **Status:** Accepted, documented<br>
The `/eval` handlers use Python `exec`; the `/sh` handlers run administrator-supplied shell commands. The merged bot loads the Waifu handler only behind the explicit user filter built from `OWNER_ID`, `EXTRA_ADMIN_ID`, and `EVAL_USERS`; the Music SUDOERS developer module remains disabled. `EVAL_USERS` does not create staff records or grant regular command powers, but `/eval` and `/sh` are not sandboxed and can call the bot's privileged APIs or access its process resources. Treat every listed account as fully trusted with process-level execution, not as a safely constrained non-admin. Narrow Bandit suppressions now document the intended `exec` sites. Maintain strict owner-ID and allowlist configuration.

### AUD-10 — Public health listener and self-ping URL

**Priority:** Medium · **Status:** Accepted, documented<br>
The health server defaults to `0.0.0.0` so Render/container probes can reach it. The optional self-ping URL is sourced from operator environment and is restricted to absolute HTTP(S) URLs before `urlopen`. These are required deployment behaviors; keep the target/operator configuration trusted. Narrow Bandit suppressions explain the bind and validated URL.

### AUD-11 — Dependency and CI supply-chain reproducibility

**Priority:** Low · **Status:** Partially fixed; hash-lock remains a follow-up<br>
GitHub Actions now use verified immutable SHAs for checkout v4.2.2 and setup-python v5.6.0. Direct application dependencies are pinned, but transitive dependencies are not locked with hashes; `pip-audit` warns that a hashed lock improves repeatability. The current audit gate checks resolved advisories, but builds may resolve different transitive versions over time. Consider a generated hash-locked constraints/requirements file as a separate dependency-management change.

### AUD-12 — Localization structure and secrets scan

**Priority:** Informational · **Status:** Passed<br>
All 25 locale YAML files parse; the `/start` value keeps one `{0}` bot-name placeholder, the required section markers/divider, and balanced tested HTML tags. The tracked-source credential-pattern scan produced only false positives in Swahili text and test fixtures; no live credential was identified.

### AUD-13 — Reply-based notes/filter content handling

**Priority:** Low · **Status:** App-side handling hardened; live delivery unverified<br>
The `/save` and `/filter` handlers already accept replies, but inline extraction assumed text updates and saved user content was sent with the client's default markup parser. Reply extraction now supports text or captions, including caption commands; arbitrary saved content is sent with parsing disabled; media-send failures fall back to accompanying text and are logged. Management-response failures are logged and retried as plain-text non-replies. Seven focused tests cover reply text, captions, inline precedence, media, literal HTML characters, and that fallback. This does not prove Telegram delivered the original command update: if the bot remains silent in the live group, verify bot privacy/admin settings and test `/filter@BotUsername keyword`.

### AUD-14 — Eval output races and incomplete cleanup

**Priority:** Medium · **Status:** Fixed; trusted execution remains an accepted risk<br>
Both eval handlers previously wrote long responses to the same `output.txt` and redirected process-global `sys.stdout`/`sys.stderr` across an `await`. They now use unique private temporary files removed in `finally` even when sending or deleting the source message fails. Output capture is centralized in `fiona_shared.eval_capture`, so both packages share one lock; captured output is capped at 64 KiB, and the original streams are restored on exceptions and cancellation. Regression tests cover concurrent captures, cancellation, truncation, unique paths, and cleanup after send/delete failures. `EVAL_USERS` configures extra Waifu `/eval` and `/sh` accounts without adding sudo records, but those commands still provide arbitrary process-level execution (AUD-09).

### AUD-15 — Blocking CPU measurement inflates `/ping` latency

**Priority:** Medium · **Status:** Fixed<br>
The `/ping` handler's status collection synchronously called `psutil.cpu_percent(interval=0.5)`, blocking the shared event loop for 500 ms. That directly matches the user's reported ~505 ms latency while cbgram latency was ~4.8 ms. CPU sampling now uses the non-blocking `interval=None` pattern seen in the supplied Videl1 `core/sysinfo.py`, and elapsed time uses `time.perf_counter()` instead of wall-clock `.microseconds` (which wrapped each second). The first non-blocking CPU sample may be `0.0`; later readings are measured since the previous sample. Focused tests pin the non-blocking call and monotonic timer.

### AUD-16 — Group-admin command scope hides shared group commands

**Priority:** Medium · **Status:** Fixed<br>
Telegram applies `AllChatAdministrators` ahead of `AllGroupChats`. The merged bot previously installed a moderation-only admin scope, so a group administrator's BotFather menu hid the ordinary group commands such as `/play`, `/harem`, and `/help`. The admin scope now includes the complete group command menu plus the highest-use moderation actions, staying within Telegram's 100-command limit. The complete admin command catalog remains separate; regression tests ensure scope coverage and command registration.

## Validation evidence

- Current full unit suite: **828 tests run, 817 passed, 11 skipped**, with `ResourceWarning` promoted to an error (Python 3.11.2). This includes media-downloader isolation, progress, cancellation, and cleanup tests; chatbot opt-in, privacy, response-size, and Telegram-length tests; collection-value calculations, malformed-record handling, formatting safety, and owner-scoped quick-summary coverage; and regressions for import-rehearsal environment isolation and group-admin command menus. The temporary helper path provides PyYAML and Ruff, not the complete merged runtime; this is regression coverage, not supported-runtime dependency installation proof. SoupSieve 4.1.4 requires Python >=3.11.5.
- The deployment import rehearsal passed earlier in the audit. After enabling the allowlisted Waifu eval module, a rerun was attempted but could not start because this sandbox does not have Pyrogram or the full merged dependencies installed; rerun it in CI/a fully provisioned environment before release.
- Focused eval-output suite: **5 passed**, covering allowlist wiring, shared capture/cancellation, truncation, component import paths, and temporary-file cleanup on send/delete failure. System-stats latency suite: **2 passed**, pinning non-blocking CPU sampling and monotonic ping timing. Process-safety suite: **17 passed**, including both `/sh` handlers' timeout/cancellation, child-process cleanup, output-cap, and argv cases. Notes/filter reply-content suite: **7 passed**. Focused command-guard suite: **12 passed** with `ResourceWarning` promoted to an error.
- Ruff, bytecode compilation, locale YAML, CI workflow YAML, Python-floor guard assertions, and `git diff --check`: passed.
- Bandit medium/high gate (`bandit -r -ll -ii`): passed. The raw medium findings are narrowly suppressed only for the documented public health bind, validated self-ping URL, and privileged eval functions; the Chromium `/tmp` finding was removed by using private temp storage. Low-severity Bandit notices remain outside the CI threshold.
- `pip-audit --local` on the patched temporary environment: no known vulnerabilities. Pinned direct requirements scanned with `--no-deps --disable-pip`: no known vulnerabilities. CI is configured to run the full resolver audit; that supported-runtime job has not run in this local sandbox.

## Remediation order

1. **Complete:** fixed AUD-08 and verified its focused test with `ResourceWarning` treated as an error.
2. **Complete:** bounded AUD-05 and added timeout/cancellation regression coverage.
3. **Complete:** bounded and fail-closed AUD-06; documented that the configured third-party plugin repository remains a trust boundary.
4. **Complete locally:** full tests/security checks pass; **pending:** confirm the GitHub Actions install/audit jobs on Python >=3.11.5 for AUD-07.
5. Keep AUD-09 and AUD-10 as accepted deployment/admin capabilities; decide separately whether to add the AUD-11 hash-locked dependency file.
6. **Complete locally:** harden and test AUD-13 reply-content handling; **pending:** confirm Telegram delivers the reply command in the live group.
7. **Complete locally:** fix AUD-14 temp-file races and global-stream restoration, and gate Waifu eval/shell behind the explicit allowlist; **pending:** rerun the merged import rehearsal with full dependencies and preserve the accepted process-execution risk boundary.
8. **Complete:** remove the synchronous half-second CPU sample from the `/ping` event-loop path (AUD-15); validate the real deployed latency after release.
