"""Schedule and reconcile the media encryption policy against the Immich catalog."""

from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import threading
import uuid

from catalog import catalog, inspect_exceptions, inspect_selection, plan, scoped_ids
from fscrypt_store import SourceChanged, policy
from media_rewrite import LegacyMediaRewriter, MediaBatch, atomic_json
from media_rules import DEFAULT_RULE, apply_overrides, batches, estimate, validate_rule
from recover import DockerConnection, release_pause


RECONCILE_INTERVAL = timedelta(minutes=5)
SCHEDULE_DELAY = timedelta(minutes=5)


def now():
    return datetime.now(timezone.utc)


def parallel(pool, operation, arguments):
    futures = [pool.submit(operation, *args) for args in arguments]
    wait(futures)
    return [task.result() for task in futures]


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
        self.jobs = int(os.environ.get('IMMICH_MEDIA_ENCRYPTION_JOBS', len(os.sched_getaffinity(0))))
        self.decrypt_jobs = int(os.environ.get('IMMICH_MEDIA_DECRYPTION_JOBS', self.jobs))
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

    def exceptions(self):
        with self.lock:
            config = self.configuration()
            phase = self.status()['phase']
        return list(inspect_exceptions(self.root, self.database, config.get('assetOverrides', {}), self.key_policy, phase))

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
            if not config['rule']['enabled'] and mode == 'encrypted':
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

    @contextmanager
    def hold_writers(self):
        with closing(DockerConnection()) as connection:
            ident, state = connection.container(self.server)
            if not state['Running'] or state['Paused']:
                raise RuntimeError('The Immich server is stopped or paused by another operation')
            atomic_json(self.pause_intent, {'container': ident})
            paused = False
            try:
                connection.container(ident, 'pause')
                paused = True
                yield
            finally:
                if paused:
                    connection.container(ident, 'unpause')
                    self.pause_intent.unlink()
                else:
                    release_pause(self.vault)

    def rewriter(self, item: str):
        plain = self.stage / item
        crypt = self.protected / item
        plain.mkdir(mode=0o700, exist_ok=True)
        crypt.mkdir(mode=0o700, exist_ok=True)
        return LegacyMediaRewriter(self.root, plain, crypt, self.vault / (item + '.transaction'), self.key_policy)

    def clean_slot(self, cursor):
        if not cursor.journal.exists():
            cursor.plain_stage.rmdir()
            cursor.crypt_stage.rmdir()

    def batch(self, item):
        return MediaBatch(self.root, self.stage / item, self.protected / item,
                          self.vault / (item + '.batch.json'), self.key_policy)

    def finish_batch(self, pending, entries, pool, recover=False):
        with self.hold_writers():
            returned = parallel(pool, pending.publish, ((entry, recover) for entry in entries))
            pending.finish(entries, returned)
        pending.close()
        return returned

    def reconcile_pending(self, pool):
        prepared = sorted(self.vault.glob('*.transaction'))
        if prepared:
            with self.hold_writers():
                for journal in prepared:
                    cursor = self.rewriter(journal.stem)
                    cursor.resume()
                    self.clean_slot(cursor)
        for journal in sorted(self.vault.glob('batch-*.batch.json')):
            pending = self.batch(journal.name.removesuffix('.batch.json'))
            self.finish_batch(pending, json.loads(journal.read_text()), pool, recover=True)
        for parent in (self.stage, self.protected):
            for name in parent.iterdir():
                if re.fullmatch(r'batch-[0-9a-f]{32}', name.name):
                    self.batch(name.name).discard_unrecorded()

    @staticmethod
    def prepare_one(pending, slot, change):
        try:
            return pending.prepare(slot, change)
        except (SourceChanged, FileNotFoundError):
            return None

    def apply_batch(self, group, pool, revision):
        pending = self.batch('batch-' + uuid.uuid4().hex)
        try:
            pending.create()
            prepared = parallel(pool, self.prepare_one,
                                ((pending, index, change) for index, change in enumerate(group)))
            if self.configuration()['revision'] != revision:
                return 0, 0
            entries = [entry for entry in prepared if entry is not None]
            if not entries:
                return 0, 0
            pending.record(entries)
            returned = self.finish_batch(pending, entries, pool)
            return sum(returned), sum(entry['bytes'] for entry, valid in zip(entries, returned) if valid)
        finally:
            pending.discard_unrecorded()

    def convert(self, config):
        release_pause(self.vault)
        with ExitStack() as tasks:
            pool = tasks.enter_context(ThreadPoolExecutor(max_workers=self.jobs, thread_name_prefix='media-encryption'))
            decryptors = pool
            if self.decrypt_jobs != self.jobs:
                decryptors = tasks.enter_context(
                    ThreadPoolExecutor(max_workers=self.decrypt_jobs, thread_name_prefix='media-decryption'),
                )
            self.reconcile_pending(pool)
            self.convert_with_pool(config, pool, decryptors)

    def convert_with_pool(self, config, pool, decryptors):
        overrides = config.get('assetOverrides', {})
        changes, coverage = plan(self.root, self.database, config['rule'], self.key_policy, overrides)
        status = {'revision': config['revision'], 'phase': 'running', 'completedFiles': 0,
                  'completedBytes': 0, 'totalFiles': len(changes), 'totalBytes': sum(row[2] for row in changes),
                  'startedAt': now().isoformat(), **coverage}
        if not changes:
            if self.configuration()['revision'] == config['revision']:
                atomic_json(self.report, {**status, 'phase': 'complete', 'remainingFiles': 0,
                                          'verifiedAt': now().isoformat()})
            return
        atomic_json(self.report, status)
        for group in batches(changes):
            if self.configuration()['revision'] != config['revision']:
                break
            executors = pool if any(row[1] for row in group) else decryptors
            completed, size = self.apply_batch(group, executors, config['revision'])
            status['completedFiles'] += completed
            status['completedBytes'] += size
            status['changedDuringCopy'] = status.get('changedDuringCopy', 0) + len(group) - completed
            atomic_json(self.report, status)
        if self.configuration()['revision'] != config['revision']:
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
