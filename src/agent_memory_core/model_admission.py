"""Trusted, bounded model-gateway admission failures.

Only the fixed status/code pairs below are classified.  Other HTTP failures
remain ordinary provider transport failures so a proxy or hosted API cannot
accidentally acquire AMC's special defer semantics.
"""
from __future__ import annotations

import json
import urllib.error


class AdmissionDeferred(RuntimeError):
    """The request was not started and may be retried after a bounded delay."""

    def __init__(self, code: str, retry_after: float):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class ModelAdmissionBusy(AdmissionDeferred):
    pass


class ModelAdmissionMemoryPressure(AdmissionDeferred):
    pass


class ModelAdmissionUncertain(AdmissionDeferred):
    pass


class ModelAdmissionBackendStatusUnavailable(AdmissionDeferred):
    pass


class ModelAdmissionStateUnavailable(AdmissionDeferred):
    pass


_ADMISSION_ERRORS = {
    (429, "admission_busy"): (ModelAdmissionBusy, 2.0),
    (503, "admission_memory_pressure"): (ModelAdmissionMemoryPressure, 30.0),
    (503, "admission_uncertain"): (ModelAdmissionUncertain, 30.0),
    (503, "admission_backend_status_unavailable"):
        (ModelAdmissionBackendStatusUnavailable, 30.0),
    (503, "admission_state_unavailable"):
        (ModelAdmissionStateUnavailable, 30.0),
}


def deferred_from_http_error(error: urllib.error.HTTPError) -> AdmissionDeferred | None:
    """Return a trusted gateway rejection without exposing its response body."""
    try:
        with error:
            raw = error.read(4097)
    except Exception:
        return None
    if len(raw) > 4096:
        return None
    try:
        body = json.loads(raw)
        detail = body.get("error") if isinstance(body, dict) else None
        code = detail.get("code") if isinstance(detail, dict) else None
    except (UnicodeDecodeError, ValueError, TypeError):
        return None
    if not isinstance(code, str):
        return None
    classified = _ADMISSION_ERRORS.get((error.code, code))
    if classified is None:
        return None
    exception_type, retry_after = classified
    return exception_type(code, retry_after)
