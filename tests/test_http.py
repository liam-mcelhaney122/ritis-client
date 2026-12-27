import traceback

import pytest
import requests
from conftest import API_KEY

from ritis_client import (
    APIError,
    AuthenticationError,
    ConnectionFailedError,
    InvalidRequestError,
    JobNotFinishedError,
    NotFoundError,
    PDAClient,
    PermissionDeniedError,
    RateLimitError,
    UnsupportedSourceError,
)

SUBMITTED = {"id": "job-1", "startTime": None, "errorMessage": None}


def submit(client):
    return client.submit_export(["101+00001"], "2026-01-01", "2026-01-02")


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, InvalidRequestError),
        (401, AuthenticationError),
        (404, NotFoundError),
        (454, NotFoundError),
        (455, JobNotFinishedError),
        (494, PermissionDeniedError),
        (495, PermissionDeniedError),
        (496, UnsupportedSourceError),
        (497, UnsupportedSourceError),
        (498, APIError),
    ],
)
def test_error_status_raises_a_specific_error_without_retry(ritis, client, status, error):
    ritis.reply("The reason", status)
    with pytest.raises(error, match="The reason") as caught:
        client.info()
    assert caught.value.status_code == status
    assert len(ritis.requests) == 1


def test_rate_limit_waits_longer_than_the_time_for_one_new_request(ritis, client):
    ritis.reply("slow down", 429).reply([])
    client.search_segments(state="PA")
    assert ritis.sleeps == [40.0]


def test_rate_limit_error_after_the_last_retry(ritis):
    client = PDAClient(API_KEY, max_retries=1)
    ritis.reply("no", 429).reply("no", 429)
    with pytest.raises(RateLimitError):
        client.info()


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_searches_retry_a_gateway_error(ritis, client, status):
    ritis.reply("busy", status).fail(requests.ConnectionError).reply([])
    assert client.search_segments(state="PA") == []
    assert ritis.sleeps == [2.0, 4.0]


@pytest.mark.parametrize("failure", [504, requests.ReadTimeout])
def test_submit_is_not_repeated_when_ritis_can_have_accepted_it(ritis, client, failure):
    ritis.reply("busy", failure) if isinstance(failure, int) else ritis.fail(failure)
    with pytest.raises((APIError, ConnectionFailedError)):
        submit(client)
    assert len(ritis.requests) == 1


def test_submit_is_repeated_when_ritis_rejected_it(ritis, client):
    ritis.reply("limit", 429).reply(SUBMITTED)
    assert submit(client).id == "job-1"
    assert ritis.body(0) == ritis.body(1)


@pytest.mark.parametrize(
    "prepare",
    [
        lambda ritis: ritis.reply(f"bad key {API_KEY} and secret%2Bkey%2F42", 401),
        lambda ritis: ritis.fail(requests.ConnectionError),
        lambda ritis: ritis.fail(requests.ReadTimeout),
    ],
)
def test_the_api_key_is_not_in_any_error(ritis, prepare):
    client = PDAClient(API_KEY, max_retries=0)
    prepare(ritis)
    with pytest.raises(Exception) as caught:
        client.info()
    text = "".join(traceback.format_exception(caught.value)) + repr(caught.value)
    assert API_KEY not in text
    assert "secret%2Bkey%2F42" not in text
    assert caught.value.__context__ is None


def test_the_key_can_come_from_the_environment(ritis, monkeypatch):
    monkeypatch.setenv("RITIS_API_KEY", " from-env \n")
    ritis.reply([])
    PDAClient().search_segments(state="PA")
    assert ritis.query()["key"] == "from-env"


def test_a_missing_key_is_an_error(monkeypatch):
    monkeypatch.delenv("RITIS_API_KEY", raising=False)
    with pytest.raises(ValueError, match="RITIS_API_KEY"):
        PDAClient()


def test_an_html_error_page_becomes_plain_text(ritis, client):
    ritis.reply("<html><style>body {color:red}</style><h1>Unauthorized</h1></html>", 401)
    with pytest.raises(AuthenticationError) as caught:
        client.info()
    assert caught.value.message == "Unauthorized"
