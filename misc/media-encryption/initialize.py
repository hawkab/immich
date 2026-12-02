"""Unlock media in the guest before Docker starts. Key files live on the virtiofs vault."""

import argparse
import os
from pathlib import Path
import subprocess

from fscrypt_store import KEY_BYTES, policy, prepare_directory, sync_directory, unlock


def require_mount(path, fs_type):
    found = subprocess.check_output(['findmnt', '-n', '-o', 'FSTYPE', '--mountpoint', path], text=True).strip()
    if found != fs_type:
        raise PermissionError(f'Expected the mounted {fs_type} filesystem at {path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--vault', type=Path, required=True)
    parser.add_argument('--allow-initialize', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    require_mount(args.root, 'ext4')
    require_mount(args.vault, 'virtiofs')
    state = args.vault / 'media-encryption'
    stage = args.root / '.media-encryption'
    key = state / 'library.key'
    encrypted = stage / 'encrypted'
    state.mkdir(mode=0o700, exist_ok=True)
    stage.mkdir(mode=0o700, exist_ok=True)
    if not key.exists():
        if not args.allow_initialize or encrypted.exists():
            raise PermissionError('Missing media key. Restore the original key from backup')
        fd = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(os.urandom(KEY_BYTES))
            stream.flush()
            os.fsync(stream.fileno())
        sync_directory(state)
    expected = unlock(args.root, key)
    prepare_directory(encrypted, expected)
    scratch = stage / 'scratch'
    prepare_directory(scratch, expected)
    scratch.chmod(0o1777)
    if policy(scratch) != expected:
        raise RuntimeError('Media scratch directory is not protected')


if __name__ == '__main__':
    main()
