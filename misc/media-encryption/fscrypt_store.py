"""Linux inode encryption for managed Immich media."""

import ctypes
import errno
import fcntl
import hashlib
import os
import shutil
import stat
import struct
from pathlib import Path


# Linux UAPI from <linux/fscrypt.h>. Key bytes never cross argv or the environment.
GET_POLICY = 0xC0096616
SET_POLICY = 0x800C6613
ADD_KEY = 0xC0506617
RENAME_EXCHANGE = 2
AT_FDCWD = -100
KEY_BYTES = 64
BLOCK_SIZE = 1024 * 1024


class SourceChanged(Exception):
    """The caller should replan after a concurrent media update."""


def policy(path: Path) -> bytes | None:
    data = bytearray(struct.pack('=Q', 24) + bytes(24))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.ioctl(fd, GET_POLICY, data, True)
    except OSError as error:
        if error.errno == errno.ENODATA:
            return None
        raise
    finally:
        os.close(fd)
    if struct.unpack_from('=Q', data)[0] != 24 or data[8] != 2:
        raise ValueError('Expected fscrypt v2 policy')
    return bytes(data[8:])


def unlock(root: Path, key_path: Path) -> bytes:
    """Load a key kept on the mounted credential vault into this filesystem."""
    fd = os.open(key_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    payload = bytearray(80 + KEY_BYTES)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError('Media key requires a private regular file')
        if info.st_size != KEY_BYTES or os.readv(fd, [memoryview(payload)[80:]]) != KEY_BYTES:
            raise ValueError('Invalid media key length')
        struct.pack_into('=I', payload, 0, 2)
        struct.pack_into('=I', payload, 40, KEY_BYTES)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            fcntl.ioctl(directory, ADD_KEY, payload, True)
        finally:
            os.close(directory)
        return bytes([2, 1, 4, 2, 0, 0, 0, 0]) + bytes(payload[8:24])
    finally:
        payload[:] = bytes(len(payload))
        os.close(fd)


def prepare_directory(directory: Path, expected: bytes) -> None:
    directory.mkdir(mode=0o700, exist_ok=True)
    if policy(directory) is None:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            fcntl.ioctl(fd, SET_POLICY, expected)
        finally:
            os.close(fd)
    if policy(directory) != expected:
        raise PermissionError('Encryption staging directory uses a different key or policy')


def digest(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def sync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def exchange(left: Path, right: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    result = libc.renameat2(AT_FDCWD, os.fsencode(left), AT_FDCWD, os.fsencode(right), RENAME_EXCHANGE)
    if result:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def stage_copy(source: Path, candidate: Path) -> tuple[tuple[int, ...], str]:
    expected = hashlib.sha256()
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as original, candidate.open('xb') as output:
        info = os.fstat(original.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PermissionError('Media migration requires an independent regular file')
        while block := original.read(BLOCK_SIZE):
            expected.update(block)
            output.write(block)
        if identity(info) != identity(os.fstat(original.fileno())):
            raise SourceChanged(str(source))
        output.flush()
        os.fchown(output.fileno(), info.st_uid, info.st_gid)
        shutil.copystat(source, candidate, follow_symlinks=False)
        os.fsync(output.fileno())
    return identity(info), expected.hexdigest()
