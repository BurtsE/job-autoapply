import pathlib

from job_autoapply import models, profile

SAMPLE_PROFILE = pathlib.Path(__file__).parent.parent / 'data' / 'profile.yaml'


def test_profile_loads_all_fields():
    """Checks that every top-level field of the file reaches the model."""
    # when
    loaded = profile.load_profile(path=SAMPLE_PROFILE)

    # then
    assert loaded.roles == ['Backend Engineer', 'Data Engineer']
    assert loaded.levels == ['senior', 'lead']
    assert loaded.search_queries == ['backend engineer', 'python developer']
    assert loaded.excluded_companies == ['Evil Corp']
    assert loaded.locations[0] == models.Location(
        country='Germany', country_code='de', city=None, aliases=['Berlin', 'Munich'], visa_needed=True, min_salary_gross=80000, currency='EUR'
    )
    assert loaded.locations[1].city == 'Amsterdam'
    assert loaded.locations[1].min_salary_gross is None
    assert [company.name for company in loaded.target_companies] == ['Acme', 'Globex', 'Initech', 'Hooli']
    assert loaded.target_companies[0].source == models.JobSource(ats=models.SourceKind.GREENHOUSE, slug='acme')
    assert loaded.target_companies[3].source is None


def test_company_with_unknown_ats_is_kept_without_ats():
    """Checks that an unsupported ATS does not drop the company from the list."""
    # when
    loaded = profile.load_profile(path=SAMPLE_PROFILE)

    # then
    initech = loaded.target_companies[2]
    assert initech.name == 'Initech'
    assert initech.source is not None
    assert initech.source.ats is None


def test_location_without_currency_uses_euro():
    """Checks the default currency, so salary limits in old files still work."""
    # when
    loaded = profile.load_profile(path=SAMPLE_PROFILE)

    # then
    assert [location.currency for location in loaded.locations] == ['EUR', 'USD', 'EUR']


def test_title_rules_and_location_aliases_are_loaded_and_default_to_empty():
    """Checks the new filter fields, and that missing ones do not break loading."""
    # when
    loaded = profile.load_profile(path=SAMPLE_PROFILE)

    # then
    assert loaded.title_keywords == ['engineer', 'developer', 'backend', 'python', 'go']
    assert loaded.title_stop_words == ['intern', 'junior', 'staff', 'manager']
    assert loaded.locations[1].aliases == []


def test_location_is_a_priority_only_when_the_file_says_so(tmp_path):
    """Checks that a missing priority key means no priority, so old files keep their order."""
    # given
    path = tmp_path / 'profile.yaml'
    path.write_text(
        'roles: [Engineer]\nlevels: [senior]\nlocations:\n  - country: Spain\n    priority: true\n  - country: Germany\n',
        encoding='utf-8',
    )

    # when
    loaded = profile.load_profile(path=path)

    # then
    assert [location.priority for location in loaded.locations] == [True, False]


def test_min_company_employees_is_loaded_and_defaults_to_none(tmp_path):
    """Checks that the minimum company size reaches the model, and that a file without it means no size check."""
    # given
    with_minimum = tmp_path / 'with.yaml'
    with_minimum.write_text('roles: [Engineer]\nlevels: [senior]\nmin_company_employees: 150\n', encoding='utf-8')
    without_minimum = tmp_path / 'without.yaml'
    without_minimum.write_text('roles: [Engineer]\nlevels: [senior]\n', encoding='utf-8')

    # when
    loaded_with = profile.load_profile(path=with_minimum)
    loaded_without = profile.load_profile(path=without_minimum)

    # then
    assert loaded_with.min_company_employees == 150
    assert loaded_without.min_company_employees is None
