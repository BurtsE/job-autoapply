import httpx

from job_autoapply import collectors, models


def _collect(client):
    return collectors.COLLECTORS[models.SourceKind.ASHBY](
        board=models.KnownBoard(source=models.SourceKind.ASHBY, slug='globex', company='Globex'), client=client
    )


def test_ashby_jobs_are_parsed_into_jobs(make_client):
    """Checks the field mapping from the board response to the common job model."""
    # when
    jobs = _collect(client=make_client())

    # then
    first = jobs[0]
    assert first.key == 'ashby:Globex:a1b2c3'
    assert first.title == 'Staff Software Engineer'
    assert first.description == 'Build the core platform.\nWork with a small team.'
    assert first.apply_url == 'https://jobs.ashbyhq.com/globex/a1b2c3/application'
    assert first.published_at is not None


def test_ashby_unlisted_jobs_are_skipped(make_client):
    """Checks that jobs hidden from the public board are not collected."""
    # when
    jobs = _collect(client=make_client())

    # then
    assert [job.external_id for job in jobs] == ['a1b2c3', 'd4e5f6']


def test_ashby_secondary_locations_are_joined_with_main_location(make_client):
    """Checks that a job open in several cities keeps all of them for location rules."""
    # when
    jobs = _collect(client=make_client())

    # then
    assert [job.location for job in jobs] == ['Berlin; Amsterdam; Lisbon', 'Remote']


def test_ashby_highest_yearly_salary_and_its_currency_are_structured():
    """Checks that only yearly salary components count and the best one is taken."""
    # given
    raw_job = {
        'id': 'x1',
        'title': 'Engineer',
        'applyUrl': 'https://jobs.ashbyhq.com/globex/x1/application',
        'compensation': {
            'compensationTiers': [
                {
                    'components': [
                        {'compensationType': 'Salary', 'interval': '1 YEAR', 'currencyCode': 'EUR', 'maxValue': 90000},
                        {'compensationType': 'Salary', 'interval': '1 HOUR', 'currencyCode': 'EUR', 'maxValue': 900},
                        {'compensationType': 'EquityPercentage', 'interval': '1 YEAR', 'currencyCode': 'EUR', 'maxValue': 5},
                    ]
                },
                {
                    'components': [
                        {'compensationType': 'Salary', 'interval': '1 YEAR', 'currencyCode': 'EUR', 'maxValue': 110000}
                    ]
                },
            ]
        },
    }
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={'jobs': [raw_job]})))

    # when
    [job] = _collect(client=client)

    # then
    assert (job.max_yearly_salary, job.salary_currency) == (110000, 'EUR')
