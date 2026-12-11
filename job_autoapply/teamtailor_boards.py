import logging
import xml.etree.ElementTree

import httpx

from . import models, safe_log, store
from .collectors import teamtailor

log = logging.getLogger(__name__)

SEED_NAMES = (
    'lunar',
    'tibber',
    'instabee',
    'polestar',
    'schibsted',
    'vipps',
    'anyfin',
    'qliro',
    'hedvig',
    'templafy',
    'jobandtalent',
    'seedtag',
    'payfit',
    'swile',
    'mathem',
)
ACCOUNT_URL = 'https://{name}.teamtailor.com/'


def _career_host(name: str, client: httpx.Client) -> str:
    """Follow the redirect of the account address to the career site host."""
    response = client.get(ACCOUNT_URL.format(name=name), follow_redirects=True)
    response.raise_for_status()
    return response.url.host


def _company_name(name: str, feed: bytes) -> str:
    """Use the title of the feed; the account name is the fallback."""
    title = xml.etree.ElementTree.fromstring(feed).findtext('channel/title')
    return title.strip() if title and title.strip() else name.title()


def add_seed_boards(names: list[str], job_store: store.JobStore, client: httpx.Client) -> list[str]:
    """Add the career sites of the given account names as boards and return the names of the new ones.

    A name whose career site or feed does not answer is skipped.
    """
    added: list[str] = []
    for name in names:
        try:
            host = _career_host(name=name, client=client)
            response = client.get(teamtailor.RSS_URL.format(host=host))
            response.raise_for_status()
            company = _company_name(name=name, feed=response.content)
        except (httpx.HTTPError, xml.etree.ElementTree.ParseError) as error:
            log.warning("teamtailor board skipped name=%s error=%s", name, safe_log.describe_error(error=error))
            continue
        is_new = job_store.add_board(
            source=models.SourceKind.TEAMTAILOR, slug=host, company=company, origin=models.BoardOrigin.SEED
        )
        if is_new:
            added.append(name)
    return added
