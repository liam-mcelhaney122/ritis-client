from datetime import date, datetime, timezone

import pytest
import requests
from conftest import API_KEY

from ritis_client import ConnectionFailedError, Interval, JobFailedError, JobTimeoutError, RitisError, Segment

SUBMITTED = {"id": "job-1", "startTime": None, "errorMessage": None}
IDS = ["101+00001", "101-00002"]


def status(state, progress=50.0):
    return {"id": "job-1", "state": state, "progress": progress, "startTime": "s", "endTime": None}


def test_info_reads_the_html_table(ritis, client):
    ritis.reply(
        "<table><tr><td>Timestamp</td><td>Monday June 11</td></tr>\n"
        "<tr><td>Uptime</td><td>3w 1d</td></tr></table>"
    )
    info = client.info()
    assert (info.timestamp, info.uptime) == ("Monday June 11", "3w 1d")
    assert ritis.path() == "/v2/info"


def test_segment_search_sends_filters_and_parses_segments(ritis, client):
    ritis.reply([{"tmc": "101+00001", "roadName": "I-1", "startLatitude": 35.5, "nhsFClass": "1"}])
    found = client.search_segments(
        county=["Berks, PA"],
        road_class="Interstate",
        exclude_direction="NORTHBOUND",
        near=(40.4, -75.9),
        near_degrees=0.1,
        properties=["tmc", "road_name"],
    )
    assert found == [Segment(tmc="101+00001", road_name="I-1", start_latitude=35.5, nhs_f_class="1")]
    assert ritis.path() == "/v2/segment/search/tmcs"
    assert ritis.body() == {
        "county": ["Berks, PA"],
        "roadClass": ["Interstate"],
        "directionNot": ["NORTHBOUND"],
        "point": {"latitude": 40.4, "longitude": -75.9, "degrees": 0.1},
        "propertiesToReturn": ["tmc", "roadName"],
        "dataSourceId": "inrix_tmc",
    }


@pytest.mark.parametrize(
    "filters", [{}, {"near_degrees": 1.0}, {"state": []}, {"state": "PA", "properties": ["roadName"]}]
)
def test_segment_search_rejects_bad_filters(client, filters):
    with pytest.raises(ValueError):
        client.search_segments(**filters)


def test_bottleneck_search_and_elements_share_a_uuid(ritis, client):
    ritis.reply([{"id": "G__1", "headLocation": "I-1", "impact": 4.5, "tmcs": ["101+00001"]}])
    ritis.reply([{"startTime": 1456837851, "endTime": 1456837911, "tmcs": ["101+00001"]}])
    search = client.search_bottlenecks(IDS, "2026-01-01", "2026-01-01", max_count=5, match_full_queue=True)
    assert ritis.body() == {
        "uuid": search.uuid,
        "provider": "inrix_tmc",
        "startDate": "2026-01-01",
        "endDate": "2026-01-01",
        "tmcs": IDS,
        "matchFullTmcQueue": True,
        "maxCount": 5,
    }
    assert len(search) == 1
    elements = client.bottleneck_elements(search[0].id, search.uuid)
    assert ritis.query() == {"id": "G__1", "uuid": search.uuid, "key": API_KEY}
    assert elements[0].start == datetime(2016, 3, 1, 13, 10, 51, tzinfo=timezone.utc)


def test_export_submits_waits_and_downloads(ritis, client, export_zip):
    ritis.reply(SUBMITTED).reply(status("PENDING")).reply(status("ZIPPING")).reply(status("SUCCEEDED"))
    ritis.reply(export_zip)
    with client.export([Segment(tmc=IDS[0]), IDS[1]], date(2026, 1, 1), date(2026, 1, 2)) as result:
        assert list(result.readings()) == [
            {"tmc_code": IDS[0], "measurement_tstamp": "2026-01-01T00:00:00-05", "speed": "55.5"}
        ]
        assert list(result.segments()) == [{"tmc": IDS[0], "road": "I-1", "zip": "01234"}]
    body = ritis.body(0)
    assert body.pop("uuid") == ritis.query()["uuid"]
    assert body == {
        "country": "USA",
        "dates": [{"start": "2026-01-01", "end": "2026-01-02"}],
        "dow": [0, 1, 2, 3, 4, 5, 6],
        "dsFields": [{"id": "inrix_tmc", "columns": ["speed"]}],
        "granularity": {"type": "minutes", "value": 5},
        "segments": {"type": "tmc", "ids": IDS},
        "travelTimeUnits": "seconds",
        "includeIsoTzd": True,
        "addNullRecords": False,
    }
    assert [ritis.path(i) for i in range(5)] == [
        "/v2/submit/export",
        "/v2/jobs/status",
        "/v2/jobs/status",
        "/v2/jobs/status",
        "/v2/results/export",
    ]
    assert ritis.query(1)["jobId"] == "job-1"
    assert ritis.sleeps == [40, 40]


def test_export_options(ritis, client):
    ritis.reply(SUBMITTED)
    client.submit_export(
        ["1000000001"],
        "2026-01-01",
        "2026-01-02",
        data_source="inrix_xd",
        granularity_minutes=None,
        days=["Mon", "saturday", 0],
        times=[("06:00", "10:00:30")],
        confidence=[30],
        include_incalculable=False,
        volume_sources="INRIX_2019",
        title="t",
        description="d",
    )
    body = ritis.body()
    assert body["segments"] == {"type": "xd", "ids": ["1000000001"]}
    assert body["granularity"]["value"] == -1
    assert body["dow"] == [0, 1, 6]
    assert body["times"] == [{"start": "06:00:00", "end": "10:00:30"}]
    assert body["dsFields"][0]["qualityFilter"] == {"thresholds": [30], "includeIncalculable": False}
    assert (body["volumeSourceIds"], body["title"], body["description"]) == (["INRIX_2019"], "t", "d")


@pytest.mark.parametrize(
    ("segments", "end", "options"),
    [
        ([], "2026-01-02", {}),
        ([Segment(road_name="I-1")], "2026-01-02", {}),
        (IDS, "2026-01-01", {}),
        (IDS, "2026-01-02", {"days": ["Funday"]}),
        (IDS, "2026-01-02", {"days": [7]}),
        (IDS, "2026-01-02", {"days": []}),
        (IDS, "2026-01-02", {"confidence": [30], "confidence_range": (0, 1)}),
        (IDS, "2026-01-02", {"confidence": []}),
        (IDS, "2026-01-02", {"times": []}),
        (IDS, "2026-01-02", {"times": [("6:00", "9:30")]}),
        (IDS, "2026-01-02", {"granularity_minutes": 7}),
        (IDS, datetime(2026, 1, 2, 17), {}),
    ],
)
def test_export_rejects_bad_input_before_a_request(ritis, client, segments, end, options):
    with pytest.raises(ValueError):
        client.submit_export(segments, "2026-01-01", end, **options)
    assert ritis.requests == []


def test_a_rejected_job_raises(ritis, client):
    ritis.reply({"id": None, "errorMessage": "too much data"})
    with pytest.raises(RitisError, match="too much data"):
        client.submit_export(IDS, "2026-01-01", "2026-01-02")


@pytest.mark.parametrize("state", ["FAILED", "KILLED"])
def test_a_failed_job_raises(ritis, client, state):
    ritis.reply(status(state))
    with pytest.raises(JobFailedError, match=state):
        client.wait_for_job("job-1")


def test_wait_stops_at_the_timeout(ritis, client):
    for _ in range(4):
        ritis.reply(status("UNDEFINED"))
    with pytest.raises(JobTimeoutError):
        client.wait_for_job("job-1", timeout=100, poll_interval=40)
    assert ritis.now == 100


def test_performance_metrics_for_one_period(ritis, client):
    ritis.reply(SUBMITTED).reply(status("SUCCEEDED")).reply([{"speed": 58.4, "tmcGroupAlias": "all"}])
    result = client.performance_metrics(IDS, "2026-01-01", "2026-02-01", percentiles=[50, 95])
    assert result[0]["speed"] == 58.4
    body = ritis.body(0)
    assert body["groupSegments"] == [{"alias": "all", "segments": {"type": "tmc", "ids": IDS}}]
    assert body["percentiles"] == [50, 95]
    assert body["requestIntervals"] == [
        {
            "dateRange": {"start": "2026-01-01", "end": "2026-02-01"},
            "dow": [0, 1, 2, 3, 4, 5, 6],
            "granularity": {"type": "minutes", "value": -1},
            "intervalName": "interval 1",
            "periodId": 0,
            "useDayOfWeekIntervalName": False,
        }
    ]
    assert ritis.path(0) == "/v2/submit/pm"
    assert ritis.path() == "/v2/results/pm"


def test_performance_metrics_for_groups_and_intervals(ritis, client):
    ritis.reply(SUBMITTED)
    client.submit_performance_metrics(
        {"north": [IDS[0]], "south": [IDS[1]]},
        intervals=[
            Interval("2025-01-01", "2025-02-01", name="before"),
            Interval("2026-01-01", "2026-02-01", days=["mon"], granularity="day_of_week"),
        ],
    )
    body = ritis.body()
    assert [group["alias"] for group in body["groupSegments"]] == ["north", "south"]
    first, second = body["requestIntervals"]
    assert (first["intervalName"], first["periodId"]) == ("before", 0)
    assert (second["periodId"], second["dow"]) == (1, [1])
    assert second["granularity"] == {"type": "day_of_week", "value": 1}


def test_performance_metrics_needs_one_way_to_give_dates(client):
    with pytest.raises(ValueError):
        client.submit_performance_metrics(IDS)
    with pytest.raises(ValueError):
        client.submit_performance_metrics(IDS, "2026-01-01", "2026-01-02", intervals=[Interval("a", "b")])


def test_user_delay_cost(ritis, client):
    ritis.reply(SUBMITTED).reply(status("SUCCEEDED"))
    ritis.reply(
        {
            "grand_totals": {"combined": {"delay_cost": 9.5}},
            "daily_results": [
                {"day": "2025-12-31", "values": [{"hour": 0, "combined": {"delay_cost": 1.5}}]}
            ],
        }
    )
    result = client.user_delay_cost(
        IDS,
        "2025-12-31",
        "2026-01-02",
        passenger_cost=20,
        commercial_cost={2025: 60, 2026: 61.5},
        volume_sources=["inrix_2019"],
        percent_commercial=12,
    )
    body = ritis.body(0)
    assert body["costs"] == {
        "catt.inrix.udc.commercial": {"2025": 60.0, "2026": 61.5},
        "catt.inrix.udc.passenger": {"2025": 20.0, "2026": 20.0},
    }
    assert body["volumePriority"] == ["inrix_2019"]
    assert (body["percentCommercial"], body["useDefaultPercent"]) == (12, False)
    assert "threshold" not in body
    assert result.grand_totals["combined"]["delay_cost"] == 9.5
    assert result.to_dataframe().to_dict("records") == [
        {"day": "2025-12-31", "hour": 0, "combined_delay_cost": 1.5}
    ]


def test_user_delay_cost_needs_a_cost_for_each_year_with_data(ritis, client):
    options = {"passenger_cost": 20, "volume_sources": ["inrix_2019"], "commercial_cost": {2025: 60}}
    with pytest.raises(ValueError, match="2026"):
        client.submit_user_delay_cost(IDS, "2025-12-31", "2026-01-02", **options)
    ritis.reply(SUBMITTED)
    client.submit_user_delay_cost(IDS, "2025-12-31", "2026-01-01", **options)


def test_unexpected_response_format_raises(ritis, client):
    ritis.reply("<html>maintenance</html>")
    with pytest.raises(RitisError, match="unexpected format"):
        client.search_segments(state="PA")


def test_bottleneck_id_is_decoded_before_the_element_request(ritis, client):
    ritis.reply([])
    client.bottleneck_elements("hd_I-1+N+%40+MAIN+ST%2FEXIT+7", "search")
    assert ritis.query()["id"] == "hd_I-1 N @ MAIN ST/EXIT 7"


def test_incalculable_scores_can_be_excluded_without_another_filter(ritis, client):
    ritis.reply(SUBMITTED)
    client.submit_export(IDS, "2026-01-01", "2026-01-02", include_incalculable=False)
    assert ritis.body()["dsFields"][0]["qualityFilter"] == {"includeIncalculable": False}


def test_extra_fields_own_uuid_midnight_and_duplicate_segments(ritis, client):
    ritis.reply(SUBMITTED)
    dates = [{"start": "2026-01-01", "end": "2026-01-02"}, {"start": "2026-02-01", "end": "2026-02-02"}]
    job = client.submit_export(
        IDS + IDS,
        "2026-01-01",
        "2026-01-02",
        times=[("20:00", None)],
        job_uuid="my-uuid",
        extra={"dates": dates},
    )
    body = ritis.body()
    assert (job.uuid, body["uuid"], body["dates"]) == ("my-uuid", "my-uuid", dates)
    assert body["times"] == [{"start": "20:00:00", "end": None}]
    assert body["segments"]["ids"] == IDS


def test_errors_after_submit_keep_the_job_ids(ritis, client):
    ritis.reply(SUBMITTED).reply(status("UNDEFINED")).reply(status("UNDEFINED"))
    with pytest.raises(JobTimeoutError) as caught:
        client.export(IDS, "2026-01-01", "2026-01-02", timeout=30)
    assert (caught.value.job_id, caught.value.job_uuid) == ("job-1", ritis.body(0)["uuid"])
    assert ritis.now == 30


def test_a_submit_timeout_keeps_the_uuid(ritis, client):
    ritis.fail(requests.ReadTimeout)
    with pytest.raises(ConnectionFailedError) as caught:
        client.submit_export(IDS, "2026-01-01", "2026-01-02")
    assert caught.value.job_uuid == ritis.body()["uuid"]


def test_a_rejected_job_message_does_not_contain_the_key(ritis, client):
    ritis.reply({"id": None, "errorMessage": f"bad url ?key={API_KEY}"})
    with pytest.raises(RitisError) as caught:
        client.submit_export(IDS, "2026-01-01", "2026-01-02")
    assert API_KEY not in str(caught.value)


def test_delay_cost_sends_the_commercial_share(ritis, client):
    options = {"passenger_cost": 20, "commercial_cost": 60, "volume_sources": ["inrix_2019"]}
    ritis.reply(SUBMITTED).reply(SUBMITTED)
    client.submit_user_delay_cost(IDS, "2026-01-01", "2026-01-02", **options)
    assert (ritis.body()["percentCommercial"], ritis.body()["useDefaultPercent"]) == (10, False)
    client.submit_user_delay_cost(IDS, "2026-01-01", "2026-01-02", percent_commercial=None, **options)
    assert "percentCommercial" not in ritis.body()
    assert ritis.body()["useDefaultPercent"] is True
    with pytest.raises(ValueError, match="TMC"):
        client.submit_user_delay_cost(IDS, "2026-01-01", "2026-01-02", data_source="inrix_xd", **options)


@pytest.mark.parametrize("options", [{"segments": {}}, {"segments": IDS, "intervals": []}])
def test_performance_metrics_rejects_empty_input(client, options):
    dates = {} if "intervals" in options else {"start": "2026-01-01", "end": "2026-01-02"}
    with pytest.raises(ValueError, match="empty"):
        client.submit_performance_metrics(**options, **dates)


def test_malformed_data_raises_a_library_error(ritis, client):
    ritis.reply([{"tmcs": []}]).reply([{"startTime": None}]).reply(["text"]).reply("<html>Maintenance</html>")
    with pytest.raises(RitisError, match="get_bottlenecks"):
        client.search_bottlenecks(IDS, "2026-01-01", "2026-01-01")
    with pytest.raises(RitisError, match="get_elements"):
        client.bottleneck_elements("a", "b")
    with pytest.raises(RitisError, match="segment/search"):
        client.search_segments(state="PA")
    with pytest.raises(RitisError, match="info"):
        client.info()


@pytest.mark.parametrize("reply", [{}, status(["RUNNING"]), status("RUNNING", "bad"), status("RUNNING", {})])
def test_invalid_status_stops_polling_and_keeps_ids(ritis, client, reply):
    ritis.reply(SUBMITTED).reply(reply)
    job = client.submit_export(IDS, "2026-01-01", "2026-01-02")
    with pytest.raises(RitisError, match="jobs/status") as caught:
        job.wait()
    assert (caught.value.job_id, caught.value.job_uuid) == (job.id, job.uuid)
    assert not ritis.sleeps


def test_job_status_error_keeps_ids(ritis, client):
    ritis.reply(SUBMITTED).reply("missing", 404)
    job = client.submit_export(IDS, "2026-01-01", "2026-01-02")
    with pytest.raises(RitisError) as caught:
        job.status()
    assert (caught.value.job_id, caught.value.job_uuid) == (job.id, job.uuid)


def test_wait_does_not_start_another_request_at_the_deadline(ritis, client):
    ritis.reply(status("RUNNING")).reply(status("SUCCEEDED"))
    with pytest.raises(JobTimeoutError) as caught:
        client.wait_for_job("job-1", timeout=10)
    assert caught.value.job_id == "job-1"
    assert len(ritis.requests) == 1
    assert ritis.now == 10
