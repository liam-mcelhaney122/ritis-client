from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, quote_plus

import requests

from .errors import ConnectionFailedError, RateLimitError, RitisError, error_for

logger = logging.getLogger("ritis_client")

GATEWAY_ERRORS = {500, 502, 503, 504}
RATE_LIMIT_WAIT_SECONDS = 40.0


class HttpClient:
    """Sends requests and keeps the API key out of every error message."""

    def __init__(
        self, api_key: str, base_url: str, timeout: float, max_retries: int, session: requests.Session | None
    ):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max_retries
        self._session = session or requests.Session()
        self._owns_session = session is None

    def close(self) -> None:
        if self._owns_session:
            self._session.close()

    def send(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        stream: bool = False,
        repeatable: bool = True,
    ) -> requests.Response:
        """Send one request. A request that is not repeatable is retried only when RITIS rejected it."""
        attempt = 0
        while True:
            response, failure, temporary = self._send_once(method, path, params, json, stream)
            if response is not None and response.ok:
                return response
            if response is not None:
                error: RitisError = error_for(response.status_code, path, self._message(response))
                response.close()
                gateway_error = response.status_code in GATEWAY_ERRORS
            else:
                error = ConnectionFailedError(f"{method} {path} failed: {failure}")
                gateway_error = temporary
            rate_limited = isinstance(error, RateLimitError)
            if attempt >= self._max_retries or not (rate_limited or (gateway_error and repeatable)):
                raise error
            delay = RATE_LIMIT_WAIT_SECONDS if rate_limited else 2.0 * 2**attempt
            logger.info("%s. Retry in %.0f s.", error, delay)
            time.sleep(delay)
            attempt += 1

    def _send_once(
        self, method: str, path: str, params: Mapping[str, Any] | None, json: Any, stream: bool
    ) -> tuple[requests.Response | None, str, bool]:
        try:
            response = self._session.request(
                method,
                f"{self._base_url}/{path.lstrip('/')}",
                params={**(params or {}), "key": self._api_key},
                json=json,
                stream=stream,
                timeout=self._timeout,
            )
        except requests.RequestException as error:
            # The text of this exception contains the URL, and the URL contains the API key.
            temporary = isinstance(error, (requests.ConnectionError, requests.Timeout))
            return None, type(error).__name__, temporary
        return response, "", False

    def _message(self, response: requests.Response) -> str:
        try:
            text = response.text
        except requests.RequestException:
            text = ""
        text = re.sub(r"<style.*?</style>|<[^>]+>", " ", text, flags=re.S | re.I)
        text = " ".join(text.split()) or response.reason or "no message"
        return self.redact(text)[:500]

    def redact(self, text: str) -> str:
        """Replace the API key, and its URL-encoded forms, in text from RITIS."""
        for form in {
            self._api_key,
            quote(self._api_key),
            quote(self._api_key, safe=""),
            quote_plus(self._api_key),
        }:
            text = re.sub(re.escape(form), "[API key]", text, flags=re.I)
        return text
