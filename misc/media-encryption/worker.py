"""Schedule and reconcile the media encryption policy against the Immich catalog."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import threading
import uuid

from catalog import plan
from fscrypt_store import SourceChanged, policy
from media_rewrite import MediaRewriter, atomic_json
from media_rules import BATCH_BYTES, BATCH_FILES, DEFAULT_RULE, estimate, validate_rule
from recover import release_pause


RECONCILE_INTERVAL = timedelta(minutes=5)
SCHEDULE_DELAY = timedelta(minutes=5)


def now():
    return datetime.now(timezone.utc)


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True).strip()


class Worker:
    def __init__(self, root: Path, vault: Path, server: str, database: str):
        self.root = root
        self.vault = vault
        self.server = server
        self.database = database
        self.stage = root / '.media-encryption'
        self.protected = self.stage / 'encrypted'
        self.key_policy = policy(self.protected)
        if self.key_policy is None:
            raise PermissionError('Missing media encryption staging policy')
        self.config = vault / 'rule.json'
        self.report = vault / 'progress.json'
        self.pause_intent = vault / 'pause.json'
        self.wake = threading.Event()
        self.lock = threading.RLock()
        if not self.config.exists():
            self.schedule(DEFAULT_RULE)

    def schedule(self, rule, *, immediate=False):
        normalized = validate_rule(rule)
        with self.lock:
            revision = {'rule': normalized, 'revision': str(uuid.uuid4()),
                        'scheduledAt': (now() if immediate else now() + SCHEDULE_DELAY).isoformat()}
            atomic_json(self.config, revision)
            self.wake.set()
            return revision

    def status(self):
        with self.lock:
            config = json.loads(self.config.read_text())
            value = json.loads(self.report.read_text()) if self.report.exists() else {}
            if value.get('revision') != config['revision']:
                value = {'phase': 'scheduled', 'completedFiles': 0, 'completedBytes': 0}
            return {**value, **config}

    def preview(self, rule):
        normalized = validate_rule(rule)
        changes, coverage = plan(self.root, self.database, normalized, self.key_policy)
        space = os.statvfs(self.root)
        return {**coverage, **estimate(changes, space.f_frsize), 'freeBytes': space.f_bavail * space.f_frsize}

    def container(self, ident):
        state = json.loads(docker('inspect', '--format', '{{json .State}}', ident))
        return state

    @contextmanager
    def hold_writers(self):
        ident = docker('inspect', '--format', '{{.Id}}', self.server)
        state = self.container(ident)
        if not state['Running'] or state['Paused']:
            raise RuntimeError('The Immich server is stopped or paused by another operation')
        atomic_json(self.pause_intent, {'container': ident})
        try:
            docker('pause', ident)
            yield
        finally:
            release_pause(self.vault)

    def rewriter(self, item: str):
        plain = self.stage / item
        crypt = self.protected / item
        plain.mkdir(mode=0o700, exist_ok=True)
        crypt.mkdir(mode=0o700, exist_ok=True)
        return MediaRewriter(self.root, plain, crypt, self.vault / (item + '.transaction'), self.key_policy)

    def clean_slot(self, cursor):
        if not cursor.journal.exists():
            cursor.plain_stage.rmdir()
            cursor.crypt_stage.rmdir()

    def reconcile_pending(self):
        prepared = sorted(self.vault.glob('*.transaction'))
        if prepared:
            with self.hold_writers():
                for journal in prepared:
                    cursor = self.rewriter(journal.stem)
                    cursor.resume()
                    self.clean_slot(cursor)

    def convert(self, config):
        self.reconcile_pending()
        changes, coverage = plan(self.root, self.database, config['rule'], self.key_policy)
        status = {'revision': config['revision'], 'phase': 'running', 'completedFiles': 0,
                  'completedBytes': 0, 'totalFiles': len(changes), 'totalBytes': sum(row[2] for row in changes),
                  'startedAt': now().isoformat(), **coverage}
        atomic_json(self.report, status)
        pending = []
        batch_bytes = 0

        def apply_pending():
            if not pending:
                return
            with self.hold_writers():
                for rewriter, operation, size in pending:
                    try:
                        rewriter.switch(operation)
                        status['completedFiles'] += 1
                        status['completedBytes'] += size
                    except SourceChanged:
                        status['changedDuringCopy'] = status.get('changedDuringCopy', 0) + 1
                    finally:
                        self.clean_slot(rewriter)
            pending.clear()
            atomic_json(self.report, status)

        for name, encrypted, size, _ in changes:
            if self.status()['revision'] != config['revision']:
                break
            cursor = self.rewriter(uuid.uuid4().hex)
            try:
                operation = cursor.prepare(name, encrypted)
            except (SourceChanged, FileNotFoundError):
                status['changedDuringCopy'] = status.get('changedDuringCopy', 0) + 1
                self.clean_slot(cursor)
                continue
            if operation:
                pending.append((cursor, operation, size))
                batch_bytes += size
            else:
                self.clean_slot(cursor)
            if batch_bytes >= BATCH_BYTES or len(pending) >= BATCH_FILES:
                apply_pending()
                batch_bytes = 0
        apply_pending()
        if self.status()['revision'] != config['revision']:
            return
        remaining, coverage = plan(self.root, self.database, config['rule'], self.key_policy)
        status.update(coverage, phase='scheduled' if remaining else 'complete',
                      remainingFiles=len(remaining), verifiedAt=now().isoformat())
        atomic_json(self.report, status)

    def run(self):
        with (self.vault / 'worker.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release_pause(self.vault)
            next_scan = now()
            last_revision = None
            while True:
                self.wake.clear()
                current = self.status()
                changed = current['revision'] != last_revision
                due_at = datetime.fromisoformat(current['scheduledAt']) if changed else next_scan
                if due_at > now():
                    self.wake.wait((due_at - now()).total_seconds())
                    continue
                last_revision = current['revision']
                try:
                    self.convert(current)
                except Exception as error:
                    atomic_json(self.report, {'phase': 'error', 'revision': last_revision,
                                             'error': type(error).__name__, 'checkedAt': now().isoformat()})
                    print(f'Media encryption reconciliation failed: {error}', flush=True)
                next_scan = now() + RECONCILE_INTERVAL
