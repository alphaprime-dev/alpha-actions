import hashlib
import os
import subprocess
from pathlib import Path

import pytest

SELECT = Path(__file__).resolve().parents[1] / "pytest-testmon" / "select.sh"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("app/service.py", "selective"),
        ("app/notice/dto.py", "full"),
        ("app/account/dto/revenue.py", "full"),
        ("tests/data/input.json", "full"),
        ("uv.lock", "full"),
    ],
)
def test_changes_since_baseline(tmp_path, path, expected):
    """Unsafe main changes before the PR still require the full suite."""

    # Given
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    git("config", "user.email", "ci@example.com")
    git("config", "user.name", "CI")
    source = tmp_path / "app/service.py"
    changed = tmp_path / path
    for file in (source, changed):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("initial")
    git("add", ".")
    git("commit", "-qm", "baseline")
    baseline = git("rev-parse", "HEAD")
    changed.write_text("main change")
    git("commit", "-qam", "main")
    base = git("rev-parse", "HEAD")
    source.write_text("pr change")
    git("commit", "-qam", "pr")
    (tmp_path / ".testmondata").write_bytes(b"seed")
    digest = hashlib.sha256(b"seed").hexdigest()
    (tmp_path / ".testmondata.sha256").write_text(f"{digest}  .testmondata\n")

    # When
    mode = subprocess.check_output(
        ["bash", SELECT],
        cwd=tmp_path,
        env=dict(
            os.environ,
            SEED="false",
            SOURCE_DIRECTORY="app",
            BASELINE_KEY=f"key-{baseline}",
            PR_BASE=base,
        ),
        text=True,
    )

    # Then
    assert mode.strip() == expected
