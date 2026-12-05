"""GitHub issue status names and the map from names to status ids."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

BACKLOG = "Backlog"
TODO = "Todo"
IN_PROGRESS = "In progress"
IN_REVIEW = "In review"
DONE = "Done"
NOT_PLANNED = "Not planned"
DUPLICATE = "Duplicate"

# The statuses sync sets on open issues. In progress and In review share the
# category "started", so only their names tell them apart.
_REQUIRED = (BACKLOG, IN_PROGRESS, IN_REVIEW)


class StatusUnavailable(RuntimeError):
    """The repository has no usable issue statuses."""


class StatusNotApplied(RuntimeError):
    """GitHub accepted a write but did not set the requested status."""


@dataclass(frozen=True)
class StatusMap:
    """Status ids by name, read once per run.

    Statuses are compared by id, because GitHub may rename them; REST
    writes still take the name.
    """

    ids: Mapping[str, int]

    def name_of(self, status_id: int | None) -> str | None:
        """Returns the name for status_id, or None if it is not in the map."""
        if status_id is None:
            return None
        return next(
            (name for name, value in self.ids.items() if value == status_id), None
        )


def status_map(planning: Sequence[Mapping[str, Any]]) -> StatusMap:
    """Returns the map read from a planning-statuses response.

    Raises:
        StatusUnavailable: Backlog, In progress, or In review is missing.
    """
    ids: dict[str, int] = {}
    for item in planning:
        name = item.get("name")
        status_id = item.get("id")
        if isinstance(name, str) and isinstance(status_id, int):
            ids[name] = status_id
    for name in _REQUIRED:
        if name not in ids:
            raise StatusUnavailable(f"issue status is not available: {name}")
    return StatusMap(ids)
