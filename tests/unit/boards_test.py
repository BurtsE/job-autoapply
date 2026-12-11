import pytest

from job_autoapply import boards, models

GREENHOUSE = models.SourceKind.GREENHOUSE


@pytest.mark.parametrize(
    'url, expected',
    [
        ('https://boards.greenhouse.io/acme/jobs/123', boards.Board(GREENHOUSE, 'acme')),
        ('https://boards.greenhouse.io/acme', boards.Board(GREENHOUSE, 'acme')),
        ('https://boards.greenhouse.io/acme/', boards.Board(GREENHOUSE, 'acme')),
        ('http://boards.greenhouse.io/acme/jobs/123?gh_src=abc', boards.Board(GREENHOUSE, 'acme')),
        ('https://BOARDS.Greenhouse.io/acme/jobs/123', boards.Board(GREENHOUSE, 'acme')),
        ('https://job-boards.greenhouse.io/acme/jobs/123', boards.Board(GREENHOUSE, 'acme')),
        ('https://job-boards.eu.greenhouse.io/acme/jobs/123', boards.Board(GREENHOUSE, 'acme', 'eu')),
        ('https://boards-api.eu.greenhouse.io/v1/boards/acme', boards.Board(GREENHOUSE, 'acme', 'eu')),
        ('https://job-boards.eu.greenhouse.io/embed/job_app?for=acme&token=1', boards.Board(GREENHOUSE, 'acme', 'eu')),
        ('https://boards-api.greenhouse.io/v1/boards/acme/jobs/123', boards.Board(GREENHOUSE, 'acme')),
        ('https://boards-api.greenhouse.io/v1/boards/acme', boards.Board(GREENHOUSE, 'acme')),
        ('https://boards.greenhouse.io/embed/job_app?for=acme&token=123', boards.Board(GREENHOUSE, 'acme')),
        ('https://job-boards.greenhouse.io/embed/job_board?for=acme', boards.Board(GREENHOUSE, 'acme')),
        ('https://jobs.ashbyhq.com/globex/a1b2c3', boards.Board(models.SourceKind.ASHBY, 'globex')),
        ('https://jobs.ashbyhq.com/globex/a1b2c3/application?utm_source=x', boards.Board(models.SourceKind.ASHBY, 'globex')),
        ('https://jobs.ashbyhq.com/globex', boards.Board(models.SourceKind.ASHBY, 'globex')),
        ('https://jobs.lever.co/initech/l-1', boards.Board(models.SourceKind.LEVER, 'initech')),
        ('https://jobs.lever.co/initech/l-1/apply', boards.Board(models.SourceKind.LEVER, 'initech')),
        ('https://jobs.lever.co/initech', boards.Board(models.SourceKind.LEVER, 'initech')),
        ('https://jobs.eu.lever.co/initech/l-1', boards.Board(models.SourceKind.LEVER, 'initech', 'eu')),
        ('https://jobs.eu.lever.co/initech/l-1/apply', boards.Board(models.SourceKind.LEVER, 'initech', 'eu')),
        ('https://jobs.eu.lever.co/initech', boards.Board(models.SourceKind.LEVER, 'initech', 'eu')),
        ('https://api.eu.lever.co/v0/postings/initech?mode=json', boards.Board(models.SourceKind.LEVER, 'initech', 'eu')),
        ('https://acme.teamtailor.com/jobs/123-engineer', boards.Board(models.SourceKind.TEAMTAILOR, 'acme.teamtailor.com')),
        (
            'https://acme.teamtailor.com/jobs/123-engineer/applications/new',
            boards.Board(models.SourceKind.TEAMTAILOR, 'acme.teamtailor.com'),
        ),
        ('https://acme.factorial.com/job_posting/engineer-123', boards.Board(models.SourceKind.FACTORIAL, 'acme.factorial.com')),
        ('https://acme.factorialhr.com/job_posting/engineer-123', boards.Board(models.SourceKind.FACTORIAL, 'acme.factorial.com')),
        ('https://www.careers-page.com/acme/job/AB12CD34', boards.Board(models.SourceKind.MANATAL, 'acme')),
        ('https://www.careers-page.com/acme/job/AB12CD34/apply', boards.Board(models.SourceKind.MANATAL, 'acme')),
        ('https://careers-page.com/acme', boards.Board(models.SourceKind.MANATAL, 'acme')),
        ('https://acme.pinpointhq.com/en/postings/6fc547ee', boards.Board(models.SourceKind.PINPOINT, 'acme')),
        ('https://acme.pinpointhq.com/postings/6fc547ee', boards.Board(models.SourceKind.PINPOINT, 'acme')),
        (
            'https://acme.pinpointhq.com/en/postings/6fc547ee/applications/new',
            boards.Board(models.SourceKind.PINPOINT, 'acme'),
        ),
        ('https://acme.breezy.hr/p/1df497222680-automation-tester', boards.Board(models.SourceKind.BREEZY, 'acme')),
        ('https://acme.breezy.hr/p/1df497222680-automation-tester/apply', boards.Board(models.SourceKind.BREEZY, 'acme')),
    ],
)
def test_known_ats_link_gives_its_board(url, expected):
    """Checks every link shape of the supported ATS platforms, so discovery finds the board."""
    # when
    actual = boards.board_from_url(url=url)

    # then
    assert actual == expected


@pytest.mark.parametrize(
    'url',
    [
        '',
        'not a url',
        'https://example.com/acme/jobs/1',
        'https://jobs.acme.example/jobs/123-engineer',
        'https://acme.teamtailor.com/jobs',
        'https://acme.teamtailor.com/about',
        'https://teamtailor.com/jobs/123-engineer',
        'https://acme.factorial.com/',
        'https://acme.factorial.com/job_posting',
        'https://www.factorialhr.com/blog/post',
        'https://jobs.acme.example/job_posting/engineer-123',
        'https://www.careers-page.com/',
        'https://www.careers-page.com/acme/privacy-policy',
        'https://www.careers-page.com/api/v1.0/c/acme/jobs/',
        'https://acme.pinpointhq.com/',
        'https://acme.pinpointhq.com/en/about',
        'https://pinpointhq.com/postings/6fc547ee',
        'https://acme.breezy.hr/',
        'https://acme.breezy.hr/json',
        'https://breezy.hr/p/1df497222680-automation-tester',
        'https://www.arbeitnow.com/jobs/acme-engineer-berlin-1',
        'https://boards.greenhouse.io',
        'https://boards.greenhouse.io/',
        'https://boards.greenhouse.io/embed/job_app',
        'https://boards.greenhouse.io/embed/job_app?for=',
        'https://boards.greenhouse.io/embed/job_app?token=123',
        'https://boards-api.greenhouse.io/v1/boards',
        'https://boards-api.greenhouse.io/v1/other/acme',
        'https://boards-api.greenhouse.io/acme',
        'https://jobs.ashbyhq.com',
        'https://jobs.lever.co/',
        'https://evil.com/boards.greenhouse.io/acme',
        'https://boards.greenhouse.io.evil.com/acme',
        'https://notjobs.lever.co/initech',
        'https://jobs.eu.lever.co/',
        'https://api.eu.lever.co/v0/postings',
        'https://api.eu.lever.co/v1/other/initech',
        'ftp://jobs.lever.co/initech',
        'mailto:jobs@lever.co',
    ],
)
def test_other_links_give_no_board(url):
    """Checks that links to other sites or without a company never create a board."""
    # when
    actual = boards.board_from_url(url=url)

    # then
    assert actual is None


def test_url_that_cannot_be_parsed_has_no_board():
    """Checks that a malformed link in a page does not crash the page scan."""
    # when
    actual = boards.board_from_url(url='http://[invalid')

    # then
    assert actual is None
