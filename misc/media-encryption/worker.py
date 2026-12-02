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

from catalog import catalog, inspect_selection, plan, scoped_ids
from fscrypt_store import SourceChanged, policy
from media_rewrite import MediaRewriter, atomic_json
from media_rules import BATCH_BYTES, BATCH_FILES, DEFAULT_RULE, apply_overrides, estimate, validate_rule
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
            scheduled_at = self.start_time(immediate).isoformat()
            saved = self.configuration() if self.config.exists() else {}
            return self.save({**saved, 'rule': normalized, 'ruleScheduledAt': scheduled_at}, scheduled_at)

    def configuration(self):
        return json.loads(self.config.read_text())

    @staticmethod
    def start_time(immediate):
        return now() if immediate else now() + SCHEDULE_DELAY

    @staticmethod
    def public_config(config):
        return {**{key: config[key] for key in ('rule', 'revision', 'scheduledAt')},
                'assetOverrideCount': len(config.get('assetOverrides', {}))}

    def save(self, config, scheduled_at):
        updated = {**config, 'revision': str(uuid.uuid4()), 'scheduledAt': scheduled_at}
        atomic_json(self.config, updated)
        self.wake.set()
        return self.public_config(updated)

    def status(self):
        with self.lock:
            config = self.configuration()
            value = json.loads(self.report.read_text()) if self.report.exists() else {}
            if value.get('revision') != config['revision']:
                value = {'phase': 'scheduled', 'completedFiles': 0, 'completedBytes': 0}
            return {**value, **self.public_config(config)}

    def preview(self, rule):
        normalized = validate_rule(rule)
        overrides = self.configuration().get('assetOverrides', {})
        changes, coverage = plan(self.root, self.database, normalized, self.key_policy, overrides)
        space = os.statvfs(self.root)
        return {**coverage, **estimate(changes, space.f_frsize), 'freeBytes': space.f_bavail * space.f_frsize}

    def inspect_assets(self, ids, mode=None):
        with self.lock:
            config = self.configuration()
            state = self.status()
        overrides = config.get('assetOverrides', {})
        changes, coverage = inspect_selection(self.root, self.database, config['rule'], self.key_policy,
                                              overrides, ids, mode)
        scheduled_at = datetime.fromisoformat(config['scheduledAt'])
        phase = 'complete' if not changes else 'scheduled' if scheduled_at > now() else 'running'
        if coverage['missingFiles'] or (changes and state['phase'] == 'error'):
            phase = 'error'
        modes = {overrides.get(ident) for ident in ids}
        desired = None
        if len(modes) == 1:
            desired = {True: 'encrypted', False: 'plaintext', None: 'inherit'}[modes.pop()]
        return {**coverage, **estimate(changes, os.statvfs(self.root).f_frsize),
                'available': config['rule']['enabled'], 'phase': phase, 'scheduledAt': config['scheduledAt'],
                'remainingFiles': len(changes), 'mode': desired}

    def schedule_assets(self, ids, mode, immediate):
        _, assets = catalog(self.database)
        scope = scoped_ids(ids, assets)
        with self.lock:
            config = self.configuration()
            if not config['rule']['enabled']:
                raise ValueError('Media encryption is disabled on this server')
            current = config.get('assetOverrides', {})
            updated = apply_overrides(current, scope, mode)
            if current == updated and not immediate:
                return {'scheduledAt': config['scheduledAt']}
            rule_time = datetime.fromisoformat(config.get('ruleScheduledAt', config['scheduledAt']))
            planned = self.start_time(immediate)
            existing = datetime.fromisoformat(config['scheduledAt'])
            if self.status()['phase'] == 'scheduled' and existing > now():
                planned = min(planned, existing)
            scheduled_at = max(planned, rule_time).isoformat()
            self.save({**config, 'assetOverrides': updated, 'ruleScheduledAt': rule_time.isoformat()}, scheduled_at)
            return {'scheduledAt': scheduled_at}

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
        overrides = config.get('assetOverrides', {})
        changes, coverage = plan(self.root, self.database, config['rule'], self.key_policy, overrides)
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
        remaining, coverage = plan(self.root, self.database, config['rule'], self.key_policy, overrides)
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
                current = self.configuration()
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
