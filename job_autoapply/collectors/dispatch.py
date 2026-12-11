import collections.abc

import httpx

from job_autoapply import models

from . import ashby, breezy, factorial, greenhouse, lever, manatal, pinpoint, teamtailor

COLLECTORS = {
    models.SourceKind.ASHBY: ashby.collect,
    models.SourceKind.LEVER: lever.collect,
    models.SourceKind.MANATAL: manatal.collect,
    models.SourceKind.PINPOINT: pinpoint.collect,
    models.SourceKind.TEAMTAILOR: teamtailor.collect,
}

PER_JOB_COLLECTORS = {
    models.SourceKind.GREENHOUSE: greenhouse.collect,
    models.SourceKind.FACTORIAL: factorial.collect,
    models.SourceKind.BREEZY: breezy.collect,
}


def collect(
    board: models.KnownBoard,
    client: httpx.Client,
    profile: models.Profile,
    is_known: collections.abc.Callable[[str], bool],
) -> list[models.Job]:
    """Collect one board; the sources that fetch a page per job need the profile rules and the stored keys."""
    if board.source in PER_JOB_COLLECTORS:
        return PER_JOB_COLLECTORS[board.source](board=board, client=client, profile=profile, is_known=is_known)
    return COLLECTORS[board.source](board=board, client=client)
