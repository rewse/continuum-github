"""Checks on the release workflow and the release notes configuration."""

import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
TAGGED_USE = re.compile(
    r"^(?P<repo>[\w.-]+/[\w.-]+)(/[\w./-]+)?@(?P<version>v\d+\.\d+\.\d+)$"
)
SHA_USE_LINE = re.compile(r"^\s*uses: \S+@[0-9a-f]{40}  # v\d+\.\d+\.\d+$")


def _unpinned_reusable_calls(text: str) -> list[str]:
    """Return reusable workflow calls not pinned to a SHA and `# vX.Y.Z`.

    The lockfile does not cover `jobs.<id>.uses`, so these keep SHA pins.
    """
    lines = text.splitlines()
    unpinned = []
    for job in (yaml.safe_load(text).get("jobs") or {}).values():
        use = job.get("uses")
        if use is None:
            continue
        matching = [line for line in lines if line.strip().startswith(f"uses: {use}")]
        if not all(SHA_USE_LINE.fullmatch(line) for line in matching):
            unpinned.append(use)
    return unpinned


def _load(name: str) -> dict[Any, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text())


def _steps(name: str) -> list[dict[str, Any]]:
    (job,) = _load(name)["jobs"].values()
    return job["steps"]


def _index(steps: list[dict[str, Any]], predicate: Any) -> int:
    (index,) = [i for i, step in enumerate(steps) if predicate(step)]
    return index


def test_release_runs_only_on_version_tags() -> None:
    workflow = _load("release.yml")
    assert workflow[True] == {"push": {"tags": ["v*"]}}


def test_release_has_only_contents_write() -> None:
    (job,) = _load("release.yml")["jobs"].values()
    assert job["permissions"] == {"contents": "write"}
    assert "environment" not in job


def test_release_does_not_publish_to_pypi() -> None:
    assert "pypi" not in (WORKFLOWS / "release.yml").read_text().lower()


def test_release_verifies_the_tag_and_uploads_the_build() -> None:
    runs = "\n".join(s.get("run", "") for s in _steps("release.yml"))
    assert "uv build" in runs
    assert "--verify-tag" in runs
    assert "dist/*" in runs


def test_release_sets_up_safe_chain_before_building() -> None:
    steps = _steps("release.yml")
    safe_chain = _index(
        steps, lambda s: s.get("uses", "").startswith("rewse/actions/setup-safe-chain@")
    )
    build = _index(steps, lambda s: "uv build" in s.get("run", ""))
    assert safe_chain < build


def test_release_uses_full_version_tags_locked_in_actions_lock() -> None:
    lock = yaml.safe_load((WORKFLOWS / "actions.lock").read_text())
    locked = set(lock["workflows"][".github/workflows/release.yml"])
    uses = [step["uses"] for step in _steps("release.yml") if "uses" in step]
    assert uses
    for use in uses:
        match = TAGGED_USE.fullmatch(use)
        assert match, use
        assert f"{match['repo']}@{match['version']}" in locked, use


def test_unpinned_reusable_calls_flag_tags_and_missing_comments() -> None:
    sha = "a" * 40
    text = (
        "jobs:\n"
        "  tagged:\n"
        "    uses: octo-org/repo/.github/workflows/a.yml@v1.0.0\n"
        "  bare:\n"
        f"    uses: octo-org/repo/.github/workflows/b.yml@{sha}\n"
        "  pinned:\n"
        f"    uses: octo-org/repo/.github/workflows/c.yml@{sha}  # v1.0.0\n"
    )
    assert _unpinned_reusable_calls(text) == [
        "octo-org/repo/.github/workflows/a.yml@v1.0.0",
        f"octo-org/repo/.github/workflows/b.yml@{sha}",
    ]


def test_workflows_pin_reusable_workflow_calls() -> None:
    calls = 0
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text()
        jobs = (yaml.safe_load(text).get("jobs") or {}).values()
        calls += sum(1 for job in jobs if "uses" in job)
        assert _unpinned_reusable_calls(text) == [], path.name
    assert calls


def test_release_keeps_expressions_out_of_run_scripts() -> None:
    for step in _steps("release.yml"):
        assert "${{" not in step.get("run", ""), step.get("name")


def test_release_checks_the_tag_against_the_built_version() -> None:
    steps = _steps("release.yml")
    build = _index(steps, lambda s: "uv build" in s.get("run", ""))
    check = _index(
        steps,
        lambda s: (
            "dist/continuum_github-${TAG_NAME#v}-py3-none-any.whl" in s.get("run", "")
        ),
    )
    create = _index(steps, lambda s: "gh release create" in s.get("run", ""))
    assert build < check < create
    assert steps[check]["env"] == {"TAG_NAME": "${{ github.ref_name }}"}


def test_release_notes_skip_version_bumps() -> None:
    parsers = tomllib.loads((ROOT / "cliff.toml").read_text())["git"]["commit_parsers"]
    assert {"message": "^chore: bump version", "skip": True} in parsers
