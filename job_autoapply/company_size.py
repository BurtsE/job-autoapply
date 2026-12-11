import re

from . import llm, models, submit_command

BATCH_SIZE = 40
AD_CHARACTERS = 800
UNKNOWN_SIZE_REASON = "company size unknown"

PROMPT = """You check the size of companies for a job seeker who wants to work only at a company with at least {min_employees} employees.
For each company below, tell how many people work there now.
- Use what you know about the company and the text of its job ad, for example "a team of 40" or "2,000 people worldwide".
- The careers page address helps to tell apart companies with similar names.
- employees: your best estimate of the number of people who work there now, or null if you do not know the company and the ad gives no hint. Do not guess from the job title alone.
- evidence: one short sentence: what you know about the company, or the words of the ad.
Return one entry for every company, with the name exactly as given.

Companies:
{companies}
"""

SCHEMA = {
    'type': 'object',
    'properties': {
        'companies': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'name': {'type': 'string'},
                    'employees': {'type': ['integer', 'null']},
                    'evidence': {'type': 'string'},
                },
                'required': ['name', 'employees', 'evidence'],
                'additionalProperties': False,
            },
        },
    },
    'required': ['companies'],
    'additionalProperties': False,
}


def _describe(job: models.Job) -> str:
    ad = re.sub(r'\s+', ' ', job.description).strip()[:AD_CHARACTERS]
    return f"- name: {job.company}\n  careers page: {job.apply_url}\n  job ad: {ad}"


def estimate(jobs: list[models.Job], min_employees: int, llm_client: llm.Llm) -> dict[str, models.CompanySize]:
    """Ask once for the size of the companies of the jobs; keep only the names that were asked."""
    prompt = PROMPT.format(min_employees=min_employees, companies='\n\n'.join(_describe(job=job) for job in jobs))
    answer = llm_client.ask_json(prompt=prompt, schema=SCHEMA)
    asked = {submit_command.normalize_company(name=job.company) for job in jobs}
    sizes = {}
    for entry in answer['companies']:
        company = submit_command.normalize_company(name=entry['name'])
        if company in asked:
            sizes[company] = models.CompanySize(employees=entry['employees'], evidence=entry['evidence'])
    return sizes


def too_small_reason(size: models.CompanySize, min_employees: int) -> str | None:
    """Return why the company is too small, or None when it is big enough."""
    if size.employees is None:
        return UNKNOWN_SIZE_REASON
    if size.employees < min_employees:
        return f"company has about {size.employees} employees"
    return None
