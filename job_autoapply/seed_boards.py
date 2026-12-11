import collections.abc
import logging
import pathlib

import attr
import httpx

from . import models, safe_log, store
from .collectors import breezy, factorial, manatal, pinpoint

log = logging.getLogger(__name__)


@attr.s(kw_only=True, auto_attribs=True)
class SeedBoard:
    slug: str
    company: str


FACTORIAL_ACCOUNT_URL = 'https://{name}.factorialhr.com/'


def _factorial_board(name: str, client: httpx.Client) -> SeedBoard:
    """Follow the redirect of the account address to the career site host; the page title names the company."""
    response = client.get(FACTORIAL_ACCOUNT_URL.format(name=name), follow_redirects=True)
    response.raise_for_status()
    host = response.url.host
    return SeedBoard(slug=host, company=factorial.company_name(host=host, page=response.text))


def _manatal_board(name: str, client: httpx.Client) -> SeedBoard:
    return SeedBoard(slug=name, company=manatal.company_name(slug=name, client=client))


def _pinpoint_board(name: str, client: httpx.Client) -> SeedBoard:
    """The list must answer too, because an address of another kind of site can answer the home page."""
    response = client.get(pinpoint.POSTINGS_URL.format(slug=name))
    response.raise_for_status()
    return SeedBoard(slug=name, company=pinpoint.company_name(slug=name, client=client))


def _breezy_board(name: str, client: httpx.Client) -> SeedBoard:
    return SeedBoard(slug=name, company=breezy.company_name(slug=name, client=client))


FINDERS: dict[models.SourceKind, collections.abc.Callable[[str, httpx.Client], SeedBoard]] = {
    models.SourceKind.FACTORIAL: _factorial_board,
    models.SourceKind.MANATAL: _manatal_board,
    models.SourceKind.PINPOINT: _pinpoint_board,
    models.SourceKind.BREEZY: _breezy_board,
}


def read_names(path: pathlib.Path) -> list[str]:
    """Read board names from a file, one per line; empty lines and `#` comments are skipped."""
    lines = (line.strip() for line in path.read_text(encoding='utf-8').splitlines())
    return [line for line in lines if line and not line.startswith('#')]


def add_seed_boards(
    source: models.SourceKind, names: list[str], job_store: store.JobStore, client: httpx.Client
) -> list[str]:
    """Add the boards of the given names and return the names of the new ones.

    A name whose board does not answer is skipped.
    """
    added: list[str] = []
    for name in names:
        try:
            board = FINDERS[source](name, client)
        except httpx.HTTPError as error:
            log.warning("seed board skipped source=%s name=%s error=%s", source, name, safe_log.describe_error(error=error))
            continue
        is_new = job_store.add_board(
            source=source, slug=board.slug, company=board.company, origin=models.BoardOrigin.SEED
        )
        if is_new:
            added.append(name)
    return added
