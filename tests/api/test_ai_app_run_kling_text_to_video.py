import json

from fastapi.testclient import TestClient

from config.unified_config import DriverImplementation, TaskTypeId


def test_kling_text_to_video_creates_task_with_official_parameters(monkeypatch):
    import server
    from model.ai_tools import AIToolsModel
    from model.tasks import TasksModel
    from task.pipeline_processor import PipelineProcessor
    from task.visual_drivers.driver_factory import VideoDriverFactory

    monkeypatch.setattr(
        'model.user_tokens.UserTokensModel.get_user_id_by_token',
        staticmethod(lambda token: 1 if token == 'valid-token' else None),
    )
    monkeypatch.setattr(server, 'CHECK_AUTH_TOKEN', False)
    monkeypatch.setattr(
        VideoDriverFactory,
        'get_implementation_for_user',
        staticmethod(lambda task_id, user_id: DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1),
    )

    task_config = server.UnifiedConfigRegistry.get_by_id(TaskTypeId.KLING_4_5_PREVIEW)
    monkeypatch.setattr(task_config, 'get_computing_power', lambda **kwargs: 63)

    created_tool = {}
    created_queue_task = {}

    def create_ai_tool(**kwargs):
        created_tool.update(kwargs)
        return 301

    def create_queue_task(**kwargs):
        created_queue_task.update(kwargs)
        return 302

    monkeypatch.setattr(AIToolsModel, 'create', staticmethod(create_ai_tool))
    monkeypatch.setattr(TasksModel, 'create', staticmethod(create_queue_task))
    monkeypatch.setattr(
        PipelineProcessor,
        'attach_param_prepare_if_needed',
        staticmethod(lambda ai_tool_id, task_type: []),
    )

    response = TestClient(server.app).post(
        '/api/ai-app-run',
        data={
            'prompt': '特写：一滴水从叶尖落下，砸进浅盘，窗边暖光把水纹照成金色。微距，写实。',
            'task_id': str(TaskTypeId.KLING_4_5_PREVIEW),
            'ratio': '16:9',
            'duration_seconds': '5',
            'resolution': '480P',
            'count': '1',
            'user_id': '1',
        },
        headers={'Authorization': 'Bearer valid-token', 'X-User-Id': '1'},
    )

    assert response.status_code == 200
    assert response.json()['project_ids'] == [301]
    assert created_tool['type'] == TaskTypeId.KLING_4_5_PREVIEW
    assert created_tool['ratio'] == '16:9'
    assert created_tool['duration'] == 5
    assert created_tool['implementation'] == 159
    assert json.loads(created_tool['extra_config'])['video_resolution'] == '480P'
    assert created_queue_task['task_id'] == 301
