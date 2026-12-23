import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List

from config.constant import (
    WORLD_FULL_ASSET_DIR_NAME,
    WORLD_FULL_ASSET_METADATA_FILENAME,
    WORLD_FULL_EXPORT_FORMAT,
    WORLD_FULL_EXPORT_LEGACY_VERSION,
    WORLD_FULL_EXPORT_VERSION,
    WORLD_FULL_MANIFEST_FILENAME,
    WORLD_FULL_SNAPSHOT_DIR_NAME,
    WORLD_FULL_SNAPSHOT_FILENAME,
    WORLD_FULL_V3_MARKER_FILENAME,
)

from .common import KEY_PREFIX, REF_PREFIX, dumps, parse_ref
from .business import build_business_id_aliases, normalize_business_refs
from .importer import (
    _assert_blank_world,
    _assert_assets_replaced,
    _copy_assets,
    _hash_file,
    _prepare_row,
    _replace_assets,
    _restore_world_row,
    _safe_join,
    _world_path,
)
from .schema import IMPORT_ORDER, TABLE_SPECS
from .store import MySQLWorldPackageStore


def get_full_world_zip_version(zipf) -> int | None:
    names = set(zipf.namelist())
    if WORLD_FULL_SNAPSHOT_FILENAME in names:
        return WORLD_FULL_EXPORT_LEGACY_VERSION
    if WORLD_FULL_MANIFEST_FILENAME not in names:
        return None
    try:
        manifest = json.loads(zipf.read(WORLD_FULL_MANIFEST_FILENAME).decode('utf-8'))
    except (TypeError, ValueError):
        return None
    if manifest.get('format') != WORLD_FULL_EXPORT_FORMAT:
        return None
    version = int(manifest.get('version') or 0)
    return version if version == WORLD_FULL_EXPORT_VERSION else None


def has_full_world_snapshot_v3(base_dir: Path, user_id: str, world_id: str) -> bool:
    return (_world_path(base_dir, user_id, world_id) / WORLD_FULL_V3_MARKER_FILENAME).is_file()


def _validate_v3_manifest(manifest: Dict[str, Any]) -> None:
    if manifest.get('format') != WORLD_FULL_EXPORT_FORMAT:
        raise ValueError('不是受支持的流式世界包')
    if int(manifest.get('version') or 0) != WORLD_FULL_EXPORT_VERSION:
        raise ValueError(f"不支持的世界包版本: {manifest.get('version')}")
    if not isinstance(manifest.get('counts'), dict):
        raise ValueError('流式世界包缺少 counts')


def _validate_assets(assets: Any) -> List[Dict[str, Any]]:
    if not isinstance(assets, list):
        raise ValueError('流式世界包 assets.json 必须是数组')
    asset_ids = [asset.get('asset_id') for asset in assets]
    if len(asset_ids) != len(set(asset_ids)):
        raise ValueError('世界包资产 ID 重复')
    return assets


def _iter_table_rows(staging: Path, table: str):
    path = staging / WORLD_FULL_SNAPSHOT_DIR_NAME / f'{table}.ndjson'
    if not path.is_file():
        return
    with path.open('r', encoding='utf-8') as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get('ref'), str):
                raise ValueError(f'{table}.ndjson 第 {line_number} 行缺少本地引用')
            yield row


def stage_full_world_v3(zipf, base_path: Path) -> int:
    manifest = json.loads(zipf.read(WORLD_FULL_MANIFEST_FILENAME).decode('utf-8'))
    _validate_v3_manifest(manifest)
    assets = _validate_assets(json.loads(zipf.read(WORLD_FULL_ASSET_METADATA_FILENAME).decode('utf-8')))
    base_path.mkdir(parents=True, exist_ok=True)
    marker = base_path / WORLD_FULL_V3_MARKER_FILENAME
    temporary = base_path / f'{WORLD_FULL_V3_MARKER_FILENAME}.tmp'
    snapshot_dir = base_path / WORLD_FULL_SNAPSHOT_DIR_NAME
    assets_dir = base_path / WORLD_FULL_ASSET_DIR_NAME
    marker.unlink(missing_ok=True)
    temporary.unlink(missing_ok=True)
    (base_path / WORLD_FULL_SNAPSHOT_FILENAME).unlink(missing_ok=True)
    shutil.rmtree(snapshot_dir, ignore_errors=True)
    shutil.rmtree(assets_dir, ignore_errors=True)
    try:
        for info in zipf.infolist():
            if not info.filename.startswith(f'{WORLD_FULL_SNAPSHOT_DIR_NAME}/') or not info.filename.endswith('.ndjson'):
                continue
            table = Path(info.filename).stem
            if table not in TABLE_SPECS:
                raise ValueError(f'世界包包含未登记的表: {table}')
            destination = _safe_join(base_path, info.filename)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with zipf.open(info) as source, destination.open('wb') as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
        world_rows = list(_iter_table_rows(base_path, 'world'))
        if len(world_rows) != 1:
            raise ValueError('全量世界包必须且只能包含一个世界')
        for table in manifest['counts']:
            if table not in TABLE_SPECS:
                raise ValueError(f'世界包包含未登记的表: {table}')
            actual = sum(1 for _ in _iter_table_rows(base_path, table))
            if actual != int(manifest['counts'][table]):
                raise ValueError(f'世界包表记录数不符: {table}')

        for asset in assets:
            asset_id = str(asset.get('asset_id') or '')
            entry = str(asset.get('entry') or '')
            if not re.fullmatch(r'asset_\d+', asset_id):
                raise ValueError(f'非法资产 ID: {asset_id}')
            if not entry.startswith(f'{WORLD_FULL_ASSET_DIR_NAME}/{asset_id}'):
                raise ValueError(f'资产路径与 ID 不匹配: {entry}')
            destination = _safe_join(base_path, entry)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with zipf.open(entry) as source, destination.open('wb') as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
            if destination.stat().st_size != int(asset.get('size') or 0):
                raise ValueError(f'资产大小校验失败: {asset_id}')
            if _hash_file(destination) != asset.get('sha256'):
                raise ValueError(f'资产哈希校验失败: {asset_id}')
        marker_data = dict(manifest)
        marker_data['assets'] = assets
        temporary.write_text(dumps(marker_data), encoding='utf-8')
        os.replace(temporary, marker)
        return len(assets)
    except Exception:
        marker.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
        shutil.rmtree(snapshot_dir, ignore_errors=True)
        shutil.rmtree(assets_dir, ignore_errors=True)
        raise


def _contains_ref(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_contains_ref(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_ref(item) for item in value)
    return isinstance(value, str) and (REF_PREFIX in value or KEY_PREFIX in value)


def _needs_second_pass(source_row: Dict[str, Any], initial_data: Dict[str, Any]) -> bool:
    for key, value in source_row.items():
        if parse_ref(value) and initial_data.get(key) is None:
            return True
    return _contains_ref(initial_data)


def restore_full_world_v3(base_dir: Path, user_id: str, world_id: str, store=None) -> Dict[str, Any]:
    base_dir = Path(base_dir)
    staging = _world_path(base_dir, user_id, world_id)
    marker = staging / WORLD_FULL_V3_MARKER_FILENAME
    manifest = json.loads(marker.read_text(encoding='utf-8'))
    _validate_v3_manifest(manifest)
    assets = _validate_assets(manifest.get('assets'))
    store = store or MySQLWorldPackageStore()
    copied_files = []
    id_maps = {'world': int(world_id), 'user': str(user_id)}
    key_maps = {}
    deferred = {}
    counts = {}
    aliases = {}
    for table in ('video_workflow', 'storyboard_scene'):
        aliases.update(build_business_id_aliases(_iter_table_rows(staging, table)))
    try:
        url_by_asset = _copy_assets(assets, staging, base_dir, copied_files)
        with store.transaction():
            store.lock_world(int(world_id))
            _assert_blank_world(store, user_id, world_id)
            store.replace_world_agent_history(int(world_id))
            world_rows = [
                normalize_business_refs(_replace_assets(row, url_by_asset), aliases)
                for row in _iter_table_rows(staging, 'world')
            ]
            _restore_world_row(store, {'tables': {'world': world_rows}}, world_id)

            for table in IMPORT_ORDER:
                counts[table] = 0
                for raw_row in _iter_table_rows(staging, table):
                    source_row = normalize_business_refs(
                        _replace_assets(raw_row, url_by_asset), aliases,
                    )
                    _assert_assets_replaced(source_row)
                    data = _prepare_row(
                        table, source_row, user_id, world_id,
                        id_maps, key_maps, regenerate_uuid=True,
                    )
                    if table == 'user_preferences':
                        new_id = store.upsert_preference(data)
                    else:
                        new_id = store.insert(table, data)
                    ref = source_row['ref']
                    id_maps[ref] = int(new_id)
                    if table != 'user_preferences' and _needs_second_pass(source_row, data):
                        deferred.setdefault(table, {})[ref] = (int(new_id), data)
                    counts[table] += 1

            for table, candidates in deferred.items():
                for raw_row in _iter_table_rows(staging, table):
                    ref = raw_row['ref']
                    if ref not in candidates:
                        continue
                    new_id, initial_data = candidates[ref]
                    source_row = normalize_business_refs(
                        _replace_assets(raw_row, url_by_asset), aliases,
                    )
                    data = _prepare_row(
                        table, source_row, user_id, world_id,
                        id_maps, key_maps, regenerate_uuid=False,
                    )
                    if data != initial_data:
                        store.update(table, new_id, data)

        shutil.rmtree(staging / WORLD_FULL_SNAPSHOT_DIR_NAME, ignore_errors=True)
        shutil.rmtree(staging / WORLD_FULL_ASSET_DIR_NAME, ignore_errors=True)
        try:
            marker.unlink(missing_ok=True)
            (staging / WORLD_FULL_SNAPSHOT_FILENAME).unlink(missing_ok=True)
        except OSError:
            pass
        return {
            'tables': counts,
            'assets': len(assets),
            'total': sum(counts.values()),
        }
    except Exception:
        for path in copied_files:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
