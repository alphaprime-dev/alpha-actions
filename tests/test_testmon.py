import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SELECT_SCRIPT = Path(__file__).resolve().parents[1] / "pytest-testmon/select.sh"
PREFIX = "testmon-v2-Linux-X64-Python 3.14.4-lock-"


baseline_fallback = pytest.mark.parametrize(
    ("event", "ref", "expected"),
    [("pull_request", "refs/pull/1/head", "full"), ("push", "refs/heads/main", "seed")],
)


def test_pr_uses_merge_parent_and_leaves_selection_to_testmon(repo):
    """Python 파일을 추가한 PR에서도 main 기준 커밋의 조상 커밋에서 수집한 통계로 테스트를 선별한다.

    PR 실행 결과로는 통계를 갱신하지 않는다.
    """
    # Given
    baseline = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "--allow-empty", "-qm", "main")
    git(repo, "checkout", "-qb", "feature")
    (repo / "new_module.py").write_text("value = 1")
    git(repo, "add", "new_module.py")
    git(repo, "commit", "-qm", "add module")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "--no-ff", "-qm", "merge", "feature")

    # When
    outputs, env = select(repo, CACHE_KEY=f"{PREFIX}{baseline}-1-1", PR_BASE_SHA="0" * 40)

    # Then
    assert outputs == {"mode": "selective", "baseline": baseline}
    assert "PYTEST_ADDOPTS=-q --testmon-nocollect\n" in env
    assert baseline in (repo / "summary").read_text()
    assert (repo / ".testmondata").read_bytes() == b"seed"


@pytest.mark.parametrize(
    ("event", "ref", "base"),
    [
        ("push", "refs/tags/v1.0.0", ""),
        ("push", "refs/heads/feature", ""),
        ("workflow_dispatch", "refs/heads/main", ""),
        ("pull_request", "refs/pull/2/merge", "release"),
    ],
)
def test_other_events_run_full_without_changing_pytest(repo, event, ref, base):
    """배포 태그와 선별 대상이 아닌 이벤트는 기존 pytest 환경으로 전체 실행한다."""
    # When / Then
    assert select(repo, event, ref, GITHUB_BASE_REF=base) == ({"mode": "full"}, "")


@baseline_fallback
@pytest.mark.parametrize("invalid", ["", "invalid", f"{PREFIX}{'a' * 40}-1-1"])
def test_missing_malformed_or_unknown_baseline(repo, event, ref, expected, invalid):
    """호환 통계가 없으면 PR은 전체 실행하고 main은 통계를 다시 수집한다."""
    # When
    outputs, _ = select(repo, event, ref, CACHE_KEY=invalid)
    # Then
    assert outputs["mode"] == expected


@baseline_fallback
def test_corrupted_baseline_never_selects(repo, event, ref, expected):
    """통계가 손상되면 PR과 main 모두 전체 테스트를 실행한다."""
    # Given
    (repo / ".testmondata").write_bytes(b"tampered")
    # When
    outputs, _ = select(repo, event, ref)
    # Then
    assert outputs["mode"] == expected


@baseline_fallback
def test_forced_data_change_runs_all_tests(repo, event, ref, expected):
    """전체 실행 경로에 데이터가 추가되면 PR과 main 모두 선별하지 않는다."""
    # Given
    baseline = git(repo, "rev-parse", "HEAD")
    (repo / "resources").mkdir()
    (repo / "resources/blocklist.json").write_text("[]")
    git(repo, "add", "resources")
    git(repo, "commit", "-qm", "change data")

    # When
    outputs, _ = select(
        repo,
        event,
        ref,
        CACHE_KEY=f"{PREFIX}{baseline}-1-1",
        FORCE_FULL_PATHS="config.py\nresources/**/*.json",
    )
    # Then
    assert outputs["mode"] == expected


@pytest.mark.parametrize(
    ("event", "mode", "option", "retained"),
    [("push", "update", "--testmon", True), ("schedule", "seed", "--testmon-noselect", False)],
)
def test_main_writes_fresh_key_even_for_same_commit(repo, event, mode, option, retained):
    """같은 커밋에서도 main push는 통계를 갱신하고 예약 실행은 새로 수집한다."""
    # Given
    head = git(repo, "rev-parse", "HEAD")
    # When
    outputs, env = select(repo, event, "refs/heads/main")
    # Then
    assert outputs["mode"] == mode
    assert outputs["key"] == f"{PREFIX}{head}-42-2"
    assert f"PYTEST_ADDOPTS=-q {option}\n" in env
    assert (repo / ".testmondata").exists() is retained
    assert (repo / ".testmondata.sha256").exists() is retained


def test_pr_rejects_cache_outside_base_history(repo):
    """PR 기준 커밋 이후에 생성된 통계는 사용하지 않는다."""
    # Given
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "--allow-empty", "-qm", "feature")
    # When / Then
    assert select(repo, ref="refs/pull/1/head", PR_BASE_SHA=base) == ({"mode": "full"}, "")


@pytest.mark.parametrize("event", ["push", "schedule"])
def test_wrong_checkout_cannot_publish_baseline(repo, event):
    """main 이벤트와 체크아웃한 커밋이 다르면 전체 실행하고 저장 키를 발급하지 않는다."""
    # Given
    commit = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "--allow-empty", "-qm", "different checkout")

    # When
    result = select(repo, event, "refs/heads/main", GITHUB_SHA=commit)

    # Then
    assert result == ({"mode": "full"}, "")
    assert "Checkout" in (repo / "summary").read_text()


@pytest.mark.parametrize(
    ("event", "ref"),
    [
        ("pull_request", "refs/pull/1/head"),
        ("push", "refs/heads/main"),
        ("schedule", "refs/heads/main"),
    ],
)
def test_install_failure_runs_full(repo, event, ref, capfd):
    """testmon 설치에 실패하면 pytest 환경을 유지하고 통계 저장 없이 전체 실행한다."""
    # Given
    (repo / "uv").write_text("#!/bin/sh\nexit 1\n")

    # When
    result = select(repo, event, ref)

    # Then
    assert result == ({"mode": "full"}, "")
    assert "::warning::" in capfd.readouterr().out
    assert "installation failed" in (repo / "summary").read_text()
    assert (repo / ".testmondata").read_bytes() == b"seed"


@baseline_fallback
def test_policy_change_invalidates_previous_baseline(repo, event, ref, expected):
    """데이터 변경 후 전체 실행 정책만 바뀌어도 이전 통계로 테스트를 생략하지 않는다."""
    # Given
    (repo / "data.json").write_text("[]")
    git(repo, "add", "data.json")
    git(repo, "commit", "-qm", "change data")
    baseline = git(repo, "rev-parse", "HEAD")
    (repo / "uv").write_text(f'#!/bin/sh\necho "{sys.executable}"\n')
    old_key = f"{resolve_runtime(repo, 'config.py')['prefix']}{baseline}-1-1"
    git(repo, "commit", "--allow-empty", "-qm", "change policy only")

    # When
    policy = "config.py\ndata.json"
    prefix = resolve_runtime(repo, policy)["prefix"]
    outputs, _ = select(
        repo, event, ref, CACHE_PREFIX=prefix, CACHE_KEY=old_key, FORCE_FULL_PATHS=policy
    )

    # Then
    assert not old_key.startswith(prefix)
    assert outputs["mode"] == expected


def test_runtime_failure_skips_testmon_on_main(repo, capfd):
    """Python 탐색에 실패하면 main에서도 저장 키 없이 전체 실행한다."""
    # Given
    (repo / "uv").write_text("#!/bin/sh\nexit 1\n")

    # When
    settings = resolve_runtime(repo, "")
    result = select(
        repo,
        "push",
        "refs/heads/main",
        CACHE_PREFIX=settings.get("prefix", ""),
        TESTMON_PYTHON=settings.get("python", ""),
    )

    # Then
    assert "::warning::" in capfd.readouterr().out
    assert result == ({"mode": "full"}, "")
    assert "Python runtime unavailable" in (repo / "summary").read_text()


def test_save_requires_matching_checkout_and_attempt(repo):
    """현재 커밋과 실행 시도가 일치할 때만 통계를 저장할 수 있다."""
    # Given
    manifest = yaml.safe_load((SELECT_SCRIPT.parent / "save/action.yml").read_text())
    verify = manifest["runs"]["steps"][0]["run"]
    baseline = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "--allow-empty", "-qm", "new main commit")
    sha = git(repo, "rev-parse", "HEAD")
    outputs, _ = select(repo, "push", "refs/heads/main", CACHE_KEY=f"{PREFIX}{baseline}-1-1")
    assert outputs["baseline"] == baseline
    env = {
        **os.environ,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": sha,
        "GITHUB_RUN_ID": "42",
        "GITHUB_RUN_ATTEMPT": "2",
        "CACHE_KEY": outputs["key"],
    }
    subprocess.run(["bash", "-ec", verify], cwd=repo, env=env, check=True)

    # When / Then
    with pytest.raises(subprocess.CalledProcessError):
        subprocess.run(
            ["bash", "-ec", verify], cwd=repo, env={**env, "GITHUB_RUN_ATTEMPT": "3"}, check=True
        )

    # And
    git(repo, "commit", "--allow-empty", "-qm", "different checkout")
    with pytest.raises(subprocess.CalledProcessError):
        subprocess.run(["bash", "-ec", verify], cwd=repo, env=env, check=True)


def resolve_runtime(repo, policy):
    manifest = yaml.safe_load((SELECT_SCRIPT.parent / "action.yml").read_text())
    runtime = manifest["runs"]["steps"][0]["run"]
    output = repo / "runtime"
    output.write_text("")
    env = {
        **os.environ,
        "PATH": f"{repo}:{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(output),
        "FORCE_FULL_PATHS": policy,
        "RUNTIME": "Linux-X64",
        "LOCK_HASH": "lock",
    }
    subprocess.run(["bash", "-ec", runtime], cwd=repo, env=env, check=True)
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "ci@example.com")
    git(tmp_path, "config", "user.name", "CI")
    git(tmp_path, "commit", "--allow-empty", "-qm", "baseline")
    (tmp_path / ".testmondata").write_bytes(b"seed")
    digest = hashlib.sha256(b"seed").hexdigest()
    (tmp_path / ".testmondata.sha256").write_text(f"{digest}  .testmondata\n")
    uv = tmp_path / "uv"
    uv.write_text("#!/bin/sh\nexit 0\n")
    uv.chmod(0o755)
    return tmp_path


def select(repo, event="pull_request", ref="refs/pull/1/merge", **overrides):
    output = repo / "output"
    env_file = repo / "env"
    output.write_text("")
    env_file.write_text("")
    head = git(repo, "rev-parse", "HEAD")
    env = {
        **os.environ,
        "PATH": f"{repo}:{os.environ['PATH']}",
        "GITHUB_EVENT_NAME": event,
        "GITHUB_REF": ref,
        "GITHUB_BASE_REF": "main",
        "GITHUB_SHA": head,
        "GITHUB_RUN_ID": "42",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_OUTPUT": str(output),
        "GITHUB_ENV": str(env_file),
        "GITHUB_STEP_SUMMARY": str(repo / "summary"),
        "RUNNER_TEMP": str(repo),
        "PYTEST_ADDOPTS": "-q",
        "PR_BASE_SHA": head,
        "CACHE_PREFIX": PREFIX,
        "TESTMON_PYTHON": "python",
        "CACHE_KEY": f"{PREFIX}{head}-10-1",
        "FORCE_FULL_PATHS": "",
        **overrides,
    }
    subprocess.run(["bash", SELECT_SCRIPT], cwd=repo, env=env, check=True)
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    return outputs, env_file.read_text()
