"""Small requests wrapper: timeout on every call, retry with backoff, and a polite delay between calls."""
import logging
import time

import requests

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpError(Exception):
    """The request still failed after all retries (or got a non-retryable error status)."""


class HttpClient:
    def __init__(self, headers=None, delay=0.3, retries=3, backoff=1.0, timeout=30,
                 session=None, sleep=time.sleep):
        self.session = session or requests.Session()
        if headers:
            self.session.headers.update(headers)
        self.delay = delay            # pause before every request except the first
        self.retries = retries        # extra attempts after the first
        self.backoff = backoff        # seconds; doubles after each failed attempt
        self.timeout = timeout
        self._sleep = sleep
        self._first = True

    def request(self, method, url, **kwargs):
        if not self._first and self.delay:
            self._sleep(self.delay)
        self._first = False

        wait = self.backoff
        last = None
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.request(method, url, timeout=self.timeout, **kwargs)
            except requests.RequestException as e:
                last = f"{type(e).__name__}: {e}"
            else:
                if resp.status_code < 400:
                    return resp
                last = f"HTTP {resp.status_code}"
                if resp.status_code not in RETRY_STATUS:
                    break                 # 404 and friends will not get better by retrying
            if attempt < self.retries:
                log.warning("%s %s failed (%s), retrying in %.1fs", method, url, last, wait)
                self._sleep(wait)
                wait *= 2
        raise HttpError(f"{method} {url} failed: {last}")

    def get_text(self, url, **kwargs):
        return self.request("GET", url, **kwargs).text

    def post_json(self, url, payload, **kwargs):
        return self.request("POST", url, json=payload, **kwargs).json()
