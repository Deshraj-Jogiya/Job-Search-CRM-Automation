"""Sample job-search data for the public showcase instance.

The demo runs the same code as a personal instance; only the data differs.
A demo that holds nothing but a profile shows empty pages and teaches a
visitor nothing, and with no API keys a visitor cannot generate anything
either. This module fills the demo database with a fictional but realistic
search: companies, postings from the real source types, applications at
every pipeline stage with real-shaped score breakdowns, tailored resumes
and cover letters, interview prep, a finished mock interview, outreach
drafts and usage history. Every company, person and address in it is
made up (example.com addresses only).

Visitors share one database (the demo has no login wall), so
reset_demo_data() puts everything back to this starting point once a day.
Both entry points refuse to run outside showcase mode, and the reset also
refuses any database that is not SQLite, so it can never touch a personal
instance's data.
"""

import json
import os
from datetime import timedelta

from sqlalchemy.orm import Session

from ..app_mode import is_showcase_mode
from ..models import (
    ActivityLog,
    AdminAccount,
    AdaptationLog,
    AdaptiveParameterValue,
    BehavioralStory,
    Company,
    EmailMessage,
    InterviewPrep,
    JobApplication,
    JobPosting,
    LlmUsageLog,
    MockInterviewSession,
    MockInterviewTurn,
    OutreachMessage,
    PrepPractice,
    ProfileInterviewPrep,
    ProfileVariant,
    ProfileVersion,
    ResearchAgentQuery,
    SavedAnswer,
    TailoredDocument,
    get_or_create_settings,
    utcnow,
)
from . import fit_service, profile_service
from .scoring_service import recompute_score_breakdown
from .company_utils import normalize_company_name

_FIXTURE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "fixtures", "demo_profile.json")


class DemoSeedRefused(RuntimeError):
    pass


def _guard(db: Session) -> None:
    if not is_showcase_mode():
        raise DemoSeedRefused("Demo data is only written in showcase mode (APP_MODE=showcase).")
    if db.get_bind().dialect.name != "sqlite":
        raise DemoSeedRefused("Demo data is only written to the demo's own SQLite database.")


# (name, ats field, slug, tier, h1b approvals)
_COMPANIES = [
    ("Northwind Logistics", "greenhouse_slug", "northwindlogistics", "A", 412),
    ("Brightline Health", "lever_slug", "brightlinehealth", "A", 238),
    ("Cobalt Payments", "ashby_slug", "cobaltpayments", "A", 655),
    ("Fernway Energy", "workable_slug", "fernway-energy", "B", 41),
    ("Larkspur Analytics", "greenhouse_slug", "larkspuranalytics", "B", 57),
    ("Meridian Freight", None, None, "C", 6),
    ("Quarry Labs", "ashby_slug", "quarrylabs", "B", 33),
    ("Tidewater Insurance", "smartrecruiters_slug", "TidewaterInsurance", "A", 189),
    ("Halcyon Retail", "lever_slug", "halcyonretail", "B", 72),
    ("Orbital Maps", "greenhouse_slug", "orbitalmaps", "A", 301),
    ("Pinecrest Bank", None, None, "A", 520),
    ("Saltmarsh Media", "recruitee_slug", "saltmarshmedia", "C", 3),
    ("Juniper Robotics", "ashby_slug", "juniperrobotics", "B", 64),
    ("Vantage Clinics", "workable_slug", "vantage-clinics", "X", 0),
    ("Lakeshore State University", "workable_slug", "lakeshore-state", "A", 140),
]

_CAP_EXEMPT = {"Lakeshore State University": "University (cap-exempt employer)"}

_JD_TEMPLATE = (
    "About the team\n{team}\n\n"
    "What you'll do\n"
    "- Design, build and run batch and streaming pipelines that feed {consumers}.\n"
    "- Model data in the warehouse with dbt and keep it tested, documented and fresh.\n"
    "- Own data quality: schema checks, freshness alerts and clear incident follow-up.\n"
    "- Work with analysts and product engineers to turn questions into reliable datasets.\n\n"
    "What we're looking for\n"
    "- {years}+ years building production data pipelines in Python and SQL.\n"
    "- Hands-on experience with {stack}.\n"
    "- Comfort with cloud infrastructure ({cloud}) and infrastructure as code.\n"
    "- Clear written communication; you write the runbook before you're asked.\n\n"
    "Nice to have\n- {nice}\n\n"
    "Compensation\nThe base salary range for this role is ${lo:,} - ${hi:,}. {sponsor}"
)

# company, title, source, location, team, consumers, years, stack, cloud, nice, lo, hi, sponsor sentence
_POSTINGS = [
    ("Northwind Logistics", "Senior Data Engineer", "greenhouse", "Austin, TX (Hybrid)",
     "The platform data team moves 40M shipment events a day from carriers into the systems dispatchers rely on.",
     "dispatch dashboards and ETA models", 5, "Airflow, Spark and Kafka", "AWS", "Experience with geospatial data.",
     150000, 182000, "We sponsor H-1B visas for this role."),
    ("Brightline Health", "Data Engineer", "lever", "Remote (US)",
     "We build the claims and eligibility data that care teams and actuaries use every day.",
     "care-gap reports and actuarial models", 3, "dbt, Airflow and Snowflake", "AWS", "HIPAA or healthcare data experience.",
     128000, 152000, "Visa sponsorship is available."),
    ("Cobalt Payments", "Data Engineer, Risk", "ashby", "New York, NY",
     "Risk engineering keeps fraud losses low without blocking good customers.",
     "real-time fraud scoring", 3, "Kafka, Spark Structured Streaming and Python", "AWS", "Feature stores.",
     145000, 175000, "We sponsor and transfer H-1B visas."),
    ("Fernway Energy", "Analytics Engineer", "workable", "Austin, TX",
     "Fernway runs solar and battery sites across Texas; the data team turns meter readings into forecasts.",
     "grid forecasting and finance reporting", 2, "dbt and SQL", "GCP", "Time-series data.",
     110000, 130000, ""),
    ("Larkspur Analytics", "Data Platform Engineer", "greenhouse", "Remote (US)",
     "Larkspur hosts analytics workloads for 300 mid-size retailers.",
     "customer-facing analytics", 4, "Spark, Terraform and Airflow", "AWS", "Multi-tenant data platforms.",
     140000, 165000, "Sponsorship considered case by case."),
    ("Meridian Freight", "ETL Developer", "linkedin", "Dallas, TX",
     "A small BI team supporting freight brokerage operations.",
     "operations reporting", 2, "SQL Server and SSIS", "Azure", "Power BI.",
     85000, 98000, ""),
    ("Quarry Labs", "Data Engineer", "ashby", "San Francisco, CA",
     "Quarry builds developer tools; the data team measures how millions of builds behave.",
     "product analytics and billing", 3, "dbt, BigQuery and Python", "GCP", "Experience with event pipelines.",
     150000, 180000, "We sponsor visas."),
    ("Tidewater Insurance", "Data Engineer II", "smartrecruiters", "Charlotte, NC",
     "Tidewater's data office modernises 30 years of policy data onto a cloud warehouse.",
     "underwriting and claims analytics", 3, "Airflow, dbt and Redshift", "AWS", "Insurance domain knowledge.",
     118000, 140000, "H-1B sponsorship available."),
    ("Halcyon Retail", "Data Engineer", "lever", "Austin, TX",
     "Halcyon runs 220 stores; the data team owns inventory and demand data.",
     "inventory replenishment and sales dashboards", 3, "dbt, Airflow and Snowflake", "AWS", "Retail or supply chain data.",
     120000, 142000, ""),
    ("Orbital Maps", "Senior Data Engineer, Streaming", "greenhouse", "Seattle, WA",
     "Orbital processes location updates from 9M devices to keep maps current.",
     "map freshness and traffic models", 5, "Kafka, Flink and Spark", "AWS", "Geospatial indexing (H3, S2).",
     165000, 198000, "We sponsor H-1B visas."),
    ("Pinecrest Bank", "Data Engineer - Regulatory Reporting", "adzuna", "Austin, TX",
     "The regulatory data team produces the filings Pinecrest sends to its regulators.",
     "regulatory filings", 3, "SQL, Python and Airflow", "Azure", "Banking regulatory reporting.",
     115000, 138000, ""),
    ("Saltmarsh Media", "Junior Data Engineer", "recruitee", "Remote (US)",
     "A podcast network measuring 50M monthly downloads.",
     "audience analytics", 1, "Python and SQL", "AWS", "Media analytics.",
     78000, 92000, ""),
    ("Juniper Robotics", "Data Engineer, Fleet Telemetry", "ashby", "Austin, TX",
     "Juniper's warehouse robots send telemetry every second; the data team keeps the fleet healthy.",
     "fleet health dashboards and failure prediction", 3, "Kafka, Spark and Python", "AWS", "IoT or telemetry data.",
     135000, 160000, "Sponsorship available."),
    ("Vantage Clinics", "Data Analyst / Engineer", "manual", "Phoenix, AZ (On-site)",
     "A regional clinic group building its first data warehouse.",
     "clinic operations reports", 2, "SQL and Power BI", "Azure", "Healthcare scheduling data.",
     72000, 85000, "This role is not eligible for visa sponsorship."),
    ("Northwind Logistics", "Data Engineer, Carrier Integrations", "greenhouse", "Austin, TX (Hybrid)",
     "The carrier integrations team connects 600 carriers' feeds into Northwind's shipment model.",
     "shipment tracking", 3, "Python, Airflow and Postgres", "AWS", "EDI formats.",
     125000, 148000, "We sponsor H-1B visas for this role."),
    ("Brightline Health", "Senior Analytics Engineer", "lever", "Remote (US)",
     "Analytics engineering at Brightline owns the semantic layer for clinical and financial metrics.",
     "executive and clinical dashboards", 5, "dbt, Looker and Snowflake", "AWS", "Metric layer design.",
     150000, 172000, "Visa sponsorship is available."),
    ("Quarry Labs", "Machine Learning Data Engineer", "ashby", "Remote (US)",
     "The ML platform team prepares training data for build-failure prediction.",
     "model training and evaluation", 3, "Spark, Python and feature pipelines", "GCP", "MLOps tooling.",
     155000, 185000, "We sponsor visas."),
    ("Saltmarsh Media", "Frontend Software Engineer", "recruitee", "Remote (US)",
     "The web team builds the player and the show pages listeners use every day.",
     "the listening apps", 3, "React, TypeScript and Node.js", "AWS", "Audio streaming on the web.",
     105000, 125000, ""),
    ("Tidewater Insurance", "Data Quality Engineer", "smartrecruiters", "Remote (US)",
     "A new team owning data contracts between policy systems and the warehouse.",
     "data contracts and quality monitoring", 3, "Great Expectations, dbt and Airflow", "AWS", "Data contracts.",
     112000, 134000, "H-1B sponsorship available."),
    ("Lakeshore State University", "Research Data Engineer", "workable", "Austin, TX (Hybrid)",
     "The research computing group runs the data platform behind the university's public-health studies.",
     "research datasets and study dashboards", 3, "Python, Airflow and Postgres", "AWS", "Research or public-health data.",
     98000, 118000, "This position is eligible for H-1B sponsorship."),
]

# posting index -> (status, days since created, attention reason, recruiter). Scores are not listed here:
# every one is computed by fit_service's rules from the posting and the profile, the same way this
# demo scores a posting a visitor adds.
_APPLICATIONS = {
    0: ("Interviewing", 34, None, ("Priya Raman", "priya.raman@example.com")),
    1: ("Offer", 41, None, ("Marcus Webb", "marcus.webb@example.com")),
    2: ("Interviewing", 22, None, ("Elena Ortiz", "elena.ortiz@example.com")),
    3: ("Applied", 12, None, None),
    4: ("Applied", 16, None, ("Sam Okafor", "sam.okafor@example.com")),
    5: ("Not Selected", 39, None, None),
    6: ("Applied", 9, None, None),
    7: ("Applied", 6, None, None),
    8: ("Approved", 3, None, None),
    9: ("Needs Review", 2,
        "Posting asks for Flink; the profile shows Kafka and Spark streaming but no Flink. Confirm before applying.", None),
    10: ("Pending Confirmation", 1, None, None),
    11: ("Rejected", 18, None, None),
    12: ("Approved", 2, None, None),
    13: ("Needs Review", 1, "Posting says no visa sponsorship; the profile needs sponsorship in the future.", None),
    14: ("Pending Confirmation", 0, None, None),
    15: ("Not Selected", 30, None, None),
    16: ("Ingested", 0, None, None),
    17: ("Rejected", 3, None, None),
    18: ("Ingested", 0, None, None),
    19: ("Approved", 4, None, None),
}


def _cover_letter(posting: tuple) -> str:
    company, title = posting[0], posting[1]
    return (
        f"Dear {company} Hiring Team,\n\n"
        f"I am applying for the {title} role. {posting[4]} That kind of work only holds up when the pipelines "
        f"underneath it are boring in the best way: on time, tested, and easy to debug at 2 a.m.\n\n"
        f"At Fictional Analytics Co I own ingestion for about 500GB a day across 12 upstream sources in Airflow. "
        f"When our nightly reporting batch kept running past the start of the business day, I moved it to an "
        f"incremental model and brought it from 4 hours to 45 minutes. I also built the schema and freshness checks "
        f"that now catch upstream breakages before analysts see them.\n\n"
        f"I would like to bring that same ownership to {posting[5]}. Thank you for your time; I would welcome the "
        f"chance to talk.\n\nSincerely,\nJordan Ellis"
    )


# The main role's deep-dive card; the rest of the finished examples are in demo_prep_examples.py. Every number
# in it is one of the fixture's own bullets (500GB/day, 12 sources, 4 hours to 45 minutes); tests/test_demo_seed.py checks that.
_DEMO_CARD_FORM = {
    "short": ("I own the ingestion layer at Fictional Analytics Co: Airflow pipelines pulling roughly 500GB a day from 12 "
              "upstream sources, plus the quality checks that stop a broken source before analysts see it."),
    "flow": "\n".join([
        "Sources land raw files in S3",
        "Airflow schedules one load per source",
        "Spark jobs clean and type the data",
        "Schema and freshness checks run before publish",
        "dbt models build the reporting tables in Redshift",
    ]),
    "decisions": "\n".join([
        "Why incremental instead of a full nightly rebuild? :: The full rebuild reprocessed history that never changed; "
        "loading only new and changed rows took the nightly run from 4 hours to 45 minutes.",
        "Why check schemas before publish? :: Upstream teams change columns without notice; failing the load is "
        "cheaper than a wrong dashboard.",
    ]),
    "hardest": ("Moving reporting to incremental loads without double-counting late-arriving rows: I keyed each load on an "
                "updated-at watermark and re-read a short overlap window."),
    "numbers": "\n".join([
        "500GB/day across 12 sources :: Summed from the per-source load logs",
        "4 hours to 45 minutes :: Airflow run duration of the nightly DAG before and after the change",
    ]),
    "my_part": "I designed the incremental model and the quality framework and own them in production.",
    "change": "Add data contracts with the upstream teams so schema changes are announced instead of caught.",
    "follow_ups": "\n".join([
        "How do you handle a late-arriving record? :: A watermark plus an overlap window, and merges keyed on the "
        "business key so a re-read row updates instead of duplicating.",
        "What happens when a freshness check fails? :: The publish step stops and the owning team is alerted; "
        "yesterday's tables stay in place.",
    ]),
    "skills": "\n".join([
        "Airflow :: Schedules one DAG per source",
        "Spark :: Cleans and types the raw data",
        "dbt :: Builds the reporting models",
        "Data modeling :: Incremental model keyed on business keys",
    ]),
    "careful": "\n".join([
        "Say roughly 500GB, not an exact figure",
        "The quality framework catches breakages; do not claim it prevents them",
    ]),
}


def _demo_deep_dives(profile: dict) -> list[dict]:
    from . import demo_prep_examples, prep_content

    exp = (profile.get("experience") or [None])[0]
    if not exp:
        return []
    key = "exp-" + prep_content.slug(f"{exp.get('company', '')} {exp.get('role', '')}")
    return [prep_content.card_from_form(key, _DEMO_CARD_FORM, prep_content.fingerprint_for(profile, key)),
            *demo_prep_examples.cards(profile)]


def _clear(db: Session) -> None:
    for model in (EmailMessage, MockInterviewTurn, MockInterviewSession, InterviewPrep, OutreachMessage, TailoredDocument,
                  JobApplication, JobPosting, Company, LlmUsageLog, ActivityLog, BehavioralStory, SavedAnswer,
                  ResearchAgentQuery, AdaptationLog, AdaptiveParameterValue, ProfileInterviewPrep, PrepPractice,
                  AdminAccount):
        db.query(model).delete(synchronize_session=False)
    db.query(ProfileVersion).delete(synchronize_session=False)
    db.query(ProfileVariant).delete(synchronize_session=False)
    db.commit()


def _seed_profile(db: Session) -> tuple[int, dict]:
    with open(_FIXTURE_PATH, "r", encoding="utf-8") as f:
        text = f.read()
    variant = profile_service.create_variant(db, "Demo Profile", is_default=True)
    profile_service.create_manual_version(db, variant.id, text)
    return variant.id, json.loads(text)


def seed_demo_data(db: Session) -> bool:
    """Fill an empty demo database. Returns False (and writes nothing) when applications already exist."""
    _guard(db)
    if db.query(JobApplication).first():
        return False
    now = utcnow()

    variant = db.query(ProfileVariant).first()
    if variant is None:
        variant_id, profile = _seed_profile(db)
    else:
        variant_id = variant.id
        with open(_FIXTURE_PATH, "r", encoding="utf-8") as f:
            profile = json.load(f)

    settings = get_or_create_settings(db)
    settings.automation_enabled = False
    from .demo_intake_service import ensure_demo_search_settings

    ensure_demo_search_settings(db)

    companies = {}
    for name, field, slug, tier, approvals in _COMPANIES:
        c = Company(name=name, normalized_name=normalize_company_name(name), tier=tier, tier_computed_at=now,
                    h1b_approvals_total=approvals, h1b_denials_total=max(0, approvals // 25),
                    h1b_last_fiscal_year=2025 if approvals else None, created_at=now - timedelta(days=45))
        if field:
            setattr(c, field, slug)
        # Data-role LCA filings scale with approvals; a company with no filings has no wage level on record.
        c.lca_filings_total = max(1, approvals // 3) if approvals else None
        c.max_wage_level_15xx = {"A": "III", "B": "II", "C": "II", "X": "I"}[tier] if approvals else None
        if name in _CAP_EXEMPT:
            c.is_cap_exempt, c.cap_exempt_reason = True, _CAP_EXEMPT[name]
        db.add(c)
        companies[name] = c
    db.flush()

    apps = {}
    for i, p in enumerate(_POSTINGS):
        status, days, attention, recruiter = _APPLICATIONS[i]
        company = companies[p[0]]
        created = now - timedelta(days=days, hours=3 + i % 5)
        signal = bool(p[12]) and "not" not in p[12]
        posting = JobPosting(
            company_id=company.id, company_name_raw=p[0], job_title=p[1], location=p[3], source=p[2],
            job_url=None,  # fictional employers have no real posting to link to
            external_id=f"demo-{i + 1}",
            job_description=_JD_TEMPLATE.format(team=p[4], consumers=p[5], years=p[6], stack=p[7], cloud=p[8],
                                                 nice=p[9], lo=p[10], hi=p[11], sponsor=p[12]),
            first_seen_at=created, last_seen_at=now, created_at=created,
            sponsorship_signal=signal, sponsorship_blocked="not eligible" in p[12],
            eligibility_flag_reason="Posting states no visa sponsorship" if "not eligible" in p[12] else None,
            offered_salary_min=p[10], offered_salary_max=p[11], offered_salary_source="parsed",
            wage_level_per_posting="III" if p[10] >= 140000 else ("II" if p[10] >= 100000 else "I"),
        )
        db.add(posting)
        db.flush()

        app = JobApplication(posting_id=posting.id, status=status, profile_variant_id=variant_id, created_at=created,
                             visa_sponsorship="Yes" if signal else ("No" if posting.sponsorship_blocked else "Unknown"),
                             attention_reason=attention)
        rules = fit_service.rules_fit(profile, posting.job_title, posting.job_description)
        if status != "Ingested":
            analysis = fit_service.analysis_from_rules(rules, app.visa_sponsorship)
            analysis["fit_cap_reason"] = rules["cap_reason"]
            analysis["evidence"] = {"role": rules["role"], "skills": rules["skills"], "years": rules["years"],
                                    "rules_score": rules["score"]}
            app.match_score = rules["score"]
            app.match_analysis_json = json.dumps(analysis)
        if recruiter:
            app.recruiter_name, app.recruiter_email = recruiter
        if status in ("Approved", "Applied", "Interviewing", "Offer", "Not Selected"):
            app.confirmed_by_user = True
        if status == "Pending Confirmation":
            app.confirmation_deadline = now + timedelta(hours=20 - i)
        if status in ("Applied", "Interviewing", "Offer", "Not Selected"):
            app.applied_at = created + timedelta(days=1)
        if status in ("Interviewing", "Offer"):
            app.replied_at = created + timedelta(days=6)
            app.interviewing_at = created + timedelta(days=8)
        if status == "Offer":
            app.offer_at = now - timedelta(days=2)
            app.notes = "Offer call on Tuesday. Base $146k, 10% bonus. Asked for the written offer and benefits summary."
        if status == "Not Selected":
            app.not_selected_at = now - timedelta(days=max(1, days - 14))
        if status == "Rejected":
            app.rejected_at = created + timedelta(hours=6)
            app.notes = ("Skipped: a frontend role, not data engineering." if rules["cap_reason"]
                         else "Skipped: junior role, well below current level.")
        db.add(app)
        db.flush()
        apps[i] = app

        if status not in ("Ingested", "Rejected"):
            # The resume is what this demo's own Tailor button makes: the profile's content reordered for the
            # posting, nothing reworded. The cover letter is sample AI output (an instance with an AI
            # provider writes one; this one has none), so it carries no score.
            experience, projects, skills = fit_service.rearrange_for_posting(profile, profile.get("projects", []), posting.job_description)
            resume = dict(profile, experience=experience, projects=projects, skills=skills, tailoring_method="rules")
            db.add(TailoredDocument(application_id=app.id, document_type="resume", ats_score=rules["skills"]["score"],
                                    content=json.dumps(resume), generated_at=created + timedelta(minutes=4)))
            db.add(TailoredDocument(application_id=app.id, document_type="cover_letter",
                                    content=_cover_letter(p), generated_at=created + timedelta(minutes=5)))


    session = MockInterviewSession(
        application_id=apps[0].id, round_name="Technical: pipeline design", tier="guided", status="completed",
        used_tailored_resume=True, started_at=now - timedelta(days=2, minutes=25), ended_at=now - timedelta(days=2),
        debrief_json=json.dumps({
            "accuracy_notes": ["Every number you used (500GB/day, 12 sources, 4h to 45m) matches your profile."],
            "strengths": ["Opened with the data consumer before the tools.", "Named a concrete failure mode and how you'd alert on it."],
            "areas_to_improve": [{
                "issue": "Backfill answer stayed abstract",
                "what_you_said": "I'd just rerun the DAG for those days.",
                "why_it_matters": "Interviewers listen for idempotency and how you protect downstream tables during a rerun.",
                "example_better_answer": "Because each load overwrites its own date partition, I'd rerun the affected dates in "
                                         "a staging schema, compare row counts and key metrics, then swap the partitions in.",
            }],
            "delivery_feedback": "Clear pace. Two long pauses while choosing between Kafka and batch; say the trade-off out loud instead.",
            "scorecard": {"communication_clarity": 4, "content_accuracy": 5, "structure": 3, "confidence_and_directness": 4},
            "comparison": {"has_previous": False, "trend": "first_session", "note": "", "warning": ""},
            "overall_summary": "A solid design answer grounded in real experience. Practise one concrete backfill story before the real round.",
        }),
    )
    db.add(session)
    db.flush()
    turns = [
        ("interviewer", "Design a pipeline that ingests carrier tracking events and keeps an ETA table fresh. Where would you start?", False),
        ("candidate", "I'd start with who reads the ETA table and how fresh it has to be. Dispatchers need minutes, so events go "
                      "through Kafka into an incremental model keyed on shipment ID, with the raw events also landed in S3.", False),
        ("interviewer", "A carrier resends a week of events with corrections. How do you backfill?", True),
        ("candidate", "I'd just rerun the DAG for those days, and check the row counts afterwards.", False),
    ]
    for idx, (speaker, content, followup) in enumerate(turns):
        db.add(MockInterviewTurn(session_id=session.id, turn_index=idx, speaker=speaker, content=content,
                                 is_followup=followup, created_at=session.started_at + timedelta(minutes=3 * idx),
                                 recording_duration_seconds=42.0 if speaker == "candidate" else None,
                                 pause_count=2 if speaker == "candidate" else None,
                                 longest_pause_seconds=3.1 if speaker == "candidate" else None))

    db.add(OutreachMessage(
        application_id=apps[4].id, channel="linkedin_connection", recipient_name="Sam Okafor",
        recipient_address="https://www.linkedin.com/in/example-sam-okafor", status="Draft", created_at=now - timedelta(days=1),
        body="Hi Sam, I applied for the Data Platform Engineer role at Larkspur. I run ingestion for 12 sources at about 500GB "
             "a day and would value 10 minutes to hear what the team is focused on this quarter. Thanks, Jordan"))
    db.add(OutreachMessage(
        application_id=apps[0].id, channel="email", recipient_name="Priya Raman", recipient_address="priya.raman@example.com",
        subject="Thank you - Senior Data Engineer interview", status="Pending Confirmation", email_verified=True,
        confirmation_deadline=now + timedelta(hours=12), created_at=now - timedelta(hours=5),
        body="Hi Priya,\n\nThank you for setting up today's pipeline design round. I enjoyed the carrier backfill question and "
             "have been thinking about how I'd validate the swapped partitions. Happy to share that write-up if it helps.\n\nBest,\nJordan"))
    db.add(OutreachMessage(
        application_id=apps[2].id, channel="email", recipient_name="Elena Ortiz", recipient_address="elena.ortiz@example.com",
        subject="Following up - Data Engineer, Risk", status="Sent", email_verified=True,
        sent_at=now - timedelta(days=9), created_at=now - timedelta(days=9, hours=2),
        body="Hi Elena,\n\nI applied for the Data Engineer, Risk role last week and wanted to share one relevant detail: I built "
             "the schema and freshness checks that keep our fraud-adjacent reporting accurate. I'd be glad to talk.\n\nBest,\nJordan"))

    for title, s, t, a, r, traits, src in [
        ("Cutting the nightly batch from 4 hours to 45 minutes",
         "Nightly reporting regularly finished after the business day had started.",
         "Make the reports ready before 7 a.m. without new hardware.",
         "Rebuilt the full-refresh models as incremental models keyed on update time and added a weekly full rebuild as a safety net.",
         "Runtime fell from 4 hours to 45 minutes, and reports were ready on time every day of the next quarter.",
         ["ownership", "technical depth"], "Data Engineer, Fictional Analytics Co"),
        ("Catching a vendor schema change before analysts did",
         "A vendor renamed a column without notice and dashboards silently showed blanks.",
         "Stop silent breakages from upstream schema changes.",
         "Added schema and freshness checks at ingestion that stop the load and alert the team.",
         "The next three upstream changes were caught at ingestion, with zero blank dashboards.",
         ["reliability", "communication"], "Data Engineer, Fictional Analytics Co"),
        ("Giving six regional teams one version of sales",
         "Six regional teams each kept their own sales spreadsheet with different numbers.",
         "Give every region the same weekly numbers.",
         "Built shared dbt models and dashboards, and walked each regional lead through the definitions.",
         "One weekly sales dashboard replaced six spreadsheets.",
         ["collaboration"], "Junior Data Engineer, Sample Retail Group"),
    ]:
        db.add(BehavioralStory(variant_id=variant_id, title=title, situation=s, task=t, action=a, result=r,
                               traits_json=json.dumps(traits), source_reference=src, status="confirmed"))
    db.flush()

    from .demo_prep_service import generate_rule_prep

    for i in (0, 2):
        generate_rule_prep(db, apps[i].id, generated_at=now - timedelta(days=3 + i))

    for q, ans, n in [
        ("Are you legally authorized to work in the United States?", "Yes", 9),
        ("Will you now or in the future require visa sponsorship?", "Yes, in the future", 9),
        ("How did you hear about this position?", "Company careers page", 6),
        ("What are your salary expectations?", "$130,000 - $150,000 base, flexible for the full package", 4),
    ]:
        db.add(SavedAnswer(question_text=q, question_normalized=q.lower().rstrip("?"), answer_text=ans, times_reused=n,
                           created_at=now - timedelta(days=30), last_used_at=now - timedelta(days=n % 5)))

    for day in range(42):
        calls = 2 + (day * 7) % 5
        for k in range(calls):
            inp, out = 3200 + 400 * k, 900 + 150 * k
            db.add(LlmUsageLog(provider="anthropic", model="claude-haiku (demo record)", input_tokens=inp, output_tokens=out,
                               estimated_cost_usd=round(inp * 1e-6 + out * 5e-6, 4),
                               created_at=now - timedelta(days=day, hours=k)))

    for i, app in apps.items():
        p = _POSTINGS[i]
        db.add(ActivityLog(message=f"Intake: new posting from {p[2]} -- {p[1]} at {p[0]}", level="INFO", timestamp=app.created_at))
        if app.match_score:
            db.add(ActivityLog(message=f"Scored application {app.id} ({p[0]}): {app.match_score}%", level="INFO",
                               timestamp=app.created_at + timedelta(minutes=2)))
        if app.attention_reason:
            db.add(ActivityLog(message=f"Application {app.id} needs review: {app.attention_reason}", level="WARNING",
                               timestamp=app.created_at + timedelta(minutes=6)))

    version = db.query(ProfileVersion).filter(ProfileVersion.variant_id == variant_id,
                                              ProfileVersion.is_active == True).first()  # noqa: E712
    db.flush()
    from . import demo_prep_examples
    from .demo_prep_service import draft_profile_answers

    stories = db.query(BehavioralStory).filter(BehavioralStory.variant_id == variant_id).all()
    general = draft_profile_answers(profile, stories)
    general["deep_dives"] = _demo_deep_dives(profile)
    general["question_examples"] = dict(demo_prep_examples.EXAMPLES)
    general["story_bank"] = demo_prep_examples.STORY_BANK
    general["question_log"] = demo_prep_examples.question_log(now.date())
    db.add(ProfileInterviewPrep(variant_id=variant_id, profile_version_id=version.id if version else None,
                                is_active=True, trigger="initial", generated_at=now - timedelta(days=5),
                                content_json=json.dumps(general)))

    db.add(ResearchAgentQuery(
        question="Which of my applications are waiting on a reply for more than a week?",
        answer="Two: Fernway Energy (Analytics Engineer, applied 11 days ago) and Larkspur Analytics (Data Platform Engineer, "
               "applied 15 days ago). Larkspur has a recruiter on file, so a short follow-up there is the better first move.",
        steps_json=json.dumps([{"thought": "I need applications in Applied status and their dates.", "action": "count_applications",
                                "action_input": "Applied", "observation": "4 applications in Applied"}]),
        created_at=now - timedelta(hours=7)))

    db.commit()
    for app in apps.values():
        recompute_score_breakdown(db, app)
    _seed_demo_inbox(db, now)
    return True


def _demo_emails(now) -> list:
    """Fictional job emails for the fictional companies above, read by the same classifier and matcher as a real
    mailbox (email_sync_service.ingest), so the demo inbox shows what the real one would do."""
    from .email_reader_service import RawEmail

    def mail(uid, days, name, address, subject, *lines):
        return RawEmail(uid=uid, message_id=f"<demo-{uid}@example.com>", sender_name=name, sender_email=address,
                        subject=subject, received_at=now - timedelta(days=days), to_addresses=["alex.morgan@example.com"],
                        text="\n\n".join(lines))

    return [
        mail(1, 2, "Halcyon Retail", "no-reply@hire.lever.co", "Thank you for applying to Halcyon Retail",
             "Hi Alex,", "Thank you for applying for the Data Engineer position at Halcyon Retail. We have received "
             "your application and our team will review it shortly.", "Halcyon Retail Recruiting"),
        mail(2, 1, "Tidewater Insurance Hiring Team", "noreply@smartrecruiters.com",
             "Your application for Data Engineer II at Tidewater Insurance",
             "Dear Alex,", "Thank you for your interest in the Data Engineer II role. After careful review, we have "
             "decided to move forward with other candidates whose experience more closely matches our needs.",
             "We wish you the best in your search.", "Tidewater Insurance Talent Acquisition"),
        mail(3, 0, "Sam Okafor", "sam.okafor@example.com", "Data Platform Engineer - next steps",
             "Hi Alex,", "Thanks for applying to the Data Platform Engineer role at Larkspur Analytics. I would love "
             "to talk with you about it. Would you be available for a 30-minute call next week? Please share a few "
             "times that work.", "Sam Okafor", "Talent Partner, Larkspur Analytics"),
        mail(4, 1, "Coderbyte", "no-reply@coderbyte.com", "Quarry Labs has invited you to an assessment",
             "Hi Alex,", "Quarry Labs has invited you to complete a coding assessment for the Data Engineer role. "
             "Please complete it within 5 days.", "Good luck!"),
        mail(5, 3, "Granite Peak Software", "no-reply@us.greenhouse-mail.io",
             "Thank you for applying to Granite Peak Software",
             "Hi Alex,", "Thank you for applying for the Analytics Engineer role at Granite Peak Software. We have "
             "received your application and will be in touch if there is a fit.", "The Granite Peak Software team"),
        mail(6, 0, "Greenhouse", "no-reply@us.greenhouse-mail.io", "Your Greenhouse security code",
             "Your security code is 482913. It expires in 10 minutes."),
    ]


def _seed_demo_inbox(db: Session, now) -> None:
    from . import email_sync_service

    email_sync_service.ingest(db, _demo_emails(now))


def reset_demo_data(db: Session) -> None:
    """Put the shared demo back to its starting point (profile included)."""
    _guard(db)
    _clear(db)
    seed_demo_data(db)
