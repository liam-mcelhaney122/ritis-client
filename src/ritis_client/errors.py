"""Exceptions raised by the client. Every one is a RitisError."""


class RitisError(Exception):
    """Base class for all errors from this library.

    job_id and job_uuid are set when the error is about a job. Use them to get the results later.
    """

    job_id: str | None = None
    job_uuid: str | None = None


class ConnectionFailedError(RitisError):
    """The request did not get a response."""


class APIError(RitisError):
    """RITIS returned an error status."""

    def __init__(self, status_code: int, path: str, message: str):
        self.status_code = status_code
        self.path = path
        self.message = message
        super().__init__(f"HTTP {status_code} from {path}: {message}")


class InvalidRequestError(APIError):
    """RITIS could not accept the request (400)."""


class AuthenticationError(APIError):
    """The API key is missing or not valid (401)."""


class NotFoundError(APIError):
    """The job, UUID, or bottleneck does not exist (404, 454)."""


class RateLimitError(APIError):
    """The hourly request limit or the limit of three running jobs was reached (429)."""


class JobNotFinishedError(APIError):
    """Results were requested before the job finished (455)."""


class PermissionDeniedError(APIError):
    """The API key has no access to the data source or volume source (494, 495)."""


class UnsupportedSourceError(APIError):
    """RITIS does not know the data source or volume source (496, 497)."""


class JobFailedError(RitisError):
    """The job ended without results."""

    def __init__(self, job_id: str, state: str):
        self.job_id = job_id
        self.state = state
        super().__init__(f"Job {job_id} ended with state {state}")


class JobTimeoutError(RitisError, TimeoutError):
    """The job did not finish in the allowed time. It can still finish later."""


_BY_STATUS: dict[int, type[APIError]] = {
    400: InvalidRequestError,
    401: AuthenticationError,
    404: NotFoundError,
    429: RateLimitError,
    454: NotFoundError,
    455: JobNotFinishedError,
    494: PermissionDeniedError,
    495: PermissionDeniedError,
    496: UnsupportedSourceError,
    497: UnsupportedSourceError,
}


def error_for(status_code: int, path: str, message: str) -> APIError:
    return _BY_STATUS.get(status_code, APIError)(status_code, path, message)
