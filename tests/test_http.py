import pytest
import requests

from data_collectors.http import HttpClient, HttpError


class Resp:
    def __init__(self, status=200, text="ok", payload=None):
        self.status_code, self.text, self._payload = status, text, payload

    def json(self):
        return self._payload


class FakeSession:
    """Plays back scripted outcomes: a Resp to return, or an exception to raise."""
    def __init__(self, *outcomes):
        self.outcomes, self.calls, self.headers = list(outcomes), [], {}

    def request(self, method, url, timeout=None, **kwargs):
        self.calls.append((method, url, timeout, kwargs))
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def client(*outcomes, **kw):
    sleeps = []
    session = FakeSession(*outcomes)
    return HttpClient(session=session, sleep=sleeps.append, **kw), session, sleeps


def test_success_sends_a_timeout():
    c, session, _ = client(Resp(text="hello"), timeout=7)
    assert c.get_text("http://x") == "hello"
    assert session.calls[0][2] == 7


def test_retries_server_errors_then_succeeds_with_doubling_backoff():
    c, session, sleeps = client(Resp(503), Resp(502), Resp(text="fine"), backoff=1.0, delay=0)
    assert c.get_text("http://x") == "fine"
    assert len(session.calls) == 3
    assert sleeps == [1.0, 2.0]


def test_retries_connection_errors_and_gives_up_after_the_limit():
    c, session, _ = client(requests.ConnectionError("boom"), retries=2, delay=0)
    with pytest.raises(HttpError, match="ConnectionError"):
        c.get_text("http://x")
    assert len(session.calls) == 3          # first try + 2 retries


def test_client_errors_are_not_retried():
    c, session, sleeps = client(Resp(404), delay=0)
    with pytest.raises(HttpError, match="404"):
        c.get_text("http://x")
    assert len(session.calls) == 1 and sleeps == []


def test_delay_applies_between_requests_but_not_before_the_first():
    c, _, sleeps = client(Resp(), delay=0.5)
    c.get_text("http://x")
    assert sleeps == []
    c.get_text("http://x")
    assert sleeps == [0.5]


def test_post_json_sends_payload_and_returns_json():
    c, session, _ = client(Resp(payload={"a": 1}))
    assert c.post_json("http://x", {"q": 1}) == {"a": 1}
    assert session.calls[0][0] == "POST" and session.calls[0][3]["json"] == {"q": 1}
