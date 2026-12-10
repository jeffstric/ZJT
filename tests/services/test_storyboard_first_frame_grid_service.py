import json
import logging
from types import SimpleNamespace

import pytest

from config.constant import StoryboardAutoGenerateConstants
from script_writer_core.constant import ItemType
from services.storyboard_first_frame_grid_service import StoryboardFirstFrameGridService


def _patch_single_ready_scene(monkeypatch, submit_result=None, submissions=None):
    """最小可提交故事板：单场景 + location 参考图 + 单个 PENDING item。

    返回 (item, job_base)，job_base 不含 extra_json，由各用例自行补充以覆盖
    不同的模型锁定来源。
    """
    from services import storyboard_first_frame_grid_service as grid_service_module

    # 本地无商业许可证：quality 策略/提示词策略构造时的 license 校验打桩放行
    # （两者均为函数内延迟导入，patch runtime 模块属性即可生效）
    import enterprise.services.license.runtime as license_runtime_module
    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)

    scene = {
        "id": 301,
        "storyboard_id": 30,
        "sort_order": 1,
        "title": "分镜1",
        "act_name": "第一幕",
        "prompt_json": {
            "scene_desc": "糖浆陷阱区域的首帧。",
            "location": {"id": 44, "name": "糖浆陷阱区域"},
            "source": {"group_id": "grp_001"},
        },
    }
    item = {
        "id": 41,
        "job_id": 96,
        "scene_id": 301,
        "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
        "order_index": 1,
        "extra_json": {},
    }

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=30, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return [scene]

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return [item]

        @staticmethod
        def update(record_id, **kwargs):
            item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=44,
                name="糖浆陷阱区域",
                reference_image="https://cdn.test/location.png",
                to_dict=lambda: {
                    "id": 44,
                    "name": "糖浆陷阱区域",
                    "reference_image": "https://cdn.test/location.png",
                },
            )

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)

    if submissions is not None:
        def fake_submit(**kwargs):
            submissions.append(kwargs)
            return dict(submit_result or {
                "success": True,
                "project_ids": ["pid-grid"],
                "task_key": "grid:test",
                "grid_task_id": 961,
                "model_task_id": kwargs.get("task_type"),
            })

        monkeypatch.setattr(grid_service_module, "submit_grid_image_task", fake_submit)

    return item


def test_submit_chunk_passes_locked_task_type_from_batch_snapshot(monkeypatch):
    """防回归（线上事故）：quality 宫格必须使用批任务创建时锁定的模型快照。

    用户在拆分界面选择 GPT Image 2（task_id=26）后，宫格提交不允许再回退到
    偏好/默认模型（nano-banana-Pro, task_id=7）。
    """
    submissions = []
    _patch_single_ready_scene(monkeypatch, submissions=submissions)

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job({
        "id": 96,
        "storyboard_id": 30,
        "user_id": 7,
        "auth_token": "token",
        "extra_json": {
            "task_type": 26,
            "generation_snapshots": {
                "image.image_edit": {"task_id": 26, "model_key": "gpt-image-2-edit"},
                "image.text_to_image": {"task_id": 26, "model_key": "gpt-image-2-edit"},
            },
        },
    })

    assert result["submitted_count"] == 1
    assert submissions[0]["task_type"] == 26


def test_submit_chunk_falls_back_to_job_task_type_without_snapshot(monkeypatch):
    """旧批任务无 generation_snapshots 时回退 extra_json.task_type，同样必须透传。"""
    submissions = []
    _patch_single_ready_scene(monkeypatch, submissions=submissions)

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job({
        "id": 96,
        "storyboard_id": 30,
        "user_id": 7,
        "auth_token": "token",
        "extra_json": {"task_type": 26},
    })

    assert result["submitted_count"] == 1
    assert submissions[0]["task_type"] == 26


def test_submit_chunk_without_locked_model_passes_none(monkeypatch):
    """无任何锁定信息（历史遗留数据）时透传 None，由底层走偏好/默认解析并打 warning。"""
    submissions = []
    _patch_single_ready_scene(monkeypatch, submissions=submissions)

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job({
        "id": 96,
        "storyboard_id": 30,
        "user_id": 7,
        "auth_token": "token",
    })

    assert result["submitted_count"] == 1
    assert submissions[0]["task_type"] is None


def test_submit_chunk_accepts_json_string_extra(monkeypatch):
    """extra_json 为 JSON 字符串（未 normalize 的 job dict）时也能解析锁定模型。"""
    submissions = []
    _patch_single_ready_scene(monkeypatch, submissions=submissions)

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job({
        "id": 96,
        "storyboard_id": 30,
        "user_id": 7,
        "auth_token": "token",
        "extra_json": json.dumps({
            "task_type": 26,
            "generation_snapshots": {
                "image.image_edit": {"task_id": 26, "model_key": "gpt-image-2-edit"},
            },
        }),
    })

    assert result["submitted_count"] == 1
    assert submissions[0]["task_type"] == 26


def test_submit_chunk_logs_error_on_model_mismatch(monkeypatch, caplog):
    """对账防线：实际提交模型与快照不一致时必须打 error 暴露，而非静默放过。"""
    submissions = []
    _patch_single_ready_scene(
        monkeypatch,
        submissions=submissions,
        submit_result={
            "success": True,
            "project_ids": ["pid-grid"],
            "task_key": "grid:test",
            "grid_task_id": 962,
            "model_task_id": 7,
        },
    )

    with caplog.at_level(logging.ERROR):
        result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job({
            "id": 96,
            "storyboard_id": 30,
            "user_id": 7,
            "auth_token": "token",
            "extra_json": {
                "task_type": 26,
                "generation_snapshots": {
                    "image.image_edit": {"task_id": 26, "model_key": "gpt-image-2-edit"},
                },
            },
        })

    assert result["submitted_count"] == 1
    mismatch_errors = [
        rec for rec in caplog.records
        if "宫格提交模型与批任务快照不一致" in rec.getMessage()
    ]
    assert mismatch_errors, "模型不一致必须打 error 日志"
    message = mismatch_errors[0].getMessage()
    assert "expected_task_id=26" in message
    assert "actual_task_id=7" in message


def test_submit_chunk_no_error_log_when_model_matches(monkeypatch, caplog):
    """模型一致时对账静默通过，不产生误报。"""
    submissions = []
    _patch_single_ready_scene(monkeypatch, submissions=submissions)

    with caplog.at_level(logging.ERROR):
        result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job({
            "id": 96,
            "storyboard_id": 30,
            "user_id": 7,
            "auth_token": "token",
            "extra_json": {
                "task_type": 26,
                "generation_snapshots": {
                    "image.image_edit": {"task_id": 26, "model_key": "gpt-image-2-edit"},
                },
            },
        })

    assert result["submitted_count"] == 1
    assert not [
        rec for rec in caplog.records
        if "宫格提交模型与批任务快照不一致" in rec.getMessage()
    ]


def test_process_job_submits_ready_scenes_as_first_frame_grid(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    storyboard = SimpleNamespace(
        id=22,
        world_id=99,
        workflow_ratio="9:16",
        style="电影写实",
    )
    scenes = [
        {
            "id": 101,
            "storyboard_id": 22,
            "sort_order": 1,
            "title": "分镜1",
            "act_name": "第一幕",
            "prompt_json": {
                "scene_desc": "【【奶酪_Cheese】】坐在驾驶室左侧。",
                "location": {"id": 33, "name": "糖浆陷阱区域"},
                "source": {"group_id": "grp_001", "shot_number": 1},
                "spatial_layout": {
                    "location_path": [{"name": "糖浆陷阱区域", "role": "current_scene"}],
                    "containers": [
                        {
                            "name": "泡泡蒸汽车",
                            "area": "驾驶室",
                            "slots": [
                                {
                                    "slot": "驾驶室左侧",
                                    "screen_position": "画面左侧",
                                    "character_db_id": 55,
                                    "name": "奶酪_Cheese",
                                }
                            ],
                        }
                    ],
                },
            },
        },
        {
            "id": 102,
            "storyboard_id": 22,
            "sort_order": 2,
            "title": "分镜2",
            "act_name": "第一幕",
            "prompt_json": {
                "scene_desc": "【【奶昔_Milkshake】】在驾驶室右侧握住方向盘。",
                "location": {"id": 33, "name": "糖浆陷阱区域"},
                "source": {"group_id": "grp_001", "shot_number": 2},
                "spatial_layout": {
                    "location_path": [{"name": "糖浆陷阱区域", "role": "current_scene"}],
                    "containers": [
                        {
                            "name": "泡泡蒸汽车",
                            "area": "驾驶室",
                            "slots": [
                                {
                                    "slot": "驾驶室右侧带方向盘位置",
                                    "screen_position": "画面右侧",
                                    "character_db_id": 56,
                                    "name": "奶昔_Milkshake",
                                }
                            ],
                        }
                    ],
                },
            },
        },
    ]
    items = [
        {
            "id": 1,
            "job_id": 88,
            "scene_id": 101,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            "order_index": 1,
            "extra_json": {"sort_order": 1},
        },
        {
            "id": 2,
            "job_id": 88,
            "scene_id": 102,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            "order_index": 2,
            "extra_json": {"sort_order": 2},
        },
    ]
    updates = {}
    submissions = []
    count_updates = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return storyboard if int(record_id) == 22 else None

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return scenes

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            updates[int(record_id)] = kwargs
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=33,
                name="糖浆陷阱区域",
                reference_image="https://cdn.test/location.png",
                to_dict=lambda: {
                    "id": 33,
                    "name": "糖浆陷阱区域",
                    "reference_image": "https://cdn.test/location.png",
                },
            )

    class FakeCharacterModel:
        @staticmethod
        def get_by_id(record_id):
            name = "奶酪_Cheese" if int(record_id) == 55 else "奶昔_Milkshake"
            return SimpleNamespace(
                id=record_id,
                name=name,
                reference_image=f"https://cdn.test/{record_id}.png",
                to_dict=lambda: {
                    "id": record_id,
                    "name": name,
                    "reference_image": f"https://cdn.test/{record_id}.png",
                },
            )

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)
    monkeypatch.setattr(grid_service_module, "CharacterModel", FakeCharacterModel)

    def fake_submit(**kwargs):
        submissions.append(kwargs)
        return {
            "success": True,
            "project_ids": ["pid-grid"],
            "task_key": "grid:u:w:pid-grid",
            "grid_task_id": 77,
        }

    monkeypatch.setattr(grid_service_module, "submit_grid_image_task", fake_submit)

    service = StoryboardFirstFrameGridService(
        counts_updater=lambda job_id: count_updates.append(job_id),
        enable_llm_refine=False,
    )
    result = service.process_job(
        {
            "id": 88,
            "storyboard_id": 22,
            "user_id": 7,
            "auth_token": "token",
            "ratio": None,
        }
    )

    assert result == {"submitted_count": 1, "updated_counts": True}
    assert count_updates == [88]
    assert len(submissions) == 1
    submission = submissions[0]
    assert submission["item_type"] == ItemType.STORYBOARD_FIRST_FRAME_GRID
    assert submission["grid_size"] == 4
    assert submission["aspect_ratio"] == "9:16"
    assert submission["item_names"] == ["分镜1", "分镜2", "placeholder", "placeholder"]
    assert submission["target_entity_ids"] == [101, 102, None, None]
    assert "图片风格：" not in submission["prompts"][0]
    assert "构图倾向：" not in submission["prompts"][0]
    # 构图倾向 2026-12-08 起下线：全局画风指引里不再有 composition_preference
    assert submission["global_visual_guidance"] == {
        "image_style": "电影写实",
        "application_rule": "适用于所有非空格；单格明确指定的机位、景别、主体位置与构图约束优先。",
    }
    assert "驾驶室左侧" in submission["prompts"][0]
    assert updates[1]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
    assert updates[1]["project_ids"] == ["pid-grid"]
    assert updates[1]["extra_json"]["grid_task_id"] == 77
    assert updates[1]["extra_json"]["reference_indices"]
    assert updates[1]["extra_json"]["grid_prompt_cell_context"]["scene_id"] == 101
    assert updates[1]["extra_json"]["grid_prompt_cell_context"]["final_prompt_text"]
    assert updates[1]["extra_json"]["grid_prompt_group_context"]["grid_task_id"] == 77
    assert updates[1]["extra_json"]["grid_prompt_group_context"]["global_visual_guidance"] == (
        submission["global_visual_guidance"]
    )
    assert len(updates[1]["extra_json"]["grid_prompt_group_context"]["cells"]) == 2


def test_process_job_groups_by_parsed_group_before_act_name(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    scenes = []
    items = []
    for idx in range(1, 7):
        scene_id = 700 + idx
        group_id = "grp_001" if idx <= 3 else "grp_002"
        scenes.append(
            {
                "id": scene_id,
                "storyboard_id": 70,
                "sort_order": idx,
                "title": f"分镜{idx}",
                "act_name": "场景1：同一个大场景",
                "prompt_json": {
                    "scene_desc": f"分镜{idx}",
                    "location": {"id": 88, "name": "厨房"},
                    "source": {"group_id": group_id, "group_name": f"{group_id} - 片段"},
                },
            }
        )
        items.append(
            {
                "id": idx,
                "job_id": 170,
                "scene_id": scene_id,
                "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
                "group_key": f"group:{group_id}",
                "order_index": idx,
                "extra_json": {},
            }
        )

    submissions = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=70, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return scenes

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=88,
                name="厨房",
                reference_image="https://cdn.test/kitchen.png",
                to_dict=lambda: {
                    "id": 88,
                    "name": "厨房",
                    "reference_image": "https://cdn.test/kitchen.png",
                },
            )

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: submissions.append(kwargs) or {
            "success": True,
            "project_ids": ["pid-grid"],
            "task_key": "grid:test",
            "grid_task_id": 1700,
        },
    )

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job(
        {"id": 170, "storyboard_id": 70, "user_id": 7, "auth_token": "token"}
    )

    assert result["submitted_count"] == 1
    assert len(submissions) == 1
    assert submissions[0]["grid_size"] == 4
    assert submissions[0]["target_entity_ids"] == [701, 702, 703, None]
    assert submissions[0]["item_names"] == ["分镜1", "分镜2", "分镜3", "placeholder"]
    assert items[3]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    assert items[3]["extra_json"]["waiting"] == "previous_group_first_frame"
    assert items[3]["extra_json"]["previous_scene_id"] == 703


def test_process_job_treats_location_reference_images_as_ready(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    scene = {
        "id": 201,
        "storyboard_id": 23,
        "sort_order": 1,
        "title": "分镜1",
        "act_name": "第一幕",
        "prompt_json": {
            "scene_desc": "糖浆陷阱区域的首帧。",
            "location": {"id": 44, "name": "糖浆陷阱区域"},
            "source": {"group_id": "grp_001"},
        },
    }
    item = {
        "id": 11,
        "job_id": 89,
        "scene_id": 201,
        "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
        "order_index": 1,
        "extra_json": {},
    }
    submissions = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=23, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return [scene]

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return [item]

        @staticmethod
        def update(record_id, **kwargs):
            item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=44,
                name="糖浆陷阱区域",
                reference_image=None,
                reference_images='[{"url": "https://cdn.test/location-ref.png"}]',
                to_dict=lambda: {
                    "id": 44,
                    "name": "糖浆陷阱区域",
                    "reference_image": None,
                    "reference_images": [{"url": "https://cdn.test/location-ref.png"}],
                },
            )

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: submissions.append(kwargs) or {
            "success": True,
            "project_ids": ["123"],
            "task_key": "grid:test",
            "grid_task_id": 78,
        },
    )

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job(
        {"id": 89, "storyboard_id": 23, "user_id": 7, "auth_token": "token"}
    )

    assert result["submitted_count"] == 1
    assert submissions[0]["reference_images"][0]["url"] == "https://cdn.test/location-ref.png"


def test_process_job_fails_pending_items_when_scene_was_deleted(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    items = [
        {
            "id": 31,
            "job_id": 90,
            "scene_id": 301,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            "order_index": 1,
            "extra_json": {"title": "deleted scene"},
        },
    ]
    updates = {}
    count_updates = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=24, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return []

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            updates[int(record_id)] = kwargs
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)

    service = StoryboardFirstFrameGridService(
        counts_updater=lambda job_id: count_updates.append(job_id),
        enable_llm_refine=False,
    )
    result = service.process_job(
        {
            "id": 90,
            "storyboard_id": 24,
            "user_id": 7,
            "auth_token": "token",
            "ratio": None,
        }
    )

    assert result == {"submitted_count": 0, "updated_counts": True}
    assert count_updates == [90]
    assert updates[31]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
    assert updates[31]["error_code"] == "scene_deleted"
    assert updates[31]["extra_json"]["failure_source"] == "scene_deleted"
    assert updates[31]["extra_json"]["deleted_scene_id"] == 301


def test_process_job_uses_prompt_prop_when_prop_id_is_logical(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    scene = {
        "id": 202,
        "storyboard_id": 24,
        "sort_order": 1,
        "title": "分镜1",
        "act_name": "第一幕",
        "prompt_json": {
            "scene_desc": "泡泡蒸汽车内的首帧。",
            "location": {"id": 45, "name": "迷雾森林"},
            "props": [
                {
                    "id": "prop_001",
                    "name": "泡泡蒸汽车",
                    "reference_image": "https://cdn.test/prop.png",
                }
            ],
            "source": {"group_id": "grp_001"},
        },
    }
    item = {
        "id": 12,
        "job_id": 90,
        "scene_id": 202,
        "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
        "order_index": 1,
        "extra_json": {},
    }
    submissions = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=24, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return [scene]

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return [item]

        @staticmethod
        def update(record_id, **kwargs):
            item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=45,
                name="迷雾森林",
                reference_image="https://cdn.test/location.png",
                to_dict=lambda: {
                    "id": 45,
                    "name": "迷雾森林",
                    "reference_image": "https://cdn.test/location.png",
                },
            )

    class FakePropsModel:
        @staticmethod
        def get_by_id(record_id):
            raise AssertionError("logical prop ids should not be queried as DB ids")

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)
    monkeypatch.setattr(grid_service_module, "PropsModel", FakePropsModel)
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: submissions.append(kwargs) or {
            "success": True,
            "project_ids": ["123"],
            "task_key": "grid:test",
            "grid_task_id": 79,
        },
    )

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job(
        {"id": 90, "storyboard_id": 24, "user_id": 7, "auth_token": "token"}
    )

    assert result["submitted_count"] == 1
    assert any(ref["url"] == "https://cdn.test/prop.png" for ref in submissions[0]["reference_images"])


def test_process_job_references_previous_group_last_scene_frame(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    scenes = [
        {
            "id": 301,
            "storyboard_id": 31,
            "sort_order": 1,
            "title": "A last",
            "act_name": "Act A",
            "first_frame_url": "https://cdn.test/a-last-cell.png",
            "prompt_json": {
                "scene_desc": "Act A ending.",
                "location": {"id": 51, "name": "A room"},
                "source": {"group_id": "grp_a"},
            },
        },
        {
            "id": 302,
            "storyboard_id": 31,
            "sort_order": 2,
            "title": "B first",
            "act_name": "Act B",
            "prompt_json": {
                "scene_desc": "Act B opening.",
                "location": {"id": 52, "name": "B room"},
                "source": {"group_id": "grp_b"},
            },
        },
    ]
    items = [
        {
            "id": 31,
            "job_id": 91,
            "scene_id": 301,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED,
            "order_index": 1,
            "result_url": "https://cdn.test/a-last-cell.png",
            "extra_json": {},
        },
        {
            "id": 32,
            "job_id": 91,
            "scene_id": 302,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            "order_index": 2,
            "extra_json": {},
        },
    ]
    submissions = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=31, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return scenes

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=record_id,
                name=f"location-{record_id}",
                reference_image=f"https://cdn.test/location-{record_id}.png",
                to_dict=lambda: {
                    "id": record_id,
                    "name": f"location-{record_id}",
                    "reference_image": f"https://cdn.test/location-{record_id}.png",
                },
            )

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: submissions.append(kwargs) or {
            "success": True,
            "project_ids": ["pid-b"],
            "task_key": "grid:test",
            "grid_task_id": 80,
        },
    )

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job(
        {"id": 91, "storyboard_id": 31, "user_id": 7, "auth_token": "token"}
    )

    assert result["submitted_count"] == 1
    assert any(ref["url"] == "https://cdn.test/a-last-cell.png" for ref in submissions[0]["reference_images"])
    assert "previous storyboard frame" in submissions[0]["prompts"][0]
    assert "https://cdn.test/a-grid.png" not in str(submissions[0])


def test_process_job_waits_for_previous_group_last_scene_frame(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    scenes = [
        {
            "id": 401,
            "storyboard_id": 32,
            "sort_order": 1,
            "title": "A last",
            "act_name": "Act A",
            "prompt_json": {
                "scene_desc": "Act A ending.",
                "location": {"id": 61, "name": "A room"},
                "source": {"group_id": "grp_a"},
            },
        },
        {
            "id": 402,
            "storyboard_id": 32,
            "sort_order": 2,
            "title": "B first",
            "act_name": "Act B",
            "prompt_json": {
                "scene_desc": "Act B opening.",
                "location": {"id": 62, "name": "B room"},
                "source": {"group_id": "grp_b"},
            },
        },
    ]
    items = [
        {
            "id": 41,
            "job_id": 92,
            "scene_id": 401,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
            "order_index": 1,
            "extra_json": {"grid_source_url": "https://cdn.test/a-grid.png"},
        },
        {
            "id": 42,
            "job_id": 92,
            "scene_id": 402,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            "order_index": 2,
            "extra_json": {},
        },
    ]
    submissions = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=32, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return scenes

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=record_id,
                name=f"location-{record_id}",
                reference_image=f"https://cdn.test/location-{record_id}.png",
                to_dict=lambda: {
                    "id": record_id,
                    "name": f"location-{record_id}",
                    "reference_image": f"https://cdn.test/location-{record_id}.png",
                },
            )

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: submissions.append(kwargs) or {"success": True},
    )

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job(
        {"id": 92, "storyboard_id": 32, "user_id": 7, "auth_token": "token"}
    )

    assert result["submitted_count"] == 0
    assert submissions == []
    assert items[1]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    assert items[1]["extra_json"]["waiting"] == "previous_group_first_frame"
    assert items[1]["extra_json"]["previous_scene_id"] == 401


def test_process_job_keeps_waiting_when_previous_group_is_still_active_after_max_ticks(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    scenes = [
        {
            "id": 401,
            "storyboard_id": 32,
            "sort_order": 1,
            "title": "A last",
            "act_name": "Act A",
            "prompt_json": {"location": {"id": 61}, "source": {"group_id": "grp_a"}},
        },
        {
            "id": 402,
            "storyboard_id": 32,
            "sort_order": 2,
            "title": "B first",
            "act_name": "Act B",
            "prompt_json": {"location": {"id": 62}, "source": {"group_id": "grp_b"}},
        },
    ]
    max_ticks = StoryboardAutoGenerateConstants.QUALITY_PREVIOUS_REFERENCE_WAIT_MAX_TICKS
    items = [
        {
            "id": 41,
            "job_id": 92,
            "scene_id": 401,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
            "order_index": 1,
            "extra_json": {},
        },
        {
            "id": 42,
            "job_id": 92,
            "scene_id": 402,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            "order_index": 2,
            "extra_json": {"previous_group_reference_wait_count": max_ticks},
        },
    ]
    count_updates = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=32, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return scenes

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: pytest.fail("active previous group should keep waiting before grid submission"),
    )

    result = StoryboardFirstFrameGridService(
        counts_updater=lambda job_id: count_updates.append(job_id),
        enable_llm_refine=False,
    ).process_job({"id": 92, "storyboard_id": 32, "user_id": 7, "auth_token": "token"})

    assert result["submitted_count"] == 0
    assert result["updated_counts"] is True
    assert count_updates == [92]
    assert items[1]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    assert items[1].get("error_code") is None
    assert items[1]["extra_json"]["previous_group_reference_wait_count"] == max_ticks + 1
    assert items[1]["extra_json"]["waiting"] == "previous_group_first_frame"


def test_process_job_fails_previous_group_wait_after_terminal_missing_result(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    scenes = [
        {
            "id": 501,
            "storyboard_id": 33,
            "sort_order": 1,
            "title": "A last",
            "act_name": "Act A",
            "prompt_json": {"location": {"id": 71}, "source": {"group_id": "grp_a"}},
        },
        {
            "id": 502,
            "storyboard_id": 33,
            "sort_order": 2,
            "title": "B first",
            "act_name": "Act B",
            "prompt_json": {"location": {"id": 72}, "source": {"group_id": "grp_b"}},
        },
    ]
    max_ticks = StoryboardAutoGenerateConstants.QUALITY_PREVIOUS_REFERENCE_WAIT_MAX_TICKS
    items = [
        {
            "id": 51,
            "job_id": 93,
            "scene_id": 501,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED,
            "order_index": 1,
            "extra_json": {},
        },
        {
            "id": 52,
            "job_id": 93,
            "scene_id": 502,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            "order_index": 2,
            "extra_json": {"previous_group_reference_wait_count": max_ticks},
        },
    ]

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=33, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return scenes

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: pytest.fail("terminal missing previous result should fail before grid submission"),
    )

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job(
        {"id": 93, "storyboard_id": 33, "user_id": 7, "auth_token": "token"}
    )

    assert result["submitted_count"] == 0
    assert items[1]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
    assert items[1]["error_code"] == StoryboardAutoGenerateConstants.ERROR_PREVIOUS_GROUP_REFERENCE_TIMEOUT
    assert items[1]["extra_json"]["previous_group_reference_wait_count"] == max_ticks + 1
    assert items[1]["extra_json"]["failure_source"] == "previous_group_reference_timeout"


def test_process_job_strict_act_does_not_skip_blocked_middle_group(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    scenes = [
        {
            "id": 601 + index,
            "storyboard_id": 40,
            "sort_order": index + 1,
            "title": f"分镜{index + 1}",
            "act_name": f"第{index + 1}幕",
            "prompt_json": {
                "scene_desc": f"第{index + 1}幕画面",
                "location": {"id": 81 + index, "name": f"场景{index + 1}"},
                "source": {"group_id": f"grp_00{index + 1}"},
            },
        }
        for index in range(3)
    ]
    items = [
        {
            "id": 61 + index,
            "job_id": 94,
            "scene_id": 601 + index,
            "group_key": f"group:grp_00{index + 1}",
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            "order_index": index + 1,
            "extra_json": {},
        }
        for index in range(3)
    ]
    items[0]["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
    items[0]["ai_tool_id"] = 900
    items[2]["extra_json"] = {
        "previous_group_reference_wait_count": (
            StoryboardAutoGenerateConstants.QUALITY_PREVIOUS_REFERENCE_WAIT_MAX_TICKS
        )
    }
    submissions = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(id=40, world_id=99, workflow_ratio="16:9")

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return scenes

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=record_id,
                name=f"场景{record_id}",
                reference_image=f"https://cdn.test/location-{record_id}.png",
                to_dict=lambda: {
                    "id": record_id,
                    "name": f"场景{record_id}",
                    "reference_image": f"https://cdn.test/location-{record_id}.png",
                },
            )

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: submissions.append(kwargs) or {
            "success": True,
            "project_ids": ["pid"],
            "task_key": "grid:test",
            "grid_task_id": 901 + len(submissions),
        },
    )

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job(
        {"id": 94, "storyboard_id": 40, "user_id": 7, "auth_token": "token"}
    )

    assert result["submitted_count"] == 0
    assert submissions == []
    assert items[0]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
    assert items[1]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    assert items[2]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING


def test_process_job_quality_missing_location_reference_fails_instead_of_degrading(monkeypatch):
    from model import grid_image_tasks as grid_task_module
    from services import storyboard_first_frame_grid_service as grid_service_module

    scene = {
        "id": 701,
        "storyboard_id": 41,
        "sort_order": 1,
        "title": "分镜1",
        "act_name": "第一幕",
        "prompt_json": {
            "scene_desc": "新场景中的人物",
            "location": {"id": 91, "name": "新场景"},
            "source": {"group_id": "grp_001"},
        },
    }
    item = {
        "id": 71,
        "job_id": 95,
        "scene_id": 701,
        "group_key": "group:grp_001",
        "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
        "order_index": 1,
        "extra_json": {
            "location_grid_wait_count": StoryboardAutoGenerateConstants.QUALITY_WAIT_MAX_TICKS,
        },
    }
    submissions = []

    monkeypatch.setattr(
        grid_service_module.StoryboardModel,
        "get_by_id",
        lambda record_id: SimpleNamespace(id=41, world_id=99, workflow_ratio="16:9"),
    )
    monkeypatch.setattr(
        grid_service_module.StoryboardSceneModel,
        "list_by_storyboard",
        lambda storyboard_id: [scene],
    )
    monkeypatch.setattr(
        grid_service_module.StoryboardImageBatchItemModel,
        "list_by_job",
        lambda job_id: [item],
    )

    def fake_update(record_id, **kwargs):
        item.update(kwargs)
        return 1

    monkeypatch.setattr(
        grid_service_module.StoryboardImageBatchItemModel,
        "update",
        fake_update,
    )
    monkeypatch.setattr(
        grid_service_module.LocationModel,
        "get_by_id",
        lambda record_id: SimpleNamespace(
            id=91,
            name="新场景",
            reference_image=None,
            reference_images=None,
            to_dict=lambda: {
                "id": 91,
                "name": "新场景",
                "reference_image": None,
                "reference_images": None,
            },
        ),
    )
    monkeypatch.setattr(
        grid_task_module.GridImageTasksModel,
        "has_running_grid_for_entity",
        lambda entity_id, item_type=5: False,
    )
    monkeypatch.setattr(
        grid_service_module,
        "submit_grid_image_task",
        lambda **kwargs: submissions.append(kwargs) or {"success": True},
    )

    result = StoryboardFirstFrameGridService(enable_llm_refine=False).process_job(
        {"id": 95, "storyboard_id": 41, "user_id": 7, "auth_token": "token"}
    )

    assert result["submitted_count"] == 0
    assert submissions == []
    assert item["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
    assert item["error_code"] == "location_reference_generation_failed"
    assert item["extra_json"]["failure_source"] == "location_reference_generation_failed"
    assert "degraded_location_grid_reference" not in item["extra_json"]


def test_llm_refiner_replaces_prompts_by_scene_id_and_grid_index(monkeypatch):
    from llm import llm_client_factory

    class FakeMessage:
        content = (
            '{"shots": ['
            '{"scene_id": 101, "grid_index": 0, "prompt_text": "改写后的镜头1", "reference_indices": [1]},'
            '{"scene_id": 102, "grid_index": 1, "prompt_text": "改写后的镜头2", "reference_indices": [2]}'
            ']}'
        )

    class FakeChoice:
        message = FakeMessage()

    class FakeResponse:
        choices = [FakeChoice()]

    class FakeClient:
        def call_api(self, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(llm_client_factory, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    service = StoryboardFirstFrameGridService(enable_llm_refine=True)

    result = service._refine_prompts_with_llm(
        storyboard={"config_json": {"selectedScriptSplitLlmModel": "fake-model"}},
        scenes=[{"id": 101, "prompt_json": {}}, {"id": 102, "prompt_json": {}}],
        prompts=["原始1", "原始2"],
        manifest=[{"index": 1, "role_description": "场景：A"}, {"index": 2, "role_description": "场景：B"}],
        per_scene_indices={101: [1], 102: [2]},
        auth_token="token",
    )

    assert result == ["改写后的镜头1", "改写后的镜头2"]


def test_llm_refiner_receives_hidden_continuity_but_returns_clean_prompt(monkeypatch):
    from llm import llm_client_factory

    calls = []

    class FakeMessage:
        content = (
            '{"shots": ['
            '{"scene_id": 102, "grid_index": 0, "prompt_text": "近景，聚焦驾驶座上的奶昔_Milkshake，奶酪_Cheese仍在副驾驶座不入画。", "reference_indices": [1]}'
            ']}'
        )

    class FakeChoice:
        message = FakeMessage()

    class FakeResponse:
        choices = [FakeChoice()]

    class FakeClient:
        def call_api(self, **kwargs):
            calls.append(kwargs)
            return FakeResponse()

    monkeypatch.setattr(llm_client_factory, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    service = StoryboardFirstFrameGridService(enable_llm_refine=True)

    scene = {
        "id": 102,
        "prompt_json": {
            "spatial_layout": {
                "containers": [
                    {
                        "name": "泡泡蒸汽车",
                        "area": "驾驶舱",
                        "slots": [
                            {
                                "slot": "驾驶座",
                                "screen_position": "画面中央偏左",
                                "occupant_type": "character",
                                "character_id": "char_001",
                                "name": "奶昔_Milkshake",
                                "visibility": "visible",
                                "framing_role": "primary_subject",
                            },
                            {
                                "slot": "副驾驶座",
                                "screen_position": "画面外（右侧）",
                                "occupant_type": "character",
                                "character_id": "char_002",
                                "name": "奶酪_Cheese",
                                "visibility": "offscreen",
                                "framing_role": "offscreen_continuity",
                            },
                        ],
                    }
                ],
                "continuity": {
                    "notes": "奶酪仍在副驾驶座但处于画面外"
                },
            }
        },
    }

    result = service._refine_prompts_with_llm(
        storyboard={"config_json": {"selectedScriptSplitLlmModel": "fake-model"}},
        scenes=[scene],
        prompts=["原始提示\n副驾驶座是奶酪_Cheese，画面外（右侧）。"],
        manifest=[{"index": 1, "role_description": "角色：奶昔"}, {"index": 2, "role_description": "角色：奶酪"}],
        per_scene_indices={102: [1]},
        auth_token="token",
        rewriter_instruction="ENTERPRISE_VISUAL_CONSTRAINT;",
        global_visual_guidance={
            "image_style": "电影写实",
        },
    )

    assert "近景，聚焦驾驶座上的奶昔_Milkshake" in result[0]
    assert "副驾驶座不入画" in result[0]
    assert "奶酪_Cheese" not in result[0]
    assert "offscreen_continuity" not in result[0]
    assert "空间布局硬约束" not in result[0]

    payload = calls[0]["messages"][1]["content"]
    assert "hidden_continuity_entities" in payload
    assert "奶酪_Cheese" in payload
    assert "offscreen_continuity" in payload
    assert "global_visual_guidance" in payload
    assert "电影写实" in payload
    system_prompt = calls[0]["messages"][0]["content"]
    assert "slot_integrity_rule" in system_prompt
    assert "camera_anchor_integrity_rule" in system_prompt
    assert "ENTERPRISE_VISUAL_CONSTRAINT;" in system_prompt
    assert len(calls) == 1


def test_qs_spatial_review_rejects_and_repairs_explicit_screen_side_conflict(monkeypatch):
    from llm import llm_client_factory

    calls = []
    responses = iter([
        {
            "shots": [{
                "scene_id": 171,
                "grid_index": 0,
                "prompt_text": "男孩在画面左侧，女孩在画面右侧。",
                "reference_indices": [1, 2],
            }],
        },
        {
            "passed": False,
            "issues": [{
                "scene_id": 171,
                "code": "screen_side_conflict",
                "message": "女孩固定在 vehicle_left，当前轴线映射到 screen_left，候选却写在画面右侧。",
            }],
        },
        {
            "shots": [{
                "scene_id": 171,
                "grid_index": 0,
                "prompt_text": "女孩保持在画面左侧驾驶座，男孩保持在画面右侧副驾驶座。",
                "reference_indices": [1, 2],
            }],
        },
    ])

    class FakeMessage:
        def __init__(self, content):
            self.content = content

    class FakeChoice:
        def __init__(self, content):
            self.message = FakeMessage(content)

    class FakeResponse:
        def __init__(self, payload):
            self.choices = [FakeChoice(json.dumps(payload, ensure_ascii=False))]

    class FakeClient:
        def call_api(self, **kwargs):
            calls.append(kwargs)
            return FakeResponse(next(responses))

    monkeypatch.setattr(
        llm_client_factory,
        "get_llm_client",
        lambda model, vendor_id=None: FakeClient(),
    )
    scene = {
        "id": 171,
        "prompt_json": {
            "scene_desc": "男孩在画面左侧，女孩在画面右侧。",
            "spatial_layout": {
                "camera_anchor": {
                    "screen_axis_mapping": {
                        "container_left": "screen_left",
                        "container_right": "screen_right",
                    },
                    "screen_composition": "男孩在左，女孩在右",
                },
                "containers": [{
                    "container_id": "container:car_front",
                    "slots": [
                        {
                            "point_id": "point:driver",
                            "position_2d": {"x": -0.55, "y": 0.45},
                            "physical_position": {"side": "vehicle_left", "row": "front"},
                            "screen_position": "画面右侧深处",
                            "character_id": "char_girl",
                            "name": "女孩",
                            "visibility": "visible",
                        },
                        {
                            "point_id": "point:passenger",
                            "position_2d": {"x": 0.55, "y": 0.45},
                            "physical_position": {"side": "vehicle_right", "row": "front"},
                            "screen_position": "画面左部近景",
                            "character_id": "char_boy",
                            "name": "男孩",
                            "visibility": "visible",
                        },
                    ],
                }],
            },
        },
    }

    result = StoryboardFirstFrameGridService(enable_llm_refine=True)._refine_prompts_with_llm(
        storyboard={"config_json": {"selectedScriptSplitLlmModel": "fake-model"}},
        scenes=[scene],
        prompts=["原始提示"],
        manifest=[
            {"index": 1, "role_description": "角色：女孩"},
            {"index": 2, "role_description": "角色：男孩"},
        ],
        per_scene_indices={171: [1, 2]},
        auth_token="token",
        spatial_reviewer_instruction=(
            "只核对固定点、物理侧、screen_axis_mapping 与原始屏幕描述的明确左右冲突。"
        ),
    )

    assert result == ["女孩保持在画面左侧驾驶座，男孩保持在画面右侧副驾驶座。"]
    assert [call["agent_scope"] for call in calls] == [
        "storyboard_first_frame_grid",
        "storyboard_first_frame_grid_spatial_review",
        "storyboard_first_frame_grid_spatial_repair",
    ]
    review_payload = json.loads(calls[1]["messages"][1]["content"])
    fixed_entities = review_payload["shots"][0]["fixed_entities"]
    assert fixed_entities[0] == {
        "character_id": "char_girl",
        "name": "女孩",
        "fixed_point_id": "point:driver",
        "position_2d": {"x": -0.55, "y": 0.45},
        "physical_side": "vehicle_left",
        "raw_screen_position": "画面右侧深处",
    }
    assert review_payload["shots"][0]["candidate_prompt_text"] == "男孩在画面左侧，女孩在画面右侧。"
    repair_payload = json.loads(calls[2]["messages"][1]["content"])
    assert repair_payload["spatial_review_feedback"]["issues"][0]["scene_id"] == 171
    assert repair_payload["previous_qs_output"]["shots"][0]["reference_indices"] == [1, 2]


def test_clean_cell_prompt_excludes_offscreen_character_and_reference_index():
    service = StoryboardFirstFrameGridService(enable_llm_refine=False)
    scene = {
        "id": 102,
        "title": "分镜2",
        "prompt_json": {
            "scene_desc": "近景，聚焦驾驶座上的奶昔_Milkshake，对奶酪_Cheese说话。",
            "spatial_layout": {
                "containers": [
                    {
                        "name": "泡泡蒸汽车",
                        "area": "驾驶舱",
                        "slots": [
                            {
                                "slot": "驾驶座",
                                "screen_position": "画面中央",
                                "occupant_type": "character",
                                "name": "奶昔_Milkshake",
                                "visibility": "visible",
                                "framing_role": "primary_subject",
                                "pose": "双手紧握拉杆",
                            },
                            {
                                "slot": "副驾驶座",
                                "screen_position": "画面外（右侧）",
                                "occupant_type": "character",
                                "name": "奶酪_Cheese",
                                "visibility": "offscreen",
                                "framing_role": "offscreen_continuity",
                                "pose": "仍在副驾驶座",
                            },
                        ],
                    }
                ],
                "continuity": {"notes": "奶酪仍在副驾驶座但位于画外"},
            },
        },
    }

    prompt = service._build_cell_prompt(
        scene,
        reference_indices=[1],
        manifest=[
            {"index": 1, "role_description": "角色：奶昔_Milkshake"},
            {"index": 2, "role_description": "角色：奶酪_Cheese"},
        ],
    )

    assert "奶昔_Milkshake" in prompt
    assert "双手紧握拉杆" in prompt
    assert "副驾驶座不入画" in prompt
    assert "奶酪_Cheese" not in prompt
    assert "offscreen_continuity" not in prompt
    assert "容器/区域" not in prompt
    assert "图1" in prompt
    assert "图2" not in prompt


def test_cell_prompt_includes_camera_anchor_for_slot_consistency():
    service = StoryboardFirstFrameGridService(enable_llm_refine=False)
    scene = {
        "id": 110,
        "title": "vehicle interior",
        "prompt_json": {
            "scene_desc": "front-row side-by-side vehicle shot",
            "spatial_layout": {
                "camera_anchor": {
                    "description": "outside left window looking into the cabin",
                    "camera_position": "outside left window",
                    "shooting_direction": "through the left window toward the dashboard",
                    "relative_to_character": {
                        "name": "Cheese",
                        "position": "left front 30 degrees",
                        "distance": "medium shot distance",
                    },
                    "screen_composition": "Cheese stays in the front passenger seat, Milkshake stays in the driver seat",
                },
                "containers": [
                    {
                        "name": "bubble steam car",
                        "area": "front cabin",
                        "slots": [
                            {
                                "slot": "front passenger seat",
                                "screen_position": "left side of frame",
                                "occupant_type": "character",
                                "name": "Cheese",
                                "visibility": "visible",
                                "framing_role": "primary_subject",
                            }
                        ],
                    }
                ],
            },
        },
    }

    prompt = service._build_cell_prompt(scene, reference_indices=[], manifest=[])

    assert "outside left window looking into the cabin" in prompt
    assert "through the left window toward the dashboard" in prompt
    assert "front passenger seat" in prompt
    assert "driver seat" in prompt


def test_cell_prompt_prefers_derived_projection_over_raw_screen_position(monkeypatch):
    monkeypatch.setattr("config.constant.Edition.is_enterprise", lambda: True)
    service = StoryboardFirstFrameGridService(enable_llm_refine=False)
    scene = {
        "id": 111,
        "title": "vehicle interior",
        "prompt_json": {
            "scene_desc": "驾驶室镜头",
            "spatial_world": {
                "space_units": [
                    {
                        "space_unit_id": "space_prop_001_cabin",
                        "anchors": [
                            {
                                "anchor_id": "front_driver_seat",
                                "label": "驾驶座",
                                "position_3d": {"x": 0.55, "y": 0.45, "z": 0.25},
                            }
                        ],
                    }
                ]
            },
            "spatial_layout": {
                "space_unit_refs": ["space_prop_001_cabin"],
                "camera_pose": {
                    "space_unit_id": "space_prop_001_cabin",
                    "eye": {"x": 0.0, "y": -0.8, "z": 0.6},
                    "target": {"x": 0.0, "y": 0.45, "z": 0.25},
                    "up": {"x": 0, "y": 0, "z": 1},
                },
                "containers": [
                    {
                        "name": "泡泡蒸汽车",
                        "area": "驾驶室",
                        "slots": [
                            {
                                "slot": "驾驶座",
                                "space_unit_id": "space_prop_001_cabin",
                                "anchor_id": "front_driver_seat",
                                "screen_position": "画面左侧（错误）",
                                "occupant_type": "character",
                                "name": "奶昔_Milkshake",
                                "visibility": "visible",
                                "framing_role": "primary_subject",
                            }
                        ],
                    }
                ],
            },
        },
    }

    prompt = service._build_cell_prompt(scene, reference_indices=[], manifest=[])

    assert "画面右侧" in prompt
    assert "画面左侧（错误）" not in prompt


def test_character_references_from_spatial_skip_offscreen_characters():
    service = StoryboardFirstFrameGridService(enable_llm_refine=False)

    refs = list(service._character_refs_from_spatial({
        "containers": [
            {
                "slots": [
                    {
                        "occupant_type": "character",
                        "character_db_id": 1,
                        "name": "奶昔_Milkshake",
                        "visibility": "visible",
                    },
                    {
                        "occupant_type": "character",
                        "character_db_id": 2,
                        "name": "奶酪_Cheese",
                        "visibility": "offscreen",
                    },
                ]
            }
        ]
    }))

    assert refs == [(1, "奶昔_Milkshake")]


def test_character_references_from_loose_positions_infer_missing_occupant_type():
    service = StoryboardFirstFrameGridService(enable_llm_refine=False)

    refs = list(service._character_refs_from_spatial({
        "loose_positions": [
            {
                "character_id": "char_001",
                "character_db_id": 868,
                "name": "陈逸飞",
                "visibility": "visible",
                "framing_role": "primary_subject",
            },
            {
                "character_id": "char_002",
                "character_db_id": 867,
                "name": "林星辰",
                "visibility": "partial",
                "framing_role": "secondary_continuity",
            },
            {
                "occupant_type": "prop",
                "db_id": 6868,
                "name": "银色指环",
                "visibility": "visible",
            },
        ]
    }))

    assert refs == [(868, "陈逸飞"), (867, "林星辰")]


def test_scene_reference_items_fall_back_to_tagged_character_and_prop_names(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    class FakeCharacterModel:
        @staticmethod
        def get_by_name(world_id, name):
            assert world_id == 9
            if name != "陈逸飞":
                return None
            return SimpleNamespace(
                id=868,
                name=name,
                reference_image="https://cdn.test/chen.png",
            )

    class FakePropsModel:
        @staticmethod
        def get_by_name(world_id, name):
            assert world_id == 9
            if name != "笔记本大别墅计划":
                return None
            return SimpleNamespace(
                id=6867,
                name=name,
                reference_image="https://cdn.test/notebook.png",
            )

    monkeypatch.setattr(grid_service_module, "CharacterModel", FakeCharacterModel)
    monkeypatch.setattr(grid_service_module, "PropsModel", FakePropsModel)

    refs = StoryboardFirstFrameGridService(enable_llm_refine=False)._scene_reference_items(
        {
            "scene_desc": "【【陈逸飞】】翻开〖〖笔记本大别墅计划〗〗。",
            "spatial_layout": {},
            "props": [],
        },
        world_id=9,
    )

    assert refs == [
        {
            "source_type": "character",
            "name": "陈逸飞",
            "url": "https://cdn.test/chen.png",
            "role_description": "角色：陈逸飞",
        },
        {
            "source_type": "prop",
            "name": "笔记本大别墅计划",
            "url": "https://cdn.test/notebook.png",
            "role_description": "道具：笔记本大别墅计划",
        },
    ]


def test_scene_reference_items_two_tagged_characters_without_spatial(monkeypatch):
    """质量宫格：无 spatial 时，提示词两个【【】】应各挂一张角色参考图。"""
    from services import storyboard_first_frame_grid_service as grid_service_module

    class FakeCharacterModel:
        @staticmethod
        def get_by_name(world_id, name):
            assert world_id == 9
            mapping = {
                "德保罗": SimpleNamespace(
                    id=1, name="德保罗", reference_image="https://cdn.test/depaul.png"
                ),
                "梅西": SimpleNamespace(
                    id=2, name="梅西", reference_image="https://cdn.test/messi.png"
                ),
            }
            return mapping.get(name)

        @staticmethod
        def get_by_id(character_id):
            raise AssertionError("no spatial ids expected")

    monkeypatch.setattr(grid_service_module, "CharacterModel", FakeCharacterModel)

    refs = StoryboardFirstFrameGridService(enable_llm_refine=False)._scene_reference_items(
        {
            "scene_desc": "【【德保罗】】与【【梅西】】站在街道中央。",
            "spatial_layout": {},
        },
        world_id=9,
    )

    character_refs = [ref for ref in refs if ref["source_type"] == "character"]
    assert [(ref["name"], ref["url"]) for ref in character_refs] == [
        ("德保罗", "https://cdn.test/depaul.png"),
        ("梅西", "https://cdn.test/messi.png"),
    ]


def test_scene_reference_items_do_not_restore_tagged_offscreen_character(monkeypatch):
    from services import storyboard_first_frame_grid_service as grid_service_module

    class FakeCharacterModel:
        @staticmethod
        def get_by_name(world_id, name):
            raise AssertionError("offscreen characters must not be restored from prompt tags")

    monkeypatch.setattr(grid_service_module, "CharacterModel", FakeCharacterModel)

    refs = StoryboardFirstFrameGridService(enable_llm_refine=False)._scene_reference_items(
        {
            "scene_desc": "镜头外的【【林星辰】】仍留在原位。",
            "spatial_layout": {
                "loose_positions": [
                    {
                        "character_id": "char_002",
                        "character_db_id": 867,
                        "name": "林星辰",
                        "visibility": "offscreen",
                        "framing_role": "offscreen_continuity",
                    }
                ]
            },
        },
        world_id=9,
    )

    assert not any(ref["source_type"] == "character" for ref in refs)


def test_llm_refiner_receives_previous_grid_prompt_context(monkeypatch):
    from llm import llm_client_factory

    calls = []

    class FakeMessage:
        content = (
            '{"shots": ['
            '{"scene_id": 201, "grid_index": 0, "prompt_text": "延续上一幕雾气风格的近景。", "reference_indices": [1]}'
            ']}'
        )

    class FakeChoice:
        message = FakeMessage()

    class FakeResponse:
        choices = [FakeChoice()]

    class FakeClient:
        def call_api(self, **kwargs):
            calls.append(kwargs)
            return FakeResponse()

    monkeypatch.setattr(llm_client_factory, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    service = StoryboardFirstFrameGridService(enable_llm_refine=True)

    previous_context = {
        "group_key": "grp_001",
        "cells": [
            {
                "scene_id": 101,
                "final_prompt_text": "上一幕最后一格，泡泡蒸汽车驶入浓雾。",
                "visible_entities": ["奶昔_Milkshake", "泡泡蒸汽车"],
                "spatial_summary": "奶昔在驾驶座，奶酪在副驾驶座但不入画",
            }
        ],
    }

    result = service._refine_prompts_with_llm(
        storyboard={"config_json": {"selectedScriptSplitLlmModel": "fake-model"}},
        scenes=[{"id": 201, "prompt_json": {}}],
        prompts=["当前幕第一格"],
        manifest=[{"index": 1, "role_description": "场景：糖浆区域"}],
        per_scene_indices={201: [1]},
        auth_token="token",
        previous_grid_prompt_context=previous_context,
    )

    assert result == ["延续上一幕雾气风格的近景。"]
    payload = calls[0]["messages"][1]["content"]
    assert "previous_grid_prompt_context" in payload
    assert "上一幕最后一格，泡泡蒸汽车驶入浓雾" in payload


def _single_scene_env(monkeypatch):
    """一个待生成的无 3D 镜（依赖已完成）：单镜 chunk 环境复用。"""
    from services import storyboard_first_frame_grid_service as grid_service_module

    # 本地无商业许可证：quality 策略构造时的 license 校验打桩放行
    import enterprise.services.license.runtime as license_runtime_module
    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)

    storyboard = SimpleNamespace(
        id=23, world_id=99, workflow_ratio="9:16", style="",
    )
    scenes = [{
        "id": 201,
        "storyboard_id": 23,
        "sort_order": 1,
        "title": "分镜13",
        "act_name": "第一幕",
        "prompt_json": {
            "scene_desc": "【【李卫国】】拎着帆布包走向门口。",
            "location": {"id": 33, "name": "保安更衣室"},
            "source": {"group_id": "grp_001", "shot_number": 1},
        },
    }]
    items = [{
        "id": 9,
        "job_id": 91,
        "scene_id": 201,
        "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
        "order_index": 1,
        "extra_json": {"sort_order": 1},
    }]
    updates = {}
    submissions = []

    class FakeStoryboardModel:
        @staticmethod
        def get_by_id(record_id):
            return storyboard if int(record_id) == 23 else None

    class FakeSceneModel:
        @staticmethod
        def list_by_storyboard(storyboard_id):
            return scenes

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return items

        @staticmethod
        def update(record_id, **kwargs):
            updates[int(record_id)] = kwargs
            for item in items:
                if int(item["id"]) == int(record_id):
                    item.update(kwargs)
            return 1

    class FakeLocationModel:
        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(
                id=33, name="保安更衣室", reference_image="https://cdn.test/loc.png",
                to_dict=lambda: {"id": 33, "name": "保安更衣室", "reference_image": "https://cdn.test/loc.png"},
            )

    class FakeCharacterModel:
        @staticmethod
        def get_by_id(record_id):
            return None

        @staticmethod
        def get_by_name(world_id, name):
            return SimpleNamespace(
                id=1, name=str(name), reference_image="https://cdn.test/char.png",
                to_dict=lambda: {"id": 1, "name": str(name), "reference_image": "https://cdn.test/char.png"},
            )

    monkeypatch.setattr(grid_service_module, "StoryboardModel", FakeStoryboardModel)
    monkeypatch.setattr(grid_service_module, "StoryboardSceneModel", FakeSceneModel)
    monkeypatch.setattr(grid_service_module, "StoryboardImageBatchItemModel", FakeItemModel)
    monkeypatch.setattr(grid_service_module, "LocationModel", FakeLocationModel)
    monkeypatch.setattr(grid_service_module, "CharacterModel", FakeCharacterModel)

    def fake_submit(**kwargs):
        submissions.append(kwargs)
        return {"success": True, "project_ids": ["pid"], "task_key": "k", "grid_task_id": 1}

    monkeypatch.setattr(grid_service_module, "submit_grid_image_task", fake_submit)
    return grid_service_module, submissions, updates, items


def test_single_scene_chunk_still_submits_grid(monkeypatch):
    """纯宫格批（整批无 3D，调用方不跑单镜循环）保持原行为：仍交 1+3 占位宫格。

    注：单镜 chunk 不交黑占位宫格的豁免逻辑（原 allow_single_fallback，补丁 B）
    已随按批分流方案移除——分流批不再调宫格，本方法只服务纯宫格批。
    """
    module, submissions, updates, items = _single_scene_env(monkeypatch)
    service = StoryboardFirstFrameGridService(enable_llm_refine=False)

    result = service.process_job(
        {"id": 91, "storyboard_id": 23, "user_id": 7, "auth_token": "token", "ratio": "9:16"},
    )

    assert len(submissions) == 1
    assert submissions[0]["item_names"] == ["分镜13", "placeholder", "placeholder", "placeholder"]
    assert result["submitted_count"] == 1
    assert updates[9]["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
