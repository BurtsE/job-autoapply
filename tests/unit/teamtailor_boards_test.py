import httpx
import pytest

from job_autoapply import models, store, teamtailor_boards

FEED = b'<rss><channel><title>Acme Bank</title></channel></rss>'


class FakeTeamtailor:
    """Redirect an account address to its career host and answer the feed; unknown hosts answer 404."""

    def __init__(self, career_hosts: dict[str, str]):
        self.career_hosts = career_hosts

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host.endswith('.teamtailor.com') and request.url.path == '/':
            target = self.career_hosts.get(host.removesuffix('.teamtailor.com'))
            if target is None:
                return httpx.Response(404)
            if target == host:
                return httpx.Response(200)
            return httpx.Response(301, headers={'location': f'https://{target}/'})
        if host in self.career_hosts.values():
            return httpx.Response(200, content=FEED if request.url.path == '/jobs.rss' else b'')
        return httpx.Response(404)


@pytest.fixture
def job_store(tmp_path) -> store.JobStore:
    return store.JobStore(path=tmp_path / 'state.sqlite3')


def test_account_name_becomes_a_board_of_its_career_host(job_store):
    """Checks that the redirect target, not the account address, is stored as the board."""
    # given
    client = FakeTeamtailor(career_hosts={'acme': 'jobs.acme.example'}).client()

    # when
    added = teamtailor_boards.add_seed_boards(names=['acme'], job_store=job_store, client=client)

    # then
    assert added == ['acme']
    [board] = job_store.boards()
    assert (board.source, board.slug, board.company) == (models.SourceKind.TEAMTAILOR, 'jobs.acme.example', 'Acme Bank')


def test_account_without_a_custom_domain_keeps_its_own_host(job_store):
    """Checks that an account with no redirect is stored under its teamtailor.com host."""
    # given
    client = FakeTeamtailor(career_hosts={'acme': 'acme.teamtailor.com'}).client()

    # when
    teamtailor_boards.add_seed_boards(names=['acme'], job_store=job_store, client=client)

    # then
    assert [board.slug for board in job_store.boards()] == ['acme.teamtailor.com']


def test_name_with_no_answer_is_skipped_and_the_next_name_is_still_added(job_store):
    """Checks that one dead name does not stop the rest."""
    # given
    client = FakeTeamtailor(career_hosts={'good': 'jobs.good.example'}).client()

    # when
    added = teamtailor_boards.add_seed_boards(names=['dead', 'good'], job_store=job_store, client=client)

    # then
    assert added == ['good']


def test_known_board_is_not_added_twice(job_store):
    """Checks that running the command again adds nothing."""
    # given
    client = FakeTeamtailor(career_hosts={'acme': 'jobs.acme.example'}).client()
    teamtailor_boards.add_seed_boards(names=['acme'], job_store=job_store, client=client)

    # when
    added = teamtailor_boards.add_seed_boards(names=['acme'], job_store=job_store, client=client)

    # then
    assert added == []
    assert len(job_store.boards()) == 1
