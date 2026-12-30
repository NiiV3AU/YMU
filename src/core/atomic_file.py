# atomic_file.py - Replaces files in one step, so a reader never sees a partial write.
import contextlib
import os
import uuid
from collections.abc import Generator
from typing import IO, Any


def create_temp_file(
    target: str,
    *,
    binary: bool = False,
    encoding: str | None = None,
    newline: str | None = None,
) -> IO[Any]:
    """Creates a new, uniquely named file next to `target` for a later os.replace().

    The tempfile module is not an option: on Windows it takes a denied access for a
    name collision and tries up to 2**31 other names, so the caller never returns.
    """
    directory, name = os.path.split(os.path.abspath(target))
    os.makedirs(directory, exist_ok=True)
    return open(
        os.path.join(directory, f".{name}.{uuid.uuid4().hex}.tmp"),
        "xb" if binary else "x",
        encoding=encoding,
        newline=newline,
    )


@contextlib.contextmanager
def atomic_write(
    target: str, *, newline: str | None = None
) -> Generator[IO[Any], None, None]:
    """Yields a UTF-8 text file that replaces `target` when the block ends.

    An exception, also one from the final flush or replace, leaves `target`
    untouched, removes the temporary file and reaches the caller.
    """
    f = create_temp_file(target, encoding="utf-8", newline=newline)
    try:
        with f:
            yield f
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(f.name)
        raise
