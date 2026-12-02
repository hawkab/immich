"""Durable, reversible same-path conversion of individual media files."""

import json
import os
import shutil
import tempfile
from pathlib import Path

from fscrypt_store import SourceChanged, digest, exchange, identity, policy, stage_copy, sync_directory, version


def atomic_json(path: Path, value) -> None:
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(value, handle, separators=(',', ':'))
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def managed_path(root: Path, name: str) -> Path:
    path = root / name
    if path == root or '..' in path.parts or not path.is_relative_to(root) or path.resolve(strict=True) != path:
        raise PermissionError('Media path must be a regular file beneath the managed root')
    return path


class MediaRewriter:
    def __init__(self, root: Path, plain_stage: Path, crypt_stage: Path, journal: Path, key_policy: bytes):
        self.root = root
        self.plain_stage = plain_stage
        self.crypt_stage = crypt_stage
        self.journal = journal
        self.key_policy = key_policy
        self.alternate = plain_stage / 'alternate'

    def _finalize(self, source: Path, proof: dict) -> None:
        old = tuple(proof['source'])
        new = tuple(proof['candidate'])
        staged = (self.crypt_stage if proof['encrypted'] else self.plain_stage) / 'candidate'
        if not self.alternate.exists() and staged.exists() and identity(staged.stat()) == new:
            if identity(source.stat()) != old:
                raise SourceChanged('Source changed before finalizing a staged conversion')
            staged.rename(self.alternate)
            sync_directory(staged.parent)
            sync_directory(self.plain_stage)
        current = identity(source.stat())
        alternate = identity(self.alternate.stat()) if self.alternate.exists() else None
        if current == old and alternate == new:
            if digest(source) != proof['sha256']:
                raise SourceChanged('Source contents changed since the candidate was verified')
            exchange(source, self.alternate)
            sync_directory(source.parent)
            sync_directory(self.plain_stage)
        elif current != new or alternate not in (old, None):
            raise SourceChanged('Current file differs from pending conversion; retained both copies')
        wanted = self.key_policy if proof['encrypted'] else None
        if policy(source) != wanted or digest(source) != proof['sha256']:
            if self.alternate.exists() and identity(self.alternate.stat()) == old:
                exchange(source, self.alternate)
                sync_directory(source.parent)
                sync_directory(self.plain_stage)
            raise IOError('Media failed verification after switching; predecessor retained')
        if self.alternate.exists():
            if digest(self.alternate) != proof['sha256']:
                raise SourceChanged('Predecessor changed after switching; retained both versions')
            self.alternate.unlink()
            sync_directory(self.plain_stage)
        self.journal.unlink()
        sync_directory(self.journal.parent)

    def resume(self) -> None:
        """Reconcile a recorded exchange before starting another conversion."""
        if self.journal.exists():
            proof = json.loads(self.journal.read_text())
            self._finalize(managed_path(self.root, proof['name']), proof)

    def prepare(self, name: str, encrypted: bool) -> dict | None:
        """Copy and verify a candidate while the application can still read the source."""
        if self.journal.exists() or self.alternate.exists():
            raise RuntimeError('Reconcile the previous media conversion before preparing another')
        source = managed_path(self.root, name)
        old_policy = policy(source)
        if old_policy not in (None, self.key_policy):
            raise PermissionError('Media uses a different encryption key')
        wanted = self.key_policy if encrypted else None
        if old_policy == wanted:
            return None
        candidate = (self.crypt_stage if encrypted else self.plain_stage) / 'candidate'
        candidate.unlink(missing_ok=True)
        try:
            old_identity, expected = stage_copy(source, candidate)
            if policy(candidate) != wanted or digest(candidate) != expected:
                raise IOError('Candidate failed its independent streaming check')
            status = {'name': name, 'encrypted': encrypted, 'source': old_identity[:4],
                      'candidate': identity(candidate.stat()), 'sha256': expected}
            sync_directory(candidate.parent)
            atomic_json(self.journal, status)
            return status
        finally:
            if not self.journal.exists():
                candidate.unlink(missing_ok=True)

    def switch(self, proof: dict) -> None:
        """Switch using a verified candidate while all managed file writers are quiescent."""
        source = managed_path(self.root, proof['name'])
        if identity(source.stat()) != tuple(proof['source']) or digest(source) != proof['sha256']:
            candidate = (self.crypt_stage if proof['encrypted'] else self.plain_stage) / 'candidate'
            candidate.unlink(missing_ok=True)
            sync_directory(candidate.parent)
            self.journal.unlink()
            sync_directory(self.journal.parent)
            raise SourceChanged(str(source))
        self._finalize(source, proof)


def inode_at(path):
    try:
        return identity(path.stat(follow_symlinks=False))
    except FileNotFoundError:
        return None


class MediaBatch:
    """One durable set of independently reversible exchanges on the media filesystem."""

    def __init__(self, root, plain, encrypted, journal, key_policy):
        self.root = root
        self.plain = plain
        self.encrypted = encrypted
        self.journal = journal
        self.key_policy = key_policy

    def create(self):
        self.plain.mkdir(mode=0o700)
        self.encrypted.mkdir(mode=0o700)

    def prepare(self, slot, change):
        name, encrypted, _, _ = change
        source = managed_path(self.root, name)
        wanted = self.key_policy if encrypted else None
        actual = policy(source)
        if actual == wanted:
            return None
        if actual not in (None, self.key_policy):
            raise PermissionError('Media uses a different encryption key')
        alternate = self.plain / str(slot)
        candidate = self.encrypted / str(slot) if encrypted else alternate
        previous, sha = stage_copy(source, candidate)
        if candidate != alternate:
            candidate.rename(alternate)
        return {'slot': slot, 'name': name, 'encrypted': encrypted, 'bytes': previous[2],
                'source': previous, 'candidate': identity(alternate.stat()), 'sha256': sha}

    def record(self, entries):
        # Only the neutral directory holds candidates by this point. It also permits
        # RENAME_EXCHANGE with a plaintext predecessor when the candidate is encrypted.
        sync_directory(self.plain)
        sync_directory(self.plain.parent)
        atomic_json(self.journal, entries)

    def publish(self, entry, recover):
        alternate = self.plain / str(entry['slot'])
        previous = tuple(entry['source'])
        old, new = previous[:4], tuple(entry['candidate'])
        current, staged = inode_at(self.root / entry['name']), inode_at(alternate)
        if current == new and staged in (old, None) and recover:
            source = managed_path(self.root, entry['name'])
        elif staged == new and current is not None:
            source = managed_path(self.root, entry['name'])
            if current != old:
                return False
            if version(source.stat(follow_symlinks=False)) != previous:
                return False
            exchange(source, alternate)
        elif (staged == new and current is None) or (staged is None and current == old and recover):
            return False
        else:
            raise SourceChanged('Current media and staged copy no longer match their durable record')

        try:
            wanted = self.key_policy if entry['encrypted'] else None
            if inode_at(source) != new or policy(source) != wanted or digest(source) != entry['sha256']:
                raise OSError('Media failed verification after switching')
        except Exception:
            if inode_at(source) == new and inode_at(alternate) == old:
                exchange(source, alternate)
                sync_directory(source.parent)
                sync_directory(self.plain)
                alternate.unlink()
                sync_directory(self.plain)
            raise
        return True

    def finish(self, entries, returned):
        # The canonical entries must be durable before removing the predecessors.
        for parent in {(self.root / entry['name']).parent for entry, valid in zip(entries, returned) if valid}:
            sync_directory(parent)
        sync_directory(self.plain)
        for entry in entries:
            (self.plain / str(entry['slot'])).unlink(missing_ok=True)

    def close(self):
        if self.journal.exists():
            sync_directory(self.plain)
            self.journal.unlink()
            sync_directory(self.journal.parent)
        self.discard_unrecorded()

    def discard_unrecorded(self):
        if not self.journal.exists():
            for directory in (self.plain, self.encrypted):
                if directory.exists():
                    shutil.rmtree(directory)
