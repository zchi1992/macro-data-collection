from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from contextvars import ContextVar

import httpx
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential_jitter

from asset_data.providers.base import AdapterError, AuthenticationError, RateLimitError

_provider_request = ContextVar("provider_request", default=False)


def _safe_http_log(record: logging.LogRecord) -> bool:
    # HTTPX logs complete URLs before hooks run, including signed redirects.
    # Leave unrelated callers' logging alone.
    return not _provider_request.get()


logging.getLogger("httpx").addFilter(_safe_http_log)


class VintageUnavailable(AdapterError):
    """FRED distributes this series without ALFRED vintages."""


class ResilientHttpClient:
    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        attempts: int = 4,
        transport: httpx.BaseTransport | None = None,
        on_response: Callable[[httpx.Response], None] | None = None,
    ) -> None:
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
            event_hooks={"response": [on_response]} if on_response else None,
            follow_redirects=True,
            headers={"User-Agent": "cross-asset-data/0.1 (+data-research)"},
        )
        self._attempts = attempts

    def close(self) -> None:
        self._client.close()

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, str | int | float | bool | None] | None = None,
    ) -> httpx.Response:
        retrying = Retrying(
            stop=stop_after_attempt(self._attempts),
            wait=wait_exponential_jitter(initial=0.5, max=8),
            retry=retry_if_exception(_is_retryable),
            reraise=True,
        )
        return retrying(self._get_once, url, params)

    def _get_once(
        self,
        url: str,
        params: Mapping[str, str | int | float | bool | None] | None,
    ) -> httpx.Response:
        token = _provider_request.set(True)
        try:
            # HTTPX carries extensions across redirects. Retain the original feed
            # parameters for replay without storing the redirected signed URL.
            public = {k: v for k, v in (params or {}).items() if k != "api_key"}
            response = self._client.get(
                url, params=params, extensions={"source_url": httpx.URL(url, params=public)}
            )
        except httpx.HTTPError as error:
            # HTTP exception strings may contain API keys in request URLs.
            raise AdapterError(f"Provider request failed ({type(error).__name__})") from None
        finally:
            _provider_request.reset(token)
        if response.status_code in (401, 403):
            raise AuthenticationError(f"Authentication failed with HTTP {response.status_code}")
        if response.status_code == 429:
            raise RateLimitError("Provider rate limit exceeded")
        if response.status_code >= 500:
            raise AdapterError(f"Provider returned HTTP {response.status_code}")
        if response.status_code == 400 and b"does not exist in alfred" in response.content.lower():
            raise VintageUnavailable("Series does not exist in ALFRED")
        if response.is_error:
            # Error bodies can echo the entire URL, including authentication parameters.
            raise AdapterError(f"Provider returned HTTP {response.status_code}")
        return response


def _is_retryable(error: BaseException) -> bool:
    return isinstance(error, AdapterError) and not isinstance(
        error, (AuthenticationError, VintageUnavailable)
    )
