"""One HTTP session for every source: timeouts, retries with backoff, a clear user agent."""

from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "b3-stock-screener/0.1 (+https://github.com/LuizAkutsu/b3-stock-screener)"
DEFAULT_TIMEOUT = (15, 90)  # connect, read


class SourceUnavailable(RuntimeError):
    """The source answered, but there is nothing to load (e.g. a non-trading day)."""


def session() -> requests.Session:
    s = requests.Session()
    retry = Retry(
        total=4,
        connect=4,
        read=2,
        backoff_factor=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET", "HEAD"),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers["User-Agent"] = USER_AGENT
    return s


def get_bytes(url: str, *, params: dict | None = None, timeout: int | tuple = DEFAULT_TIMEOUT) -> bytes:
    with session() as s:
        resp = s.get(url, params=params, timeout=timeout)
        if resp.status_code == 404:
            raise SourceUnavailable(f"404 for {resp.url}")
        resp.raise_for_status()
        return resp.content
