import httpx

from job_autoapply import collectors, models, settings


def _collect(client):
    return collectors.COLLECTORS[models.SourceKind.LEVER](
        board=models.KnownBoard(source=models.SourceKind.LEVER, slug='initech', company='Initech'), client=client
    )


def test_lever_jobs_are_parsed_into_jobs(make_client):
    """Checks the field mapping from the board response to the common job model."""
    # when
    jobs = _collect(client=make_client())

    # then
    first = jobs[0]
    assert first.key == 'lever:Initech:l-1'
    assert first.title == 'Senior Backend Engineer'
    assert first.apply_url == 'https://jobs.lever.co/initech/l-1/apply'
    assert first.published_at is not None


def test_lever_description_includes_the_requirement_lists_and_extra_text(make_client):
    """Checks that list sections and the extra text are not lost, because they hold sponsorship and skills."""
    # when
    jobs = _collect(client=make_client())

    # then
    assert jobs[0].description == 'Build the core platform.\nRequirements\nPython\nSQL\nWe offer visa support.'


def test_lever_all_locations_are_joined_without_repeats(make_client):
    """Checks that a job open in several cities keeps all of them for location rules."""
    # when
    jobs = _collect(client=make_client())

    # then
    assert [job.location for job in jobs] == ['Berlin; Amsterdam', 'Remote']


def test_lever_object_response_means_the_board_does_not_exist():
    """Checks that a missing board gives no jobs, because Lever answers with an object instead of an error."""
    # given
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={'ok': False, 'error': 'not found'}))
    )

    # when
    jobs = _collect(client=client)

    # then
    assert jobs == []


def _paged_client(page_sizes: list[int], requests: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        page_size = page_sizes[len(requests) - 1] if len(requests) <= len(page_sizes) else 100
        skip = int(request.url.params['skip'])
        raw_jobs = [
            {'id': f'l-{skip + number}', 'text': 'Engineer', 'hostedUrl': f'https://jobs.lever.co/initech/{skip + number}'}
            for number in range(page_size)
        ]
        return httpx.Response(200, json=raw_jobs)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_lever_reads_pages_until_a_short_page():
    """Checks that all pages are read with skip and limit, and the short page ends the loop."""
    # given
    requests = []
    client = _paged_client(page_sizes=[100, 100, 30], requests=requests)

    # when
    jobs = _collect(client=client)

    # then
    assert len(jobs) == 230
    assert [(request.url.params['skip'], request.url.params['limit']) for request in requests] == [
        ('0', '100'),
        ('100', '100'),
        ('200', '100'),
    ]


def test_lever_stops_at_the_page_cap(monkeypatch):
    """Checks that a board with endless full pages is cut at the cap, to bound time and memory."""
    # given
    monkeypatch.setattr(settings, 'LEVER_MAX_PAGES_PER_BOARD', 3)
    requests = []
    client = _paged_client(page_sizes=[], requests=requests)

    # when
    jobs = _collect(client=client)

    # then
    assert len(requests) == 3
    assert len(jobs) == 300


def _eu_client(requests: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raw_jobs = [{'id': 'eu-1', 'text': 'Engineer', 'hostedUrl': 'https://jobs.eu.lever.co/wypoon/eu-1'}]
        return httpx.Response(200, json=raw_jobs)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_lever_eu_board_is_read_from_the_eu_api():
    """Checks that an EU board uses the EU API, because the US API answers with another board of the same slug."""
    # given
    requests = []
    board = models.KnownBoard(source=models.SourceKind.LEVER, slug='wypoon', company='Wypoon', region='eu')

    # when
    jobs = collectors.COLLECTORS[models.SourceKind.LEVER](board=board, client=_eu_client(requests=requests))

    # then
    assert [request.url.host for request in requests] == ['api.eu.lever.co']
    assert [job.apply_url for job in jobs] == ['https://jobs.eu.lever.co/wypoon/eu-1']


def test_lever_us_board_is_read_from_the_us_api():
    """Checks that a board without a region stays on the US API, so the EU change does not move old boards."""
    # given
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    # when
    _collect(client=httpx.Client(transport=httpx.MockTransport(handler)))

    # then
    assert [request.url.host for request in requests] == ['api.lever.co']
