"""Reads out of the hosted database stay small: the email check's index and the daily egress watch (Dec 2026 incident:
one query sent ~2 GB a day and the hosting plan restricted the whole project)."""
import json
from datetime import date

import pytest

from app.models import ActivityLog
from app.services import egress_watch_service, email_matcher, email_sync_service
from conftest import make_application, make_company, make_posting
from test_email_inbox import FakeIMAP, imap_env  # noqa: F401  (fixture)


def _app(db, name="Rideco", status="Applied"):
    company = make_company(db, name)
    return make_application(db, make_posting(db, company, job_title="Data Engineer", job_description="x" * 5000),
                            status=status)


def test_index_never_loads_job_descriptions(db):
    app = _app(db)
    db.expunge_all()  # the objects made above already hold every column
    index = email_matcher.CompanyIndex(db)
    posting = index.app_by_id[app.id].posting
    assert "job_description" not in posting.__dict__
    assert posting.job_title == "Data Engineer" and index.lookup("Rideco")[0]


def test_idle_email_check_builds_no_index(db, imap_env, monkeypatch):  # noqa: F811
    _app(db)
    email_sync_service.run_sync(db, connect=lambda: FakeIMAP({}), force=True)  # first run: matches everything once
    builds = []
    real = email_matcher.CompanyIndex
    monkeypatch.setattr(email_matcher, "CompanyIndex", lambda session: builds.append(1) or real(session))
    counts = email_sync_service.run_sync(db, connect=lambda: FakeIMAP({}), force=True)
    assert counts["read"] == 0 and builds == []
    _app(db, "Streamco", "Approved")  # a new application can settle a waiting email: match again, once
    email_sync_service.run_sync(db, connect=lambda: FakeIMAP({}), force=True)
    assert builds == [1]


def test_egress_watch_warns_when_a_day_runs_over_budget(db, tmp_path, monkeypatch):
    monkeypatch.setattr(egress_watch_service, "DATABASE_URL", "postgresql://example")
    state = tmp_path / "egress.json"
    totals = iter([10**9, 10**9 + 50 * 1024**2, 10**9 + 50 * 1024**2 + 2 * 1024**3])

    monkeypatch.setattr(egress_watch_service, "_read_statements", lambda: [(next(totals), "SELECT big FROM t")])
    assert egress_watch_service.check(db, date(2026, 12, 1), state)["daily"] is None
    assert egress_watch_service.check(db, date(2026, 12, 2), state)["daily"] == pytest.approx(50 * 1024**2)
    assert not db.query(ActivityLog).filter(ActivityLog.level == "WARNING").count()
    egress_watch_service.check(db, date(2026, 12, 3), state)
    warning = db.query(ActivityLog).filter(ActivityLog.level == "WARNING").one()
    assert "MB a day" in warning.message and "SELECT big" in warning.message
    assert json.loads(state.read_text())["date"] == "2026-12-03"


def test_egress_watch_is_quiet_on_sqlite(db, tmp_path):
    assert egress_watch_service.check(db, date(2026, 12, 1), tmp_path / "e.json") is None
