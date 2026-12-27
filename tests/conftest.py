from __future__ import annotations

import io
import json
import zipfile
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from requests.adapters import HTTPAdapter

from ritis_client import PDAClient

API_KEY = "secret+key/42"


class FakeRitis:
    """Answers requests below the requests library, so tests see real URLs and real exceptions."""

    def __init__(self) -> None:
        self.replies: list[Any] = []
        self.requests: list[requests.PreparedRequest] = []
        self.sleeps: list[float] = []
        self.now = 0.0

    def reply(self, body: Any = None, status: int = 200) -> FakeRitis:
        self.replies.append((status, body))
        return self

    def fail(self, error: type[Exception]) -> FakeRitis:
        self.replies.append(error)
        return self

    def send(self, _adapter: HTTPAdapter, request: requests.PreparedRequest, **_: Any) -> requests.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, type):
            raise reply(f"Max retries exceeded with url: {request.url}")
        status, body = reply
        content = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body))
        response = requests.Response()
        response.status_code = status
        response.url = request.url or ""
        response.raw = io.BytesIO(content if isinstance(content, bytes) else content.encode())
        return response

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def body(self, index: int = -1) -> dict[str, Any]:
        return json.loads(self.requests[index].body or b"{}")

    def path(self, index: int = -1) -> str:
        return urlsplit(self.requests[index].url or "").path

    def query(self, index: int = -1) -> dict[str, str]:
        parts = parse_qs(urlsplit(self.requests[index].url or "").query)
        return {name: values[0] for name, values in parts.items()}


@pytest.fixture
def ritis(monkeypatch: pytest.MonkeyPatch) -> FakeRitis:
    fake = FakeRitis()
    monkeypatch.setattr(HTTPAdapter, "send", lambda adapter, request, **kw: fake.send(adapter, request, **kw))
    monkeypatch.setattr("time.sleep", fake.sleep)
    monkeypatch.setattr("time.monotonic", lambda: fake.now)
    return fake


@pytest.fixture
def client(ritis: FakeRitis) -> PDAClient:
    return PDAClient(API_KEY)


@pytest.fixture
def export_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Contents.txt", "")
        archive.writestr(
            "Readings.csv", "tmc_code,measurement_tstamp,speed\n101+00001,2026-01-01T00:00:00-05,55.5\n"
        )
        archive.writestr("TMC_Identification.csv", "\ufefftmc,road,zip\n101+00001,I-1,01234\n")
    return buffer.getvalue()
