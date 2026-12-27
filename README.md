# ritis-client

[![Tests](https://github.com/liam-mcelhaney122/ritis-client/actions/workflows/tests.yml/badge.svg)](https://github.com/liam-mcelhaney122/ritis-client/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Typed](https://img.shields.io/badge/typing-strict-blue.svg)](src/ritis_client/py.typed)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

A Python client for the [RITIS](https://ritis.org) Probe Data Analytics (PDA) API. It gets probe speeds, travel
time metrics, bottlenecks, and user delay cost in a few lines of code.

This is an unofficial project. RITIS and the CATT Lab do not maintain or endorse it.

## Features

- All 11 endpoints of the PDA API, version 2.
- One call to submit a job, wait for it, and download the results.
- TMC and XD segments.
- Results as Python objects or pandas data frames.
- Retries that respect the RITIS request limits.
- Error messages that never contain your API key.

## Install

```bash
pip install "ritis-client[pandas] @ git+https://github.com/liam-mcelhaney122/ritis-client"
```

Remove `[pandas]` if you do not need data frames.

You need a PDA API key. RITIS gives keys to eligible agencies and their consultants. Ask support@ritis.org.

## Quick start

```bash
export RITIS_API_KEY="your key"
```

```python
from ritis_client import PDAClient

with PDAClient() as client:
    segments = client.search_segments(county="Berks, PA", road_class="Interstate")

    with client.export(segments, "2026-01-05", "2026-01-06", columns=["speed", "travel_time"]) as result:
        readings = result.to_dataframe()
```

`export` waits for the job. A small job can take a few minutes.

## Performance metrics

Give a mapping to get separate results for each group of segments.

```python
metrics = client.performance_metrics(
    {"northbound": northbound, "southbound": southbound},
    "2026-01-01",
    "2026-02-01",
    days=["mon", "tue", "wed", "thu", "fri"],
    times=[("06:00", "10:00")],
    percentiles=[50, 95],
)
metrics.to_dataframe()[["tmcGroupAlias", "travelTimeIndex", "planningTimeIndex"]]
```

To compare periods, use intervals.

```python
from ritis_client import Interval

client.performance_metrics(
    segments,
    intervals=[
        Interval("2025-01-01", "2025-02-01", name="before"),
        Interval("2026-01-01", "2026-02-01", name="after"),
    ],
)
```

## User delay cost

```python
cost = client.user_delay_cost(
    segments,
    "2026-01-01",
    "2026-02-01",
    passenger_cost=20.0,
    commercial_cost=60.0,
    volume_sources=["inrix_2019"],
)
cost.grand_totals["combined"]["delay_cost"]
```

The costs are examples. Use the hourly values that apply to your study. The client sends a commercial share of 10
percent. Set `percent_commercial` to change it.

## Other request fields

Use `extra` to add or replace any field of a job request, with the names from the
[RITIS documentation](https://pda-api.ritis.org/v2/docs/index.html).

```python
client.submit_export(
    segments,
    "2026-01-01",
    "2026-01-02",
    extra={
        "dates": [
            {"start": "2026-01-01", "end": "2026-01-02"},
            {"start": "2026-02-01", "end": "2026-02-02"},
        ]
    },
)
```

## Bottlenecks

```python
search = client.search_bottlenecks(segments, "2026-01-01", "2026-01-31", max_count=10)
for bottleneck in search:
    print(bottleneck.head_location, bottleneck.impact)

occurrences = client.bottleneck_elements(search[0].id, search.uuid)
```

## Submit now, download later

RITIS keeps results for 30 days. Save the job id and the UUID to get them from another process. If a wait stops
with an error, the error has the same values in `job_id` and `job_uuid`.

```python
job = client.submit_export(segments, "2026-01-01", "2026-02-01")
print(job.id, job.uuid)

# Later
client.wait_for_job(job_id)
with client.export_results(job_uuid) as result:
    result.save("january.zip")
```

## Endpoints

| Endpoint | Method |
|---|---|
| `GET /info` | `info` |
| `POST /segment/search/tmcs` | `search_segments` |
| `POST /get_bottlenecks` | `search_bottlenecks` |
| `GET /get_elements` | `bottleneck_elements` |
| `POST /submit/export` | `submit_export`, `export` |
| `GET /results/export` | `export_results`, `export` |
| `POST /submit/pm` | `submit_performance_metrics`, `performance_metrics` |
| `GET /results/pm` | `performance_metrics_results`, `performance_metrics` |
| `POST /submit/udc` | `submit_user_delay_cost`, `user_delay_cost` |
| `GET /results/udc` | `user_delay_cost_results`, `user_delay_cost` |
| `GET /jobs/status` | `job_status`, `wait_for_job` |

The RITIS Filter API and the RM3P Data Exchange Platform API are not supported. Their documentation is not
public.

## Things to know

- **End dates.** The end date is exclusive for exports, performance metrics, and user delay cost. The end date
  is inclusive for bottlenecks.
- **Request limit.** RITIS allows 100 requests in 60 minutes for each key. Each status check is one request.
- **Job limit.** RITIS runs three jobs of each type at a time for each key.
- **Large requests.** RITIS asks users to run large or scheduled requests from 2 AM to 4 AM Eastern time.
- **XD segments.** Exports and performance metrics support XD with `data_source="inrix_xd"`. Segment search,
  bottlenecks, and user delay cost use TMC only.
- **Submit errors.** The client does not send a job again after a timeout, because RITIS can have accepted it.
- **Export defaults.** The client asks for travel times in seconds and for time zone offsets in timestamps.
- **Data license.** Your agreement with RITIS and the data provider controls how you can use and share the data.

## Errors

Every error from RITIS is a `RitisError`. Arguments that the client knows are wrong raise `ValueError` before a
request.

| Error | Cause |
|---|---|
| `AuthenticationError` | The key is not valid |
| `InvalidRequestError` | RITIS could not read the request |
| `PermissionDeniedError` | The key has no access to the data source |
| `UnsupportedSourceError` | The data source or volume source does not exist |
| `RateLimitError` | A request or job limit was reached |
| `NotFoundError` | The job, search, or bottleneck does not exist |
| `JobNotFinishedError` | The results are not ready |
| `JobFailedError` | The job failed |
| `JobTimeoutError` | The job did not finish in the allowed time |
| `ConnectionFailedError` | RITIS did not respond |

To see retries, turn on `INFO` logs for `ritis_client`. RITIS requires the key in the URL, and
`urllib3` can write the full URL to its own logs. Set the `urllib3` logger to `ERROR` if you share your logs.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
