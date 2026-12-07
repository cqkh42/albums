"""Stand-ins for the network and the clock, so the fetch scripts can be tested offline and instantly."""

from __future__ import annotations

import email.message
import io
import json
import urllib.error
import urllib.request
from collections.abc import Iterable
from typing import Any


class Response:
    """Enough of http.client.HTTPResponse for urlopen's callers."""

    def __init__(self, body: bytes, status: int = 200) -> None:
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def ok(body: str | bytes | dict | list) -> Response:
    if isinstance(body, (dict, list)):
        body = json.dumps(body)
    return Response(body.encode() if isinstance(body, str) else body)


def http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://example.test", code, f"HTTP {code}", headers, io.BytesIO(b""))


class Opener:
    """A urlopen that plays back a script of responses and exceptions, recording each request."""

    def __init__(self, script: Iterable[Response | BaseException]) -> None:
        self.script = list(script)
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request, timeout: float | None = None) -> Response:
        self.requests.append(request)
        if not self.script:
            raise AssertionError(f"unexpected request: {request.full_url}")
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


class Clock:
    """A monotonic clock that only moves when the code under test sleeps."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def options(self) -> dict[str, Any]:
        return {"sleep": self.sleep, "clock": self}
