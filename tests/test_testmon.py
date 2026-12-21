import hashlib
import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SELECT_SCRIPT = REPO_ROOT / "pytest-testmon" / "select.sh"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("app/service.py", "selective"),
        ("app/notice/dto.py", "full"),
        ("app/account/dto/revenue.py", "full"),
        ("app/account/orm/user.py", "full"),
        ("tests/data/input.json", "full"),
        ("uv.lock", "full"),
    ],
)
def test_changes_since_baseline(tmp_path, path, expected):
    """Selects selective only when all changes since baseline are safe source edits."""
    # given
    baseline, base = create_repo_with_main_and_pr_commits(tmp_path, path)
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        BASELINE_KEY=f"key-{baseline}",
        PR_BASE=base,
    )

    # then
    assert mode == expected


@pytest.mark.parametrize(
    ("cached", "expected"),
    [
        ("false", "seed"),
        ("true", "cached"),
    ],
)
def test_seed_mode_respects_cached_state(tmp_path, cached, expected):
    """Returns cached when a scheduled baseline already exists and seed otherwise."""
    # given / when
    mode = run_select(tmp_path, SEED="true", CACHED=cached)

    # then
    assert mode == expected


def test_trailing_slash_in_source_directory_allows_selective(tmp_path):
    """Normalizes a trailing slash in source-directory so selective mode still matches."""
    # given
    baseline, base = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app/",
        BASELINE_KEY=f"key-{baseline}",
        PR_BASE=base,
    )

    # then
    assert mode == "selective"


@pytest.mark.parametrize("source_directory", ["/app", "app//sub", "../app", ""])
def test_invalid_source_directory_falls_back_to_full(tmp_path, source_directory):
    """Falls back to full when source-directory is empty or malformed."""
    # given
    baseline, base = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY=source_directory,
        BASELINE_KEY=f"key-{baseline}",
        PR_BASE=base,
    )

    # then
    assert mode == "full"


def test_added_file_under_source_directory_falls_back_to_full(tmp_path):
    """Falls back to full when a PR adds a new Python file under source-directory."""
    # given
    baseline, base = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    new_file = tmp_path / "app/new_service.py"
    new_file.write_text("added", encoding="utf-8")
    run_git(tmp_path, "add", "app/new_service.py")
    run_git(tmp_path, "commit", "-qm", "add file")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        BASELINE_KEY=f"key-{baseline}",
        PR_BASE=base,
    )

    # then
    assert mode == "full"


def test_deleted_file_under_source_directory_falls_back_to_full(tmp_path):
    """Falls back to full when a PR deletes a Python file under source-directory."""
    # given
    baseline, base = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    run_git(tmp_path, "rm", "-q", "app/service.py")
    run_git(tmp_path, "commit", "-qm", "delete file")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        BASELINE_KEY=f"key-{baseline}",
        PR_BASE=base,
    )

    # then
    assert mode == "full"


def test_corrupted_checksum_falls_back_to_full(tmp_path):
    """Falls back to full when .testmondata fails sha256 verification."""
    # given
    baseline, base = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    write_valid_testmondata(tmp_path)
    (tmp_path / ".testmondata").write_bytes(b"tampered")

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        BASELINE_KEY=f"key-{baseline}",
        PR_BASE=base,
    )

    # then
    assert mode == "full"


def test_missing_testmondata_falls_back_to_full(tmp_path):
    """Falls back to full when .testmondata is absent."""
    # given
    baseline, base = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        BASELINE_KEY=f"key-{baseline}",
        PR_BASE=base,
    )

    # then
    assert mode == "full"


def test_non_ancestor_baseline_falls_back_to_full(tmp_path):
    """Falls back to full when the cached baseline commit is not an ancestor of PR_BASE."""
    # given
    _, base = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    head = run_git(tmp_path, "rev-parse", "HEAD")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        BASELINE_KEY=f"key-{head}",
        PR_BASE=base,
    )

    # then
    assert mode == "full"


def test_empty_diff_falls_back_to_full(tmp_path):
    """Falls back to full when there are no file changes between baseline and HEAD."""
    # given
    init_git_repo(tmp_path)
    source = tmp_path / "app/service.py"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("initial", encoding="utf-8")
    run_git(tmp_path, "add", ".")
    run_git(tmp_path, "commit", "-qm", "baseline")
    commit = run_git(tmp_path, "rev-parse", "HEAD")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        BASELINE_KEY=f"key-{commit}",
        PR_BASE=commit,
    )

    # then
    assert mode == "full"


def create_repo_with_main_and_pr_commits(repo_dir: Path, main_changed_path: str) -> tuple[str, str]:
    init_git_repo(repo_dir)
    source = repo_dir / "app/service.py"
    changed = repo_dir / main_changed_path
    for file in (source, changed):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("initial", encoding="utf-8")
    run_git(repo_dir, "add", ".")
    run_git(repo_dir, "commit", "-qm", "baseline")
    baseline = run_git(repo_dir, "rev-parse", "HEAD")

    changed.write_text("main change", encoding="utf-8")
    run_git(repo_dir, "commit", "-qam", "main")
    base = run_git(repo_dir, "rev-parse", "HEAD")

    source.write_text("pr change", encoding="utf-8")
    run_git(repo_dir, "commit", "-qam", "pr")
    return baseline, base


def init_git_repo(repo_dir: Path) -> None:
    run_git(repo_dir, "init", "-q")
    run_git(repo_dir, "config", "user.email", "ci@example.com")
    run_git(repo_dir, "config", "user.name", "CI")


def write_valid_testmondata(repo_dir: Path) -> None:
    (repo_dir / ".testmondata").write_bytes(b"seed")
    digest = hashlib.sha256(b"seed").hexdigest()
    (repo_dir / ".testmondata.sha256").write_text(f"{digest}  .testmondata\n", encoding="utf-8")


def run_select(cwd: Path, **env_overrides: str) -> str:
    return subprocess.check_output(
        ["bash", SELECT_SCRIPT],
        cwd=cwd,
        env=dict(os.environ, **env_overrides),
        text=True,
    ).strip()


def run_git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()
