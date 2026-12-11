import email.utils
import re
import urllib.parse
import xml.etree.ElementTree

import httpx

from job_autoapply import models

from . import constants, html_text

RSS_URL = 'https://{host}/jobs.rss'
LOCATION_NAME_TAG = '{https://teamtailor.com/locations}name'
JOB_PATH_PATTERN = re.compile(r'^/jobs/(\d+)(?:-|$)')


def _external_id(link: str) -> str | None:
    """Return the numeric job id of a job link."""
    match = JOB_PATH_PATTERN.match(urllib.parse.urlsplit(link).path)
    return match.group(1) if match is not None else None


def _join_locations(item: xml.etree.ElementTree.Element) -> str:
    names = [(element.text or '').strip() for element in item.iter(LOCATION_NAME_TAG)]
    return constants.LOCATION_SEPARATOR.join(dict.fromkeys(name for name in names if name))


def _parse_job(company: str, item: xml.etree.ElementTree.Element) -> models.Job | None:
    link = (item.findtext('link') or '').strip()
    external_id = _external_id(link=link)
    if external_id is None:
        return None
    published = (item.findtext('pubDate') or '').strip()
    return models.Job(
        source=models.SourceKind.TEAMTAILOR,
        company=company,
        external_id=external_id,
        title=(item.findtext('title') or '').strip(),
        location=_join_locations(item=item),
        description=html_text.html_to_text(escaped_html=item.findtext('description') or ''),
        apply_url=link,
        published_at=email.utils.parsedate_to_datetime(published) if published else None,
    )


def parse_feed(company: str, feed: bytes) -> list[models.Job]:
    """Turn the RSS feed of a career site into jobs; an item without a job id is skipped."""
    root = xml.etree.ElementTree.fromstring(feed)
    jobs = (_parse_job(company=company, item=item) for item in root.iter('item'))
    return [job for job in jobs if job is not None]


def collect(board: models.KnownBoard, client: httpx.Client) -> list[models.Job]:
    """Read the feed of the career site; the board slug is its host."""
    response = client.get(RSS_URL.format(host=board.slug))
    response.raise_for_status()
    return parse_feed(company=board.company, feed=response.content)
