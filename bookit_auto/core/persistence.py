"""Private durable files on the local HAOS volume (Linux).

A claim is never removed automatically, even if a later write fails. A crash
may leave a partial claim; its existence still forbids another submission.
"""
import os
import tempfile
from pathlib import Path


def sync_directory(directory: Path):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def ensure_directory(directory: Path):
    if directory.is_dir():
        return
    ensure_directory(directory.parent)
    directory.mkdir(mode=0o700, exist_ok=True)
    sync_directory(directory.parent)


def atomic(path: Path, content: bytes, *, exclusive=False):
    """Publish complete bytes, optionally without replacing any existing path."""
    ensure_directory(path.parent)
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', suffix='.tmp', dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            try:
                os.link(tmp, path)
            except FileExistsError:
                return False
        else:
            os.replace(tmp, path)
        sync_directory(path.parent)
        return True
    finally:
        tmp.unlink(missing_ok=True)


def exists(path: Path):
    """A broken symlink must also block a submission."""
    return path.exists() or path.is_symlink()


def claim(path: Path, content=b'attempted\n'):
    return atomic(path, content, exclusive=True)
