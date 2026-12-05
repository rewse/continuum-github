"""Plans the move of state labels and closed issues to issue statuses."""

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from continuum_github.records import Record
from continuum_github.state import IssueState
from continuum_github.statuses import BACKLOG
from continuum_github.statuses import DONE
from continuum_github.statuses import DUPLICATE
from continuum_github.statuses import IN_PROGRESS
from continuum_github.statuses import IN_REVIEW
from continuum_github.statuses import NOT_PLANNED
from continuum_github.statuses import StatusMap

# The state labels in priority order: an issue with several takes the
# status of the first.
LEGACY_LABELS = ("wip", "pending", "new")
_LABEL_STATUSES = {"new": BACKLOG, "pending": IN_REVIEW, "wip": IN_PROGRESS}
_CLOSED_STATUSES = {
    "completed": DONE,
    "duplicate": DUPLICATE,
    "not_planned": NOT_PLANNED,
}


@dataclass(frozen=True)
class Migration:
    """The changes that move one issue off the state labels.

    status is the status name to set, or None to leave the status as it is.
    duplicate_issue_id is the id of the issue a Duplicate status points to.
    state is the issue state after the migration.
    """

    number: int
    status: str | None
    duplicate_issue_id: int | None
    remove_labels: frozenset[str]
    state: IssueState


def _open_status(
    record: Record, statuses: StatusMap, legacy: frozenset[str]
) -> tuple[str | None, IssueState]:
    """Returns the status and state an open issue takes from its labels.

    Only an issue without a status or in Backlog takes one, because any
    other status was set by the owner or GitHub after statuses came in.
    """
    current = statuses.name_of(record.status_id)
    if record.status_id is not None and current != BACKLOG:
        return None, record.state
    label = next((name for name in LEGACY_LABELS if name in legacy), None)
    if label is None:
        return None, record.state
    state = record.state
    if label == "pending":
        state = dataclasses.replace(state, pending_from=BACKLOG)
    status = _LABEL_STATUSES[label]
    return (None if status == current else status), state


def _migration(
    record: Record, statuses: StatusMap, duplicate_ids: Mapping[int, int]
) -> Migration | None:
    legacy = record.labels & frozenset(LEGACY_LABELS)
    status: str | None = None
    duplicate_issue_id: int | None = None
    state = record.state
    if record.open:
        status, state = _open_status(record, statuses, legacy)
    elif record.status_id is None:
        status = _CLOSED_STATUSES.get(record.state_reason or "")
        if status == DUPLICATE:
            duplicate_issue_id = duplicate_ids.get(record.number)
            if duplicate_issue_id is None:
                status = None
    if status is None and not legacy and state == record.state:
        return None
    return Migration(
        number=record.number,
        status=status,
        duplicate_issue_id=duplicate_issue_id,
        remove_labels=legacy,
        state=state,
    )


def plan_migration(
    records: Sequence[Record],
    statuses: StatusMap,
    duplicate_ids: Mapping[int, int],
) -> list[Migration]:
    """Returns the migrations of the issues still on the old scheme.

    An open issue loses its state labels and, when it has no status or is
    in Backlog, takes the status of its first label in LEGACY_LABELS; a
    pending label also records Backlog as the status before In review. A
    closed issue loses its state labels and, when it has no status, takes
    the status of its close reason. duplicate_ids maps the number of a
    duplicate to the id of the issue it duplicates; a duplicate missing
    from it gets no status. Issues already migrated are left out.
    """
    migrations = []
    for record in records:
        migration = _migration(record, statuses, duplicate_ids)
        if migration is not None:
            migrations.append(migration)
    return migrations
