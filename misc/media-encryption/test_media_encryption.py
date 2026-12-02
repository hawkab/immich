import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fscrypt_store import digest
from media_rewrite import MediaRewriter, managed_path
from media_rules import Asset, DEFAULT_RULE, estimate, select, validate_rule, wanted_paths


class RulesTests(unittest.TestCase):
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
        self.worker = MediaRewriter(self.root, self.plain, self.crypt, self.journal, b'key')

    def test_recover_after_preparation_and_reverse_without_changing_canonical_path(self):
        self.worker.prepare(self.file.name, True)
        self.assertEqual(self.file.stat().st_ino, self.original_inode)
        self.worker.resume()
        self.assertEqual(self.file.read_bytes(), b'photo fixture')
        self.assertNotEqual(self.file.stat().st_ino, self.original_inode)
        self.assertFalse(self.journal.exists())
        self.worker.switch(self.worker.prepare(self.file.name, False))
        self.assertEqual(self.file.read_bytes(), b'photo fixture')
        self.assertNotIn(self.file.stat().st_ino, self.policy_by_inode)
        self.assertEqual(list(self.plain.iterdir()), [])

    def test_readback_failure_restores_predecessor_and_keeps_journal(self):
        proof = self.worker.prepare(self.file.name, True)
        with patch('media_rewrite.digest', side_effect=[digest(self.file), digest(self.file), 'changed']):
            with self.assertRaises(IOError): self.worker.switch(proof)
        self.assertEqual(self.file.stat().st_ino, self.original_inode)
        self.assertTrue(self.journal.exists())

    def test_rejects_noncanonical_paths_and_symlinks(self):
        (self.root / 'link').symlink_to(self.file)
        for name in ('link', '../escaped', '/etc/hosts'):
            with self.assertRaises(PermissionError): managed_path(self.root, name)


if __name__ == '__main__':
    unittest.main()
