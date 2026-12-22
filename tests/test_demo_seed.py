import json

import pytest

from app import models
from app.routers import auth as auth_router
from app.services import demo_seed_service
from app.services.demo_seed_service import DemoSeedRefused, reset_demo_data, seed_demo_data


class TestGuards:
    def test_refuses_outside_showcase_mode(self, db, monkeypatch):
        monkeypatch.setenv("APP_MODE", "personal")
        with pytest.raises(DemoSeedRefused):
            seed_demo_data(db)
        with pytest.raises(DemoSeedRefused):
            reset_demo_data(db)
        assert db.query(models.JobApplication).count() == 0

    def test_reset_refuses_a_non_sqlite_database(self, db, monkeypatch):
        monkeypatch.setenv("APP_MODE", "showcase")
        monkeypatch.setattr(db.get_bind().dialect, "name", "postgresql")
        with pytest.raises(DemoSeedRefused):
            reset_demo_data(db)


class TestSeed:
    def test_fills_every_pipeline_stage(self, db, monkeypatch):
        monkeypatch.setenv("APP_MODE", "showcase")
        assert seed_demo_data(db) is True
        statuses = {a.status for a in db.query(models.JobApplication)}
        assert {"Ingested", "Needs Review", "Pending Confirmation", "Approved", "Applied",
                "Interviewing", "Offer", "Not Selected", "Rejected"} <= statuses
        assert db.query(models.InterviewPrep).count() == 2
        assert db.query(models.MockInterviewSession).filter_by(status="completed").count() == 1
        assert db.query(models.Company).filter_by(is_cap_exempt=True).count() == 1
        prep = db.query(models.ProfileInterviewPrep).one()
        version = db.query(models.ProfileVersion).filter_by(is_active=True).one()
        assert prep.profile_version_id == version.id  # counts as current, so nothing tries to regenerate it

    def test_every_score_is_computed_not_invented(self, db, monkeypatch):
        """Each seeded score must equal what the rules give for that posting, and each resume is the
        profile reordered (same bullets), scored by its keyword match. Cover letters are sample AI output
        and carry no score."""
        from app.services import fit_service
        monkeypatch.setenv("APP_MODE", "showcase")
        seed_demo_data(db)
        profile = json.loads(db.query(models.ProfileVersion).filter_by(is_active=True).one().content_json)
        own_bullets = sorted(b for e in profile["experience"] for b in e["bullets"])
        for app in db.query(models.JobApplication).filter(models.JobApplication.match_analysis_json.isnot(None)):
            rules = fit_service.rules_fit(profile, app.posting.job_title, app.posting.job_description)
            assert app.match_score == rules["score"]
            assert app.score_breakdown["fit"]["score"] == rules["score"]
            assert app.score_breakdown["opportunity"]["score"] is not None
        for doc in db.query(models.TailoredDocument):
            if doc.document_type == "resume":
                resume = json.loads(doc.content)
                assert sorted(b for e in resume["experience"] for b in e["bullets"]) == own_bullets
                assert doc.ats_score is not None
            else:
                assert doc.ats_score is None

    def test_includes_a_capped_role_mismatch(self, db, monkeypatch):
        monkeypatch.setenv("APP_MODE", "showcase")
        seed_demo_data(db)
        capped = [a for a in db.query(models.JobApplication) if (a.score_breakdown or {}).get("fit", {}).get("cap_reason")]
        assert any("Frontend" in a.posting.job_title for a in capped)
        assert all(a.match_score <= 40 for a in capped)

    def test_only_fictional_contact_details(self, db, monkeypatch):
        monkeypatch.setenv("APP_MODE", "showcase")
        seed_demo_data(db)
        for msg in db.query(models.OutreachMessage):
            assert "example" in (msg.recipient_address or "")
        for app in db.query(models.JobApplication).filter(models.JobApplication.recruiter_email.isnot(None)):
            assert app.recruiter_email.endswith("@example.com")

    def test_second_seed_is_a_no_op(self, db, monkeypatch):
        monkeypatch.setenv("APP_MODE", "showcase")
        seed_demo_data(db)
        count = db.query(models.JobApplication).count()
        assert seed_demo_data(db) is False
        assert db.query(models.JobApplication).count() == count

    def test_reset_undoes_visitor_changes(self, db, monkeypatch):
        monkeypatch.setenv("APP_MODE", "showcase")
        seed_demo_data(db)
        db.query(models.JobApplication).update({models.JobApplication.status: "Applied"})
        db.add(models.AdminAccount(username="visitor", password_hash="x"))
        db.commit()
        reset_demo_data(db)
        assert db.query(models.AdminAccount).count() == 0
        assert db.query(models.JobApplication).filter_by(status="Interviewing").count() == 2
        assert db.query(models.ProfileVariant).count() == 1


def test_signup_is_closed_in_showcase_mode(db, monkeypatch):
    monkeypatch.setenv("APP_MODE", "showcase")
    response = auth_router.signup_submit(request=None, username="visitor", password="longenough1",
                                         confirm_password="longenough1", recovery_email="", db=db)
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert db.query(models.AdminAccount).count() == 0


def test_daily_reset_is_scheduled_only_in_showcase_mode():
    # The reset job itself is guarded too; this keeps the scheduler from even registering it elsewhere.
    import inspect
    from app.services import scheduler
    assert "is_showcase_mode()" in inspect.getsource(scheduler.start_scheduler)
    assert demo_seed_service.reset_demo_data.__name__ in inspect.getsource(scheduler._demo_reset_tick)


def test_demo_seeds_finished_prep_examples_with_only_the_fixtures_numbers(db, monkeypatch):
    from app.services import prep_content, profile_prep_service, tailoring_service

    monkeypatch.setenv("APP_MODE", "showcase")
    seed_demo_data(db)
    profile, variant = profile_prep_service.load_profile(db)
    _, drafted = profile_prep_service.get_active_prep(db, variant.id)
    cards = prep_content.build_cards(profile, drafted.get("deep_dives"))
    written = [c for c in cards if not c["outline"]]
    assert len(written) == len(cards) and {c["kind"] for c in written} == {"experience", "project", "certification"}
    assert not any(c["changed_since"] for c in written)
    facts = json.dumps(profile)
    for c in written:
        assert tailoring_service.unsupported_numbers(prep_content.card_text(c), facts) == []
    ids = {q["id"] for q in prep_content.all_questions()}
    assert drafted["question_examples"] and set(drafted["question_examples"]) <= ids
    assert tailoring_service.unsupported_numbers(json.dumps([drafted["question_examples"], drafted["story_bank"]]), facts) == []
    assert all(len(s["follow_ups"]) == 3 for s in drafted["story_bank"])
    assert len(drafted["question_log"]) == 3 and all(prep_content.closest_questions(e["q"]) for e in drafted["question_log"])
