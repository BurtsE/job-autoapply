import collections.abc
import contextlib
import os
import pathlib

if os.name == 'nt':
    import msvcrt
else:
    import fcntl


@contextlib.contextmanager
def try_lock(path: pathlib.Path) -> collections.abc.Iterator[bool]:
    """Hold an exclusive lock on the file; yield False at once if another process holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as lock_file:
        try:
            if os.name == 'nt':
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
            return
        # Closing the descriptor releases the lock, including on exceptional exit.
        yield True
