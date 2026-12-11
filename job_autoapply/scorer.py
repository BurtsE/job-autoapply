import enum
import logging
import re

import attr

from . import job_filter, llm, models

log = logging.getLogger(__name__)

NO_SPONSORSHIP_REASON = "no visa sponsorship"
MIN_QUOTE_WORDS = 3
MAX_DESCRIPTION_CHARACTERS = 6000
SPONSORSHIP_WORD_PATTERN = re.compile(r'(?<!\w)(sponsor\w*|visas?|work permits?|relocation support)(?!\w)')
NEGATION_PATTERN = re.compile(r"(?<!\w)(no|not|unable|cannot|without|unfortunately|\w+n['\u2019]t)(?!\w)")
QUOTE_CHARACTERS = '"\'`\u201c\u201d\u2018\u2019'

PROMPT_TEMPLATE = """\
You help a candidate choose jobs abroad. Score how well the candidate fits the job below.

Rules:
- Score from 0 (no fit) to 100 (excellent fit). Use the CV and the profile.
- Lower the score if the job states a salary below the candidate's minimum.
- Report whether the job offers visa sponsorship: offered, not_offered or not_mentioned.
  - Answer not_offered ONLY if the job text explicitly says that the company does not or cannot sponsor
    visas or work permits, for example "we do not offer visa sponsorship", "unable to sponsor" or
    "no visa sponsorship". Put the exact sentence from the job text in sponsorship_evidence.
  - A general statement such as "applicants must be authorized to work in the country" or "must have
    the right to work" is NOT a refusal. Answer not_mentioned, or offered if sponsorship is offered.
  - If the job says nothing about it, answer not_mentioned and leave sponsorship_evidence empty.
- List red flags, for example a mismatch in seniority or skills. Use an empty list if there are none.
- Explain the score in one or two short sentences.

Candidate CV:
{cv_text}

Candidate target roles: {roles}
Candidate target levels: {levels}
Job location matched in the profile: {location_name}
Minimum gross salary there: {salary}
Visa needed there: {visa_needed}

Job to score:
Company: {company}
Title: {title}
Location: {job_location}
Description:
{description}
"""

SCORE_SCHEMA = {
    'type': 'object',
    'properties': {
        'score': {'type': 'integer', 'minimum': 0, 'maximum': 100},
        'reason': {'type': 'string'},
        'red_flags': {'type': 'array', 'items': {'type': 'string'}},
        'sponsorship': {'type': 'string', 'enum': ['offered', 'not_offered', 'not_mentioned']},
        'sponsorship_evidence': {'type': 'string'},
    },
    'required': ['score', 'reason', 'red_flags', 'sponsorship', 'sponsorship_evidence'],
    'additionalProperties': False,
}


class Sponsorship(enum.StrEnum):
    OFFERED = 'offered'
    NOT_OFFERED = 'not_offered'
    NOT_MENTIONED = 'not_mentioned'


@attr.s(kw_only=True, auto_attribs=True)
class ScoreResult:
    score: int
    reason: str
    red_flags: list[str]
    sponsorship: Sponsorship
    sponsorship_evidence: str


def _build_prompt(job: models.Job, profile: models.Profile, cv_text: str) -> str:
    location = job_filter.matching_location(job=job, profile=profile)
    return PROMPT_TEMPLATE.format(
        cv_text=cv_text,
        roles=', '.join(profile.roles),
        levels=', '.join(profile.levels),
        location_name=job_filter.location_name(location=location),
        salary=job_filter.salary_text(location=location),
        visa_needed='yes' if location is not None and location.visa_needed else 'no',
        company=job.company,
        title=job.title,
        job_location=job.location,
        description=job.description[:MAX_DESCRIPTION_CHARACTERS],
    )


def score(job: models.Job, profile: models.Profile, cv_text: str, llm: llm.Llm) -> ScoreResult:
    answer = llm.ask_json(prompt=_build_prompt(job=job, profile=profile, cv_text=cv_text), schema=SCORE_SCHEMA)
    return ScoreResult(
        score=answer['score'],
        reason=answer['reason'],
        red_flags=answer['red_flags'],
        sponsorship=Sponsorship(answer['sponsorship']),
        sponsorship_evidence=answer['sponsorship_evidence'],
    )


def _normalize(text: str) -> str:
    return ' '.join(text.lower().split())


def _is_quoted_from(evidence: str, description: str) -> bool:
    """Check that the model quoted the job text, because it sometimes invents a refusal."""
    quote = _normalize(evidence).strip(QUOTE_CHARACTERS).rstrip('.').strip(QUOTE_CHARACTERS).strip()
    return quote in _normalize(description) and _is_refusal_sentence(quote=quote)


def _is_refusal_sentence(quote: str) -> bool:
    """A refusal names sponsorship and denies it; a short or unrelated quote is the model's invention."""
    return (
        len(quote.split()) >= MIN_QUOTE_WORDS
        and SPONSORSHIP_WORD_PATTERN.search(quote) is not None
        and NEGATION_PATTERN.search(quote) is not None
    )


def rejection_reason(result: ScoreResult, job: models.Job, profile: models.Profile) -> str | None:
    """Return why a scored job must still be rejected: an explicit refusal of a visa where a visa is needed."""
    location = job_filter.matching_location(job=job, profile=profile)
    if result.sponsorship != Sponsorship.NOT_OFFERED or location is None or not location.visa_needed:
        return None
    if not _is_quoted_from(evidence=result.sponsorship_evidence, description=job.description):
        log.info("refusal not found in job text, job is kept job=%s", job.key)
        return None
    return NO_SPONSORSHIP_REASON
