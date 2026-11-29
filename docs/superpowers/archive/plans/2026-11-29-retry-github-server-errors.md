# GitHub API の一時的なサーバーエラーのリトライ 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 安全に再送できる GitHub API リクエストが 5xx か通信エラーで失敗したとき、ジッター付き指数バックオフで再送する。

**Architecture:** `GitHub._request()` のリトライループに、レート制限とは別の分岐として 5xx と `httpx.TransportError` の再送を加える。再送してよいかは呼び出し側がキーワード引数で指定し、GET は常に再送可とする。乱数はコンストラクタで差し替えられるようにする。

**Tech Stack:** Python 3.13、httpx、pytest（`httpx.MockTransport`）

**Spec:** `docs/superpowers/archive/specs/2026-11-29-retry-github-server-errors-design.md`

## Global Constraints

- 再送するのは GET、PATCH（`update_issue()`）、GraphQL クエリ（`duplicate_canonical()`）だけ。`create_issue()`、`comment()`、`ensure_labels()` のラベル作成 POST は再送しない。
- 再送の対象はステータス 500、502、503、504 と `httpx.TransportError`。
- n 回目（0 始まり、レート制限の再送も含めた通しの `attempt`）の再送前に `rand() * min(30.0, 2.0 * 2**n)` 秒待つ。
- 再送回数の上限は既存の `_MAX_RETRIES = 3` をレート制限と共有する。
- 上限に達したら最後のレスポンスを返し（呼び出し側の `raise_for_status()` が例外を出す）、通信エラーなら最後の例外をそのまま送出する。
- レート制限の判定と待ち時間、書き込みの間隔調整は変えない。
- ログには何も出さない。変更は `src/continuum_github/github.py` と `tests/test_github.py` に留める。

## Review Focus

- 作成系 POST が 5xx や通信エラーを受けたとき: 1 回で失敗し、Issue やコメントが二重にできないこと。Task 1 の `test_creation_posts_do_not_retry_server_errors` と `test_creation_post_transport_error_raises_immediately` で固定する。
- 再送対象外の 5xx（501 など）: 再送せずすぐ失敗すること。`test_unlisted_server_error_is_not_retried` で固定する。
- レート制限と 5xx が同じ呼び出しで続いたとき: 合計の再送回数が 3 回を超えず、バックオフの指数が通しの回数で進むこと。`test_rate_limit_and_server_error_share_attempts` で固定する。
- 通信エラーが続いたとき: 4 回試した後に元の例外型のまま送出すること。`test_transport_error_raises_after_retries` で固定する。
- 本番の既定値: 乱数を渡さないときは `random.random` を使い、待ち時間が 0〜上限に収まること。`test_backoff_delay_scales_and_caps` で式を固定する。

---

### Task 1: 5xx と通信エラーのジッター付きバックオフ再送

**Files:**
- Modify: `src/continuum_github/github.py`（定数、`_backoff_delay()`、`GitHub.__init__`、`update_issue()`、`duplicate_canonical()`、`_request()`）
- Test: `tests/test_github.py`

**Interfaces:**
- Consumes: なし
- Produces:
  - `_RETRYABLE_STATUSES: frozenset[int] = frozenset({500, 502, 503, 504})`
  - `_BACKOFF_BASE = 2.0`、`_BACKOFF_CAP = 30.0`
  - `_backoff_delay(attempt: int, rand: Callable[[], float]) -> float`
  - `GitHub.__init__(..., now: Callable[[], float] = time.time, rand: Callable[[], float] = random.random)`
  - `GitHub._request(self, method: str, url: str, *, retry_errors: bool = False, **kwargs: Any) -> httpx.Response`

- [ ] **Step 1: テストの補助関数を更新する**

`tests/test_github.py` の `_paced_github()` に `rand=lambda: 0.5` を渡す。`from continuum_github.github import GitHub` に `_backoff_delay` を加える。既存の `test_errors_raise_http_status_error` の handler が返すステータスを 500 から 422 に変える。500 のままだと、変更後に `issues()`、`update_issue()`、`duplicate_canonical()` が実際に `time.sleep` してしまうため。

- [ ] **Step 2: 失敗するテストを書く**

`tests/test_github.py` の末尾に追加する。どれも `_FakeTime()` と `_paced_github(handler, fake)` を使う。handler は呼び出しを `calls` に記録する。

```python
def test_backoff_delay_scales_and_caps() -> None:
    assert _backoff_delay(0, lambda: 1.0) == 2.0
    assert _backoff_delay(2, lambda: 1.0) == 8.0
    assert _backoff_delay(5, lambda: 1.0) == 30.0
    assert _backoff_delay(1, lambda: 0.0) == 0.0


def test_get_retries_server_error_with_backoff() -> None:
    # 1 回目は 503、2 回目は 200 [] を返す handler で gh.issues() を呼ぶ。
    assert gh.issues() == []
    assert len(calls) == 2
    assert fake.sleeps == [1.0]


def test_server_error_backoff_doubles_then_gives_up() -> None:
    # 常に 504 を返す handler で gh.issues() を呼ぶ。
    with pytest.raises(httpx.HTTPStatusError):
        gh.issues()
    assert len(calls) == 4
    assert fake.sleeps == [1.0, 2.0, 4.0]


def test_patch_retries_server_error() -> None:
    # 1 回目は 502、2 回目は 200 {} を返す handler で gh.update_issue(1, state="open") を呼ぶ。
    assert [r.method for r in calls] == ["PATCH", "PATCH"]
    assert fake.sleeps == [1.0]


def test_graphql_query_retries_server_error() -> None:
    # 1 回目は 504、2 回目は 200 で _graphql([{"canonical": {"number": 7,
    # "repository": {"nameWithOwner": "example-org/continuum"}}}]) を返す。
    assert gh.duplicate_canonical(1) == 7
    assert len(calls) == 2
    assert fake.sleeps == [1.0]


def test_creation_posts_do_not_retry_server_errors() -> None:
    # GET（ラベル一覧）は 200 [] を返し、POST は常に 504 を返す handler。
    # 書き込み間隔の待ちと区別するため min_write_interval=0 で直接作る。
    fake = _FakeTime()
    gh = GitHub(
        _client(handler),
        "example-org/continuum",
        min_write_interval=0,
        sleep=fake.sleep,
        rand=lambda: 0.5,
    )
    for call in (
        lambda: gh.create_issue("t", "b", ["new"]),
        lambda: gh.comment(1, "b"),
        lambda: gh.ensure_labels({"new": ("1D76DB", "New finding")}),
    ):
        with pytest.raises(httpx.HTTPStatusError):
            call()
    assert [r.method for r in calls if r.method == "POST"] == ["POST"] * 3
    assert fake.sleeps == []


def test_unlisted_server_error_is_not_retried() -> None:
    # 常に 501 を返す handler で gh.issues() を呼ぶ。
    with pytest.raises(httpx.HTTPStatusError):
        gh.issues()
    assert len(calls) == 1
    assert fake.sleeps == []


def test_transport_error_retries_then_succeeds() -> None:
    # 1 回目は raise httpx.ConnectTimeout("t", request=request)、2 回目は 200 [] を返す。
    assert gh.issues() == []
    assert len(calls) == 2
    assert fake.sleeps == [1.0]


def test_transport_error_raises_after_retries() -> None:
    # 常に raise httpx.ReadTimeout("t", request=request) する handler で gh.issues() を呼ぶ。
    with pytest.raises(httpx.ReadTimeout):
        gh.issues()
    assert len(calls) == 4
    assert fake.sleeps == [1.0, 2.0, 4.0]


def test_creation_post_transport_error_raises_immediately() -> None:
    # 常に raise httpx.ConnectError("t", request=request) する handler で gh.comment(1, "b") を呼ぶ。
    with pytest.raises(httpx.ConnectError):
        gh.comment(1, "b")
    assert len(calls) == 1
    assert fake.sleeps == []


def test_rate_limit_and_server_error_share_attempts() -> None:
    # 1 回目は 429 Retry-After: 1、2 回目は 503、3 回目は 200 [] を返す handler で gh.issues() を呼ぶ。
    assert gh.issues() == []
    assert len(calls) == 3
    assert fake.sleeps == [1.0, 2.0]  # rate limit, then 0.5 * 2.0 * 2**1
```

- [ ] **Step 3: テストが失敗することを確認する**

Run: `uv run pytest -q tests/test_github.py`
Expected: FAIL。`ImportError: cannot import name '_backoff_delay'` で収集エラーになる。

- [ ] **Step 4: `github.py` を実装する**

`import random` を加え、Interfaces の定数と `_backoff_delay()` を定義する（`rand() * min(_BACKOFF_CAP, _BACKOFF_BASE * 2**attempt)`）。`GitHub.__init__` に `rand` を加えて `self._rand` に保存する。`update_issue()` と `duplicate_canonical()` の `_request()` 呼び出しに `retry_errors=True` を渡す。`_request()` は `retryable = retry_errors or method == "GET"` とし、各 `attempt` で次の順に判定する。

1. `self._client.request()` が `httpx.TransportError` を出したら、`retryable` かつ `attempt < _MAX_RETRIES` なら `_backoff_delay(attempt, self._rand)` だけ待って次へ、そうでなければそのまま送出する。
2. `attempt == _MAX_RETRIES` ならレスポンスを返す。
3. レート制限なら従来どおり `_retry_delay()` だけ待って次へ。
4. `retryable` かつステータスが `_RETRYABLE_STATUSES` に含まれるなら `_backoff_delay(attempt, self._rand)` だけ待って次へ。
5. それ以外はレスポンスを返す。

通信エラーで終わった書き込みも `self._last_write` を更新する（`try`/`finally`）。docstring を「pacing writes, retrying rate-limited responses, and retrying server and transport errors when retry_errors is set or the method is GET」の趣旨に直し、作成系 POST を再送しない理由（504 の後にサーバー側で処理済みのことがあり、再送すると重複する）を一文で書く。

- [ ] **Step 5: テストが通ることを確認する**

Run: `uv run pytest -q`
Expected: すべて PASS

- [ ] **Step 6: lint を通す**

Run: `git add -A && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files`
Expected: すべての hook が Passed

- [ ] **Step 7: コミットする**

```bash
git add src/continuum_github/github.py tests/test_github.py docs/superpowers/specs/2026-11-29-retry-github-server-errors-design.md docs/superpowers/plans/2026-11-29-retry-github-server-errors.md
git commit -m "fix: retry GitHub server and transport errors with jittered backoff"
```
