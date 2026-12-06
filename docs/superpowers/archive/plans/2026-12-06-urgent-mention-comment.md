# urgent の通知に要約を出す Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** urgent な issue の mention を本文からコメントに移し、通知の 1 行目に Summary が出るようにする。本文は Summary を先頭に置く並びに変える。

**Architecture:** `render.issue_body` は mention を入れず、Summary の本文、終わりの印、Why it matters、Risk if left unresolved、表、Details の順に並べる。状態に `pending_mention` を足し、sync が作成時に立て、`fill_sections` がコメントを付けて下ろす。Bedrock がオフなら sync が作成直後にコメントする。

**Tech Stack:** Python 3、pytest、GitHub composite action（`sync/action.yml`）

**Spec:** `docs/superpowers/archive/specs/2026-12-06-urgent-mention-comment-design.md`

## Global Constraints

- Summary の終わりの印は `<!-- continuum-summary-end -->`。
- Bedrock がオフのとき、および Summary を書けなかったときのコメントは `<mention> This finding is urgent.`。
- Summary を書けたときのコメントは `<mention> <escape_text(summary.strip())>`。
- 後から urgent になったとき、urgent のまま再オープンしたときのコメント `<mention> This finding is now urgent.`（`urgent_notice`）は変えない。
- フォールバックの注記の文面は変えない。
- ワークフローのログに finding の内容を出さない。テストと例は `example.com`、`example-org`、`111122223333` だけを使う。

## Review Focus

- 旧形式の本文（先頭に mention、表、`## Summary` の見出し）からも週次レポートが Summary を読めること。Task 1 の `test_extract_section_reads_the_old_layout` で確かめる。
- 新形式の本文で、Why it matters にモデルが `| Severity | MEDIUM |` の行を書いても、severity の変更が表の行だけを書き換えること。Task 1 の `test_replace_severity_skips_model_text_in_the_new_layout` で確かめる。
- `pending_mention` のない旧い状態マーカーの urgent な issue に、`fill_sections` がコメントを付けないこと。Task 3 の `test_fill_sections_leaves_old_urgent_issues_uncommented` で確かめる。
- Summary が毎回失敗する urgent な issue に、コメントが 1 回だけ付くこと。Task 3 の `test_fill_sections_failure_notifies_once` で確かめる。
- `fill_sections` を待つ間に urgent でなくなった issue には、コメントが付かないこと。Task 2 の `test_downgraded_issue_drops_the_pending_mention` で確かめる。

---

### Task 1: 本文の並びと状態の印

**Files:**
- Modify: `src/continuum_github/state.py`（`IssueState`、`_OPTIONAL_CHECKS`）
- Modify: `src/continuum_github/render.py`（`issue_body`、`extract_section`、`replace_severity`、`add_mention` の削除、通知の文面）
- Modify: `src/continuum_github/sync.py`（`issue_body` の呼び出しから `mention` を外す、`_body` から `add_mention` を外す）
- Test: `tests/test_state.py`、`tests/test_render.py`、`tests/test_sync.py`、`tests/test_report.py`

**Interfaces:**
- Produces:
  - `IssueState.pending_mention: bool = False`
  - `render.SUMMARY_END = "<!-- continuum-summary-end -->"`
  - `render.issue_body(detection: Detection, state: IssueState, sections: Sections | None, failure: str | None = None) -> str`
  - `render.urgent_filed_notice(mention: str) -> str` は `f"{mention} This finding is urgent."` を返す（`mention` が空でないときだけ呼ばれる）
  - `render.summary_notice(mention: str, summary: str) -> str` は `f"{mention} {escape_text(summary.strip())}"` を返す
  - `render.add_mention` は削除する

- [ ] **Step 1: 状態のテストを足す**

`tests/test_state.py` の `test_full_state_round_trips` の `replace` に `pending_mention=True` を足す。`test_mistyped_fields_are_rejected` の不正な値の列に `good + ',"pending_mention":1'` を足す。次のテストを足す。

```python
def test_marker_without_pending_mention_reads_as_false() -> None:
    good = '"source":"pentest","target":"t","keys":["k"],"finding_ids":["f"]'
    state = parse_state("<!-- continuum-state: {" + good + "} -->")
    assert state is not None and state.pending_mention is False
```

- [ ] **Step 2: 本文のテストを書き直す**

`tests/test_render.py` で、すべての `issue_body(...)` 呼び出しから 4 番目の引数（`"@octocat"` または `""`）を外す。`add_mention` の import と `test_add_mention_adds_the_first_line_once`、`test_add_mention_is_idempotent_and_skips_an_empty_mention` を消す。`test_urgent_body_without_a_mention_starts_with_the_table` は `test_urgent_body_without_sections_starts_with_the_table` に名前を変え、`body.startswith("| Field | Value |")` を確かめる。`test_body_without_sections_has_no_section_headings` の `assert not body.startswith("@octocat")` は `assert SUMMARY_END not in body` に変える。`test_body_neutralizes_mentions_and_images_but_keeps_the_mention` は `test_body_neutralizes_mentions_and_images` に名前を変え、`body.startswith("@octocat\n")` の代わりに `body.startswith("@&#8203;carol\n\n" + SUMMARY_END)` を確かめ、`"## Summary\n\n@&#8203;carol"` の確認を消す。

`test_body_orders_sections_and_ends_with_state` を次に置き換える。

```python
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
```

`test_extract_section` を次に置き換え、旧形式のテストを足す。

```python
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
```

`test_replace_severity_rewrites_only_the_table_row` の後に次を足す。

```python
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
```

`test_urgent_notice_with_and_without_a_mention` の後に次を足す。

```python
def test_mention_comments_lead_with_the_mention() -> None:
    assert urgent_filed_notice("@octocat") == "@octocat This finding is urgent."
    assert summary_notice("@octocat", " @alice XSS\n") == "@octocat @&#8203;alice XSS"
```

- [ ] **Step 3: sync と report のテストを書き直す**

`tests/test_sync.py` で、すべての `issue_body(...)` 呼び出しから 4 番目の引数を外す。`test_newly_urgent_issue_gets_the_mention_once` は `test_newly_urgent_issue_gets_a_comment_and_no_body_mention` に名前を変え、本文の確認を次にする。

```python
    body = github.bodies[1]
    assert body.startswith("| Field | Value |")
    assert "@octocat" not in body
    assert github.comments == [(1, "@octocat This finding is now urgent.")]
    assert github.titles == {1: "[CRITICAL] t"}
```

`fill_sections` のテストで `"## Summary\n\nS" in github.bodies[1]` を確かめている 2 か所は、`github.bodies[1].startswith(f"S\n\n{SUMMARY_END}")` に変える（`SUMMARY_END` を import する）。

`tests/test_report.py` の `test_open_item_reads_the_summary_section` の後に次を足す。

```python
def test_open_item_reads_the_summary_of_the_new_layout() -> None:
    record = _rec(
        1,
        "severity:high",
        body=f"XSS in q.\n\n{SUMMARY_END}\n\n## Why it matters\n\nw",
    )
    (item,) = build_weekly([record], [], NOW).open_items
    assert item.summary == "XSS in q."
```

- [ ] **Step 4: テストが落ちることを確かめる**

Run: `uv run pytest -q tests/test_state.py tests/test_render.py tests/test_sync.py tests/test_report.py`
Expected: FAIL（`ImportError: cannot import name 'SUMMARY_END'` で収集が止まる）

- [ ] **Step 5: `state.py` に `pending_mention` を足す**

`IssueState` の最後に `pending_mention: bool = False` を足し、上に「An urgent issue filed before its sections, whose mention comment is not yet posted.」のコメントを付ける。`_OPTIONAL_CHECKS` に `"pending_mention": lambda value: isinstance(value, bool)` をアルファベット順で足す。

- [ ] **Step 6: `render.py` を直す**

- `SUMMARY_END`、`urgent_filed_notice`、`summary_notice` を足し、`add_mention` を消す。
- `_SECTION_HEADINGS` を `("Why it matters", "Risk if left unresolved")` にし、`_sections` は Summary の本文、`SUMMARY_END`、2 つの見出しの節を `"\n\n"` でつなぐ。
- `issue_body` から `mention` 引数をなくす。`head` は sections があればその節、続けて表、最後に `_DETAILS_OPEN` の順にする。docstring の mention の記述を消し、並びを書く。
- `extract_section`: `heading == "Summary"` で本文に `SUMMARY_END` があれば、その手前を `strip()` して返す。それ以外は今の見出しの探し方で、終わりを次の `## ` の行、`| Field | Value |` の行、`_DETAILS_OPEN` のうち最初のものにする。
- `replace_severity`: 本文に `SUMMARY_END` があれば、`_DETAILS_OPEN` より前（なければ本文の終わりまで）で `_SEVERITY_ROW_RE` に合う最後の行を置き換える。なければ今と同じく最初の行を置き換える。docstring に両方を書く。

- [ ] **Step 7: `sync.py` の呼び出しを直す**

`_create` と `fill_sections` の `issue_body(...)` から `mention` を外す。`_body` から `add_mention` の行と import を消し、docstring の「gets mention as its first line」を消す。`run_sync` と `fill_sections` の docstring から本文の mention の記述を消す（`fill_sections` の `mention` 引数は Task 3 で使うので残す）。

- [ ] **Step 8: テストが通ることを確かめる**

Run: `uv run pytest -q`
Expected: PASS（`tests/test_cli.py::test_sync_puts_the_configured_mention_on_an_urgent_issue` だけは本文の mention を確かめているので落ちる。Task 3 で書き直す。ほかに落ちるテストがあれば、本文に mention が入る前提のものだけ、このタスクの方針で直す）

- [ ] **Step 9: Commit**

```bash
git add src/continuum_github/state.py src/continuum_github/render.py src/continuum_github/sync.py tests/test_state.py tests/test_render.py tests/test_sync.py tests/test_report.py
git commit -m "feat: lead issue bodies with the summary and drop the body mention"
```

### Task 2: reconcile で `pending_mention` を下ろす

**Files:**
- Modify: `src/continuum_github/reconcile.py`（`_Draft.to_update`）
- Test: `tests/test_reconcile.py`

**Interfaces:**
- Consumes: `IssueState.pending_mention`（Task 1）

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_newly_urgent_issue_drops_the_pending_mention() -> None:
    record = _record(
        1, keys=("k1",), labels=("severity:medium",), pending_mention=True
    )
    (update,) = plan_sync(
        [_scan(found=(_det("k1", severity=Severity.HIGH, urgent=True),))],
        [record],
        {},
        {},
        STATUSES,
        mention="@octocat",
    ).updates
    assert update.comments == (urgent_notice("@octocat"),)
    assert update.state.pending_mention is False


def test_downgraded_issue_drops_the_pending_mention() -> None:
    record = _record(
        1,
        keys=("k1",),
        labels=("severity:high", "urgent"),
        severity="HIGH",
        urgent=True,
        pending_mention=True,
    )
    (update,) = plan_sync(
        [_scan(found=(_det("k1", severity=Severity.MEDIUM, urgent=False),))],
        [record],
        {},
        {},
        STATUSES,
        mention="@octocat",
    ).updates
    assert update.comments == ()
    assert (update.state.urgent, update.state.pending_mention) == (False, False)


def test_urgent_issue_keeps_the_pending_mention_without_a_comment() -> None:
    record = _record(
        1,
        keys=("k1",),
        labels=("severity:high", "urgent"),
        severity="HIGH",
        urgent=True,
        pending_mention=True,
    )
    plan = plan_sync(
        [_scan(found=(_det("k1", severity=Severity.HIGH, urgent=True),))],
        [record],
        {},
        {},
        STATUSES,
        mention="@octocat",
    )
    assert all(update.state.pending_mention for update in plan.updates)
```

`_record` が `pending_mention` を状態に渡せないなら、`_record` の `**state` で受けている形に合わせる。`_det` の引数名も既存のテストに合わせる。

- [ ] **Step 2: テストが落ちることを確かめる**

Run: `uv run pytest -q tests/test_reconcile.py -k pending_mention`
Expected: FAIL（最初の 2 つで `update.state.pending_mention` が True のまま）

- [ ] **Step 3: `_Draft.to_update` を直す**

再オープンのコメントを足した直後に、`self.state.urgent` が False か、`self.urgent_notice` が `self.comments` にあるとき `self.set(pending_mention=False)` にする。

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run pytest -q tests/test_reconcile.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/continuum_github/reconcile.py tests/test_reconcile.py
git commit -m "feat: clear the pending mention once sync notifies or the issue is no longer urgent"
```

### Task 3: 作成時と `fill_sections` のコメント

**Files:**
- Modify: `src/continuum_github/sync.py`（`_create`、`run_sync`、`fill_sections`）
- Modify: `src/continuum_github/cli.py`（`_sync`）
- Modify: `sync/action.yml`（Sync findings の `env`）
- Modify: `README.md:137`、`README.md:159`、`docs/setup.md:178`
- Test: `tests/test_sync.py`、`tests/test_cli.py`、`tests/test_actions.py`

**Interfaces:**
- Consumes: `IssueState.pending_mention`、`urgent_filed_notice`、`summary_notice`（Task 1）
- Produces: `run_sync(targets, github, pentest, code_vuln, code_review, mention: str = "", statuses: StatusMap | None = None, writes_sections: bool = False) -> SyncCounts`

- [ ] **Step 1: 作成時のテストを書く**

`tests/test_sync.py` に足す。

```python
def _urgent(key: str) -> Detection:
    return replace(_det(key), severity=Severity.CRITICAL, urgent=True)


def _create_urgent(writes_sections: bool, mention: str = "@octocat") -> FakeGitHub:
    github = FakeGitHub()
    detection = _urgent("k1")
    run_sync(
        TARGETS,
        github,
        FakePentest(
            scans={"weekly-x": _scan((detection,))}, detections={"f1": detection}
        ),
        FakeCodeVuln(),
        FakeCodeReview(),
        mention=mention,
        writes_sections=writes_sections,
    )
    return github


def test_urgent_issue_waits_for_its_sections_when_bedrock_is_on() -> None:
    github = _create_urgent(writes_sections=True)
    (body,) = github.bodies.values()
    assert "@octocat" not in body
    assert _state(body).pending_mention is True
    assert github.comments == []


def test_urgent_issue_gets_a_comment_at_once_when_bedrock_is_off() -> None:
    github = _create_urgent(writes_sections=False)
    (number,) = github.bodies
    assert github.comments == [(number, "@octocat This finding is urgent.")]
    assert _state(github.bodies[number]).pending_mention is False


def test_urgent_issue_without_a_mention_gets_no_comment() -> None:
    for writes_sections in (True, False):
        github = _create_urgent(writes_sections, mention="")
        (body,) = github.bodies.values()
        assert github.comments == []
        assert _state(body).pending_mention is False
```

`FakePentest` に `_scan` の候補の詳細を渡す方法が違えば、既存の作成テスト（`github.created` を確かめるもの）に合わせる。

- [ ] **Step 2: `fill_sections` のテストを書く**

```python
def _pending_item(**state: Any) -> dict[str, Any]:
    return _issue_item(
        1,
        keys=("k1",),
        labels=("severity:critical", "urgent"),
        severity="CRITICAL",
        urgent=True,
        **state,
    )


def test_fill_sections_comments_the_summary_once() -> None:
    github = FakeGitHub(issues=[_pending_item(pending_mention=True)])
    pentest = FakePentest(scans={}, detections={"f1": _urgent("k1")})
    model = FakeModel('{"summary": "S @alice", "why": "W", "risk": "R"}')
    assert (
        fill_sections(
            TARGETS, github, pentest, FakeCodeVuln(), FakeCodeReview(), model,
            mention="@octocat",
        )
        == 1
    )
    assert github.comments == [(1, "@octocat S @&#8203;alice")]
    state = _state(github.bodies[1])
    assert (state.sections, state.pending_mention) == (True, False)


def test_fill_sections_failure_notifies_once() -> None:
    github = FakeGitHub(issues=[_pending_item(pending_mention=True)])
    pentest = FakePentest(scans={}, detections={"f1": _urgent("k1")})
    model = FakeModel(None, "content_filtered")
    fill_sections(
        TARGETS, github, pentest, FakeCodeVuln(), FakeCodeReview(), model,
        mention="@octocat",
    )
    assert github.comments == [(1, "@octocat This finding is urgent.")]
    body = github.bodies[1]
    assert _state(body).pending_mention is False
    assert fallback_note("content_filtered") in body
    again = FakeGitHub(issues=[{**_pending_item(), "body": body}])
    fill_sections(
        TARGETS, again, pentest, FakeCodeVuln(), FakeCodeReview(), model,
        mention="@octocat",
    )
    assert again.comments == [] and again.bodies == {}


def test_fill_sections_leaves_old_urgent_issues_uncommented() -> None:
    github = FakeGitHub(issues=[_pending_item()])
    pentest = FakePentest(scans={}, detections={"f1": _urgent("k1")})
    model = FakeModel('{"summary": "S", "why": "W", "risk": "R"}')
    fill_sections(
        TARGETS, github, pentest, FakeCodeVuln(), FakeCodeReview(), model,
        mention="@octocat",
    )
    assert github.comments == []


def test_fill_sections_drops_the_pending_mention_without_a_mention() -> None:
    github = FakeGitHub(issues=[_pending_item(pending_mention=True)])
    pentest = FakePentest(scans={}, detections={"f1": _urgent("k1")})
    fill_sections(
        TARGETS, github, pentest, FakeCodeVuln(), FakeCodeReview(),
        FakeModel(None, "content_filtered"), mention="",
    )
    assert github.comments == []
    assert _state(github.bodies[1]).pending_mention is False
```

- [ ] **Step 3: CLI と action のテストを書き直す**

`tests/test_cli.py` の `test_sync_puts_the_configured_mention_on_an_urgent_issue` を `test_sync_defers_the_mention_when_bedrock_is_on` にし、設定に `"BEDROCK_MODEL_ID": "m1"` を足して、作成した本文に `@` を含む mention がなく `_state(...).pending_mention is True`（`parse_state` で読む）、`github.comments == []` を確かめる。同じ形で `BEDROCK_MODEL_ID` なしの `test_sync_comments_the_mention_when_bedrock_is_off` を足し、`github.comments == [(1, "<設定した mention> This finding is urgent.")]` を確かめる。

`tests/test_actions.py` の `test_sync_writes_sections_only_when_needed_and_enabled` で、`assert "BEDROCK_MODEL_ID" not in sync["env"]` を `assert sync["env"]["BEDROCK_MODEL_ID"] == "${{ inputs.bedrock-model-id }}"` に変える。

- [ ] **Step 4: テストが落ちることを確かめる**

Run: `uv run pytest -q tests/test_sync.py tests/test_cli.py tests/test_actions.py`
Expected: FAIL（`run_sync() got an unexpected keyword argument 'writes_sections'` など）

- [ ] **Step 5: `run_sync` と `_create` を直す**

`run_sync` に `writes_sections: bool = False` を足して `_create` に渡す。`_create` は `detection.urgent and mention` のとき、`writes_sections` なら `initial_state(detection)` を `pending_mention=True` にして本文に入れる。そうでなければ `create_issue` が返す番号に `urgent_filed_notice(mention)` をコメントする。docstring に、mention は urgent な issue のコメントに入り、Bedrock がオンなら Summary を書く時まで待つことを書く。

- [ ] **Step 6: `fill_sections` を直す**

`pending = state.pending_mention` を取り、`notify = pending and state.urgent and bool(mention)` とする。

- 成功時: `notify` なら `summary_notice(mention, sections.summary)` を先にコメントする。状態は `sections=True, pending_mention=False` にして本文を書き換える。
- 失敗時: `notify` なら `urgent_filed_notice(mention)` を先にコメントする。`pending` なら状態を `pending_mention=False` にする。本文の書き直しは、`pending` か、注記が本文にないときに行う。

コメントを本文の書き換えより先にする理由（コメントが失敗すると通知が飛ばない）を 1 行のコメントで書く。docstring の mention の記述を、コメントの規則に書き換える。

- [ ] **Step 7: CLI と action を直す**

`cli._sync` で `run_sync(..., settings.mention, statuses, writes_sections=settings.bedrock_model_id is not None)` にする。`sync/action.yml` の Sync findings の `env` に `BEDROCK_MODEL_ID: ${{ inputs.bedrock-model-id }}` をアルファベット順で足す。

- [ ] **Step 8: ドキュメントを直す**

`README.md:137` の `mention` 入力の説明を「Mention, such as `@example-user`, in the comment that announces an urgent issue; empty adds none」にする。`README.md:159` の 2 文目以降を、mention は本文に入れずコメントで通知すること、Bedrock がオンなら Summary を書いた時点で `<mention> <Summary>` を、書けなければ `<mention> This finding is urgent.` をコメントすること、オフなら作成時に後者をコメントすること、後から urgent になった issue には今のコメントが付くことに書き直す。`docs/setup.md:178` も「urgent issues get a comment that mentions it」にする。

- [ ] **Step 9: テストが通ることを確かめる**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 10: Commit**

```bash
git add src/continuum_github/sync.py src/continuum_github/cli.py sync/action.yml README.md docs/setup.md tests/test_sync.py tests/test_cli.py tests/test_actions.py
git commit -m "feat: mention urgent issues in a comment that carries the summary"
```

### Task 4: 検証とアーカイブ

**Files:**
- Move: `docs/superpowers/specs/2026-12-06-urgent-mention-comment-design.md` → `docs/superpowers/archive/specs/`
- Move: `docs/superpowers/plans/2026-12-06-urgent-mention-comment.md` → `docs/superpowers/archive/plans/`

- [ ] **Step 1: 全体の検証を走らせる**

Run: `uv run pytest -q && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files`
Expected: どちらも成功。lint と型の指摘は抑制せずに直す。

- [ ] **Step 2: spec と plan をアーカイブに移して Commit**

```bash
git mv docs/superpowers/specs/2026-12-06-urgent-mention-comment-design.md docs/superpowers/archive/specs/
git mv docs/superpowers/plans/2026-12-06-urgent-mention-comment.md docs/superpowers/archive/plans/
git commit -m "docs: archive the urgent mention comment spec and plan"
```

push と PR の作成はユーザーに確かめてから行う。Pullfrog が自動でマージすることがある。
