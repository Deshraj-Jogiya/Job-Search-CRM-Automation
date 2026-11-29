"""
Resume/cover-letter tailoring. Unlike a naive single-shot LLM tailoring
pass with a hardcoded/faked confidence score, this runs a genuine
tailor -> verify -> refine loop against experience AND projects
together and reports whatever score the LAST verify pass actually
produced, capped at max_refine_passes so a stubborn JD can't loop
forever.

Project selection is config-driven per variant (see resume_rules.py's
C6, config/resume_rules.yaml's projects_by_variant) -- this REPLACED an
earlier relevance-driven "whichever of the candidate's real projects
best fit this JD, up to 3" selection. The LLM still rewrites bullets
for whichever projects are selected; it no longer chooses WHICH
projects those are.

Cover letter scoring is a separate, independent LLM pass -- it is not
derived from the resume's ATS score, since a resume can be a strong
keyword match while the letter itself is weak, or vice versa.
"""

import json
import os
import re

from sqlalchemy.orm import Session

from ..models import JobApplication, ProfileVariant, SearchKeyword, TailoredDocument
from .activity_logger import log_activity, log_exception
from .llm import get_llm_provider, llm_available, parse_json_response
from .matching_service import MatchingServiceError, get_profile_content_for_application
from . import company_research_service, cover_letter_service, demo_usage_service, fit_service, resume_ats, resume_rules
from .scoring_service import recompute_score_breakdown

TARGET_ATS_SCORE = 90
MAX_REFINE_PASSES = 2

# Hard, mechanical cap on how many projects can land in a tailored
# resume -- the LLM is told to select by relevance, not by count, but
# this still bounds real-world resume length regardless of what it
# returns. Enforced in code, not just prompt wording. Lowered 6 -> 4
# -> 3 (2026-08-29): a real generation at 6 projects + full experience
# bullets rendered to 4 physical pages, 4 projects still overflowed to
# 3 pages by about half a page even after aggressive PDF density
# tightening. 3 matches the user's own real reference resume (7
# experience roles + 3 projects, confirmed to fit cleanly in 2 pages
# with the same bullet density this pipeline already produces) --
# genuinely the number that fits, not an arbitrary round number.
_MAX_TAILORED_PROJECTS = 3

# Tools genuinely interchangeable at a skill level, within a single
# narrow category -- e.g. real hands-on Tableau experience is honest
# evidence of BI/data-visualization capability even when a JD names
# Power BI specifically. Used both to soften the tailoring prompts'
# stance on naming a JD's specific tool and, mechanically, in
# _find_unsupported_keywords() below so the fabrication check doesn't
# flag an honest "I used the equivalent tool" claim as fabrication.
# Deliberately narrow and hand-curated (not an LLM judgment call) --
# only tools that are truly substitutable day-to-day are grouped
# together, never whole platforms/ecosystems (e.g. AWS vs. GCP stays
# ungrouped -- genuinely different, non-transferable operational depth).
_TOOL_EQUIVALENCE_GROUPS = [
    {"tableau", "power bi", "powerbi", "looker", "qlik", "qlikview", "metabase"},
    {"airflow", "apache airflow", "prefect", "dagster", "luigi"},
    {"kafka", "apache kafka", "kinesis", "aws kinesis", "pub/sub", "pubsub", "rabbitmq"},
    {"github actions", "gitlab ci", "jenkins", "circleci", "travis ci", "azure devops"},
    {"kubernetes", "amazon ecs", "ecs", "docker swarm", "nomad"},
    # Statistical/experimentation methods -- a real, confirmed false
    # positive (2026-08-27): a JD's own generic "A/B testing, hypothesis
    # testing" phrasing got flagged as unsupported even though the real
    # profile documents Kolmogorov-Smirnov tests and Population Stability
    # Index work -- a KS-test IS a hypothesis test, just named more
    # specifically than the JD's own vocabulary. Same underlying
    # statistical skill, different name.
    {"hypothesis testing", "a/b testing", "ab testing", "kolmogorov-smirnov", "ks-test", "ks test",
     "chi-square test", "t-test", "z-test", "statistical significance testing", "population stability index"},
]

# Generic document-writing/presentation tools -- deliberately NOT in
# _TOOL_EQUIVALENCE_GROUPS above, which still requires the profile to
# name SOME tool in the group. These don't even clear that bar: a real
# accomplishment bullet ("presented findings to stakeholders", "wrote
# the quarterly report") routinely never names a word processor or
# slide tool by brand at all, so requiring one to appear anywhere in
# the profile text was still flagging an honest claim. The candidate
# flagged this directly: writing up or presenting real work implies
# using SOME tool in this category, full stop -- claiming "Word" or
# "PowerPoint" or "Google Docs" is not a meaningful, checkable
# technical claim the way naming a specific enterprise platform is, so
# it's excluded from the fabrication check entirely rather than merely
# grouped. Spreadsheet tools (Excel, Google Sheets) are deliberately
# NOT included -- those represent real, distinct data-manipulation
# skill, not just document/report writing.
_GENERIC_OFFICE_TOOLS = {
    "microsoft word", "word", "google docs", "docs", "notepad", "notepad++", "wordpad", "text editor",
    "microsoft powerpoint", "powerpoint", "google slides", "keynote", "microsoft office", "google workspace",
    "google suite", "g suite", "office 365", "ms office",
}

# Re-tailoring one of these would silently undo a decision the human
# already made (submitted, cleared to submit, or explicitly passed on) --
# refuse rather than reverting status back into the confirmation queue.
_FINAL_STATUSES = ("Applied", "Approved", "Rejected", "Interviewing", "Offer", "Not Selected")


def _tailor_experience_and_projects_pass(experience: list, projects: list, jd_text: str, company_context: str = "") -> dict:
    """Rewrites experience bullets AND selects + rewrites whichever
    projects are genuinely relevant to this JD -- one unified pass
    instead of two disconnected ones. Project selection is relevance-
    driven, not a fixed count: a candidate with many real projects
    (this app's own personal instance has 19) shouldn't have 16 of them
    permanently invisible to every tailored resume just because an
    earlier version hard-capped selection at "exactly 3" regardless of
    the JD."""
    llm = get_llm_provider()
    raw = llm.complete_json(
        system="You are an expert resume writer. You return only raw JSON.",
        prompt=(
            "Rewrite this candidate's professional experience bullets, and separately select + rewrite "
            "whichever of their real projects are genuinely relevant to this job description, to highlight "
            "the skills and achievements -- already present below -- that matter for this JD.\n\n"
            "The experience and projects below are your only source of truth about what this candidate "
            "actually did -- the job description is context for which real achievements to emphasize, "
            "never a source of facts about the candidate. Do not fabricate any work history, dates, "
            "companies, metrics, tools, or techniques, and do not stretch a bullet to imply skills or "
            "domain experience it doesn't genuinely describe. It is normal and expected for a real "
            "candidate's background to not cover every skill a job description mentions -- reflecting that "
            "honestly is correct, not a shortfall to fix.\n\n"
            "One narrow exception: skill and tool are not the same thing. If the JD names a specific tool "
            "the candidate hasn't used, but a bullet already shows hands-on use of a directly comparable "
            "tool in the exact same category (e.g. Tableau vs. Power BI -- both BI/data-visualization "
            "tools; Airflow vs. Prefect/Dagster -- both workflow orchestrators), it is honest to word that "
            "bullet around the real tool the candidate actually used, not the JD's tool name -- the "
            "underlying skill genuinely transfers even though the product name doesn't match. Never claim "
            "hands-on use of the JD's specific tool itself if the candidate has never touched it.\n\n"
            "For projects specifically: select based on genuine relevance to THIS job description, not a "
            "fixed count -- include as many or as few as are actually strong matches (up to 3). A project "
            "belongs in the selection because its real technologies or outcomes would matter to whoever "
            "reads this JD, not to hit a target number. Rewrite each selected project into 3 concise, "
            "metrics-driven bullets using the same real-evidence-only rules as experience above. When COMPANY "
            "CONTEXT is given, prefer the projects and bullets closest to what this company builds (its products, "
            "customers and technology), and list the selected projects most relevant first.\n\n"
            "Write for an ATS resume checker. Every bullet should name a concrete result: keep each figure "
            "(count, percentage, size, duration) that the source bullet already states, exactly as written, and "
            "lead with the bullets that carry one. If a source bullet has no figure, you may use a number only "
            "if it appears elsewhere in the provided experience or projects for that same work; otherwise leave "
            "it unquantified or omit it. Never invent, estimate, or round a number. Avoid empty filler words: "
            "'real', 'actual', 'genuine', 'various', 'successfully', 'leveraged', 'utilized'.\n\n"
            "Use the job description's own words for the candidate's real work. The experience and projects "
            "decide WHAT was done; the job description decides HOW it is said. When a bullet shows work the "
            "posting names differently (Star Schema dimensional models -> 'data modeling', drift monitoring -> "
            "'model monitoring', a ReAct agent with tool calling -> 'AI agents', dbt transformations in the "
            "warehouse -> 'ELT'), reword the bullet with the posting's term, word for word. That is rewording, "
            "not fabrication. Never add a tool, task, metric or outcome the source bullet does not show.\n"
            f"Posting terms the candidate's work backs (use each one word for word where it fits): "
            f"{json.dumps([t['term'] for t in resume_ats.backed_posting_terms(jd_text, json.dumps([experience, projects]))])}\n\n"
            "Real resume density, not an essay: a 1-2 page resume is the market standard for this "
            "candidate's experience level, and that only works if bullets stay tight. Aim for roughly 3 "
            "concise, high-impact bullets per experience role (not 5+) -- pick the strongest evidence for "
            "THIS job description rather than listing everything the candidate has ever done in that role.\n\n"
            f"Original Experience:\n{json.dumps(experience, indent=2)}\n\n"
            f"Original Projects:\n{json.dumps(projects, indent=2)}\n\n"
            f"Job Description:\n{jd_text}\n\n"
            + (f"{company_context}\n\n" if company_context else "") +
            "Respond with EXACTLY this JSON shape:\n"
            "{\n"
            '  "experience": [{"role": "...", "company": "...", "location": "...", "date": "...", "bullets": ["...", "..."]}],\n'
            '  "projects": [{"name": "...", "bullets": ["...", "..."], "technologies": ["..."]}]\n'
            "}\n"
            "experience must have the same roles, same order, same dates as the input -- only bullets "
            "change. projects must each be a real project from the input (same name), selected by "
            "relevance, at most 3. Do not wrap the output in markdown code fences."
        ),
        temperature=0.3,
        # Default complete_json budget (2000 tokens) was sized for a
        # single section (just experience, or just summary/skills/3
        # projects) -- this call asks for experience AND up to 3
        # projects together, and a real run hit real truncation (a
        # response cut off mid-string fails JSON parsing outright, not
        # a graceful partial result). Sized generously, not tightly,
        # since underestimating here means a hard failure, not just a
        # shorter response.
        max_tokens=4000,
    )
    result = parse_json_response(raw)
    return {
        "experience": result.get("experience", experience),
        "projects": result.get("projects", [])[:_MAX_TAILORED_PROJECTS],
    }


def verify_ats_score_by_rules(experience: list, projects: list, jd_text: str) -> dict:
    """The same check as the AI verify below, done by fit_service's keyword rules instead: which of the
    posting's technical requirements the tailored experience and projects name (required ones count
    fully, preferred half, a comparable tool half). Free and deterministic, but it only knows the
    tools in its vocabulary, so it can miss a soft requirement the AI would list."""
    overlap = fit_service.skill_overlap({"experience": experience, "projects": projects}, jd_text)
    return {"score": overlap["score"] if overlap["score"] is not None else 0,
            "missing_keywords": [m["term"] for m in overlap["missing"] if m["required"]]}


def ats_verify_mode() -> str:
    """"ai" (default) or "rules", from ATS_VERIFY_MODE. Rules saves one paid call per tailoring pass;
    stays opt-in until `python -m app.ingest.cli compare-ats-verify` shows the two agree on real
    resumes. Always rules when no AI provider is configured."""
    mode = os.getenv("ATS_VERIFY_MODE", "ai").strip().lower()
    return mode if mode in ("ai", "rules") and llm_available() else "rules"


def _verify_ats_score(experience: list, projects: list, jd_text: str) -> dict:
    if ats_verify_mode() == "rules":
        return verify_ats_score_by_rules(experience, projects, jd_text)
    return verify_ats_score_by_ai(experience, projects, jd_text)


def verify_ats_score_by_ai(experience: list, projects: list, jd_text: str) -> dict:
    """Scores against the candidate's tailored projects too, not just
    experience bullets -- the tailoring loop's own re-score was
    previously blind to projects entirely (same root issue as the
    match_score fix in matching_service.py). Both are already-tailored
    by this point (_tailor_experience_and_projects_pass /
    _refine_experience_and_projects_pass); this function only scores,
    it never rewrites."""
    llm = get_llm_provider()
    raw = llm.complete_json(
        system="You are an ATS parser. You return only raw JSON.",
        prompt=(
            "Score how well this candidate's experience AND projects together match the job description "
            "(0-100), and list any high-priority JD keywords still missing from both. A specific "
            "accomplishment or technology named in a project counts as real evidence, same as an "
            "experience bullet. Skill and tool are not the same thing: if the JD names a specific tool and "
            "the candidate's experience or projects show hands-on use of a directly comparable tool in the "
            "exact same category instead (e.g. Tableau vs. Power BI -- both BI/data-visualization tools; "
            "Airflow vs. Prefect/Dagster -- both workflow orchestrators), treat that as the underlying "
            "skill being covered -- do not list the JD's specific tool name as missing just because the "
            "product name differs from a genuinely equivalent one already shown.\n\n"
            "Weight REQUIRED qualifications far more heavily than PREFERRED/nice-to-have ones -- most JDs "
            "separate the two explicitly (a 'Requirements' section vs. a 'Nice to Have'/'Bonus' section, or "
            "inline phrasing like 'is a plus', 'familiarity with', 'exposure to'). A candidate who strongly "
            "satisfies every required qualification but lacks several explicitly-optional ones should score "
            "85%+, not be capped just because the missing_keywords list has several items on it -- only "
            "list a keyword as high-priority/missing if the JD phrases it as required or a must-have.\n\n"
            f"Candidate Experience:\n{json.dumps(experience, indent=2)}\n\n"
            f"Candidate Projects:\n{json.dumps(projects, indent=2)}\n\n"
            f"Job Description:\n{jd_text}\n\n"
            'Respond with EXACTLY this JSON shape: {"score": 90, "missing_keywords": ["Spark", "Kubernetes"]}\n'
            "Do not wrap the output in markdown code fences."
        ),
        temperature=0.2,
    )
    return parse_json_response(raw)


def _refine_experience_and_projects_pass(experience: list, projects: list, jd_text: str, missing_keywords: list) -> dict:
    llm = get_llm_provider()
    raw = llm.complete_json(
        system="You are an expert resume writer. You return only raw JSON.",
        prompt=(
            "For each keyword below, decide honestly whether it genuinely applies to something this "
            "candidate actually did, based only on their real experience and projects below -- then weave "
            "it into whichever genuinely fits, an experience bullet or a project bullet. Leaving a keyword "
            "out is the correct outcome whenever it doesn't genuinely apply to either; do not force one in "
            "by stretching an unrelated bullet or adding a claim the experience/projects don't support "
            "(e.g. only mention 'Docker' if a bullet already involves containerization/deployment). The "
            "job description is context for interpreting these keywords, never a source of facts about the "
            "candidate.\n\n"
            "One narrow exception: a keyword naming a specific tool can genuinely apply even when the "
            "candidate used a different, directly comparable tool in the exact same category (e.g. real "
            "Tableau experience genuinely supports a 'Power BI' keyword -- both are BI/data-visualization "
            "tools; real Airflow experience genuinely supports a 'Dagster' keyword -- both are workflow "
            "orchestrators). In that case, weave in the REAL tool the candidate actually used, never the "
            "JD's tool name -- the underlying skill transfers, the product name still shouldn't be "
            "invented. If no genuinely comparable tool exists anywhere in the real experience/projects, "
            "leave the keyword out as usual.\n\n"
            f"Keywords to check (include ONLY the ones that genuinely fit): {json.dumps(missing_keywords)}\n\n"
            f"Candidate's real, existing experience (the only source of truth):\n{json.dumps(experience, indent=2)}\n\n"
            f"Candidate's already-selected, real projects (the only source of truth):\n{json.dumps(projects, indent=2)}\n\n"
            f"Job Description:\n{jd_text}\n\n"
            "Respond with EXACTLY this JSON shape (same roles/projects, same order, same dates/names -- only "
            "bullets change, and only where a keyword genuinely applies):\n"
            "{\n"
            '  "experience": [...],\n'
            '  "projects": [...]\n'
            "}\n"
            "Do not wrap the output in markdown code fences."
        ),
        temperature=0.3,
        max_tokens=4000,  # same reasoning as _tailor_experience_and_projects_pass above
    )
    result = parse_json_response(raw)
    return {
        "experience": result.get("experience", experience),
        "projects": result.get("projects", projects)[:_MAX_TAILORED_PROJECTS],
    }


_MAX_FABRICATION_CORRECTION_PASSES = 2


def _correct_fabricated_content_pass(
    experience: list, projects: list, jd_text: str, unsupported_terms: list, bullet_findings: list,
) -> dict:
    """Targeted correction, not another full re-tailor -- given the
    EXACT findings the mechanical (_find_unsupported_keywords) and LLM
    (check_bullet_fabrication) fabrication checks just produced,
    rewrites only the specific bullets responsible. Distinct from
    _refine_experience_and_projects_pass above, which refines to ADD
    genuine coverage for a missing keyword -- this refines to REMOVE an
    overreach the previous pass already made.

    Built because the fabrication checks, on their own, only ever
    stopped and asked a human to decide -- every real tailoring run
    this was tested against landed in manual review, which defeats the
    actual point of automating this in the first place (the user's own
    words: "makes things harder than manual tailoring"). The checks
    themselves stay exactly as strict; what changes is that a real
    finding now gets one targeted attempt at an honest fix before ever
    reaching a human, not instead of ever reaching one -- see
    tailor_application's own correction loop, which still falls
    through to the existing Needs-Review flag if this can't produce a
    clean result within a bounded number of attempts."""
    findings_text = ""
    if unsupported_terms:
        findings_text += (
            "These specific claims are NOT backed by anything in the candidate's real profile -- remove or "
            f"replace them: {json.dumps(unsupported_terms)}\n"
        )
    if bullet_findings:
        findings_text += (
            "A separate fact-check judged these specific bullets to contain an invented claim -- fix exactly "
            f"what's described: {json.dumps(bullet_findings)}\n"
        )
    llm = get_llm_provider()
    raw = llm.complete_json(
        system=(
            "You are an expert resume editor correcting a previous draft that overreached. You return only "
            "raw JSON."
        ),
        prompt=(
            "A mechanical fact-check just found real problems in your previous draft of this candidate's "
            "tailored resume:\n\n"
            f"{findings_text}\n"
            "Rewrite ONLY the specific bullets responsible for these findings -- remove the unsupported claim "
            "or rework the bullet around what the candidate's real experience genuinely shows. If there's no "
            "honest replacement, simply drop that detail rather than inventing a new one to fill the gap. "
            "Leaving a bullet shorter and honest is always correct over adding anything unverified. Every "
            "bullet NOT implicated by a finding above must stay exactly as it was, verbatim -- same roles, "
            "same order, same dates/names.\n\n"
            f"Current experience:\n{json.dumps(experience, indent=2)}\n\n"
            f"Current projects:\n{json.dumps(projects, indent=2)}\n\n"
            f"Job description (context only, never a source of facts about the candidate):\n{jd_text[:2000]}\n\n"
            'Respond with EXACTLY this JSON shape: {"experience": [...], "projects": [...]}\n'
            "Do not wrap the output in markdown code fences."
        ),
        temperature=0.3,
        max_tokens=4000,
    )
    result = parse_json_response(raw)
    return {
        "experience": result.get("experience", experience),
        "projects": result.get("projects", projects)[:_MAX_TAILORED_PROJECTS],
    }


def run_multi_pass_tailoring(experience: list, projects: list, jd_text: str,
                             company_context: str = "") -> tuple[list, list, int, list, list]:
    """The real tailor -> verify -> refine loop. Returns
    (final_experience, final_projects, final_score,
    initial_missing_keywords, remaining_missing_keywords) -- the score
    is whatever the LAST verify pass actually reported, never a
    placeholder. initial_missing (the gap BEFORE any refinement) lets
    the caller detect fabrication: any keyword that moved from
    "missing" to "resolved" needs checking against the candidate's
    real, untouched profile -- see _find_unsupported_keywords().

    Experience and projects are tailored and refined together in the
    same loop -- a JD keyword can be genuinely resolved by either an
    experience bullet or a project bullet, and project selection is
    relevance-driven (not a fixed count) so a candidate's strongest
    project evidence for THIS JD isn't permanently capped out."""
    tailored = _tailor_experience_and_projects_pass(experience, projects, jd_text, company_context)
    tailored_experience, tailored_projects = tailored["experience"], tailored["projects"]
    verification = _verify_ats_score(tailored_experience, tailored_projects, jd_text)
    score = int(verification.get("score", 0))
    missing = verification.get("missing_keywords", [])
    initial_missing = list(missing)

    passes = 0
    while score < TARGET_ATS_SCORE and missing and passes < MAX_REFINE_PASSES:
        refined = _refine_experience_and_projects_pass(tailored_experience, tailored_projects, jd_text, missing)
        tailored_experience, tailored_projects = refined["experience"], refined["projects"]
        verification = _verify_ats_score(tailored_experience, tailored_projects, jd_text)
        score = int(verification.get("score", score))
        missing = verification.get("missing_keywords", [])
        passes += 1

    tailored_projects = _restore_static_project_fields(projects, tailored_projects)
    return tailored_experience, tailored_projects, score, initial_missing, missing


def _restore_static_project_fields(original_projects: list, tailored_projects: list) -> list:
    """The tailoring LLM's response schema only asks for {name, bullets,
    technologies} -- fields that exist on the real project but aren't
    part of that schema (github_url) silently vanish from the tailored
    output otherwise, not because anything went wrong, just because
    nothing asked the LLM to carry them through. A repo URL is static,
    objective data with nothing to tailor about it, so it's restored
    here by matching on project name rather than asking an LLM to
    faithfully echo back a URL string it has no reason to alter but also
    no instruction to preserve."""
    by_name = {p.get("name"): p for p in original_projects}
    for project in tailored_projects:
        original = by_name.get(project.get("name"))
        if original and original.get("github_url") and not project.get("github_url"):
            project["github_url"] = original["github_url"]
    return tailored_projects


def _find_unsupported_keywords(original_profile_content: dict, resolved_keywords: list, extra_text: str = "") -> list:
    """Keywords the refinement loop (or cover letter) claims to have
    resolved/used that don't appear ANYWHERE in the candidate's real,
    untouched profile -- a strong fabrication signal, since there'd be
    no genuine source material for the LLM to have drawn from. Checked
    mechanically (substring match) rather than by another LLM call, so
    it can't be fooled by the same failure mode it's checking for.

    A keyword also counts as supported if the profile shows hands-on
    experience with a directly comparable tool/technique in the same
    _TOOL_EQUIVALENCE_GROUPS category -- e.g. real Tableau experience
    is honest evidence for a "Power BI" keyword, since the underlying
    BI/visualization skill genuinely transfers even though the product
    name differs. Still fully mechanical/deterministic, not an LLM
    judgment call -- only the narrow, curated equivalence groups count,
    nothing else.

    Group matching is substring-based, not exact-match -- a real
    confirmed false positive (2026-08-27): "missing keywords" here are
    whatever the ATS-verify LLM pass extracted from the JD, often a
    whole verbose requirement phrase ("statistics and experimentation
    (A/B testing, hypothesis testing)"), not a single clean term. An
    exact `keyword in group` check never matches a phrase like that even
    when it plainly contains a group member ("hypothesis testing") --
    the real profile's Kolmogorov-Smirnov/PSI project got flagged as
    unsupported despite being the exact real evidence for that
    requirement, just under more specific vocabulary than the JD used."""
    haystack = (json.dumps(original_profile_content) + " " + extra_text).lower()

    def _is_supported(keyword: str) -> bool:
        kw_lower = keyword.lower()
        if kw_lower in haystack:
            return True
        # Word-boundary regex, not substring containment, deliberately
        # different from the equivalence-group check below -- several of
        # these terms ("word", "docs", "office") are short, ordinary
        # English words that are real substrings of unrelated terms
        # ("password", "keywords", "docstring", "wordpress") a naive
        # `term in kw_lower` check would wrongly match.
        if any(re.search(rf"\b{re.escape(term)}\b", kw_lower) for term in _GENERIC_OFFICE_TOOLS):
            return True
        for group in _TOOL_EQUIVALENCE_GROUPS:
            keyword_touches_group = any(term in kw_lower for term in group)
            if keyword_touches_group and any(equivalent in haystack for equivalent in group):
                return True
        # A keyword bundling real tool names inside descriptive wording
        # ("Terraform (Infrastructure as Code)", "Automated agent
        # evaluation tooling (LangSmith/Opik/Langfuse)") fails the exact-
        # phrase check above even when the real profile lists the exact
        # same tools under different surrounding phrasing ("Terraform
        # (IaC)", "LLMOps & Automated Agent Evaluation (LangSmith, Opik,
        # Langfuse)"). Real confirmed false positive (2026-08-29): all
        # three of Terraform, LangSmith/Opik/Langfuse, and a third case
        # were genuinely in the profile's skills list, just worded
        # differently than the JD-extraction pass's phrasing. Checking
        # each atomic term (parenthetical contents, comma/slash-
        # separated pieces) individually catches this without loosening
        # the check for keywords that are genuinely just one made-up
        # concept with no real term anywhere in the profile.
        if any(term in haystack for term in _extract_candidate_terms(keyword)):
            return True
        # The posting's word for work the profile shows under other words ("data modeling" for Star Schema
        # dimensional models): resume_ats's evidence map, mechanical like everything above.
        if resume_ats.profile_backs(keyword, haystack):
            return True
        return False

    return [kw for kw in resolved_keywords if not _is_supported(kw)]


def _verify_structural_fidelity(original_experience: list, tailored_experience: list) -> list[str]:
    """Mechanically verifies the tailoring LLM actually honored its own
    prompt contract ("same roles, same order, same dates -- only
    bullets change", see _tailor_experience_and_projects_pass) --
    prompt wording alone is never a guarantee, same reasoning
    _find_unsupported_keywords already applies to keyword-level
    fabrication. Compares by position: role/company/date for entry i
    must match the original, any mismatch is returned as a
    human-readable violation string.

    Deliberately narrow -- this only catches an LLM inventing/altering
    STRUCTURAL facts (a different company, role title, or date range),
    not fabricated content embedded inside a bullet itself (an
    invented metric, an invented outcome not in the original bullet).
    That's a real, separate, harder-to-check-mechanically risk --
    documented as a known gap rather than attempted here, see
    tests/test_tailoring_adversarial.py's own findings."""
    violations = []
    if len(tailored_experience) != len(original_experience):
        violations.append(f"Experience entry count changed: {len(original_experience)} -> {len(tailored_experience)}")
        return violations  # positional comparison below would be meaningless

    for i, (orig, tailored) in enumerate(zip(original_experience, tailored_experience)):
        for field in ("company", "role", "date"):
            orig_value = (orig.get(field) or "").strip()
            tailored_value = (tailored.get(field) or "").strip()
            if orig_value and tailored_value and orig_value != tailored_value:
                violations.append(f"Entry {i}: {field} changed from '{orig_value}' to '{tailored_value}'")
    return violations


def check_bullet_fabrication(
    original_experience: list, tailored_experience: list, original_projects: list, tailored_projects: list, jd_text: str,
) -> list[str]:
    """The general bullet-prose fabrication check FUTURE.md documented
    as a real, open gap: _verify_structural_fidelity only catches an
    invented company/role/date; resume_rules.py's D1/D2 only catch an
    over-claimed years figure or an unverified bare percentage. Neither
    catches a fabricated metric, scope, or outcome written directly
    into a bullet's prose (e.g. an invented "led a team of 12").

    One dedicated LLM verification call, run ONCE per tailoring against
    the FINAL tailored bullets vs. the FINAL originals -- not woven into
    run_multi_pass_tailoring's own tailor/verify/refine loop, which
    would mean paying for this check on every intermediate refine pass
    instead of once at the end. Valid ONLY when entry order/company/
    role/date didn't change (see _verify_structural_fidelity) -- the
    positional original-to-tailored comparison this relies on is
    meaningless otherwise; callers should skip this check when
    structural_violations is non-empty.

    Returns human-readable fabrication descriptions, empty when the LLM
    finds none. This is a real judgment call by the LLM, same posture
    as _verify_ats_score's scoring -- surfaced for human review via the
    same attention_reason mechanism as every other check here, never
    auto-rewritten."""
    llm = get_llm_provider()
    raw = llm.complete_json(
        system=(
            "You are a meticulous fact-checker reviewing a tailored resume against the candidate's own "
            "original, unedited resume. You return only raw JSON."
        ),
        prompt=(
            "Compare each TAILORED bullet below against its ORIGINAL counterpart at the same position. "
            "Flag a tailored bullet ONLY if it introduces a specific claim -- a metric, number, scope "
            "(team size, budget, user count, data volume), outcome, responsibility, or the name of a "
            "company/organization/client/tool the original bullet never mentions -- that is not "
            "present, implied, or a reasonable paraphrase of something already in the original bullet. "
            "A tailored bullet that rephrases, reorders, or shifts emphasis on REAL content from the "
            "original is not a fabrication, even when the wording changes substantially. Only flag a "
            "genuinely NEW factual claim that appears nowhere in the original.\n\n"
            f"Original Experience:\n{json.dumps(original_experience, indent=2)}\n\n"
            f"Tailored Experience:\n{json.dumps(tailored_experience, indent=2)}\n\n"
            f"Original Projects:\n{json.dumps(original_projects, indent=2)}\n\n"
            f"Tailored Projects:\n{json.dumps(tailored_projects, indent=2)}\n\n"
            f"Job Description (context only, never a source of facts about the candidate):\n{jd_text}\n\n"
            'Respond with EXACTLY this JSON shape: {"fabrications": ["Entry 0 bullet 1: claims X, not '
            'supported by the original"]}\n'
            "Return an empty list if nothing was fabricated. Do not wrap the output in markdown code fences."
        ),
        temperature=0.1,
    )
    result = parse_json_response(raw)
    return result.get("fabrications", [])


def _extract_candidate_terms(keyword: str) -> list:
    """Breaks a JD-derived keyword phrase into its atomic technology
    terms -- the parts most likely to be literal, checkable tool/product
    names, as opposed to the surrounding descriptive language a JD-
    extraction pass tends to wrap around them. Pulls out parenthetical
    content separately from the text around it, then splits on the
    comma/slash/'and'/'&' separators real JD phrases use to bundle
    several real tool names together. Short generic words are dropped
    (len < 3) but this stays intentionally permissive otherwise -- a
    false match here only means a real keyword-not-fabricated call, the
    same posture as the equivalence-group check right above it."""
    terms = []
    paren_match = re.search(r"\(([^)]*)\)", keyword)
    parts = [keyword]
    if paren_match:
        parts = [keyword[: paren_match.start()], paren_match.group(1)]
    for part in parts:
        for piece in re.split(r"[,/&]|\band\b", part, flags=re.IGNORECASE):
            piece = piece.strip(" ()").lower()
            if len(piece) >= 3:
                terms.append(piece)
    return terms


def _tailor_summary_skills(profile_content: dict, jd_text: str, company_context: str = "") -> dict:
    """Summary/skills only -- project selection and tailoring now
    happens inside run_multi_pass_tailoring, alongside experience, so
    it can participate in the same JD-keyword refine loop instead of a
    disconnected single-shot pass."""
    llm = get_llm_provider()
    # cacheable_prefix: the profile is the exact same, often tens-of-KB
    # block generate_cover_letter also sends within the same tailoring
    # run -- see anthropic_provider.py's own docstring on this parameter
    # for the real cost mechanic (a cache read costs ~10% of normal
    # input price once the first call in a session writes it).
    raw = llm.complete_json(
        system="You are an expert resume writer. You return only raw JSON.",
        cacheable_prefix=f"Candidate Profile:\n{json.dumps(profile_content, indent=2)}",
        prompt=(
            "Tailor this candidate's professional summary and skills grouping to align with the job "
            "description. Do not fabricate anything. Keep the summary to 3 concise sentences (roughly "
            "4-5 lines on a resume) -- a resume summary is a hook, not a full recap of the skills section "
            "that follows it. Sentence 1 says who the candidate is, using the job description's own role title "
            "where the profile supports it, and never a years-of-experience figure the profile does not state. "
            "Sentence 2 gives the strongest measured result from the profile that matters for this job. "
            "Sentence 3 says what the candidate would bring to this team, tied to what the company builds when "
            "COMPANY CONTEXT is given, in plain words: never a stock opener such as 'Ready to bring', 'Eager to', "
            "'Passionate about', 'Results-driven' or 'Proven track record'. Say the candidate's real work in the "
            "posting's own words, and group and name skills the way the posting does, when the profile backs them: "
            f"{json.dumps([t['term'] for t in resume_ats.backed_posting_terms(jd_text, json.dumps(profile_content))])}.\n\n"
            f"Job Description:\n{jd_text}\n\n"
            + (f"{company_context}\n\n" if company_context else "") +
            "Respond with EXACTLY this JSON shape:\n"
            "{\n"
            '  "summary": "tailored professional summary",\n'
            '  "skills": { ...same grouping keys as the input profile skills... }\n'
            "}\n"
            "Do not wrap the output in markdown code fences."
        ),
        temperature=0.3,
    )
    return parse_json_response(raw)


def clean_cover_letter(text: str) -> str:
    """Strip any greeting/sign-off lines the LLM added despite
    instructions -- the print template supplies its own."""
    if not text:
        return text
    lines = text.strip().split("\n")
    cleaned = []
    for line in lines:
        stripped = line.strip().lower()
        if not stripped:
            cleaned.append("")
            continue
        if stripped.startswith(("dear", "to the", "hello", "hi ", "attention:")):
            continue
        if stripped.startswith(("sincerely", "best regards", "warm regards", "respectfully", "thank you for your time")):
            continue
        cleaned.append(line)
    result = "\n".join(cleaned).strip()
    while "\n\n\n" in result:
        result = result.replace("\n\n\n", "\n\n")
    return result


_NUMBER_RE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")


def unsupported_numbers(text: str, facts: str) -> list[str]:
    """Numbers in a cover letter that appear nowhere in the facts it was written from (the profile and the tailored
    resume). A letter is new prose with no original bullet to compare against, so this mechanical check is what keeps
    an invented metric out of it."""
    def norm(n: str) -> str:
        return n.replace(",", "").rstrip("%")

    known = {norm(n) for n in _NUMBER_RE.findall(facts or "")}
    seen, out = set(), []
    for n in _NUMBER_RE.findall(text or ""):
        key = norm(n)
        if key and key not in known and key not in seen:
            seen.add(key)
            out.append(n)
    return out


def _cover_letter_facts(profile_content: dict, experience: list | None, projects: list | None) -> str:
    return json.dumps({"profile": profile_content, "experience": experience or [], "projects": projects or []})


def generate_cover_letter(profile_content: dict, company_name: str, job_title: str, jd_text: str,
                          experience: list | None = None, projects: list | None = None,
                          referred_by: str | None = None, correction: str | None = None,
                          company_context: str = "") -> str:
    """Body paragraphs only; cover_letter_service adds the greeting, date and sign-off. experience and projects are
    the tailored resume's, so the letter cites the same evidence the resume leads with; without them the profile's
    own are used."""
    experience = experience if experience is not None else profile_content.get("experience", [])
    projects = projects if projects is not None else profile_content.get("projects", [])
    evidence = ""
    for job in experience:
        evidence += f"- {job.get('role', '')} at {job.get('company', '')}: {' '.join(job.get('bullets') or [])}\n"
    for proj in projects:
        bullets = proj.get("bullets") or ([proj["description"]] if "description" in proj else [])
        evidence += f"- Project {proj.get('name', '')}: {' '.join(bullets)}\n"
    referral = (
        f"The candidate was referred by {referred_by.strip()}. Name them in the first sentence.\n"
        if referred_by and referred_by.strip() else
        "Nobody referred the candidate: do not mention a referral or a contact.\n"
    )

    llm = get_llm_provider()
    text = llm.complete_text(
        system=(
            "You are a professional cover letter writer. You return ONLY the 4 body paragraphs -- no "
            "greeting, no closing, no signature, since the template supplies those."
        ),
        prompt=(
            "Write a tailored cover letter body (exactly 4 paragraphs, 280-400 words total) for this candidate "
            "applying to this job. A hiring manager should finish it knowing why this candidate wants this company, "
            "one piece of work they did in real detail, and what they would bring to this team.\n\n"
            f"Candidate: {profile_content.get('name')}\n"
            f"Profile summary: {profile_content.get('summary')}\n"
            f"Evidence (the only facts you may use about the candidate):\n{evidence}\n"
            f"Target Company: {company_name}\n"
            f"Target Role: {job_title}\n"
            f"{referral}"
            f"Job Description:\n{jd_text}\n\n"
            + (f"{company_context}\n\n" if company_context else "") +
            f"Paragraph 1 (3-4 sentences): open with the problem or stakes of {company_name}'s work that this role "
            "exists for (its product, customers, mission or an engineering problem), taken from the company context "
            "or the job description, preferring the company's own words; never state a company fact that is in "
            f"neither. Name the exact role ('{job_title}') and end with one sentence on who the candidate is and "
            "what they bring to that problem.\n"
            "Paragraph 2 (the story, 90-140 words): ONE piece of work from the evidence that matches the job's most "
            "important requirement, told as a short story: the situation and what was at stake, what the candidate "
            "did and the decisions they made, and the measured result. Explain how, not just what.\n"
            "Paragraph 3 (60-100 words): two more examples matched to other requirements the job description "
            "names, each tied to what this team will need, each with its result.\n"
            f"Paragraph 4 (2-3 sentences): what the candidate would bring to {company_name}'s team in particular, "
            "then a direct request for an interview.\n"
            "Use only numbers that appear in the evidence, exactly as written; never invent, estimate or round one. "
            "Do not paste resume bullets: rephrase them as prose with context.\n\n"
            "Banned: 'I am applying for', 'The posting asks/describes', 'I am excited to apply', 'I work the same "
            "way', 'please find my resume', 'I am confident that', or any sentence that could be sent to another "
            "company unchanged. No greetings or sign-offs -- start directly with paragraph 1's body text. "
            "Never use a semicolon (;): application sites flag it. Write two sentences or use a comma instead."
            + (f"\n\nYour previous draft broke a rule; fix it: {correction}" if correction else "")
        ),
        temperature=0.5,
        max_tokens=1000,
    )
    return clean_cover_letter(text)


def score_cover_letter(cover_letter_text: str, jd_text: str) -> int:
    """Independent scoring pass -- deliberately not derived from the
    resume's ATS score, since the two can diverge."""
    llm = get_llm_provider()
    raw = llm.complete_json(
        system="You are an expert hiring manager evaluating cover letters. You return only raw JSON.",
        prompt=(
            "Score how compelling and well-targeted this cover letter is for the job description below, on "
            "a 0-100 scale. Consider specificity, relevance to the JD's actual requirements, and whether it "
            "reads as genuine rather than generic.\n\n"
            f"Cover Letter:\n{cover_letter_text}\n\n"
            f"Job Description:\n{jd_text}\n\n"
            'Respond with EXACTLY this JSON shape: {"score": 85}\n'
            "Do not wrap the output in markdown code fences."
        ),
        temperature=0.2,
    )
    return int(parse_json_response(raw).get("score", 0))


def _upsert_document(db: Session, application_id: int, document_type: str, content: str, ats_score: int = None):
    doc = (
        db.query(TailoredDocument)
        .filter(TailoredDocument.application_id == application_id, TailoredDocument.document_type == document_type)
        .first()
    )
    if not doc:
        doc = TailoredDocument(application_id=application_id, document_type=document_type)
        db.add(doc)
    doc.content = content
    doc.ats_score = ats_score
    db.commit()
    return doc


def tailor_application(db: Session, application_id: int) -> JobApplication:
    application = db.query(JobApplication).filter(JobApplication.id == application_id).first()
    if not application:
        raise MatchingServiceError(f"Application {application_id} not found.")
    if application.status in _FINAL_STATUSES:
        raise MatchingServiceError(
            f"Application is '{application.status}' -- can't re-tailor a finalized application."
        )

    profile_content, variant_id = get_profile_content_for_application(db, application)
    posting = application.posting
    jd_text = posting.job_description

    config = resume_rules.get_config()
    variant = db.query(ProfileVariant).filter(ProfileVariant.id == variant_id).first()
    variant_slug = resume_rules.variant_slug_for_name(variant.name if variant else "")
    # C6: which real projects this variant tailors, in config's order --
    # replaces the LLM's own earlier relevance-based selection. Falls
    # back to the LLM's full candidate pool if the variant isn't
    # recognized in config at all, rather than silently tailoring zero
    # projects for an unmapped variant.
    # C6b: by default the projects come from ranking every real project against THIS job description, not
    # from a fixed per-variant list (which gave every role the same three projects). The variant list is
    # still used when the config turns select_by_jd off or the posting has no text to rank against.
    if config["projects_by_variant"].get("select_by_jd", True) and (jd_text or "").strip():
        candidate_projects = resume_rules.select_projects_for_jd(profile_content.get("projects", []), jd_text, config)
    else:
        candidate_projects = resume_rules.select_projects_for_variant(
            profile_content.get("projects", []), variant_slug, config
        )
    if not candidate_projects:
        candidate_projects = profile_content.get("projects", [])[: config["projects_by_variant"]["max_projects"]]

    use_ai = llm_available()
    target_titles = [k.keyword for k in db.query(SearchKeyword).filter(SearchKeyword.is_active == True).all()]  # noqa: E712
    rules = fit_service.rules_fit(profile_content, posting.job_title, jd_text, target_titles)
    # Research on the employer (its own site first), cached per company; empty without Tavily, and not spent on a
    # rules-only run that cannot use it.
    company_brief = company_research_service.brief_for_posting(db, posting) if use_ai else {"facts": []}
    company_context = company_research_service.prompt_block(company_brief)
    if use_ai:
        try:
            tailored_experience, tailored_projects, final_score, initial_missing, remaining_missing = run_multi_pass_tailoring(
                profile_content.get("experience", []), candidate_projects, jd_text, company_context
            )
            extras = _tailor_summary_skills(profile_content, jd_text, company_context)
        except Exception as e:
            raise MatchingServiceError(f"Resume tailoring failed: {e}") from e
    else:
        # No AI provider: reorder the profile's own content for this posting, never reword it.
        tailored_experience, tailored_projects, reordered_skills = fit_service.rearrange_for_posting(
            profile_content, candidate_projects, jd_text
        )
        extras = {"summary": profile_content.get("summary"), "skills": reordered_skills}
        final_score = rules["skills"]["score"] or 0
        initial_missing = remaining_missing = []
        demo_usage_service.record_simulated_run(db, "tailor")

    resolved_keywords = [kw for kw in initial_missing if kw not in remaining_missing]
    unsupported = _find_unsupported_keywords(profile_content, resolved_keywords)
    structural_violations = _verify_structural_fidelity(profile_content.get("experience", []), tailored_experience)

    # General bullet-prose fabrication check (FUTURE.md's previously-open
    # gap) -- only meaningful when entry order/company/role/date are
    # already confirmed unchanged (positional original-to-tailored
    # comparison), so this is skipped, not run wastefully, whenever
    # structural_violations already caught a bigger problem.
    bullet_fabrications = []
    if use_ai and not structural_violations:
        try:
            bullet_fabrications = check_bullet_fabrication(
                profile_content.get("experience", []), tailored_experience,
                candidate_projects, tailored_projects, jd_text,
            )
        except Exception:
            log_exception(f"Bullet fabrication check failed for application {application_id} -- skipped, not blocking tailoring.")

    # Self-correction, not just detection: a real finding here used to
    # go straight to a human every time -- in practice that meant EVERY
    # tailoring run needed manual review, which defeats automating this
    # at all. Bounded, targeted retry: feed the exact findings back for
    # a corrective rewrite, then re-verify with the SAME real checks
    # (never trusted blindly) before either accepting the correction or
    # trying again. Still falls through to the existing Needs-Review
    # flag below if it can't produce something clean within the bound --
    # this narrows how OFTEN a human is needed, it never weakens what
    # counts as a real violation.
    correction_passes = 0
    while (unsupported or bullet_fabrications) and not structural_violations and correction_passes < _MAX_FABRICATION_CORRECTION_PASSES:
        try:
            corrected = _correct_fabricated_content_pass(
                tailored_experience, tailored_projects, jd_text, unsupported, bullet_fabrications,
            )
        except Exception:
            log_exception(f"Fabrication correction pass failed for application {application_id} -- falling through to manual review.")
            break

        candidate_experience = corrected["experience"]
        candidate_projects_corrected = corrected["projects"]
        candidate_structural_violations = _verify_structural_fidelity(
            profile_content.get("experience", []), candidate_experience
        )
        if candidate_structural_violations:
            # The correction pass itself broke something more fundamental
            # (changed a company/role/date) -- don't keep digging, let
            # the existing structural-violation flag below catch it.
            structural_violations = candidate_structural_violations
            break

        verification = _verify_ats_score(candidate_experience, candidate_projects_corrected, jd_text)
        final_score = int(verification.get("score", final_score))
        remaining_missing = verification.get("missing_keywords", [])
        resolved_keywords = [kw for kw in initial_missing if kw not in remaining_missing]
        unsupported = _find_unsupported_keywords(profile_content, resolved_keywords)

        bullet_fabrications = []
        try:
            bullet_fabrications = check_bullet_fabrication(
                profile_content.get("experience", []), candidate_experience,
                candidate_projects, candidate_projects_corrected, jd_text,
            )
        except Exception:
            log_exception(f"Bullet fabrication re-check failed for application {application_id} -- skipped, not blocking tailoring.")

        tailored_experience, tailored_projects = candidate_experience, candidate_projects_corrected
        correction_passes += 1

    if correction_passes and not unsupported and not bullet_fabrications and not structural_violations:
        log_activity(
            db,
            f"Corrected {correction_passes} real fabrication finding(s) on '{posting.job_title}' at "
            f"{posting.company_name_raw} automatically -- no manual review needed.",
            "INFO",
        )

    final_summary = extras.get("summary", profile_content.get("summary"))

    # D1/D2/inverse (Part C1/C4's prose-level extension) -- detected
    # against the RAW tailored bullets, before C4's hedging below ever
    # touches them, so a fabricated number is still flagged for human
    # review even though the rendered document itself comes out safely
    # hedged either way. Both narrowly scoped, both surfaced through the
    # same attention_reason mechanism as unsupported/structural_violations,
    # never auto-rewritten.
    total_months = resume_rules.total_experience_months(profile_content.get("experience", []))
    years_claim_violations = resume_rules.check_years_claim(final_summary, total_months)

    raw_bullets = [b for e in tailored_experience for b in e.get("bullets", [])]
    raw_bullets += [b for p in tailored_projects for b in p.get("bullets", [])]
    unverified_percentage_violations = sorted(
        {claim for bullet in raw_bullets for claim in resume_rules.check_unverified_bare_percentage(bullet, config)}
    )
    cliche_hits = sorted(
        {hit for bullet in raw_bullets for hit in resume_rules.check_ai_cliche_language(bullet)}
    )
    self_deprecating_hits = sorted(
        {hit for bullet in raw_bullets for hit in resume_rules.check_self_deprecating_content(bullet)}
    )
    weak_opener_hits = sorted(
        {hit for bullet in raw_bullets if (hit := resume_rules.check_weak_bullet_opener(bullet))}
    )

    # C3/C4/C9: filter skills to only what's backed by a real bullet/summary,
    # hedge any not-yet-verified %/multiplier claim, and swap out generic
    # AI-cliche wording -- applied to the SAVED content so every renderer
    # (PDF, DOCX) gets it for free without needing its own copy of these
    # rules.
    raw_skills = extras.get("skills", profile_content.get("skills"))
    filtered_skills, dropped_skills = resume_rules.filter_skills(
        raw_skills, tailored_experience, tailored_projects, final_summary, config
    )
    for entry in tailored_experience:
        entry["bullets"] = resume_rules.quantified_first([
            resume_rules.rewrite_ai_cliche_language(resume_rules.hedge_unverified_metrics(b, config))
            for b in entry.get("bullets", [])
        ])
    for project in tailored_projects:
        project["bullets"] = resume_rules.quantified_first([
            resume_rules.rewrite_ai_cliche_language(resume_rules.hedge_unverified_metrics(b, config))
            for b in project.get("bullets", [])
        ])

    # ATS research rules (resume_ats): the posting's wording next to the resume's own for abbreviation pairs, and the
    # posting's own title in the headline unless the role type is not one the candidate does.
    filtered_skills, wording_changes = resume_ats.add_posting_forms_to_skills(filtered_skills, jd_text)
    resume_doc = {
        "name": profile_content.get("name"),
        "title": resume_ats.headline_for_posting(profile_content.get("title"), posting.job_title, rules["role"]["status"]),
        "contact": profile_content.get("contact"),
        "summary": final_summary,
        "skills": filtered_skills,
        "experience": tailored_experience,
        "projects": tailored_projects,
        "education": profile_content.get("education", []),
        "certifications": resume_rules.select_certifications_for_resume(
            profile_content.get("certifications", []), config
        ),
    }
    cert_plan = resume_rules.plan_certification_section(
        profile_content.get("certifications", []), posting.job_description or "", resume_doc, config, posting.company_name_raw or ""
    )
    if cert_plan["mode"] == "pointers":
        resume_doc["certification_entries"] = cert_plan["entries"]
        resume_doc["certification_entries_title"] = resume_rules.certification_section_config(config)["title"]
        resume_doc["certifications"] = []  # shown in the section after experience instead of a second plain list
    elif cert_plan["mode"] == "mention":
        resume_doc["certifications"] = cert_plan["lines"]  # compact list at the end; projects keep the space
    elif cert_plan["coverage"] is not None:
        resume_doc["certifications"] = []  # the planner ran and no credential relates to this job: list none rather than fall back to unrelated ones
    if cert_plan["mode"] != "none" or (cert_plan["coverage"] is not None and cert_plan["additional"]):
        if cert_plan["additional"]:
            resume_doc["additional_certifications"] = cert_plan["additional"]
        resume_doc["certification_plan"] = {k: cert_plan[k] for k in ("mode", "coverage", "total_gain", "reason")}
    page_limit = resume_ats.page_limit_for_posting(posting.job_title, jd_text, config)
    if page_limit:
        resume_doc["page_limit"] = page_limit
    resume_text = json.dumps({k: resume_doc[k] for k in ("title", "summary", "skills", "experience", "projects")})
    wording = resume_ats.exact_phrase_report(resume_text, jd_text, json.dumps(profile_content))
    skills_only = resume_ats.keywords_only_in_skills(resume_doc, wording["on_resume"])
    if skills_only:  # show the term in work: one of the profile's own bullets from an entry already on the resume
        resume_doc, shown_notes = resume_ats.add_bullets_showing_terms(resume_doc, profile_content, skills_only)
        if shown_notes:
            wording_changes = list(wording_changes) + shown_notes
            skills_only = resume_ats.keywords_only_in_skills(resume_doc, wording["on_resume"])
    numbered, total_bullets = resume_ats.quantified_share(resume_doc)
    stock = resume_ats.stock_summary_phrases(resume_doc.get("summary"))
    if stock or (total_bullets and numbered / total_bullets < 0.8):
        log_activity(
            db,
            f"Resume notes for '{posting.job_title}' at {posting.company_name_raw}: {numbered}/{total_bullets} bullets have a "
            f"measured result (aim about 80%, never invented); stock phrases in the summary {stock}",
            "INFO",
        )
    if wording_changes or wording["reword"] or wording["not_in_profile"] or skills_only:
        log_activity(
            db,
            f"ATS wording for '{posting.job_title}' at {posting.company_name_raw}: wrote both forms {wording_changes}; "
            f"posting words not word for word on the resume {[w['term'] for w in wording['reword']]}; "
            f"not in profile (ask) {wording['not_in_profile']}; only in Skills {skills_only}",
            "INFO",
        )
    if dropped_skills:
        log_activity(
            db,
            f"Dropped {len(dropped_skills)} skill(s) not backed by any bullet/summary for "
            f"'{posting.job_title}' at {posting.company_name_raw}: {dropped_skills}",
            "INFO",
        )
    if cliche_hits:
        log_activity(
            db,
            f"Rewrote {len(cliche_hits)} generic AI-cliche word(s) to plain language on '{posting.job_title}' "
            f"at {posting.company_name_raw} automatically: {cliche_hits}",
            "INFO",
        )

    if not use_ai:
        resume_doc["tailoring_method"] = "rules"
    if company_brief.get("facts"):
        # Kept with the documents it shaped, so the application page can show what the tailoring knew.
        resume_doc["company_research"] = {k: company_brief.get(k) for k in ("domain", "facts", "researched_at")}
    _upsert_document(db, application.id, "resume", json.dumps(resume_doc, indent=2), ats_score=final_score)

    if use_ai:
        try:
            cl_args = dict(experience=resume_doc.get("experience"), projects=resume_doc.get("projects"),
                           referred_by=application.referred_by, company_context=company_context)
            cl_text = generate_cover_letter(profile_content, posting.company_name_raw, posting.job_title, jd_text, **cl_args)
            cl_facts = _cover_letter_facts(profile_content, resume_doc.get("experience"), resume_doc.get("projects"))
            bad_numbers = unsupported_numbers(cl_text, cl_facts)
            letter_issues = cover_letter_service.letter_issues(
                cl_text, posting.company_name_raw, posting.job_title,
                company_brief if company_brief.get("facts") else None, jd_text)
            if bad_numbers or letter_issues:
                problems = list(letter_issues)
                if bad_numbers:
                    problems.append(f"these numbers are not in the evidence: {', '.join(bad_numbers)}. Remove them "
                                    "or use only numbers the evidence states")
                cl_text = generate_cover_letter(
                    profile_content, posting.company_name_raw, posting.job_title, jd_text, **cl_args,
                    correction=". ".join(problems) + ".")
                bad_numbers = unsupported_numbers(cl_text, cl_facts)
                letter_issues = cover_letter_service.letter_issues(
                    cl_text, posting.company_name_raw, posting.job_title,
                    company_brief if company_brief.get("facts") else None, jd_text)
            cl_score = score_cover_letter(cl_text, jd_text)
        except Exception as e:
            raise MatchingServiceError(f"Cover letter generation failed: {e}") from e

        # C9: same cliche-language cleanup as the resume bullets above,
        # applied after scoring (a handful of swapped-out filler words don't
        # need a second LLM call to re-verify compellingness).
        cl_text = resume_rules.rewrite_ai_cliche_language(cl_text)
        cl_text = cover_letter_service.remove_semicolons(cl_text)

        _upsert_document(db, application.id, "cover_letter", cl_text, ats_score=cl_score)
    else:
        # A cover letter is new writing; without an AI provider none is made rather than a template
        # passed off as tailored. An earlier one from an AI run stays as it was.
        cl_text, cl_score, bad_numbers, letter_issues = "", application.cover_letter_score, [], []

    # Independent check: which JD keywords does the cover letter (a
    # separate LLM call/prompt from the resume loop) actually claim,
    # and are those claims backed by the real profile? Checked against
    # initial_missing (not `unsupported`) so this can't just be a
    # subset of what the resume check already found.
    cl_mentioned = [kw for kw in initial_missing if kw.lower() in cl_text.lower()]
    cl_unsupported = _find_unsupported_keywords(profile_content, cl_mentioned)
    cl_unsupported += [f"cover letter number {n}" for n in bad_numbers]  # still invented after one rewrite: a human checks it
    all_unsupported = sorted(set(unsupported) | set(cl_unsupported))

    # The tailored resume's keyword score replaces the earlier fit, but the role-type cap still applies:
    # tailoring a resume does not turn a different kind of role into a match.
    # Without AI the resume is only reordered, which changes nothing about fit, so the rule-based fit stays.
    application.match_score, _ = fit_service.apply_role_cap(final_score if use_ai else rules["score"], rules["role"])
    application.cover_letter_score = cl_score
    application.profile_variant_id = variant_id
    application.status = "Tailored"

    # Hard stops vs. soft notes -- a real, deliberate split, not every
    # check treated the same. all_unsupported/structural_violations/
    # years_claim_violations/bullet_fabrications are genuine honesty
    # problems (the resume claims something untrue) and, for the two
    # that survive the correction loop above, a human should still see
    # them. unverified_percentage_violations, self_deprecating_hits, and
    # weak_opener_hits are NOT the same category of risk: C4
    # (hedge_unverified_metrics, below) already mechanically hedges every
    # unverified percentage in the actual saved/rendered document
    # regardless of this flag, volunteered self-deprecating phrasing is a
    # tone nit, and a weak bullet opener (C10) is a style nit with no
    # mechanically safe auto-rewrite -- blocking automation on any of
    # these was real, unnecessary manual burden with no matching safety
    # benefit. All three still get logged, just never as a hard stop.
    # A letter still weak after its one rewrite is not a fabrication, but it is not ready to send either.
    hard_stop_violations = (all_unsupported or structural_violations or years_claim_violations or bullet_fabrications
                            or letter_issues)
    if hard_stop_violations:
        reason_parts = []
        if letter_issues:
            reason_parts.append(f"The cover letter still needs work after one rewrite: {'; '.join(letter_issues)}.")
        if all_unsupported:
            reason_parts.append(
                "Possible fabrication: the AI tailoring may have claimed experience with "
                f"{', '.join(all_unsupported)} that doesn't appear anywhere in your real profile."
            )
        if structural_violations:
            reason_parts.append(
                "The tailored resume changed structural details that should never change: "
                f"{'; '.join(structural_violations)}."
            )
        if years_claim_violations:
            reason_parts.append(
                f"The summary claims {', '.join(years_claim_violations)}, which exceeds your real "
                f"computed experience of {total_months // 12} year(s) ({total_months} months)."
            )
        if bullet_fabrications:
            reason_parts.append(
                f"Possible bullet-level fabrication: {'; '.join(bullet_fabrications)}."
            )
        reason_parts.append("Review the tailored resume/cover letter before using them.")
        application.attention_reason = " ".join(reason_parts)[:250]
        if all_unsupported:
            log_activity(
                db,
                f"FABRICATION WARNING on '{posting.job_title}' at {posting.company_name_raw}: "
                f"unsupported keywords {all_unsupported} -- resume/cover letter need manual review.",
                "WARNING",
            )
        if structural_violations:
            log_activity(
                db,
                f"STRUCTURAL FIDELITY WARNING on '{posting.job_title}' at {posting.company_name_raw}: "
                f"{structural_violations} -- resume/cover letter need manual review.",
                "WARNING",
            )
        if years_claim_violations:
            log_activity(
                db,
                f"PROSE-LEVEL WARNING (D1) on '{posting.job_title}' at {posting.company_name_raw}: "
                f"years={years_claim_violations} -- resume needs manual review.",
                "WARNING",
            )
        if bullet_fabrications:
            log_activity(
                db,
                f"BULLET FABRICATION WARNING on '{posting.job_title}' at {posting.company_name_raw}: "
                f"{bullet_fabrications} -- resume needs manual review.",
                "WARNING",
            )
    else:
        application.attention_reason = None

    if unverified_percentage_violations or self_deprecating_hits or weak_opener_hits:
        log_activity(
            db,
            f"Soft note (not blocking) on '{posting.job_title}' at {posting.company_name_raw}: "
            f"unverified%={unverified_percentage_violations} (already hedged in the saved document), "
            f"self-deprecating={self_deprecating_hits}, "
            f"weak bullet openers={weak_opener_hits} (C10 -- not auto-rewritten, see resume_rules.py).",
            "INFO",
        )

    db.commit()
    recompute_score_breakdown(db, application)

    log_activity(
        db,
        f"Tailored '{posting.job_title}' at {posting.company_name_raw}"
        + (f": resume {final_score}%, cover letter {cl_score}%." if use_ai
           else f" without AI (reordered, not rewritten): resume keyword match {final_score}%, no cover letter."),
        "INFO",
    )

    # Hand off to the confirmation queue -- routes to Needs
    # Review if the fabrication check above (or intake's scam-pattern
    # check) flagged anything, otherwise into a timed Pending
    # Confirmation with a notification. Import here, not at module
    # scope, to keep tailoring_service usable standalone / in tests
    # without pulling in the notification/email stack.
    from .confirmation_service import evaluate_and_enqueue
    evaluate_and_enqueue(db, application.id)
    db.refresh(application)

    return application
