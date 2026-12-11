import urllib.parse

import httpx


def safe_url(url: str | httpx.URL) -> str:
    """Drop the query string and fragment, because they can hold secrets."""
    parsed = urllib.parse.urlsplit(str(url))
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, '', ''))


def describe_error(error: Exception) -> str:
    """Describe an error for logs; HTTP errors show the status and the URL without its query."""
    if isinstance(error, httpx.HTTPStatusError):
        return f'{error.response.status_code} {safe_url(url=error.request.url)}'
    if isinstance(error, httpx.RequestError):
        return f'{type(error).__name__} {safe_url(url=error.request.url)}'
    return type(error).__name__
