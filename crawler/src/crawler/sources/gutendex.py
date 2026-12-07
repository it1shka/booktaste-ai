"""Minimal Gutendex (Project Gutenberg) HTTP client.

Public API, no key: https://gutendex.com/
"""

from __future__ import annotations

import time
from typing import Any, Self

import httpx

BASE_URL = "https://gutendex.com"
USER_AGENT = "BooktasteCrawler/0.1 (+research; gutenberg via gutendex)"
DEFAULT_TIMEOUT_S = 60.0
DEFAULT_REQUEST_DELAY_S = 0.5
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BACKOFF_S = 1.5

# Prefer UTF-8 plain text; avoid .zip payloads.
_PREFERRED_PLAIN_MIME = (
    "text/plain; charset=utf-8",
    "text/plain; charset=us-ascii",
    "text/plain",
)


def resolve_plain_text_url(formats: dict[str, str] | None) -> str | None:
    """Pick a non-zip plain-text download URL from a Gutendex ``formats`` map."""
    if not formats:
        return None

    for mime in _PREFERRED_PLAIN_MIME:
        url = formats.get(mime)
        if url and not url.lower().endswith(".zip"):
            return url

    for mime, url in formats.items():
        if (
            mime.startswith("text/plain")
            and url
            and not url.lower().endswith(".zip")
        ):
            return url
    return None


class GutendexClient:
    """Thin wrapper around Gutendex search + plain-text download."""

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        request_delay_s: float = DEFAULT_REQUEST_DELAY_S,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_backoff_s: float = DEFAULT_RETRY_BACKOFF_S,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._request_delay_s = request_delay_s
        self._max_retries = max_retries
        self._retry_backoff_s = retry_backoff_s
        self._last_request_at = 0.0
        self._owns_client = client is None
        self._client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=timeout_s,
            follow_redirects=True,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _throttle(self) -> None:
        if self._request_delay_s <= 0:
            return
        elapsed = time.monotonic() - self._last_request_at
        remaining = self._request_delay_s - elapsed
        if remaining > 0:
            time.sleep(remaining)

    def _get(self, url: str, *, params: dict[str, Any] | None = None) -> httpx.Response:
        last_error: Exception | None = None
        attempts = max(1, self._max_retries)
        for attempt in range(attempts):
            self._throttle()
            try:
                response = self._client.get(url, params=params)
                self._last_request_at = time.monotonic()
                # Transient upstream overload (common on the public Gutendex host).
                if response.status_code in {429, 502, 503, 504} and attempt + 1 < attempts:
                    time.sleep(self._retry_backoff_s * (attempt + 1))
                    continue
                response.raise_for_status()
                return response
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                self._last_request_at = time.monotonic()
                if attempt + 1 >= attempts:
                    break
                time.sleep(self._retry_backoff_s * (attempt + 1))
        assert last_error is not None
        raise last_error

    def search(
        self,
        query: str,
        *,
        mime_type: str = "text/plain",
    ) -> list[dict[str, Any]]:
        """Search titles/authors; returns Gutendex ``results`` (popularity order)."""
        query = query.strip()
        if not query:
            return []
        response = self._get(
            f"{self._base_url}/books",
            params={"search": query, "mime_type": mime_type},
        )
        payload = response.json()
        results = payload.get("results") or []
        return list(results)

    def download_text(self, url: str) -> str:
        """Download a plain-text file and decode as UTF-8 (fallback latin-1)."""
        response = self._get(url)
        try:
            return response.content.decode("utf-8")
        except UnicodeDecodeError:
            return response.content.decode("latin-1")
