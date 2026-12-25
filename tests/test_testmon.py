import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SELECT_SCRIPT = REPO_ROOT / "pytest-testmon" / "select.sh"


@dataclass(frozen=True)
class RepoCommits:
    testmon_sha: str
    pr_base_sha: str


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("app/service.py", "selective"),
        ("app/contract/service.py", "selective"),
        ("app/dto.py", "full"),
        ("app/config.py", "full"),
        ("app/domain/config.py", "selective"),
        ("app/notice/dto.py", "full"),
        ("app/account/dto/revenue.py", "full"),
        ("tests/data/input.json", "full"),
        ("tests/test_service.py", "full"),
        ("uv.lock", "full"),
    ],
)
def test_changes_since_baseline(tmp_path, path, expected):
    """통계 수집 이후 변경 사항이 일반 소스 코드 수정에 한정될 때만 관련 테스트를 선별한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, path)
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        FORCE_FULL_PATHS="app/**/dto.py\napp/**/dto/**\napp/**/orm/**\napp/config.py\n",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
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
    """예약 실행 시 기존 통계가 있으면 재사용하고 없으면 새로 수집한다."""
    # given / when
    mode = run_select(tmp_path, SEED="true", CACHED=cached)

    # then
    assert mode == expected


@pytest.mark.parametrize(
    ("paths", "expected"), [("", "full"), ("  ", "full"), ("app/config.py", "selective")]
)
def test_repository_policy(tmp_path, paths, expected):
    """저장소가 전체 실행 경로를 지정해야 목록 밖의 모듈을 선별할 수 있다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/dto.py")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        FORCE_FULL_PATHS=paths,
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == expected


def test_trailing_slash_in_source_directory_allows_selective(tmp_path):
    """소스 디렉터리 경로가 슬래시로 끝나도 관련 테스트를 선별한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app/",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "selective"


@pytest.mark.parametrize("source_directory", ["/app", "app//sub", "../app", ""])
def test_invalid_source_directory_falls_back_to_full(tmp_path, source_directory):
    """소스 디렉터리 경로가 비어 있거나 형식이 잘못되면 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY=source_directory,
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "full"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("tests/mail/test_email.py", "selective"),
        ("tests/conftest.py", "full"),
        ("tests/fixtures/mail.py", "full"),
        ("tests/test_data.json", "full"),
        ("tests/test_policy.py", "full"),
    ],
)
def test_test_changes_respect_repository_policy(tmp_path, path, expected):
    """테스트 선별을 켜면 일반 테스트 추가·수정만 허용하고 전체 실행 경로를 우선한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "tests/test_existing.py")
    added = tmp_path / path
    added.parent.mkdir(parents=True, exist_ok=True)
    added.write_text("added", encoding="utf-8")
    run_git(tmp_path, "add", path)
    run_git(tmp_path, "commit", "-qm", "add file")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SOURCE_DIRECTORY="app",
        INCLUDE_TESTS="true",
        FORCE_FULL_PATHS="tests/test_policy.py",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == expected


def test_added_file_under_source_directory_falls_back_to_full(tmp_path):
    """PR에서 소스 디렉터리에 Python 파일을 추가하면 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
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
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "full"


def test_deleted_file_under_source_directory_falls_back_to_full(tmp_path):
    """PR에서 소스 디렉터리의 Python 파일을 삭제하면 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    run_git(tmp_path, "rm", "-q", "app/service.py")
    run_git(tmp_path, "commit", "-qm", "delete file")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "full"


def test_corrupted_checksum_falls_back_to_full(tmp_path):
    """통계 파일의 SHA-256 해시가 저장된 값과 다르면 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    write_valid_testmondata(tmp_path)
    (tmp_path / ".testmondata").write_bytes(b"tampered")

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "full"


def test_missing_testmondata_falls_back_to_full(tmp_path):
    """통계 파일이 없으면 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "full"


def test_empty_testmondata_falls_back_to_full(tmp_path):
    """통계 파일이 비어 있으면 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    (tmp_path / ".testmondata").write_bytes(b"")
    digest = hashlib.sha256(b"").hexdigest()
    (tmp_path / ".testmondata.sha256").write_text(f"{digest}  .testmondata\n", encoding="utf-8")

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "full"


@pytest.mark.parametrize("cache_key", ["", "key-not-a-sha"])
def test_invalid_cache_key_falls_back_to_full(tmp_path, cache_key):
    """캐시 키에 유효한 커밋 해시가 없으면 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        CACHE_KEY=cache_key,
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "full"


def test_empty_pr_base_sha_falls_back_to_full_without_git_error(tmp_path):
    """PR 기준 커밋 해시가 비어 있으면 git 오류 없이 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    write_valid_testmondata(tmp_path)

    # when
    result = subprocess.run(
        ["bash", SELECT_SCRIPT],
        cwd=tmp_path,
        env={
            **os.environ,
            "FORCE_FULL_PATHS": "app/config.py",
            "SEED": "false",
            "SOURCE_DIRECTORY": "app",
            "CACHE_KEY": f"key-{commits.testmon_sha}",
            "PR_BASE_SHA": "",
        },
        capture_output=True,
        text=True,
        check=True,
    )

    # then
    assert result.stdout.strip() == "full"
    assert result.stderr == ""


def test_non_ancestor_baseline_falls_back_to_full(tmp_path):
    """통계를 수집한 커밋이 PR 기준 커밋의 이력에 없으면 전체 테스트를 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    head = run_git(tmp_path, "rev-parse", "HEAD")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        CACHE_KEY=f"key-{head}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == "full"


def test_empty_diff_falls_back_to_full(tmp_path):
    """통계를 수집한 커밋과 현재 커밋 사이에 파일 변경이 없으면 전체 테스트를 실행한다."""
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
        CACHE_KEY=f"key-{commit}",
        PR_BASE_SHA=commit,
    )

    # then
    assert mode == "full"


def create_repo_with_main_and_pr_commits(repo_dir: Path, main_changed_path: str) -> RepoCommits:
    init_git_repo(repo_dir)
    source = repo_dir / "app/service.py"
    changed = repo_dir / main_changed_path
    for file in (source, changed):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("initial", encoding="utf-8")
    run_git(repo_dir, "add", ".")
    run_git(repo_dir, "commit", "-qm", "baseline")
    testmon_sha = run_git(repo_dir, "rev-parse", "HEAD")

    changed.write_text("main change", encoding="utf-8")
    run_git(repo_dir, "commit", "-qam", "main")
    pr_base_sha = run_git(repo_dir, "rev-parse", "HEAD")

    source.write_text("pr change", encoding="utf-8")
    run_git(repo_dir, "commit", "-qam", "pr")
    return RepoCommits(testmon_sha=testmon_sha, pr_base_sha=pr_base_sha)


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
        env={**os.environ, "FORCE_FULL_PATHS": "app/config.py", **env_overrides},
        text=True,
    ).strip()


def run_git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


@pytest.mark.parametrize(
    ("changed", "seed", "expected"),
    [
        ("app/service.py", "false", "full"),
        ("app/service.py", "true", "cached"),
        ("uv.lock", "false", "seed"),
        ("tests/conftest.py", "true", "seed"),
    ],
)
def test_refresh_only_rebuilds_unusable_baselines(tmp_path, changed, seed, expected):
    """통계가 유효하면 수집 전용 실행을 생략하고 일반 실행은 유지한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, changed)
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        REFRESH="true",
        SEED=seed,
        SOURCE_DIRECTORY="app",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=run_git(tmp_path, "rev-parse", "HEAD"),
    )

    # then
    assert mode == expected


def test_invalid_exact_baseline_reports_recovery(tmp_path, capfd):
    """예약 갱신에서 손상된 동일 키를 발견하면 캐시 삭제를 안내하고 실패한다."""
    # given
    write_valid_testmondata(tmp_path)
    (tmp_path / ".testmondata").write_bytes(b"tampered")

    # when / then
    with pytest.raises(subprocess.CalledProcessError):
        run_select(tmp_path, SEED="true", CACHED="true", REFRESH="true")
    assert "Delete cache" in capfd.readouterr().err


@pytest.mark.parametrize(
    ("source_directory", "changed", "expected"),
    [
        ("app\ncelery_app\nscripts/\n", "celery_app/tasks.py", "selective"),
        ("app\ncelery_app\nscripts/\n", "scripts/price/update.py", "selective"),
        ("app\ncelery_app\n", "scripts/price/update.py", "full"),
        ("app\n../escape\n", "app/service.py", "full"),
    ],
)
def test_multiple_source_directories_control_selection(
    tmp_path, source_directory, changed, expected
):
    """여러 소스 디렉터리를 나열하면 포함된 수정만 선별하고 잘못된 항목이 있으면 전체 실행한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, changed)
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY=source_directory,
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == expected


@pytest.mark.parametrize(("seed", "expected"), [("true", "cached"), ("false", "full")])
def test_refresh_retains_baseline_when_tree_has_no_changes(tmp_path, seed, expected):
    """기준 커밋과 파일 차이가 없는 main 커밋에서는 refresh 시 통계를 다시 수집하지 않는다."""
    # given
    init_git_repo(tmp_path)
    source = tmp_path / "app/service.py"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("initial", encoding="utf-8")
    run_git(tmp_path, "add", ".")
    run_git(tmp_path, "commit", "-qm", "baseline")
    testmon_sha = run_git(tmp_path, "rev-parse", "HEAD")
    run_git(tmp_path, "commit", "--allow-empty", "-qm", "empty main commit")
    head = run_git(tmp_path, "rev-parse", "HEAD")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        REFRESH="true",
        SEED=seed,
        SOURCE_DIRECTORY="app",
        CACHE_KEY=f"key-{testmon_sha}",
        PR_BASE_SHA=head,
    )

    # then
    assert mode == expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("docs/guide.md", "selective"),
        ("README.md", "selective"),
        ("docs/required.md", "full"),
    ],
)
def test_ignore_paths_allow_selective_unless_forced_full(tmp_path, path, expected):
    """무시 경로의 변경은 선별 실행을 유지하되 전체 실행 경로가 우선한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, path)
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        FORCE_FULL_PATHS="app/config.py\ndocs/required.md\n",
        IGNORE_PATHS="docs/**\n*.md\n",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == expected


def test_only_ignored_paths_changed_returns_cached_on_pr(tmp_path):
    """PR에서 무시 경로만 바뀌었으면 테스트를 건너뛰도록 cached를 반환한다."""
    # given
    init_git_repo(tmp_path)
    doc = tmp_path / "docs/guide.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("v1", encoding="utf-8")
    run_git(tmp_path, "add", ".")
    run_git(tmp_path, "commit", "-qm", "baseline")
    testmon_sha = run_git(tmp_path, "rev-parse", "HEAD")

    doc.write_text("v2", encoding="utf-8")
    run_git(tmp_path, "commit", "-qam", "docs only")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        IGNORE_PATHS="docs/**\n",
        CACHE_KEY=f"key-{testmon_sha}",
        PR_BASE_SHA=testmon_sha,
    )

    # then
    assert mode == "cached"


@pytest.mark.parametrize(("max_drift", "expected"), [("2", "seed"), ("3", "cached")])
def test_refresh_rebuilds_baseline_when_drift_reaches_limit(tmp_path, max_drift, expected):
    """refresh 시 누적 변경 파일 수가 max-drift-files 이상이면 기준 통계를 새로 수집한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/other.py")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        REFRESH="true",
        SEED="true",
        MAX_DRIFT_FILES=max_drift,
        SOURCE_DIRECTORY="app",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=run_git(tmp_path, "rev-parse", "HEAD"),
    )

    # then
    assert mode == expected


@pytest.mark.parametrize(
    ("allow_added", "path", "expected"),
    [
        ("true", "app/new_service.py", "selective"),
        ("true", "app/service/__init__.py", "full"),
        ("true", "app/dto.py", "full"),
        ("false", "app/new_service.py", "full"),
    ],
)
def test_allow_added_source_option_respects_force_full_paths(tmp_path, allow_added, path, expected):
    """allow-added-source를 켜도 __init__.py 추가와 전체 실행 경로는 전체 실행으로 폴백한다."""
    # given
    commits = create_repo_with_main_and_pr_commits(tmp_path, "app/service.py")
    added = tmp_path / path
    added.parent.mkdir(parents=True, exist_ok=True)
    added.write_text("added = 1\n", encoding="utf-8")
    run_git(tmp_path, "add", path)
    run_git(tmp_path, "commit", "-qm", "add source file")
    write_valid_testmondata(tmp_path)

    # when
    mode = run_select(
        tmp_path,
        SEED="false",
        SOURCE_DIRECTORY="app",
        ALLOW_ADDED_SOURCE=allow_added,
        FORCE_FULL_PATHS="app/dto.py\napp/config.py\n",
        CACHE_KEY=f"key-{commits.testmon_sha}",
        PR_BASE_SHA=commits.pr_base_sha,
    )

    # then
    assert mode == expected
