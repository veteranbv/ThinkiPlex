"""Stands in for the AssemblyAI SDK. Reads $FAKE/transcript.json, logs jobs to $FAKE/jobs."""

import json
import os
from enum import Enum
from pathlib import Path
from types import SimpleNamespace

FAKE = Path(os.environ["FAKE"])
settings = SimpleNamespace()
Transcript = SimpleNamespace


class AssemblyAIError(Exception):
    pass


class TranscriptStatus(str, Enum):
    completed = "completed"
    error = "error"


class TranscriptionConfig:
    def __init__(self, speaker_labels, punctuate, format_text, disfluencies):
        self.speaker_labels = speaker_labels


class Transcriber:
    def transcribe(self, path, config):
        with open(FAKE / "jobs", "a") as jobs:
            jobs.write(f"{Path(path).name} speakers={config.speaker_labels}\n")
        answer = json.loads((FAKE / "transcript.json").read_text())
        if "raise" in answer:
            raise AssemblyAIError(answer["raise"])
        text = answer.get("text")
        # The real SDK has utterances only if speakers were asked for, and never on an error.
        start, end = answer.get("start", 0), answer.get("end", 900)
        said = [SimpleNamespace(speaker="A", start=start, end=end, text=text)] if text else []
        failed = "error" in answer
        return Transcript(
            status=TranscriptStatus.error if failed else TranscriptStatus.completed,
            error=answer.get("error"),
            text=text,
            utterances=said if config.speaker_labels and not failed else None,
        )
