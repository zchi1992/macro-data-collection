from __future__ import annotations

from collections.abc import Callable, Mapping

import httpx
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential_jitter

from asset_data.adapters.base import AdapterError, AuthenticationError, RateLimitError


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
        try:
            response = self._client.get(url, params=params)
        except httpx.HTTPError as error:
            # HTTP exception strings may contain API keys in request URLs.
            raise AdapterError(f"Provider request failed ({type(error).__name__})") from error
        if response.status_code in (401, 403):
            raise AuthenticationError(f"Authentication failed with HTTP {response.status_code}")
        if response.status_code == 429:
            raise RateLimitError("Provider rate limit exceeded")
        if response.status_code >= 500:
            raise AdapterError(f"Provider returned HTTP {response.status_code}")
        if response.is_error:
            raise AdapterError(
                f"Provider returned HTTP {response.status_code}: {response.text[:200]}"
            )
        return response


def _is_retryable(error: BaseException) -> bool:
    return isinstance(error, (AdapterError, RateLimitError)) and not isinstance(
        error, AuthenticationError
    )
