import datetime

import attr

from . import models

RECENT_DAYS = 7


@attr.s(auto_attribs=True)
class PlatformStats:
    jobs: int = 0
    sent: int = 0
    automated: int = 0
    assisted: int = 0
    challenges: int = 0

    def summary(self) -> str:
        rate = f'{self.sent / self.jobs:.0%}' if self.jobs else 'n/a'
        return (
            f'{self.sent}/{self.jobs} sent ({rate}), {self.automated} automatic, '
            f'{self.assisted} assisted, {self.challenges} challenged'
        )


@attr.s(kw_only=True, auto_attribs=True)
class Stats:
    total_sent: int
    sent_today: int
    sent_last_week: int
    sent_applications: list[models.Application]
    status_counts: dict[str, int]
    platforms: dict[str, PlatformStats] = attr.Factory(dict)


def sent_today_count(
    applications: list[models.Application],
    now: datetime.datetime,
    statuses: tuple[models.ApplicationStatus, ...] = (models.ApplicationStatus.SENT,),
) -> int:
    """Count applications of the current UTC day that have one of the statuses."""
    today = now.astimezone(datetime.timezone.utc).date()
    return sum(
        1
        for application in applications
        if application.status in statuses
        and application.attempted_at.astimezone(datetime.timezone.utc).date() == today
    )


def compute(
    applications: list[models.Application], now: datetime.datetime, challenges: dict[str, int] | None = None,
) -> Stats:
    """Count the applications for the report; only sent ones count as applications to a company."""
    sent = [application for application in applications if application.status == models.ApplicationStatus.SENT]
    week_start = now - datetime.timedelta(days=RECENT_DAYS)
    status_counts = {status: 0 for status in models.ApplicationStatus}
    platforms = {source: PlatformStats(challenges=count) for source, count in (challenges or {}).items()}
    for application in applications:
        status_counts[application.status] += 1
        if application.mode != models.ApplicationMode.AUTO:
            continue
        platform = platforms.setdefault(application.source, PlatformStats())
        platform.jobs += 1
        if application.status == models.ApplicationStatus.SENT:
            platform.sent += 1
            platform.automated += application.channel in (models.Channel.API, models.Channel.BROWSER)
            platform.assisted += application.channel == models.Channel.ASSISTED
    return Stats(
        total_sent=len(sent),
        sent_today=sent_today_count(applications=applications, now=now),
        sent_last_week=sum(1 for application in sent if application.attempted_at >= week_start),
        sent_applications=sorted(sent, key=lambda application: application.attempted_at, reverse=True),
        status_counts=status_counts,
        platforms=platforms,
    )


def format_lines(stats: Stats) -> list[str]:
    """Write the stats as plain lines."""
    lines = [
        f'Sent: {stats.total_sent} in total, {stats.sent_today} today, {stats.sent_last_week} in the last 7 days',
        'By status: ' + ', '.join(f'{status} {count}' for status, count in stats.status_counts.items()),
    ]
    lines += [
        f'  {item.attempted_at.date().isoformat()} {item.company} / {item.title}: {item.apply_url}'
        for item in stats.sent_applications
    ]
    lines.extend(f'{name}: {counts.summary()}' for name, counts in sorted(stats.platforms.items()))
    return lines
