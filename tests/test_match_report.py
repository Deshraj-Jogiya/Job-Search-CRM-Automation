from app.ingest.match_report import match_step, step_table
from app.ingest.sponsors import _index


def bucket(approvals):
    return {"approvals": approvals, "denials": 0, "last_fiscal_year": 2025}


AGG = {
    "acme analytics": bucket(10),
    "acme analytics services": bucket(5),
    "beta labs group": bucket(7),
    "gammaworks": bucket(3),
    "delta holdings dba deltaco": bucket(2),
    "epsilon services": bucket(40),
}
ALIASES = {"epsilon": ["epsilon services"]}


def test_each_matching_step_is_named():
    index = _index(AGG)
    assert match_step("acme analytics", index, ALIASES)[0] == "Exact name plus legal entities"
    assert match_step("beta labs", index, ALIASES)[0] == "Legal entities only"
    assert match_step("gamma works", index, ALIASES)[0] == "Spaces ignored"
    assert match_step("deltaco", index, ALIASES)[0] == "Doing business as"
    assert match_step("epsilon", index, ALIASES)[0] == "Hand-checked alias"
    assert match_step("zeta", index, ALIASES) == (None, [])


def test_step_table_counts_approvals_beyond_the_exact_key():
    table = step_table(["acme analytics", "beta labs", "zeta"], AGG, ALIASES).set_index("step")
    assert table.loc["Exact name plus legal entities", "approvals"] == 15
    assert table.loc["Exact name plus legal entities", "approvals_beyond_exact_key"] == 5
    assert table.loc["Legal entities only", "companies"] == 1
    assert table["companies"].sum() == 2
