"""Unofficial Python client for the RITIS Probe Data Analytics (PDA) API."""

from .client import PDAClient
from .errors import (
    APIError,
    AuthenticationError,
    ConnectionFailedError,
    InvalidRequestError,
    JobFailedError,
    JobNotFinishedError,
    JobTimeoutError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    RitisError,
    UnsupportedSourceError,
)
from .jobs import Job
from .models import (
    Bottleneck,
    BottleneckElement,
    BottleneckSearch,
    ExportResult,
    Interval,
    JobStatus,
    MetricsResult,
    Segment,
    ServiceInfo,
    UserDelayCostResult,
)

__version__ = "0.1.0"

__all__ = [
    "APIError",
    "AuthenticationError",
    "Bottleneck",
    "BottleneckElement",
    "BottleneckSearch",
    "ConnectionFailedError",
    "ExportResult",
    "Interval",
    "InvalidRequestError",
    "Job",
    "JobFailedError",
    "JobNotFinishedError",
    "JobStatus",
    "JobTimeoutError",
    "MetricsResult",
    "NotFoundError",
    "PDAClient",
    "PermissionDeniedError",
    "RateLimitError",
    "RitisError",
    "Segment",
    "ServiceInfo",
    "UnsupportedSourceError",
    "UserDelayCostResult",
]
