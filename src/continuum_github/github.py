"""Minimal GitHub client for the finding issues of one repository."""

import math
import random
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any, Literal

import httpx

from continuum_github.statuses import StatusMap
from continuum_github.statuses import StatusNotApplied
from continuum_github.statuses import StatusUnavailable
from continuum_github.statuses import status_map

_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}
_MUTATING_METHODS = frozenset({"PATCH", "POST"})
_DEFAULT_WAIT = 60.0
_MIN_WAIT = 1.0
_MAX_WAIT = 15 * 60.0
_MAX_RETRIES = 3
# Server errors worth retrying: GitHub answers these when it is briefly
# overloaded or a backend times out.
_RETRYABLE_STATUSES = frozenset({500, 502, 503, 504})
_BACKOFF_BASE = 2.0
_BACKOFF_CAP = 30.0
_DUPLICATE_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      timelineItems(itemTypes: [MARKED_AS_DUPLICATE_EVENT], last: 1) {
        nodes {
          ... on MarkedAsDuplicateEvent {
            canonical {
              ... on Issue {
                number
                repository { nameWithOwner }
              }
            }
          }
        }
      }
    }
  }
}
"""


def _is_rate_limited(response: httpx.Response) -> bool:
    """Returns whether response is a primary or secondary rate limit.

    GitHub sometimes answers a secondary rate limit with a plain 403 that
    has no Retry-After header, so the message is checked as well.
    """
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    if "Retry-After" in response.headers:
        return True
    if response.headers.get("X-RateLimit-Remaining") == "0":
        return True
    try:
        message = response.json().get("message", "")
    except (ValueError, AttributeError):
        return False
    return isinstance(message, str) and "rate limit" in message.lower()


def _finite(value: str) -> float | None:
    """Returns value as a finite number, or None if it is not one."""
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _seconds_until(value: str, now: float) -> float | None:
    """Returns the wait a Retry-After value asks for, or None if unreadable.

    HTTP allows either a number of seconds or a date, which is always GMT;
    a date without a zone, as in the asctime form, is read as UTC.
    """
    seconds = _finite(value)
    if seconds is not None:
        return seconds
    try:
        date = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=UTC)
    return date.timestamp() - now


def _retry_delay(response: httpx.Response, now: Callable[[], float]) -> float:
    """Returns seconds to wait before retrying a rate-limited request.

    The wait is Retry-After as seconds or an HTTP date, else the rate-limit
    reset, else 60 seconds, kept between 1 second and 15 minutes. The lower
    bound keeps a reset in the past, as with a skewed clock, from using up
    every retry at once.
    """
    current = now()
    delay = None
    retry_after = response.headers.get("Retry-After")
    if retry_after is not None:
        delay = _seconds_until(retry_after, current)
    reset = response.headers.get("X-RateLimit-Reset")
    if delay is None and reset is not None:
        reset_at = _finite(reset)
        delay = None if reset_at is None else reset_at - current
    if delay is None:
        delay = _DEFAULT_WAIT
    return min(max(delay, _MIN_WAIT), _MAX_WAIT)


def _backoff_delay(attempt: int, rand: Callable[[], float]) -> float:
    """Returns seconds to wait before retrying a server or transport error.

    Full jitter: a random share of an exponential bound, so that clients
    that failed together do not retry together.
    """
    return rand() * min(_BACKOFF_CAP, _BACKOFF_BASE * 2**attempt)


def _check_status(issue: Mapping[str, Any], status: str) -> None:
    """Raises StatusNotApplied unless issue has the given status.

    GitHub ignores the status parameter where issue statuses are not
    enabled, and the run must not go on with the state recorded nowhere.
    """
    if (issue.get("status") or {}).get("name") != status:
        raise StatusNotApplied(f"status not applied: {status}")


class GitHub:
    """Client scoped to one repository. Errors surface as httpx.HTTPStatusError."""

    def __init__(
        self,
        client: httpx.Client,
        repository: str,
        min_write_interval: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self._client = client
        self._repository = repository
        self._owner, self._name = repository.split("/", 1)
        self._base = f"/repos/{self._owner}/{self._name}"
        self._min_write_interval = min_write_interval
        self._sleep = sleep
        self._clock = clock
        self._now = now
        self._rand = rand
        self._last_write: float | None = None

    def issues(self) -> list[dict[str, Any]]:
        """Returns every issue in any state, excluding pull requests."""
        return [
            item
            for item in self._paginate(f"{self._base}/issues", {"state": "all"})
            if "pull_request" not in item
        ]

    def status_map(self) -> StatusMap:
        """Returns the issue status ids of the repository by name.

        Raises:
            StatusUnavailable: The statuses cannot be read, or Backlog,
                In progress, or In review is missing.
        """
        response = self._request("GET", f"{self._base}/planning-statuses")
        try:
            response.raise_for_status()
            planning = response.json()
        except (httpx.HTTPStatusError, ValueError) as error:
            raise StatusUnavailable("issue statuses are not available") from error
        if not isinstance(planning, list):
            raise StatusUnavailable("issue statuses are not available")
        return status_map([item for item in planning if isinstance(item, dict)])

    def create_issue(
        self,
        title: str,
        body: str,
        labels: Sequence[str],
        status: str | None = None,
    ) -> tuple[int, str]:
        """Creates an issue and returns its number and URL.

        A status is sent and checked only when given; without one, GitHub
        picks the status of the new issue.

        Raises:
            StatusNotApplied: A status was given and the created issue does
                not have it.
        """
        fields: dict[str, Any] = {"title": title, "body": body, "labels": list(labels)}
        if status is not None:
            fields["status"] = status
        response = self._request("POST", f"{self._base}/issues", json=fields)
        response.raise_for_status()
        issue = response.json()
        # GitHub silently drops a label the token may not create, and the
        # lifecycle depends on the labels being present.
        applied = {label["name"] for label in issue.get("labels") or ()}
        for label in labels:
            if label not in applied:
                raise RuntimeError(f"label not applied: {label}")
        if status is not None:
            _check_status(issue, status)
        return issue["number"], issue["html_url"]

    def update_issue(
        self,
        number: int,
        *,
        body: str | None = None,
        labels: Sequence[str] | None = None,
        state: Literal["open", "closed"] | None = None,
        state_reason: Literal["completed", "not_planned", "reopened"] | None = None,
        title: str | None = None,
        status: str | None = None,
        duplicate_issue_id: int | None = None,
    ) -> None:
        """Updates the given fields of an issue; None fields are left as is.

        duplicate_issue_id is the id, not the number, of the issue that the
        Duplicate status points to.

        Raises:
            StatusNotApplied: A status was given and the issue does not have it.
        """
        fields: dict[str, Any] = {}
        if title is not None:
            fields["title"] = title
        if body is not None:
            fields["body"] = body
        if labels is not None:
            fields["labels"] = list(labels)
        if state is not None:
            fields["state"] = state
        if state_reason is not None:
            fields["state_reason"] = state_reason
        if status is not None:
            fields["status"] = status
        if duplicate_issue_id is not None:
            fields["duplicate_issue_id"] = duplicate_issue_id
        response = self._request(
            "PATCH", f"{self._base}/issues/{number}", json=fields, retry_errors=True
        )
        response.raise_for_status()
        if status is not None:
            _check_status(response.json(), status)

    def comment(self, number: int, body: str) -> None:
        response = self._request(
            "POST", f"{self._base}/issues/{number}/comments", json={"body": body}
        )
        response.raise_for_status()

    def duplicate_canonical(self, number: int) -> int | None:
        """Returns the issue this one was last marked a duplicate of.

        Returns None unless the canonical is an issue in this repository.
        """
        response = self._request(
            "POST",
            "/graphql",
            json={
                "query": _DUPLICATE_QUERY,
                "variables": {
                    "owner": self._owner,
                    "name": self._name,
                    "number": number,
                },
            },
            retry_errors=True,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors"):
            return None
        issue = ((payload.get("data") or {}).get("repository") or {}).get("issue")
        nodes = ((issue or {}).get("timelineItems") or {}).get("nodes") or []
        if not nodes:
            return None
        canonical = (nodes[-1] or {}).get("canonical") or {}
        repository = (canonical.get("repository") or {}).get("nameWithOwner")
        if not isinstance(repository, str):
            return None
        if repository.lower() != self._repository.lower():
            return None
        canonical_number = canonical.get("number")
        return canonical_number if isinstance(canonical_number, int) else None

    def ensure_labels(self, labels: Mapping[str, tuple[str, str]]) -> int:
        """Creates the labels that do not exist and returns how many it made.

        `labels` maps each name to its color and description.
        """
        existing = {
            item.get("name") for item in self._paginate(f"{self._base}/labels", {})
        }
        created = 0
        for name, (color, description) in labels.items():
            if name in existing:
                continue
            response = self._request(
                "POST",
                f"{self._base}/labels",
                json={"name": name, "color": color, "description": description},
            )
            response.raise_for_status()
            created += 1
        return created

    def _request(
        self, method: str, url: str, *, retry_errors: bool = False, **kwargs: Any
    ) -> httpx.Response:
        """Sends a request, pacing writes and retrying transient failures.

        Rate-limited responses are always retried. Server errors and
        transport errors are retried with jittered backoff only for GET or
        when retry_errors is set, because a create can succeed on the server
        before a 504 reaches the client, and sending it again duplicates it.
        Request and response bodies are never logged because they contain
        vulnerability details.
        """
        mutating = method in _MUTATING_METHODS
        retryable = retry_errors or method == "GET"
        for attempt in range(_MAX_RETRIES + 1):
            if mutating:
                self._pace_write()
            try:
                response = self._client.request(method, url, headers=_HEADERS, **kwargs)
            except httpx.TransportError:
                if not retryable or attempt == _MAX_RETRIES:
                    raise
                self._sleep(_backoff_delay(attempt, self._rand))
                continue
            finally:
                if mutating:
                    self._last_write = self._clock()
            if attempt == _MAX_RETRIES:
                return response
            if _is_rate_limited(response):
                self._sleep(_retry_delay(response, self._now))
            elif retryable and response.status_code in _RETRYABLE_STATUSES:
                self._sleep(_backoff_delay(attempt, self._rand))
            else:
                return response
        raise AssertionError("unreachable")

    def _pace_write(self) -> None:
        if self._last_write is None:
            return
        remaining = self._min_write_interval - (self._clock() - self._last_write)
        if remaining > 0:
            self._sleep(remaining)

    def _paginate(self, path: str, params: dict[str, str]) -> Iterator[dict[str, Any]]:
        response = self._request("GET", path, params={**params, "per_page": "100"})
        while True:
            response.raise_for_status()
            yield from response.json()
            next_url = response.links.get("next", {}).get("url")
            if not next_url:
                return
            response = self._request("GET", next_url)
