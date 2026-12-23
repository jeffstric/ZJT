import json
import hashlib
import zipfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from config.constant import WORLD_FULL_SNAPSHOT_FILENAME
from script_writer_core.world_package import common as world_common
from script_writer_core.world_package.common import AssetCollector, dumps
from script_writer_core.world_package.exporter import FullWorldSnapshotBuilder, export_full_world
from script_writer_core.world_package.streaming import export_full_world_streaming
from script_writer_core.world_package.streaming_import import restore_full_world_v3
from script_writer_core.world_package.importer import (
    restore_full_world,
    stage_full_world,
    _replace_assets,
)
from script_writer_core.file_manager import FileManager


class FakeStore:
    def __init__(self, tables):
        self.tables = {table: [dict(row) for row in rows] for table, rows in tables.items()}
        self.update_calls = []
        self.batch_sizes = []

    @contextmanager
    def transaction(self):
        yield self

    def fetch_one(self, table, column, value):
        rows = self.fetch_where_in(table, column, [value])
        return rows[0] if rows else None

    def fetch_where_in(self, table, column, values):
        expected = {str(value) for value in values}
        return [
            dict(row) for row in self.tables.get(table, [])
            if str(row.get(column)) in expected
        ]

    def lock_world(self, world_id):
        assert self.fetch_one('world', 'id', world_id)

    def fetch_columns_where_in(self, table, columns, column, values):
        rows = self.fetch_where_in(table, column, values)
        return [{key: row.get(key) for key in columns} for row in rows]

    def iter_batches(self, table, column, values, batch_size):
        expected = {str(value) for value in values}
        for offset in range(0, len(expected), batch_size):
            chunk = list(expected)[offset:offset + batch_size]
            rows = sorted(
                [dict(row) for row in self.tables.get(table, []) if str(row.get(column)) in chunk],
                key=lambda row: row['id'],
            )
            for index in range(0, len(rows), batch_size):
                batch = rows[index:index + batch_size]
                self.batch_sizes.append(len(batch))
                yield batch

    def replace_world_agent_history(self, world_id):
        sessions = self.fetch_where_in('chat_sessions', 'world_id', [world_id])
        session_ids = {row['session_id'] for row in sessions}
        tasks = self.fetch_where_in('agent_tasks', 'world_id', [world_id])
        task_ids = {row['task_id'] for row in tasks}
        self.tables['agent_task_messages'] = [
            row for row in self.tables.get('agent_task_messages', [])
            if row.get('task_id') not in task_ids
        ]
        self.tables['agent_verifications'] = [
            row for row in self.tables.get('agent_verifications', [])
            if row.get('task_id') not in task_ids
        ]
        self.tables['chat_history_summaries'] = [
            row for row in self.tables.get('chat_history_summaries', [])
            if row.get('session_id') not in session_ids
        ]
        self.tables['chat_messages'] = [
            row for row in self.tables.get('chat_messages', [])
            if row.get('session_id') not in session_ids
        ]
        self.tables['agent_tasks'] = [
            row for row in self.tables.get('agent_tasks', [])
            if str(row.get('world_id')) != str(world_id)
        ]
        self.tables['chat_sessions'] = [
            row for row in self.tables.get('chat_sessions', [])
            if str(row.get('world_id')) != str(world_id)
        ]

    def insert(self, table, data):
        rows = self.tables.setdefault(table, [])
        new_id = max([int(row['id']) for row in rows] or [1000]) + 1
        row = dict(data)
        row['id'] = new_id
        rows.append(row)
        return new_id

    def upsert_preference(self, data):
        for row in self.tables.setdefault('user_preferences', []):
            if (row['user_id'], row['world_id'], row['pref_type']) == (
                data['user_id'], data['world_id'], data['pref_type']
            ):
                row['config_value'] = data['config_value']
                return int(row['id'])
        return self.insert('user_preferences', data)

    def update(self, table, record_id, data):
        self.update_calls.append((table, record_id))
        row = self.fetch_one(table, 'id', record_id)
        row.update(data)
        self.tables[table] = [
            row if int(item['id']) == int(record_id) else item
            for item in self.tables[table]
        ]


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _source_tables(glb_url, frame_url, voice_url, video_url, character_url):
    return {
        'world': [{'id': 2, 'user_id': 1, 'name': '源世界', 'story_outline': '大纲'}],
        'character': [{
            'id': 20, 'world_id': 2, 'user_id': 1, 'name': '角色A', 'name_key': '角色A',
            'reference_image': character_url,
        }],
        'location': [{
            'id': 6, 'world_id': 2, 'user_id': 1, 'name': '房间',
            'parent_id': None, 'three_scene_code': "startScene('房间');\nmakeStage('地面', 4, 5, 0, 0);",
            'glb_url': glb_url, 'anchor_json': _json({'default': {'eye': [0, 1, 2]}}),
            'spatial_json': _json({'room': {'width': 4, 'depth': 5}}),
        }],
        'props': [{
            'id': 30, 'world_id': 2, 'user_id': 1, 'name': '惊堂木',
            'reference_image': frame_url,
        }],
        'video_workflow': [{
            'id': 8, 'user_id': 1, 'default_world_id': 2, 'name': '画布',
            'workflow_data': _json({'defaultWorldId': 2, 'nodes': [
                {'data': {'shotJson': {'sb_scene_id': 147}}},
            ], 'parsedData': {
                'characters': [{'id': 'char_001', 'character_db_id': 20, 'name': '角色A'}],
                'props': [
                    {'id': 'prop_001', 'props_db_id': 30, 'name': '惊堂木'},
                    {'id': 'prop_002', 'props_db_id': None, 'name': '临时木匣'},
                ],
            }}),
        }],
        'storyboard': [{
            'id': 9, 'world_id': 2, 'user_id': 1, 'workflow_id': 8,
            'script_id': None, 'episode_number': 1, 'title': '第1集',
        }],
        'storyboard_scene': [{
            'id': 147, 'storyboard_id': 9, 'title': '分镜1', 'sort_order': 1,
            'selected_first_frame_id': 500, 'selected_last_frame_id': None,
            'selected_video_id': None, 'script_split_task_id': 50,
            'last_modified_user_id': 1,
            'prompt_json': _json({
                'location': {'id': 6, 'name': '房间'},
                'characters': [{'id': 'char_001', 'character_db_id': 20, 'name': '角色A'}],
                'props': [
                    {'id': 'prop_001', 'db_id': 30, 'name': '惊堂木'},
                    {'id': 'prop_002', 'db_id': None, 'name': '临时木匣'},
                ],
                'source': {'location_id': 'loc_001', 'location_db_id': 6},
                'spatial_layout': {'containers': [{'slots': [
                    {'character_id': 'char_001', 'prop_id': 'prop_001'},
                    {'character_id': 'char_001', 'prop_id': 'prop_002'},
                ]}]},
                'three_scene_code': (
                    "startScene('房间');\n"
                    f"loadEnv('{glb_url}');\n"
                    "makeActor('角色A', 0, 0);\nsetCamera(0, 1.5, 2, 0, 1, 0, 45);"
                ),
            }),
        }],
        'storyboard_scene_asset': [{
            'id': 500, 'scene_id': 147, 'ai_tool_id': 700,
            'media_mapping_id': 800, 'asset_type': 'first_frame', 'result_url': frame_url,
        }],
        'storyboard_dialogue': [{
            'id': 200, 'scene_id': 147, 'character_id': 20,
            'selected_audio_id': 201, 'text': '你好', 'last_modified_user_id': 1,
        }],
        'storyboard_dialogue_audio': [{
            'id': 201, 'dialogue_id': 200, 'ai_audio_id': 300, 'audio_url': voice_url,
        }],
        'ai_audio': [{'id': 300, 'user_id': 1, 'result_url': voice_url, 'status': 2}],
        'ai_tools': [{
            'id': 700, 'user_id': 1, 'result_url': frame_url,
            'media_mapping_id': 800, 'status': 2,
            'extra_config': _json({'compose_job_id': 400}),
        }],
        'compose_jobs': [{
            'id': 400, 'user_id': 1, 'status': 2,
            'segment_ai_tool_ids': _json([700]), 'media_mapping_id': 801,
            'result_url': video_url,
        }],
        'media_file_mapping': [
            {
                'id': 800, 'user_id': 1, 'entity_type': 6, 'source_id': 500,
                'local_path': 'upload/storyboard/first_frame/frame.png',
                'cloud_path': 'source-cdn/frame.png',
            },
            {
                'id': 801, 'user_id': 1, 'entity_type': 8, 'source_id': 400,
                'local_path': 'upload/workflow/video/final.mp4',
            },
        ],
        'storyboard_image_batch_job': [{
            'id': 1000, 'storyboard_id': 9, 'user_id': 1,
            'auth_token': 'secret', 'status': 1,
        }],
        'storyboard_image_batch_item': [{
            'id': 1001, 'job_id': 1000, 'storyboard_id': 9, 'scene_id': 147,
            'asset_id': 500, 'ai_tool_id': 700, 'dependency_item_id': None,
            'reference_item_id': None, 'status': 2,
        }],
        'script_split_task': [{
            'id': 50, 'source_type': 'storyboard', 'source_id': 9, 'user_id': 1,
            'status': 'running', 'auth_token': 'secret', 'active_key': 'source-active',
            'worker_id': 'source-worker', 'request_config': _json({'world_id': 2, 'user_id': 1}),
        }],
        'script_split_segment': [{
            'id': 60, 'task_id': 50, 'segment_index': 0, 'segment_id': 'seg_0001',
        }],
        'spatial_3d_task': [{
            'id': 70, 'storyboard_id': 9, 'script_split_task_id': 50, 'user_id': 1,
            'status': 'running', 'auth_token': 'secret', 'active_key': '9',
        }],
        'grid_image_tasks': [{
            'id': 80, 'task_key': 'old-grid', 'world_id': 2, 'user_id': 1,
            'item_type': 4, 'target_entity_ids_json': _json([20]), 'status': 1,
            'auth_token': 'secret',
        }],
        'location_multi_angle_tasks': [{
            'id': 90, 'task_key': 'old-angle', 'world_id': 2, 'user_id': 1,
            'location_name': '房间', 'ai_tool_task_id': 700, 'status': 2,
        }],
        'chat_sessions': [{
            'id': 1, 'session_id': 'old-session', 'world_id': 2, 'user_id': 1,
            'auth_token': 'secret', 'conversation_history': _json([]),
        }],
        'agent_tasks': [{
            'id': 2, 'task_id': 'old-task', 'session_id': 'old-session',
            'world_id': 2, 'user_id': 1, 'status': 'running', 'auth_token': 'secret',
        }],
        'agent_task_messages': [{
            'id': 3, 'task_id': 'old-task', 'message_type': 'message',
            'content': _json({'text': '完成'}),
        }],
        'agent_verifications': [{
            'id': 4, 'verification_id': 'old-verification', 'task_id': 'old-task',
            'status': 'approved',
        }],
        'chat_messages': [{
            'id': 5, 'message_id': 'old-message', 'session_id': 'old-session',
            'task_id': 'old-task', 'verification_id': 'old-verification',
            'content': _json({'text': '你好'}),
        }],
        'chat_history_summaries': [{
            'id': 6, 'summary_id': 'old-summary', 'session_id': 'old-session',
            'summary_message_id': 5, 'from_message_id': 5, 'to_message_id': 5,
            'parent_summary_ids': _json([]), 'summary_text': '摘要',
        }],
        'user_preferences': [{
            'id': 90, 'user_id': '1', 'world_id': '2',
            'pref_type': 'default_llm_model', 'config_value': _json({'model_id': 11}),
        }],
    }


def _walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def test_full_world_roundtrip_restores_3d_assets_and_all_relations(tmp_path):
    source_dir = tmp_path / 'source'
    target_dir = tmp_path / 'target'
    files = {
        'scene/glb/room.glb': b'GLB-ROOM',
        'storyboard/first_frame/frame.png': b'FRAME',
        'character/voice/voice.wav': b'VOICE',
        'workflow/video/final.mp4': b'VIDEO',
        'character/pic/character.png': b'CHARACTER',
    }
    for relative, content in files.items():
        path = source_dir / 'upload' / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    host = 'http://localhost:13018/upload'
    source = FakeStore(_source_tables(
        f'{host}/scene/glb/room.glb',
        f'{host}/storyboard/first_frame/frame.png',
        f'{host}/character/voice/voice.wav',
        f'{host}/workflow/video/final.mp4',
        f'{host}/character/pic/character.png',
    ))
    snapshot = FullWorldSnapshotBuilder(store=source).build('1', '2', source_dir)
    collector = snapshot.pop('_collector')

    raw_snapshot = dumps(snapshot)
    assert 'secret' not in raw_snapshot
    assert 'source-active' not in raw_snapshot
    assert str(source_dir) not in raw_snapshot
    for key, value in _walk(snapshot):
        if str(key).replace('_', '').lower() in {
            'userid', 'worldid', 'defaultworldid', 'lastmodifieduserid'
        }:
            assert value in {'target://user', 'target://world'}

    package = tmp_path / 'world.zip'
    with zipfile.ZipFile(package, 'w') as zipf:
        zipf.writestr(WORLD_FULL_SNAPSHOT_FILENAME, raw_snapshot)
        collector.write_assets(zipf)

    staging = target_dir / 'files' / 'script_writer' / '99' / '3'
    staging.mkdir(parents=True)
    with zipfile.ZipFile(package) as zipf:
        assert stage_full_world(zipf, staging) == len(files)

    target = FakeStore({'world': [{'id': 3, 'user_id': 99, 'name': '空白世界'}]})
    result = restore_full_world(target_dir, '99', '3', store=target)
    assert result['assets'] == len(files)
    assert target.fetch_one('world', 'id', 3)['name'] == '源世界'

    location = target.tables['location'][0]
    scene = target.tables['storyboard_scene'][0]
    workflow = target.tables['video_workflow'][0]
    storyboard = target.tables['storyboard'][0]
    asset = target.tables['storyboard_scene_asset'][0]
    ai_tool = target.tables['ai_tools'][0]
    media = target.fetch_one('media_file_mapping', 'id', 800)
    assert media is None

    assert location['world_id'] == '3'
    assert location['user_id'] == '99'
    assert location['glb_url'].startswith('/upload/scene/glb/')
    assert location['glb_url'] != f'{host}/scene/glb/room.glb'
    glb_path = target_dir / location['glb_url'].lstrip('/')
    assert glb_path.read_bytes() == b'GLB-ROOM'

    prompt = json.loads(scene['prompt_json'])
    assert prompt['location']['id'] == location['id']
    assert prompt['source']['location_id'] == location['id']
    assert prompt['source']['location_db_id'] == location['id']
    assert prompt['characters'][0]['id'] == target.tables['character'][0]['id']
    assert prompt['characters'][0]['character_db_id'] == target.tables['character'][0]['id']
    assert prompt['props'][0]['id'] == target.tables['props'][0]['id']
    assert prompt['props'][0]['db_id'] == target.tables['props'][0]['id']
    assert prompt['props'][1]['id'] == 'prop_002'
    assert prompt['spatial_layout']['containers'][0]['slots'][0] == {
        'character_id': target.tables['character'][0]['id'],
        'prop_id': target.tables['props'][0]['id'],
    }
    assert prompt['spatial_layout']['containers'][0]['slots'][1]['prop_id'] == 'prop_002'
    assert prompt['three_scene_code'].count(location['glb_url']) == 1
    assert 'makeActor' in prompt['three_scene_code']
    assert scene['storyboard_id'] == storyboard['id']
    assert scene['selected_first_frame_id'] == asset['id']
    assert storyboard['workflow_id'] == workflow['id']
    assert workflow['default_world_id'] == '3'
    workflow_data = json.loads(workflow['workflow_data'])
    assert workflow_data['defaultWorldId'] == 3
    assert workflow_data['nodes'][0]['data']['shotJson']['sb_scene_id'] == scene['id']
    assert ai_tool['media_mapping_id'] == target.tables['media_file_mapping'][0]['id']
    asset_media = next(
        row for row in target.tables['media_file_mapping'] if row['entity_type'] == 6
    )
    assert asset_media['source_id'] == asset['id']
    assert asset_media['user_id'] == '99'
    assert asset_media['local_path'].startswith('upload/storyboard/first_frame/')
    assert not asset_media['local_path'].startswith('/')
    assert asset_media['local_path_hash'] == hashlib.sha256(
        asset_media['local_path'].encode('utf-8'),
    ).hexdigest()
    assert asset_media['cloud_path'] is None
    compose = target.tables['compose_jobs'][0]
    assert json.loads(compose['segment_ai_tool_ids']) == [ai_tool['id']]

    session = target.tables['chat_sessions'][0]
    agent_task = target.tables['agent_tasks'][0]
    verification = target.tables['agent_verifications'][0]
    message = target.tables['chat_messages'][0]
    summary = target.tables['chat_history_summaries'][0]
    assert session['session_id'] != 'old-session'
    assert agent_task['task_id'] != 'old-task'
    assert agent_task['session_id'] == session['session_id']
    assert agent_task['status'] == 'cancelled'
    assert 'auth_token' not in agent_task
    assert message['session_id'] == session['session_id']
    assert message['task_id'] == agent_task['task_id']
    assert message['verification_id'] == verification['verification_id']
    assert summary['summary_message_id'] == message['id']

    split_task = target.tables['script_split_task'][0]
    assert split_task['status'] == 'cancelled'
    assert split_task['source_type'] == 'storyboard'
    assert split_task['source_id'] == storyboard['id']
    assert 'auth_token' not in split_task
    assert 'active_key' not in split_task
    assert json.loads(split_task['request_config']) == {'world_id': 3, 'user_id': '99'}
    assert 'name_key' not in target.tables['character'][0]
    # 宫格生图任务只是过程记录，不属于世界内容：源世界有记录也不进包
    assert 'grid_image_tasks' not in snapshot['tables']
    assert 'grid_image_tasks' not in target.tables
    assert len(target.update_calls) - 1 < result['total']
    assert not (staging / WORLD_FULL_SNAPSHOT_FILENAME).exists()


def test_full_world_restore_rejects_non_blank_target(tmp_path):
    snapshot = {
        'format': 'world-full-export',
        'version': 2,
        'tables': {'world': [{'ref': 'world', 'name': '源世界'}]},
        'assets': [],
    }
    staging = tmp_path / 'files' / 'script_writer' / '99' / '3'
    staging.mkdir(parents=True)
    (staging / WORLD_FULL_SNAPSHOT_FILENAME).write_text(dumps(snapshot), encoding='utf-8')
    target = FakeStore({
        'world': [{'id': 3, 'user_id': 99, 'name': '目标世界'}],
        'character': [{'id': 1, 'world_id': 3, 'user_id': 99, 'name': '已有角色'}],
    })
    with pytest.raises(ValueError, match='空白世界'):
        restore_full_world(tmp_path, '99', '3', store=target)


def test_export_full_world_sanitizes_legacy_metadata_and_world_filename(tmp_path):
    source_dir = tmp_path / 'source'
    source_dir.mkdir()
    store = FakeStore({'world': [{'id': 2, 'user_id': 1, 'name': '源世界'}]})
    manager = SimpleNamespace(base_dir=source_dir)

    def legacy_export(user_id, world_id):
        path = tmp_path / 'full.zip'
        with zipfile.ZipFile(path, 'w') as zipf:
            zipf.writestr('worlds/world_2.json', _json({
                'name': '源世界', 'user_id': 1, 'world_id': 2,
            }))
            zipf.writestr('metadata.json', _json({
                'export_version': '1.0', 'user_id': '1', 'world_id': '2',
            }))
        return str(path)

    output = export_full_world(manager, '1', '2', legacy_export, store=store)
    with zipfile.ZipFile(output) as zipf:
        assert 'worlds/world.json' in zipf.namelist()
        assert 'worlds/world_2.json' not in zipf.namelist()
        metadata = json.loads(zipf.read('metadata.json'))
        assert 'user_id' not in metadata
        assert 'world_id' not in metadata
        assert metadata['full_export_version'] == 2
        world = json.loads(zipf.read('worlds/world.json'))
        assert 'user_id' not in world
        assert 'world_id' not in world
        assert 'world_full.json' in zipf.namelist()


def test_stage_full_world_removes_invalid_asset_and_stale_snapshot(tmp_path):
    staging = tmp_path / 'staging'
    staging.mkdir()
    (staging / WORLD_FULL_SNAPSHOT_FILENAME).write_text('{"stale": true}', encoding='utf-8')
    snapshot = {
        'format': 'world-full-export',
        'version': 2,
        'tables': {'world': [{'ref': 'world', 'name': '源世界'}]},
        'assets': [{
            'asset_id': 'asset_1', 'entry': 'full_assets/asset_1.glb',
            'upload_dir': 'scene/glb', 'file_name': 'room.glb',
            'sha256': 'wrong', 'size': 3,
        }],
    }
    package = tmp_path / 'bad.zip'
    with zipfile.ZipFile(package, 'w') as zipf:
        zipf.writestr(WORLD_FULL_SNAPSHOT_FILENAME, dumps(snapshot))
        zipf.writestr('full_assets/asset_1.glb', b'bad')
    with zipfile.ZipFile(package) as zipf, pytest.raises(ValueError, match='哈希'):
        stage_full_world(zipf, staging)
    assert not (staging / WORLD_FULL_SNAPSHOT_FILENAME).exists()
    assert not (staging / 'full_assets').exists()


def test_restore_failure_cleans_assets_copied_before_database_error(tmp_path):
    snapshot = {
        'format': 'world-full-export',
        'version': 2,
        'tables': {
            'world': [{'ref': 'world', 'name': '源世界'}],
            'location': [{'ref': 'location:6', 'name': '房间', 'glb_url': 'asset://asset_1'}],
        },
        'assets': [{
            'asset_id': 'asset_1', 'entry': 'full_assets/asset_1.glb',
            'upload_dir': 'scene/glb', 'file_name': 'room.glb',
            'sha256': hashlib.sha256(b'GLB').hexdigest(), 'size': 3,
        }],
    }
    staging = tmp_path / 'files' / 'script_writer' / '99' / '3'
    (staging / 'full_assets').mkdir(parents=True)
    (staging / WORLD_FULL_SNAPSHOT_FILENAME).write_text(dumps(snapshot), encoding='utf-8')
    (staging / 'full_assets' / 'asset_1.glb').write_bytes(b'GLB')

    class FailingStore(FakeStore):
        def insert(self, table, data):
            raise RuntimeError('database failed')

    target = FailingStore({'world': [{'id': 3, 'user_id': 99, 'name': '空白世界'}]})
    with pytest.raises(RuntimeError, match='database failed'):
        restore_full_world(tmp_path, '99', '3', store=target)
    assert not list((tmp_path / 'upload').rglob('*.glb'))


def test_restore_replaces_placeholder_agent_history(tmp_path):
    snapshot = {
        'format': 'world-full-export',
        'version': 2,
        'tables': {
            'world': [{'ref': 'world', 'name': '源世界'}],
            'chat_sessions': [{
                'ref': 'chat_sessions:1', 'session_id': 'source-session',
                'conversation_history': '[]',
            }],
        },
        'assets': [],
    }
    staging = tmp_path / 'files' / 'script_writer' / '99' / '3'
    staging.mkdir(parents=True)
    (staging / WORLD_FULL_SNAPSHOT_FILENAME).write_text(dumps(snapshot), encoding='utf-8')
    target = FakeStore({
        'world': [{'id': 3, 'user_id': 99, 'name': '空白世界'}],
        'chat_sessions': [{
            'id': 900, 'session_id': 'placeholder-session', 'world_id': '3', 'user_id': '99',
        }],
        'agent_tasks': [{
            'id': 901, 'task_id': 'placeholder-task', 'session_id': 'placeholder-session',
            'world_id': '3', 'user_id': '99',
        }],
        'agent_task_messages': [{'id': 902, 'task_id': 'placeholder-task'}],
        'chat_messages': [{'id': 903, 'session_id': 'placeholder-session'}],
    })
    restore_full_world(tmp_path, '99', '3', store=target)
    assert len(target.tables['chat_sessions']) == 1
    assert target.tables['chat_sessions'][0]['session_id'] != 'placeholder-session'
    assert target.tables['chat_sessions'][0]['world_id'] == '3'
    assert target.tables['chat_sessions'][0]['user_id'] == '99'
    assert target.tables['agent_tasks'] == []
    assert target.tables['agent_task_messages'] == []
    assert target.tables['chat_messages'] == []


def test_v2_media_is_packed_once_and_legacy_import_still_restores_it(tmp_path):
    source_dir = tmp_path / 'source'
    target_dir = tmp_path / 'target'
    image = source_dir / 'upload' / 'character' / 'pic' / '角色.png'
    image.parent.mkdir(parents=True)
    image.write_bytes(b'CHARACTER-IMAGE')
    store = FakeStore({'world': [{'id': 2, 'user_id': 1, 'name': '源世界'}]})
    manager = SimpleNamespace(base_dir=source_dir)

    def legacy_export(user_id, world_id):
        path = tmp_path / 'dedup.zip'
        with zipfile.ZipFile(path, 'w') as zipf:
            zipf.writestr('characters/character_角色.json', _json({
                'name': '角色',
                'reference_image': 'http://localhost:13018/upload/character/pic/角色.png',
            }))
            zipf.writestr('images/角色.png', b'DUPLICATE-LEGACY-COPY')
            zipf.writestr('image_mapping.json', _json({
                '角色.png': '/upload/character/pic/角色.png',
            }))
            zipf.writestr('metadata.json', _json({'export_version': '1.0'}))
        return str(path)

    output = export_full_world(manager, '1', '2', legacy_export, store=store)
    with zipfile.ZipFile(output) as zipf:
        names = zipf.namelist()
        assert not any(name.startswith('images/') for name in names)
        assert 'full_assets/asset_1.png' in names
        assert zipf.read('full_assets/asset_1.png') == b'CHARACTER-IMAGE'

    result = FileManager(base_dir=target_dir).import_world('99', '3', output)
    assert result['full_world'] is True
    assert result['images'] == 1
    restored = target_dir / 'upload' / 'character' / 'pic' / '角色.png'
    assert restored.read_bytes() == b'CHARACTER-IMAGE'


def test_v3_streaming_export_paginates_and_supports_history_profiles(tmp_path, monkeypatch):
    monkeypatch.setattr('script_writer_core.world_package.streaming.WORLD_FULL_DB_BATCH_SIZE', 2)
    source_dir = tmp_path / 'source'
    files = {
        'scene/glb/room.glb': b'GLB-ROOM',
        'storyboard/first_frame/frame.png': b'FRAME',
        'character/voice/voice.wav': b'VOICE',
        'workflow/video/final.mp4': b'VIDEO',
        'character/pic/character.png': b'CHARACTER',
    }
    for relative, content in files.items():
        path = source_dir / 'upload' / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    host = 'http://localhost:13018/upload'
    source = FakeStore(_source_tables(
        f'{host}/scene/glb/room.glb',
        f'{host}/storyboard/first_frame/frame.png',
        f'{host}/character/voice/voice.wav',
        f'{host}/workflow/video/final.mp4',
        f'{host}/character/pic/character.png',
    ))
    manager = SimpleNamespace(base_dir=source_dir)

    def legacy_export(user_id, world_id):
        path = tmp_path / f'{world_id}-{len(list(tmp_path.glob("*.zip")))}.zip'
        with zipfile.ZipFile(path, 'w') as zipf:
            zipf.writestr('worlds/world_2.json', _json({'name': '源世界'}))
            zipf.writestr('metadata.json', _json({'export_version': '1.0'}))
        return str(path)

    full_path = export_full_world_streaming(
        manager, '1', '2', legacy_export, store=source, include_history=True,
    )
    with zipfile.ZipFile(full_path) as zipf:
        names = zipf.namelist()
        assert 'world_full.json' not in names
        assert 'snapshot/storyboard_scene.ndjson' in names
        assert 'snapshot/chat_sessions.ndjson' in names
        manifest = json.loads(zipf.read('manifest.json'))
        assert manifest['version'] == 3
        assert manifest['include_history'] is True
        assert manifest['counts']['storyboard_scene'] == 1
        # 源世界有宫格任务记录，带 history 导出也不带这张表
        assert 'snapshot/grid_image_tasks.ndjson' not in names
        assert 'grid_image_tasks' not in manifest['counts']
        scene = json.loads(zipf.read('snapshot/storyboard_scene.ndjson').strip())
        assert scene['script_split_task_id'] == 'ref://script_split_task/50'
        assert len(json.loads(zipf.read('assets.json'))) == len(files)

    current_path = export_full_world_streaming(
        manager, '1', '2', legacy_export, store=source, include_history=False,
    )
    with zipfile.ZipFile(current_path) as zipf:
        names = zipf.namelist()
        assert 'snapshot/chat_sessions.ndjson' not in names
        assert 'snapshot/script_split_task.ndjson' not in names
        scene = json.loads(zipf.read('snapshot/storyboard_scene.ndjson').strip())
        assert scene['script_split_task_id'] is None
        manifest = json.loads(zipf.read('manifest.json'))
        assert manifest['include_history'] is False
    assert source.batch_sizes
    assert max(source.batch_sizes) <= 2

    target_dir = tmp_path / 'target-v3'
    imported = FileManager(base_dir=target_dir).import_world('99', '3', full_path)
    assert imported['full_world'] is True
    assert imported['full_world_version'] == 3
    target = FakeStore({'world': [{'id': 3, 'user_id': 99, 'name': '空白世界'}]})
    result = restore_full_world_v3(target_dir, '99', '3', store=target)
    location = target.tables['location'][0]
    scene = target.tables['storyboard_scene'][0]
    storyboard = target.tables['storyboard'][0]
    prompt = json.loads(scene['prompt_json'])
    assert prompt['location']['id'] == location['id']
    assert prompt['source']['location_id'] == location['id']
    assert prompt['props'][0]['id'] == target.tables['props'][0]['id']
    assert prompt['props'][1]['id'] == 'prop_002'
    assert prompt['spatial_layout']['containers'][0]['slots'][0] == {
        'character_id': target.tables['character'][0]['id'],
        'prop_id': target.tables['props'][0]['id'],
    }
    assert location['glb_url'] in prompt['three_scene_code']
    assert scene['storyboard_id'] == storyboard['id']
    assert scene['selected_first_frame_id'] == target.tables['storyboard_scene_asset'][0]['id']
    assert target.tables['agent_tasks'][0]['session_id'] == target.tables['chat_sessions'][0]['session_id']
    assert target.tables['script_split_task'][0]['source_id'] == storyboard['id']
    assert 'grid_image_tasks' not in target.tables
    assert len(target.update_calls) - 1 < result['total']
    assert not (target_dir / 'files' / 'script_writer' / '99' / '3' / 'world_full_v3.json').exists()


def test_asset_replacement_does_not_confuse_prefix_ids():
    mapping = {
        'asset_1': '/upload/character/pic/one.png',
        'asset_2': '/upload/character/voice/two.mp3',
        'asset_20': '/upload/scene/glb/twenty.glb',
        'asset_21': '/upload/scene/glb/twenty-one.glb',
    }
    value = {
        'code': "loadEnv('asset://asset_20');loadEnv('asset://asset_2');",
        'path': 'asset-path://asset_21',
        'voice': 'asset://asset_1',
    }
    assert _replace_assets(value, mapping) == {
        'code': "loadEnv('/upload/scene/glb/twenty.glb');loadEnv('/upload/character/voice/two.mp3');",
        'path': 'upload/scene/glb/twenty-one.glb',
        'voice': '/upload/character/pic/one.png',
    }


class _FakeStreamResponse:
    def __init__(self, status_code=200, content=b'', headers=None):
        self.status_code = status_code
        self._content = content
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')

    def iter_bytes(self, chunk_size):
        for offset in range(0, len(self._content), chunk_size):
            yield self._content[offset:offset + chunk_size]


class _FakeHttpClient:
    routes = {}
    requested = []

    def __init__(self, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def stream(self, method, url):
        self.requested.append(url)
        route = self.routes.get(url)
        if isinstance(route, Exception):
            raise route
        if isinstance(route, dict):
            return _FakeStreamResponse(**route)
        return _FakeStreamResponse(404, b'')


def _fake_storage_factory(section='qiniu'):
    return SimpleNamespace(
        get_download_url=lambda key, expires: f'https://cdn.example.com/{section}/{key}?e=1',
    )


def test_asset_collector_missing_local_uses_cloud_mapping_download(tmp_path, monkeypatch):
    _FakeHttpClient.routes = {
        'https://cdn.example.com/qiniu_long_term/tts/a.wav?e=1': {'content': b'CLOUD-WAV'},
    }
    _FakeHttpClient.requested = []
    monkeypatch.setattr(world_common.httpx, 'Client', _FakeHttpClient)
    store = FakeStore({'media_file_mapping': [{
        'id': 1, 'local_path': 'upload/tts/result_audio/a.wav',
        'cloud_path': 'tts/a.wav', 'status': 'active',
    }]})
    collector = AssetCollector(tmp_path, store=store, storage_factory=_fake_storage_factory)
    try:
        source_url = 'https://remote.example.com/upload/tts/result_audio/a.wav'
        assert collector.sanitize({'voice': source_url}) == {'voice': 'asset://asset_1'}
        assert collector.sanitize({'voice_again': source_url}) == {'voice_again': 'asset://asset_1'}
        assert _FakeHttpClient.requested == [
            'https://cdn.example.com/qiniu_long_term/tts/a.wav?e=1',
        ]
        assert collector.assets[0]['upload_dir'] == 'tts/result_audio'
        assert collector.assets[0]['file_name'] == 'a.wav'
        assert collector.assets[0]['sha256'] == hashlib.sha256(b'CLOUD-WAV').hexdigest()
        zip_path = tmp_path / 'out.zip'
        with zipfile.ZipFile(zip_path, 'w') as zipf:
            collector.write_assets(zipf)
        with zipfile.ZipFile(zip_path) as zipf:
            assert zipf.read('full_assets/asset_1.wav') == b'CLOUD-WAV'
        temp_dir = collector._temp_dir
        assert temp_dir is not None and temp_dir.exists()
    finally:
        collector.close()
    assert not temp_dir.exists()


def test_asset_collector_falls_back_to_source_url_then_keeps_missing_url(tmp_path, monkeypatch, caplog):
    _FakeHttpClient.routes = {
        'https://cdn.example.com/qiniu_long_term/cloud/b.wav?e=1': {'status_code': 404},
        'https://cdn.example.com/qiniu/cloud/b.wav?e=1': {'status_code': 404},
        'https://remote.example.com/upload/tts/result_audio/b.wav': {'content': b'SOURCE-WAV'},
        'https://remote.example.com/upload/tts/result_audio/gone.wav': {'status_code': 404},
    }
    _FakeHttpClient.requested = []
    monkeypatch.setattr(world_common.httpx, 'Client', _FakeHttpClient)
    store = FakeStore({'media_file_mapping': [{
        'id': 2, 'local_path': 'upload/tts/result_audio/b.wav',
        'cloud_path': 'cloud/b.wav', 'status': 'active',
    }]})
    collector = AssetCollector(tmp_path, store=store, storage_factory=_fake_storage_factory)
    try:
        b_url = 'https://remote.example.com/upload/tts/result_audio/b.wav'
        gone_url = 'https://remote.example.com/upload/tts/result_audio/gone.wav'
        with caplog.at_level('WARNING', logger='script_writer_core.world_package.common'):
            sanitized = collector.sanitize({'b': b_url, 'gone': gone_url, 'rel': 'upload/props/none.png'})
        assert sanitized == {'b': 'asset://asset_1', 'gone': gone_url, 'rel': 'upload/props/none.png'}
        assert len(collector.assets) == 1
        assert collector.assets[0]['file_name'] == 'b.wav'
        # 同一缺失资产重复引用只尝试一次下载
        collector.sanitize(gone_url)
        assert _FakeHttpClient.requested.count(gone_url) == 1
        assert '世界资产本地缺失且云端/源URL兜底均不可用' in caplog.text
    finally:
        collector.close()


def test_streaming_export_keeps_unavailable_asset_urls(tmp_path, monkeypatch):
    _FakeHttpClient.routes = {}
    _FakeHttpClient.requested = []
    monkeypatch.setattr(world_common.httpx, 'Client', _FakeHttpClient)
    source_dir = tmp_path / 'source'
    source_dir.mkdir()
    missing_url = 'https://remote.example.com/upload/character/voice/gone.wav'
    source = FakeStore({
        'world': [{'id': 2, 'user_id': 1, 'name': 'W'}],
        'character': [{'id': 11, 'world_id': 2, 'name': 'c', 'voice_desc': missing_url}],
    })
    manager = SimpleNamespace(base_dir=source_dir)

    def legacy_export(user_id, world_id):
        path = tmp_path / 'legacy.zip'
        with zipfile.ZipFile(path, 'w') as zipf:
            zipf.writestr('worlds/world_2.json', _json({'name': 'W'}))
            zipf.writestr('metadata.json', _json({'export_version': '1.0'}))
        return str(path)

    full_path = export_full_world_streaming(
        manager, '1', '2', legacy_export, store=source, include_history=False,
    )
    with zipfile.ZipFile(full_path) as zipf:
        manifest = json.loads(zipf.read('manifest.json'))
        assert manifest['asset_count'] == 0
        assert json.loads(zipf.read('assets.json')) == []
        character = json.loads(zipf.read('snapshot/character.ndjson').strip())
        assert character['voice_desc'] == missing_url
