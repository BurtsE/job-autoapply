import httpx
import pytest

from job_autoapply import models, seed_boards, store

FACTORIAL_PAGE = '<html><head><title>\nAcme Bank - Jobs\n</title></head><body></body></html>'


@pytest.fixture
def job_store(tmp_path) -> store.JobStore:
    return store.JobStore(path=tmp_path / 'state.sqlite3')


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _factorial_handler(request: httpx.Request) -> httpx.Response:
    """Redirect the old account address to the current host; unknown accounts answer 404."""
    if request.url.host == 'acme.factorialhr.com':
        return httpx.Response(301, headers={'location': 'https://acme.factorial.com/'})
    if request.url.host == 'acme.factorial.com':
        return httpx.Response(200, text=FACTORIAL_PAGE)
    return httpx.Response(404)


def test_factorial_name_becomes_a_board_of_its_current_host_with_the_company_from_the_page_title(job_store):
    """Checks that the redirect target, not the old account address, is stored as the board."""
    # when
    added = seed_boards.add_seed_boards(
        source=models.SourceKind.FACTORIAL, names=['acme'], job_store=job_store, client=_client(_factorial_handler)
    )

    # then
    assert added == ['acme']
    [board] = job_store.boards()
    assert (board.source, board.slug, board.company) == (models.SourceKind.FACTORIAL, 'acme.factorial.com', 'Acme Bank')


def test_manatal_name_becomes_a_board_with_the_company_name_of_the_career_page(job_store):
    """Checks that the career page name, not the slug, is stored as the company."""

    # given
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == '/api/v1.0/c/acme-staffing/':
            return httpx.Response(200, json={'name': 'Acme Staffing', 'logo': None})
        return httpx.Response(404, json={'detail': 'No ClientPortalSettings matches the given query.'})

    # when
    added = seed_boards.add_seed_boards(
        source=models.SourceKind.MANATAL, names=['dead', 'acme-staffing'], job_store=job_store, client=_client(handler)
    )

    # then
    assert added == ['acme-staffing']
    [board] = job_store.boards()
    assert (board.source, board.slug, board.company) == (models.SourceKind.MANATAL, 'acme-staffing', 'Acme Staffing')


def test_pinpoint_name_becomes_a_board_with_the_company_name_of_the_home_page_title(job_store):
    """Checks that the company comes from the title of the career site, and a name whose list does not answer is skipped."""

    # given
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host != 'acme.pinpointhq.com':
            return httpx.Response(404)
        if request.url.path == '/postings.json':
            return httpx.Response(200, json={'data': []})
        return httpx.Response(200, text='<html><head><title>Jobs at Acme Bank | Acme Bank Careers</title></head></html>')

    # when
    added = seed_boards.add_seed_boards(
        source=models.SourceKind.PINPOINT, names=['dead', 'acme'], job_store=job_store, client=_client(handler)
    )

    # then
    assert added == ['acme']
    [board] = job_store.boards()
    assert (board.source, board.slug, board.company) == (models.SourceKind.PINPOINT, 'acme', 'Acme Bank')


def test_breezy_name_becomes_a_board_with_the_company_name_of_its_first_job(job_store):
    """Checks that the company comes from the list, and a board that is not there is skipped."""

    # given
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'acme.breezy.hr':
            return httpx.Response(200, json=[{'id': '1', 'company': {'name': 'Acme Bank'}}])
        return httpx.Response(404)

    # when
    added = seed_boards.add_seed_boards(
        source=models.SourceKind.BREEZY, names=['dead', 'acme'], job_store=job_store, client=_client(handler)
    )

    # then
    assert added == ['acme']
    [board] = job_store.boards()
    assert (board.source, board.slug, board.company) == (models.SourceKind.BREEZY, 'acme', 'Acme Bank')


def test_breezy_board_with_no_jobs_keeps_its_slug_as_the_company(job_store):
    """Checks that an empty list is still a board, because jobs can come later."""
    # when
    seed_boards.add_seed_boards(
        source=models.SourceKind.BREEZY,
        names=['quiet'],
        job_store=job_store,
        client=_client(lambda request: httpx.Response(200, json=[])),
    )

    # then
    assert [board.company for board in job_store.boards()] == ['quiet']


def test_name_with_no_answer_is_skipped_and_the_next_name_is_still_added(job_store):
    """Checks that one dead name does not stop the rest."""
    # when
    added = seed_boards.add_seed_boards(
        source=models.SourceKind.FACTORIAL,
        names=['dead', 'acme'],
        job_store=job_store,
        client=_client(_factorial_handler),
    )

    # then
    assert added == ['acme']


def test_known_board_is_not_added_twice(job_store):
    """Checks that running the command again adds nothing."""
    # given
    client = _client(_factorial_handler)
    seed_boards.add_seed_boards(source=models.SourceKind.FACTORIAL, names=['acme'], job_store=job_store, client=client)

    # when
    added = seed_boards.add_seed_boards(
        source=models.SourceKind.FACTORIAL, names=['acme'], job_store=job_store, client=client
    )

    # then
    assert added == []
    assert len(job_store.boards()) == 1


def test_names_file_skips_empty_lines_and_comments(tmp_path):
    """Checks the file format of the board names."""
    # given
    path = tmp_path / 'names.txt'
    path.write_text('# list\nacme\n\n  globex  \n', encoding='utf-8')

    # when
    names = seed_boards.read_names(path=path)

    # then
    assert names == ['acme', 'globex']
