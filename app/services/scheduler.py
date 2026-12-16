"""
Background scheduler. Runs one tick that: polls whichever job sources
are due, auto-proceeds any Pending Confirmation application whose
deadline has passed, sweeps Rejected applications past their retention
window, and sends the notification digest if anything new is queued
and the digest interval has elapsed. Each of those internally checks
GlobalSettings.automation_enabled fresh before doing real work, so a
mid-run toggle takes effect immediately -- this file just needs to
fire often enough that the shortest configured interval/deadline isn't
missed by much, it does not encode cadence itself.

Each of the 4 concerns above runs in its own DB session with its own
exception isolation. An earlier version shared one session
and one try/except across all of them -- an unhandled error in intake
(e.g. a source's network call throwing past its own internal handling)
silently skipped the confirmation sweeps and the digest for that whole
tick too, even though they're logically independent. Failures are
logged via log_activity (visible in the dashboard) rather than just
printed to a console nobody's watching, since this is meant to run
unattended.
"""

from datetime import date, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from ..app_mode import is_showcase_mode
from ..database import SessionLocal
from ..models import get_or_create_settings
from . import (
    backup_service, confirmation_service, egress_watch_service, demo_seed_service, email_sync_service, intake_service, notification_service, profile_prep_service,
    trend_research_service, upgrade_service,
)
from .activity_logger import log_activity, sweep_activity_log_retention

scheduler = BackgroundScheduler()

_TICK_MINUTES = 5
# Real gap found live 2026-09-18: score/tailor used to run inside the
# same 5-minute _tick() as intake, so it only ever got one bite at the
# queue per intake cycle -- and sat waiting behind intake's own slower
# work (bulk company discovery, per-source polling) before it even
# started. Real tailoring is a genuine multi-pass LLM process (well
# over a minute per application), so with intake regularly outpacing it
# (222 new postings in a single first cycle after re-enabling
# automation), a shared 5-minute cadence meant the Ingested queue could
# only ever grow, never catch up. Split onto its own, independent,
# shorter cadence so it gets far more real attempts at the queue,
# without being gated behind intake's own pace at all.
_PROGRESS_TICK_MINUTES = 2
_BACKUP_INTERVAL_HOURS = 24
# Real-world practice around resume length/format moves slowly (this is
# what motivated building trend_research_service.py in the first place --
# a stale, never-re-verified assumption sat in config for a long time) --
# monthly is frequent enough to catch a real shift without spending
# Tavily/LLM budget checking something that hasn't meaningfully changed
# since last week.
_TREND_CHECK_INTERVAL_DAYS = 30


def _run_isolated(name: str, fn) -> None:
    db = SessionLocal()
    try:
        fn(db)
    except Exception as e:
        try:
            log_activity(db, f"Scheduler tick: {name} failed -- {e}", "ERROR")
        except Exception:
            print(f"Error in scheduler tick ({name}): {e}")
    finally:
        db.close()


def _run_if_automation_enabled(name: str, fn) -> None:
    def _guarded(db):
        settings = get_or_create_settings(db)
        if settings.automation_enabled:
            fn(db)

    _run_isolated(name, _guarded)


def _tick() -> None:
    _run_isolated("intake", intake_service.run_intake_cycle)
    _run_if_automation_enabled("expired-confirmation sweep", confirmation_service.sweep_expired_confirmations)
    _run_if_automation_enabled("rejected-retention sweep", confirmation_service.sweep_rejected_retention)
    _run_if_automation_enabled("notification digest", notification_service.send_digest)


def _progress_tick() -> None:
    # Its own job (see _PROGRESS_TICK_MINUTES's comment) -- APScheduler's
    # default max_instances=1 per job means if one run is still going
    # (a real multi-pass tailoring batch can outlast the 2-minute
    # interval) the next firing is skipped rather than piling up
    # concurrent runs of this same job, which combined with
    # progress_ingested_applications' own "only place that claims work
    # from the Ingested queue" invariant keeps this race-free.
    _run_if_automation_enabled("score/tailor ingested applications", confirmation_service.progress_ingested_applications)


def _backup_tick() -> None:
    # Deliberately not gated by automation_enabled -- that's a job-hunting
    # kill switch, not a "stop protecting my data" switch. Its own
    # automated_backups_enabled setting is the only gate (checked inside
    # run_scheduled_backup).
    _run_isolated("scheduled backup", backup_service.run_scheduled_backup)


def _activity_log_retention_tick() -> None:
    # Deliberately not gated by automation_enabled either, same reasoning
    # as backups -- this is data hygiene (bounding an unbounded audit
    # table), not the job search itself, so it should keep working even
    # while automation is paused.
    _run_isolated("activity-log retention sweep", sweep_activity_log_retention)


def _profile_prep_tick() -> None:
    # catch_up() itself does nothing while automation is off, since it makes a paid call nobody clicked. It
    # is also switched by its own profile_prep_auto_refresh setting and bounded by the daily spend cap. It makes sure the profile-level interview prep exists for a
    # profile that was already in place, and recovers after a restart or a failed attempt.
    _run_isolated("profile interview prep catch-up", profile_prep_service.catch_up)


def _trend_check_tick() -> None:
    # Real gap found live 2026-09-28, same class as the CLI-pipeline-
    # timer incident: this was reasoned about like backups/retention
    # (deliberately not gated, since it's not "the job search itself")
    # but that reasoning missed that, unlike those two, this makes a
    # REAL PAID LLM CALL (Tavily research + an Anthropic call per
    # category). A user who turns automation_enabled off to stop LLM
    # spend would reasonably expect that to actually stop every source
    # of LLM spend, not just the obvious one -- this ran regardless,
    # silently, on its 30-day interval. Now gated the same way
    # score/tailor already is.
    _run_if_automation_enabled(
        "trend check", lambda db: trend_research_service.run_all_trend_checks(db, date.today().year)
    )


def _upgrade_check_tick() -> None:
    # Checked daily, runs when the last report is 30+ days old. Not gated by automation_enabled: the five
    # checks are mechanical (no LLM, no paid calls) and only read; profile changes they offer wait for approval.
    _run_isolated("monthly upgrade check", upgrade_service.run_if_due)


def _email_sync_tick() -> None:
    # Not gated by automation_enabled: it only reads mail and stores suggestions, makes no paid calls, and changes no
    # application until the user accepts on /inbox. Its own email_sync_enabled setting (off by default) is the gate,
    # checked inside run_if_enabled; it never runs in showcase mode.
    _run_isolated("email check", email_sync_service.run_if_enabled)


def _egress_watch_tick() -> None:
    # Not gated by automation_enabled: free and read-only, and the email check and backups keep reading while it is off.
    _run_isolated("database egress watch", egress_watch_service.check)


def _demo_reset_tick() -> None:
    # Showcase only: visitors share one database, so it goes back to the sample search once a day.
    _run_isolated("demo data reset", demo_seed_service.reset_demo_data)


def start_scheduler() -> None:
    if not scheduler.running:
        scheduler.add_job(_tick, trigger="interval", minutes=_TICK_MINUTES, name="job_intake_tick")
        # max_instances=1 explicit, not just APScheduler's own default --
        # this is the actual safety property _progress_tick's docstring
        # depends on (never two concurrent runs of this job racing to
        # claim the same Ingested rows), stated here rather than assumed.
        scheduler.add_job(
            _progress_tick, trigger="interval", minutes=_PROGRESS_TICK_MINUTES, name="progress_ingested_tick",
            max_instances=1,
        )
        scheduler.add_job(_backup_tick, trigger="interval", hours=_BACKUP_INTERVAL_HOURS, name="scheduled_backup")
        scheduler.add_job(
            _activity_log_retention_tick, trigger="interval", hours=_BACKUP_INTERVAL_HOURS, name="activity_log_retention",
        )
        scheduler.add_job(_trend_check_tick, trigger="interval", days=_TREND_CHECK_INTERVAL_DAYS, name="trend_check")
        # First run shortly after startup (not an hour later), so a profile that already exists gets its
        # initial interview prep right after a deploy.
        scheduler.add_job(
            _profile_prep_tick, trigger="interval", hours=1, name="profile_prep_catch_up", max_instances=1,
            next_run_time=datetime.now() + timedelta(seconds=45),
        )
        scheduler.add_job(
            _upgrade_check_tick, trigger="interval", hours=24, name="monthly_upgrade_check", max_instances=1,
            next_run_time=datetime.now() + timedelta(minutes=2),
        )
        if not is_showcase_mode():
            scheduler.add_job(
                _email_sync_tick, trigger="interval", minutes=email_sync_service.SYNC_EVERY_MINUTES, name="email_check",
                max_instances=1, next_run_time=datetime.now() + timedelta(minutes=3),
            )
        scheduler.add_job(_egress_watch_tick, trigger="interval", hours=24, name="egress_watch", max_instances=1,
                          next_run_time=datetime.now() + timedelta(minutes=5))
        if is_showcase_mode():
            scheduler.add_job(_demo_reset_tick, trigger="interval", hours=24, name="demo_data_reset", max_instances=1)
        scheduler.start()
        print(
            f"Background scheduler started (intake tick every {_TICK_MINUTES}m, progress tick every "
            f"{_PROGRESS_TICK_MINUTES}m, backup every {_BACKUP_INTERVAL_HOURS}h, trend check every "
            f"{_TREND_CHECK_INTERVAL_DAYS}d)."
        )


def stop_scheduler() -> None:
    if scheduler.running:
        # Real outage found live 2026-09-18: shutdown()'s own default is
        # wait=True, which blocks the ENTIRE process shutdown until any
        # currently-executing job returns -- with _progress_tick's real,
        # multi-worker LLM calls (each can genuinely take well over a
        # minute), a restart landing mid-batch hung for the better part
        # of 90 seconds until systemd's own stop timeout finally forced
        # a SIGKILL, a real ~90s outage on every deploy that happened to
        # land mid-batch. wait=False returns immediately instead; an
        # in-flight application's work gets abandoned either way once
        # the process actually exits (that was already happening, just
        # after the long hang, not instead of it) -- this only removes
        # the hang, it doesn't change what was already an interrupted,
        # non-atomic unit of work.
        scheduler.shutdown(wait=False)
        print("Background scheduler shut down.")
