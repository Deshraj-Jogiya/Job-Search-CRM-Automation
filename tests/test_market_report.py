import pandas as pd

from app.ingest.market_report import pay_by_level, role_of, skill_shares

LONG = " Build and run pipelines for the analytics team." * 30


def test_roles_come_from_the_title():
    assert role_of("Senior Data Engineer") == "Data Engineer"
    assert role_of("Analytics Engineer") == "Data Analyst / BI"
    assert role_of("AI Engineer") == "ML / AI Engineer"
    assert role_of("Retail Associate") is None


def test_shares_count_each_company_and_title_once_and_skip_previews():
    table = skill_shares([
        (1, "Data Engineer", "SQL and data quality." + LONG),
        (1, "data engineer ", "SQL and data quality." + LONG),  # the same job on another board
        (2, "Data Engineer", "SQL and PySpark." + LONG),
        (3, "Data Engineer", "SQL"),  # a preview
        (4, "Retail Associate", "SQL" + LONG),
    ]).set_index("role")
    row = table.loc["Data Engineer"]
    assert (row["postings"], row["SQL"], row["Data quality"], row["Spark"]) == (2, 100.0, 50.0, 50.0)
    assert list(table.index) == ["Data Engineer"]


def test_skill_names_match_whole_words():
    row = skill_shares([(1, "Data Engineer", "MySQLite and sparkling water." + LONG)]).iloc[0]
    assert row["SQL"] == 0 and row["Spark"] == 0


def test_no_postings_gives_an_empty_table():
    assert skill_shares([]).empty


def test_pay_keeps_certified_data_engineers_and_annualises_hourly_pay():
    rows = [("Certified", "Data Engineer", 100000, "Year", "I"), ("Certified", "Sr. DATA ENGINEER", 50, "Hour", "I"),
            ("Withdrawn", "Data Engineer", 900000, "Year", "I"), ("Certified", "Data Analyst", 1, "Year", "I"),
            ("Certified", "Data Engineer", 8000, "Month", "I"), ("Certified", "Data Engineer", 160000, "Year", "IV")]
    table = pay_by_level(pd.DataFrame(rows, columns=["CASE_STATUS", "JOB_TITLE", "WAGE_RATE_OF_PAY_FROM", "WAGE_UNIT_OF_PAY",
                                                      "PW_WAGE_LEVEL"])).set_index("wage_level")
    assert (table.loc["I", "filings"], table.loc["I", "median"]) == (2, 102000)
    assert (table.loc["IV", "filings"], table.loc["IV", "median"]) == (1, 160000)
