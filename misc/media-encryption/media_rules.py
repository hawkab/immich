"""Selection and capacity estimates for managed media."""

from dataclasses import dataclass
from datetime import date
from uuid import UUID


def uuids(values):
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise ValueError('Asset and album IDs must be lists of UUIDs')
    return sorted({str(UUID(value)) for value in values})


def validate_rule(value):
    keys = {'enabled', 'all', 'from', 'to', 'assetIds', 'albumIds'}
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError('Invalid media encryption rule')
    if type(value['enabled']) is not bool or type(value['all']) is not bool:
        raise ValueError('Expected boolean values for enabled and all')
    normalized = {**value, 'assetIds': uuids(value['assetIds']), 'albumIds': uuids(value['albumIds'])}
    for key in ('from', 'to'):
        raw = value[key]
        if raw is not None and (not isinstance(raw, str) or date.fromisoformat(raw).isoformat() != raw):
            raise ValueError('Dates must use YYYY-MM-DD')
    if value['from'] and value['to'] and value['from'] > value['to']:
        raise ValueError('The start date must precede the end date')
    if value['enabled'] and not any(normalized[k] for k in ('all', 'from', 'to', 'assetIds', 'albumIds')):
        raise ValueError('Select every asset or at least one date, album or asset')
    return normalized


BATCH_BYTES = 64 * 1024**2
BATCH_FILES = 32


DEFAULT_RULE = {'enabled': True, 'all': True, 'from': None, 'to': None, 'assetIds': [], 'albumIds': []}


@dataclass(frozen=True)
class Asset:
    id: str
    date: str
    video: str | None
    paths: tuple[str, ...]


def select(rule, assets, memberships):
    if not rule['enabled']:
        return set()
    if rule['all']:
        return {asset.id for asset in assets}
    selected = set(rule['assetIds'])
    for album in rule['albumIds']:
        selected.update(memberships.get(album, ()))
    if rule['from'] or rule['to']:
        selected.update(asset.id for asset in assets if
                        (not rule['from'] or asset.date >= rule['from']) and
                        (not rule['to'] or asset.date <= rule['to']))
    return include_motion(selected, assets)


def include_motion(selected, assets):
    expanded = set(selected)
    for asset in assets:
        if asset.video and (asset.id in selected or asset.video in selected):
            expanded.update((asset.id, asset.video))
    return expanded


def apply_overrides(current, ids, mode):
    updated = current.copy()
    for ident in ids:
        if mode == 'inherit':
            updated.pop(ident, None)
        else:
            updated[ident] = mode == 'encrypted'
    return updated


def wanted_paths(rule, assets, memberships, overrides=None):
    selected = select(rule, assets, memberships)
    overrides = overrides if rule['enabled'] and overrides else {}
    wanted = {}
    for asset in assets:
        for path in asset.paths:
            wanted[path] = wanted.get(path, False) or overrides.get(asset.id, asset.id in selected)
    return wanted


def estimate(changes, cluster_size):
    result = {'encryptFiles': 0, 'decryptFiles': 0, 'encryptBytes': 0, 'decryptBytes': 0,
              'estimatedDeltaBytes': 0, 'stagingBytes': 0}
    batch_bytes = 0
    batch_files = 0
    for _, encrypted, size, allocated in changes:
        direction = 'encrypt' if encrypted else 'decrypt'
        result[direction + 'Files'] += 1
        result[direction + 'Bytes'] += size
        estimated_allocation = (size + cluster_size - 1) // cluster_size * cluster_size
        result['estimatedDeltaBytes'] += estimated_allocation - allocated
        batch_bytes += estimated_allocation
        batch_files += 1
        result['stagingBytes'] = max(result['stagingBytes'], batch_bytes)
        if batch_bytes >= BATCH_BYTES or batch_files >= BATCH_FILES:
            batch_bytes = batch_files = 0
    return result
