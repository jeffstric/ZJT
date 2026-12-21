import json
import os
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from config.constant import (
    WORLD_FULL_ASSET_METADATA_FILENAME,
    WORLD_FULL_DB_BATCH_SIZE,
    WORLD_FULL_EXPORT_FORMAT,
    WORLD_FULL_EXPORT_VERSION,
    WORLD_FULL_MANIFEST_FILENAME,
    WORLD_FULL_SNAPSHOT_DIR_NAME,
)

from .common import AssetCollector, dumps, scrub_nested, serialize_table_row, strip_identity_fields
from .business import build_business_id_aliases, normalize_business_refs
from .exporter import _ids, _nested_values, _unique
from .schema import EXPORT_ORDER, MEDIA_SOURCE_TABLES, SCRIPT_SOURCE_TABLES
from .store import MySQLWorldPackageStore


def _rows(store, table: str, columns: Iterable[str], column: str, values: Iterable[Any]):
    return store.fetch_columns_where_in(table, columns, column, values)


def _build_filters(store, world_id: int, include_history: bool) -> Dict[str, Tuple[str, List[Any]]]:
    if not store.fetch_one('world', 'id', world_id):
        raise FileNotFoundError(f'世界不存在: {world_id}')
    filters = {'world': ('id', [world_id])}
    for table in ('character', 'location', 'props', 'script', 'video_workflow'):
        column = 'default_world_id' if table == 'video_workflow' else 'world_id'
        filters[table] = (column, [world_id])

    storyboard_rows = _rows(store, 'storyboard', ['id'], 'world_id', [world_id])
    storyboard_ids = _ids(storyboard_rows)
    filters['storyboard'] = ('world_id', [world_id])
    scene_rows = _rows(
        store, 'storyboard_scene',
        ['id', 'storyboard_id', 'script_split_task_id'], 'storyboard_id', storyboard_ids,
    )
    scene_ids = _ids(scene_rows)
    filters['storyboard_scene'] = ('storyboard_id', storyboard_ids)

    asset_rows = _rows(
        store, 'storyboard_scene_asset',
        ['id', 'scene_id', 'ai_tool_id', 'media_mapping_id'], 'scene_id', scene_ids,
    )
    asset_ids = _ids(asset_rows)
    filters['storyboard_scene_asset'] = ('scene_id', scene_ids)
    dialogue_rows = _rows(store, 'storyboard_dialogue', ['id'], 'scene_id', scene_ids)
    dialogue_ids = _ids(dialogue_rows)
    filters['storyboard_dialogue'] = ('scene_id', scene_ids)
    audio_rows = _rows(
        store, 'storyboard_dialogue_audio', ['id', 'dialogue_id', 'ai_audio_id'],
        'dialogue_id', dialogue_ids,
    )
    ai_audio_ids = _unique(row.get('ai_audio_id') for row in audio_rows)
    filters['storyboard_dialogue_audio'] = ('dialogue_id', dialogue_ids)
    filters['ai_audio'] = ('id', ai_audio_ids)

    ai_tool_ids = _unique(row.get('ai_tool_id') for row in asset_rows)
    compose_ids = set()
    split_task_ids = set()
    if include_history:
        batch_jobs = _rows(store, 'storyboard_image_batch_job', ['id'], 'storyboard_id', storyboard_ids)
        batch_job_ids = _ids(batch_jobs)
        filters['storyboard_image_batch_job'] = ('storyboard_id', storyboard_ids)
        batch_items = _rows(
            store, 'storyboard_image_batch_item', ['id', 'job_id', 'ai_tool_id'],
            'job_id', batch_job_ids,
        )
        filters['storyboard_image_batch_item'] = ('job_id', batch_job_ids)
        ai_tool_ids = _unique(ai_tool_ids + [row.get('ai_tool_id') for row in batch_items])
        filters['grid_image_tasks'] = ('world_id', [world_id])
        location_tasks = _rows(
            store, 'location_multi_angle_tasks', ['id', 'ai_tool_task_id'],
            'world_id', [world_id],
        )
        filters['location_multi_angle_tasks'] = ('world_id', [world_id])
        ai_tool_ids = _unique(ai_tool_ids + [row.get('ai_tool_task_id') for row in location_tasks])

    if ai_tool_ids:
        tool_rows = _rows(store, 'ai_tools', ['id', 'extra_config'], 'id', ai_tool_ids)
        compose_ids.update(_nested_values(tool_rows, 'compose_job_id'))
    compose_ids = _unique(compose_ids)
    compose_rows = _rows(store, 'compose_jobs', ['id', 'segment_ai_tool_ids'], 'id', compose_ids)
    segment_tool_ids = []
    for row in compose_rows:
        raw = row.get('segment_ai_tool_ids')
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                raw = []
        if isinstance(raw, list):
            segment_tool_ids.extend(raw)
    ai_tool_ids = _unique(ai_tool_ids + segment_tool_ids)
    filters['ai_tools'] = ('id', ai_tool_ids)
    filters['compose_jobs'] = ('id', compose_ids)

    if include_history:
        source_tables = {
            'storyboard': set(storyboard_ids),
            'video_workflow': set(_ids(_rows(store, 'video_workflow', ['id'], 'default_world_id', [world_id]))),
            'script': set(_ids(_rows(store, 'script', ['id'], 'world_id', [world_id]))),
        }
        source_ids = set().union(*source_tables.values()) if any(source_tables.values()) else set()
        scene_split_ids = _unique(row.get('script_split_task_id') for row in scene_rows)
        candidates = _rows(
            store, 'script_split_task', ['id', 'source_type', 'source_id'],
            'source_id', source_ids,
        )
        by_id = _rows(store, 'script_split_task', ['id', 'source_type', 'source_id'], 'id', scene_split_ids)
        split_task_ids = {
            int(row['id']) for row in list(candidates) + list(by_id)
            if int(row['id']) in {int(value) for value in scene_split_ids}
            or (
                SCRIPT_SOURCE_TABLES.get(str(row.get('source_type') or ''))
                and int(row.get('source_id') or 0) in source_tables[
                    SCRIPT_SOURCE_TABLES[str(row.get('source_type') or '')]
                ]
            )
        }
        split_task_ids = sorted(split_task_ids)
        filters['script_split_task'] = ('id', split_task_ids)
        filters['script_split_segment'] = ('task_id', split_task_ids)
        spatial_by_board = _rows(store, 'spatial_3d_task', ['id'], 'storyboard_id', storyboard_ids)
        spatial_by_split = _rows(store, 'spatial_3d_task', ['id'], 'script_split_task_id', split_task_ids)
        spatial_ids = _unique(_ids(spatial_by_board) + _ids(spatial_by_split))
        filters['spatial_3d_task'] = ('id', spatial_ids)

        sessions = _rows(store, 'chat_sessions', ['id', 'session_id'], 'world_id', [world_id])
        session_ids = _unique(row.get('session_id') for row in sessions)
        filters['chat_sessions'] = ('world_id', [world_id])
        agent_tasks = _rows(store, 'agent_tasks', ['id', 'task_id'], 'world_id', [world_id])
        agent_task_ids = _unique(row.get('task_id') for row in agent_tasks)
        filters['agent_tasks'] = ('world_id', [world_id])
        filters['agent_task_messages'] = ('task_id', agent_task_ids)
        filters['agent_verifications'] = ('task_id', agent_task_ids)
        filters['chat_messages'] = ('session_id', session_ids)
        filters['chat_history_summaries'] = ('session_id', session_ids)

    filters['user_preferences'] = ('world_id', [str(world_id)])

    ai_tool_rows = _rows(store, 'ai_tools', ['id', 'media_mapping_id'], 'id', ai_tool_ids)
    compose_rows = _rows(store, 'compose_jobs', ['id', 'media_mapping_id'], 'id', compose_ids)
    media_ids = _unique(
        [row.get('media_mapping_id') for row in ai_tool_rows]
        + [row.get('media_mapping_id') for row in asset_rows]
        + [row.get('media_mapping_id') for row in compose_rows]
    )
    media_by_id = _rows(store, 'media_file_mapping', ['id'], 'id', media_ids)
    media_selected = {int(row['id']) for row in media_by_id}
    source_id_candidates = _unique(
        _ids(_rows(store, 'character', ['id'], 'world_id', [world_id]))
        + _ids(_rows(store, 'location', ['id'], 'world_id', [world_id]))
        + _ids(_rows(store, 'props', ['id'], 'world_id', [world_id]))
        + _ids(_rows(store, 'video_workflow', ['id'], 'default_world_id', [world_id]))
        + _ids(ai_tool_rows) + ai_audio_ids + asset_ids + compose_ids
    )
    media_by_source = _rows(
        store, 'media_file_mapping', ['id', 'entity_type', 'source_id'],
        'source_id', source_id_candidates,
    )
    exported_ids = {
        'character': set(_ids(_rows(store, 'character', ['id'], 'world_id', [world_id]))),
        'location': set(_ids(_rows(store, 'location', ['id'], 'world_id', [world_id]))),
        'props': set(_ids(_rows(store, 'props', ['id'], 'world_id', [world_id]))),
        'video_workflow': set(_ids(_rows(store, 'video_workflow', ['id'], 'default_world_id', [world_id]))),
        'ai_tools': set(_ids(ai_tool_rows)),
        'ai_audio': set(ai_audio_ids),
        'storyboard_scene_asset': set(asset_ids),
        'compose_jobs': set(compose_ids),
    }
    for row in media_by_source:
        source_table = MEDIA_SOURCE_TABLES.get(int(row.get('entity_type') or 0))
        if source_table and int(row.get('source_id') or 0) in exported_ids.get(source_table, set()):
            media_selected.add(int(row['id']))
    filters['media_file_mapping'] = ('id', sorted(media_selected))
    return filters


def write_streaming_snapshot(
    zipf,
    store,
    world_id: int,
    base_dir: Path,
    include_history: bool,
    collector: AssetCollector,
) -> Dict[str, int]:
    counts = {}
    with store.transaction():
        filters = _build_filters(store, int(world_id), include_history)
        aliases = {}
        for table in ('video_workflow', 'storyboard_scene'):
            if table not in filters:
                continue
            column, values = filters[table]
            for rows in store.iter_batches(table, column, values, WORLD_FULL_DB_BATCH_SIZE):
                aliases.update(build_business_id_aliases(rows))
        for table in EXPORT_ORDER:
            if table not in filters:
                continue
            column, values = filters[table]
            counts[table] = 0
            entry = f'{WORLD_FULL_SNAPSHOT_DIR_NAME}/{table}.ndjson'
            with zipf.open(entry, 'w', force_zip64=True) as output:
                for rows in store.iter_batches(table, column, values, WORLD_FULL_DB_BATCH_SIZE):
                    for row in rows:
                        serialized = serialize_table_row(table, row)
                        if not include_history and table == 'storyboard_scene':
                            serialized['script_split_task_id'] = None
                        serialized = normalize_business_refs(serialized, aliases)
                        serialized = collector.sanitize(serialized)
                        output.write((dumps(serialized) + '\n').encode('utf-8'))
                        counts[table] += 1
    return counts


def export_full_world_streaming(
    manager,
    user_id: str,
    world_id: str,
    legacy_export,
    store=None,
    include_history: bool = False,
) -> str:
    legacy_zip = legacy_export(user_id, world_id)
    output_path = f'{legacy_zip}.full.tmp'
    store = store or MySQLWorldPackageStore()
    collector = AssetCollector(Path(manager.base_dir))
    try:
        with zipfile.ZipFile(legacy_zip, 'r') as source, zipfile.ZipFile(
            output_path, 'w', zipfile.ZIP_DEFLATED,
        ) as target:
            counts = write_streaming_snapshot(
                target, store, int(world_id), manager.base_dir,
                include_history, collector,
            )
            for info in source.infolist():
                if info.filename.startswith(('images/', 'audios/')):
                    continue
                data = source.read(info.filename)
                filename = info.filename
                if filename.startswith('worlds/') and filename.endswith('.json'):
                    filename = 'worlds/world.json'
                if filename.endswith('.json'):
                    parsed = json.loads(data.decode('utf-8'))
                    if isinstance(parsed, dict):
                        parsed = strip_identity_fields(parsed)
                    parsed = scrub_nested(parsed)
                    collector.sanitize(parsed)
                    if filename == 'metadata.json':
                        parsed['full_export_format'] = WORLD_FULL_EXPORT_FORMAT
                        parsed['full_export_version'] = WORLD_FULL_EXPORT_VERSION
                    data = dumps(parsed).encode('utf-8')
                target.writestr(filename, data)
            manifest = {
                'format': WORLD_FULL_EXPORT_FORMAT,
                'version': WORLD_FULL_EXPORT_VERSION,
                'include_history': bool(include_history),
                'counts': counts,
                'asset_count': len(collector.assets),
            }
            target.writestr(WORLD_FULL_MANIFEST_FILENAME, dumps(manifest))
            target.writestr(WORLD_FULL_ASSET_METADATA_FILENAME, dumps(collector.public_metadata()))
            collector.write_assets(target)
        os.replace(output_path, legacy_zip)
        return legacy_zip
    except Exception:
        if os.path.exists(output_path):
            os.unlink(output_path)
        if os.path.exists(legacy_zip):
            os.unlink(legacy_zip)
        raise
