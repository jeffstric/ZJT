import json
import os
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from config.constant import (
    WORLD_FULL_EXPORT_FORMAT,
    WORLD_FULL_EXPORT_LEGACY_VERSION,
    WORLD_FULL_SNAPSHOT_FILENAME,
)

from .common import AssetCollector, dumps, scrub_nested, serialize_tables, strip_identity_fields
from .business import build_business_id_aliases, normalize_business_refs
from .schema import EXPORT_ORDER, MEDIA_SOURCE_TABLES, SCRIPT_SOURCE_TABLES
from .store import MySQLWorldPackageStore


def _ids(rows: Iterable[Dict[str, Any]]) -> List[int]:
    return [int(row['id']) for row in rows if row.get('id') is not None]


def _unique(values: Iterable[Any]) -> List[Any]:
    return list(dict.fromkeys(value for value in values if value is not None))


def _nested_values(value: Any, key: str) -> List[Any]:
    found = []
    if isinstance(value, dict):
        for item_key, item in value.items():
            if item_key == key and not isinstance(item, (dict, list)):
                found.append(item)
            else:
                found.extend(_nested_values(item, key))
    elif isinstance(value, list):
        for item in value:
            found.extend(_nested_values(item, key))
    elif isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith('{') or stripped.startswith('['):
            try:
                found.extend(_nested_values(json.loads(value), key))
            except (TypeError, ValueError):
                pass
    return found


class FullWorldSnapshotBuilder:
    def __init__(self, store=None):
        self.store = store or MySQLWorldPackageStore()

    def build(self, user_id: str, world_id: str, base_dir: Path) -> Dict[str, Any]:
        del user_id
        with self.store.transaction():
            tables = self._collect_tables(int(world_id))

        serialized = serialize_tables(tables)
        aliases = build_business_id_aliases(tables)
        serialized = normalize_business_refs(serialized, aliases)
        collector = AssetCollector(Path(base_dir), store=self.store)
        serialized = collector.sanitize(serialized)
        counts = {table: len(rows) for table, rows in serialized.items()}
        return {
            'format': WORLD_FULL_EXPORT_FORMAT,
            'version': WORLD_FULL_EXPORT_LEGACY_VERSION,
            'exported_at': datetime.now().isoformat(),
            'counts': counts,
            'tables': serialized,
            'assets': collector.public_metadata(),
            '_collector': collector,
        }

    def _collect_tables(self, world_id: int) -> Dict[str, List[Dict[str, Any]]]:
        store = self.store
        world = store.fetch_one('world', 'id', world_id)
        if not world:
            raise FileNotFoundError(f'世界不存在: {world_id}')
        tables = {'world': [world]}

        for table in ('character', 'location', 'props', 'script', 'video_workflow'):
            column = 'default_world_id' if table == 'video_workflow' else 'world_id'
            tables[table] = store.fetch_where_in(table, column, [world_id])

        tables['storyboard'] = store.fetch_where_in('storyboard', 'world_id', [world_id])
        storyboard_ids = _ids(tables['storyboard'])
        tables['storyboard_scene'] = store.fetch_where_in('storyboard_scene', 'storyboard_id', storyboard_ids)
        scene_ids = _ids(tables['storyboard_scene'])
        tables['storyboard_scene_asset'] = store.fetch_where_in('storyboard_scene_asset', 'scene_id', scene_ids)
        asset_ids = _ids(tables['storyboard_scene_asset'])
        tables['storyboard_dialogue'] = store.fetch_where_in('storyboard_dialogue', 'scene_id', scene_ids)
        dialogue_ids = _ids(tables['storyboard_dialogue'])
        tables['storyboard_dialogue_audio'] = store.fetch_where_in(
            'storyboard_dialogue_audio', 'dialogue_id', dialogue_ids,
        )
        ai_audio_ids = _unique(row.get('ai_audio_id') for row in tables['storyboard_dialogue_audio'])
        tables['ai_audio'] = store.fetch_where_in('ai_audio', 'id', ai_audio_ids)

        tables['storyboard_image_batch_job'] = store.fetch_where_in(
            'storyboard_image_batch_job', 'storyboard_id', storyboard_ids,
        )
        batch_job_ids = _ids(tables['storyboard_image_batch_job'])
        tables['storyboard_image_batch_item'] = store.fetch_where_in(
            'storyboard_image_batch_item', 'job_id', batch_job_ids,
        )

        tables['location_multi_angle_tasks'] = store.fetch_where_in(
            'location_multi_angle_tasks', 'world_id', [world_id],
        )

        ai_tool_ids = _unique(
            [row.get('ai_tool_id') for row in tables['storyboard_scene_asset']]
            + [row.get('ai_tool_id') for row in tables['storyboard_image_batch_item']]
            + [row.get('ai_tool_task_id') for row in tables['location_multi_angle_tasks']]
        )
        tables['ai_tools'] = store.fetch_where_in('ai_tools', 'id', ai_tool_ids)
        compose_ids = _unique(_nested_values(tables['ai_tools'], 'compose_job_id'))
        tables['compose_jobs'] = store.fetch_where_in('compose_jobs', 'id', compose_ids)
        segment_tool_ids = []
        for compose in tables['compose_jobs']:
            raw_segments = compose.get('segment_ai_tool_ids')
            if isinstance(raw_segments, str):
                try:
                    raw_segments = json.loads(raw_segments)
                except (TypeError, ValueError):
                    raw_segments = []
            if isinstance(raw_segments, list):
                segment_tool_ids.extend(raw_segments)
        known_tool_ids = set(_ids(tables['ai_tools']))
        missing_tool_ids = [
            int(value) for value in _unique(segment_tool_ids)
            if int(value) not in known_tool_ids
        ]
        tables['ai_tools'].extend(store.fetch_where_in('ai_tools', 'id', missing_tool_ids))

        source_tables = {
            'storyboard': set(storyboard_ids),
            'video_workflow': set(_ids(tables['video_workflow'])),
            'script': set(_ids(tables['script'])),
        }
        source_ids = set().union(*source_tables.values()) if any(source_tables.values()) else set()
        scene_split_ids = _unique(row.get('script_split_task_id') for row in tables['storyboard_scene'])
        split_candidates = store.fetch_where_in('script_split_task', 'source_id', source_ids)
        split_by_id = store.fetch_where_in('script_split_task', 'id', scene_split_ids)
        split_rows = {}
        for row in list(split_candidates) + list(split_by_id):
            target_table = SCRIPT_SOURCE_TABLES.get(str(row.get('source_type') or ''))
            if int(row['id']) in {int(value) for value in scene_split_ids} or (
                target_table and int(row.get('source_id') or 0) in source_tables.get(target_table, set())
            ):
                split_rows[int(row['id'])] = row
        tables['script_split_task'] = list(split_rows.values())
        split_task_ids = _ids(tables['script_split_task'])
        tables['script_split_segment'] = store.fetch_where_in(
            'script_split_segment', 'task_id', split_task_ids,
        )
        spatial_by_board = store.fetch_where_in('spatial_3d_task', 'storyboard_id', storyboard_ids)
        spatial_by_split = store.fetch_where_in('spatial_3d_task', 'script_split_task_id', split_task_ids)
        tables['spatial_3d_task'] = list({
            int(row['id']): row for row in list(spatial_by_board) + list(spatial_by_split)
        }.values())

        tables['chat_sessions'] = store.fetch_where_in('chat_sessions', 'world_id', [world_id])
        session_ids = _unique(row.get('session_id') for row in tables['chat_sessions'])
        tables['agent_tasks'] = store.fetch_where_in('agent_tasks', 'world_id', [world_id])
        agent_task_ids = _unique(row.get('task_id') for row in tables['agent_tasks'])
        tables['agent_task_messages'] = store.fetch_where_in(
            'agent_task_messages', 'task_id', agent_task_ids,
        )
        tables['agent_verifications'] = store.fetch_where_in(
            'agent_verifications', 'task_id', agent_task_ids,
        )
        tables['chat_messages'] = store.fetch_where_in('chat_messages', 'session_id', session_ids)
        tables['chat_history_summaries'] = store.fetch_where_in(
            'chat_history_summaries', 'session_id', session_ids,
        )
        tables['user_preferences'] = store.fetch_where_in('user_preferences', 'world_id', [str(world_id)])

        media_ids = _unique(
            [row.get('media_mapping_id') for row in tables['ai_tools']]
            + [row.get('media_mapping_id') for row in tables['storyboard_scene_asset']]
            + [row.get('media_mapping_id') for row in tables['compose_jobs']]
        )
        media_by_id = store.fetch_where_in('media_file_mapping', 'id', media_ids)
        source_id_candidates = _unique(
            _ids(tables['character']) + _ids(tables['location']) + _ids(tables['props'])
            + _ids(tables['video_workflow']) + _ids(tables['ai_tools'])
            + _ids(tables['ai_audio']) + asset_ids + _ids(tables['compose_jobs'])
        )
        media_by_source = store.fetch_where_in('media_file_mapping', 'source_id', source_id_candidates)
        media_rows = {int(row['id']): row for row in media_by_id}
        exported_ids = {
            'character': set(_ids(tables['character'])),
            'location': set(_ids(tables['location'])),
            'props': set(_ids(tables['props'])),
            'video_workflow': set(_ids(tables['video_workflow'])),
            'ai_tools': set(_ids(tables['ai_tools'])),
            'ai_audio': set(_ids(tables['ai_audio'])),
            'storyboard_scene_asset': set(asset_ids),
            'compose_jobs': set(_ids(tables['compose_jobs'])),
        }
        for row in media_by_source:
            source_table = MEDIA_SOURCE_TABLES.get(int(row.get('entity_type') or 0))
            if source_table and int(row.get('source_id') or 0) in exported_ids.get(source_table, set()):
                media_rows[int(row['id'])] = row
        tables['media_file_mapping'] = list(media_rows.values())

        return {table: tables.get(table, []) for table in EXPORT_ORDER}


def export_full_world(manager, user_id: str, world_id: str, legacy_export, store=None) -> str:
    legacy_zip = legacy_export(user_id, world_id)
    snapshot = None
    output_path = f'{legacy_zip}.full.tmp'
    collector = None
    try:
        builder = FullWorldSnapshotBuilder(store=store)
        snapshot = builder.build(user_id, world_id, manager.base_dir)
        collector = snapshot.pop('_collector')
        with zipfile.ZipFile(legacy_zip, 'r') as source, zipfile.ZipFile(
            output_path, 'w', zipfile.ZIP_DEFLATED,
        ) as target:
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
                        parsed['full_export_version'] = WORLD_FULL_EXPORT_LEGACY_VERSION
                    data = dumps(parsed).encode('utf-8')
                target.writestr(filename, data)
            snapshot['assets'] = collector.public_metadata()
            manifest = {
                'format': WORLD_FULL_EXPORT_FORMAT,
                'version': WORLD_FULL_EXPORT_LEGACY_VERSION,
                'exported_at': snapshot['exported_at'],
                'counts': snapshot['counts'],
                'asset_count': len(snapshot['assets']),
            }
            target.writestr('manifest.json', dumps(manifest))
            target.writestr(WORLD_FULL_SNAPSHOT_FILENAME, dumps(snapshot))
            collector.write_assets(target)
        os.replace(output_path, legacy_zip)
        return legacy_zip
    except Exception:
        if snapshot is not None:
            snapshot.pop('_collector', None)
        if os.path.exists(output_path):
            os.unlink(output_path)
        if os.path.exists(legacy_zip):
            os.unlink(legacy_zip)
        raise
    finally:
        if collector is not None:
            collector.close()
