"""Checks on the sync and report composite actions."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
ACTIONS = ("report", "sync")
PINNED_USE = re.compile(r"^[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"@[0-9a-f]{40}  # v\d+\.\d+\.\d+$")
USE_LINE = re.compile(
    r"^\s*(?:- )?uses: (?P<action>[^@\s]+)@(?P<sha>[0-9a-f]{40})  # (?P<version>\S+)$",
    re.MULTILINE,
)
USE_REF_LINE = re.compile(
    r"^\s*(?:- )?uses: (?P<action>[^@\s]+)@(?P<ref>\S+)",
    re.MULTILINE,
)
WORKFLOWS = ROOT / ".github" / "workflows"


def _path(name: str) -> Path:
    return ROOT / name / "action.yml"


def _load(name: str) -> dict:
    return yaml.safe_load(_path(name).read_text())


def _steps(name: str) -> list[dict]:
    return _load(name)["runs"]["steps"]


def _step(name: str, step_name: str) -> dict:
    (step,) = [s for s in _steps(name) if s.get("name") == step_name]
    return step


def test_actions_declare_the_shared_inputs() -> None:
    for name in ACTIONS:
        inputs = _load(name)["inputs"]
        assert inputs["agent-space-id"]["required"] is True
        assert inputs["aws-region"]["default"] == "us-east-1"
        assert inputs["github-token"]["default"] == "${{ github.token }}"
        assert inputs["mention"]["default"] == ""
        assert inputs["report-repository"]["default"] == "${{ github.repository }}"
        assert inputs["targets"]["default"] == "targets.toml"
        assert inputs["bedrock-model-id"]["default"] == ""
        assert inputs["bedrock-region"]["default"] == ""
        assert "kiro" not in _path(name).read_text().lower()
        assert inputs["language"]["default"] == "en_US"
        assert "japanese" not in _path(name).read_text().lower()


def test_actions_are_composite_and_pin_every_use() -> None:
    for name in ACTIONS:
        action = _load(name)
        assert action["runs"]["using"] == "composite"
        uses = [s["uses"] for s in action["runs"]["steps"] if "uses" in s]
        assert uses
        assert all(PINNED_USE.match(u) for u in uses), uses
        lines = [
            line for line in _path(name).read_text().splitlines() if "uses:" in line
        ]
        assert all(VERSION_COMMENT.search(line) for line in lines), lines


def _workflow_versions(paths: list[Path] | None = None) -> dict[str, set[str]]:
    versions: dict[str, set[str]] = {}
    for path in paths if paths is not None else sorted(WORKFLOWS.glob("*.yml")):
        for match in USE_REF_LINE.finditer(path.read_text()):
            versions.setdefault(match["action"], set()).add(match["ref"])
    return versions


def test_workflow_versions_read_every_pinned_use(tmp_path: Path) -> None:
    workflow = tmp_path / "ci.yml"
    workflow.write_text(
        "    steps:\n"
        "      - uses: octo-org/tagged@v1.2.3  # a trailing note\n"
        f"      - uses: octo-org/pinned@{'a' * 40}  # v4.5.6\n"
    )
    assert _workflow_versions([workflow]) == {
        "octo-org/tagged": {"v1.2.3"},
        "octo-org/pinned": {"a" * 40},
    }


def test_actions_pin_shared_uses_at_the_workflows_locked_commits() -> None:
    # The composite actions cannot use the lockfile, so their SHA pins must
    # match the commits that actions.lock records for the same versions.
    deps = yaml.safe_load((WORKFLOWS / "actions.lock").read_text())["dependencies"]
    workflows = _workflow_versions()
    shared = 0
    for name in ACTIONS:
        for match in USE_LINE.finditer(_path(name).read_text()):
            action = match["action"]
            if action not in workflows:
                continue
            shared += 1
            assert workflows[action] == {match["version"]}, action
            repo = "/".join(action.split("/")[:2])
            entry = deps[f"{repo}@{match['version']}"]
            assert entry["commit"] == f"sha1-{match['sha']}", action
    assert shared


def test_actions_keep_expressions_out_of_run_scripts() -> None:
    for name in ACTIONS:
        runs = [s for s in _steps(name) if "run" in s]
        assert runs
        for step in runs:
            assert "${{" not in step["run"], step["name"]
            assert step["shell"] == "bash"


def test_actions_run_the_cli_from_the_action_checkout() -> None:
    for name in ACTIONS:
        cli_steps = [s for s in _steps(name) if "continuum-github" in s.get("run", "")]
        assert cli_steps
        for step in cli_steps:
            assert 'uv run --project "$GITHUB_ACTION_PATH/.." --no-sync' in step["run"]
            assert step["working-directory"] == "${{ github.workspace }}"
            env = step["env"]
            assert env["AWS_REGION"] == "${{ inputs.aws-region }}"
            assert env["AGENT_SPACE_ID"] == "${{ inputs.agent-space-id }}"
            assert env["GITHUB_TOKEN"] == "${{ inputs.github-token }}"
            assert env["MENTION"] == "${{ inputs.mention }}"
            assert env["REPORT_REPOSITORY"] == "${{ inputs.report-repository }}"
            if "publish" not in step["run"]:
                assert '--targets "$TARGETS"' in step["run"]
                assert env["TARGETS"] == "${{ inputs.targets }}"
        install = _step(name, "Install dependencies")["run"]
        assert install == (
            'uv sync --project "$GITHUB_ACTION_PATH/.." --locked --no-dev'
            " --safe-chain-skip-minimum-package-age"
        )


def test_sync_writes_sections_only_when_needed_and_enabled() -> None:
    sync = _step("sync", "Sync findings")
    assert sync["id"] == "sync"
    assert "continuum-github sync" in sync["run"]
    assert sync["env"]["BEDROCK_MODEL_ID"] == "${{ inputs.bedrock-model-id }}"
    sections = _step("sync", "Write issue sections")
    assert sections["if"] == (
        "steps.sync.outputs.needs-sections != '0' && inputs.bedrock-model-id != ''"
    )
    assert "continuum-github sections" in sections["run"]
    assert sections["env"]["BEDROCK_MODEL_ID"] == "${{ inputs.bedrock-model-id }}"
    assert sections["env"]["BEDROCK_REGION"] == "${{ inputs.bedrock-region }}"


def test_report_builds_html_only_when_enabled() -> None:
    enabled = "inputs.bedrock-model-id != ''"
    for name in ("Set up Node.js", "Install npm dependencies", "Upload HTML report"):
        assert _step("report", name)["if"] == enabled
    build = _step("report", "Build report")
    assert "if" not in build
    assert build["env"]["BEDROCK_MODEL_ID"] == "${{ inputs.bedrock-model-id }}"
    assert build["env"]["BEDROCK_REGION"] == "${{ inputs.bedrock-region }}"


def test_report_uploads_an_unzipped_html_artifact() -> None:
    action = _load("report")
    assert action["outputs"]["html-url"]["value"] == (
        "${{ steps.upload.outputs.artifact-url }}"
    )
    node = _step("report", "Set up Node.js")
    assert node["with"]["node-version"] == 24
    npm = _step("report", "Install npm dependencies")
    assert npm["run"] == 'npm ci --prefix "$GITHUB_ACTION_PATH/.." --ignore-scripts'
    build = _step("report", "Build report")
    assert '--out "$RUNNER_TEMP/report"' in build["run"]
    assert "VISUAL_EXPLAINER_DIR=" in build["run"]
    assert (
        '"$GITHUB_ACTION_PATH/../node_modules/visual-explainer/plugins/'
        'visual-explainer"' in build["run"]
    )
    upload = _step("report", "Upload HTML report")
    assert upload["id"] == "upload"
    assert upload["with"] == {
        "path": "${{ runner.temp }}/report/report.html",
        "archive": False,
        "retention-days": 400,
        "if-no-files-found": "warn",
    }
    publish = _step("report", "Publish report")
    assert '--dir "$RUNNER_TEMP/report" --html-url "$HTML_URL"' in publish["run"]
    assert publish["env"]["HTML_URL"] == "${{ steps.upload.outputs.artifact-url }}"


def test_actions_pass_the_language_only_to_model_steps() -> None:
    language = "${{ inputs.language }}"
    assert (
        _step("sync", "Write issue sections")["env"]["CONTINUUM_LANGUAGE"] == language
    )
    assert "CONTINUUM_LANGUAGE" not in _step("sync", "Sync findings")["env"]
    assert _step("report", "Build report")["env"]["CONTINUUM_LANGUAGE"] == language
    assert "CONTINUUM_LANGUAGE" not in _step("report", "Publish report")["env"]
