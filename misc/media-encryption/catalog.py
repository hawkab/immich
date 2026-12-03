"""Read the Immich storage catalog through a read-only PostgreSQL session."""

import json
import os
from pathlib import Path
import stat
import subprocess
from uuid import UUID

from fscrypt_store import descriptor_policy
from media_rules import Asset, apply_overrides, include_motion, wanted_paths


CATALOG = '''
BEGIN READ ONLY;
SELECT json_build_object(
 'assets', (SELECT coalesce(json_agg(row_to_json(c)), '[]') FROM (
  SELECT a.id, to_char(a."localDateTime" AT TIME ZONE 'UTC', 'YYYY-MM-DD') as day,
         a."livePhotoVideoId" AS video, a."originalPath" AS original,
         ARRAY(SELECT ARRAY[f.type::text, f.path, f."isEdited"::text]
               FROM asset_file f WHERE f."assetId" = a.id) AS files
  FROM asset a WHERE a."libraryId" IS NULL
 ) c),
 'external', (SELECT count(*) FROM asset WHERE "libraryId" IS NOT NULL),
 'albums', (SELECT coalesce(json_object_agg(m.id, m.assets), '{}') FROM (
  SELECT "albumId" AS id, json_agg("assetId") AS assets FROM album_asset GROUP BY "albumId"
 ) m),
 'persons', (SELECT coalesce(json_agg("thumbnailPath"), '[]') FROM person WHERE "thumbnailPath" <> '')
);
COMMIT;
'''


def read_catalog(database, query):
    result = subprocess.run(['docker', 'exec', '-i', database, 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1',
                             '-U', 'postgres', '-d', 'immich'], input=query, text=True, capture_output=True, check=True)
    return json.loads(result.stdout)


def snapshot(database: str) -> dict:
    return read_catalog(database, CATALOG)


def relative_path(value: str) -> str:
    if value.startswith('/data/'):
        suffix = value[6:]
        parts = suffix.split('/')
        if len(parts) >= 2 and not any(part in ('', '.', '..') for part in parts):
            return suffix
    path = Path(value)
    if path.parts[:2] != ('/', 'data') or '..' in path.parts or len(path.parts) < 4:
        raise ValueError('Managed media path lies outside the Immich /data mount')
    return str(path.relative_to('/data'))


def catalog(database):
    data = snapshot(database)
    assets = [Asset(row['id'], row['day'], row['video'], tuple(path for _, path, _ in asset_files(row)))
              for row in data['assets']]
    return data, assets


def asset_files(row):
    yield 'original', relative_path(row['original']), False
    for kind, path, edited in row['files']:
        yield kind, relative_path(path), edited == 'true'


def plaintext_exceptions(database, overrides):
    excluded = [str(UUID(ident)) for ident, encrypted in overrides.items() if encrypted is False]
    if not excluded:
        return []
    query = '''
BEGIN READ ONLY;
WITH excluded AS (
  SELECT id, "originalFileName" AS name, "livePhotoVideoId" AS video, "originalPath" AS original
  FROM asset
  WHERE "libraryId" IS NULL AND id = ANY ('{%s}'::uuid[])
)
SELECT coalesce(jsonb_agg(jsonb_build_object(
  'id', e.id,
  'name', e.name,
  'paths', ARRAY[e.original]
    || ARRAY(SELECT companion.original FROM excluded companion WHERE companion.id = e.video)
    || ARRAY(SELECT path FROM asset_file WHERE "assetId" = e.id OR
             "assetId" IN (SELECT id FROM excluded companion WHERE companion.id = e.video))
)), '[]')
FROM excluded e
WHERE NOT EXISTS (SELECT 1 FROM excluded photo WHERE photo.video = e.id);
COMMIT;
''' % ','.join(excluded)
    return read_catalog(database, query)


def scoped_ids(ids, assets):
    available = {asset.id for asset in assets}
    if not ids or not available.issuperset(ids):
        raise ValueError('This selection contains media outside managed storage')
    return include_motion(set(ids), assets) & available


def inspect_paths(root, wanted, key_policy, file_states=None):
    changes = []
    checked = 0
    encrypted_files = 0
    missing = 0
    verified_parents = set()
    for path, encrypted in wanted.items():
        source = root / path
        try:
            parent = source.parent
            if parent not in verified_parents:
                if parent.resolve(strict=True) != parent:
                    raise PermissionError('Unexpected symbolic link in managed photo storage')
                verified_parents.add(parent)
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    continue
                actual = descriptor_policy(fd)
            finally:
                os.close(fd)
        except FileNotFoundError:
            missing += 1
            if file_states is not None:
                file_states[path] = 'missing'
            continue
        if actual not in (None, key_policy):
            raise PermissionError('Unrecognized media encryption policy')
        checked += 1
        encrypted_files += actual is not None
        if file_states is not None:
            file_states[path] = 'encrypted' if actual is not None else 'plaintext'
        if (actual is not None) != encrypted:
            changes.append((path, encrypted, info.st_size, info.st_blocks * 512))
    return changes, {'managedFiles': checked, 'encryptedFiles': encrypted_files, 'missingFiles': missing}


def inspect_exceptions(root, database, overrides, key_policy, worker_phase):
    entries = plaintext_exceptions(database, overrides)
    paths_by_id = {entry['id']: {relative_path(path) for path in entry['paths']} for entry in entries}
    states = {}
    inspect_paths(root, {path: False for paths in paths_by_id.values() for path in paths}, key_policy, states)
    for entry in entries:
        actual = {states.get(path, 'missing') for path in paths_by_id[entry['id']]}
        if 'missing' in actual:
            phase = 'error'
        elif 'encrypted' not in actual:
            phase = 'complete'
        else:
            phase = 'encrypted' if worker_phase == 'complete' else worker_phase
        yield {'id': entry['id'], 'name': entry['name'], 'phase': phase}


def inspect_selection(root, database, rule, key_policy, overrides, ids, mode):
    data, assets = catalog(database)
    scope = scoped_ids(ids, assets)
    if mode is not None:
        overrides = apply_overrides(overrides, scope, mode)
    paths = {path for asset in assets if asset.id in scope for path in asset.paths}
    wanted = wanted_paths(rule, assets, data['albums'], overrides)
    states = {} if mode is None and len(ids) == 1 else None
    changes, coverage = inspect_paths(root, {path: wanted[path] for path in paths}, key_policy, states)
    if states is not None:
        coverage['files'] = [
            {'assetId': row['id'], 'kind': kind, 'edited': edited, 'state': states.get(path, 'missing')}
            for row in data['assets'] if row['id'] in scope
            for kind, path, edited in asset_files(row)
        ]
    return changes, coverage


def plan(root, database, rule, key_policy, overrides=None):
    data, assets = catalog(database)
    wanted = wanted_paths(rule, assets, data['albums'], overrides)
    for name in data['persons']:
        wanted[relative_path(name)] = rule['enabled']
    for directory in ('upload', 'library', 'thumbs', 'encoded-video', 'profile', 'backups', '.imports'):
        for folder, _, names in os.walk(root / directory):
            relative = os.path.relpath(folder, root)
            for name in names:
                if name != '.immich':
                    wanted.setdefault(relative + '/' + name, rule['enabled'])
    changes, coverage = inspect_paths(root, wanted, key_policy)
    return changes, {**coverage, 'externalAssets': data['external']}
