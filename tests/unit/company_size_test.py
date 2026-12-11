from job_autoapply import company_size, models


def _job(company: str = 'Acme', description: str = 'text') -> models.Job:
    return models.Job(
        source=models.SourceKind.GREENHOUSE,
        company=company,
        external_id='1',
        title='Engineer',
        location='Berlin',
        description=description,
        apply_url=f'https://jobs.example.com/{company.lower()}/1',
    )


def test_prompt_lists_the_name_the_careers_page_and_the_cut_ad_and_the_minimum(make_fake_llm):
    """Checks that the model gets what it needs to tell similar companies apart."""
    # given
    long_ad = 'We are\n a team   of 40. ' + 'x' * 2000
    fake_llm = make_fake_llm([], company_sizes=[{'companies': []}])

    # when
    company_size.estimate(jobs=[_job(description=long_ad)], min_employees=150, llm_client=fake_llm)

    # then
    [prompt] = fake_llm.prompts
    assert 'at least 150 employees' in prompt
    assert '- name: Acme\n  careers page: https://jobs.example.com/acme/1\n  job ad: We are a team of 40. xxx' in prompt
    assert 'x' * company_size.AD_CHARACTERS not in prompt


def test_name_the_model_changed_is_ignored(make_fake_llm):
    """Checks that an answer for a name that was not asked cannot be stored under another company."""
    # given
    fake_llm = make_fake_llm(
        [],
        company_sizes=[
            {
                'companies': [
                    {'name': ' ACME ', 'employees': 500, 'evidence': 'known'},
                    {'name': 'Acme Inc', 'employees': 10, 'evidence': 'other'},
                ]
            }
        ],
    )

    # when
    sizes = company_size.estimate(jobs=[_job()], min_employees=150, llm_client=fake_llm)

    # then
    assert sizes == {'acme': models.CompanySize(employees=500, evidence='known')}


def test_company_below_the_minimum_is_too_small():
    """Checks that a smaller company gets a reason with its size."""
    # when
    reason = company_size.too_small_reason(size=models.CompanySize(employees=40, evidence=''), min_employees=150)

    # then
    assert reason == "company has about 40 employees"


def test_company_of_unknown_size_is_too_small():
    """Checks that an unknown size counts as too small."""
    # when
    reason = company_size.too_small_reason(size=models.CompanySize(employees=None, evidence=''), min_employees=150)

    # then
    assert reason == company_size.UNKNOWN_SIZE_REASON


def test_company_with_exactly_the_minimum_is_big_enough():
    """Checks the border: the minimum itself passes."""
    # when
    reason = company_size.too_small_reason(size=models.CompanySize(employees=150, evidence=''), min_employees=150)

    # then
    assert reason is None
