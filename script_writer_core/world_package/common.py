import base64
import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Optional

from .schema import (
    GRID_TARGET_TABLES,
    GENERATED_COLUMNS,
    IDENTITY_KEYS,
    MEDIA_SOURCE_TABLES,
    NESTED_RELATIONS,
    PARENT_ID_RELATIONS,
    SCRIPT_SOURCE_TABLES,
    SENSITIVE_KEYS,
    TABLE_SPECS,
)


REF_PREFIX = 'ref://'
KEY_PREFIX = 'key://'
ASSET_PREFIX = 'asset://'
ASSET_PATH_PREFIX = 'asset-path://'


def make_ref(table: str, value: Any) -> str:
    return f'{REF_PREFIX}{table}/{value}'


def make_key_ref(table: str, field: str, value: Any) -> str:
    return f'{KEY_PREFIX}{table}.{field}/{value}'


def parse_ref(value: Any) -> Optional[Dict[str, str]]:
    if not isinstance(value, str):
        return None
    if value.startswith(REF_PREFIX):
        body = value[len(REF_PREFIX):]
        if '/' not in body:
            return None
        table, ref_id = body.rsplit('/', 1)
        return {'kind': 'id', 'table': table, 'value': ref_id}
    if value.startswith(KEY_PREFIX):
        body = value[len(KEY_PREFIX):]
        if '/' not in body or '.' not in body.split('/', 1)[0]:
            return None
        target, ref_id = body.rsplit('/', 1)
        table, field = target.split('.', 1)
        return {'kind': 'key', 'table': table, 'field': field, 'value': ref_id}
    return None


def _normalized_key(key: Any) -> str:
    return str(key).replace('_', '').lower()


def _is_identity_key(key: Any) -> bool:
    normalized = _normalized_key(key)
    return normalized in {_normalized_key(item) for item in IDENTITY_KEYS}


def _is_sensitive_key(key: Any) -> bool:
    normalized = _normalized_key(key)
    return normalized in {_normalized_key(item) for item in SENSITIVE_KEYS}


def strip_identity_fields(value: Dict[str, Any]) -> Dict[str, Any]:
    return {key: item for key, item in value.items() if not _is_identity_key(key)}


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode('ascii')
    raise TypeError(f'不支持的世界包 JSON 类型: {type(value).__name__}')


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=_json_default)


def _scrub_string(value: str, parent_key: Optional[str] = None) -> str:
    stripped = value.strip()
    if not stripped or stripped[0] not in '[{':
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return value
    return dumps(scrub_nested(parsed, parent_key))


def scrub_nested(value: Any, parent_key: Optional[str] = None) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if _is_sensitive_key(key):
                continue
            if _is_identity_key(key):
                normalized = _normalized_key(key)
                result[key] = 'target://user' if 'user' in normalized or normalized.endswith('by') else 'target://world'
                continue
            relation = NESTED_RELATIONS.get(str(key))
            if relation and item is not None and not isinstance(item, (dict, list)) and not parse_ref(item):
                result[key] = make_ref(relation, item)
                continue
            if str(key) == 'segment_ai_tool_ids' and isinstance(item, list):
                result[key] = [make_ref('ai_tools', entry) for entry in item]
                continue
            if str(key) == 'parent_summary_ids' and isinstance(item, list):
                result[key] = [make_key_ref('chat_history_summaries', 'summary_id', entry) for entry in item]
                continue
            if str(key) == 'id' and parent_key in PARENT_ID_RELATIONS:
                result[key] = make_ref(PARENT_ID_RELATIONS[parent_key], item)
                continue
            result[key] = scrub_nested(item, str(key))
        return result
    if isinstance(value, list):
        if parent_key == 'segment_ai_tool_ids':
            return [entry if parse_ref(entry) else make_ref('ai_tools', entry) for entry in value]
        if parent_key == 'parent_summary_ids':
            return [
                entry if parse_ref(entry) else make_key_ref('chat_history_summaries', 'summary_id', entry)
                for entry in value
            ]
        return [scrub_nested(item, parent_key) for item in value]
    if isinstance(value, str):
        return _scrub_string(value, parent_key)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode('ascii')
    return value


def _serialize_grid_targets(row: Dict[str, Any]) -> None:
    table = GRID_TARGET_TABLES.get(int(row.get('item_type') or 0))
    raw = row.get('target_entity_ids_json')
    if not table or not raw:
        return
    parsed = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return
    if isinstance(parsed, list):
        converted = [make_ref(table, item) for item in parsed]
        row['target_entity_ids_json'] = dumps(converted) if isinstance(raw, str) else converted


def serialize_table_row(table: str, row: Dict[str, Any]) -> Dict[str, Any]:
    spec = TABLE_SPECS[table]
    record_id = row['id']
    result = {}
    for key, value in row.items():
        if key == 'id' or key in GENERATED_COLUMNS.get(table, set()) or _is_identity_key(key) or _is_sensitive_key(key):
            continue
        if key == 'comfyui_base_url':
            continue
        if key in spec.relations:
            result[key] = make_ref(spec.relations[key], value) if value is not None else None
        elif key in spec.key_relations:
            target_table, target_field = spec.key_relations[key]
            result[key] = make_key_ref(target_table, target_field, value) if value is not None else None
        elif key in {'source_id', 'source_type'} and table in {'media_file_mapping', 'script_split_task'}:
            continue
        else:
            result[key] = value

    if table == 'media_file_mapping' and row.get('source_id') is not None:
        source_table = MEDIA_SOURCE_TABLES.get(int(row.get('entity_type') or 0))
        if source_table:
            result['source_id'] = make_ref(source_table, row['source_id'])
        else:
            result['source_id'] = None
    elif table == 'script_split_task' and row.get('source_id') is not None:
        source_table = SCRIPT_SOURCE_TABLES.get(str(row.get('source_type') or ''))
        result['source_type'] = row.get('source_type')
        result['source_id'] = make_ref(source_table, row['source_id']) if source_table else None
    elif table == 'script_split_task':
        result['source_type'] = row.get('source_type')

    if table == 'grid_image_tasks':
        _serialize_grid_targets(result)

    result = scrub_nested(result)
    result['ref'] = 'world' if table == 'world' else f'{table}:{record_id}'
    return result


def serialize_tables(tables: Dict[str, list]) -> Dict[str, list]:
    return {
        table: [serialize_table_row(table, row) for row in rows]
        for table, rows in tables.items()
    }


class AssetCollector:
    _URL_RE = re.compile(r"(?P<url>(?:https?://[^\s/'\"()<>]+)?/upload/[\w./%@+-]+)")
    _RELATIVE_RE = re.compile(r"(?<![\w/])(?P<url>upload/[\w./%@+-]+)")

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        self.assets = []
        self._by_upload_path = {}

    def sanitize(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: self.sanitize(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.sanitize(item) for item in value]
        if isinstance(value, str):
            upload_root = str((self.base_dir / 'upload').resolve()).replace('\\', '/').rstrip('/')
            normalized = value.replace('\\', '/')
            if normalized.startswith(f'{upload_root}/'):
                relative = normalized[len(upload_root) + 1:]
                asset_id = self._register(f'upload/{relative}')
                return f'{ASSET_PATH_PREFIX}{asset_id}'
            value = self._URL_RE.sub(self._replace_match, value)
            if ASSET_PREFIX not in value:
                value = self._RELATIVE_RE.sub(self._replace_match, value)
            return value
        return value

    def _replace_match(self, match: re.Match) -> str:
        url = match.group('url')
        upload_path = url.split('/upload/', 1)[1] if '/upload/' in url else url[len('upload/'):]
        upload_path = f'upload/{upload_path}'
        asset_id = self._register(upload_path)
        if url.startswith('upload/'):
            return f'{ASSET_PATH_PREFIX}{asset_id}'
        return match.group(0).replace(url, f'{ASSET_PREFIX}{asset_id}')

    def _register(self, upload_path: str) -> str:
        if upload_path in self._by_upload_path:
            return self._by_upload_path[upload_path]['asset_id']
        pure = PurePosixPath(upload_path)
        if pure.is_absolute() or '..' in pure.parts or '\\' in upload_path:
            raise ValueError(f'非法资产路径: {upload_path}')
        relative = PurePosixPath(*pure.parts[1:])
        source = self.base_dir / 'upload' / Path(*relative.parts)
        resolved = source.resolve()
        upload_root = (self.base_dir / 'upload').resolve()
        if upload_root not in resolved.parents or not resolved.is_file():
            raise FileNotFoundError(f'世界资产文件不存在: {upload_path}')
        digest = hashlib.sha256()
        with resolved.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        asset_id = f'asset_{len(self.assets) + 1}'
        suffix = resolved.suffix
        entry = f'full_assets/{asset_id}{suffix}'
        metadata = {
            'asset_id': asset_id,
            'entry': entry,
            'upload_dir': relative.parent.as_posix(),
            'file_name': resolved.name,
            'sha256': digest.hexdigest(),
            'size': resolved.stat().st_size,
            'source_path': str(resolved),
        }
        self.assets.append(metadata)
        self._by_upload_path[upload_path] = metadata
        return asset_id

    def public_metadata(self) -> list:
        return [
            {key: value for key, value in asset.items() if key != 'source_path'}
            for asset in self.assets
        ]

    def write_assets(self, zipf) -> None:
        for asset in self.assets:
            zipf.write(asset['source_path'], asset['entry'])
