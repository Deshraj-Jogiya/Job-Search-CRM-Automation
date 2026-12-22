"""Finished prep examples for the public demo's fictional candidate (app/fixtures/demo_profile.json): written cards of every
kind, example lines, a story bank and a few logged interview questions, so a visitor sees the end result beside the rule-built
outlines. Every number is one of the fixture's own; tests/test_demo_seed.py checks that."""

from __future__ import annotations

from datetime import date, timedelta

from . import prep_content

# title fragment of the profile item -> the card, in the edit form's own format
CARD_FORMS = {
    "Sample Retail Group": {
        "short": "At Sample Retail Group I built the dbt models behind the weekly sales and inventory dashboards for 6 regional teams, "
                 "and a Python check that stopped bad vendor files before the warehouse.",
        "flow": "Vendors send CSV files\nA Python framework checks each file against its expected columns and types\nGood files load into "
                "the warehouse\ndbt models build the sales and inventory tables\nRegional teams read the dashboards",
        "decisions": "Why one shared model instead of one per region? :: The regions argued about numbers because each counted "
                     "differently. One definition ended that.\nWhy check files before loading? :: A bad row is cheap to reject at the "
                     "door and expensive to find in a dashboard.",
        "hardest": "Agreeing what counts as a sale. I walked each regional lead through the definitions before changing any numbers.",
        "numbers": "6 regional teams :: The teams that read the dashboards each week",
        "my_part": "I built the models and the validation framework.",
        "change": "Publish the definitions beside the dashboard from the first day.",
        "follow_ups": "How did you test the dbt models? :: Unique and not-null tests on the keys, and a row count compared with the source.\n"
                      "What happened to a rejected file? :: It went to a separate folder with the reason, and the vendor got a message.",
        "skills": "dbt :: Sales and inventory models\nPython :: Vendor file validation\nData modeling :: One definition of a sale",
        "careful": "Say the dashboards replaced spreadsheets, not that they raised sales",
    },
    "Streaming Clickstream Demo": {
        "short": "A learning project that counts simulated website clicks in moving time windows with Kafka and Spark. I built it to "
                 "understand when streaming is worth it over batch.",
        "flow": "A script produces simulated click events\nKafka keeps them in order per user\nSpark Structured Streaming groups them into "
                "time windows\nA watermark decides how long to wait for late events\nThe window totals are written out",
        "decisions": "Why key the topic by user? :: Kafka keeps order inside a partition only, so one user's clicks stay in order.\n"
                     "When is batch enough? :: When nobody acts on the number within the hour. Streaming costs more to run and to debug.",
        "hardest": "Late events. Without a watermark Spark keeps every window open and its memory grows. With one, very late clicks are dropped, "
                   "so I had to choose how late is too late.",
        "my_part": "Solo learning project.",
        "change": "Send late events to a side table instead of dropping them.",
        "follow_ups": "What does a watermark do? :: It tells Spark how long to wait for late data before it closes a window.\n"
                      "How do you avoid counting twice after a restart? :: Checkpoints remember the position, and the output replaces a window "
                      "instead of adding to it.",
        "skills": "Kafka :: Ordered click events\nSpark :: Windowed counts\nDocker :: Runs the whole demo locally",
        "careful": "The clicks are simulated, and it never ran in production",
    },
    "Open-source CSV Schema Validator": {
        "short": "A small Python library that checks a CSV file against a declared list of columns and types before it is loaded, so bad files "
                 "fail early with a clear message.",
        "flow": "You declare the columns, types and required fields\nThe library reads the file in chunks\nEach column is checked\nThe report "
                "lists every problem with its row",
        "decisions": "Why report every problem at once? :: A vendor who fixes one error at a time sends the file again and again.\n"
                     "Why not a bigger framework? :: For one file check, a small library has less to install and learn.",
        "hardest": "Dates. The same text can be day first or month first, so the schema must say which. The library never guesses.",
        "my_part": "Solo project, published as an example.",
        "change": "Add a command that suggests a schema from a good file.",
        "follow_ups": "How do you handle a file larger than memory? :: Read it in chunks and keep only the problems found.",
        "skills": "Python :: The library and its tests\npandas :: Chunked reading and column checks",
        "careful": "It is an example project, not a widely used package",
    },
    "AWS Certified Data Analytics": {
        "short": "An AWS certificate on building data pipelines with its services. I took it to choose between services for a reason, "
                 "not by habit.",
        "covered": "Collecting data in batches and streams\nStorage formats and partitioning on S3\nGlue, Redshift and Athena\nAccess and encryption",
        "concepts": "Columnar formats: a query reads only the columns it needs\nPartitioning: files are split by a column such as date, so a "
                    "query skips the rest\nLeast privilege: each job may touch only the data it needs",
        "applied": "The ingestion pipelines at Fictional Analytics Co use the same pattern: files in S3, checks before publish, reporting in Redshift.",
        "follow_ups": "Athena or Redshift? :: Athena for occasional queries on S3 files. Redshift for many repeated queries that must be fast.",
        "careful": "This is a sample entry for the demo",
    },
}

EXAMPLES = {
    "messy-data": "At Sample Retail Group I wrote a Python framework that checks vendor CSV files before they enter the warehouse.",
    "data-quality": "At Fictional Analytics Co my schema checks and freshness alerts catch upstream breakages before analysts see them.",
    "slow-query": "I moved the nightly reporting from a full rebuild to an incremental model. It went from 4 hours to 45 minutes.",
    "schema-change": "A vendor renamed a column and dashboards went blank. I added a schema check that stops the load and alerts the team.",
    "orchestration": "Airflow runs my ingestion from 12 upstream sources, about 500GB a day.",
    "kafka-basics": "In my clickstream demo, Kafka keeps each user's clicks in order by using the user as the key.",
    "watermarks": "In the clickstream demo a watermark decides how long Spark waits for late clicks before it closes a window.",
    "batch-vs-streaming": "Batch for nightly reporting at work. Streaming in my clickstream demo, built to learn when it is worth the cost.",
    "etl-vs-elt": "Vendor files are checked before loading, and dbt transforms the data inside the warehouse. That second part is ELT.",
}

STORY_BANK = [
    {"competency": "Delivering results", "amazon_principle": "Deliver Results", "story": "I cut the nightly batch from 4 hours to 45 minutes.",
     "situation": "Nightly reporting often finished after the business day had started.",
     "action": "I rebuilt the full-refresh models as incremental models and kept a weekly full rebuild as a safety net.",
     "result": "Runtime fell from 4 hours to 45 minutes, and reports were ready in the morning.",
     "follow_ups": [{"q": "What could go wrong with an incremental model?", "a": "Late rows are missed. I re-read a short overlap window each night."},
                    {"q": "Why keep the weekly rebuild?", "a": "It corrects anything the incremental logic missed."},
                    {"q": "What would you do differently?", "a": "Measure which models were slow first. A few of them caused most of the time."}]},
    {"competency": "Dive deep", "amazon_principle": "Dive Deep", "story": "I found why dashboards were silently blank.",
     "situation": "A vendor renamed a column without notice, and nothing failed.",
     "action": "I traced the blank values back to the load, then added schema and freshness checks that stop it and alert the team.",
     "result": "Later upstream changes were caught at the load, before any dashboard.",
     "follow_ups": [{"q": "Why did nothing fail before?", "a": "The load treated a missing column as empty. Silence was the real bug."},
                    {"q": "Who gets the alert?", "a": "The team that owns the source, and us."},
                    {"q": "How do you avoid too many alerts?", "a": "Only checks that would make a report wrong can stop a load."}]},
    {"competency": "Working through a disagreement", "amazon_principle": "Earn Trust", "story": "I gave six regional teams one version of sales.",
     "situation": "Six regional teams each had their own spreadsheet, and the numbers did not match.",
     "action": "I asked each lead how they counted a sale, wrote one definition with them, and built shared dbt models on it.",
     "result": "One weekly dashboard replaced the six spreadsheets.",
     "follow_ups": [{"q": "What if a lead did not agree?", "a": "I showed both numbers side by side with the rows behind the difference."},
                    {"q": "How did you win trust?", "a": "I changed nobody's number before they had seen why."},
                    {"q": "What was hardest?", "a": "Listening first. The differences had reasons."}]},
]


def cards(profile: dict) -> list[dict]:
    out = []
    for item in prep_content.profile_items(profile):
        form = next((f for name, f in CARD_FORMS.items() if name in item["title"]), None)
        if form:
            out.append(prep_content.card_from_form(item["key"], form, prep_content.fingerprint_for(profile, item["key"])))
    return out


def question_log(today: date) -> list[dict]:
    return [prep_content.new_log_entry(company, q, went, note, (today - timedelta(days=days)).isoformat())
            for company, q, went, note, days in (
                ("Larkspur Analytics", "How do you handle late events in a stream?", 1, "I described batch. Say watermark first.", 9),
                ("Fernway Energy", "Explain a star schema.", 3, "Drew facts and dimensions, and they moved on.", 6),
                ("Fernway Energy", "How would you backfill a year of data?", 2, "Forgot to say the job must be safe to run twice.", 6))]
