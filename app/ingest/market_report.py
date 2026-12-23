"""Two read-only market tables, written to exports/ with no company names and no personal data.

skills: the share of tracked postings, by role, whose description names each skill (exports/posting_skill_shares.csv).
pay:    what employers certified as base pay for data engineers at each Labor Department wage level
        (exports/data_engineer_pay_by_level.csv).

    python -m app.ingest.market_report skills 2026-10-01
    python -m app.ingest.market_report pay data/raw/dol/LCA_Disclosure_Data_FY2026_Q3.xlsx
"""
import os
import re
import sys

import pandas as pd

ROLES = [
    ("Data Engineer", r"data engineer|\betl\b"),
    ("Data Analyst / BI", r"analytics engineer|data analyst|business intelligence|\bbi\b"),
    ("Data Scientist", r"data scien"),
    ("ML / AI Engineer", r"machine learning|\bml\b|\bai\b"),
]
SKILLS = {
    "SQL": r"\bsql\b", "Python": r"\bpython\b", "Data quality": r"data quality", "AWS": r"\baws\b|amazon web services",
    "Azure": r"\bazure\b", "Google Cloud": r"\bgcp\b|google cloud", "Spark": r"\b(?:py)?spark\b", "Databricks": r"\bdatabricks\b",
    "Snowflake": r"\bsnowflake\b", "Airflow": r"\bairflow\b", "dbt": r"\bdbt\b", "Kafka": r"\bkafka\b",
    "Power BI": r"\bpower ?bi\b", "Tableau": r"\btableau\b", "LLMs": r"\bllms?\b|large language model",
}
MIN_DESCRIPTION = 800  # shorter texts are previews, which would undercount every skill
HOURS_PER_YEAR = 2080
PAY_COLUMNS = ["CASE_STATUS", "JOB_TITLE", "WAGE_RATE_OF_PAY_FROM", "WAGE_UNIT_OF_PAY", "PW_WAGE_LEVEL"]


def role_of(title: str) -> str | None:
    return next((name for name, pattern in ROLES if re.search(pattern, title or "", re.I)), None)


def skill_shares(postings: list[tuple]) -> pd.DataFrame:
    """`postings` are (company id, title, description). One posting per company and title counts, so a job listed on several
    boards is not counted twice."""
    seen, rows = set(), []
    for company, title, description in postings:
        role, key = role_of(title), (company, (title or "").strip().lower())
        if role is None or key in seen or len(description or "") <= MIN_DESCRIPTION:
            continue
        seen.add(key)
        rows.append({"role": role, **{s: bool(re.search(p, description, re.I)) for s, p in SKILLS.items()}})
    if not rows:
        return pd.DataFrame(columns=["role", "postings", *SKILLS])
    groups = pd.DataFrame(rows).groupby("role")
    table = (groups[list(SKILLS)].mean() * 100).round(1)
    table.insert(0, "postings", groups.size())
    return table.reindex([name for name, _ in ROLES if name in table.index]).reset_index()


def pay_by_level(filings: pd.DataFrame) -> pd.DataFrame:
    """Certified filings whose title says data engineer; hourly pay is turned into a year of full-time hours, other units are
    left out."""
    f = filings[filings["CASE_STATUS"].eq("Certified") & filings["JOB_TITLE"].astype(str).str.contains("data engineer", case=False)]
    pay = pd.to_numeric(f["WAGE_RATE_OF_PAY_FROM"], errors="coerce")
    year = pay.where(f["WAGE_UNIT_OF_PAY"].eq("Year"), (pay * HOURS_PER_YEAR).where(f["WAGE_UNIT_OF_PAY"].eq("Hour")))
    f = f.assign(pay=year)
    groups = f[f["pay"].between(30_000, 900_000)].groupby("PW_WAGE_LEVEL")["pay"]
    return pd.DataFrame({"filings": groups.size(), "lower_quarter": groups.quantile(.25), "median": groups.median(),
                         "upper_quarter": groups.quantile(.75)}).round(0).astype(int).rename_axis("wage_level").reset_index()


def _read_filings(path: str) -> pd.DataFrame:
    if path.lower().endswith(".csv"):
        return pd.read_csv(path, usecols=PAY_COLUMNS)
    from openpyxl import load_workbook

    rows = load_workbook(path, read_only=True).worksheets[0].iter_rows(values_only=True)
    header = [str(h) for h in next(rows)]
    at = [header.index(c) for c in PAY_COLUMNS]
    title = header.index("JOB_TITLE")
    return pd.DataFrame([[r[i] for i in at] for r in rows if "data engineer" in str(r[title]).lower()], columns=PAY_COLUMNS)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("skills", "pay"):
        print(__doc__)
        return 2
    if argv[0] == "pay":
        table, out = pay_by_level(_read_filings(argv[1])), "data_engineer_pay_by_level.csv"
    else:
        from datetime import datetime

        from dotenv import load_dotenv

        load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"))
        from ..database import SessionLocal
        from ..models import JobPosting

        with SessionLocal() as db:
            postings = db.query(JobPosting.company_id, JobPosting.job_title, JobPosting.job_description).filter(
                JobPosting.first_seen_at >= datetime.fromisoformat(argv[1])).order_by(JobPosting.id).all()
        table, out = skill_shares(postings), "posting_skill_shares.csv"
    os.makedirs("exports", exist_ok=True)
    table.to_csv(os.path.join("exports", out), index=False)
    print(table.to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
