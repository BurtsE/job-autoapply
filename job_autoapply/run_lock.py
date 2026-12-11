import collections.abc
import contextlib
import fcntl
import pathlib


@contextlib.contextmanager
def try_lock(path: pathlib.Path) -> collections.abc.Iterator[bool]:
    """Hold an exclusive lock on the file; yield False at once if another process holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
