"""Checks on the setup guide."""

from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_setup_tells_upgraders_to_drop_the_kiro_secret() -> None:
    setup = (ROOT / "docs/setup.md").read_text()
    assert "kiro-api-key" in setup
    assert "gh secret delete KIRO_API_KEY --repo example-org/security-findings" in setup


def test_setup_tells_upgraders_to_keep_japanese() -> None:
    setup = (ROOT / "docs/setup.md").read_text()
    assert (
        "gh variable set LANGUAGE --repo example-org/security-findings --body ja_JP"
        in setup
    )
    for name in ("README.md", "docs/setup.md"):
        assert "Japanese visual report" not in (ROOT / name).read_text()


MODEL_ID = "global.openai.gpt-6.1-terra"


def test_docs_recommend_the_global_inference_profile() -> None:
    names = ("README.md", "docs/setup.md", "sync/action.yml", "report/action.yml")
    for name in names:
        text = (ROOT / name).read_text()
        assert "us.anthropic" not in text, name
        assert MODEL_ID in text, name
    setup = (ROOT / "docs/setup.md").read_text()
    assert (
        f"gh variable set BEDROCK_MODEL_ID --repo example-org/security-findings --body {MODEL_ID}"
        in setup
    )
    assert "runs only in US Regions" not in setup


def test_setup_raises_the_artifact_retention_to_the_report_action_days() -> None:
    setup = (ROOT / "docs/setup.md").read_text()
    action = (ROOT / "report/action.yml").read_text()
    assert "retention-days: 400" in action
    assert (
        "gh api -X PUT repos/example-org/security-findings/actions/permissions/"
        "artifact-and-log-retention -F days=400"
    ) in setup


STATUSES_URL = (
    "https://docs.github.com/en/issues/tracking-your-work-with-issues/"
    "learning-about-issues/about-issue-statuses"
)


def test_readme_describes_issue_statuses_instead_of_state_labels() -> None:
    readme = (ROOT / "README.md").read_text()
    assert STATUSES_URL in readme
    assert "| State |" not in readme
    assert "Add `wip`" not in readme
    for status in ("Backlog", "In progress", "In review", "Done", "Not planned"):
        assert f"| {status}" in readme, status
    assert "Sync never sets Todo" in readme
    assert "issue statuses are not available" in readme
    for label in ("new", "pending", "wip"):
        assert (
            f"gh label delete {label} --repo example-org/security-findings --yes"
            in readme
        )


def test_setup_checks_issue_statuses_before_the_labels() -> None:
    setup = (ROOT / "docs/setup.md").read_text()
    check = setup.index("planning-statuses")
    assert setup.index("## 8. Create the GitHub labels") < check
    assert check < setup.index("continuum-github setup labels")
    assert STATUSES_URL in setup
    assert "creates the state," not in setup
