import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from catalog import inspect_exceptions, inspect_selection, plaintext_exceptions
from fscrypt_store import digest, identity
from media_rewrite import LegacyMediaRewriter, MediaBatch, atomic_json, managed_path
from media_rules import Asset, DEFAULT_RULE, apply_overrides, estimate, include_motion, select, validate_rule, wanted_paths
from worker import Worker


class RulesTests(unittest.TestCase):
    def test_selective_override_leaves_unrelated_files_and_respects_disabled_library(self):
        assets = [Asset('photo', '2023-01-03', 'motion', ('still', 'preview')),
                  Asset('motion', '2023-01-03', None, ('motion',)),
                  Asset('other', '2023-01-03', None, ('other',))]
        scope = include_motion({'photo'}, assets)
        exceptions = apply_overrides({}, scope, 'plaintext')
        self.assertEqual(wanted_paths(DEFAULT_RULE, assets, {}, exceptions),
                         {'still': False, 'preview': False, 'motion': False, 'other': True})
        exceptions = apply_overrides(exceptions, scope, 'inherit')
        self.assertEqual(exceptions, {})
        self.assertTrue(all(wanted_paths(DEFAULT_RULE, assets, {}, exceptions).values()))
        disabled = {**DEFAULT_RULE, 'enabled': False}
        self.assertFalse(any(wanted_paths(disabled, assets, {}, {'photo': True}).values()))

    def test_inclusive_dates_explicit_photos_albums_and_motion(self):
        rule = {**DEFAULT_RULE, 'all': False, 'from': '2023-01-03', 'to': '2023-01-03',
                'assetIds': ['manual'], 'albumIds': ['album']}
        assets = [Asset('photo', '2023-01-03', 'motion', ('original', 'preview')),
                  Asset('motion', '2023-01-02', None, ('motion',)),
                  Asset('album-photo', '2022-01-03', None, ('album-original',)),
                  Asset('manual', '2022-01-03', None, ('manual',)),
                  Asset('outside', '2023-01-02', None, ('outside', 'preview'))]
        selected = select(rule, assets, {'album': ['album-photo']})
        self.assertEqual(selected, {'photo', 'motion', 'album-photo', 'manual'})
        self.assertEqual(wanted_paths(rule, assets, {'album': ['album-photo']})['preview'], True)
        self.assertFalse(any(wanted_paths({**rule, 'enabled': False}, assets, {}).values()))

    def test_validation_and_capacity(self):
        self.assertEqual(validate_rule(DEFAULT_RULE), DEFAULT_RULE)
        for rule in ({**DEFAULT_RULE, 'from': '2024-02-31'}, {**DEFAULT_RULE, 'albumIds': ['not-an-id']},
                     {**DEFAULT_RULE, 'from': '2024-02-01', 'to': '2024-01-01'}, {**DEFAULT_RULE, 'all': False}):
            with self.assertRaises((ValueError, TypeError)):
                validate_rule(rule)
        value = estimate([('a', True, 3500, 4096), ('b', False, 4097, 8192)], 4096)
        self.assertEqual(value['estimatedDeltaBytes'], 0)
        self.assertEqual(value['stagingBytes'], 12288)
        self.assertEqual((value['encryptFiles'], value['decryptFiles']), (1, 1))


class RewriteTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plain = self.root / 'plain';self.plain.mkdir()
        self.crypt = self.root / 'crypt';self.crypt.mkdir()
        self.journal = self.root / 'journal.json'
        self.file = self.root / 'photo.jpg';self.file.write_bytes(b'photo fixture')
        self.original_inode = self.file.stat().st_ino
        self.policy_by_inode = {}
        from fscrypt_store import stage_copy
        def copy(source, candidate):
            result = stage_copy(source, candidate)
            if candidate.parent == self.crypt:
                self.policy_by_inode[candidate.stat().st_ino] = b'key'
            return result
        self.enterContext(patch('media_rewrite.stage_copy', side_effect=copy))
        self.enterContext(patch('media_rewrite.policy', side_effect=lambda p: self.policy_by_inode.get(p.stat().st_ino)))
        self.worker = LegacyMediaRewriter(self.root, self.plain, self.crypt, self.journal, b'key')

    def record_legacy(self, encrypted):
        candidate = (self.crypt if encrypted else self.plain) / 'candidate'
        candidate.write_bytes(self.file.read_bytes())
        if encrypted:
            self.policy_by_inode[candidate.stat().st_ino] = b'key'
        atomic_json(self.journal, {'name': self.file.name, 'encrypted': encrypted,
                                   'source': identity(self.file.stat()), 'candidate': identity(candidate.stat()),
                                   'sha256': digest(self.file)})

    def test_recover_after_preparation_and_reverse_without_changing_canonical_path(self):
        self.record_legacy(True)
        self.assertEqual(self.file.stat().st_ino, self.original_inode)
        self.worker.resume()
        self.assertEqual(self.file.read_bytes(), b'photo fixture')
        self.assertNotEqual(self.file.stat().st_ino, self.original_inode)
        self.assertFalse(self.journal.exists())
        self.record_legacy(False)
        self.worker.resume()
        self.assertEqual(self.file.read_bytes(), b'photo fixture')
        self.assertNotIn(self.file.stat().st_ino, self.policy_by_inode)
        self.assertEqual(list(self.plain.iterdir()), [])

    def test_readback_failure_restores_predecessor_and_keeps_journal(self):
        self.record_legacy(True)
        with patch('media_rewrite.digest', side_effect=[digest(self.file), 'changed']):
            with self.assertRaises(IOError): self.worker.resume()
        self.assertEqual(self.file.stat().st_ino, self.original_inode)
        self.assertTrue(self.journal.exists())

    def test_rejects_noncanonical_paths_and_symlinks(self):
        (self.root / 'link').symlink_to(self.file)
        for name in ('link', '../escaped', '/etc/hosts'):
            with self.assertRaises(PermissionError): managed_path(self.root, name)

    def prepare_batch(self):
        batch = MediaBatch(self.root, self.plain, self.crypt, self.journal, b'key')
        entry = batch.prepare(0, (self.file.name, True, self.file.stat().st_size, 0))
        batch.record([entry])
        return batch, entry

    def test_batch_recovers_after_exchange_and_rechecks_canonical_bytes(self):
        batch, entry = self.prepare_batch()
        self.assertTrue(batch.publish(entry, False))
        self.assertTrue(batch.journal.exists())
        self.assertEqual((self.plain / '0').stat().st_ino, self.original_inode)
        self.assertTrue(batch.publish(entry, True))
        batch.finish([entry], [True])
        batch.close()
        self.assertFalse(batch.journal.exists())
        self.assertEqual(self.file.read_bytes(), b'photo fixture')

    def test_batch_preserves_a_writer_update_even_if_mtime_is_restored(self):
        batch, entry = self.prepare_batch()
        previous = self.file.stat()
        self.file.write_bytes(b'other fixture')
        os.utime(self.file, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        self.assertFalse(batch.publish(entry, False))
        batch.finish([entry], [False])
        batch.close()
        self.assertEqual(self.file.read_bytes(), b'other fixture')

    def test_a_corrupted_candidate_is_rolled_back_before_writers_resume(self):
        batch, entry = self.prepare_batch()
        alternate = batch.plain / '0'
        info = alternate.stat()
        alternate.write_bytes(b'other fixture')
        os.utime(alternate, ns=(info.st_atime_ns, info.st_mtime_ns))
        with self.assertRaises(OSError):
            batch.publish(entry, False)
        self.assertEqual(self.file.stat().st_ino, self.original_inode)
        self.assertEqual(self.file.read_bytes(), b'photo fixture')
        self.assertFalse(batch.publish(entry, True))
        batch.finish([entry], [False])
        batch.close()


class WorkerSelectionTests(unittest.TestCase):
    def test_single_asset_reports_actual_file_policies_and_paths_stay_private(self):
        row = {'id': 'photo', 'day': '2026-01-01', 'video': None, 'original': '/data/upload/photo.jpg',
               'files': [['preview', '/data/thumbs/preview.jpg', 'false'],
                         ['thumbnail', '/data/thumbs/thumbnail.jpg', 'false']]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'upload').mkdir()
            (root / 'thumbs').mkdir()
            (root / 'upload/photo.jpg').touch()
            (root / 'thumbs/preview.jpg').touch()
            original_inode = (root / 'upload/photo.jpg').stat().st_ino
            with patch('catalog.snapshot', return_value={'assets': [row], 'albums': {}}), \
                    patch('catalog.descriptor_policy',
                          side_effect=lambda fd: b'key' if os.fstat(fd).st_ino == original_inode else None):
                _, coverage = inspect_selection(root, 'db', DEFAULT_RULE, b'key', {}, ['photo'], None)
            self.assertEqual(coverage['managedFiles'], 2)
            self.assertEqual(coverage['encryptedFiles'], 1)
            self.assertEqual(coverage['missingFiles'], 1)
            self.assertEqual(set(coverage['files'][0]), {'assetId', 'kind', 'edited', 'state'})
            states = {file['kind']: file['state'] for file in coverage['files']}
            self.assertEqual(states, {'original': 'encrypted', 'preview': 'plaintext', 'thumbnail': 'missing'})

    def test_list_looks_up_only_explicit_plaintext_overrides(self):
        excluded = '7d97409f-d330-4107-891c-ad521f4212a9'
        encrypted = '7d97409f-d330-4107-891c-ad521f4212a8'
        self.assertEqual(plaintext_exceptions('db', {encrypted: True}), [])
        entries = [{'id': excluded, 'name': 'photo.jpg'}]
        with patch('catalog.read_catalog', return_value=entries) as read:
            self.assertEqual(plaintext_exceptions('db', {excluded: False, encrypted: True}), entries)
        database, query = read.call_args.args
        self.assertEqual(database, 'db')
        self.assertIn(excluded, query)
        self.assertNotIn(encrypted, query)

    def test_exception_status_waits_for_the_original_and_its_preview(self):
        rows = [{'id': 'photo', 'name': 'photo.jpg', 'paths': ['/data/upload/photo.jpg', '/data/thumbs/preview.jpg']}]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('upload/photo.jpg', 'thumbs/preview.jpg'):
                path = root / name
                path.parent.mkdir(exist_ok=True)
                path.touch()
            preview_inode = (root / 'thumbs/preview.jpg').stat().st_ino
            with patch('catalog.plaintext_exceptions', return_value=rows), patch('catalog.descriptor_policy') as policy:
                policy.side_effect = lambda fd: b'key' if os.fstat(fd).st_ino == preview_inode else None
                self.assertEqual(list(inspect_exceptions(root, 'db', {}, b'key', 'scheduled'))[0]['phase'], 'scheduled')
                self.assertEqual(list(inspect_exceptions(root, 'db', {}, b'key', 'running'))[0]['phase'], 'running')
                policy.side_effect = None
                policy.return_value = None
                self.assertEqual(list(inspect_exceptions(root, 'db', {}, b'key', 'running'))[0]['phase'], 'complete')
                (root / 'thumbs/preview.jpg').unlink()
                self.assertEqual(list(inspect_exceptions(root, 'db', {}, b'key', 'complete'))[0]['phase'], 'error')

    def test_partner_operation_preserves_the_global_rule_and_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            asset = Asset('photo', '2026-01-01', None, ('photo.jpg',))
            with patch('worker.policy', return_value=b'key'), patch('worker.catalog', return_value=({}, [asset])):
                worker = Worker(root, root, 'immich_server', 'immich_postgres')
                previous = worker.status()
                self.assertEqual(worker.schedule_assets(['photo'], 'plaintext', True)['scheduledAt'], previous['scheduledAt'])
                self.assertEqual(worker.status()['rule'], DEFAULT_RULE)
                self.assertEqual(worker.status()['assetOverrideCount'], 1)
                self.assertNotIn('assetOverrides', worker.status())
                with self.assertRaises(ValueError):
                    worker.schedule_assets(['photo', 'unmanaged'], 'encrypted', True)
                self.assertEqual(worker.configuration()['assetOverrides'], {'photo': False})
                worker.schedule_assets(['photo'], 'inherit', False)
                self.assertEqual(worker.configuration()['assetOverrides'], {})


if __name__ == '__main__':
    unittest.main()
