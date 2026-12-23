"""Async Canvas LMS REST API client.

* Reuses a single ``aiohttp.ClientSession``.
* Handles timeouts / connection errors and 5xx with exponential backoff.
* Raises :class:`CanvasAuthError` on 401.
* Backs off on 429 (and Canvas' ``403 Rate Limit Exceeded``) honouring ``Retry-After``.
* Never sends the token to a host other than ``base_url`` (pagination links
  and redirects are checked).
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from typing import Any
from urllib.parse import urlparse

import aiohttp

log = logging.getLogger(__name__)

COURSE_CACHE_TTL_SECONDS = 3600
MAX_BACKOFF_SECONDS = 60.0


class CanvasError(Exception):
    """Base class for Canvas client errors."""


class CanvasAuthError(CanvasError):
    """Token is invalid, expired or lacks permission (HTTP 401)."""


class CanvasAPIError(CanvasError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"Canvas API error {status}: {message}")
        self.status = status


class CanvasClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 4,
        user_agent: str = "CMU-Mango-Discord-Bot/1.0",
    ) -> None:
        if not token:
            raise ValueError("Canvas token must not be empty")
        self.base_url = base_url.rstrip("/")
        self._host = urlparse(self.base_url).netloc
        self._token = token
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._max_retries = max_retries
        self._user_agent = user_agent
        self._session: aiohttp.ClientSession | None = None
        self._course_names: dict[int, str] = {}
        self._course_names_fetched_at = 0.0

    def __repr__(self) -> str:  # never expose the token
        return f"CanvasClient(base_url={self.base_url!r})"

    # ------------------------------------------------------------------ session
    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=self._timeout,
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Accept": "application/json",
                    "User-Agent": self._user_agent,
                },
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def __aenter__(self) -> "CanvasClient":
        await self._get_session()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # ------------------------------------------------------------------ helpers
    def _build_url(self, path_or_url: str) -> str:
        if path_or_url.startswith(("http://", "https://")):
            if urlparse(path_or_url).netloc != self._host:
                raise CanvasError("Refusing to send Canvas token to a foreign host")
            return path_or_url
        return f"{self.base_url}/{path_or_url.lstrip('/')}"

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(2 ** attempt, MAX_BACKOFF_SECONDS) + random.uniform(0, 1)

    @classmethod
    def _retry_after(cls, header: str | None, attempt: int) -> float:
        if header:
            try:
                return min(max(float(header), 1.0), MAX_BACKOFF_SECONDS)
            except ValueError:
                pass
        return cls._backoff(attempt)

    @staticmethod
    def _decode_json(text: str) -> Any:
        if text.startswith("while(1);"):
            text = text[len("while(1);"):]
        return json.loads(text) if text.strip() else None

    async def _request_json(
        self, path_or_url: str, params: dict[str, Any] | None = None
    ) -> tuple[Any, str | None]:
        """GET a JSON resource. Returns ``(data, next_page_url)``."""
        url = self._build_url(path_or_url)
        session = await self._get_session()
        attempt = 0
        while True:
            attempt += 1
            try:
                async with session.get(url, params=params, allow_redirects=False) as resp:
                    status = resp.status
                    if status == 401:
                        raise CanvasAuthError(
                            "401 Unauthorized - CANVAS_TOKEN is invalid/expired or wrong CANVAS_BASE_URL"
                        )
                    text = await resp.text()

                    rate_limited = status == 429 or (
                        status == 403 and "rate limit" in text.lower()
                    )
                    if rate_limited or status >= 500:
                        if attempt > self._max_retries:
                            raise CanvasAPIError(status, "retries exhausted")
                        delay = (
                            self._retry_after(resp.headers.get("Retry-After"), attempt)
                            if rate_limited
                            else self._backoff(attempt)
                        )
                        log.warning(
                            "Canvas %s on %s (attempt %d/%d), retrying in %.1fs",
                            status, resp.url.path, attempt, self._max_retries, delay,
                        )
                        await asyncio.sleep(delay)
                        continue

                    if 300 <= status < 400:
                        raise CanvasAPIError(
                            status,
                            f"unexpected redirect to {resp.headers.get('Location')!r}; "
                            "check CANVAS_BASE_URL",
                        )
                    if status >= 400:
                        raise CanvasAPIError(status, text[:200])

                    remaining = resp.headers.get("X-Rate-Limit-Remaining")
                    if remaining is not None:
                        log.debug("Canvas rate-limit remaining: %s", remaining)

                    next_link = resp.links.get("next")
                    next_url = str(next_link["url"]) if next_link else None
                    try:
                        data = self._decode_json(text)
                    except json.JSONDecodeError as exc:
                        raise CanvasAPIError(status, "invalid JSON response") from exc
                    return data, next_url
            except (asyncio.TimeoutError, aiohttp.ClientConnectionError, aiohttp.ClientPayloadError) as exc:
                if attempt > self._max_retries:
                    raise CanvasError(f"Network error talking to Canvas: {exc!r}") from exc
                delay = self._backoff(attempt)
                log.warning(
                    "Canvas network error (%s), attempt %d/%d, retrying in %.1fs",
                    type(exc).__name__, attempt, self._max_retries, delay,
                )
                await asyncio.sleep(delay)

    async def _get_paginated(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        max_pages: int = 5,
    ) -> list[Any]:
        results: list[Any] = []
        url: str | None = path
        pages = 0
        while url and pages < max_pages:
            data, next_url = await self._request_json(url, params if pages == 0 else None)
            pages += 1
            if not isinstance(data, list):
                raise CanvasAPIError(200, f"expected a JSON list from {path}")
            results.extend(data)
            url = next_url
        return results

    # ------------------------------------------------------------------ endpoints
    async def get_profile(self) -> dict[str, Any]:
        data, _ = await self._request_json("/api/v1/users/self/profile")
        return data or {}

    async def get_activity_stream(self, *, per_page: int = 50) -> list[dict[str, Any]]:
        return await self._get_paginated(
            "/api/v1/users/activity_stream",
            {"only_active_courses": "true", "per_page": str(per_page)},
            max_pages=1,
        )

    async def get_todo(self) -> list[dict[str, Any]]:
        return await self._get_paginated(
            "/api/v1/users/self/todo", {"per_page": "100"}, max_pages=3
        )

    async def get_course_names(self, *, force: bool = False) -> dict[int, str]:
        """Return ``{course_id: name}`` for active courses (cached for 1 hour)."""
        fresh = time.monotonic() - self._course_names_fetched_at < COURSE_CACHE_TTL_SECONDS
        if self._course_names and fresh and not force:
            return self._course_names
        courses = await self._get_paginated(
            "/api/v1/courses",
            {"enrollment_state": "active", "per_page": "100"},
            max_pages=5,
        )
        names: dict[int, str] = {}
        for course in courses:
            cid = course.get("id")
            name = course.get("name") or course.get("course_code")
            if cid is not None and name:
                names[int(cid)] = str(name)
        self._course_names = names
        self._course_names_fetched_at = time.monotonic()
        return names

