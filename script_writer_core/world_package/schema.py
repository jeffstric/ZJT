from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class TableSpec:
    relations: Dict[str, str] = field(default_factory=dict)
    key_relations: Dict[str, Tuple[str, str]] = field(default_factory=dict)
    uuid_fields: Tuple[str, ...] = ()
    user_field: Optional[str] = 'user_id'
    world_field: Optional[str] = 'world_id'


TABLE_SPECS = {
    'world': TableSpec(),
    'character': TableSpec(),
    'location': TableSpec(relations={'parent_id': 'location'}),
    'props': TableSpec(),
    'script': TableSpec(),
    'video_workflow': TableSpec(world_field='default_world_id'),
    'ai_tools': TableSpec(relations={'media_mapping_id': 'media_file_mapping'}),
    'ai_audio': TableSpec(),
    'compose_jobs': TableSpec(relations={'media_mapping_id': 'media_file_mapping'}),
    'storyboard': TableSpec(relations={
        'workflow_id': 'video_workflow',
        'script_id': 'script',
    }),
    'script_split_task': TableSpec(),
    'storyboard_scene': TableSpec(relations={
        'storyboard_id': 'storyboard',
        'script_split_task_id': 'script_split_task',
        'selected_first_frame_id': 'storyboard_scene_asset',
        'selected_last_frame_id': 'storyboard_scene_asset',
        'selected_video_id': 'storyboard_scene_asset',
    }),
    'storyboard_scene_asset': TableSpec(relations={
        'scene_id': 'storyboard_scene',
        'ai_tool_id': 'ai_tools',
        'media_mapping_id': 'media_file_mapping',
    }),
    'storyboard_dialogue': TableSpec(relations={
        'scene_id': 'storyboard_scene',
        'character_id': 'character',
        'selected_audio_id': 'storyboard_dialogue_audio',
    }, user_field='last_modified_user_id'),
    'storyboard_dialogue_audio': TableSpec(relations={
        'dialogue_id': 'storyboard_dialogue',
        'ai_audio_id': 'ai_audio',
    }),
    'media_file_mapping': TableSpec(),
    'storyboard_image_batch_job': TableSpec(relations={
        'storyboard_id': 'storyboard',
    }),
    'storyboard_image_batch_item': TableSpec(relations={
        'job_id': 'storyboard_image_batch_job',
        'storyboard_id': 'storyboard',
        'scene_id': 'storyboard_scene',
        'dependency_item_id': 'storyboard_image_batch_item',
        'reference_item_id': 'storyboard_image_batch_item',
        'ai_tool_id': 'ai_tools',
        'asset_id': 'storyboard_scene_asset',
    }),
    'script_split_segment': TableSpec(relations={
        'task_id': 'script_split_task',
    }),
    'spatial_3d_task': TableSpec(relations={
        'storyboard_id': 'storyboard',
        'script_split_task_id': 'script_split_task',
    }),
    'grid_image_tasks': TableSpec(uuid_fields=('task_key',)),
    'location_multi_angle_tasks': TableSpec(
        relations={'ai_tool_task_id': 'ai_tools'},
        uuid_fields=('task_key',),
    ),
    'chat_sessions': TableSpec(uuid_fields=('session_id',)),
    'agent_tasks': TableSpec(
        key_relations={'session_id': ('chat_sessions', 'session_id')},
        uuid_fields=('task_id',),
    ),
    'agent_task_messages': TableSpec(
        key_relations={'task_id': ('agent_tasks', 'task_id')},
    ),
    'agent_verifications': TableSpec(
        key_relations={'task_id': ('agent_tasks', 'task_id')},
        uuid_fields=('verification_id',),
    ),
    'chat_messages': TableSpec(
        key_relations={
            'session_id': ('chat_sessions', 'session_id'),
            'task_id': ('agent_tasks', 'task_id'),
            'verification_id': ('agent_verifications', 'verification_id'),
        },
        uuid_fields=('message_id', 'idempotency_key'),
        user_field=None,
        world_field=None,
    ),
    'chat_history_summaries': TableSpec(
        relations={
            'from_message_id': 'chat_messages',
            'to_message_id': 'chat_messages',
            'summary_message_id': 'chat_messages',
        },
        key_relations={'session_id': ('chat_sessions', 'session_id')},
        uuid_fields=('summary_id',),
        user_field=None,
        world_field=None,
    ),
    'user_preferences': TableSpec(),
}


EXPORT_ORDER = [
    'world',
    'character',
    'location',
    'props',
    'script',
    'video_workflow',
    'ai_tools',
    'ai_audio',
    'compose_jobs',
    'storyboard',
    'script_split_task',
    'storyboard_scene',
    'storyboard_scene_asset',
    'storyboard_dialogue',
    'storyboard_dialogue_audio',
    'media_file_mapping',
    'storyboard_image_batch_job',
    'storyboard_image_batch_item',
    'script_split_segment',
    'spatial_3d_task',
    'grid_image_tasks',
    'location_multi_angle_tasks',
    'chat_sessions',
    'agent_tasks',
    'agent_task_messages',
    'agent_verifications',
    'chat_messages',
    'chat_history_summaries',
    'user_preferences',
]


IMPORT_ORDER = [
    'character',
    'location',
    'props',
    'script',
    'video_workflow',
    'ai_tools',
    'ai_audio',
    'compose_jobs',
    'storyboard',
    'script_split_task',
    'storyboard_scene',
    'storyboard_scene_asset',
    'storyboard_dialogue',
    'storyboard_dialogue_audio',
    'media_file_mapping',
    'storyboard_image_batch_job',
    'storyboard_image_batch_item',
    'script_split_segment',
    'spatial_3d_task',
    'grid_image_tasks',
    'location_multi_angle_tasks',
    'chat_sessions',
    'agent_tasks',
    'agent_task_messages',
    'agent_verifications',
    'chat_messages',
    'chat_history_summaries',
    'user_preferences',
]


DIRECT_WORLD_TABLES = {
    'character': 'world_id',
    'location': 'world_id',
    'props': 'world_id',
    'script': 'world_id',
    'video_workflow': 'default_world_id',
    'storyboard': 'world_id',
    'grid_image_tasks': 'world_id',
    'location_multi_angle_tasks': 'world_id',
    'agent_tasks': 'world_id',
    'chat_sessions': 'world_id',
    'user_preferences': 'world_id',
}


IDENTITY_INJECTION = {
    'character': ('user_id', 'world_id'),
    'location': ('user_id', 'world_id'),
    'props': ('user_id', 'world_id'),
    'script': ('user_id', 'world_id'),
    'video_workflow': ('user_id', 'default_world_id'),
    'ai_tools': ('user_id', None),
    'ai_audio': ('user_id', None),
    'compose_jobs': ('user_id', None),
    'storyboard': ('user_id', 'world_id'),
    'storyboard_scene': ('last_modified_user_id', None),
    'storyboard_dialogue': ('last_modified_user_id', None),
    'media_file_mapping': ('user_id', None),
    'storyboard_image_batch_job': ('user_id', None),
    'script_split_task': ('user_id', None),
    'spatial_3d_task': ('user_id', None),
    'grid_image_tasks': ('user_id', 'world_id'),
    'location_multi_angle_tasks': ('user_id', 'world_id'),
    'agent_tasks': ('user_id', 'world_id'),
    'chat_sessions': ('user_id', 'world_id'),
    'user_preferences': ('user_id', 'world_id'),
}


NESTED_RELATIONS = {
    'location_id': 'location',
    'db_location_id': 'location',
    'character_id': 'character',
    'prop_id': 'props',
    'props_id': 'props',
    'script_id': 'script',
    'workflow_id': 'video_workflow',
    'storyboard_id': 'storyboard',
    'scene_id': 'storyboard_scene',
    'sb_scene_id': 'storyboard_scene',
    'asset_id': 'storyboard_scene_asset',
    'ai_tool_id': 'ai_tools',
    'ai_audio_id': 'ai_audio',
    'compose_job_id': 'compose_jobs',
    'media_mapping_id': 'media_file_mapping',
    'script_split_task_id': 'script_split_task',
    'job_id': 'storyboard_image_batch_job',
    'dependency_item_id': 'storyboard_image_batch_item',
    'reference_item_id': 'storyboard_image_batch_item',
    'from_message_id': 'chat_messages',
    'to_message_id': 'chat_messages',
    'summary_message_id': 'chat_messages',
}


PARENT_ID_RELATIONS = {
    'location': 'location',
    'character': 'character',
    'prop': 'props',
    'props': 'props',
    'script': 'script',
    'workflow': 'video_workflow',
    'video_workflow': 'video_workflow',
    'storyboard': 'storyboard',
    'scene': 'storyboard_scene',
    'storyboard_scene': 'storyboard_scene',
    'asset': 'storyboard_scene_asset',
    'storyboard_scene_asset': 'storyboard_scene_asset',
    'compose_job': 'compose_jobs',
}


IDENTITY_KEYS = {
    'user_id', 'world_id', 'default_world_id', 'last_modified_user_id',
    'created_by', 'updated_by', 'userid', 'worldid', 'defaultworldid',
}


SENSITIVE_KEYS = {
    'auth_token', 'authorization', 'api_key', 'apikey', 'access_token',
    'refresh_token', 'cookie', 'set_cookie', 'worker_id', 'lease_until',
    'active_key',
}


MEDIA_SOURCE_TABLES = {
    1: 'ai_tools',
    2: 'character',
    3: 'location',
    4: 'props',
    5: 'video_workflow',
    6: 'storyboard_scene_asset',
    7: 'ai_audio',
    8: 'compose_jobs',
}


SCRIPT_SOURCE_TABLES = {
    'storyboard': 'storyboard',
    'workflow': 'video_workflow',
    'canvas': 'video_workflow',
    'video_workflow': 'video_workflow',
    'script': 'script',
}


GRID_TARGET_TABLES = {
    4: 'character',
    5: 'location',
    6: 'props',
    8: 'storyboard_scene',
    9: 'storyboard_scene',
}


GENERATED_COLUMNS = {
    'character': {'name_key'},
}


ACTIVE_STATUS_VALUES = {
    'ai_tools': ({0, 1, 3, 4, 5, 6}, -2),
    'ai_audio': ({0, 1}, -1),
    'compose_jobs': ({0, 1}, -1),
    'script_split_task': ({'queued', 'planning', 'generating', 'running', 'merging', 'validating', 'publishing', 'paused', 'waiting_auth', 'cancelling'}, 'cancelled'),
    'spatial_3d_task': ({'queued', 'running'}, 'cancelled'),
    'grid_image_tasks': ({0, 1}, -3),
    'location_multi_angle_tasks': ({0, 1}, -1),
    'storyboard_image_batch_job': ({0, 1}, -1),
    'storyboard_image_batch_item': ({0, 1}, -1),
    'agent_tasks': ({'pending', 'running', 'waiting_human'}, 'cancelled'),
}
