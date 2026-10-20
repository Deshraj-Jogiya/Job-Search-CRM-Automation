from app.services.document_render_service import standard_document_filename


def test_resume_uses_full_name_and_company():
    assert standard_document_filename("resume", "Alex Morgan", "Fireflies.ai") == "Alex_Morgan_Fireflies_resume.pdf"


def test_cover_letter_uses_first_name_and_company():
    assert standard_document_filename("cover_letter", "Alex Morgan", "Fireflies.ai") == "Alex_Fireflies_cover_letter.pdf"


def test_corporate_suffix_is_dropped():
    assert standard_document_filename("resume", "Alex Morgan", "Sampletech, Inc.") == "Alex_Morgan_Sampletech_resume.pdf"


def test_missing_values_fall_back_without_empty_segments():
    assert standard_document_filename("resume", "", "") == "Candidate_Company_resume.pdf"


def test_company_shows_employment_type_in_parentheses():
    from app.services import resume_rules

    assert resume_rules.display_company({"company": "Buildtech LLC", "employment_type": "Contract"}) == "Buildtech LLC (Contract)"
    assert resume_rules.display_company({"company": "Buildtech LLC"}) == "Buildtech LLC"


def test_earlier_line_has_no_nested_parentheses():
    from app.services import resume_rules

    line = resume_rules.earlier_line(
        {"role": "Data Analyst", "company": "Keystone Labs", "employment_type": "Full-Time",
         "location": "Springfield, USA", "date": "Aug 2021 - Mar 2022"}
    )

    assert line == "Earlier: Data Analyst, Keystone Labs (Full-Time) | Springfield, USA | Aug 2021 - Mar 2022"
