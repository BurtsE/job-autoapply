"""Opt-in Greenhouse Job Board API submissions for a single authorized US board."""
import pathlib
import re

import attr
import httpx
import yaml

from . import applications, boards, models, settings
from .collectors import greenhouse

CONTACT = ('first_name', 'last_name', 'email', 'phone')
DOCUMENTS = {'resume': applications.CV_PDF_NAME, 'cover_letter': applications.COVER_LETTER_PDF_NAME}


def enabled(job: models.Job) -> bool:
    return bool(
        job.source == models.SourceKind.GREENHOUSE
        and job.source in settings.AUTO_SUBMIT_SOURCES
        and settings.GREENHOUSE_JOB_BOARD_API_KEY
        and job.ats_board_slug == settings.GREENHOUSE_SUBMIT_BOARD
        and re.fullmatch(r'[a-zA-Z0-9_-]+', settings.GREENHOUSE_SUBMIT_BOARD)
        and job.ats_board_region in (None, boards.REGION_US)
        and re.fullmatch(r'[0-9]+', job.external_id)
    )


class NeedsReview(Exception):
    """The basic application schema does not cover this post."""


@attr.s(auto_attribs=True)
class Submission:
    url: str
    data: dict[str, str] = attr.Factory(dict)
    files: dict[str, tuple[str, bytes, str]] = attr.Factory(dict)

    def send(self, client: httpx.Client) -> models.ApplicationStatus:
        """A lost response may mean a successful submission. Never retry a POST."""
        try:
            response = client.post(
                self.url, data=self.data, files=self.files, follow_redirects=False,
                auth=httpx.BasicAuth(settings.GREENHOUSE_JOB_BOARD_API_KEY, ''),
            )
            if response.status_code in (400, 401, 403, 404, 422, 429):
                return models.ApplicationStatus.MANUAL
            if response.status_code in (200, 201):
                result = response.json()
                if not isinstance(result, dict) or result.get('errors') or result.get('error'):
                    return models.ApplicationStatus.UNCONFIRMED
                if result.get('success') is True or (
                    isinstance(result.get('success'), str) and result['success'].strip()
                ):
                    return models.ApplicationStatus.SENT
        except (httpx.HTTPError, ValueError):
            pass
        return models.ApplicationStatus.UNCONFIRMED


def prepare(job: models.Job, answers_text: str, directory: pathlib.Path, client: httpx.Client) -> Submission:
    """Greenhouse does not validate all required questions. Stop on unknown requirements."""
    if not enabled(job):
        raise NeedsReview
    url = greenhouse.JOB_URL.format(slug=job.ats_board_slug, job_id=job.external_id)
    try:
        response = client.get(url, params={'questions': 'true'}, follow_redirects=False)
        response.raise_for_status()
        post = response.json()
        answers = yaml.safe_load(answers_text)
        if not isinstance(post, dict) or not isinstance(answers, dict) or str(post.get('id')) != job.external_id:
            raise NeedsReview
        if post.get('absolute_url') != job.apply_url:
            raise NeedsReview
        if any(post.get(name) for name in ('location_questions', 'compliance', 'data_compliance', 'demographic_questions')):
            raise NeedsReview
        submission = Submission(url)
        for question in post['questions']:
            answered = False
            for field in question['fields']:
                name = field['name']
                if name in CONTACT and field['type'] == 'input_text':
                    value = answers.get(name)
                    if isinstance(value, str) and value.strip() and len(value) <= 255:
                        submission.data[name] = value.strip()
                        answered = True
                elif name in DOCUMENTS and field['type'] == 'input_file':
                    path = directory / DOCUMENTS[name]
                    if path.is_file() and path.stat().st_size:
                        submission.files[name] = (path.name, path.read_bytes(), 'application/pdf')
                        answered = True
                if answered:
                    break
            if question['required'] is not False and not answered:
                raise NeedsReview
        if not all(name in submission.data for name in CONTACT[:3]) or 'resume' not in submission.files:
            raise NeedsReview
        return submission
    except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
        raise NeedsReview from error
