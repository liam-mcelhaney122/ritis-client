from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Generic, TypeVar

from .errors import RitisError
from .models import JobStatus

if TYPE_CHECKING:
    from .client import PDAClient

ResultT = TypeVar("ResultT")


@dataclass(frozen=True)
class Job(Generic[ResultT]):
    """A submitted job. RITIS uses the id for the status and the UUID for the results."""

    id: str
    uuid: str
    _client: PDAClient = field(repr=False, compare=False)
    _fetch: Callable[[str], ResultT] = field(repr=False, compare=False)

    def status(self) -> JobStatus:
        """Read the current status. This uses one request."""
        try:
            return self._client.job_status(self.id)
        except RitisError as error:
            error.job_uuid = self.uuid
            raise

    def wait(self, timeout: float = 3600, poll_interval: float = 40) -> Job[ResultT]:
        """Wait until the job succeeds.

        RITIS gives back one request each 36 seconds, so a shorter poll interval uses up the hourly limit.
        """
        try:
            self._client.wait_for_job(self.id, timeout=timeout, poll_interval=poll_interval)
        except RitisError as error:
            error.job_id, error.job_uuid = self.id, self.uuid
            raise
        return self

    def result(self) -> ResultT:
        """Download the results of a finished job. RITIS keeps them for 30 days."""
        try:
            return self._fetch(self.uuid)
        except RitisError as error:
            error.job_id, error.job_uuid = self.id, self.uuid
            raise
