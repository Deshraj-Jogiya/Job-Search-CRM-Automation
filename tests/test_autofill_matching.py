"""Pure logic from the autofill modules -- profile-to-field-value
mapping and drafted-answer-to-real-option matching. None of this needs
a live browser or a live LLM call, so it's covered here instead of only
by manual QA against a real posting.

The option matchers are the safety-critical piece: every ATS module
uses the same match-or-leave-for-human policy rather than ever guessing
a close-but-wrong option, and that policy is exactly what's under test.
"""

from unittest.mock import MagicMock, patch

from app.services import autofill_service
from app.services.autofill import ashby_autofill, greenhouse_autofill, lever_autofill
from app.services.autofill_service import _safe_filename_part


class FakePage:
    """Stands in for a Playwright Page in the one Lever function that
    needs to read the DOM for posting-specific field names -- lets
    _standard_field_values be tested without a real browser."""

    def __init__(self, url_field_names):
        self._url_field_names = url_field_names

    def evaluate(self, _script):
        return self._url_field_names


def test_greenhouse_standard_fields_split_full_name_and_omit_blanks():
    profile = {"name": "Jordan Ellis", "contact": {"email": "jordan@example.com"}}

    values = greenhouse_autofill._standard_field_values(profile)

    assert values == {"first_name": "Jordan", "last_name": "Ellis", "email": "jordan@example.com"}


def test_greenhouse_education_only_maps_school_and_degree():
    profile = {"education": [{"school": "State University", "degree": "B.S. Computer Science", "date": "2020"}]}

    values = greenhouse_autofill._education_field_values(profile)

    assert values == {"school--0": "State University", "degree--0": "B.S. Computer Science"}


def test_greenhouse_education_empty_when_profile_has_none():
    assert greenhouse_autofill._education_field_values({}) == {}


def test_lever_standard_fields_never_include_location():
    profile = {"name": "Jordan Ellis", "contact": {"email": "jordan@example.com", "location": "Austin, TX"}}
    page = FakePage(url_field_names=[])

    values = lever_autofill._standard_field_values(page, profile)

    assert "location" not in values
    assert values["name"] == "Jordan Ellis"


def test_lever_url_fields_matched_by_keyword_in_the_posting_specific_name():
    profile = {
        "name": "Jordan Ellis",
        "contact": {"linkedin": "https://linkedin.com/in/jordan", "github": "https://github.com/jordan"},
    }
    page = FakePage(url_field_names=["urls[LinkedIn (optional)]", "urls[GitHub (optional)]", "urls[Other]"])

    values = lever_autofill._standard_field_values(page, profile)

    assert values["urls[LinkedIn (optional)]"] == "https://linkedin.com/in/jordan"
    assert values["urls[GitHub (optional)]"] == "https://github.com/jordan"
    assert "urls[Other]" not in values  # nothing in the profile to match it against


def test_ashby_standard_fields_use_system_field_ids():
    profile = {"name": "Jordan Ellis", "contact": {"email": "jordan@example.com"}}

    values = ashby_autofill._standard_field_values(profile)

    assert values == {"_systemfield_name": "Jordan Ellis", "_systemfield_email": "jordan@example.com"}


def test_option_matcher_prefers_exact_case_insensitive_match():
    idx = lever_autofill._match_option("yes", ["No", "Yes", "Maybe"])
    assert idx == 1


def test_option_matcher_falls_back_to_substring_match():
    idx = lever_autofill._match_option("Arizona State University", ["Arizona State University - West", "Other"])
    assert idx == 0


def test_option_matcher_returns_none_rather_than_guess_when_nothing_matches():
    assert lever_autofill._match_option("Purple Elephant University", ["MIT", "Stanford"]) is None


def test_option_matcher_never_selects_review_needed_placeholder():
    assert lever_autofill._match_option("[REVIEW NEEDED]", ["Yes", "No"]) is None


def test_option_matcher_skips_the_select_placeholder_option():
    # "Select..." is the literal placeholder Lever renders as option 0;
    # an LLM answer should never resolve to it even on a loose match.
    idx = lever_autofill._match_option("select", ["Select...", "Yes", "No"])
    assert idx is None


def test_ashby_option_matcher_shares_the_same_conservative_policy():
    assert ashby_autofill._match_option("Yes", ["Yes", "No"]) == 0
    assert ashby_autofill._match_option("[REVIEW NEEDED]", ["Yes", "No"]) is None
    assert ashby_autofill._match_option("", ["Yes", "No"]) is None


class TestDraftCustomAnswersDegradesGracefully:
    """A malformed LLM response here previously raised past this
    function, propagated through the whole autofill_*_application call,
    and killed the entire real, in-progress, already-partially-filled
    browser session -- caught for real via a live Ashby autofill run
    whose custom-question drafting call returned valid JSON followed by
    trailing content. Every ATS module shares this exact call shape, so
    all three get the same coverage."""

    _questions = [{"field_path": "q1", "name": "q1", "id": "q1", "field_type": "text", "label": "Why us?"}]

    def _fake_llm(self, raw_response):
        provider = MagicMock()
        provider.complete_json.return_value = raw_response
        return provider

    def test_ashby_returns_empty_dict_instead_of_raising(self):
        with patch("app.services.autofill.ashby_autofill.get_llm_provider", return_value=self._fake_llm("not json")):
            assert ashby_autofill._draft_custom_answers(self._questions, {}, "jd text", "Acme") == {}

    def test_lever_returns_empty_dict_instead_of_raising(self):
        with patch("app.services.autofill.lever_autofill.get_llm_provider", return_value=self._fake_llm("not json")):
            assert lever_autofill._draft_custom_answers(self._questions, {}, "jd text", "Acme") == {}

    def test_greenhouse_returns_empty_dict_instead_of_raising(self):
        with patch(
            "app.services.autofill.greenhouse_autofill.get_llm_provider", return_value=self._fake_llm("not json")
        ):
            assert greenhouse_autofill._draft_custom_answers(self._questions, {}, "jd text", "Acme") == {}

    def test_ashby_still_returns_real_answers_on_a_clean_response(self):
        clean = '{"answers": ["Because I love the mission."]}'
        with patch("app.services.autofill.ashby_autofill.get_llm_provider", return_value=self._fake_llm(clean)):
            result = ashby_autofill._draft_custom_answers(self._questions, {}, "jd text", "Acme")
        assert result == {"q1": "Because I love the mission."}


class TestDraftCustomAnswersSavedAnswerCache:
    """Real feature request from 2026-08-23 ("record how I answer, reuse
    automatically in rotation") -- these need the real `saved_answers`
    table, unlike TestDraftCustomAnswersDegradesGracefully above which
    deliberately tests WITHOUT it."""

    _sponsorship_q = {"field_path": "q1", "name": "q1", "id": "q1", "field_type": "text", "label": "Do you require visa sponsorship?"}

    def test_greenhouse_reuses_a_cached_answer_without_calling_the_llm(self, db):
        from app.services import saved_answer_service

        saved_answer_service.record_answer(db, "Do you require visa sponsorship?", "Yes, in the future.")

        fake_llm = MagicMock()
        with patch("app.services.autofill.greenhouse_autofill.get_llm_provider", return_value=fake_llm):
            result = greenhouse_autofill._draft_custom_answers([self._sponsorship_q], {}, "jd text", "Acme")

        assert result == {"q1": "Yes, in the future."}
        fake_llm.complete_json.assert_not_called()  # the whole point -- no paid call spent

    def test_greenhouse_a_fresh_llm_answer_gets_saved_for_next_time(self, db):
        from app.models import SavedAnswer

        clean = '{"answers": ["Yes, in the future."]}'
        with patch(
            "app.services.autofill.greenhouse_autofill.get_llm_provider",
            return_value=self._fake_llm(clean),
        ):
            greenhouse_autofill._draft_custom_answers([self._sponsorship_q], {}, "jd text", "Acme")

        saved = db.query(SavedAnswer).filter(SavedAnswer.question_normalized == "do you require visa sponsorship").first()
        assert saved is not None
        assert saved.answer_text == "Yes, in the future."

    def _fake_llm(self, raw_response):
        provider = MagicMock()
        provider.complete_json.return_value = raw_response
        return provider

    def test_lever_never_caches_a_select_question(self, db):
        """Employer-specific option wording -- see lever_autofill.py's
        own docstring for why select/checkbox_group are excluded."""
        from app.models import SavedAnswer

        select_q = {
            "field_path": "q1", "name": "q1", "field_type": "select",
            "label": "Do you require visa sponsorship?", "options": ["Yes", "No"],
        }
        clean = '{"answers": ["Yes"]}'
        with patch("app.services.autofill.lever_autofill.get_llm_provider", return_value=self._fake_llm(clean)):
            lever_autofill._draft_custom_answers([select_q], {}, "jd text", "Acme")

        assert db.query(SavedAnswer).count() == 0

    def test_ashby_caches_a_yesno_question_but_not_a_radio_question(self, db):
        from app.models import SavedAnswer

        yesno_q = {"field_path": "q1", "field_type": "yesno", "label": "Are you willing to relocate?"}
        radio_q = {
            "field_path": "q2", "field_type": "radio",
            "label": "How did you hear about us?", "options": ["LinkedIn", "Referral"],
        }
        clean = '{"answers": ["Yes", "LinkedIn"]}'
        with patch("app.services.autofill.ashby_autofill.get_llm_provider", return_value=self._fake_llm(clean)):
            ashby_autofill._draft_custom_answers([yesno_q, radio_q], {}, "jd text", "Acme")

        saved_questions = {s.question_normalized for s in db.query(SavedAnswer).all()}
        assert "are you willing to relocate" in saved_questions
        assert "how did you hear about us" not in saved_questions


class FakeFrame:
    """Stands in for a Playwright Frame -- just enough surface
    (.url, .page) to test _resolve_fill_scope/_owning_page without a
    real browser."""

    def __init__(self, url, owning_page=None):
        self.url = url
        if owning_page is not None:
            self.page = owning_page


class FakeTopPage:
    """Stands in for a Playwright Page -- .frames includes a synthetic
    main_frame entry (matching real Playwright, where page.frames[0] is
    always the main frame) plus whatever nested frames the test needs."""

    def __init__(self, url, nested_frames=()):
        self.url = url
        self.main_frame = FakeFrame(url)
        self.frames = [self.main_frame, *nested_frames]


class TestResolveFillScope:
    """Real, live gap: an employer embedding an ATS's form via iframe
    on their own branded careers page (confirmed live -- Fleetco embeds
    a Greenhouse form at fleetco.com/company/careers/..., not
    job-boards.greenhouse.io) left every .locator() call in the
    autofill modules searching the top-level page for fields that only
    existed inside the iframe -- a silent zero-fields-filled result,
    no exception. Matched by the ATS's own real hostname so this
    generalizes to Lever/Ashby too, not just the one embed pattern
    already confirmed live."""

    def test_already_on_the_ats_own_hosted_board_returns_the_page_unchanged(self):
        page = FakeTopPage("https://job-boards.greenhouse.io/acme/jobs/123")
        assert autofill_service._resolve_fill_scope(page, "greenhouse") is page

    def test_subdomain_of_the_ats_own_host_also_counts_as_the_page(self):
        page = FakeTopPage("https://boards.greenhouse.io/acme/jobs/123")
        assert autofill_service._resolve_fill_scope(page, "greenhouse") is page

    def test_embedded_iframe_on_the_employers_own_domain_is_detected(self):
        embed_frame = FakeFrame("https://job-boards.greenhouse.io/embed/job_app?for=acme&token=xyz")
        page = FakeTopPage("https://www.acme.com/careers/123?gh_jid=123", nested_frames=[embed_frame])
        assert autofill_service._resolve_fill_scope(page, "greenhouse") is embed_frame

    def test_lever_embed_is_also_detected_not_just_greenhouse(self):
        # The mechanism is generic (hostname-matched), not hardcoded to
        # the one embed pattern already confirmed live for Greenhouse.
        embed_frame = FakeFrame("https://jobs.lever.co/acme/embed/abc123")
        page = FakeTopPage("https://www.acme.com/careers/123", nested_frames=[embed_frame])
        assert autofill_service._resolve_fill_scope(page, "lever") is embed_frame

    def test_no_matching_frame_falls_back_to_the_page(self):
        unrelated_frame = FakeFrame("https://analytics.example.com/tracker.html")
        page = FakeTopPage("https://www.acme.com/careers/123", nested_frames=[unrelated_frame])
        assert autofill_service._resolve_fill_scope(page, "greenhouse") is page

    def test_unknown_source_falls_back_to_the_page(self):
        page = FakeTopPage("https://www.acme.com/careers/123")
        assert autofill_service._resolve_fill_scope(page, "some_future_source") is page


class TestUsesEmployerWrappedDomain:
    """Real production finding (2026-09-15): the embedded-iframe case
    _resolve_fill_scope detects is NOT just a fill-target problem --
    for Fleetco specifically it's a network-level dead end (5/5 real
    attempts, 0 fields filled every time even with the retry poll). This
    check lets run_autofill recognize the same known-broken shape (apply
    URL not on the ATS's own first-party board) up front and skip the
    doomed browser launch instead of discovering it 15-20s later."""

    def test_first_party_greenhouse_board_is_not_wrapped(self):
        assert autofill_service._uses_employer_wrapped_domain(
            "https://job-boards.greenhouse.io/acme/jobs/123", "greenhouse"
        ) is False

    def test_first_party_ashby_board_is_not_wrapped(self):
        assert autofill_service._uses_employer_wrapped_domain(
            "https://jobs.ashbyhq.com/acme/xyz", "ashby"
        ) is False

    def test_employer_domain_wrapping_greenhouse_is_flagged(self):
        # Real example: Fleetco's own careers page, confirmed live to
        # embed Greenhouse via an unreachable iframe.
        assert autofill_service._uses_employer_wrapped_domain(
            "https://www.fleetco.com/company/careers/roles/8024110?gh_jid=8024110", "greenhouse"
        ) is True

    def test_third_party_job_board_wrapper_is_also_flagged(self):
        # Real example: Rideco posts through app.careerpuck.com, a
        # third-party job-board product -- not Rideco's own domain, but
        # still not job-boards.greenhouse.io either.
        assert autofill_service._uses_employer_wrapped_domain(
            "https://app.careerpuck.com/job-board/lyft/job/8376875002?gh_jid=8376875002", "greenhouse"
        ) is True

    def test_unknown_source_is_never_flagged(self):
        assert autofill_service._uses_employer_wrapped_domain(
            "https://careers.example.com/job/123", "some_future_source"
        ) is False


class FakePollingPage(FakeTopPage):
    """Like FakeTopPage, but the embed frame only "attaches" after a
    configurable number of wait_for_timeout calls -- reproduces the
    real live timing gap a single fixed delay missed (a throwaway
    diagnostic script waiting 4s found the frame fine; production's
    original fixed 2s wait sometimes didn't)."""

    def __init__(self, url, embed_frame, attaches_after_waits):
        super().__init__(url)
        self._embed_frame = embed_frame
        self._attaches_after_waits = attaches_after_waits
        self._waits_seen = 0

    @property
    def frames(self):
        if self._waits_seen >= self._attaches_after_waits:
            return [self.main_frame, self._embed_frame]
        return [self.main_frame]

    @frames.setter
    def frames(self, _value):
        pass  # FakeTopPage.__init__ assigns self.frames once -- ignored, frames is computed above instead

    def wait_for_timeout(self, _ms):
        self._waits_seen += 1


class TestResolveFillScopeWithRetry:
    def test_frame_appearing_on_the_first_check_needs_no_wait(self):
        embed_frame = FakeFrame("https://job-boards.greenhouse.io/embed/job_app")
        page = FakePollingPage("https://www.acme.com/careers", embed_frame, attaches_after_waits=0)
        assert autofill_service._resolve_fill_scope_with_retry(page, "greenhouse") is embed_frame

    def test_frame_appearing_only_after_several_polls_is_still_found(self):
        # Reproduces the real live gap: the frame doesn't exist on the
        # first check, only after several real waits.
        embed_frame = FakeFrame("https://job-boards.greenhouse.io/embed/job_app")
        page = FakePollingPage("https://www.acme.com/careers", embed_frame, attaches_after_waits=5)
        assert autofill_service._resolve_fill_scope_with_retry(page, "greenhouse") is embed_frame

    def test_frame_never_appearing_falls_back_to_the_page_after_polling(self):
        embed_frame = FakeFrame("https://job-boards.greenhouse.io/embed/job_app")
        page = FakePollingPage("https://www.acme.com/careers", embed_frame, attaches_after_waits=999)
        assert autofill_service._resolve_fill_scope_with_retry(page, "greenhouse") is page


class TestSafeFilenamePart:
    """The manual-fallback download directory (_MANUAL_DOWNLOADS_DIR) is
    named from real company/job-title text, which can contain slashes,
    quotes, or other characters unsafe as a directory name."""

    def test_normal_text_passes_through(self):
        assert _safe_filename_part("Fleetco") == "Fleetco"

    def test_unsafe_characters_are_replaced(self):
        assert _safe_filename_part("AB InBev | Growth Group") == "AB_InBev_Growth_Group"

    def test_slash_in_job_title_is_replaced(self):
        assert _safe_filename_part("Data Engineer/Scientist") == "Data_Engineer_Scientist"

    def test_long_text_is_truncated(self):
        assert len(_safe_filename_part("x" * 200)) == 80


class TestOwningPageHelper:
    """Each autofill module's own _owning_page: a Frame's real file-
    chooser/keyboard calls have no per-frame equivalent in Playwright,
    so these must resolve back to the frame's real owning Page."""

    def test_greenhouse_owning_page_passes_through_a_real_page(self):
        page = FakeTopPage("https://job-boards.greenhouse.io/acme/jobs/1")
        assert greenhouse_autofill._owning_page(page) is page

    def test_greenhouse_owning_page_resolves_a_frame_to_its_page(self):
        page = FakeTopPage("https://www.acme.com/careers")
        frame = FakeFrame("https://job-boards.greenhouse.io/embed/job_app", owning_page=page)
        assert greenhouse_autofill._owning_page(frame) is page

    def test_lever_owning_page_resolves_a_frame_to_its_page(self):
        page = FakeTopPage("https://www.acme.com/careers")
        frame = FakeFrame("https://jobs.lever.co/acme/embed/1", owning_page=page)
        assert lever_autofill._owning_page(frame) is page

    def test_ashby_owning_page_resolves_a_frame_to_its_page(self):
        page = FakeTopPage("https://www.acme.com/careers")
        frame = FakeFrame("https://jobs.ashbyhq.com/acme/embed/1", owning_page=page)
        assert ashby_autofill._owning_page(frame) is page
