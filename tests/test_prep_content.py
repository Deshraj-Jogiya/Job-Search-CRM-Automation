"""The static interview-prep content (app/prep_content/) is shipped to every instance and shown as worked examples,
so every example must actually run and give the stated answer, every SQL query must return the stated rows, and the
question bank must be well formed. A wrong worked example would teach the wrong thing."""

import json
import sqlite3

import pytest

from app.services import prep_content


CODING = prep_content.coding_practice()
BANK = prep_content.question_bank()


def _plain(value):
    return json.loads(json.dumps(value))


@pytest.mark.parametrize("pattern", CODING["patterns"], ids=lambda p: p["id"])
def test_worked_example_runs_and_gives_the_stated_answer(pattern):
    worked = pattern["worked"]
    code = "\n".join(line["code"] for line in worked["lines"])
    namespace: dict = {}
    exec(worked["check"].get("setup", ""), namespace)  # noqa: S102 - our own shipped content
    exec(code, namespace)  # noqa: S102
    assert _plain(eval(worked["check"]["call"], namespace)) == worked["check"]["expect"]  # noqa: S307


@pytest.mark.parametrize("pattern", CODING["patterns"], ids=lambda p: p["id"])
def test_every_step_label_is_used_and_in_range(pattern):
    worked = pattern["worked"]
    used = {line["step"] for line in worked["lines"]} - {0}
    assert used == set(range(1, len(worked["steps"]) + 1))


@pytest.mark.parametrize("pattern", [p for p in CODING["patterns"] if p.get("sql")], ids=lambda p: p["id"])
def test_sql_example_returns_the_stated_rows(pattern):
    conn = sqlite3.connect(":memory:")
    for statement in pattern["sql"]["setup"]:
        conn.execute(statement)
    rows = [list(r) for r in conn.execute(pattern["sql"]["query"]).fetchall()]
    assert rows == pattern["sql"]["expect"]


def test_problem_links_are_well_formed_and_unique_per_pattern():
    for pattern in CODING["patterns"]:
        slugs = [p["slug"] for p in pattern["problems"]]
        assert len(slugs) == len(set(slugs))
        for p in pattern["problems"]:
            if p.get("url") is None:  # an in-page problem, solved and checked on the page
                assert p["level"] == "Practice" and p.get("checks")
            else:
                assert p["url"] == f"https://leetcode.com/problems/{p['slug']}/"
                assert p["level"] in ("Easy", "Medium", "Hard")
            assert p["statement"]


def test_question_bank_ids_unique_and_every_entry_complete():
    ids = [q["id"] for s in BANK["sections"] for q in s["questions"]]
    assert len(ids) == len(set(ids))
    for section in BANK["sections"]:
        assert section["kind"] in ("process", "concept", "difference")
        for q in section["questions"]:
            assert q["q"].strip()
            if section["kind"] == "process":
                assert len(q["steps"]) >= 3
            elif section["kind"] == "concept":
                assert q["definition"] and q["picture"] and q["how"] and q["use_when"] and q["trade_offs"]
            else:
                assert q["columns"] and q["rows"] and q["rule"]
                assert all(len(row) == len(q["columns"]) + 1 for row in q["rows"])
            for f in q.get("follow_ups", []):
                assert f["q"].strip() and f["a"].strip()


def test_card_keys_are_stable_and_distinct():
    keys = prep_content.all_card_keys()
    assert len(keys) == len(set(keys))
    assert "qb:messy-data" in keys and "code:two-sum" in keys


def test_every_question_is_tagged_and_ai_postings_in_plain_words_still_match():
    for q in prep_content.all_questions():
        assert q.get("tags"), q["id"]
    jd = "Build LLM-powered applications and agents, and design evaluation frameworks for them."
    ids = {q["id"] for q in prep_content.questions_for_posting(jd)}
    assert {"agents", "benchmarking", "rag"} <= ids


def test_a_posting_in_business_words_still_finds_its_questions():
    jd = ("You will build data pipelines in Databricks, support business intelligence and data governance, "
          "and help the team adopt MLOps practices.")
    ids = [q["id"] for q in prep_content.questions_for_posting(jd)]
    assert {"debug-pipeline", "data-quality", "model-monitoring"} & set(ids)
    assert len(ids) == 8


@pytest.mark.parametrize("pattern", CODING["patterns"], ids=lambda p: p["id"])
def test_walkthrough_examples_pass_on_brute_force_and_final_code(pattern):
    """The walkthrough teaches brute force first, then the pattern: both versions must give every example's answer."""
    walk = pattern["walkthrough"]
    assert walk["examples"][0]["call"] == pattern["worked"]["check"]["call"]
    assert len(walk["examples"]) >= 2 and walk["by_hand"] and walk["restate"] and walk["insight"] and walk["brute"]["cost"]
    setup = pattern["worked"]["check"].get("setup", "")
    final = "\n".join(line["code"] for line in pattern["worked"]["lines"])
    brute = "\n".join(walk["brute"]["lines"])
    for code in (final, brute):
        for example in walk["examples"]:
            namespace: dict = {}
            exec(setup, namespace)  # noqa: S102 - our own shipped content
            exec(code, namespace)  # noqa: S102
            assert _plain(eval(example["call"], namespace)) == example["expect"], example["call"]  # noqa: S307


def test_every_practice_problem_has_two_hints_and_a_link_or_an_in_page_check():
    for pattern in CODING["patterns"]:
        assert pattern["problems"], pattern["id"]
        for problem in pattern["problems"]:
            assert len(problem.get("hints", [])) == 2, problem["slug"]
            assert problem.get("url") or (problem.get("checks") and problem.get("solution") and problem.get("starter")), problem["slug"]


@pytest.mark.parametrize("problem", [q for p in CODING["patterns"] for q in p["problems"] if q.get("checks")],
                         ids=lambda q: q["slug"])
def test_in_page_problem_solution_passes_its_checks(problem):
    for check in problem["checks"]:
        namespace: dict = {}
        exec("import io\n" + "\n".join(problem["solution"]), namespace)  # noqa: S102
        assert _plain(eval(check["call"], namespace)) == check["expect"], check["call"]  # noqa: S307


@pytest.mark.parametrize("pattern", [p for p in CODING["patterns"] if p.get("sql")], ids=lambda p: p["id"])
def test_sql_editor_second_dataset_runs_and_changes_the_answer(pattern):
    """The second set of rows is what catches a query that only fits the rows on screen, so it must change the result."""
    sql = pattern["sql"]
    assert sql["task"] and len(sql["steps"]) >= 2
    results = []
    for setup in (sql["setup"], sql["setup"] + sql["extra"]):
        conn = sqlite3.connect(":memory:")
        for statement in setup:
            conn.execute(statement)
        results.append(conn.execute(sql["query"]).fetchall())
    assert results[1] and results[0] != results[1]


@pytest.mark.parametrize("pattern", CODING["patterns"], ids=lambda p: p["id"])
def test_editor_job_starts_at_the_first_function_and_carries_the_examples(pattern):
    job = prep_content.editor_job(pattern)
    assert job["signature"].splitlines()[-1].startswith("def ")
    assert len(job["comments"]) == len(pattern["worked"]["steps"]) and len(job["checks"]) >= 2
    assert (prep_content.sql_job(pattern) is None) == (not pattern.get("sql"))
