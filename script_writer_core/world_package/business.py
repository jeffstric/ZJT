import json
import re
from collections.abc import Iterable
from typing import Any, Dict, Optional, Tuple

from .common import make_ref, parse_ref


BUSINESS_ID_PATTERN = re.compile(r'^(?P<prefix>prop|loc|char)_[A-Za-z0-9_]+$')
PREFIX_TO_TABLE = {
    'prop': 'props',
    'loc': 'location',
    'char': 'character',
}
TABLE_DB_FIELDS = {
    'props': ('props_db_id', 'prop_db_id', 'db_id'),
    'location': ('location_db_id', 'db_id'),
    'character': ('character_db_id', 'db_id'),
}


def _business_parts(value: Any) -> Optional[Tuple[str, str]]:
    if not isinstance(value, str):
        return None
    parsed = parse_ref(value)
    if parsed and parsed['kind'] == 'id':
        table = parsed['table']
        business_id = parsed['value']
        match = BUSINESS_ID_PATTERN.fullmatch(business_id)
        if match and PREFIX_TO_TABLE[match.group('prefix')] == table:
            return table, business_id
        return None
    match = BUSINESS_ID_PATTERN.fullmatch(value)
    if match:
        return PREFIX_TO_TABLE[match.group('prefix')], value
    return None


def _database_id(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def build_business_id_aliases(value: Any) -> Dict[Tuple[str, str], int]:
    aliases = {}

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            parts = _business_parts(item.get('id'))
            if parts:
                table, business_id = parts
                for field in TABLE_DB_FIELDS[table]:
                    database_id = _database_id(item.get(field))
                    if database_id is not None:
                        aliases[(table, business_id)] = database_id
                        break
            for child in item.values():
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)
        elif isinstance(item, Iterable) and not isinstance(item, (str, bytes)):
            for child in item:
                visit(child)
        elif isinstance(item, str):
            stripped = item.strip()
            if stripped.startswith('{') or stripped.startswith('['):
                try:
                    visit(json.loads(item))
                except (TypeError, ValueError):
                    pass

    visit(value)
    return aliases


def normalize_business_refs(value: Any, aliases: Dict[Tuple[str, str], int]) -> Any:
    if isinstance(value, dict):
        result = {key: normalize_business_refs(item, aliases) for key, item in value.items()}
        id_parts = _business_parts(result.get('id'))
        id_ref = parse_ref(result.get('id'))
        table = id_parts[0] if id_parts else (id_ref or {}).get('table')
        if not table:
            for relation_field, relation_table in (
                ('location_id', 'location'), ('character_id', 'character'), ('prop_id', 'props'),
            ):
                if result.get(relation_field) is not None:
                    table = relation_table
                    break
        if table in TABLE_DB_FIELDS:
            for relation_field, db_field, relation_table in (
                ('location_id', 'location_db_id', 'location'),
                ('character_id', 'character_db_id', 'character'),
                ('prop_id', 'props_db_id', 'props'),
            ):
                if _database_id(result.get(db_field)) is not None:
                    if result.get(relation_field) is not None:
                        result[relation_field] = make_ref(relation_table, result[db_field])
            for field in TABLE_DB_FIELDS[table]:
                if field == 'db_id':
                    continue
                if _database_id(result.get(field)) is not None:
                    result[field] = make_ref(table, result[field])
            if _database_id(result.get('db_id')) is not None:
                result['db_id'] = make_ref(table, result['db_id'])
        return result
    if isinstance(value, list):
        return [normalize_business_refs(item, aliases) for item in value]
    if isinstance(value, str):
        parts = _business_parts(value)
        if parts:
            table, business_id = parts
            database_id = aliases.get((table, business_id))
            if database_id is not None:
                return make_ref(table, database_id)
            return business_id
        stripped = value.strip()
        if stripped.startswith('{') or stripped.startswith('['):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                return value
            return json.dumps(
                normalize_business_refs(parsed, aliases), ensure_ascii=False,
            )
        return value
    return value
