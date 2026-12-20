---
name: verify-thinkiplex-formal
description: >-
  Verify ThinkiPlex formal TLA+ models and source-code sync whenever changing
  thinkiplex/downloader/php_wrapper.py, thinkiplex/utils/dotenv_writer.py,
  thinkiplex/organizer/audio.py, thinkiplex/organizer/media.py, or any file
  under formal/tla/. Runs strict anchor/drift checks and TLC model checking
  with zero dead actions.
---

# Verify ThinkiPlex Formal Models

Use this skill before finishing any change that touches a file covered by the
executable TLA+ specifications under `formal/tla/`, or any edit to the specs
themselves.

## Why TLA+ and TLC

ThinkiPlex's two highest-risk stateful boundaries involve multi-step disk
staging, retries after partial subprocess failure, corrupt manifest recovery,
ephemeral secret `.env` cleanup, and atomic media swaps where unit tests rarely
exercise every crash or retry interleaving. Bounded TLC model checking explores
every reachable state within explicit finite bounds in under one second, both
locally via `formal/tla/run_tlc.py` and in `.github/workflows/ci.yml` against
SHA-256-pinned `tla2tools.jar` `v1.8.0`
(`b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7`).

## Coverage Map

### 1. Download Resume, Tracking Manifest, and Ephemeral `.env` Custody

- **Guarded promise:** Retries never clobber partial PHP download progress,
  corrupt staging manifests never overwrite durable tracking history, downloaded
  media is never deleted before commit succeeds, and ephemeral `0600` `.env`
  secret files are written atomically and removed on exit.
- **Harm if broken:** Lost resume history, corrupted `.download_tracking`,
  deleted downloaded media, or plaintext Thinkific cookies left at rest or
  exposed with loose permissions.

| Spec | Covered Files | Invariants | Explicit Bounds |
| :--- | :--- | :--- | :--- |
| `formal/tla/DownloadResumeTrackingLifecycle.tla` / `.cfg` | `thinkiplex/downloader/php_wrapper.py`, `thinkiplex/utils/dotenv_writer.py` | `TypeOK`, `DurableManifestNeverCorrupted`, `DurableTrackingNeverRegresses`, `UncorruptedResumeProgressPreserved`, `DoneCommitsAllUncorruptedTracking`, `NoDownloadedMediaLost`, `NoStaleSecretEnvAtRest`, `NoStrayTrackTmpAtRest` | `Items = {"L1", "L2"}`, `MaxRuns = 2`, `faultsLeft` in `0..1` |

### 2. Plex Media Sync and Atomic Metadata Rewrite

- **Guarded promise:** Updated source videos are never skipped by directory
  file counts, `ffmpeg` never writes directly to a live Plex target path, empty
  or failed outputs never replace existing valid media, and stray temp files
  never count as synced episodes.
- **Harm if broken:** Silently stale Plex libraries after course updates,
  truncated or corrupted media files, or overwritten valid episodes on tool
  failure.

| Spec | Covered Files | Invariants | Explicit Bounds |
| :--- | :--- | :--- | :--- |
| `formal/tla/PlexMediaSyncLifecycle.tla` / `.cfg` | `thinkiplex/organizer/audio.py`, `thinkiplex/organizer/media.py` | `TypeOK`, `TargetAlwaysValidOrAbsent`, `CompletedRunMatchesSource`, `NoActiveStagedTempAtRest`, `StrayTempNeverSatisfiesFreshness` | `MaxRuns = 2`, `faultsLeft` in `0..1`, `sourceVer` in `{"v1", "v2"}` |

## Assumptions and Exclusions

- **Unmaskable `SIGKILL` during PHP execution:** `DownloadResumeTrackingLifecycle`
  models handled PHP errors and corrupt staging tracking writes, while `SIGKILL`
  of the Python wrapper itself before `finally:` cleanup runs is outside the
  model (an ephemeral `0600` `.env` could remain until the next run).
- **External PHP subprocess internals:** Internal PHP cURL retries, Wistia
  redirects, and non-atomic writes inside the upstream PHP scripts are modeled
  at the subprocess boundary (`PhpDownloadItem`, `PhpFailKeepPartial`,
  `PhpFailCorruptStageTracking`, `PhpSucceedWithCorruptStageTracking`).
- **Filesystem semantics:** `os.replace` on sibling files in the same directory
  is modeled as atomic on POSIX filesystems; cross-filesystem moves and
  concurrent external writers ignoring ThinkiPlex are outside the model.
- **Sync policy:** In-repo specs omit `\* @sync-commit:` so
  `formal/tla/check_spec_drift.py` tracks each spec's git last-modified commit
  automatically on `main` and evaluates PR diffs with `--pr-base`.

## Verification Commands

Run all commands from the repository root.

### 1. Check Source Anchors and Spec Drift (Strict)

Full-history check (matches scheduled or manual CI runs):

```bash
python3 formal/tla/check_spec_drift.py --repo . --strict --format text
```

Pull-request check against `origin/main` (matches PR CI):

```bash
python3 formal/tla/check_spec_drift.py --repo . --strict --pr-base origin/main --format text
```

### 2. Run Exhaustive TLC Model Checking With Coverage

```bash
python3 formal/tla/run_tlc.py --workers 1 --coverage 1 --fail-on-dead-actions
```

To verify against the pinned CI `tla2tools.jar` `v1.8.0` digest explicitly:

```bash
python3 formal/tla/run_tlc.py --jar /path/to/tla2tools.jar --expected-sha256 b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7 --workers 1 --coverage 1 --fail-on-dead-actions
```

## Reading the Verdict: Real Code Bug vs. Modeling Error

- **`check_spec_drift.py`:**
  - Exit `0`: every spec is `in_sync` with valid `@covers` and `path:line`
    anchors.
  - Exit `2`: at least one spec is `stale`, has `broken_anchors`, or is
    `unanchored`. Re-run with `--format json` to inspect exact lines and
    changed files.
  - Exit `1`: invalid CLI arguments or git error (confirm `fetch-depth: 0` is
    present).
- **`run_tlc.py`:**
  - Exit `0`: every spec printed TLC's completion banner, satisfied all
    invariants, had zero deadlocks, and exercised every action (`dead=0`).
  - Exit `1`: invariant violation, deadlock, dead action (`0` total hits),
    timeout, or missing completion/coverage output.
  - Exit `2`: missing `java` or `tla2tools.jar`, SHA-256 mismatch, or unpaired
    `.tla`/`.cfg`.
- **Separating product bugs from modeling drift:**
  1. Map each action in the TLC counterexample back to its inline
     `\* thinkiplex/...:<line>` anchor and read the real Python code.
  2. If the real code allows that transition sequence, treat it as a real code
     bug and fix the implementation with a regression test. Never weaken an
     invariant to hide a failing trace.
  3. If an intentional code change added a guard or shifted line numbers, update
     the spec and its anchors to match the code, then re-run both commands.
  4. If an action reports `0` executions (dead action), determine whether a
     guard became unsatisfiable or the code path was intentionally removed.

## Inspecting State Graphs and Counterexamples

To compile a Mermaid statechart from TLC's reachable state graph or inspect
shortest counterexample paths visually, invoke the `statechart` skill by name.

## Advancing Sync State After Future Changes

Update a `.tla` spec (which advances its git last-modified sync baseline when
merged) only after verifying every modeled action, guard, atomicity boundary,
and `path:line` anchor matches the changed code and both strict drift checking
and TLC coverage pass with zero dead actions.
