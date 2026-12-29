---- MODULE PlexMediaSyncLifecycle ----
\* @covers: thinkiplex/organizer/audio.py
\* @covers: thinkiplex/organizer/media.py
\* @covers: thinkiplex/organizer/main.py
\*
\* Models per-file freshness checks, unique sibling temporary output staging,
\* non-empty output verification, atomic os.replace commit, and cleanup across
\* process_videos_for_plex and MediaProcessor.add_video_metadata under source
\* video updates, ffmpeg errors, empty outputs, and crashes.
\* Session types only choose the description of a file, not which files are made:
\* another description does not make a finished file again.
EXTENDS Naturals

CONSTANTS MaxRuns

VARIABLES
    phase,          \* {"idle", "checking_file", "staging_output", "verifying_output", "done", "failed"}
    sourceVer,      \* {"v1", "v2"}
    destState,      \* {"absent", "v1", "v2"}
    stagedState,    \* {"absent", "empty", "v1", "v2"}
    strayTemp,      \* BOOLEAN (simulates an orphan hidden temp file from an earlier SIGKILL)
    runs,           \* 0..MaxRuns
    faultsLeft,     \* 0..1
    lastRunSucceeded \* BOOLEAN

vars == <<phase, sourceVer, destState, stagedState, strayTemp, runs, faultsLeft, lastRunSucceeded>>

TypeOK ==
    /\ phase \in {"idle", "checking_file", "staging_output", "verifying_output", "done", "failed"}
    /\ sourceVer \in {"v1", "v2"}
    /\ destState \in {"absent", "v1", "v2"}
    /\ stagedState \in {"absent", "empty", "v1", "v2"}
    /\ strayTemp \in BOOLEAN
    /\ runs \in 0..MaxRuns
    /\ faultsLeft \in 0..1
    /\ lastRunSucceeded \in BOOLEAN

Init ==
    /\ phase = "idle"
    /\ sourceVer = "v1"
    /\ destState = "absent"
    /\ stagedState = "absent"
    /\ strayTemp = FALSE
    /\ runs = 0
    /\ faultsLeft = 1
    /\ lastRunSucceeded = FALSE

\* Source video is updated from v1 to v2 between sync runs.
UpdateSourceVideo ==
    /\ phase \in {"idle", "done", "failed"}
    /\ sourceVer = "v1"
    /\ sourceVer' = "v2"
    /\ lastRunSucceeded' = FALSE
    /\ UNCHANGED <<phase, destState, stagedState, strayTemp, runs, faultsLeft>>

\* Begin a sync pass; stray hidden temp files in output_dir are ignored, and
\* removed once they are a day old, which is not modelled.
StartSyncRun == \* thinkiplex/organizer/audio.py:638-653
    /\ phase \in {"idle", "done", "failed"}
    /\ runs < MaxRuns
    /\ phase' = "checking_file"
    /\ runs' = runs + 1
    /\ lastRunSucceeded' = FALSE
    /\ UNCHANGED <<sourceVer, destState, stagedState, strayTemp, faultsLeft>>

\* Per-file freshness check skips ONLY when exact target file exists and matches sourceVer.
PerFileFreshSkip == \* thinkiplex/organizer/audio.py:659-678
    /\ phase = "checking_file"
    /\ destState = sourceVer
    /\ phase' = "done"
    /\ lastRunSucceeded' = TRUE
    /\ UNCHANGED <<sourceVer, destState, stagedState, strayTemp, runs, faultsLeft>>

\* Target is absent or stale (destState /= sourceVer): allocate unique sibling temp file.
\* copy_media uses the same staged publication protocol. A short copy
\* takes the failure path before publication. thinkiplex/organizer/media.py:26-39
AllocateStagedTemp == \* thinkiplex/organizer/audio.py:681-687
    /\ phase = "checking_file"
    /\ destState /= sourceVer
    /\ phase' = "staging_output"
    /\ stagedState' = "empty"
    /\ UNCHANGED <<sourceVer, destState, strayTemp, runs, faultsLeft, lastRunSucceeded>>

\* ffmpeg writes complete valid output into staged sibling temp file.
\* This needs -nostdin: a "q" from the terminal ends ffmpeg early, also with exit code 0.
FfmpegWriteStagedOk == \* thinkiplex/organizer/audio.py:715-720
    /\ phase = "staging_output"
    /\ stagedState = "empty"
    /\ phase' = "verifying_output"
    /\ stagedState' = sourceVer
    /\ UNCHANGED <<sourceVer, destState, strayTemp, runs, faultsLeft, lastRunSucceeded>>

\* ffmpeg exits 0 but leaves an empty staged file (caught by size check).
FfmpegWriteStagedEmpty == \* thinkiplex/organizer/audio.py:722-723
    /\ phase = "staging_output"
    /\ stagedState = "empty"
    /\ faultsLeft > 0
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "verifying_output"
    /\ UNCHANGED <<sourceVer, destState, stagedState, strayTemp, runs, lastRunSucceeded>>

\* ffmpeg fails with non-zero exit; finally removes staged temp file and preserves destState.
FfmpegFailCleanup == \* thinkiplex/organizer/audio.py:730-737
    /\ phase = "staging_output"
    /\ faultsLeft > 0
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "failed"
    /\ stagedState' = "absent"
    /\ UNCHANGED <<sourceVer, destState, strayTemp, runs, lastRunSucceeded>>

\* Unhandled process crash (SIGKILL) mid-ffmpeg leaves a hidden orphan temp file,
\* never corrupting destState.
CrashMidFfmpegLeavesStrayTemp == \* thinkiplex/organizer/audio.py:715-720
    /\ phase = "staging_output"
    /\ faultsLeft > 0
    /\ faultsLeft' = faultsLeft - 1
    /\ phase' = "failed"
    /\ stagedState' = "absent"
    /\ strayTemp' = TRUE
    /\ UNCHANGED <<sourceVer, destState, runs, lastRunSucceeded>>

\* Empty staged file is rejected before os.replace and unlinked in finally.
RejectEmptyStaged == \* thinkiplex/organizer/audio.py:722-737
    /\ phase = "verifying_output"
    /\ stagedState = "empty"
    /\ phase' = "failed"
    /\ stagedState' = "absent"
    /\ UNCHANGED <<sourceVer, destState, strayTemp, runs, faultsLeft, lastRunSucceeded>>

\* Verified non-empty staged file atomically replaces output_file (os.replace).
AtomicReplaceCommit == \* thinkiplex/organizer/audio.py:725-726
    /\ phase = "verifying_output"
    /\ stagedState \in {"v1", "v2"}
    /\ phase' = "done"
    /\ destState' = stagedState
    /\ stagedState' = "absent"
    /\ lastRunSucceeded' = TRUE
    /\ UNCHANGED <<sourceVer, strayTemp, runs, faultsLeft>>

\* MediaProcessor.add_video_metadata atomic in-place metadata rewrite via unique sibling temp.
\* The procedural organizer also rejects empty output before replacement.
\* thinkiplex/organizer/main.py:449-470
MetadataRewriteCommit == \* thinkiplex/organizer/media.py:130-160
    /\ phase = "done"
    /\ destState \in {"v1", "v2"}
    /\ runs < MaxRuns
    /\ runs' = runs + 1
    /\ UNCHANGED <<phase, sourceVer, destState, stagedState, strayTemp, faultsLeft, lastRunSucceeded>>

\* MediaProcessor.add_video_metadata failure or empty output leaves destState intact
\* and cleans up temp.
MetadataRewriteFail == \* thinkiplex/organizer/media.py:161-169
    /\ phase = "done"
    /\ destState \in {"v1", "v2"}
    /\ faultsLeft > 0
    /\ runs < MaxRuns
    /\ faultsLeft' = faultsLeft - 1
    /\ runs' = runs + 1
    /\ UNCHANGED <<phase, sourceVer, destState, stagedState, strayTemp, lastRunSucceeded>>

\* Intentional terminal stutter so TLC catches genuine deadlocks elsewhere.
Terminated ==
    /\ phase \in {"done", "failed"}
    /\ runs = MaxRuns
    /\ UNCHANGED vars

Next ==
    \/ UpdateSourceVideo
    \/ StartSyncRun
    \/ PerFileFreshSkip
    \/ AllocateStagedTemp
    \/ FfmpegWriteStagedOk
    \/ FfmpegWriteStagedEmpty
    \/ FfmpegFailCleanup
    \/ CrashMidFfmpegLeavesStrayTemp
    \/ RejectEmptyStaged
    \/ AtomicReplaceCommit
    \/ MetadataRewriteCommit
    \/ MetadataRewriteFail
    \/ Terminated

\* Safety invariants
TargetAlwaysValidOrAbsent == destState \in {"absent", "v1", "v2"}

CompletedRunMatchesSource ==
    lastRunSucceeded => (destState = sourceVer)

NoActiveStagedTempAtRest ==
    (phase \in {"idle", "done", "failed"}) => (stagedState = "absent")

StrayTempNeverSatisfiesFreshness ==
    (strayTemp /\ destState = "absent") => ~lastRunSucceeded
====
