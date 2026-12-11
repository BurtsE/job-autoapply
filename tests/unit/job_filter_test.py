import pytest

from job_autoapply import job_filter, models


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        title_keywords=['engineer', 'backend', 'go'],
        title_stop_words=['intern', 'staff'],
        locations=[
            models.Location(country='Netherlands', aliases=['Amsterdam']),
            models.Location(city='London', aliases=['UK'], currency='GBP'),
        ],
        excluded_companies=['Evil Corp'],
    )


@pytest.fixture
def make_job():
    def _make_job(
        title: str = 'Backend Engineer', location: str = 'Amsterdam', company: str = 'Acme'
    ) -> models.Job:
        return models.Job(
            source=models.SourceKind.GREENHOUSE,
            company=company,
            external_id='1',
            title=title,
            location=location,
            description='text',
            apply_url='https://example.com/1',
        )

    return _make_job


def test_matching_job_passes(profile, make_job):
    """Checks the happy path, so the other tests show the effect of a single rule."""
    # when
    result = job_filter.check(job=make_job(), profile=profile)

    # then
    assert result == job_filter.FilterResult(passed=True, reason=None)


def test_excluded_company_is_rejected_ignoring_case(profile, make_job):
    """Checks that the company rule works whatever the case of the company name."""
    # when
    result = job_filter.check(job=make_job(company='evil corp'), profile=profile)

    # then
    assert result.reason == 'excluded company'


def test_title_with_stop_word_is_rejected_naming_the_word(profile, make_job):
    """Checks that senior-looking or wrong-level titles are dropped and the reason is clear."""
    # when
    result = job_filter.check(job=make_job(title='Staff Backend Engineer'), profile=profile)

    # then
    assert result == job_filter.FilterResult(passed=False, reason='title has stop word "staff"')


def test_stop_word_wins_over_matching_keyword(profile, make_job):
    """Checks the rule order: a stop word rejects even when a keyword also matches."""
    # when
    result = job_filter.check(job=make_job(title='Engineer Intern'), profile=profile)

    # then
    assert result.passed is False


def test_title_without_keywords_is_rejected(profile, make_job):
    """Checks that unrelated roles do not reach the LLM."""
    # when
    result = job_filter.check(job=make_job(title='Sales Lead'), profile=profile)

    # then
    assert result.reason == 'title does not match roles'


def test_keyword_go_matches_the_word_go_only(profile, make_job):
    """Checks that the keyword 'go' finds Go but not words like Django or Google."""
    # when
    results = [
        job_filter.check(job=make_job(title=title), profile=profile)
        for title in ('Go Developer', 'Senior Go', 'Django Developer', 'Google Lead')
    ]

    # then
    assert [result.passed for result in results] == [True, True, False, False]


def test_location_is_matched_by_alias(profile, make_job):
    """Checks that a city alias in the job location counts as the profile country."""
    # when
    result = job_filter.check(job=make_job(location='Remote, UK'), profile=profile)

    # then
    assert result.passed is True


def test_location_outside_profile_is_rejected(profile, make_job):
    """Checks that jobs in other places are dropped before scoring."""
    # when
    result = job_filter.check(job=make_job(location='Berlin, Germany'), profile=profile)

    # then
    assert result.reason == 'location not in profile'


def test_matching_location_returns_the_location_with_its_rules(profile, make_job):
    """Checks that the scorer can read the salary and visa data of the matched location."""
    # when
    location = job_filter.matching_location(job=make_job(location='london'), profile=profile)

    # then
    assert location is not None
    assert location.currency == 'GBP'


def test_stop_word_inside_a_longer_word_does_not_reject(profile, make_job):
    """Checks whole-word matching: "intern" must not drop an "Internal Tools" role."""
    # when
    result = job_filter.check(job=make_job(title='Internal Tools Backend Engineer'), profile=profile)

    # then
    assert result.passed is True


def test_location_alias_inside_a_longer_word_does_not_match(profile, make_job):
    """Checks whole-word matching: the alias "UK" must not match "Ukraine"."""
    # when
    result = job_filter.check(job=make_job(location='Kyiv, Ukraine'), profile=profile)

    # then
    assert result.reason == 'location not in profile'


@pytest.mark.parametrize(
    ('location', 'expected_name', 'expected_salary'),
    [
        (None, 'unknown', 'not set'),
        (models.Location(country='Germany'), 'Germany', 'not set'),
        (models.Location(country='Germany', city='Berlin', min_salary_gross=90000), 'Berlin', '90000 EUR'),
        (models.Location(city='London', min_salary_gross=85000, currency='GBP'), 'London', '85000 GBP'),
    ],
)
def test_location_is_named_and_its_salary_written_for_prompts(location, expected_name, expected_salary):
    """Checks the prompt texts, also for a job that matches no profile location."""
    # when
    actual = (job_filter.location_name(location=location), job_filter.salary_text(location=location))

    # then
    assert actual == (expected_name, expected_salary)


def test_job_in_several_locations_uses_the_one_without_a_visa_need(profile, make_job):
    """Checks that a job open in London and Amsterdam is not treated as visa-bound only because Amsterdam is first."""
    # given
    job = make_job(location='Amsterdam, Netherlands; London, UK')
    profile.locations[0].visa_needed = True

    # when
    location = job_filter.matching_location(job=job, profile=profile)

    # then
    assert location.city == 'London'


def test_job_in_several_visa_locations_uses_the_lowest_minimum_salary(profile, make_job):
    """Checks that the salary rule follows the most lenient of the matching locations."""
    # given
    job = make_job(location='Amsterdam; Berlin')
    profile.locations = [
        models.Location(city='Amsterdam', visa_needed=True, min_salary_gross=90000),
        models.Location(city='Berlin', visa_needed=True, min_salary_gross=70000),
    ]

    # when
    location = job_filter.matching_location(job=job, profile=profile)

    # then
    assert location.city == 'Berlin'


@pytest.mark.parametrize(
    ('max_yearly_salary', 'currency', 'passed'),
    [
        (50000, 'EUR', False),
        (80000, 'EUR', True),
        (50000, 'USD', True),
        (50000, None, True),
        (None, None, True),
    ],
    ids=['below the minimum', 'at the minimum', 'other currency', 'unknown currency', 'no salary'],
)
def test_stated_yearly_salary_below_the_location_minimum_rejects_the_job(profile, make_job, max_yearly_salary, currency, passed):
    """Checks the salary rule, and that an unknown or different currency never rejects a job."""
    # given
    profile.locations = [models.Location(country='Netherlands', aliases=['Amsterdam'], min_salary_gross=80000)]
    job = make_job()
    job.max_yearly_salary = max_yearly_salary
    job.salary_currency = currency

    # when
    result = job_filter.check(job=job, profile=profile)

    # then
    assert (result.passed, result.reason) == (passed, None if passed else 'salary below the minimum')


@pytest.fixture
def priority_profile(make_profile) -> models.Profile:
    return make_profile(
        locations=[models.Location(country='Spain', priority=True), models.Location(country='Netherlands', aliases=['Amsterdam'], priority=True), models.Location(country='Germany')]
    )


@pytest.mark.parametrize(
    ('location', 'expected'),
    [
        ('Madrid, Spain', True),
        ('Berlin, Germany', False),
        ('London or Amsterdam', True),
        ('Berlin or Madrid, Spain', True),
        ('Paris', False),
    ],
)
def test_job_is_in_a_priority_location_when_any_of_its_locations_matches_one(priority_profile, make_job, location, expected):
    """Checks the word matching of the filter and that one matching priority location is enough."""
    # when
    actual = job_filter.is_priority_location(job=make_job(location=location), profile=priority_profile)

    # then
    assert actual == expected
