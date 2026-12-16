"""Daily watch on how much data the app reads out of a hosted Postgres database.

Hosted plans (Supabase's free plan: 5 GB a month) restrict the whole project once reads out of the database pass the
monthly allowance, and the restriction also takes down everything else on that project. In Dec 2026 one query, run on
every email check, read every job description ~150 times a day and did exactly that. Postgres has no byte counter per
query, so this estimates it: rows returned per statement (pg_stat_statements) times the average width of the table's
columns (pg_stats), compared with yesterday's total. A day over the budget logs a WARNING on the dashboard naming the
heaviest queries, long before the monthly allowance runs out. Read-only, free, and quiet on SQLite."""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..database import DATABASE_URL, engine
from .activity_logger import log_activity

STATE_PATH = Path("backups") / "egress_watch.json"
MONTHLY_ALLOWANCE_BYTES = 5 * 1024**3
# Warn at a pace that would use half the monthly allowance: room for the daily backup and normal page views.
DAILY_BUDGET_BYTES = MONTHLY_ALLOWANCE_BYTES // 2 // 30

_FROM_RE = re.compile(r"\bFROM\s+\"?(\w+)", re.IGNORECASE)
_COLUMN_RE = re.compile(r"\b(\w+)\.(\w+)\s+AS\b", re.IGNORECASE)
_ALIAS_RE = re.compile(r"\b(\w+)\s+AS\s+(\w+)\s+ON\b", re.IGNORECASE)


def estimate_statements(conn) -> list[tuple[int, str]]:
    """(estimated bytes returned since the stats were last reset, statement start) for every SELECT."""
    widths: dict[str, dict[str, int]] = {}
    for table, column, width in conn.execute(text("SELECT tablename, attname, avg_width FROM pg_stats WHERE schemaname = 'public'")):
        widths.setdefault(table, {})[column] = width or 0
    out = []
    for rows, query in conn.execute(text("SELECT rows, query FROM pg_stat_statements WHERE query ILIKE 'select%' AND rows > 0")):
        aliases = {alias: table for table, alias in _ALIAS_RE.findall(query)}
        columns = _COLUMN_RE.findall(query)
        if columns:
            width = sum(widths.get(aliases.get(t, t), {}).get(c, 0) for t, c in columns)
        else:
            m = _FROM_RE.search(query)
            width = sum(widths.get(m.group(1), {}).values()) if m else 0
        out.append((int(rows) * int(width), re.sub(r"\s+", " ", query)[:160]))
    out.sort(reverse=True)
    return out


def _read_statements() -> list[tuple[int, str]]:
    with engine.connect() as conn:
        return estimate_statements(conn)


def check(db: Session, today: date | None = None, state_path: Path = STATE_PATH) -> dict | None:
    """Compare today's running total with the last saved one; log a warning when a day went over budget."""
    if DATABASE_URL.startswith("sqlite"):
        return None
    today = today or date.today()
    try:
        statements = _read_statements()
    except Exception:  # pg_stat_statements missing or not readable: nothing to watch, never break the scheduler
        return None
    total = sum(b for b, _ in statements)
    previous = json.loads(state_path.read_text()) if state_path.exists() else None
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"date": today.isoformat(), "total": total, "top": statements[:5]}))
    if not previous or total < previous["total"]:  # first run, or the stats were reset
        return {"total": total, "daily": None}
    days = max((today - date.fromisoformat(previous["date"])).days, 1)
    daily = (total - previous["total"]) / days
    if daily > DAILY_BUDGET_BYTES:
        heaviest = "; ".join(q[:90] for _, q in statements[:3])
        log_activity(db, f"Database reads are running at about {daily / 1024**2:,.0f} MB a day (budget "
                         f"{DAILY_BUDGET_BYTES / 1024**2:,.0f} MB; the hosted plan restricts the project past "
                         f"{MONTHLY_ALLOWANCE_BYTES / 1024**3:.0f} GB a month). Heaviest queries: {heaviest}", "WARNING")
    return {"total": total, "daily": daily}
