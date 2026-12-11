import pytest

import database.connection as connection


def test_connection_reads_env(monkeypatch):
    seen = {}
    fake = type("FakeConn", (), {"closed": False})()
    monkeypatch.setattr(connection.psycopg2, "connect", lambda **kw: seen.update(kw) or fake)
    monkeypatch.setattr(connection, "_connection", None)  # monkeypatch restores the real one after
    for name, value in dict(PGHOST="db", PGPORT="5433", PGDATABASE="x", PGUSER="u", PGPASSWORD="p").items():
        monkeypatch.setenv(name, value)
    connection.get_connection()
    assert seen == dict(host="db", port="5433", database="x", user="u", password="p")


def test_missing_password_raises_a_clear_error(monkeypatch):
    # load_dotenv() only runs at import, so removing the variable now really leaves it unset
    monkeypatch.delenv("PGPASSWORD", raising=False)
    monkeypatch.setattr(connection, "_connection", None)
    with pytest.raises(RuntimeError, match="PGPASSWORD is not set"):
        connection.get_connection()


def test_make_llm_needs_an_api_key(monkeypatch):
    from transformers import extractor
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY is not set"):
        extractor.make_llm()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    assert callable(extractor.make_llm())     # building the client makes no network call
