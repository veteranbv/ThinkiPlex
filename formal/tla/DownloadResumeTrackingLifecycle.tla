---- MODULE DownloadResumeTrackingLifecycle ----
\* @covers: thinkiplex/downloader/php_wrapper.py
\* @covers: thinkiplex/utils/dotenv_writer.py
\*
\* Models PHPDownloader.download_course, check_for_updates, _run_local, _stage_resume_tracking,
\* _move_downloaded_course, sync_tracking_file, atomic_write_json, and
\* write_php_env_file across retries, partial PHP failures, corrupt staging
\* manifests, copy failures, and mid-write crashes.
EXTENDS Naturals, FiniteSets

CONSTANTS Items, MaxRuns

VARIABLES
    phase,              \* {"idle", "staged_tracking", "writing_env", "env_ready", "moving_media", "merging_tracking", "cleaning_staging", "done", "failed"}
    envState,           \* {"absent", "private_0600"}
    envTmpState,        \* {"absent", "private_0600"}
    destTrackStatus,    \* {"valid", "corrupt"}
    destTrackItems,     \* SUBSET Items
    stageTrackStatus,   \* {"absent", "valid", "corrupt"}
    stageTrackItems,    \* SUBSET Items
    trackTmpState,      \* {"absent", "partial", "complete"}
    stagingMedia,       \* SUBSET Items
    destMedia,          \* SUBSET Items
    everDurableTracked, \* SUBSET Items (ghost: items ever durably committed in destTrackItems)
    uncorruptedTracked, \* SUBSET Items (ghost: items tracked in durable or uncorrupted staging)
    everDownloaded,     \* SUBSET Items (ghost: media files produced by PHP)
    runs,               \* 0..MaxRuns
    faultsLeft          \* 0..1 (bounded fault budget)

vars == <<
    phase, envState, envTmpState, destTrackStatus, destTrackItems,
    stageTrackStatus, stageTrackItems, trackTmpState, stagingMedia,
    destMedia, everDurableTracked, uncorruptedTracked, everDownloaded,
    runs, faultsLeft
>>

TypeOK ==
    /\ phase \in {"idle", "staged_tracking", "writing_env", "env_ready",
                  "moving_media", "merging_tracking", "cleaning_staging",
                  "done", "failed"}
    /\ envState \in {"absent", "private_0600"}
    /\ envTmpState \in {"absent", "private_0600"}
    /\ destTrackStatus \in {"valid", "corrupt"}
    /\ destTrackItems \subseteq Items
    /\ stageTrackStatus \in {"absent", "valid", "corrupt"}
    /\ stageTrackItems \subseteq Items
    /\ trackTmpState \in {"absent", "partial", "complete"}
    /\ stagingMedia \subseteq Items
    /\ destMedia \subseteq Items
    /\ everDurableTracked \subseteq Items
    /\ uncorruptedTracked \subseteq Items
    /\ everDownloaded \subseteq Items
    /\ runs \in 0..MaxRuns
    /\ faultsLeft \in 0..1

Init ==
    /\ phase = "idle"
    /\ envState = "absent"
    /\ envTmpState = "absent"
    /\ destTrackStatus = "valid"
    /\ destTrackItems = {}
    /\ stageTrackStatus = "absent"
    /\ stageTrackItems = {}
    /\ trackTmpState = "absent"
    /\ stagingMedia = {}
    /\ destMedia = {}
    /\ everDurableTracked = {}
    /\ uncorruptedTracked = {}
    /\ everDownloaded = {}
    /\ runs = 0
    /\ faultsLeft = 1

\* Start a run and merge durable downloads/.download_tracking with any leftover
\* valid staging tracking from an interrupted prior run (atomic write).
StartRunAndMergeResumeTracking == \* thinkiplex/downloader/php_wrapper.py:198-213
    /\ phase \in {"idle", "done", "failed"}
    /\ runs < MaxRuns
    /\ phase' = "staged_tracking"
    /\ runs' = runs + 1
    /\ stageTrackStatus' = "valid"
    /\ stageTrackItems' =
        IF stageTrackStatus = "valid"
        THEN destTrackItems \cup stageTrackItems
        ELSE destTrackItems
    /\ UNCHANGED <<envState, envTmpState, destTrackStatus, destTrackItems,
                   trackTmpState, stagingMedia, destMedia, everDurableTracked,
                   uncorruptedTracked, everDownloaded, faultsLeft>>

\* Staging failure consumes a run without starting PHP or touching either manifest.
StageResumeFail == \* thinkiplex/downloader/php_wrapper.py:252-258
    /\ phase \in {"idle", "done", "failed"}
    /\ runs < MaxRuns
    /\ faultsLeft > 0
    /\ runs' = runs + 1
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "failed"
    /\ UNCHANGED <<envState, envTmpState, destTrackStatus, destTrackItems,
                   stageTrackStatus, stageTrackItems, trackTmpState, stagingMedia,
                   destMedia, everDurableTracked, uncorruptedTracked, everDownloaded>>

\* Both local entry points give PHP the staging cwd and TARGET_DIR directly.
\* No file is needed. The optional file branch below retains separate coverage
\* of the private dotenv writer and its cleanup contract.
DirectPhpEnv == \* thinkiplex/downloader/php_wrapper.py:260-269
    /\ phase = "staged_tracking"
    /\ phase' = "env_ready"
    /\ UNCHANGED <<envState, envTmpState, destTrackStatus, destTrackItems,
                   stageTrackStatus, stageTrackItems, trackTmpState, stagingMedia,
                   destMedia, everDurableTracked, uncorruptedTracked, everDownloaded,
                   runs, faultsLeft>>

\* write_php_env_file opens an exclusive 0600 sibling temp file first.
WriteEnvCreateTemp == \* thinkiplex/utils/dotenv_writer.py:101-113
    /\ phase = "staged_tracking"
    /\ phase' = "writing_env"
    /\ envTmpState' = "private_0600"
    /\ UNCHANGED <<envState, destTrackStatus, destTrackItems, stageTrackStatus,
                   stageTrackItems, trackTmpState, stagingMedia, destMedia,
                   everDurableTracked, uncorruptedTracked, everDownloaded,
                   runs, faultsLeft>>

\* write_php_env_file atomically replaces target .env with the 0600 temp file.
WriteEnvCommit == \* thinkiplex/utils/dotenv_writer.py:115
    /\ phase = "writing_env"
    /\ envTmpState = "private_0600"
    /\ phase' = "env_ready"
    /\ envState' = "private_0600"
    /\ envTmpState' = "absent"
    /\ UNCHANGED <<destTrackStatus, destTrackItems, stageTrackStatus, stageTrackItems,
                   trackTmpState, stagingMedia, destMedia, everDurableTracked,
                   uncorruptedTracked, everDownloaded, runs, faultsLeft>>

\* Handled failure while writing .env temp file cleans up temp and leaves .env absent.
WriteEnvFailCleanup == \* thinkiplex/utils/dotenv_writer.py:116-120
    /\ phase = "writing_env"
    /\ envTmpState = "private_0600"
    /\ faultsLeft > 0
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "failed"
    /\ envTmpState' = "absent"
    /\ UNCHANGED <<envState, destTrackStatus, destTrackItems, stageTrackStatus,
                   stageTrackItems, trackTmpState, stagingMedia, destMedia,
                   everDurableTracked, uncorruptedTracked, everDownloaded, runs>>

\* PHP downloader downloads an item into stagingMedia and updates staging tracking.
PhpDownloadItem(i) == \* thinkiplex/downloader/php_wrapper.py:269
    /\ phase = "env_ready"
    /\ i \in Items
    /\ stageTrackStatus = "valid"
    /\ i \notin stageTrackItems
    /\ stagingMedia' = stagingMedia \cup {i}
    /\ stageTrackItems' = stageTrackItems \cup {i}
    /\ uncorruptedTracked' = uncorruptedTracked \cup {i}
    /\ everDownloaded' = everDownloaded \cup {i}
    /\ UNCHANGED <<phase, envState, envTmpState, destTrackStatus, destTrackItems,
                   stageTrackStatus, trackTmpState, destMedia, everDurableTracked,
                   runs, faultsLeft>>

\* PHP fails cleanly after partial progress.
PhpFailKeepPartial == \* thinkiplex/downloader/php_wrapper.py:271-273
    /\ phase = "env_ready"
    /\ phase' = "failed"
    /\ envState' = "absent"
    /\ UNCHANGED <<envTmpState, destTrackStatus, destTrackItems, stageTrackStatus,
                   stageTrackItems, trackTmpState, stagingMedia, destMedia,
                   everDurableTracked, uncorruptedTracked, everDownloaded,
                   runs, faultsLeft>>

\* PHP crashes while writing its own staging tracking file, leaving it corrupt;
\* only durable destTrackItems remain guaranteed recoverable.
PhpFailCorruptStageTracking == \* thinkiplex/downloader/php_wrapper.py:271-273
    /\ phase = "env_ready"
    /\ faultsLeft > 0
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "failed"
    /\ envState' = "absent"
    /\ stageTrackStatus' = "corrupt"
    /\ stageTrackItems' = {}
    /\ uncorruptedTracked' = destTrackItems
    /\ UNCHANGED <<envTmpState, destTrackStatus, destTrackItems, trackTmpState,
                   stagingMedia, destMedia, everDurableTracked, everDownloaded, runs>>

\* PHP exits 0 with valid staging tracking -> _move_downloaded_course starts.
PhpSucceed == \* thinkiplex/downloader/php_wrapper.py:269-270
    /\ phase = "env_ready"
    /\ phase' = "moving_media"
    /\ UNCHANGED <<envState, envTmpState, destTrackStatus, destTrackItems,
                   stageTrackStatus, stageTrackItems, trackTmpState, stagingMedia,
                   destMedia, everDurableTracked, uncorruptedTracked,
                   everDownloaded, runs, faultsLeft>>

\* PHP exits 0 but wrote corrupt/non-object JSON to staging tracking ->
\* sync_tracking_file must ignore corrupt incoming and preserve destTrackItems.
PhpSucceedWithCorruptStageTracking == \* thinkiplex/downloader/php_wrapper.py:102-108
    /\ phase = "env_ready"
    /\ faultsLeft > 0
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "moving_media"
    /\ stageTrackStatus' = "corrupt"
    /\ stageTrackItems' = {}
    /\ uncorruptedTracked' = destTrackItems
    /\ UNCHANGED <<envState, envTmpState, destTrackStatus, destTrackItems,
                   trackTmpState, stagingMedia, destMedia, everDurableTracked,
                   everDownloaded, runs>>

\* Step 1 of _move_downloaded_course copies media to destMedia. The tracking temp
\* file is opened next and is still incomplete.
MoveMediaSucceed == \* thinkiplex/downloader/php_wrapper.py:377-387
    /\ phase = "moving_media"
    /\ phase' = "merging_tracking"
    /\ destMedia' = destMedia \cup stagingMedia
    /\ trackTmpState' = "partial"
    /\ UNCHANGED <<envState, envTmpState, destTrackStatus, destTrackItems,
                   stageTrackStatus, stageTrackItems, stagingMedia,
                   everDurableTracked, uncorruptedTracked, everDownloaded,
                   runs, faultsLeft>>

\* Copy failure during Step 1 keeps stagingMedia intact.
MoveMediaFailPreservesStaging == \* thinkiplex/downloader/php_wrapper.py:394-396
    /\ phase = "moving_media"
    /\ faultsLeft > 0
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "failed"
    /\ envState' = "absent"
    /\ UNCHANGED <<envTmpState, destTrackStatus, destTrackItems, stageTrackStatus,
                   stageTrackItems, trackTmpState, stagingMedia, destMedia,
                   everDurableTracked, uncorruptedTracked, everDownloaded, runs>>

\* The whole manifest is written and synced to disk before the swap.
FinishTrackingTemp == \* thinkiplex/downloader/php_wrapper.py:82-87
    /\ phase = "merging_tracking"
    /\ trackTmpState = "partial"
    /\ trackTmpState' = "complete"
    /\ UNCHANGED <<phase, envState, envTmpState, destTrackStatus, destTrackItems,
                   stageTrackStatus, stageTrackItems, stagingMedia, destMedia,
                   everDurableTracked, uncorruptedTracked, everDownloaded,
                   runs, faultsLeft>>

\* Step 2 merges tracking atomically via sibling temp file and os.replace,
\* preserving valid destTrackItems if staging tracking is corrupt. The manifest
\* is only as good as the temp file that replaces it.
MergeTrackingCommit == \* thinkiplex/downloader/php_wrapper.py:96-110
    /\ phase = "merging_tracking"
    /\ trackTmpState = "complete"
    /\ phase' = "cleaning_staging"
    /\ trackTmpState' = "absent"
    /\ destTrackStatus' = IF trackTmpState = "complete" THEN "valid" ELSE "corrupt"
    /\ LET nextDest ==
            IF stageTrackStatus = "valid"
            THEN destTrackItems \cup stageTrackItems
            ELSE destTrackItems
       IN /\ destTrackItems' = nextDest
          /\ everDurableTracked' = everDurableTracked \cup nextDest
    /\ UNCHANGED <<envState, envTmpState, stageTrackStatus, stageTrackItems,
                   stagingMedia, destMedia, uncorruptedTracked,
                   everDownloaded, runs, faultsLeft>>

\* Crash/error before os.replace in atomic_write_json unlinks temp file, preserves
\* destTrackItems and stagingMedia.
MergeTrackingFailRollback == \* thinkiplex/downloader/php_wrapper.py:88-93
    /\ phase = "merging_tracking"
    /\ trackTmpState \in {"partial", "complete"}
    /\ faultsLeft > 0
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "failed"
    /\ trackTmpState' = "absent"
    /\ envState' = "absent"
    /\ UNCHANGED <<envTmpState, destTrackStatus, destTrackItems, stageTrackStatus,
                   stageTrackItems, stagingMedia, destMedia, everDurableTracked,
                   uncorruptedTracked, everDownloaded, runs>>

\* Step 3 removes staging directory only after media copy and tracking commit succeeded,
\* and retires any ephemeral environment.
CleanupStagingAndEnv == \* thinkiplex/downloader/php_wrapper.py:398-405
    /\ phase = "cleaning_staging"
    /\ phase' = "done"
    /\ envState' = "absent"
    /\ stagingMedia' = {}
    /\ stageTrackStatus' = "absent"
    /\ stageTrackItems' = {}
    /\ UNCHANGED <<envTmpState, destTrackStatus, destTrackItems, trackTmpState,
                   destMedia, everDurableTracked, uncorruptedTracked,
                   everDownloaded, runs, faultsLeft>>

\* Intentional terminal stutter so TLC checks for genuine deadlocks elsewhere.
Terminated ==
    /\ phase \in {"done", "failed"}
    /\ runs = MaxRuns
    /\ UNCHANGED vars

Next ==
    \/ StartRunAndMergeResumeTracking
    \/ StageResumeFail
    \/ DirectPhpEnv
    \/ WriteEnvCreateTemp
    \/ WriteEnvCommit
    \/ WriteEnvFailCleanup
    \/ (\E i \in Items : PhpDownloadItem(i))
    \/ PhpFailKeepPartial
    \/ PhpFailCorruptStageTracking
    \/ PhpSucceed
    \/ PhpSucceedWithCorruptStageTracking
    \/ MoveMediaSucceed
    \/ MoveMediaFailPreservesStaging
    \/ FinishTrackingTemp
    \/ MergeTrackingCommit
    \/ MergeTrackingFailRollback
    \/ CleanupStagingAndEnv
    \/ Terminated

\* Safety invariants
DurableManifestNeverCorrupted == destTrackStatus = "valid"

DurableTrackingNeverRegresses == everDurableTracked \subseteq destTrackItems

UncorruptedResumeProgressPreserved ==
    (phase \in {"staged_tracking", "env_ready"}) =>
        (stageTrackStatus = "valid" /\ uncorruptedTracked \subseteq stageTrackItems)

DoneCommitsAllUncorruptedTracking ==
    (phase = "done") => (uncorruptedTracked \subseteq destTrackItems)

NoDownloadedMediaLost ==
    everDownloaded \subseteq (destMedia \cup stagingMedia)

NoStaleSecretEnvAtRest ==
    (phase \in {"idle", "done", "failed"}) =>
        (envState = "absent" /\ envTmpState = "absent")

NoStrayTrackTmpAtRest ==
    (phase \in {"idle", "done", "failed"}) => (trackTmpState = "absent")
====
