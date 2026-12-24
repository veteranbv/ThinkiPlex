"""CI must run lint and tests for every change that can alter their result."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
JOBS = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
CLASSIFY = next(step["run"] for step in JOBS["changes"]["steps"] if step.get("id") == "classify")


def classify(repo: Path, changed: str) -> set:
    """Run the workflow's own script on a commit that touches one file."""

    def git(*args: str) -> str:
        config = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        command = ["git", *config, *args]
        return subprocess.run(command, cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "base")
    base = git("rev-parse", "HEAD")
    target = repo / changed
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "change")
    output = repo / ".git" / "github-output"
    env = {
        **os.environ,
        "EVENT_NAME": "pull_request",
        "BASE_SHA": base,
        "HEAD_SHA": git("rev-parse", "HEAD"),
        "GITHUB_OUTPUT": str(output),
    }
    subprocess.run(["bash", "-c", CLASSIFY], cwd=repo, env=env, check=True, capture_output=True)
    lines = output.read_text(encoding="utf-8").splitlines()
    return {line.partition("=")[0] for line in lines if line.endswith("=true")}


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        (".github/ci-requirements.txt", {"workflows", "code"}),
        (".github/ci-requirements.in", {"workflows", "code"}),
        (".github/scripts/check_workflow_pinning.py", {"workflows", "code"}),
        (".github/workflows/ci.yml", {"workflows", "code", "formal"}),
        (".github/workflows/review-gate-trusted.yml", {"workflows"}),
        ("tests/unit/test_media.py", {"code"}),
        ("README.md", {"docs_only"}),
    ],
)
def test_changed_path_selects_the_checks(tmp_path, changed, expected):
    assert classify(tmp_path, changed) == expected


@pytest.mark.parametrize("job", ["quality", "tla"])
def test_failed_path_check_fails_the_job(job):
    """GitHub counts a skipped required job as passed, so these must run and fail."""
    assert JOBS[job]["if"].startswith("always() && (needs.changes.result != 'success' || ")
    first = JOBS[job]["steps"][0]
    assert first["if"] == "needs.changes.result != 'success'"
    assert first["run"].rstrip().endswith("exit 1")
