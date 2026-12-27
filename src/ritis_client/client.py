from __future__ import annotations

import html
import math
import os
import re
import tempfile
import time
import uuid as uuid_module
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import IO, Any, Literal, TypeVar, cast
from urllib.parse import unquote_plus

import requests

from ._http import HttpClient
from .errors import ConnectionFailedError, JobFailedError, JobTimeoutError, RitisError
from .jobs import Job
from .models import (
    SEGMENT_PROPERTIES,
    BottleneckElement,
    BottleneckSearch,
    ExportResult,
    Interval,
    JobStatus,
    MetricsResult,
    Segment,
    ServiceInfo,
    UserDelayCostResult,
    parse_bottleneck,
    parse_bottleneck_element,
    parse_segment,
)

BASE_URL = "https://pda-api.ritis.org/v2"
API_KEY_VARIABLE = "RITIS_API_KEY"
DAY_NAMES = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
COMMERCIAL_COST = "catt.inrix.udc.commercial"
PASSENGER_COST = "catt.inrix.udc.passenger"

ItemT = TypeVar("ItemT")
DateLike = date | str
SegmentLike = str | Segment
TimeRange = tuple[str, str | None]
GRANULARITIES = (-1, 0, 1, 5, 10, 15, 30, 60)
CostLike = float | Mapping[int, float]


class PDAClient:
    """Client for the RITIS Probe Data Analytics API.

    The API key comes from the api_key argument or the RITIS_API_KEY environment variable.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = BASE_URL,
        timeout: float = 120,
        max_retries: int = 4,
        session: requests.Session | None = None,
    ):
        key = (api_key or os.environ.get(API_KEY_VARIABLE) or "").strip()
        if not key:
            raise ValueError(f"Give an api_key, or set the {API_KEY_VARIABLE} environment variable")
        self._http = HttpClient(key, base_url, timeout, max_retries, session)

    def __enter__(self) -> PDAClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # Service

    def info(self) -> ServiceInfo:
        """Check the service and the API key."""
        text = self._http.send("GET", "info").text
        cells = [
            html.unescape(re.sub(r"<[^>]+>", "", cell)).strip()
            for cell in re.findall(r"<td[^>]*>(.*?)</td>", text, re.S | re.I)
        ]
        values = dict(zip((name.lower() for name in cells[::2]), cells[1::2], strict=False))
        if not values.get("timestamp"):
            raise RitisError("info returned data in an unexpected format")
        return ServiceInfo(timestamp=values["timestamp"], uptime=values.get("uptime", ""))

    # Segments

    def search_segments(
        self,
        *,
        data_source: str = "inrix_tmc",
        state: str | Iterable[str] | None = None,
        county: str | Iterable[str] | None = None,
        zip: str | Iterable[str] | None = None,
        road: str | Iterable[str] | None = None,
        road_class: str | Iterable[str] | None = None,
        direction: str | Iterable[str] | None = None,
        cross_street: str | Iterable[str] | None = None,
        tmc: str | Iterable[str] | None = None,
        exclude_state: str | Iterable[str] | None = None,
        exclude_county: str | Iterable[str] | None = None,
        exclude_zip: str | Iterable[str] | None = None,
        exclude_road: str | Iterable[str] | None = None,
        exclude_road_class: str | Iterable[str] | None = None,
        exclude_direction: str | Iterable[str] | None = None,
        exclude_cross_street: str | Iterable[str] | None = None,
        exclude_tmc: str | Iterable[str] | None = None,
        near: tuple[float, float] | None = None,
        near_degrees: float | None = None,
        properties: Iterable[str] | None = None,
    ) -> list[Segment]:
        """Find TMC segments that match every filter.

        Write counties as "Berks, PA". near is (latitude, longitude), and near_degrees sets the size of the
        box around it. properties limits the returned fields to the given Segment attribute names.
        """
        filters = {
            "state": state,
            "county": county,
            "zip": zip,
            "road": road,
            "roadClass": road_class,
            "direction": direction,
            "firstName": cross_street,
            "tmc": tmc,
            "stateNot": exclude_state,
            "countyNot": exclude_county,
            "zipNot": exclude_zip,
            "roadNot": exclude_road,
            "roadClassNot": exclude_road_class,
            "directionNot": exclude_direction,
            "firstNameNot": exclude_cross_street,
            "tmcNot": exclude_tmc,
        }
        body: dict[str, Any] = {
            name: _text_list(value) for name, value in filters.items() if value is not None
        }
        if near is not None:
            body["point"] = {"latitude": near[0], "longitude": near[1]}
            if near_degrees is not None:
                body["point"]["degrees"] = near_degrees
        elif near_degrees is not None:
            raise ValueError("near_degrees needs near")
        if not body:
            raise ValueError("Give at least one filter")
        if properties is not None:
            names = _text_list(properties)
            unknown = sorted(set(names) - set(SEGMENT_PROPERTIES))
            if unknown:
                raise ValueError(f"Unknown segment properties: {', '.join(unknown)}")
            body["propertiesToReturn"] = [SEGMENT_PROPERTIES[name] for name in names]
        body["dataSourceId"] = data_source
        return self._items(parse_segment, "POST", "segment/search/tmcs", json=body)

    # Bottlenecks

    def search_bottlenecks(
        self,
        segments: Iterable[SegmentLike],
        start: DateLike,
        end: DateLike,
        *,
        data_source: str = "inrix_tmc",
        max_count: int | None = None,
        match_full_queue: bool = False,
        time_zone: str | None = None,
    ) -> BottleneckSearch:
        """Find bottlenecks on the segments. Here the end date is inclusive."""
        search_uuid = str(uuid_module.uuid4())
        first, last = _date(start), _date(end)
        if last < first:
            raise ValueError("end must not be before start")
        body: dict[str, Any] = {
            "uuid": search_uuid,
            "provider": data_source,
            "startDate": first.isoformat(),
            "endDate": last.isoformat(),
            "tmcs": _segment_ids(segments),
            "matchFullTmcQueue": match_full_queue,
        }
        if max_count is not None:
            body["maxCount"] = max_count
        if time_zone is not None:
            body["timeZone"] = time_zone
        return BottleneckSearch(
            search_uuid, self._items(parse_bottleneck, "POST", "get_bottlenecks", json=body)
        )

    def bottleneck_elements(self, bottleneck_id: str, search_uuid: str) -> list[BottleneckElement]:
        """Read each occurrence of a bottleneck from an earlier search."""
        # RITIS returns the id in URL-encoded form.
        params = {"id": unquote_plus(bottleneck_id), "uuid": search_uuid}
        return self._items(parse_bottleneck_element, "GET", "get_elements", params=params)

    # Export jobs

    def submit_export(
        self,
        segments: Iterable[SegmentLike],
        start: DateLike,
        end: DateLike,
        *,
        columns: Iterable[str] = ("speed",),
        data_source: str = "inrix_tmc",
        granularity_minutes: int | None = 5,
        days: Sequence[int | str] | None = None,
        times: Iterable[TimeRange] | None = None,
        confidence: Iterable[int] | None = None,
        confidence_range: tuple[float, float] | None = None,
        include_incalculable: bool | None = None,
        travel_time_units: Literal["seconds", "minutes"] = "seconds",
        include_offset: bool = True,
        include_nulls: bool = False,
        volume_sources: Iterable[str] | None = None,
        title: str | None = None,
        description: str | None = None,
        country: str = "USA",
        job_uuid: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> Job[ExportResult]:
        """Submit a job for raw probe data. The end date is exclusive.

        granularity_minutes is 1, 5, 10, 15, 30 or 60, or None for no averaging. confidence selects INRIX
        scores (10, 20, 30). confidence_range selects HERE and TomTom scores between 0 and 1.
        A time range with None as its end goes to midnight.

        job_uuid sets your own UUID for the job. extra adds or replaces fields of the request body, with the
        field names from the RITIS documentation.
        """
        source: dict[str, Any] = {"id": data_source, "columns": _text_list(columns)}
        if confidence is not None and confidence_range is not None:
            raise ValueError("Give confidence or confidence_range, not both")
        quality: dict[str, Any] = {}
        if confidence is not None:
            quality["thresholds"] = _not_empty(confidence, "confidence")
        if confidence_range is not None:
            quality["min"], quality["max"] = confidence_range
        if quality or include_incalculable is not None:
            quality["includeIncalculable"] = include_incalculable is not False
            source["qualityFilter"] = quality
        body: dict[str, Any] = {
            "country": country,
            "dates": [_date_range(start, end)],
            "dow": _days(days),
            "dsFields": [source],
            "granularity": {
                "type": "minutes",
                "value": _granularity(granularity_minutes),
            },
            "segments": _segments(segments, data_source),
            "travelTimeUnits": travel_time_units,
            "includeIsoTzd": include_offset,
            "addNullRecords": include_nulls,
        }
        if times is not None:
            body["times"] = _times(times)
        if volume_sources is not None:
            body["volumeSourceIds"] = _text_list(volume_sources)
        if title is not None:
            body["title"] = title
        if description is not None:
            body["description"] = description
        job_id, sent_uuid = self._submit("submit/export", body, job_uuid, extra)
        return Job(job_id, sent_uuid, self, self.export_results)

    def export_results(self, job_uuid: str) -> ExportResult:
        """Download the results of a finished export job."""
        response = self._http.send("GET", "results/export", params={"uuid": job_uuid}, stream=True)
        file = cast(IO[bytes], tempfile.TemporaryFile())  # noqa: SIM115
        failure = ""
        try:
            with response:
                for chunk in response.iter_content(1024 * 1024):
                    file.write(chunk)
        except requests.RequestException as error:
            failure = type(error).__name__
        if failure:
            file.close()
            raise ConnectionFailedError(f"The download of results/export stopped: {failure}")
        file.seek(0)
        return ExportResult(file)

    def export(
        self,
        segments: Iterable[SegmentLike],
        start: DateLike,
        end: DateLike,
        *,
        timeout: float = 3600,
        poll_interval: float = 40,
        **options: Any,
    ) -> ExportResult:
        """Submit an export job, wait for it, and download the results. See submit_export for the options."""
        return self.submit_export(segments, start, end, **options).wait(timeout, poll_interval).result()

    # Performance metrics jobs

    def submit_performance_metrics(
        self,
        segments: Iterable[SegmentLike] | Mapping[str, Iterable[SegmentLike]],
        start: DateLike | None = None,
        end: DateLike | None = None,
        *,
        intervals: Sequence[Interval] | None = None,
        granularity: int | Literal["day_of_week"] | None = None,
        days: Sequence[int | str] | None = None,
        times: Iterable[TimeRange] | None = None,
        percentiles: Iterable[int] | None = None,
        data_source: str = "inrix_tmc",
        country: str = "USA",
        job_uuid: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> Job[MetricsResult]:
        """Submit a job for travel time index, planning time index, buffer index and similar measures.

        Give a mapping of name to segments to get separate results for each group. Give start and end for one
        period, or intervals for more than one. End dates are exclusive.

        job_uuid sets your own UUID for the job. extra adds or replaces fields of the request body, with the
        field names from the RITIS documentation.
        """
        if intervals is None:
            if start is None or end is None:
                raise ValueError("Give start and end, or intervals")
            intervals = [Interval(start, end, days, granularity)]
        elif any(value is not None for value in (start, end, granularity, days)):
            raise ValueError("Set the dates, days and granularity in each interval")
        _not_empty(intervals, "intervals")
        groups = segments if isinstance(segments, Mapping) else {"all": segments}
        _not_empty(groups, "segments")
        body: dict[str, Any] = {
            "country": country,
            "dataSourceId": data_source,
            "groupSegments": [
                {"alias": alias, "segments": _segments(ids, data_source)} for alias, ids in groups.items()
            ],
            "requestIntervals": [_interval(item, index) for index, item in enumerate(intervals)],
        }
        if times is not None:
            body["times"] = _times(times)
        if percentiles is not None:
            body["percentiles"] = list(percentiles)
        job_id, sent_uuid = self._submit("submit/pm", body, job_uuid, extra)
        return Job(job_id, sent_uuid, self, self.performance_metrics_results)

    def performance_metrics_results(self, job_uuid: str) -> MetricsResult:
        """Read the results of a finished performance metrics job."""
        data = self._json("GET", "results/pm", (list, dict), params={"uuid": job_uuid})
        return MetricsResult(data if isinstance(data, list) else [data])

    def performance_metrics(
        self,
        segments: Iterable[SegmentLike] | Mapping[str, Iterable[SegmentLike]],
        start: DateLike | None = None,
        end: DateLike | None = None,
        *,
        timeout: float = 3600,
        poll_interval: float = 40,
        **options: Any,
    ) -> MetricsResult:
        """Submit a metrics job, wait for it, and read the results. See submit_performance_metrics."""
        job = self.submit_performance_metrics(segments, start, end, **options)
        return job.wait(timeout, poll_interval).result()

    # User delay cost jobs

    def submit_user_delay_cost(
        self,
        segments: Iterable[SegmentLike],
        start: DateLike,
        end: DateLike,
        *,
        passenger_cost: CostLike,
        commercial_cost: CostLike,
        volume_sources: Iterable[str],
        data_source: str = "inrix_tmc",
        percent_commercial: int | None = 10,
        car_occupancy: float | None = None,
        compare_to: Literal["avgspeed", "freeflow", "speedLimit"] | None = None,
        threshold: int | None = None,
        threshold_type: Literal["none", "average", "reference", "absolute", "speedLimit"] | None = None,
        job_uuid: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> Job[UserDelayCostResult]:
        """Submit a job for the cost of delay. The end date is exclusive.

        Costs are per hour. Give one number for all years, or a mapping of year to cost. volume_sources is in
        order of priority, for example ["inrix_2019"]. percent_commercial is the share of commercial vehicles.
        With None, RITIS uses the share from the volume source, and that share can be zero.

        job_uuid sets your own UUID for the job. extra adds or replaces fields of the request body, with the
        field names from the RITIS documentation.
        """
        if data_source.endswith("_xd"):
            raise ValueError("User delay cost supports TMC segments only")
        dates = _date_range(start, end)
        last_day = _date(end) - timedelta(days=1)
        years = range(_date(start).year, last_day.year + 1)
        body: dict[str, Any] = {
            "dataSourceId": data_source,
            "segments": _segments(segments, data_source),
            "dates": [dates],
            "costs": {
                COMMERCIAL_COST: _yearly_cost(commercial_cost, years),
                PASSENGER_COST: _yearly_cost(passenger_cost, years),
            },
            "volumePriority": _text_list(volume_sources),
            "useDefaultPercent": percent_commercial is None,
        }
        optional = {
            "percentCommercial": percent_commercial,
            "carOccupancy": car_occupancy,
            "calculateAgainst": compare_to,
            "threshold": threshold,
            "thresholdType": threshold_type,
        }
        body.update({name: value for name, value in optional.items() if value is not None})
        job_id, sent_uuid = self._submit("submit/udc", body, job_uuid, extra)
        return Job(job_id, sent_uuid, self, self.user_delay_cost_results)

    def user_delay_cost_results(self, job_uuid: str) -> UserDelayCostResult:
        """Read the results of a finished user delay cost job."""
        return UserDelayCostResult(self._json("GET", "results/udc", dict, params={"uuid": job_uuid}))

    def user_delay_cost(
        self,
        segments: Iterable[SegmentLike],
        start: DateLike,
        end: DateLike,
        *,
        timeout: float = 3600,
        poll_interval: float = 40,
        **options: Any,
    ) -> UserDelayCostResult:
        """Submit a delay cost job, wait for it, and read the results. See submit_user_delay_cost."""
        job = self.submit_user_delay_cost(segments, start, end, **options)
        return job.wait(timeout, poll_interval).result()

    # Jobs

    def job_status(self, job_id: str) -> JobStatus:
        """Read the status of a job. This uses the job id, not the UUID."""
        try:
            data = self._json("GET", "jobs/status", dict, params={"jobId": job_id})
            state = data.get("state")
            value = data.get("progress")
            try:
                progress = 0.0 if value is None or value == "" else float(value)
            except (TypeError, ValueError, OverflowError):
                raise RitisError("jobs/status returned invalid progress") from None
            if not isinstance(state, str) or not state.strip() or not math.isfinite(progress):
                raise RitisError("jobs/status returned data in an unexpected format")
        except RitisError as error:
            error.job_id = job_id
            raise
        return JobStatus(
            id=data.get("id") or job_id,
            state=state,
            progress=progress,
            start_time=data.get("startTime"),
            end_time=data.get("endTime"),
        )

    def wait_for_job(self, job_id: str, *, timeout: float = 3600, poll_interval: float = 40) -> JobStatus:
        """Wait until a job succeeds. Raises JobFailedError or JobTimeoutError.

        Retries of a failed status check can add some minutes to the timeout.
        """
        deadline = time.monotonic() + timeout
        status = self.job_status(job_id)
        while True:
            if status.succeeded:
                return status
            if status.failed:
                raise JobFailedError(job_id, status.state)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(poll_interval, remaining))
            if time.monotonic() >= deadline:
                break
            status = self.job_status(job_id)
        error = JobTimeoutError(f"Job {job_id} did not finish in {timeout:.0f} seconds")
        error.job_id = job_id
        raise error

    # Requests

    def _submit(
        self, path: str, body: dict[str, Any], job_uuid: str | None, extra: Mapping[str, Any] | None
    ) -> tuple[str, str]:
        sent = {**body, "uuid": job_uuid or str(uuid_module.uuid4()), **(extra or {})}
        try:
            data = self._json("POST", path, dict, json=sent, repeatable=False)
            message = data.get("errorMessage")
            if message not in (None, "", "null"):
                raise RitisError(f"RITIS rejected the job: {self._http.redact(str(message))}")
            if not data.get("id"):
                raise RitisError(f"{path} did not return a job id")
        except RitisError as error:
            error.job_uuid = sent["uuid"]
            raise
        return data["id"], sent["uuid"]

    def _items(self, parse: Callable[[Any], ItemT], method: str, path: str, **options: Any) -> list[ItemT]:
        found = self._json(method, path, list, **options)
        try:
            return [parse(item) for item in found]
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise RitisError(f"{path} returned data in an unexpected format") from error

    def _json(self, method: str, path: str, kind: type | tuple[type, ...], **options: Any) -> Any:
        response = self._http.send(method, path, **options)
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, kind):
            raise RitisError(f"{path} returned data in an unexpected format")
        return data


def _text_list(value: str | Iterable[str]) -> list[str]:
    items = [value] if isinstance(value, str) else list(value)
    if not items:
        raise ValueError("A list of values must not be empty")
    return items


def _segment_ids(segments: Iterable[SegmentLike]) -> list[str]:
    items: list[SegmentLike] = [segments] if isinstance(segments, str) else list(segments)
    ids = [item.tmc if isinstance(item, Segment) else str(item) for item in items]
    if not ids or not all(ids):
        raise ValueError("Give at least one segment, and an id for each segment")
    return list(dict.fromkeys(cast(list[str], ids)))


def _segments(segments: Iterable[SegmentLike], data_source: str) -> dict[str, Any]:
    return {"type": "xd" if data_source.endswith("_xd") else "tmc", "ids": _segment_ids(segments)}


def _date(value: DateLike) -> date:
    if isinstance(value, datetime):
        if value.time() != datetime.min.time():
            raise ValueError("Dates must not contain a time. Use times to select hours")
        return value.date()
    return value if isinstance(value, date) else date.fromisoformat(value)


def _date_range(start: DateLike, end: DateLike) -> dict[str, str]:
    first, last = _date(start), _date(end)
    if last <= first:
        raise ValueError("end must be after start, because the end date is exclusive")
    return {"start": first.isoformat(), "end": last.isoformat()}


def _days(days: Sequence[int | str] | None) -> list[int]:
    if days is None:
        return list(range(7))
    numbers = set()
    for day in [days] if isinstance(days, str) else days:
        if isinstance(day, str):
            matches = [
                i for i, name in enumerate(DAY_NAMES) if len(day) >= 3 and name.startswith(day.lower())
            ]
            if not matches:
                raise ValueError(f"Unknown day: {day}")
            numbers.add(matches[0])
        elif 0 <= day <= 6:
            numbers.add(day)
        else:
            raise ValueError("Day numbers go from 0 (Sunday) to 6 (Saturday)")
    if not numbers:
        raise ValueError("Give at least one day")
    return sorted(numbers)


def _not_empty(values: Iterable[ItemT], name: str) -> list[ItemT]:
    items = list(values)
    if not items:
        raise ValueError(f"{name} must not be empty")
    return items


def _granularity(minutes: int | None) -> int:
    value = -1 if minutes is None else minutes
    if value not in GRANULARITIES:
        raise ValueError("Granularity must be 1, 5, 10, 15, 30 or 60 minutes, or None")
    return value


def _times(times: Iterable[TimeRange]) -> list[dict[str, str | None]]:
    ranges = _not_empty(times, "times")
    return [{"start": _clock(start), "end": None if end is None else _clock(end)} for start, end in ranges]


def _clock(value: str) -> str:
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?", value):
        raise ValueError(f"Write times as HH:MM or HH:MM:SS, not {value}")
    return value if value.count(":") == 2 else f"{value}:00"


def _interval(interval: Interval, index: int) -> dict[str, Any]:
    if interval.granularity == "day_of_week":
        granularity: dict[str, Any] = {"type": "day_of_week", "value": 1}
    else:
        granularity = {"type": "minutes", "value": _granularity(interval.granularity)}
    return {
        "dateRange": _date_range(interval.start, interval.end),
        "dow": _days(interval.days),
        "granularity": granularity,
        "intervalName": interval.name or f"interval {index + 1}",
        "periodId": index,
        "useDayOfWeekIntervalName": False,
    }


def _yearly_cost(cost: CostLike, years: Iterable[int]) -> dict[str, float]:
    if isinstance(cost, Mapping):
        missing = [year for year in years if year not in cost]
        if missing:
            raise ValueError(f"Give a cost for these years: {', '.join(map(str, missing))}")
        return {str(year): float(value) for year, value in cost.items()}
    return {str(year): float(cost) for year in years}
