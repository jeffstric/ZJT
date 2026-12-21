import hashlib
import json
import os
import re
import shutil
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple

from config.constant import (
    FilePathConstants,
    WORLD_FULL_ASSET_DIR_NAME,
    WORLD_FULL_EXPORT_FORMAT,
    WORLD_FULL_EXPORT_LEGACY_VERSION,
    WORLD_FULL_SNAPSHOT_FILENAME,
    WORLD_FULL_STAGING_SNAPSHOT_FILENAME,
    WORLD_FULL_V3_MARKER_FILENAME,
    WORLD_FULL_SNAPSHOT_DIR_NAME,
)

from .common import ASSET_PATH_PREFIX, ASSET_PREFIX, dumps, parse_ref
from .business import build_business_id_aliases, normalize_business_refs
from .schema import (
    ACTIVE_STATUS_VALUES,
    DIRECT_WORLD_TABLES,
    GENERATED_COLUMNS,
    IDENTITY_INJECTION,
    IMPORT_ORDER,
    TABLE_SPECS,
)
from .store import MySQLWorldPackageStore


def _world_path(base_dir: Path, user_id: str, world_id: str) -> Path:
    return (
        Path(base_dir) / FilePathConstants._SCRIPT_WRITER_USER_DATA_SUBDIR
        / str(user_id) / str(world_id)
    )


def _snapshot_path(base_dir: Path, user_id: str, world_id: str) -> Path:
    return _world_path(base_dir, user_id, world_id) / WORLD_FULL_STAGING_SNAPSHOT_FILENAME


def has_full_world_snapshot(base_dir: Path, user_id: str, world_id: str) -> bool:
    return _snapshot_path(base_dir, user_id, world_id).is_file()


def _safe_join(base: Path, entry: str) -> Path:
    pure = PurePosixPath(entry)
    if not entry or pure.is_absolute() or '..' in pure.parts or '\\' in entry or re.match(r'^[A-Za-z]:', entry):
        raise ValueError(f'非法世界包路径: {entry}')
    destination = base.joinpath(*pure.parts)
    resolved_base = base.resolve()
    resolved = destination.resolve()
    if resolved != resolved_base and resolved_base not in resolved.parents:
        raise ValueError(f'世界包路径越界: {entry}')
    return destination


def _validate_snapshot(snapshot: Dict[str, Any]) -> None:
    if snapshot.get('format') != WORLD_FULL_EXPORT_FORMAT:
        raise ValueError('不是受支持的全量世界包')
    if int(snapshot.get('version') or 0) != WORLD_FULL_EXPORT_LEGACY_VERSION:
        raise ValueError(f"不支持的世界包版本: {snapshot.get('version')}")
    if not isinstance(snapshot.get('tables'), dict):
        raise ValueError('全量世界包缺少 tables')
    if not isinstance(snapshot.get('assets'), list):
        raise ValueError('全量世界包缺少 assets')
    for table, rows in snapshot['tables'].items():
        if table not in TABLE_SPECS:
            raise ValueError(f'世界包包含未登记的表: {table}')
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f'世界包表结构非法: {table}')
        for row in rows:
            if not isinstance(row.get('ref'), str):
                raise ValueError(f'世界包记录缺少本地引用: {table}')
    asset_ids = [asset.get('asset_id') for asset in snapshot['assets']]
    if len(asset_ids) != len(set(asset_ids)):
        raise ValueError('世界包资产 ID 重复')


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def stage_full_world(zipf, base_path: Path) -> int:
    snapshot = json.loads(zipf.read(WORLD_FULL_SNAPSHOT_FILENAME).decode('utf-8'))
    _validate_snapshot(snapshot)
    base_path.mkdir(parents=True, exist_ok=True)
    snapshot_path = _safe_join(base_path, WORLD_FULL_STAGING_SNAPSHOT_FILENAME)
    temporary = _safe_join(base_path, f'{WORLD_FULL_STAGING_SNAPSHOT_FILENAME}.tmp')
    assets_dir = base_path / WORLD_FULL_ASSET_DIR_NAME
    snapshot_path.unlink(missing_ok=True)
    temporary.unlink(missing_ok=True)
    (base_path / WORLD_FULL_V3_MARKER_FILENAME).unlink(missing_ok=True)
    shutil.rmtree(base_path / WORLD_FULL_SNAPSHOT_DIR_NAME, ignore_errors=True)
    if assets_dir.exists():
        shutil.rmtree(assets_dir)
    try:
        for asset in snapshot['assets']:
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
        temporary.write_text(dumps(snapshot), encoding='utf-8')
        os.replace(temporary, snapshot_path)
        return len(snapshot['assets'])
    except Exception:
        snapshot_path.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
        shutil.rmtree(assets_dir, ignore_errors=True)
        raise


def _replace_assets(value: Any, url_by_asset: Dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: _replace_assets(item, url_by_asset) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_assets(item, url_by_asset) for item in value]
    if isinstance(value, str):
        for asset_id in sorted(url_by_asset, key=len, reverse=True):
            url = url_by_asset[asset_id]
            value = value.replace(f'{ASSET_PREFIX}{asset_id}', url)
            value = value.replace(f'{ASSET_PATH_PREFIX}{asset_id}', url.lstrip('/'))
        return value
    return value


def _copy_assets(
    assets: List[Dict[str, Any]], staging: Path, base_dir: Path, copied: List[Path],
) -> Dict[str, str]:
    url_by_asset = {}
    for asset in assets:
        source = _safe_join(staging, asset['entry'])
        upload_dir = str(asset.get('upload_dir') or '')
        if upload_dir == '.':
            upload_dir = ''
        pure_dir = PurePosixPath(upload_dir)
        if pure_dir.is_absolute() or '..' in pure_dir.parts or '\\' in upload_dir:
            raise ValueError(f'非法资产目标目录: {upload_dir}')
        suffix = Path(str(asset.get('file_name') or '')).suffix
        filename = f'{uuid.uuid4().hex}{suffix}'
        relative = PurePosixPath('upload', *pure_dir.parts, filename)
        destination = _safe_join(base_dir, relative.as_posix())
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        copied.append(destination)
        url = '/' + relative.as_posix()
        url_by_asset[asset['asset_id']] = url
    return url_by_asset


def _prepare_assets(
    snapshot: Dict[str, Any], staging: Path, base_dir: Path, copied: List[Path],
) -> Dict[str, Any]:
    url_by_asset = _copy_assets(snapshot['assets'], staging, base_dir, copied)
    restored = _replace_assets(snapshot, url_by_asset)
    _assert_assets_replaced(restored)
    return restored


def _assert_assets_replaced(value: Any) -> None:
    if isinstance(value, dict):
        for item in value.values():
            _assert_assets_replaced(item)
    elif isinstance(value, list):
        for item in value:
            _assert_assets_replaced(item)
    elif isinstance(value, str) and (ASSET_PREFIX in value or ASSET_PATH_PREFIX in value):
        raise ValueError('世界包包含未登记或不完整的资产引用')


def _resolve_ref(value: Any, id_maps: Dict[str, int], key_maps: Dict[Tuple[str, str, str], str], strict: bool) -> Any:
    parsed = parse_ref(value)
    if not parsed:
        return value
    if parsed['kind'] == 'id':
        ref = f"{parsed['table']}:{parsed['value']}"
        if ref not in id_maps:
            if strict:
                raise ValueError(f'世界包引用无法恢复: {ref}')
            return None
        return id_maps[ref]
    key = (parsed['table'], parsed['field'], parsed['value'])
    if key not in key_maps:
        if strict:
            raise ValueError(f"世界包业务键引用无法恢复: {parsed['table']}.{parsed['field']}/{parsed['value']}")
        return None
    return key_maps[key]


def _resolve_nested(value: Any, id_maps: Dict[str, int], key_maps: Dict[Tuple[str, str, str], str], strict: bool) -> Any:
    if isinstance(value, dict):
        return {key: _resolve_nested(item, id_maps, key_maps, strict) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_nested(item, id_maps, key_maps, strict) for item in value]
    if isinstance(value, str):
        if value == 'target://world':
            return id_maps['world']
        if value == 'target://user':
            return id_maps['user']
        parsed = parse_ref(value)
        if parsed:
            resolved = _resolve_ref(value, id_maps, key_maps, strict)
            return value if resolved is None and not strict else resolved
        stripped = value.strip()
        if stripped.startswith('{') or stripped.startswith('['):
            try:
                parsed_json = json.loads(value)
            except (TypeError, ValueError):
                return value
            return dumps(_resolve_nested(parsed_json, id_maps, key_maps, strict))
        return value
    return value


def _prepare_row(
    table: str,
    source_row: Dict[str, Any],
    user_id: str,
    world_id: str,
    id_maps: Dict[str, int],
    key_maps: Dict[Tuple[str, str, str], str],
    regenerate_uuid: bool,
) -> Dict[str, Any]:
    spec = TABLE_SPECS[table]
    data = {}
    for key, value in source_row.items():
        if key == 'ref' or key in GENERATED_COLUMNS.get(table, set()):
            continue
        parsed = parse_ref(value)
        if parsed:
            data[key] = _resolve_ref(value, id_maps, key_maps, not regenerate_uuid)
        else:
            data[key] = _resolve_nested(value, id_maps, key_maps, not regenerate_uuid)

    for field in spec.uuid_fields:
        old_value = source_row.get(field)
        if old_value is None:
            continue
        map_key = (table, field, str(old_value))
        if regenerate_uuid:
            key_maps[map_key] = uuid.uuid4().hex
        data[field] = key_maps[map_key]

    user_field, world_field = IDENTITY_INJECTION.get(table, (None, None))
    if user_field:
        data[user_field] = str(user_id)
    if world_field:
        data[world_field] = str(world_id)

    active = ACTIVE_STATUS_VALUES.get(table)
    if active and data.get('status') in active[0]:
        data['status'] = active[1]

    if table == 'media_file_mapping':
        if 'cloud_path' in data:
            data['cloud_path'] = None
        if data.get('local_path'):
            normalized_path = str(data['local_path']).replace('\\', '/')
            data['local_path_hash'] = hashlib.sha256(
                normalized_path.encode('utf-8'),
            ).hexdigest()

    for key, value in list(data.items()):
        if isinstance(value, (dict, list)):
            data[key] = dumps(value)
    return data


def _assert_blank_world(store, user_id: str, world_id: str) -> None:
    del user_id
    for table in (
        'character', 'location', 'props', 'script', 'video_workflow',
        'storyboard', 'grid_image_tasks', 'location_multi_angle_tasks',
    ):
        column = DIRECT_WORLD_TABLES[table]
        if store.fetch_where_in(table, column, [world_id]):
            raise ValueError('全量世界包只能提交到没有业务数据的空白世界，请先创建空白世界并完成导入，再新建画布')


def _restore_world_row(store, snapshot: Dict[str, Any], world_id: str) -> None:
    rows = snapshot['tables'].get('world') or []
    if len(rows) != 1:
        raise ValueError('全量世界包必须且只能包含一个世界')
    data = {
        key: value for key, value in rows[0].items()
        if key not in {'ref', 'create_time', 'update_time', 'is_deleted', 'deleted_at'}
    }
    store.update('world', int(world_id), data)


def restore_full_world(base_dir: Path, user_id: str, world_id: str, store=None) -> Dict[str, Any]:
    base_dir = Path(base_dir)
    staging = _world_path(base_dir, user_id, world_id)
    snapshot_file = _snapshot_path(base_dir, user_id, world_id)
    snapshot = json.loads(snapshot_file.read_text(encoding='utf-8'))
    _validate_snapshot(snapshot)
    aliases = build_business_id_aliases(snapshot['tables'])
    snapshot['tables'] = normalize_business_refs(snapshot['tables'], aliases)
    store = store or MySQLWorldPackageStore()
    inserted = []
    copied_files = []
    id_maps = {'world': int(world_id), 'user': str(user_id)}
    key_maps = {}
    try:
        snapshot = _prepare_assets(snapshot, staging, base_dir, copied_files)
        with store.transaction():
            store.lock_world(int(world_id))
            _assert_blank_world(store, user_id, world_id)
            store.replace_world_agent_history(int(world_id))
            _restore_world_row(store, snapshot, world_id)
            for table in IMPORT_ORDER:
                for source_row in snapshot['tables'].get(table) or []:
                    data = _prepare_row(
                        table, source_row, user_id, world_id,
                        id_maps, key_maps, regenerate_uuid=True,
                    )
                    if table == 'user_preferences':
                        new_id = store.upsert_preference(data)
                    else:
                        new_id = store.insert(table, data)
                    if source_row.get('ref'):
                        id_maps[source_row['ref']] = int(new_id)
                    inserted.append((table, int(new_id), source_row, data))

            for table, new_id, source_row, initial_data in inserted:
                if table == 'user_preferences':
                    continue
                data = _prepare_row(
                    table, source_row, user_id, world_id,
                    id_maps, key_maps, regenerate_uuid=False,
                )
                if data != initial_data:
                    store.update(table, new_id, data)

        shutil.rmtree(staging / WORLD_FULL_ASSET_DIR_NAME, ignore_errors=True)
        try:
            snapshot_file.unlink(missing_ok=True)
            (staging / WORLD_FULL_V3_MARKER_FILENAME).unlink(missing_ok=True)
        except OSError:
            pass
        return {
            'tables': {
                table: len(snapshot['tables'].get(table) or [])
                for table in IMPORT_ORDER
            },
            'assets': len(snapshot['assets']),
            'total': len(inserted),
        }
    except Exception:
        for path in copied_files:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def restore_legacy_media(
    zipf,
    assets: List[Dict[str, Any]],
    image_mapping: Dict[str, str],
    audio_mapping: Dict[str, str],
    upload_base: Path,
    safe_file,
) -> Dict[str, int]:
    counts = {'images': 0, 'audios': 0}
    by_file = {}
    for asset in assets:
        key = (asset.get('upload_dir'), asset.get('file_name'))
        by_file[key] = asset

    for kind, mapping in (
        ('images', image_mapping),
        ('audios', audio_mapping),
    ):
        for filename, url_path in (mapping or {}).items():
            if kind == 'images':
                match = re.search(r'/upload/(character|location|props)/pic/', url_path)
                if not match:
                    continue
                asset_dir = f'{match.group(1)}/pic'
                dest_dir = upload_base / match.group(1) / 'pic'
            else:
                asset_dir = 'character/voice'
                dest_dir = upload_base / 'character' / 'voice'
            asset = by_file.get((asset_dir, filename))
            if not asset:
                raise FileNotFoundError(f'v2 兼容媒体缺失: {asset_dir}/{filename}')
            destination = safe_file(dest_dir, filename)
            if destination is None:
                raise ValueError(f'非法兼容媒体路径: {filename}')
            if destination.exists():
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with zipf.open(asset['entry']) as source, destination.open('wb') as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
            counts[kind] += 1
    return counts
