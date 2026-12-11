import collections.abc
import time

import attr


@attr.s(kw_only=True, auto_attribs=True)
class RunDeadline:
    """The time after which a run starts no new LLM call or form, so it ends before the service timeout."""

    seconds: float
    clock: collections.abc.Callable[[], float] = time.monotonic
    started_at: float = attr.Factory(lambda self: self.clock(), takes_self=True)

    def expired(self) -> bool:
        return self.clock() - self.started_at >= self.seconds
