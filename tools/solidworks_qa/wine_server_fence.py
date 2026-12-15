"""Experimental POSIX lock for a pinned Wine server, not a process-liveness oracle.

The path layout matches the pinned Wine revision's server/request.c. Holding this
lock can prevent a new wineserver from taking that prefix's lock on a filesystem
that supports POSIX record locking, while the path and lock remain unchanged.
Closing another descriptor for this inode in the same process releases POSIX locks.
The lock can also be replaced by another same-user process. Neither case is fenced.
This does not show whether orphaned clients are alive. Do not use for release safety.
Never send wineserver -k while holding the lock: Wine would signal the lock owner.
"""
from contextlib import contextmanager
import errno
import fcntl
import os
from pathlib import Path
import stat


class FenceUnavailable(RuntimeError):
    """The server's exclusive lock could not be established safely."""


def _open_private_dir(path, uid, parent=None):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(path, flags, dir_fd=parent)
    except OSError as error:
        raise FenceUnavailable(f"Cannot safely open server directory: {path}") from error
    try:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
            raise FenceUnavailable(f"Server directory is not private and owned: {path}")
        return fd
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def server_fence(prefix):
    """Acquire an existing prefix's server lock, without starting or killing Wine."""
    prefix = Path(prefix).resolve(strict=True)
    prefix_info = prefix.stat()
    uid = os.getuid()
    if not stat.S_ISDIR(prefix_info.st_mode) or prefix_info.st_uid != uid:
        raise FenceUnavailable("Wine prefix is not an owned directory")
    base = Path("/tmp") / f".wine-{uid}"
    name = f"server-{prefix_info.st_dev:x}-{prefix_info.st_ino:x}"
    base_fd = _open_private_dir(base, uid)
    try:
        dir_fd = _open_private_dir(name, uid, parent=base_fd)
        try:
            try:
                fd = os.open("lock", os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
            except OSError as error:
                raise FenceUnavailable("Cannot safely open Wine server lock") from error
            locked = False
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
                    raise FenceUnavailable("Wine server lock is not an owned regular file")
                try:
                    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, 0, os.SEEK_SET)
                    locked = True
                except OSError as error:
                    if error.errno in (errno.EACCES, errno.EAGAIN):
                        raise FenceUnavailable("Wine server lock is held") from error
                    raise FenceUnavailable("Cannot establish POSIX server lock") from error
                try:
                    entry = os.stat("lock", dir_fd=dir_fd, follow_symlinks=False)
                except OSError as error:
                    raise FenceUnavailable("Wine server lock disappeared") from error
                if (entry.st_dev, entry.st_ino) != (info.st_dev, info.st_ino):
                    raise FenceUnavailable("Wine server lock changed during acquisition")
                yield
            finally:
                try:
                    if locked:
                        fcntl.lockf(fd, fcntl.LOCK_UN, 1, 0, os.SEEK_SET)
                finally:
                    os.close(fd)
        finally:
            os.close(dir_fd)
    finally:
        os.close(base_fd)
