"""
First drafts for the general interview prep, for any profile: a deep-dive card, and the profile line closest to a
common question.

Nothing here is saved. A drafted card fills the edit form, and only the candidate's own Save keeps it, because a card is
what someone will say aloud about their own work. Two paths:
- With an AI provider (and today's spend under the cap) the model writes the parts the profile supports. Numbers that
  are not in the profile are sent back once, and any that remain are listed. The model is told to leave blank what a
  profile cannot answer (how a number was measured, the hardest problem), never to guess it.
- Without one, the rule-built outline is laid into the form: the profile's own lines, numbers and tools, with the
  likely follow-up questions to answer.
"""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from . import llm_usage_service, prep_content, tailoring_service
from .llm import get_llm_provider, llm_available, parse_json_response

RULES_NOTE = ("Filled in from your profile by rules: its lines, numbers and tools, with the questions they usually lead to. "
              "Answer the questions and add what only you know, then save.")
AI_NOTE = "Drafted by the AI from this profile item only. Read every line, fill in what it left blank, then save."
FAILED_NOTE = "The AI draft did not work this time, so this is the outline built from your profile."


def _rule_form(profile: dict, entry: dict) -> dict:
    card = prep_content.outline_card(profile, entry)
    bullets = card.get("bullets") or []
    for s in card.get("skills") or []:
        s["where"] = next((b for b in bullets if prep_content.resume_ats.has_term(b, s["skill"])), "")
    return prep_content.card_to_form(card)


def _ask(entry: dict, correction: str = "") -> dict:
    guide = prep_content.deep_dive_guide()
    layers = guide["cert_layers"] if entry["kind"] == "certification" else guide["layers"]
    shape = {l["field"]: l["prompt"] for l in layers}
    raw = get_llm_provider().complete_json(
        system="You prepare a candidate to talk about their own work. You return only raw JSON.",
        prompt=(
            f"Write interview notes for ONE item of a candidate's profile.\n\nThe item:\n{json.dumps(entry['item'], indent=2, ensure_ascii=False)}"
            f"\n\nReturn a JSON object with exactly these keys. Every value is one string; where a key asks for one entry "
            f"per line, separate entries with a newline, and write two-part entries as 'left :: right':\n"
            f"{json.dumps(shape, indent=2, ensure_ascii=False)}\n\n"
            "Rules: use only what the item says. General facts about a tool are fine in decisions and follow_ups. Never "
            "invent an event, a cause, a team, a tool, a number, or how a number was measured. When the item does not say "
            "it, leave the value (or the right side after ::) empty, so the candidate fills it in. First person, short "
            "sentences, plain words a non-native speaker says easily." + correction
        ),
        temperature=0.3, max_tokens=3500,
    )
    data = parse_json_response(raw)
    fields = (*prep_content.CARD_TEXT_FIELDS, *prep_content.CARD_LINE_FIELDS, *prep_content.CARD_PAIR_FIELDS)
    return {f: "\n".join(map(str, v)) if isinstance(v := data.get(f), list) else str(v or "") for f in fields}


def draft_card(db: Session, profile: dict, key: str) -> tuple[dict, str] | None:
    """(form values for the edit page, a note saying where they came from), or None when the item is gone."""
    entry = next((e for e in prep_content.profile_items(profile) if e["key"] == key), None)
    if entry is None:
        return None
    if not llm_available() or llm_usage_service.spend_cap_exceeded(db):
        return _rule_form(profile, entry), RULES_NOTE
    facts = json.dumps(profile, ensure_ascii=False)

    def stray(form: dict) -> list[str]:
        return tailoring_service.unsupported_numbers("\n".join(form.values()), facts)

    try:
        form = _ask(entry)
        if stray(form):
            form = _ask(entry, f" Your last draft used numbers the profile does not contain: {', '.join(stray(form))}. Leave them out.")
    except Exception:
        return _rule_form(profile, entry), FAILED_NOTE
    left = stray(form)
    return form, AI_NOTE + (f" Check these numbers, they are not in your profile: {', '.join(left)}." if left else "")


# Tags too broad to point at one line of a profile.
_BROAD_TAGS = {"sql", "python", "machine learning", "data analysis", "statistics", "cloud", "database", "performance",
               "data pipelines", "real-time", "predictive modeling", "aws"}


def suggest_example(profile: dict, question: dict) -> dict | None:
    """The profile line closest to a bank question, by the question's own tags: {"text", "where"}. Repeats the profile's
    words and nothing else; None when no line names one of the tags."""
    tags = [t for t in question.get("tags") or [] if t.lower() not in _BROAD_TAGS]
    best = None
    for entry in prep_content.profile_items(profile):
        if entry["kind"] == "certification":
            continue
        for b in entry["item"].get("bullets") or []:
            text = b if isinstance(b, str) else b.get("text", "")
            hits = sum(prep_content.resume_ats.has_term(text, t) for t in tags)
            if hits and (best is None or hits > best[0]):
                best = (hits, {"text": text, "where": entry["title"]})
    return best[1] if best else None

