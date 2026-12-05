"""Tests for the GitHub client."""

import json
from collections.abc import Sequence

import httpx
import pytest

from continuum_github.github import GitHub
from continuum_github.github import _backoff_delay
from continuum_github.statuses import BACKLOG
from continuum_github.statuses import DUPLICATE
from continuum_github.statuses import IN_REVIEW
from continuum_github.statuses import StatusNotApplied
from continuum_github.statuses import StatusUnavailable


def _client(handler) -> httpx.Client:
    return httpx.Client(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
    )


def _github(handler) -> GitHub:
    return GitHub(_client(handler), "example-org/continuum", min_write_interval=0)


def _status(name: str) -> dict:
    return {"id": 3, "name": name, "category": "backlog"}


def _graphql(nodes) -> dict:
    return {"data": {"repository": {"issue": {"timelineItems": {"nodes": nodes}}}}}


def test_issues_skip_pull_requests_and_paginate() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=[{"number": 3}])
        assert request.url.path == "/repos/example-org/continuum/issues"
        assert request.url.params["state"] == "all"
        assert request.url.params["per_page"] == "100"
        return httpx.Response(
            200,
            json=[{"number": 1}, {"number": 2, "pull_request": {}}],
            headers={
                "Link": '<https://api.github.com/repos/example-org/continuum/issues?page=2>; rel="next"'
            },
        )

    assert [i["number"] for i in _github(handler).issues()] == [1, 3]


def test_create_issue_returns_number_and_url() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/repos/example-org/continuum/issues"
        return httpx.Response(
            201,
            json={
                "number": 7,
                "html_url": "u",
                "labels": [{"name": "new"}],
                "status": _status(BACKLOG),
            },
        )

    assert _github(handler).create_issue("t", "b", ["new"], BACKLOG) == (7, "u")


def test_create_issue_returns_number_and_checks_labels() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {
            "title": "t",
            "body": "b",
            "labels": ["new", "pentest"],
            "status": BACKLOG,
        }
        return httpx.Response(
            201,
            json={
                "number": 7,
                "html_url": "u",
                "labels": [{"name": "new"}],
                "status": _status(BACKLOG),
            },
        )

    with pytest.raises(RuntimeError, match="label not applied: pentest"):
        _github(handler).create_issue("t", "b", ["new", "pentest"], BACKLOG)


def test_status_map_reads_planning_statuses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/repos/example-org/continuum/planning-statuses"
        return httpx.Response(
            200,
            json=[
                {"id": 2, "name": "Backlog", "category": "backlog"},
                {"id": 4, "name": "In progress", "category": "started"},
                {"id": 5, "name": "In review", "category": "started"},
            ],
        )

    assert _github(handler).status_map().ids[IN_REVIEW] == 5


def test_status_map_raises_when_planning_statuses_is_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not Found"})

    with pytest.raises(StatusUnavailable):
        _github(handler).status_map()


def test_status_map_raises_when_planning_statuses_is_not_a_list() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": "unexpected"})

    with pytest.raises(StatusUnavailable):
        _github(handler).status_map()


def test_create_issue_sends_status_and_checks_it() -> None:
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(
            201,
            json={
                "number": 7,
                "html_url": "u",
                "labels": [{"name": "new"}],
                "status": _status(BACKLOG),
            },
        )

    assert _github(handler).create_issue("t", "b", ["new"], status=BACKLOG) == (
        7,
        "u",
    )
    assert sent[0]["status"] == "Backlog"


def test_create_issue_raises_when_status_is_ignored() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            201,
            json={
                "number": 7,
                "html_url": "u",
                "labels": [{"name": "new"}],
                "status": None,
            },
        )

    with pytest.raises(StatusNotApplied, match="status not applied: Backlog"):
        _github(handler).create_issue("t", "b", ["new"], status=BACKLOG)


def test_create_issue_without_status_neither_sends_nor_checks_it() -> None:
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(
            201,
            json={
                "number": 7,
                "html_url": "u",
                "labels": [{"name": "weekly-report"}],
                "status": None,
            },
        )

    assert _github(handler).create_issue("t", "b", ["weekly-report"]) == (7, "u")
    assert sent == [{"title": "t", "body": "b", "labels": ["weekly-report"]}]


def test_update_issue_sends_status_and_duplicate_issue_id() -> None:
    sent = []
    answers = [_status(DUPLICATE), _status(BACKLOG), None]

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"number": 7, "status": answers.pop(0)})

    gh = _github(handler)
    gh.update_issue(
        7,
        state="closed",
        state_reason="not_planned",
        status=DUPLICATE,
        duplicate_issue_id=42,
    )
    with pytest.raises(StatusNotApplied, match="status not applied: Duplicate"):
        gh.update_issue(7, status=DUPLICATE, duplicate_issue_id=42)
    # Without a status, the status in the response is not checked.
    gh.update_issue(7, body="b")
    assert sent == [
        {
            "state": "closed",
            "state_reason": "not_planned",
            "status": "Duplicate",
            "duplicate_issue_id": 42,
        },
        {"status": "Duplicate", "duplicate_issue_id": 42},
        {"body": "b"},
    ]


def test_update_issue_sends_only_given_fields() -> None:
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={})

    gh = _github(handler)
    gh.update_issue(7, labels=["pending"], state="closed", state_reason="completed")
    gh.update_issue(8, body="b")
    assert sent == [
        (
            "PATCH",
            "/repos/example-org/continuum/issues/7",
            {"labels": ["pending"], "state": "closed", "state_reason": "completed"},
        ),
        ("PATCH", "/repos/example-org/continuum/issues/8", {"body": "b"}),
    ]


def test_update_issue_sends_labels_as_list() -> None:
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={})

    _github(handler).update_issue(7, labels=("a", "b"))
    assert sent == [{"labels": ["a", "b"]}]


def test_comment_posts_body() -> None:
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(201, json={})

    _github(handler).comment(7, "hello")
    assert sent == [
        ("POST", "/repos/example-org/continuum/issues/7/comments", {"body": "hello"})
    ]


def test_duplicate_canonical_reads_graphql() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/graphql"
        query = json.loads(request.content)
        assert "MARKED_AS_DUPLICATE_EVENT" in query["query"]
        assert query["variables"] == {
            "owner": "example-org",
            "name": "continuum",
            "number": 9,
        }
        return httpx.Response(
            200,
            json=_graphql(
                [
                    {
                        "canonical": {
                            "number": 4,
                            "repository": {"nameWithOwner": "example-org/continuum"},
                        }
                    }
                ]
            ),
        )

    assert _github(handler).duplicate_canonical(9) == 4


def test_duplicate_canonical_matches_repository_case_insensitively() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_graphql(
                [
                    {
                        "canonical": {
                            "number": 4,
                            "repository": {"nameWithOwner": "Example-Org/Continuum"},
                        }
                    }
                ]
            ),
        )

    assert _github(handler).duplicate_canonical(9) == 4


def test_duplicate_canonical_ignores_other_repositories() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_graphql(
                [
                    {
                        "canonical": {
                            "number": 4,
                            "repository": {"nameWithOwner": "other/repo"},
                        }
                    }
                ]
            ),
        )

    assert _github(handler).duplicate_canonical(9) is None


@pytest.mark.parametrize(
    "payload",
    [
        _graphql([]),
        _graphql([{"canonical": None}]),
        # A pull request canonical matches no `... on Issue` fragment.
        _graphql([{"canonical": {}}]),
        {"data": {"repository": {"issue": None}}},
        {"data": None, "errors": [{"message": "boom"}]},
        {"errors": [{"message": "boom"}]},
    ],
)
def test_duplicate_canonical_returns_none_without_issue_canonical(payload) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    assert _github(handler).duplicate_canonical(9) is None


def test_ensure_labels_creates_only_missing() -> None:
    created = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/repos/example-org/continuum/labels"
            return httpx.Response(200, json=[{"name": "new"}])
        assert request.url.path == "/repos/example-org/continuum/labels"
        created.append(json.loads(request.content))
        return httpx.Response(201, json={})

    labels = {"new": ("1D76DB", "New finding"), "wip": ("FBCA04", "Being fixed")}
    assert _github(handler).ensure_labels(labels) == 1
    assert created == [{"name": "wip", "color": "FBCA04", "description": "Being fixed"}]


def test_ensure_labels_paginates_existing_labels() -> None:
    created = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            if request.url.params.get("page") == "2":
                return httpx.Response(200, json=[{"name": "wip"}])
            return httpx.Response(
                200,
                json=[{"name": "new"}],
                headers={
                    "Link": '<https://api.github.com/repos/example-org/continuum/labels?page=2>; rel="next"'
                },
            )
        created.append(json.loads(request.content))
        return httpx.Response(201, json={})

    labels = {"new": ("1D76DB", "New finding"), "wip": ("FBCA04", "Being fixed")}
    assert _github(handler).ensure_labels(labels) == 0
    assert created == []


def test_errors_raise_http_status_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={})

    gh = _github(handler)
    with pytest.raises(httpx.HTTPStatusError):
        gh.issues()
    with pytest.raises(httpx.HTTPStatusError):
        gh.update_issue(1, state="open")
    with pytest.raises(httpx.HTTPStatusError):
        gh.comment(1, "b")
    with pytest.raises(httpx.HTTPStatusError):
        gh.duplicate_canonical(1)


class _FakeTime:
    def __init__(self, wall: float = 0.0) -> None:
        self.now = 1000.0
        self.wall = wall
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def wall_clock(self) -> float:
        return self.wall + self.now - 1000.0

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _paced_github(handler, fake: _FakeTime) -> GitHub:
    return GitHub(
        _client(handler),
        "example-org/continuum",
        sleep=fake.sleep,
        clock=fake.clock,
        now=fake.wall_clock,
        rand=lambda: 0.5,
    )


def _ok_handler(request: httpx.Request) -> httpx.Response:
    if request.method == "GET":
        return httpx.Response(200, json=[])
    return httpx.Response(201, json={"number": 1, "html_url": "https://github.com/x"})


def test_consecutive_posts_are_paced() -> None:
    fake = _FakeTime()
    gh = _paced_github(_ok_handler, fake)
    gh.comment(1, "a")
    fake.now += 0.25
    gh.comment(1, "b")
    assert fake.sleeps == [pytest.approx(0.75)]


def test_get_requests_are_not_paced() -> None:
    fake = _FakeTime()
    gh = _paced_github(_ok_handler, fake)
    gh.comment(1, "a")
    gh.issues()
    gh.issues()
    assert fake.sleeps == []


def test_secondary_limit_with_retry_after_is_retried() -> None:
    fake = _FakeTime()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(403, headers={"Retry-After": "30"}, json={})
        return httpx.Response(
            201,
            json={
                "number": 5,
                "html_url": "https://github.com/x",
                "labels": [],
                "status": _status(BACKLOG),
            },
        )

    gh = _paced_github(handler, fake)
    assert gh.create_issue("t", "b", [], BACKLOG) == (5, "https://github.com/x")
    assert fake.sleeps == [30.0]
    assert len(calls) == 2


def test_429_waits_until_ratelimit_reset() -> None:
    fake = _FakeTime(wall=5000.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"X-RateLimit-Reset": "5042"})
        return httpx.Response(200, json=[])

    gh = _paced_github(handler, fake)
    assert gh.issues() == []
    assert fake.sleeps == [42.0]


def test_rate_limit_message_defaults_to_60_seconds() -> None:
    fake = _FakeTime()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                403, json={"message": "You have exceeded a Rate Limit"}
            )
        return httpx.Response(200, json=[])

    gh = _paced_github(handler, fake)
    gh.issues()
    assert fake.sleeps == [60.0]


def test_wait_is_capped_at_15_minutes() -> None:
    fake = _FakeTime()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "99999"})
        return httpx.Response(200, json=[])

    _paced_github(handler, fake).issues()
    assert fake.sleeps == [900.0]


def test_retry_after_as_an_http_date_waits_until_that_time() -> None:
    # 30 seconds before the Retry-After date below.
    fake = _FakeTime(wall=784111747.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                429, headers={"Retry-After": "Sun, 06 Nov 1994 08:49:37 GMT"}
            )
        return httpx.Response(200, json=[])

    _paced_github(handler, fake).issues()
    assert fake.sleeps == [30.0]


def test_an_unreadable_retry_after_falls_back_to_the_reset() -> None:
    fake = _FakeTime(wall=5000.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            headers = {"Retry-After": "soon", "X-RateLimit-Reset": "5042"}
            return httpx.Response(429, headers=headers)
        return httpx.Response(200, json=[])

    _paced_github(handler, fake).issues()
    assert fake.sleeps == [42.0]


def test_a_past_reset_still_waits_one_second() -> None:
    fake = _FakeTime(wall=5000.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"X-RateLimit-Reset": "10"})
        return httpx.Response(200, json=[])

    _paced_github(handler, fake).issues()
    assert fake.sleeps == [1.0]


def test_plain_403_raises_immediately() -> None:
    fake = _FakeTime()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(403, json={"message": "Resource not accessible"})

    gh = _paced_github(handler, fake)
    with pytest.raises(httpx.HTTPStatusError):
        gh.comment(1, "b")
    assert len(calls) == 1
    assert fake.sleeps == []


def test_gives_up_after_three_retries() -> None:
    fake = _FakeTime()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "1"})

    gh = _paced_github(handler, fake)
    with pytest.raises(httpx.HTTPStatusError):
        gh.issues()
    assert len(calls) == 4
    assert fake.sleeps == [1.0, 1.0, 1.0]


def _sleeps_after(headers: dict[str, str], wall: float = 5000.0) -> list[float]:
    fake = _FakeTime(wall=wall)
    answers = [httpx.Response(429, headers=headers), httpx.Response(200, json=[])]
    _paced_github(lambda request: answers.pop(0), fake).issues()
    return fake.sleeps


def test_a_past_http_date_still_waits_one_second() -> None:
    # 70 seconds after the date.
    headers = {"Retry-After": "Sun, 06 Nov 1994 08:49:37 GMT"}
    assert _sleeps_after(headers, wall=784111847.0) == [1.0]


@pytest.mark.parametrize(
    "headers",
    [
        {"Retry-After": "nan"},
        {"Retry-After": "inf"},
        {"Retry-After": "-inf"},
        {"X-RateLimit-Reset": "nan"},
    ],
)
def test_a_non_finite_wait_falls_back_to_60_seconds(headers: dict[str, str]) -> None:
    assert _sleeps_after(headers) == [60.0]


def test_an_asctime_retry_after_is_read_as_utc() -> None:
    # 30 seconds before the date, which is GMT like every HTTP date.
    headers = {"Retry-After": "Sun Nov  6 08:49:37 1994"}
    assert _sleeps_after(headers, wall=784111747.0) == [30.0]


def _answering(
    answers: Sequence[httpx.Response | type[httpx.TransportError]], calls: list
):
    """Returns a handler that records each request and plays answers in order.

    An answer that is an exception class is raised; the last answer repeats.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        answer = answers[min(len(calls), len(answers)) - 1]
        if isinstance(answer, httpx.Response):
            return answer
        raise answer("transient", request=request)

    return handler


def test_backoff_delay_scales_and_caps() -> None:
    assert _backoff_delay(0, lambda: 1.0) == 2.0
    assert _backoff_delay(2, lambda: 1.0) == 8.0
    assert _backoff_delay(5, lambda: 1.0) == 30.0
    assert _backoff_delay(1, lambda: 0.0) == 0.0


def test_get_retries_server_error_with_backoff() -> None:
    fake = _FakeTime()
    calls: list = []
    answers = [httpx.Response(503), httpx.Response(200, json=[])]
    gh = _paced_github(_answering(answers, calls), fake)
    assert gh.issues() == []
    assert len(calls) == 2
    assert fake.sleeps == [1.0]


def test_server_error_backoff_doubles_then_gives_up() -> None:
    fake = _FakeTime()
    calls: list = []
    gh = _paced_github(_answering([httpx.Response(504)], calls), fake)
    with pytest.raises(httpx.HTTPStatusError):
        gh.issues()
    assert len(calls) == 4
    assert fake.sleeps == [1.0, 2.0, 4.0]


def test_patch_retries_server_error() -> None:
    fake = _FakeTime()
    calls: list = []
    answers = [httpx.Response(502), httpx.Response(200, json={})]
    gh = _paced_github(_answering(answers, calls), fake)
    gh.update_issue(1, state="open")
    assert [r.method for r in calls] == ["PATCH", "PATCH"]
    assert fake.sleeps == [1.0]


def test_graphql_query_retries_server_error() -> None:
    fake = _FakeTime()
    calls: list = []
    canonical = {
        "canonical": {
            "number": 7,
            "repository": {"nameWithOwner": "example-org/continuum"},
        }
    }
    answers = [httpx.Response(504), httpx.Response(200, json=_graphql([canonical]))]
    gh = _paced_github(_answering(answers, calls), fake)
    assert gh.duplicate_canonical(1) == 7
    assert len(calls) == 2
    assert fake.sleeps == [1.0]


def test_creation_posts_do_not_retry_server_errors() -> None:
    fake = _FakeTime()
    calls: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(504)

    # min_write_interval=0 keeps write pacing out of fake.sleeps.
    gh = GitHub(
        _client(handler),
        "example-org/continuum",
        min_write_interval=0,
        sleep=fake.sleep,
        rand=lambda: 0.5,
    )
    for call in (
        lambda: gh.create_issue("t", "b", ["new"], BACKLOG),
        lambda: gh.comment(1, "b"),
        lambda: gh.ensure_labels({"new": ("1D76DB", "New finding")}),
    ):
        with pytest.raises(httpx.HTTPStatusError):
            call()
    assert [r.method for r in calls if r.method == "POST"] == ["POST"] * 3
    assert fake.sleeps == []


def test_unlisted_server_error_is_not_retried() -> None:
    fake = _FakeTime()
    calls: list = []
    gh = _paced_github(_answering([httpx.Response(501)], calls), fake)
    with pytest.raises(httpx.HTTPStatusError):
        gh.issues()
    assert len(calls) == 1
    assert fake.sleeps == []


def test_transport_error_retries_then_succeeds() -> None:
    fake = _FakeTime()
    calls: list = []
    answers = [httpx.ConnectTimeout, httpx.Response(200, json=[])]
    gh = _paced_github(_answering(answers, calls), fake)
    assert gh.issues() == []
    assert len(calls) == 2
    assert fake.sleeps == [1.0]


def test_transport_error_raises_after_retries() -> None:
    fake = _FakeTime()
    calls: list = []
    gh = _paced_github(_answering([httpx.ReadTimeout], calls), fake)
    with pytest.raises(httpx.ReadTimeout):
        gh.issues()
    assert len(calls) == 4
    assert fake.sleeps == [1.0, 2.0, 4.0]


def test_creation_post_transport_error_raises_immediately() -> None:
    fake = _FakeTime()
    calls: list = []
    gh = _paced_github(_answering([httpx.ConnectError], calls), fake)
    with pytest.raises(httpx.ConnectError):
        gh.comment(1, "b")
    assert len(calls) == 1
    assert fake.sleeps == []


def test_rate_limit_and_server_error_share_attempts() -> None:
    fake = _FakeTime()
    calls: list = []
    answers = [
        httpx.Response(429, headers={"Retry-After": "1"}),
        httpx.Response(503),
        httpx.Response(200, json=[]),
    ]
    gh = _paced_github(_answering(answers, calls), fake)
    assert gh.issues() == []
    assert len(calls) == 3
    # The rate-limit wait, then 0.5 * 2.0 * 2**1 for the second attempt.
    assert fake.sleeps == [1.0, 2.0]
