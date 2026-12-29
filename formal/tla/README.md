# Formal TLA+ Specifications

This directory contains executable TLA+ models for ThinkiPlex's highest-risk
stateful workflows: download resume / tracking-manifest durability / ephemeral
`.env` secret custody, and Plex media sync / atomic staging / metadata rewrite.
Local PHP runs use the staged directory as both cwd and TARGET_DIR and pass
credentials in the child environment. The model also retains a separate
branch for the private dotenv writer. A failed staging attempt starts no PHP
process and leaves both manifests available for retry.

## Conventions

- Every `<Spec>.tla` file has a matching `<Spec>.cfg` file with the same stem.
- Specs extend only standard TLA+ modules (`Naturals`, `FiniteSets`) so they run
  identically under pinned `tla2tools.jar` `v1.7.4` in CI and local TLC builds.
- Deadlock checking stays enabled by default; valid terminal states use an
  explicit `Terminated` stutter action.
- Each spec declares `\* @covers: <repo-relative-path>` header comments and
  inline `\* <repo-relative-path>:<line>` action anchors. In-repo specs omit
  `\* @sync-commit:` so `check_spec_drift.py` tracks each spec's git
  last-modified commit automatically (and uses `--pr-base` on pull requests).

## Running Locally

Both `check_spec_drift.py` and `run_tlc.py` use only the Python standard
library. `run_tlc.py` copies specs into a temporary directory so TLC never
leaves `states/` or `*_TTrace_*.tla` files in the working tree.

```bash
# Strict drift and source-anchor check (full history)
python3 formal/tla/check_spec_drift.py --repo . --strict --format text

# Strict drift check scoped to a pull-request branch against origin/main
python3 formal/tla/check_spec_drift.py --repo . --strict --pr-base origin/main --format text

# Exhaustive TLC model check with coverage and zero-dead-action enforcement
python3 formal/tla/run_tlc.py --workers 1 --coverage 1 --fail-on-dead-actions
```

## Specification Inventory

| Spec | Config | Covered Implementation | Key Invariants |
| :--- | :--- | :--- | :--- |
| `DownloadResumeTrackingLifecycle.tla` | `DownloadResumeTrackingLifecycle.cfg` | `thinkiplex/downloader/php_wrapper.py`, `thinkiplex/utils/dotenv_writer.py` | `TypeOK`, `DurableManifestNeverCorrupted`, `DurableTrackingNeverRegresses`, `UncorruptedResumeProgressPreserved`, `DoneCommitsAllUncorruptedTracking`, `NoDownloadedMediaLost`, `NoStaleSecretEnvAtRest`, `NoStrayTrackTmpAtRest` |
| `PlexMediaSyncLifecycle.tla` | `PlexMediaSyncLifecycle.cfg` | `thinkiplex/organizer/audio.py`, `thinkiplex/organizer/media.py`, `thinkiplex/organizer/main.py` | `TypeOK`, `TargetAlwaysValidOrAbsent`, `CompletedRunMatchesSource`, `NoActiveStagedTempAtRest`, `StrayTempNeverSatisfiesFreshness` |
