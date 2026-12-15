"""/api/image-edit 参考图「归一化 → 去重 → 截断」的单元测试（2026-12-12 任务 88870）。

守护点：
- 同一张图以「绝对 URL + 相对路径」两种形态重复出现时只保留一张，
  不再随 ai_tools.image_path 落库；
- 去重发生在 IMAGE_EDIT_MAX_REFERENCE_IMAGES 截断**之前**：重复项不占名额，
  不会挤掉排在后面的不同参考图（88870：12 张里 6 张重复，先截断得到 10 张、
  其中 4 张重复）；
- 不同图片仍受张数上限约束。

调用方式与 tests/api/test_script_writer_video_extract.py 一致：直接 import server，
经 __wrapped__ 跳过登录鉴权装饰器调用端点协程，DB / 算力 / 驱动全部打桩。
"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import server
from config.constant import IMAGE_EDIT_MAX_REFERENCE_IMAGES, TaskCategory

HOST = "http://ailive.perseids.cn"


def _run_image_edit(ref_image_urls):
    """提交一次 image_edit，返回 (响应体, AIToolsModel.create 收到的关键字参数)。"""
    task_config = SimpleNamespace(
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.IMAGE_EDIT],
        get_computing_power=lambda **kwargs: 1,
    )
    created = {}

    def _capture_create(**kwargs):
        created.update(kwargs)
        return 88870

    with patch.object(server.UnifiedConfigRegistry, "get_by_id", return_value=task_config), \
         patch.object(server, "_generation_snapshot_extra_config", return_value={}), \
         patch.object(server, "build_image_task_billing_context", return_value={}), \
         patch("task.visual_drivers.driver_factory.VideoDriverFactory"
               ".get_implementation_for_user", return_value=None), \
         patch.object(server, "CHECK_AUTH_TOKEN", False), \
         patch.object(server.AIToolsModel, "create", side_effect=_capture_create), \
         patch.object(server.TasksModel, "create", return_value=None), \
         patch("task.pipeline_processor.PipelineProcessor"
               ".attach_param_prepare_if_needed", return_value=None):
        # __wrapped__ 跳过 require_permission 装饰器（登录鉴权不在本测试范围）
        resp = asyncio.run(
            server.image_edit.__wrapped__(
                request=SimpleNamespace(headers={}),
                image=None,
                prompt="去掉篮球",
                task_id=26,
                ratio="16:9",
                count=1,
                user_id=2564,
                auth_token=None,
                image_size="1K",
                ref_image_urls=ref_image_urls,
            )
        )
    return json.loads(resp.body), created


def test_duplicate_forms_of_same_image_are_submitted_once():
    ref = (
        f"{HOST}/upload/character/pic/a.png,"
        f"/upload/props/pic/b.png,"
        f"/upload/character/pic/a.png,"
        f"{HOST}/upload/props/pic/b.png"
    )
    body, created = _run_image_edit(ref)

    assert body["status"] == "submitted"
    assert body["image_urls"] == ["/upload/character/pic/a.png", "/upload/props/pic/b.png"]
    assert created["image_path"] == "/upload/character/pic/a.png,/upload/props/pic/b.png"


def test_dedupe_happens_before_cap_so_duplicates_do_not_take_slots():
    unique = [f"/upload/storyboard/first_frame/frame_{i}.png" for i in range(8)]
    # 12 个条目：前 6 张的绝对形态 + 前 4 张的相对形态 + 后 2 张（共 8 张不同的图）
    ref = ",".join(
        [f"{HOST}{url}" for url in unique[:6]] + unique[:4] + unique[6:]
    )
    body, created = _run_image_edit(ref)

    # 先截断再去重会只剩 6 张：后 2 张不同的参考图被重复项挤掉
    assert body["image_urls"] == unique
    assert created["image_path"] == ",".join(unique)


def test_cap_still_applies_to_distinct_images():
    many = [f"/upload/cache/2026-12-12/{i}.png" for i in range(IMAGE_EDIT_MAX_REFERENCE_IMAGES + 3)]
    body, _created = _run_image_edit(",".join(many))

    assert body["image_urls"] == many[:IMAGE_EDIT_MAX_REFERENCE_IMAGES]
