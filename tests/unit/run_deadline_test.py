from job_autoapply import run_deadline


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_deadline_expires_after_the_given_seconds():
    """Checks that a run notices its time is over, and not before."""
    # given
    clock = FakeClock()
    deadline = run_deadline.RunDeadline(seconds=60, clock=clock)

    # when
    before = deadline.expired()
    clock.now += 60
    after = deadline.expired()

    # then
    assert (before, after) == (False, True)
