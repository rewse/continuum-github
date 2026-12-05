# 状態ラベルを Issue ステータスに置き換える実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** finding の Issue の状態を `new`、`wip`、`pending` のラベルから GitHub の Issue ステータスに移し、既存の Issue を sync が移行する。

**Architecture:** 新しいモジュール `statuses.py` がステータス名と `id` の対応（`StatusMap`）を持ち、`GitHub` クライアントが `planning-statuses` から作る。`reconcile.plan_sync` はラベルでなくステータスで状態を計画し、新しいモジュール `migrate.py` が計画の前に既存 Issue の移行を計画する。`run_sync` は移行を書き込み、メモリ上の Record を移行後の値にしてから計画する。

**Tech Stack:** Python 3、httpx、pytest、uv

**Spec:** `docs/superpowers/archive/specs/2026-12-05-issue-statuses-design.md`

## Global Constraints

- ステータス名の定数は `"Backlog"`、`"Todo"`、`"In progress"`、`"In review"`、`"Done"`、`"Not planned"`、`"Duplicate"`（GitHub の表記そのまま）。
- 照合は `id` で行う。実行のはじめに `GET /repos/{owner}/{repo}/planning-statuses` を名前で一度だけ引き、Backlog、In progress、In review のどれかが引けなければ `StatusUnavailable` で実行を失敗させる。REST に渡すのは名前。
- ラベルへのフォールバックは持たない。`STATUS_LABELS` と状態ラベルを書くコードはすべて消す。移行のために古いラベル名を読む定数だけを `migrate.py` に残す。
- 作成と更新で `status` を渡したら、応答の `status.name` が渡した名前と同じかを確かめ、違えば `StatusNotApplied`（`RuntimeError` のサブクラス）を投げる。ラベルが付かなかったときの `RuntimeError` と同じく、`_ISOLATED` には入れず実行を止める。
- ログに出すのは数だけ。例外のメッセージにも finding の内容を入れない。
- テストと例は `example.com`、`example-org`、`111122223333` だけを使う。
- 破壊的変更なので、リリースは minor を上げ、件名に破壊的変更とわかる語を入れる（例 `feat!: replace state labels with issue statuses`）。リリースは利用者の指示を待つ。

## Review Focus

- ステータスが `null` の open の Issue（機能が入る前からあり、ラベルもない）が未検出になったとき、`pending_from` が `None` のままだと、owner が付けた In review と区別できなくなる。`pending_from` には Backlog を入れること。Task 2 にテストがある。
- owner が In review の Issue を In progress に移したあとに再検出されたら、In progress のまま `pending_from` だけ消えること。Task 2 にテストがある。
- 移行が1件失敗しても、ほかの Issue の移行と計画は続くこと。失敗した Issue は次回移行し直す。Task 3 にテストがある。
- 移行した Issue に、同じ実行の計画が古いラベル（`new` など）を書き戻さないこと。Task 3 にテストがある。
- 重複先が bot 以外の Issue でも、Duplicate の `duplicate_issue_id` が引けること（`issues()` の全件から `id` を引く）。Task 3 にテストがある。

---

### Task 1: ステータスの対応表と GitHub クライアント

**Files:**
- Create: `src/continuum_github/statuses.py`
- Modify: `src/continuum_github/github.py`（`create_issue`、`update_issue`、新しい `status_map`）
- Modify: `src/continuum_github/records.py`（`Record` に欄を追加）
- Modify: `tests/fakes.py`（`FakeGitHub` にステータスを追加）
- Test: `tests/test_statuses.py`、`tests/test_github.py`、`tests/test_records.py`

**Interfaces:**
- Produces:
  - `statuses.BACKLOG`、`TODO`、`IN_PROGRESS`、`IN_REVIEW`、`DONE`、`NOT_PLANNED`、`DUPLICATE`（`str` 定数）
  - `class StatusUnavailable(RuntimeError)`、`class StatusNotApplied(RuntimeError)`
  - `@dataclass(frozen=True) class StatusMap: ids: Mapping[str, int]` と `def name_of(self, status_id: int | None) -> str | None`（対応表にない `id` と `None` は `None`）
  - `def status_map(planning: Sequence[Mapping[str, Any]]) -> StatusMap`（名前から `id` を引く。Backlog、In progress、In review のどれかがなければ `StatusUnavailable`）
  - `GitHub.status_map() -> StatusMap`（404 などの読めない応答も `StatusUnavailable`）
  - `GitHub.create_issue(title, body, labels, status: str) -> tuple[int, str]`
  - `GitHub.update_issue(number, *, ..., status: str | None = None, duplicate_issue_id: int | None = None) -> None`
  - `Record.issue_id: int`、`Record.status_id: int | None`、`Record.status_name: str | None`（Issue の `id` と `status` から読む）

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_statuses.py`:
- `test_status_map_reads_ids_by_name`: 7件の planning 応答（`{"id": 2, "name": "Backlog", "category": "backlog"}` など、spec の表の id ではなく任意の値でよい）から `ids[IN_REVIEW]` が正しい `id` になり、`name_of(その id)` が `"In review"`、`name_of(None)` と `name_of(999)` が `None`。
- `test_status_map_requires_backlog_in_progress_and_in_review`: 3つのどれかを除いた応答で `StatusUnavailable`。

`tests/test_github.py`（既存の httpx スタブの書き方に合わせる）:
- `test_status_map_raises_when_planning_statuses_is_missing`: 404 で `StatusUnavailable`。
- `test_create_issue_sends_status_and_checks_it`: リクエストの JSON に `"status": "Backlog"` が入り、応答の `status.name` が `"Backlog"` なら番号と URL を返す。
- `test_create_issue_raises_when_status_is_ignored`: 応答の `status` が `null` なら `StatusNotApplied`。
- `test_update_issue_sends_status_and_duplicate_issue_id`: `status="Duplicate", duplicate_issue_id=42` が JSON に入る。応答の `status.name` が違えば `StatusNotApplied`。`status` を渡さない更新では確かめない。

`tests/test_records.py`:
- `test_record_reads_issue_id_and_status`: `"id": 1001, "status": {"id": 4, "name": "In progress", "category": "started"}` から `issue_id == 1001`、`status_id == 4`、`status_name == "In progress"`。`"status": None` と `status` キーなしでは両方 `None`。

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run pytest -q tests/test_statuses.py tests/test_github.py tests/test_records.py`
Expected: FAIL（`continuum_github.statuses` がない、`status` 引数がない）

- [ ] **Step 3: 実装する**

`statuses.py` に上の定数、例外、`StatusMap`、`status_map` を置く。`GitHub.status_map` は `GET {base}/planning-statuses` を読み、`raise_for_status` の失敗と JSON がリストでない場合を `StatusUnavailable("issue statuses are not available")` にする。`update_issue` は `PATCH` の応答 JSON の `status.name` を確かめる。`FakeGitHub` は `status` を Issue の dict に `{"id", "name", "category"}` で入れ、`statuses` 属性で対応表を持ち、`status_map()` を返す。closed の Issue に `state` 付きで閉じたときは GitHub と同じく理由に合うステータスを入れる。

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run pytest -q`
Expected: 新しいテストは PASS。`create_issue` の呼び出し元（`sync._create`）は Task 2 で直すので、この時点で落ちるテストがあれば Step 3 で `status` に既定値を置かず、呼び出し元に `status=BACKLOG` を足して通す。

- [ ] **Step 5: GitHub の応答を実物で確かめる**

Run: `gh api -H 'X-GitHub-Api-Version: 2022-11-28' 'repos/<自分のリポジトリ>/issues?per_page=1' --jq '.[0].status | keys'`
Expected: `["category","id","name"]`。API バージョン `2022-11-28` のままで `status` が返ることを確かめる。返らなければ作業を止めて利用者に知らせる。出力はキー名だけで、Issue の内容は出さない。

- [ ] **Step 6: コミット**

```bash
git add src/continuum_github/statuses.py src/continuum_github/github.py src/continuum_github/records.py tests/fakes.py tests/test_statuses.py tests/test_github.py tests/test_records.py
git commit -m "feat: read and set issue statuses through the GitHub client"
```

### Task 2: 計画をステータスで行う

**Files:**
- Modify: `src/continuum_github/state.py`（`pending_from`）
- Modify: `src/continuum_github/reconcile.py`
- Modify: `src/continuum_github/render.py`（`STATUS_LABELS` を消し、`issue_labels` から状態ラベルを外す）
- Modify: `src/continuum_github/sync.py`（`_create` と `_apply` が `status` を渡す、`SyncCounts.pending` の数え方）
- Test: `tests/test_state.py`、`tests/test_reconcile.py`、`tests/test_render.py`、`tests/test_sync.py`

**Interfaces:**
- Consumes: Task 1 の `StatusMap`、定数、`Record.status_id`
- Produces:
  - `IssueState.pending_from: str | None = None`（マーカーに入る。古いマーカーも読める）
  - `Update.status: str | None = None`（設定するステータス名。変えないときは `None`）
  - `plan_sync(scans, records, canonicals, revalidations, statuses: StatusMap, site_domains=None, mention="") -> SyncPlan`（`statuses` は `revalidations` の次の位置引数）
  - `issue_labels(detection: Detection) -> list[str]`（重大度、ソース、repo、site、urgent の順）

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_reconcile.py` の `_record` はラベルの既定値 `("new",)` をやめ、`status: str | None = BACKLOG`（open の既定）を受けて `status_id` に変える。spec の表の各行を1テストにする:
- `test_first_miss_moves_to_in_review_and_remembers_status`: In progress の Issue が1回目の未検出で `Update.status == IN_REVIEW`、`state.pending_from == IN_PROGRESS`、`misses == 1`。
- `test_first_miss_of_issue_without_status_remembers_backlog`: `status=None` の open の Issue で `pending_from == BACKLOG`。
- `test_detection_restores_status_before_in_review`: In review で `pending_from=IN_PROGRESS` の Issue が再検出されて `Update.status == IN_PROGRESS`、`pending_from is None`。
- `test_detection_keeps_status_the_owner_changed`: `pending_from=BACKLOG` なのに In progress の Issue が再検出されて `Update.status is None`、`pending_from is None`。
- `test_in_review_set_by_owner_is_left_alone`: `pending_from=None` で In review の Issue が1回目の未検出で `Update.status is None`、`misses == 1`、`pending_from is None`。再検出でも `Update.status is None`。
- `test_second_miss_closes_as_done`: `Update.close == "completed"`、`Update.status == DONE`、`pending_from is None`。
- `test_withdrawn_close_sets_not_planned`: `Update.status == NOT_PLANNED`。
- `test_reopen_sets_backlog`（スキャンでの再オープンと `REVALIDATED_STILL` の両方）: `Update.status == BACKLOG`、`pending_from is None`。
- 既存の、ラベル `wip`、`pending`、`new` を確かめるテストはステータスの確認に書き換え、`add_labels` に状態ラベルが出ないことを確かめる。

`tests/test_state.py`: `pending_from` の往復と、`pending_from` が文字列でも `None` でもないマーカーが `None` になること。

`tests/test_render.py`: `issue_labels` が状態ラベルを含まない。

`tests/test_sync.py`: 作成で `status="Backlog"` を渡す。`_apply` が `Update.status` を `update_issue(status=...)` に渡す。`SyncCounts.pending` が In review にした更新の数になる。

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run pytest -q tests/test_state.py tests/test_reconcile.py tests/test_render.py tests/test_sync.py`
Expected: FAIL

- [ ] **Step 3: 実装する**

`_Draft` に `status: str | None`（`statuses.name_of(record.status_id)`）を持たせ、`set_status` はその値を変えるだけにする。`to_update` はレコードのステータスと違うときだけ `Update.status` に入れる。`do_close` は理由に応じて `DONE` か `NOT_PLANNED` を、`do_reopen` は `BACKLOG` を入れ、どちらも `pending_from=None` にする。`_note_owner_action` の `wip` の処理を消す。`_evaluate` は spec の「ステータスの決め方」のとおりにする。`_apply` は `Update.status` があれば `fields["status"]` に入れる。`run_sync` は `github.status_map()` を呼んで `plan_sync` に渡す（`GitHubLike` に `status_map` を足す）。`SyncCounts.pending` は `update.status == IN_REVIEW` の数にする。

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run pytest -q`
Expected: PASS（report のテストで状態ラベルを読むものは Task 4 で直す。この時点で落ちるなら、`report._status` はまだ残してよい）

- [ ] **Step 5: コミット**

```bash
git add src/continuum_github/state.py src/continuum_github/reconcile.py src/continuum_github/render.py src/continuum_github/sync.py tests/test_state.py tests/test_reconcile.py tests/test_render.py tests/test_sync.py
git commit -m "feat!: track finding issues with issue statuses instead of state labels"
```

### Task 3: 既存 Issue の移行

**Files:**
- Create: `src/continuum_github/migrate.py`
- Modify: `src/continuum_github/sync.py`（`run_sync` が移行を書き込む、`SyncCounts.migrated`）
- Modify: `src/continuum_github/cli.py`（`migrated=` の出力、`StatusUnavailable` の扱い）
- Test: `tests/test_migrate.py`、`tests/test_sync.py`、`tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1 の `StatusMap`、定数、`Record.issue_id`、`Record.status_id`、Task 2 の `IssueState.pending_from`
- Produces:
  - `LEGACY_LABELS = ("wip", "pending", "new")`（優先順）
  - `@dataclass(frozen=True) class Migration: number: int; status: str | None; duplicate_issue_id: int | None; remove_labels: frozenset[str]; state: IssueState`
  - `plan_migration(records: Sequence[Record], statuses: StatusMap, duplicate_ids: Mapping[int, int]) -> list[Migration]`（`duplicate_ids` は duplicate の Issue 番号から重複先 Issue の `id` への対応）
  - `SyncCounts.migrated: int = 0`

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_migrate.py`:
- `test_open_issue_takes_status_from_its_label`: Backlog の Issue で、`wip` は `IN_PROGRESS`、`new` は `BACKLOG` だが現在と同じなので `status is None`、`pending` は `IN_REVIEW` で `state.pending_from == BACKLOG`。どれも `remove_labels` にそのラベルが入る。
- `test_label_priority_is_wip_then_pending_then_new`: `{"new", "wip"}` で `IN_PROGRESS`、両方外す。
- `test_status_other_than_backlog_wins_over_label`: In progress の Issue に `pending` ラベルがあっても `status is None`、ラベルは外し、`pending_from` は入れない。
- `test_closed_issue_without_status_takes_it_from_close_reason`: completed は `DONE`、not_planned は `NOT_PLANNED`、duplicate は `DUPLICATE` と `duplicate_ids` の値。
- `test_duplicate_without_known_canonical_keeps_no_status`: `duplicate_ids` にない duplicate は `status is None`。ラベルがあればラベルだけ外す。
- `test_closed_issue_drops_leftover_labels`: Done の closed の Issue に残った `wip` を外す。
- `test_migrated_issue_needs_nothing`: ラベルがなくステータスがある Issue は計画に出ない。

`tests/test_sync.py`:
- `test_run_sync_migrates_before_planning`: `pending` ラベルの open の Issue が、同じ実行で In review になり、`labels` に状態ラベルを書き戻さない。`SyncCounts.migrated == 1`。
- `test_failed_migration_does_not_stop_the_run`: 1件目の移行の `update_issue` が `httpx.HTTPStatusError` を投げても、2件目は移行され、`failed == 1`。
- `test_duplicate_id_comes_from_any_issue`: 重複先が bot 以外の Issue のときも、その Issue の `id` が `duplicate_issue_id` に渡る。

`tests/test_cli.py`: 出力に `migrated=` が入る。`status_map` が `StatusUnavailable` を投げると、標準エラーに `issue statuses are not available` を出して終了コード 1。

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run pytest -q tests/test_migrate.py tests/test_sync.py tests/test_cli.py`
Expected: FAIL

- [ ] **Step 3: 実装する**

`run_sync` の順序は次のとおり。`github.issues()` を一度だけ読み、そこから `records` と `{number: id}` を作る。`status_map()`、`_canonicals` の順に呼ぶ。`duplicate_ids` は、`canonicals` か `state.merged_into` から重複先の番号を取り、`{number: id}` で `id` にする。続けて `plan_migration` を実行し、移行を1件ずつ `update_issue(labels=..., status=..., duplicate_issue_id=..., body=...)` で書く（`body` は `state` が変わったときだけ）。成功した Record は `dataclasses.replace` で、ラベル、`status_id`、`status_name`、`state` を移行後の値にする。失敗は `_ISOLATED` で数えて、元の Record のまま計画に進む。`cli.main` は `StatusUnavailable` を捕まえて、決まった文だけを出す。

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: コミット**

```bash
git add src/continuum_github/migrate.py src/continuum_github/sync.py src/continuum_github/cli.py tests/test_migrate.py tests/test_sync.py tests/test_cli.py
git commit -m "feat: migrate state labels and closed issues to issue statuses"
```

### Task 4: 週次レポート

**Files:**
- Modify: `src/continuum_github/report.py`（`_STATUS_ORDER` と `_status` を消し、`ReportItem.status` に `record.status_name or ""` を入れる）
- Modify: `src/continuum_github/cli.py`（`_build_report` が最初に `github.status_map()` を呼ぶ）
- Test: `tests/test_report.py`、`tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1 の `Record.status_name`、`GitHub.status_map`

- [ ] **Step 1: 失敗するテストを書く**

- `test_open_line_shows_issue_status`: In progress の Issue の行が `- #N [In progress] [high] [pentest] ...` になる。
- `test_open_line_without_status_has_empty_tag`: `status_name=None` で `[]` になる。
- `test_open_items_keep_severity_then_number_order`: ステータスが違っても並びは重大度、番号の順のまま。
- `tests/test_cli.py`: `report build` で `StatusUnavailable` が出たら、sync と同じ文を出して終了コード 1。

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run pytest -q tests/test_report.py tests/test_cli.py`
Expected: FAIL

- [ ] **Step 3: 実装する**

上の Files のとおりに変える。`[]` の見た目は既存の `_line` のままでよい。

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: コミット**

```bash
git add src/continuum_github/report.py src/continuum_github/cli.py tests/test_report.py tests/test_cli.py
git commit -m "feat: show issue statuses in the weekly report"
```

### Task 5: setup とドキュメント

**Files:**
- Modify: `src/continuum_github/setup.py`（`_LABELS` から `new`、`wip`、`pending` を消す）
- Modify: `README.md`（「Handling an issue」「Issue states and labels」の表と状態遷移図、移行と古いラベルの削除）
- Modify: `docs/setup.md`（Issue ステータスが使えることを前提条件に書く）
- Test: `tests/test_setup.py`、`tests/test_docs.py`

- [ ] **Step 1: テストを直す**

`tests/test_setup.py` の状態ラベルの確認（`labels["pending"]` など）を、`new`、`wip`、`pending` が定義にないことの確認に変える。

- [ ] **Step 2: 実装とドキュメント**

README の書き直しの要点:
- 「Handling an issue」: 作業を始めたら In progress にする。それ以外の手順（クローズの仕方）はそのまま。
- 表の State の行を消し、状態はステータスで表すと書く。ステータスの表（Backlog、In progress、In review、Done、Not planned と、それを設定する主体）を spec の「ステータスの決め方」から作る。Todo は sync が触らないと書く。
- 状態遷移図をステータス名で書き直す。In review からの再検出は「In review にする前のステータスへ」と書く。
- 移行の節: sync が毎回、状態ラベルのある Issue とステータスのない closed の Issue を移行すること。移行が済んだら古い `new`、`wip`、`pending` のラベル定義は手で消してよいこと（`gh label delete new --yes` など）。
- ステータスが使えないリポジトリでは sync と report が失敗すること。

docs/setup.md: `setup labels` の手順の前に、Issue ステータスがリポジトリで使えること（Issue のヘッダーにステータスのドロップダウンがあること）を確かめる手順を置く。

README を書き終えたら `~/.agents/skills/humanizer/SKILL.md` に沿って文を見直す。

- [ ] **Step 3: 検証**

Run: `uv run pytest -q` と `uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files`（新しいファイルは先に `git add`）
Expected: どちらも PASS。`git status` で ruff format が直したファイルがないことを確かめる。

- [ ] **Step 4: コミット**

```bash
git add src/continuum_github/setup.py README.md docs/setup.md tests/test_setup.py tests/test_docs.py
git commit -m "docs: describe issue statuses and drop the state labels from setup"
```

### Task 6: マージとリリース

- [ ] **Step 1:** マージ前の最後のコミットで、spec と plan を `docs/superpowers/archive/specs/` と `docs/superpowers/archive/plans/` に移す。利用者の了承を得てから、ブランチを push して PR を作る。件名は `feat!: replace state labels with issue statuses`。CI が通ったら squash でマージする。
- [ ] **Step 2:** リリースは利用者の指示を待つ。指示があれば `main` を最新にして `make release-minor` を実行し、`git ls-remote --tags origin` でタグを確かめる。
