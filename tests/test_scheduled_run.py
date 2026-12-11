"""scheduled_run orchestration: steps run in order, a failing step does not stop the next, exit code reflects it."""
from datetime import date

import scheduled_run as sr


class FakeConn:
    def __init__(self, calls):
        self.calls = calls

    def commit(self):
        pass

    def rollback(self):
        self.calls.append(("rollback",))


def patch_steps(monkeypatch, calls, pipeline_result=0, snapshot_error=None):
    monkeypatch.setattr(sr.pipeline, "setup_logging", lambda: None)
    monkeypatch.setattr(sr.pipeline, "main", lambda argv: calls.append(("pipeline", argv)) or pipeline_result)
    monkeypatch.setattr(sr, "get_connection", lambda: FakeConn(calls))
    monkeypatch.setattr(sr, "apply_views", lambda conn: calls.append(("views",)))

    def snapshot(conn, month):
        calls.append(("snapshot", month))
        if snapshot_error:
            raise snapshot_error
        return {"q": 1}
    monkeypatch.setattr(sr, "take_snapshot", snapshot)


def test_steps_run_in_order_and_pass_the_cap(monkeypatch):
    calls = []
    patch_steps(monkeypatch, calls)
    assert sr.main(["--max-spend", "0.10"]) == 0
    assert calls == [("pipeline", ["all", "--max-spend", "0.1"]), ("rollback",), ("views",),
                     ("snapshot", date.today().strftime("%Y-%m"))]


def test_default_cap(monkeypatch):
    calls = []
    patch_steps(monkeypatch, calls)
    sr.main([])
    assert calls[0][1] == ["all", "--max-spend", str(sr.DEFAULT_MAX_SPEND)]


def test_pipeline_failure_still_snapshots_but_exits_nonzero(monkeypatch):
    calls = []
    patch_steps(monkeypatch, calls, pipeline_result=1)
    assert sr.main([]) == 1
    assert [c[0] for c in calls] == ["pipeline", "rollback", "views", "snapshot"]


def test_pipeline_crash_still_snapshots(monkeypatch):
    calls = []
    patch_steps(monkeypatch, calls)
    monkeypatch.setattr(sr.pipeline, "main", lambda argv: (_ for _ in ()).throw(RuntimeError("boom")))
    assert sr.main([]) == 1
    assert [c[0] for c in calls] == ["rollback", "views", "snapshot"]


def test_snapshot_failure_exits_nonzero(monkeypatch):
    calls = []
    patch_steps(monkeypatch, calls, snapshot_error=RuntimeError("db down"))
    assert sr.main([]) == 1
