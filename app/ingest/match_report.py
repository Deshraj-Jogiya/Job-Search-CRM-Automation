"""How much does each step of the employer-name matching add? Re-runs the USCIS matching (`_file_keys_for`) for every tracked
company, read-only, and records which step first linked it: the exact normalized name, the company's own legal entities, a
hand-checked alias, the same name with spaces ignored, or a single "doing business as" filing. Writes
exports/sponsor_match_steps.csv with companies and H-1B approvals per step (no company names).

    python -m app.ingest.match_report data/raw/uscis/h1b_hub_fy2024_2026.csv
"""
import os
import sys

import pandas as pd
from dotenv import load_dotenv

# DATABASE_URL must be set before the sponsors module imports the database engine.
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"))

from .sponsors import (_aggregate_uscis_rows, _file_keys_for, _index, _load_aliases,
                       _USCIS_CONTINUING_APPROVAL_ALIASES, _USCIS_CONTINUING_DENIAL_ALIASES, _USCIS_EMPLOYER_ALIASES,
                       _USCIS_FY_ALIASES, _USCIS_INITIAL_APPROVAL_ALIASES, _USCIS_INITIAL_DENIAL_ALIASES)
from .column_utils import resolve_column

STEPS = ["Exact name", "Exact name plus legal entities", "Legal entities only", "Hand-checked alias", "Spaces ignored",
         "Doing business as"]


def match_step(name: str, index: dict, aliases: dict) -> tuple[str | None, list[str]]:
    """The step that linked `name` to the file, and the file keys it linked (None, [] when unmatched)."""
    keys = _file_keys_for(name, index, aliases)
    if not keys:
        return None, []
    if any(k in aliases.get(name, []) for k in keys):
        return "Hand-checked alias", keys
    if name in keys:
        return ("Exact name" if len(keys) == 1 else "Exact name plus legal entities"), keys
    if all(k.startswith(name + " ") for k in keys):
        return "Legal entities only", keys
    if " dba " in keys[0]:
        return "Doing business as", keys
    return "Spaces ignored", keys


def step_table(names: list[str], aggregated: dict, aliases: dict) -> pd.DataFrame:
    index = _index(aggregated)
    rows = {s: {"companies": 0, "approvals": 0, "approvals_beyond_exact_key": 0} for s in STEPS}
    for name in names:
        step, keys = match_step(name, index, aliases)
        if not step:
            continue
        total = sum(aggregated[k]["approvals"] for k in keys)
        exact = aggregated[name]["approvals"] if name in keys else 0
        rows[step]["companies"] += 1
        rows[step]["approvals"] += total
        rows[step]["approvals_beyond_exact_key"] += total - exact
    return pd.DataFrame([{"step": s, **v} for s, v in rows.items()])


def main(csv_path: str) -> None:
    from ..database import SessionLocal
    from ..models import Company

    df = pd.read_csv(csv_path, dtype=str)
    columns = {k: resolve_column(df.columns, a) for k, a in {
        "employer": _USCIS_EMPLOYER_ALIASES, "fiscal_year": _USCIS_FY_ALIASES,
        "initial_approval": _USCIS_INITIAL_APPROVAL_ALIASES, "initial_denial": _USCIS_INITIAL_DENIAL_ALIASES,
        "continuing_approval": _USCIS_CONTINUING_APPROVAL_ALIASES, "continuing_denial": _USCIS_CONTINUING_DENIAL_ALIASES}.items()}
    aggregated = _aggregate_uscis_rows(df, columns)
    db = SessionLocal()
    try:
        names = [n for (n,) in db.query(Company.normalized_name).all() if n]
    finally:
        db.close()
    table = step_table(names, aggregated, _load_aliases())
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "exports",
                       "sponsor_match_steps.csv")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    table.to_csv(out, index=False)
    print(f"{len(names)} tracked companies, {len(aggregated)} employers in the file")
    print(table.to_string(index=False))


if __name__ == "__main__":
    main(sys.argv[1])
