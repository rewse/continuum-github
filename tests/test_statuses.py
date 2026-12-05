"""Tests for the issue status names and the status map."""

import pytest

from continuum_github.statuses import BACKLOG
from continuum_github.statuses import DONE
from continuum_github.statuses import DUPLICATE
from continuum_github.statuses import IN_PROGRESS
from continuum_github.statuses import IN_REVIEW
from continuum_github.statuses import NOT_PLANNED
from continuum_github.statuses import TODO
from continuum_github.statuses import StatusUnavailable
from continuum_github.statuses import status_map

PLANNING = [
    {"id": 12, "name": BACKLOG, "category": "backlog"},
    {"id": 13, "name": TODO, "category": "planned"},
    {"id": 14, "name": IN_PROGRESS, "category": "started"},
    {"id": 15, "name": IN_REVIEW, "category": "started"},
    {"id": 16, "name": DONE, "category": "completed"},
    {"id": 17, "name": NOT_PLANNED, "category": "not_planned"},
    {"id": 18, "name": DUPLICATE, "category": "duplicate"},
]


def test_status_names_match_github() -> None:
    assert [BACKLOG, TODO, IN_PROGRESS, IN_REVIEW, DONE, NOT_PLANNED, DUPLICATE] == [
        "Backlog",
        "Todo",
        "In progress",
        "In review",
        "Done",
        "Not planned",
        "Duplicate",
    ]


def test_status_map_reads_ids_by_name() -> None:
    statuses = status_map(PLANNING)
    assert statuses.ids[IN_REVIEW] == 15
    assert statuses.name_of(15) == "In review"
    assert statuses.name_of(None) is None
    assert statuses.name_of(999) is None


@pytest.mark.parametrize("missing", [BACKLOG, IN_PROGRESS, IN_REVIEW])
def test_status_map_requires_backlog_in_progress_and_in_review(missing: str) -> None:
    planning = [item for item in PLANNING if item["name"] != missing]
    with pytest.raises(StatusUnavailable):
        status_map(planning)


def test_status_map_skips_malformed_entries() -> None:
    statuses = status_map([*PLANNING, {"id": "x", "name": "Other"}, {"id": 19}])
    assert "Other" not in statuses.ids
    assert len(statuses.ids) == 7
