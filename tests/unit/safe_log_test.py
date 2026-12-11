import httpx
import pytest

from job_autoapply import safe_log


@pytest.mark.parametrize(
    'url, expected',
    [
        ('https://api.adzuna.com/v1/api/jobs/nl/search/1?app_id=a&app_key=secret', 'https://api.adzuna.com/v1/api/jobs/nl/search/1'),
        ('https://example.com/path#fragment', 'https://example.com/path'),
        ('https://example.com', 'https://example.com'),
    ],
)
def test_safe_url_keeps_scheme_host_and_path_only(url, expected):
    """Checks that the query string, which can hold keys, never reaches the logs."""
    # when
    actual = safe_log.safe_url(url=url)

    # then
    assert actual == expected


def test_status_error_is_described_by_status_and_url_without_query():
    """Checks that the error text of httpx, which has the full URL, is not used in logs."""
    # given
    request = httpx.Request('GET', 'https://api.example.com/search?app_key=secret')
    error = httpx.HTTPStatusError('failed', request=request, response=httpx.Response(401, request=request))

    # when
    description = safe_log.describe_error(error=error)

    # then
    assert description == '401 https://api.example.com/search'


def test_request_error_is_described_by_type_and_url_without_query():
    """Checks that network errors hide the query string too."""
    # given
    request = httpx.Request('GET', 'https://api.example.com/search?app_key=secret')

    # when
    description = safe_log.describe_error(error=httpx.ConnectError('refused', request=request))

    # then
    assert description == 'ConnectError https://api.example.com/search'


def test_other_errors_are_described_by_class_only():
    """Checks that the text of an unknown error, which may hold data or secrets, is not logged."""
    # when
    description = safe_log.describe_error(error=KeyError('api_key=secret'))

    # then
    assert description == 'KeyError'
