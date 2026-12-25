import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK_SCRIPT = REPO_ROOT / "reuse-main-test" / "check.sh"
COMMIT_SHA = "a" * 40


@pytest.mark.parametrize(
    "manifest",
    sorted(REPO_ROOT.glob("**/action.yml")),
    ids=lambda path: str(path.relative_to(REPO_ROOT)),
)
def test_action_manifests_are_valid_yaml(manifest):
    """모든 composite action 매니페스트가 유효한 YAML 매핑으로 파싱된다."""
    # given / when
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))

    # then
    assert isinstance(data, dict)
    assert "runs" in data


@pytest.mark.parametrize(
    "jobs_pages",
    [
        [
            {
                "jobs": [
                    {
                        "name": "unit-test",
                        "conclusion": "success",
                        "steps": [{"name": "Run Unit Test", "conclusion": "success"}],
                    }
                ]
            }
        ],
        [
            {
                "jobs": [
                    {
                        "name": "lint",
                        "conclusion": "success",
                        "steps": [{"name": "ruff", "conclusion": "success"}],
                    }
                ]
            },
            {
                "jobs": [
                    {
                        "name": "unit-test",
                        "conclusion": "success",
                        "steps": [{"name": "Run Unit Test", "conclusion": "success"}],
                    }
                ]
            },
        ],
    ],
    ids=["first-page", "second-page"],
)
def test_reuses_passing_main_run_and_writes_summary(tmp_path, jobs_pages):
    """같은 커밋의 main 테스트와 지정 단계가 성공하면 페이지 위치와 무관하게 재사용한다."""
    # given
    summary = tmp_path / "summary.md"
    fake_bin = install_fake_gh(
        tmp_path,
        runs_payload={"workflow_runs": [{"id": 12345, "conclusion": "success"}]},
        jobs_pages=jobs_pages,
    )

    # when
    reused = run_check(
        fake_bin,
        GITHUB_STEP_SUMMARY=str(summary),
        JOB_NAME="unit-test",
        STEP_NAME="Run Unit Test",
    )

    # then
    assert reused == "true"
    assert (
        summary.read_text(encoding="utf-8").strip()
        == "Reused [main full suite](https://github.com/alphaprime-dev/example/actions/runs/12345)"
    )


@pytest.mark.parametrize(
    ("runs_payload", "jobs_payload"),
    [
        ({"workflow_runs": []}, {"jobs": []}),
        ({"workflow_runs": [{"id": 12345, "conclusion": "failure"}]}, {"jobs": []}),
        (
            {"workflow_runs": [{"id": 12345, "conclusion": "success"}]},
            {
                "jobs": [
                    {
                        "name": "test",
                        "conclusion": "success",
                        "steps": [{"name": "test", "conclusion": "skipped"}],
                    }
                ]
            },
        ),
        (
            {"workflow_runs": [{"id": 12345, "conclusion": "success"}]},
            {
                "jobs": [
                    {
                        "name": "other-job",
                        "conclusion": "success",
                        "steps": [{"name": "test", "conclusion": "success"}],
                    }
                ]
            },
        ),
    ],
)
def test_does_not_reuse_when_main_test_step_did_not_succeed(tmp_path, runs_payload, jobs_payload):
    """main 실행이 없거나 실패했거나 테스트 단계가 생략됐으면 재사용하지 않는다."""
    # given
    fake_bin = install_fake_gh(tmp_path, runs_payload=runs_payload, jobs_pages=[jobs_payload])

    # when
    reused = run_check(fake_bin)

    # then
    assert reused == "false"


def test_does_not_reuse_when_gh_api_fails(tmp_path):
    """GitHub API 조회가 실패하면 안전하게 전체 테스트를 실행하도록 false를 반환한다."""
    # given
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    gh = fake_bin / "gh"
    gh.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)

    # when
    reused = run_check(fake_bin)

    # then
    assert reused == "false"


@pytest.mark.parametrize(
    ("event_name", "ref"),
    [
        ("pull_request", "refs/pull/1/merge"),
        ("push", "refs/heads/main"),
        ("schedule", "refs/heads/main"),
        ("workflow_dispatch", "refs/tags/v1.0.0"),
    ],
)
def test_skips_lookup_for_non_tag_events(tmp_path, event_name, ref):
    """태그 푸시가 아닌 이벤트에서는 API를 호출하지 않고 false를 반환한다."""
    # given
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    marker = tmp_path / "gh_called"
    gh = fake_bin / "gh"
    gh.write_text(f"#!/usr/bin/env bash\ntouch '{marker}'\nexit 1\n", encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)

    # when
    reused = run_check(fake_bin, GITHUB_EVENT_NAME=event_name, GITHUB_REF=ref)

    # then
    assert reused == "false"
    assert not marker.exists()


def install_fake_gh(
    tmp_path: Path,
    runs_payload: dict,
    jobs_pages: list[dict],
    *,
    workflow: str = "test.yaml",
    run_id: int = 12345,
) -> Path:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    runs_file = tmp_path / "runs.json"
    jobs_file = tmp_path / "jobs.json"
    runs_file.write_text(json.dumps(runs_payload), encoding="utf-8")
    jobs_text = "\n".join(json.dumps(page) for page in jobs_pages) + "\n"
    jobs_file.write_text(jobs_text, encoding="utf-8")

    expected_runs_url = (
        f"repos/alphaprime-dev/example/actions/workflows/{workflow}/runs"
        f"?branch=main&event=push&head_sha={COMMIT_SHA}&per_page=1"
    )
    expected_jobs_url = f"repos/alphaprime-dev/example/actions/runs/{run_id}/jobs"
    gh = fake_bin / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in\n'
        f'  "api {expected_runs_url}") cat "{runs_file}" ;;\n'
        f'  "api --paginate {expected_jobs_url}") cat "{jobs_file}" ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    return fake_bin


def run_check(fake_bin: Path, **env_overrides: str) -> str:
    env = {
        **os.environ,
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/tags/v1.0.0",
        "GITHUB_REPOSITORY": "alphaprime-dev/example",
        "GITHUB_SHA": COMMIT_SHA,
        "GITHUB_SERVER_URL": "https://github.com",
        "WORKFLOW": "test.yaml",
        "JOB_NAME": "test",
        "STEP_NAME": "test",
        **env_overrides,
    }
    return subprocess.check_output(["bash", CHECK_SCRIPT], env=env, text=True).strip()
