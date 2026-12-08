"""Minimal AESO public API client (pool price, internal load, current generation mix).

Adapted from the extractor in alberta-energy-lakehouse (same author, MIT).
The API key travels only in the ``API-KEY`` header and is never logged.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://apimgw.aeso.ca/public"
POOL_PRICE_PATH = "poolprice-api/v1.1/price/poolPrice"
INTERNAL_LOAD_PATH = "actualforecast-api/v1/load/albertaInternalLoad"
CURRENT_SUPPLY_DEMAND_PATH = "currentsupplydemand-api/v2/csd/summary/current"
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_DAYS_PER_REQUEST = 31


class AesoApiError(RuntimeError):
    """Non-retryable API error, or retries ran out."""


class AesoClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        session: requests.Session | None = None,
        timeout: float = 60.0,
        max_retries: int = 4,
        backoff_seconds: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        api_key = (api_key or "").strip()
        if not api_key:
            raise ValueError("An AESO API key is required (set AESO_API_KEY).")
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self.session.headers.update({"API-KEY": api_key, "Accept": "application/json"})
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep

    def get_json(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == self.max_retries:
                    raise AesoApiError(f"GET {path} failed after retries: {exc}") from exc
                self._wait(attempt, None)
                continue
            if resp.status_code in RETRY_STATUS and attempt < self.max_retries:
                self._wait(attempt, resp.headers.get("Retry-After"))
                continue
            if resp.status_code != 200:
                raise AesoApiError(f"GET {path} returned HTTP {resp.status_code}")
            return resp.json()
        raise AesoApiError(f"GET {path} failed after retries")  # pragma: no cover

    def _wait(self, attempt: int, retry_after: str | None) -> None:
        delay = self.backoff_seconds * (2**attempt)
        if retry_after and retry_after.isdigit():
            delay = max(delay, float(retry_after))
        log.warning("Retrying in %.0fs", delay)
        self._sleep(delay)

    def _windowed(self, path: str, key: str, start: date, end: date) -> list[dict[str, Any]]:
        """Fetch a windowed endpoint in chunks of at most 31 Mountain-time days."""
        if end < start:
            raise ValueError(f"end ({end}) is before start ({start})")
        records: list[dict[str, Any]] = []
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(chunk_start + timedelta(days=MAX_DAYS_PER_REQUEST - 1), end)
            payload = self.get_json(path, {"startDate": chunk_start.isoformat(),
                                           "endDate": chunk_end.isoformat()})
            records.extend(_dig(payload, ("return", key)))
            chunk_start = chunk_end + timedelta(days=1)
        return records

    def pool_price(self, start: date, end: date) -> list[dict[str, Any]]:
        return self._windowed(POOL_PRICE_PATH, "Pool Price Report", start, end)

    def internal_load(self, start: date, end: date) -> list[dict[str, Any]]:
        return self._windowed(INTERNAL_LOAD_PATH, "Actual Forecast Report", start, end)

    def current_supply_demand(self) -> dict[str, Any]:
        return _dig(self.get_json(CURRENT_SUPPLY_DEMAND_PATH), ("return",))


def _dig(payload: Any, keys: tuple[str, ...]) -> Any:
    node = payload
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            raise AesoApiError(f"Response is missing '{key}' (expected {' > '.join(keys)})")
        node = node[key]
    return node
