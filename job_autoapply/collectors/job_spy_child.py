"""Child process of the JobSpy search: the table library memory is freed when it exits."""

import json
import sys


class SearchBlockedError(Exception):
    """The site gave no jobs and reported an error, usually because it blocks the server."""


def scrape_rows(
    site: str, search_term: str, location: str, country_indeed: str, results_wanted: int, hours_old: int
) -> list[dict]:
    """Run one read-only JobSpy search and return the rows with missing values as None."""
    import jobspy  # noqa: PLC0415 - imported here so only the child holds the library memory

    frame = jobspy.scrape_jobs(
        site_name=site,
        search_term=search_term,
        location=location,
        country_indeed=country_indeed,
        results_wanted=results_wanted,
        hours_old=hours_old,
        description_format='markdown',
        fetch_description=True,
        verbose=0,
    )
    errors = frame.attrs.get('errors')
    if frame.empty and errors:
        raise SearchBlockedError(f'{site} returned no jobs: {errors}')
    return json.loads(frame.to_json(orient='records', date_format='iso'))


def main() -> None:
    params = json.load(sys.stdin)
    real_stdout = sys.stdout
    sys.stdout = sys.stderr  # the library must not write into the result channel
    rows = scrape_rows(**params)
    json.dump(rows, real_stdout)


if __name__ == '__main__':
    main()
