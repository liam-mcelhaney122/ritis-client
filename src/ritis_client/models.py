"""Request and response types."""

from __future__ import annotations

import csv
import io
import shutil
import zipfile
import zlib
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import IO, TYPE_CHECKING, Any, Literal

from .errors import RitisError

if TYPE_CHECKING:
    import pandas as pd


def _data_frame(records: Any, **options: Any) -> pd.DataFrame:
    try:
        import pandas as pd
    except ImportError as error:
        raise ImportError(
            "Install pandas to use to_dataframe(): pip install 'ritis-client[pandas]'"
        ) from error
    return pd.DataFrame(records, **options)


@dataclass(frozen=True)
class ServiceInfo:
    """Status of the PDA service."""

    timestamp: str
    uptime: str


@dataclass(frozen=True)
class Segment:
    """One TMC road segment. Properties that were not requested are None."""

    tmc: str | None = None
    type: str | None = None
    road_number: str | None = None
    road_name: str | None = None
    first_name: str | None = None
    func_class: str | None = None
    county: str | None = None
    state: str | None = None
    zip: str | None = None
    direction: str | None = None
    road_class: str | None = None
    nhs_f_class: str | None = None
    start_latitude: float | None = None
    start_longitude: float | None = None
    end_latitude: float | None = None
    end_longitude: float | None = None
    length: float | None = None
    coordinates: Any = None
    linear_tmc: int | None = None
    linear_id: int | None = None
    road_order: float | None = None
    timezone_name: str | None = None


SEGMENT_PROPERTIES: dict[str, str] = {
    "tmc": "tmc",
    "type": "type",
    "road_number": "roadNumber",
    "road_name": "roadName",
    "first_name": "firstName",
    "func_class": "funcClass",
    "county": "county",
    "state": "state",
    "zip": "zip",
    "direction": "direction",
    "road_class": "roadClass",
    "nhs_f_class": "nhsFClass",
    "start_latitude": "startLatitude",
    "start_longitude": "startLongitude",
    "end_latitude": "endLatitude",
    "end_longitude": "endLongitude",
    "length": "length",
    "coordinates": "coordinates",
    "linear_tmc": "linearTmc",
    "linear_id": "linearId",
    "road_order": "roadOrder",
    "timezone_name": "timezoneName",
}


def parse_segment(data: Mapping[str, Any]) -> Segment:
    return Segment(**{name: data.get(source) for name, source in SEGMENT_PROPERTIES.items()})


@dataclass(frozen=True)
class Bottleneck:
    """One congested location. Durations are in minutes, and lengths are in miles."""

    id: str
    head_location: str | None
    state: str | None
    impact: float | None
    impact_percent: float | None
    impact_speed_diff: float | None
    delay: float | None
    volume_weighted_delay: float | None
    average_duration: float | None
    average_duration_per_day: float | None
    average_max_length: float | None
    total_duration: float | None
    tmcs: list[str]
    head_geometry: str | None
    geometry: str | None


def parse_bottleneck(data: Mapping[str, Any]) -> Bottleneck:
    return Bottleneck(
        id=data["id"],
        head_location=data.get("headLocation"),
        state=data.get("state"),
        impact=data.get("impact"),
        impact_percent=data.get("impactPercent"),
        impact_speed_diff=data.get("impactSpeedDiff"),
        delay=data.get("delay"),
        volume_weighted_delay=data.get("volumeWeightedDelay"),
        average_duration=data.get("averageDuration"),
        average_duration_per_day=data.get("averageDurationPerDay"),
        average_max_length=data.get("averageMaxLength"),
        total_duration=data.get("totalDuration"),
        tmcs=list(data.get("tmcs") or []),
        head_geometry=data.get("headGeometry"),
        geometry=data.get("geometry"),
    )


@dataclass(frozen=True)
class BottleneckSearch(Sequence[Bottleneck]):
    """The bottlenecks from one search. The UUID is necessary to read the elements of a bottleneck."""

    uuid: str
    bottlenecks: list[Bottleneck]

    def __getitem__(self, index: Any) -> Any:
        return self.bottlenecks[index]

    def __len__(self) -> int:
        return len(self.bottlenecks)


@dataclass(frozen=True)
class BottleneckElement:
    """One occurrence of a bottleneck."""

    start: datetime
    end: datetime
    max_queue_length: float | None
    impact: float | None
    impact_percent: float | None
    impact_speed_diff: float | None
    tmcs: list[str]


def parse_bottleneck_element(data: Mapping[str, Any]) -> BottleneckElement:
    return BottleneckElement(
        start=datetime.fromtimestamp(data["startTime"], timezone.utc),
        end=datetime.fromtimestamp(data["endTime"], timezone.utc),
        max_queue_length=data.get("maxQueueLength"),
        impact=data.get("impact"),
        impact_percent=data.get("impactPercent"),
        impact_speed_diff=data.get("impactSpeedDiff"),
        tmcs=list(data.get("tmcs") or []),
    )


@dataclass(frozen=True)
class Interval:
    """One period of a performance metrics request. The end date is exclusive.

    granularity is a number of minutes (1, 5, 10, 15, 30, 60), "day_of_week", or None for one result
    for the full period.
    """

    start: date | str
    end: date | str
    days: Sequence[int | str] | None = None
    granularity: int | Literal["day_of_week"] | None = None
    name: str | None = None


FAILED_STATES = {"FAILED", "KILLED"}


@dataclass(frozen=True)
class JobStatus:
    """Progress of a job, from 0 to 100, and its state."""

    id: str
    state: str
    progress: float
    start_time: str | None
    end_time: str | None

    @property
    def succeeded(self) -> bool:
        return self.state == "SUCCEEDED"

    @property
    def failed(self) -> bool:
        return self.state in FAILED_STATES

    @property
    def running(self) -> bool:
        """True for every other state, because RITIS uses states that it does not document."""
        return not (self.succeeded or self.failed)


@dataclass(frozen=True)
class MetricsResult(Sequence[dict[str, Any]]):
    """Performance metrics records, with the field names from the RITIS documentation."""

    records: list[dict[str, Any]]

    def __getitem__(self, index: Any) -> Any:
        return self.records[index]

    def __len__(self) -> int:
        return len(self.records)

    def to_dataframe(self) -> pd.DataFrame:
        """Return one row for each record."""
        return _data_frame(self.records)


@dataclass(frozen=True)
class UserDelayCostResult:
    """User delay cost totals, with the field names from the RITIS documentation."""

    raw: dict[str, Any]

    @property
    def grand_totals(self) -> dict[str, Any]:
        return dict(self.raw.get("grand_totals") or {})

    @property
    def daily_results(self) -> list[dict[str, Any]]:
        return list(self.raw.get("daily_results") or [])

    @property
    def hourly_totals(self) -> list[dict[str, Any]]:
        return list(self.raw.get("hourly_totals") or [])

    def to_dataframe(self) -> pd.DataFrame:
        """Return one row for each day and hour, with columns such as combined_delay_cost."""
        rows = []
        for daily in self.daily_results:
            for value in daily.get("values") or []:
                row = {"day": daily.get("day"), "hour": value.get("hour")}
                for group in ("combined", "passenger", "commercial"):
                    row.update({f"{group}_{name}": item for name, item in (value.get(group) or {}).items()})
                rows.append(row)
        return _data_frame(rows)


@dataclass
class ExportResult:
    """The zip file from an export job. Use it as a context manager, or call close()."""

    file: IO[bytes] = field(repr=False)

    def __post_init__(self) -> None:
        try:
            self._archive = zipfile.ZipFile(self.file)
        except zipfile.BadZipFile as error:
            self.file.close()
            raise RitisError("The export result is not a valid zip file") from error

    def __enter__(self) -> ExportResult:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._archive.close()
        self.file.close()

    def save(self, path: str | Path) -> Path:
        """Write the zip file to disk and return its path."""
        target = Path(path)
        self.file.seek(0)
        with target.open("wb") as output:
            shutil.copyfileobj(self.file, output)
        return target

    def readings(self) -> Iterator[dict[str, str]]:
        """Yield each reading as a dictionary of text values."""
        return self._rows(self._member(metadata=False))

    def segments(self) -> Iterator[dict[str, str]]:
        """Yield the metadata of each segment as a dictionary of text values."""
        return self._rows(self._member(metadata=True))

    def to_dataframe(self) -> pd.DataFrame:
        """Return the readings, with numbers converted. Time and segment columns stay as text."""
        return self._read_frame(self._member(metadata=False))

    def segments_dataframe(self) -> pd.DataFrame:
        """Return the segment metadata, with numbers converted."""
        return self._read_frame(self._member(metadata=True))

    def _member(self, *, metadata: bool) -> str:
        names = [name for name in self._archive.namelist() if name.lower().endswith(".csv")]
        found = [
            name
            for name in names
            if (PurePosixPath(name).name.lower() in ("tmc_identification.csv", "xd_identification.csv"))
            == metadata
        ]
        if len(found) != 1:
            kind = "segment metadata" if metadata else "readings"
            raise RitisError(f"Expected one {kind} file in the export, found {len(found)}")
        return found[0]

    @contextmanager
    def _open_member(self, member: str) -> Iterator[IO[bytes]]:
        try:
            with self._archive.open(member) as raw:
                yield raw
        except (zipfile.BadZipFile, EOFError, zlib.error) as error:
            raise RitisError(f"{member} in the export is damaged") from error

    def _rows(self, member: str) -> Iterator[dict[str, str]]:
        with self._open_member(member) as raw, io.TextIOWrapper(raw, "utf-8-sig", newline="") as text:
            yield from csv.DictReader(text)

    def _read_frame(self, member: str) -> pd.DataFrame:
        try:
            import pandas as pd
        except ImportError as error:
            raise ImportError(
                "Install pandas to use to_dataframe(): pip install 'ritis-client[pandas]'"
            ) from error
        with self._open_member(member) as raw:
            return pd.read_csv(
                raw,
                encoding="utf-8-sig",
                dtype={"tmc_code": str, "xd_id": str, "tmc": str, "xd": str, "zip": str},
            )
