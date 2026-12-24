"""ffmpeg must not read the keyboard. "q" ends it early, with a file that looks complete."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# ["ffmpeg", "-y", ... in Python, and $run('ffmpeg -y ... or exec("ffmpeg -y ... in PHP
COMMAND = re.compile(r"""(?:"ffmpeg",\s*"|(?:run|exec)\(["']ffmpeg )(?P<option>[^\s"]+)""")
EXTRACT = """
import sys
from pathlib import Path
from thinkiplex.organizer.audio import extract_audio
(sound,) = extract_audio(Path(sys.argv[1]), Path(sys.argv[2]), "Demo")
print(sound)
"""


def test_a_key_press_does_not_cut_a_lesson(ffmpeg, tmp_path):
    video = tmp_path / "course/1. one/1. talk-lesson/talk.mov"
    video.parent.mkdir(parents=True)
    tone = ["-f", "lavfi", "-i", "sine=d=900", "-c:a", "pcm_s16le"]
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", *tone, str(video)], check=True)
    result = subprocess.run(
        [sys.executable, "-c", EXTRACT, str(tmp_path / "course"), str(tmp_path / "plex")],
        input="qqqq", capture_output=True, text=True, check=True, cwd=REPO,
    )  # fmt: skip
    for sound in (result.stdout.strip(), str(video.parent.parent / "audio/talk.mp3")):
        info = subprocess.run([ffmpeg, "-nostdin", "-i", sound], capture_output=True, text=True)
        assert "Duration: 00:15:0" in info.stderr, info.stderr


def test_every_ffmpeg_command_leaves_the_keyboard_alone():
    commands = []
    for file in sorted((REPO / "thinkiplex").rglob("*.p*")):
        if file.suffix not in (".py", ".php"):
            continue
        text = file.read_text(encoding="utf-8")
        for match in COMMAND.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            commands.append((f"{file.name}:{line}", match["option"]))
    assert len(commands) >= 11
    assert [c for c in commands if c[1] not in ("-nostdin", "-version")] == []
