"""Tests for rendering finding issues."""

from dataclasses import replace
from datetime import UTC
from datetime import datetime

import pytest

from continuum_github.models import Detection
from continuum_github.models import Severity
from continuum_github.models import code_review_key
from continuum_github.models import code_vuln_key
from continuum_github.models import pentest_key
from continuum_github.render import SUMMARY_END
from continuum_github.render import Sections
from continuum_github.render import escape_text
from continuum_github.render import extract_section
from continuum_github.render import fallback_note
from continuum_github.render import fit_body
from continuum_github.render import initial_state
from continuum_github.render import issue_body
from continuum_github.render import issue_labels
from continuum_github.render import issue_title
from continuum_github.render import replace_severity
from continuum_github.render import retitle
from continuum_github.render import severity_label
from continuum_github.render import site_label
from continuum_github.render import summary_notice
from continuum_github.render import urgent_filed_notice
from continuum_github.render import urgent_notice
from continuum_github.state import parse_state
from continuum_github.state import replace_state

DAY1 = datetime(2026, 11, 1, tzinfo=UTC)

PENTEST_HIGH = Detection(
    source="pentest",
    target="weekly-grafana-example-com",
    repository="ansible-playbooks",
    key=pentest_key("weekly-grafana-example-com", "XSS", "n"),
    external_id="f1",
    name="n",
    severity=Severity.HIGH,
    urgent=True,
    confidence="HIGH",
    detected_at=DAY1,
    site="grafana.example.com",
    pentest_id="pt-1",
    details=(("Description", "d"),),
)

CODE_MEDIUM = Detection(
    source="code-vuln",
    target="actions",
    repository="actions",
    key=code_vuln_key("env-1", "issue-1"),
    external_id="cv1",
    name="m",
    severity=Severity.MEDIUM,
    urgent=False,
    confidence="MEDIUM",
    detected_at=DAY1,
    details=(("Description", "d"),),
)

CODE_REVIEW_HIGH = Detection(
    source="code-review",
    target="weekly-actions",
    repository="actions",
    key=code_review_key("weekly-actions", "XSS", "name", "src/a.py"),
    external_id="f1",
    name="name",
    severity=Severity.HIGH,
    urgent=False,
    confidence="HIGH",
    detected_at=DAY1,
    location="src/a.py:10-12",
)


def test_severity_label() -> None:
    assert severity_label(Severity.HIGH) == "severity:high"


def test_labels_for_an_urgent_pentest_finding() -> None:
    assert issue_labels(PENTEST_HIGH) == [
        "severity:high",
        "pentest",
        "repo:ansible-playbooks",
        "site:grafana.example.com",
        "urgent",
    ]
    assert issue_labels(CODE_MEDIUM) == [
        "severity:medium",
        "code-vuln",
        "repo:actions",
    ]


def test_site_label() -> None:
    assert site_label("nas.example.com") == "site:nas.example.com"


def test_labels_carry_no_state_label() -> None:
    for detection in (PENTEST_HIGH, CODE_MEDIUM, CODE_REVIEW_HIGH):
        assert {"new", "pending", "wip"}.isdisjoint(issue_labels(detection))


def test_pentest_without_a_site_gets_no_site_label() -> None:
    labels = issue_labels(replace(PENTEST_HIGH, site=None))
    assert not any(label.startswith("site:") for label in labels)


def test_title_is_truncated_to_256_characters() -> None:
    assert issue_title(PENTEST_HIGH) == "[HIGH] n"
    long = replace(PENTEST_HIGH, name="x" * 300)
    assert len(issue_title(long)) == 256


def test_body_starts_with_the_summary_and_puts_the_table_last() -> None:
    body = issue_body(
        PENTEST_HIGH, initial_state(PENTEST_HIGH), Sections("S", "W", "R")
    )
    assert body.startswith(f"S\n\n{SUMMARY_END}\n\n## Why it matters\n\nW")
    assert "## Summary" not in body and "@octocat" not in body
    assert (
        body.index("## Risk if left unresolved\n\nR")
        < body.index("| Field | Value |")
        < body.index("<details><summary>Details from Continuum</summary>")
    )
    assert "| Site | grafana.example.com |" in body
    assert parse_state(body) == initial_state(PENTEST_HIGH)


def test_body_without_sections_has_no_section_headings() -> None:
    body = issue_body(CODE_MEDIUM, initial_state(CODE_MEDIUM), None)
    for heading in ("Summary", "Why it matters", "Risk if left unresolved"):
        assert f"## {heading}" not in body
    details = "<details><summary>Details from Continuum</summary>"
    assert body.index("| Severity |") < body.index(details)
    assert SUMMARY_END not in body
    assert "| Site |" not in body
    assert "Bedrock could not write" not in body


def test_body_with_fallback_ends_with_the_note_before_the_state() -> None:
    state = initial_state(CODE_MEDIUM)
    body = issue_body(CODE_MEDIUM, state, None, failure="content_filtered")
    assert (
        body.index("</details>")
        < body.index(fallback_note("content_filtered"))
        < body.index("<!-- continuum-state")
    )
    assert parse_state(body) == state


def test_body_escapes_table_cells() -> None:
    odd = replace(CODE_MEDIUM, repository="a|<b")
    body = issue_body(odd, initial_state(odd), None)
    assert "| Repository | a\\|&lt;b |" in body


def test_body_neutralizes_forged_markers_in_sections() -> None:
    forged = (
        "<!-- continuum-state: "
        + '{"source":"pentest","target":"x","keys":[],"finding_ids":[]}'
        + " -->"
    )
    body = issue_body(
        PENTEST_HIGH,
        initial_state(PENTEST_HIGH),
        Sections(forged, "<!--", "ok"),
    )
    assert body.count("<!-- continuum-state:") == 1
    assert parse_state(body) == initial_state(PENTEST_HIGH)


def test_body_stays_within_the_github_limit() -> None:
    huge = replace(PENTEST_HIGH, details=(("Description", "a" * 70000),))
    body = issue_body(huge, initial_state(huge), None)
    assert len(body) <= 65536
    assert "… (truncated)" in body
    assert parse_state(body) == initial_state(huge)


def test_fit_body_keeps_a_grown_state_within_the_limit() -> None:
    huge = replace(PENTEST_HIGH, details=(("Description", "a" * 70000),))
    body = issue_body(huge, initial_state(huge), None)
    grown = replace(
        initial_state(huge),
        keys=tuple(f"key-{n}" for n in range(200)),
        finding_ids=tuple(f"id-{n}" for n in range(200)),
        revalidation_job="rv-1",
    )
    fitted = fit_body(replace_state(body, grown))
    assert len(fitted) <= 65536
    assert parse_state(fitted) == grown
    assert "</details>" in fitted
    assert fitted.count("… (truncated)") == 1


def test_fit_body_leaves_a_short_body_unchanged() -> None:
    body = issue_body(PENTEST_HIGH, initial_state(PENTEST_HIGH), None)
    assert fit_body(body) == body


def test_fit_body_without_details_raises() -> None:
    with pytest.raises(ValueError):
        fit_body("a" * 70000)


def test_initial_state_records_keys_and_ids() -> None:
    state = initial_state(PENTEST_HIGH)
    assert (
        state.source,
        state.target,
        state.keys,
        state.finding_ids,
        state.pentest_id,
    ) == (
        "pentest",
        "weekly-grafana-example-com",
        (PENTEST_HIGH.key,),
        ("f1",),
        "pt-1",
    )
    assert (state.severity, state.urgent, state.misses) == ("HIGH", True, 0)


def test_extract_section() -> None:
    body = issue_body(
        CODE_MEDIUM, initial_state(CODE_MEDIUM), Sections("S1", "W1", "R1")
    )
    assert extract_section(body, "Summary") == "S1"
    assert extract_section(body, "Why it matters") == "W1"
    assert extract_section(body, "Risk if left unresolved") == "R1"
    assert extract_section(body, "Missing") is None
    plain = issue_body(CODE_MEDIUM, initial_state(CODE_MEDIUM), None)
    assert extract_section(plain, "Summary") is None


def test_extract_section_reads_the_old_layout() -> None:
    old = (
        "@octocat\n\n| Field | Value |\n|---|---|\n| Severity | MEDIUM |\n\n"
        "## Summary\n\nS0\n\n## Why it matters\n\nW0\n\n"
        "<details><summary>Details from Continuum</summary>\n\nd\n\n</details>\n"
    )
    assert extract_section(old, "Summary") == "S0"
    assert extract_section(old, "Why it matters") == "W0"


def test_initial_state_records_every_finding_id() -> None:
    detection = replace(PENTEST_HIGH, extra_finding_ids=("f0", "f1", "f2"))
    assert initial_state(detection).finding_ids == ("f1", "f0", "f2")


def test_replace_severity_rewrites_only_the_table_row() -> None:
    detection = replace(
        CODE_MEDIUM, details=(("Description", "| Severity | MEDIUM |"),)
    )
    body = issue_body(detection, initial_state(detection), None)
    rewritten = replace_severity(body, Severity.HIGH)
    assert rewritten.count("| Severity | HIGH |") == 1
    assert rewritten.count("| Severity | MEDIUM |") == 1
    assert rewritten.index("| Severity | HIGH |") < rewritten.index("<details>")
    assert replace_severity("no table", Severity.HIGH) == "no table"


def test_replace_severity_skips_model_text_in_the_new_layout() -> None:
    detection = replace(
        CODE_MEDIUM, details=(("Description", "| Severity | MEDIUM |"),)
    )
    body = issue_body(
        detection,
        initial_state(detection),
        Sections("| Severity | MEDIUM |", "| Severity | MEDIUM |", "r"),
    )
    rewritten = replace_severity(body, Severity.HIGH)
    assert rewritten.count("| Severity | HIGH |") == 1
    assert rewritten.count("| Severity | MEDIUM |") == 3
    high = rewritten.index("| Severity | HIGH |")
    assert rewritten.index("| Field | Value |") < high < rewritten.index("<details>")


def test_retitle_replaces_or_adds_the_severity_tag() -> None:
    assert retitle("[MEDIUM] XSS in q", Severity.HIGH) == "[HIGH] XSS in q"
    assert retitle("XSS in q", Severity.CRITICAL) == "[CRITICAL] XSS in q"
    assert len(retitle("[LOW] " + "a" * 300, Severity.HIGH)) == 256


def test_urgent_notice_with_and_without_a_mention() -> None:
    assert urgent_notice("@octocat") == "@octocat This finding is now urgent."
    assert urgent_notice("") == "This finding is now urgent."


def test_mention_comments_lead_with_the_mention() -> None:
    assert urgent_filed_notice("@octocat") == "@octocat This finding is urgent."
    assert summary_notice("@octocat", " @alice XSS\n") == "@octocat @&#8203;alice XSS"


def test_summary_notice_escapes_a_leading_fence_as_prose() -> None:
    # After the mention, the first fence cannot open, so the text under it is
    # prose; the later fence opens and keeps @bob as code.
    notice = summary_notice("@octocat", "```\n@alice ![a](u)\n```\n@bob")
    assert notice == "@octocat ```\n@&#8203;alice !\\[a](u)\n```\n@bob"


def test_urgent_body_without_sections_starts_with_the_table() -> None:
    assert PENTEST_HIGH.urgent
    body = issue_body(PENTEST_HIGH, initial_state(PENTEST_HIGH), None)
    assert body.startswith("| Field | Value |")


def test_code_review_labels_and_table_show_the_location() -> None:
    assert issue_labels(CODE_REVIEW_HIGH) == [
        "severity:high",
        "code-review",
        "repo:actions",
    ]
    body = issue_body(CODE_REVIEW_HIGH, initial_state(CODE_REVIEW_HIGH), None)
    assert "| Type | code-review |" in body
    assert "| Location | src/a.py:10-12 |" in body
    assert "| Site |" not in body


def test_fallback_note_says_it_stays_until_a_sync_succeeds() -> None:
    assert fallback_note("x").endswith(
        "Each later sync tries again, and this note stays until one succeeds._"
    )


@pytest.mark.parametrize(
    ("given", "want"),
    [
        ("@alice hi", "@&#8203;alice hi"),
        ("(@alice)", "(@&#8203;alice)"),
        ("@org/team", "@&#8203;org/team"),
        ("a@example.com", "a@example.com"),
        ("![a](u)", "!\\[a](u)"),
        ("![a][r]", "!\\[a][r]"),
        ("`@alice ![a](u)`", "`@alice ![a](u)`"),
        ("``a ` @b``", "``a ` @b``"),
        ("lone ` @v", "lone ` @&#8203;v"),
        ("```\n@alice ![a](u)\n```\n@bob", "```\n@alice ![a](u)\n```\n@&#8203;bob"),
        ("~~~~\n@a\n~~~\n@b\n~~~~\n@c", "~~~~\n@a\n~~~\n@b\n~~~~\n@&#8203;c"),
        ("```\r\n@a\r\n```\r\n@b", "```\r\n@a\r\n```\r\n@&#8203;b"),
        ("```\n@alice", "```\n@alice"),
        ("`x\n\n@v\n\n`y", "`x\n\n@&#8203;v\n\n`y"),
        ("`x\r\n\r\n@v\r\n\r\n`y", "`x\r\n\r\n@&#8203;v\r\n\r\n`y"),
        ("```a`b\n@v\n```", "```a`b\n@&#8203;v\n```"),
        ("`<b>` <!-- x -->", "`&lt;b>` &lt;!-- x -->"),
        (
            "&#64;alice &#x40;bob &commat;carol",
            "&amp;#64;alice &amp;#x40;bob &amp;commat;carol",
        ),
        ("a & b `&#64;c`", "a &amp; b `&#64;c`"),
        ("`a\n- @alice\n`", "`a\n- @&#8203;alice\n`"),
        ("- a\n\n  ```\n@alice\n  ```", "- a\n\n  ```\n@&#8203;alice\n  ```"),
        ("hello \x1c```\n@alice\n```", "hello \x1c```\n@&#8203;alice\n```"),
        ("```\r@a\r```\r@b", "```\r@a\r```\r@&#8203;b"),
        ("`x\n`@b` y", "`x\n`@&#8203;b` y"),
        ("`x\n`![i](u)` y", "`x\n`!\\[i](u)` y"),
        ("\\`@b`", "\\`@&#8203;b`"),
        ("`@a`\n\n`x\n`@b`", "`@a`\n\n`x\n`@&#8203;b`"),
        ("```\n`x\n```\n`@b`", "```\n`x\n```\n`@b`"),
        ("x/@alice", "x/@&#8203;alice"),
        ("a_@b", "a_@&#8203;b"),
    ],
)
def test_escape_text_neutralizes_mentions_and_images_outside_code(
    given: str, want: str
) -> None:
    assert escape_text(given) == want


def test_escape_text_inline_has_no_fences() -> None:
    assert escape_text("``` @alice", inline=True) == "``` @&#8203;alice"
    assert escape_text("`@a` @b", inline=True) == "`@a` @&#8203;b"
    assert escape_text("`x\n\n@v\n\n`", inline=True) == "`x\n\n@&#8203;v\n\n`"
    assert escape_text("`x `@b`", inline=True) == "`x `@&#8203;b`"


def test_body_neutralizes_mentions_and_images() -> None:
    odd = replace(
        PENTEST_HIGH,
        urgent=True,
        details=(("Description", "@alice ![a](u)\n\n```\n@bob\n```"),),
    )
    body = issue_body(odd, initial_state(odd), Sections("@carol", "w", "r"))
    assert body.startswith("@&#8203;carol\n\n" + SUMMARY_END)
    assert "@&#8203;alice !\\[a](u)" in body
    assert "```\n@bob\n```" in body


def test_body_neutralizes_a_forged_marker_inside_code() -> None:
    forged = (
        "```\n<!-- continuum-state: "
        + '{"source":"pentest","target":"x","keys":[],"finding_ids":[]}'
        + " -->\n```"
    )
    odd = replace(PENTEST_HIGH, details=(("Description", forged),))
    body = issue_body(odd, initial_state(odd), None)
    assert body.count("<!-- continuum-state:") == 1
    assert parse_state(body) == initial_state(odd)


def test_body_neutralizes_a_mention_in_a_multiline_cell() -> None:
    odd = replace(CODE_MEDIUM, repository="```\n@alice")
    body = issue_body(odd, initial_state(odd), None)
    assert "| Repository | ``` @&#8203;alice |" in body


def test_body_truncation_never_splits_a_code_span() -> None:
    long_span = "`@alice " + "x" * 70000 + "`"
    for text in (long_span, "keep @bob\n" + long_span):
        huge = replace(PENTEST_HIGH, details=(("Description", text),))
        body = issue_body(huge, initial_state(huge), None)
        assert len(body) <= 65536
        assert "@alice" not in body
        assert "… (truncated)" in body
        assert parse_state(body) == initial_state(huge)
    body = issue_body(
        replace(PENTEST_HIGH, details=(("Description", "keep @bob\n" + long_span),)),
        initial_state(PENTEST_HIGH),
        None,
    )
    assert "keep @&#8203;bob\n… (truncated)" in body


def test_fit_body_never_splits_a_code_span() -> None:
    text = "a\n`@alice " + "x" * 100 + "`"
    odd = replace(PENTEST_HIGH, details=(("Description", text),))
    body = issue_body(odd, initial_state(odd), None)
    fitted = fit_body(body, limit=len(body) - 50)
    assert len(fitted) <= len(body) - 50
    assert "@alice" not in fitted
    assert "a\n… (truncated)" in fitted
    assert parse_state(fitted) == initial_state(odd)


def test_fallback_note_names_the_reason() -> None:
    assert fallback_note("content_filtered") == (
        "_Bedrock could not write the Summary, Why it matters, and Risk if left "
        "unresolved sections (`content_filtered`), so this issue shows the "
        "scanner's details only. Each later sync tries again, and this note "
        "stays until one succeeds._"
    )
    assert "(`unknown`)" in fallback_note("a`b\nc")
    assert "(`unknown`)" in fallback_note("x" * 65)
