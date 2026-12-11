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
