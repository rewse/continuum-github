"""Tests for migrating state labels and closed issues to issue statuses."""

from dataclasses import replace
from datetime import UTC
from datetime import datetime

from fakes import PLANNING

from continuum_github.migrate import LEGACY_LABELS
from continuum_github.migrate import plan_migration
from continuum_github.records import Record
from continuum_github.state import IssueState
from continuum_github.statuses import BACKLOG
from continuum_github.statuses import DONE
from continuum_github.statuses import DUPLICATE
from continuum_github.statuses import IN_PROGRESS
from continuum_github.statuses import IN_REVIEW
from continuum_github.statuses import NOT_PLANNED
from continuum_github.statuses import status_map

DAY1 = datetime(2026, 11, 1, tzinfo=UTC)
STATUSES = status_map(PLANNING)
BASE = IssueState(
    source="pentest", target="weekly-x", keys=("k1",), finding_ids=("f1",)
)


def _record(
    number: int,
    *,
    open: bool = True,
    labels: tuple[str, ...] = (),
    state_reason: str | None = None,
    status: str | None = BACKLOG,
) -> Record:
    return Record(
        number=number,
        url=f"u{number}",
        title="t",
        body="b",
        open=open,
        state_reason=state_reason,
        labels=frozenset(labels),
        created_at=DAY1,
        closed_at=None if open else DAY1,
        state=BASE,
        issue_id=1000 + number,
        status_id=None if status is None else STATUSES.ids[status],
        status_name=status,
    )


def test_legacy_labels_are_in_priority_order() -> None:
    assert LEGACY_LABELS == ("wip", "pending", "new")


def test_open_issue_takes_status_from_its_label() -> None:
    wip, new, pending = plan_migration(
        [
            _record(1, labels=("wip", "pentest")),
            _record(2, labels=("new",)),
            _record(3, labels=("pending",)),
        ],
        STATUSES,
        {},
    )
    assert (wip.number, wip.status, wip.remove_labels) == (
        1,
        IN_PROGRESS,
        frozenset({"wip"}),
    )
    assert wip.state == BASE
    assert (new.number, new.status, new.remove_labels) == (2, None, {"new"})
    assert (pending.number, pending.status, pending.remove_labels) == (
        3,
        IN_REVIEW,
        frozenset({"pending"}),
    )
    assert pending.state == replace(BASE, pending_from=BACKLOG)
    assert all(m.duplicate_issue_id is None for m in (wip, new, pending))


def test_open_issue_without_status_takes_backlog_from_new() -> None:
    (migration,) = plan_migration(
        [_record(1, labels=("new",), status=None)], STATUSES, {}
    )
    assert migration.status == BACKLOG


def test_label_priority_is_wip_then_pending_then_new() -> None:
    (migration,) = plan_migration([_record(1, labels=("new", "wip"))], STATUSES, {})
    assert migration.status == IN_PROGRESS
    assert migration.remove_labels == frozenset({"new", "wip"})
    assert migration.state == BASE


def test_status_other_than_backlog_wins_over_label() -> None:
    (migration,) = plan_migration(
        [_record(1, labels=("pending",), status=IN_PROGRESS)], STATUSES, {}
    )
    assert migration.status is None
    assert migration.remove_labels == frozenset({"pending"})
    assert migration.state.pending_from is None


def test_closed_issue_without_status_takes_it_from_close_reason() -> None:
    done, not_planned, duplicate = plan_migration(
        [
            _record(1, open=False, state_reason="completed", status=None),
            _record(2, open=False, state_reason="not_planned", status=None),
            _record(3, open=False, state_reason="duplicate", status=None),
        ],
        STATUSES,
        {3: 2001},
    )
    assert (done.status, done.duplicate_issue_id) == (DONE, None)
    assert (not_planned.status, not_planned.duplicate_issue_id) == (NOT_PLANNED, None)
    assert (duplicate.status, duplicate.duplicate_issue_id) == (DUPLICATE, 2001)
    assert all(m.remove_labels == frozenset() for m in (done, not_planned, duplicate))


def test_duplicate_without_known_canonical_keeps_no_status() -> None:
    plain = _record(1, open=False, state_reason="duplicate", status=None)
    labelled = _record(
        2,
        open=False,
        state_reason="duplicate",
        labels=("new", "pentest"),
        status=None,
    )
    (migration,) = plan_migration([plain, labelled], STATUSES, {})
    assert migration.number == 2
    assert migration.status is None and migration.duplicate_issue_id is None
    assert migration.remove_labels == frozenset({"new"})


def test_closed_issue_drops_leftover_labels() -> None:
    (migration,) = plan_migration(
        [
            _record(
                1, open=False, state_reason="completed", labels=("wip",), status=DONE
            )
        ],
        STATUSES,
        {},
    )
    assert migration.status is None
    assert migration.remove_labels == frozenset({"wip"})
    assert migration.state == BASE


def test_migrated_issue_needs_nothing() -> None:
    records = [
        _record(1, labels=("pentest",)),
        _record(2, status=IN_PROGRESS),
        _record(3, open=False, state_reason="completed", status=DONE),
    ]
    assert plan_migration(records, STATUSES, {}) == []
