# Findings

Measured and tested results from this repository. Every number below comes from a tracked file in the repository, named under each
finding.

## What does LLM tailoring cost per application on a live deployment?

**How it was tested:** every LLM call the app makes is written to the `llm_usage_logs` table with its token counts and cost; the
totals below were read from the live personal deployment on 2026-09-15 (the dashboard's "Real LLM Cost" card shows the running total).

| Measure | Value |
|---|---|
| Total LLM cost | $2.72 |
| LLM calls | 82 |
| Applications | 32 |
| Average per application | about $0.085 |
| Model | Claude Sonnet 4.6 (the code default) |

**Decision:** Claude stays the default for tailoring and the fabrication checks, and the whole system also runs for $0 on Gemini's
free tier or a local Ollama model (`LLM_PROVIDER`). A daily spend cap (`daily_llm_spend_cap_usd`) is checked before every metered call.

**Skills shown:** LLM cost logging per call, provider-agnostic LLM layer (Anthropic, Gemini, Ollama), FastAPI dashboard, SQLAlchemy.

**Source:** `README.md` ("Running cost"), `app/services/llm/`, `app/models.py` (`LlmUsageLog`).

## Can an AI fit score inflate a job of the wrong type?

**How it was tested:** `tests/test_fit_service.py` scores a Data Analyst posting against a software-engineer profile while the AI
match score is mocked at 88. The rule-based fit (`app/services/fit_service.py`: 60% skill overlap, 20% role type, 20% years asked
for) detects that the posting's role type is not one the profile targets or has held.

| Measure | Value |
|---|---|
| AI score before the cap | 88 |
| Score stored and used | 40 (`ROLE_MISMATCH_CAP`) |
| Cap applied | before fast-track, auto-tailor or autofill read the score |
| Tailoring afterwards | does not lift the cap (`test_tailoring_does_not_lift_the_cap`) |

**Decision:** every posting shows the rule-based fit next to the AI score, each requirement with where it appears in the profile,
and a job of the wrong type cannot score above 40 under either.

**Skills shown:** rule-based scoring, pytest with mocked LLM calls, SQLAlchemy, explainable scoring.

**Source:** `tests/test_fit_service.py` (`test_an_inflated_ai_score_is_capped_before_anything_reads_it`), `app/services/fit_service.py`
(module docstring, item 2).

## Does the anti-fabrication safeguard catch invented content?

**How it was tested:** an adversarial audit of the tailoring safeguard (`tests/test_tailoring_adversarial.py`, 11 tests): technologies
absent from the profile, renamed companies or shifted dates, invented metrics inside bullet text, invented employer names in bullet
text, and invented degrees or certificates.

| Scenario | Result |
|---|---|
| Technology absent from the profile | caught (`_find_unsupported_keywords`) |
| Renamed company or shifted dates | gap found and fixed (`_verify_structural_fidelity`) |
| Invented metric inside a bullet | gap found and fixed (`check_bullet_fabrication`) |
| Invented employer name inside a bullet | gap found and fixed (same check) |
| Invented degree or certificate | not possible: those sections are copied from the profile with no LLM pass |

**Decision:** tailored output is checked by plain code against the master profile before it can go out
(`docs/decisions/0002-non-llm-fabrication-guardrail.md`); the bullet check is an LLM judgement and is documented as imperfect.

**Skills shown:** adversarial testing, pytest, mechanical guardrails around LLM output.

**Source:** `tests/test_tailoring_adversarial.py` (findings 1-4 in its docstring), `docs/decisions/0002-non-llm-fabrication-guardrail.md`.

## How much H-1B history does exact-name matching miss?

**How it was tested.** `python -m app.ingest.match_report data/raw/uscis/h1b_hub_fy2024_2026.csv` reruns the sponsor loader's
name matching, read-only, for the 2,429 tracked employers against the 95,735 employers in the USCIS H-1B Employer Data Hub file
(FY2024-2026). For each employer it records which step first linked it, and how many approvals came from filings other than the
one under its exact normalized name.

| Matching step | Employers | H-1B approvals | Approvals beyond the exact name |
|---|---|---|---|
| Exact name | 798 | 142,293 | 0 |
| Exact name plus legal entities | 27 | 18,522 | 16,849 |
| Legal entities only | 68 | 36,931 | 36,931 |
| Hand-checked alias | 30 | 62,250 | 61,846 |
| Spaces ignored | 14 | 453 | 453 |
| Doing business as | 51 | 948 | 948 |

**What it shows.** 988 employers were matched. Exact-name matching alone would have found 825 of them and missed 163 (16.5%), and
it would have missed 117,027 of the 261,397 approvals (44.77%), because large employers file under legal entities and older names.
The 30 hand-checked aliases are few, but they carry 61,846 approvals between them.

**Decision.** The loader keeps every step. The looser steps (spaces ignored, "doing business as") accept a match only when exactly
one employer in the file fits, so an ambiguous name stays unmatched rather than borrowing another company's record.

**Source.** `exports/sponsor_match_steps.csv` (written by `app/ingest/match_report.py`), `app/ingest/sponsor_name_aliases.json`,
`tests/test_match_report.py`.

## Which skills do data job postings ask for, by role?

**How it was tested.** `python -m app.ingest.market_report skills 2026-10-01` counts, for every tracked posting first seen from
October 1 to December 22, 2026 with a full description, whether the text names each of 15 skills. A job listed on several boards
counts once (same company and title), which leaves 1,438 postings.

| Skill | Data Engineer (358) | Data Analyst / BI (426) | Data Scientist (183) | ML / AI Engineer (471) |
|---|---|---|---|---|
| SQL | 84.1% | 81.5% | 71.0% | 17.0% |
| Python | 73.2% | 50.0% | 89.1% | 79.2% |
| Data quality | 57.5% | 46.5% | 15.3% | 6.2% |
| AWS | 45.3% | 15.3% | 25.7% | 34.2% |
| Spark | 41.6% | 7.3% | 18.6% | 14.9% |
| Azure | 34.4% | 14.8% | 10.9% | 23.4% |
| Databricks | 33.8% | 12.2% | 9.3% | 8.5% |
| Snowflake | 30.4% | 23.0% | 10.9% | 4.5% |
| Airflow | 26.0% | 7.3% | 4.4% | 7.2% |
| dbt | 19.6% | 20.2% | 4.9% | 1.9% |
| LLMs | 10.1% | 7.0% | 23.5% | 65.0% |

**What it shows.** After SQL and Python, the thing data engineer postings name most is data quality (57.5%), ahead of every cloud,
Spark, Databricks and Snowflake. Only 6.2% of ML and AI engineer postings name it, although 65.0% of them name LLMs.

**Limits.** The postings are the ones this app collected for its own search terms, not a random sample of the market, and a
mention is not always a requirement.

**Decision.** The resume check (`app/services/resume_ats.py`) treats data quality as a required term in its own right, not as part of
ETL, so a posting that names it needs a bullet that shows it.

**Source.** `exports/posting_skill_shares.csv` (written by `app/ingest/market_report.py`), `tests/test_market_report.py`.

## How far apart is pay for the same data engineer title?

**How it was tested.** `python -m app.ingest.market_report pay <file>` reads the Labor Department's H-1B wage filings for fiscal
year 2026 through the third quarter (1,032,735 rows), keeps certified filings whose title says data engineer, and groups the
base pay offered by the wage level on the filing (I is entry, IV is fully experienced). 7,426 filings carry a level.

| Wage level | Filings | Lower quarter | Median base pay | Upper quarter |
|---|---|---|---|---|
| I | 1,057 | $84,000 | $96,179 | $125,000 |
| II | 3,440 | $97,000 | $112,923 | $130,853 |
| III | 1,549 | $122,866 | $140,000 | $162,925 |
| IV | 1,380 | $149,146 | $165,681 | $199,999 |

**What it shows.** The median at level IV is $69,502 above level I. The largest step is from II to III ($27,077), and a quarter of
level I filings pay $125,000 or more, above the level II median.

**Limits.** These are employers that filed for H-1B workers, base pay only, and places and employers differ between levels.

**Source.** `exports/data_engineer_pay_by_level.csv` (written by `app/ingest/market_report.py`), `tests/test_market_report.py`.
