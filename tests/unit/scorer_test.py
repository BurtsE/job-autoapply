import pytest

from job_autoapply import models, scorer


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        roles=['Backend Engineer'],
        levels=['senior'],
        locations=[
            models.Location(country='Netherlands', visa_needed=True, min_salary_gross=90000),
            models.Location(city='London', min_salary_gross=85000, currency='GBP'),
        ],
    )


@pytest.fixture
def make_job():
    def _make_job(
        location: str = 'Amsterdam, Netherlands', description: str = 'Build the core platform.'
    ) -> models.Job:
        return models.Job(
            source=models.SourceKind.ASHBY,
            company='Globex',
            external_id='1',
            title='Backend Engineer',
            location=location,
            description=description,
            apply_url='https://example.com/1',
        )

    return _make_job


def _answer(sponsorship: str = 'offered') -> dict:
    return {
        'score': 82,
        'reason': 'Good fit.',
        'red_flags': ['No Go'],
        'sponsorship': sponsorship,
        'sponsorship_evidence': '',
    }


def test_answer_is_converted_to_a_score_result(profile, make_job, make_fake_llm):
    """Checks the mapping from the JSON answer to the result, including the sponsorship enum."""
    # given
    fake_llm = make_fake_llm([_answer()])

    # when
    result = scorer.score(job=make_job(), profile=profile, cv_text='My CV', llm=fake_llm)

    # then
    assert result == scorer.ScoreResult(
        score=82,
        reason='Good fit.',
        red_flags=['No Go'],
        sponsorship=scorer.Sponsorship.OFFERED,
        sponsorship_evidence='',
    )


def test_prompt_has_cv_matched_location_terms_and_job(profile, make_job, make_fake_llm):
    """Checks that the model gets the minimum salary of the job's own location, not of another one."""
    # given
    fake_llm = make_fake_llm([_answer()])

    # when
    scorer.score(job=make_job(location='London'), profile=profile, cv_text='My CV text', llm=fake_llm)

    # then
    prompt = fake_llm.prompts[0]
    assert 'My CV text' in prompt
    assert 'Minimum gross salary there: 85000 GBP' in prompt
    assert 'Visa needed there: no' in prompt
    assert 'Build the core platform.' in prompt
    assert prompt.index('My CV text') < prompt.index('Company: Globex')


def test_schema_forbids_extra_fields_and_limits_score_range():
    """Checks the schema that keeps the model answer strict and the score in 0-100."""
    # then
    assert scorer.SCORE_SCHEMA['additionalProperties'] is False
    assert sorted(scorer.SCORE_SCHEMA['required']) == sorted(scorer.SCORE_SCHEMA['properties'])
    assert scorer.SCORE_SCHEMA['properties']['score'] == {'type': 'integer', 'minimum': 0, 'maximum': 100}


def _refusal(evidence: str) -> scorer.ScoreResult:
    return scorer.ScoreResult(
        score=90,
        reason='x',
        red_flags=[],
        sponsorship=scorer.Sponsorship.NOT_OFFERED,
        sponsorship_evidence=evidence,
    )


def test_quoted_refusal_in_visa_location_is_rejected(profile, make_job):
    """Checks the rule that a job explicitly refusing a visa is useless where a visa is needed."""
    # given
    job = make_job(description='Build things. We do not offer visa sponsorship. Join us.')

    # when
    reason = scorer.rejection_reason(
        result=_refusal('We do not offer visa sponsorship.'), job=job, profile=profile
    )

    # then
    assert reason == 'no visa sponsorship'


def test_quote_with_other_case_whitespace_quotes_and_final_period_still_matches(profile, make_job):
    """Checks that small formatting changes in the quote do not hide a real refusal."""
    # given
    job = make_job(description='We do not\n  offer Visa   sponsorship, sorry.')

    # when
    reason = scorer.rejection_reason(result=_refusal('"we do NOT offer visa sponsorship"'), job=job, profile=profile)

    # then
    assert reason == 'no visa sponsorship'


def test_refusal_not_found_in_the_job_text_is_not_rejected(profile, make_job):
    """Checks that a refusal invented from a general work-authorization sentence does not reject the job."""
    # given
    job = make_job(description='Applicants must be authorized to work in the Netherlands.')

    # when
    reason = scorer.rejection_reason(
        result=_refusal('We do not offer visa sponsorship.'), job=job, profile=profile
    )

    # then
    assert reason is None


@pytest.mark.parametrize(
    'quote',
    [
        'We build payments',
        'Applicants must be authorized to work in the Netherlands',
        'No visa',
        'We offer visa sponsorship',
    ],
    ids=['unrelated', 'work authorization', 'too short', 'no negation'],
)
def test_quote_that_is_not_a_refusal_sentence_keeps_the_job(profile, make_job, quote):
    """Checks that a quote found in the text still needs a sponsorship word and a negation, so invented refusals fail."""
    # given
    job = make_job(description=f'{quote}. Join us.')

    # when
    reason = scorer.rejection_reason(result=_refusal(quote), job=job, profile=profile)

    # then
    assert reason is None


@pytest.mark.parametrize(
    'quote',
    [
        "Unfortunately we can't sponsor work permits",
        'Sponsorship is not available',
        'We hire without relocation support',
        'Visas are unable to be arranged',
    ],
)
def test_quote_with_a_sponsorship_word_and_a_negation_rejects_the_job(profile, make_job, quote):
    """Checks the accepted forms of a refusal sentence."""
    # given
    job = make_job(description=f'About us. {quote}. Join us.')

    # when
    reason = scorer.rejection_reason(result=_refusal(quote), job=job, profile=profile)

    # then
    assert reason == 'no visa sponsorship'


def test_refusal_is_ignored_when_another_job_location_needs_no_visa(profile, make_job):
    """Checks that a job open in London and Amsterdam is kept: the candidate can take the London place."""
    # given
    job = make_job(location='London, UK; Amsterdam, Netherlands', description='We do not offer visa sponsorship.')

    # when
    reason = scorer.rejection_reason(result=_refusal('We do not offer visa sponsorship.'), job=job, profile=profile)

    # then
    assert reason is None


def test_refusal_with_empty_evidence_is_not_rejected(profile, make_job):
    """Checks that a refusal without a quote is not trusted."""
    # when
    reason = scorer.rejection_reason(result=_refusal(''), job=make_job(), profile=profile)

    # then
    assert reason is None


def test_quoted_refusal_without_visa_need_is_not_rejected(profile, make_job):
    """Checks that sponsorship does not matter where the candidate needs no visa."""
    # given
    job = make_job(location='London', description='No visa sponsorship.')

    # when
    reason = scorer.rejection_reason(result=_refusal('No visa sponsorship.'), job=job, profile=profile)

    # then
    assert reason is None


def test_unmentioned_sponsorship_is_not_rejected(profile, make_job):
    """Checks that silence about a visa is not a refusal."""
    # given
    result = scorer.ScoreResult(
        score=90,
        reason='x',
        red_flags=[],
        sponsorship=scorer.Sponsorship.NOT_MENTIONED,
        sponsorship_evidence='',
    )

    # when
    reason = scorer.rejection_reason(result=result, job=make_job(), profile=profile)

    # then
    assert reason is None


def test_prompt_cuts_a_long_description_to_keep_the_call_cheap(profile, make_job, make_fake_llm):
    """Checks that a very long description does not make every scoring call expensive."""
    # given
    fake_llm = make_fake_llm([_answer()])
    job = make_job(description='a' * scorer.MAX_DESCRIPTION_CHARACTERS + 'TAIL')

    # when
    scorer.score(job=job, profile=profile, cv_text='# Jane', llm=fake_llm)

    # then
    assert 'TAIL' not in fake_llm.prompts[0]
