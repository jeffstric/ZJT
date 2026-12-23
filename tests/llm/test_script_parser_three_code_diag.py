"""效果模式拆分：three_scene_code 对账诊断日志与缺代码现场快照。

真机背景（2026-11-24 故事板18 分镜6/7/8）：某段 LLM 整段未输出 three_scene_code，
段校验报 three_code_missing 后被强制采用发布；事后提示词正文、原始响应、推理
过程均未落盘，漏写诱因无法判定。
"""
import asyncio
import importlib.util
import json
import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm import script_parser


# 3D 提示词资产已迁 enterprise 包：CI/社区检出没有商业包时整文件干净跳过
# （CI 的 unittest runner 对 pytest 风格用例只做导入检查，模块级导入失败
# 会被记成 loader ERROR——2026-12-07 CI 事故）。
_HAS_ENTERPRISE_SPATIAL = (
    importlib.util.find_spec("enterprise") is not None
    and importlib.util.find_spec("services.storyboard_spatial") is not None
)
if _HAS_ENTERPRISE_SPATIAL:
    from services.storyboard_spatial.glb_object_anchor import build_glb_anchor_clause
    from services.storyboard_spatial.split_prompts import (
        SPLIT_THREE_SCENE_CODE_REQUIREMENTS,
        THREE_SCENE_CODE_REQUIREMENTS,
    )

pytestmark = pytest.mark.skipif(
    not _HAS_ENTERPRISE_SPATIAL,
    reason="3D 对账诊断依赖商业包（enterprise），社区检出跳过",
)


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """对账日志走 3D 商业链路：注册真实 Provider 并放行许可证 gate。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )

TOKEN = "secret-token-must-not-be-logged"
# 相对 cwd：用例内 monkeypatch.chdir(tmp_path)，不会写到仓库真实日志目录
SNAPSHOT_DIR = Path("logs") / "script_parser" / "three_code_missing"
SUFFIXES = ("meta.json", "system_prompt.txt", "user_prompt.txt", "response.txt", "reasoning.txt")
REASONING = "先想一下两个人的站位再决定机位"
CODE = "makeActor('李卫国', 0, 0);\nsetCamera(0, 1.6, 3, 0, 1.2, 0, 45);"


def _shot(shot_id, code):
    shot = {
        "shot_id": shot_id,
        "shot_number": int(shot_id[1:]),
        "duration": 4.0,
        "location_id": "loc_001",
    }
    if code is not None:
        shot["three_scene_code"] = code
    return shot


def _three_segment(**overrides):
    context = {
        "task_id": 76,
        "segment_id": "seg_0002",
        "segment_index": 2,
        "total_segments": 3,
        "quality_mode": True,
        "enable_three_scene_code": True,
    }
    context.update(overrides)
    return context


def _run(monkeypatch, tmp_path, shots, *, segment_context=None, reasoning=REASONING,
         finish_reason="stop", retry_content=None, calls_out=None, locations=None):
    """假 LLM 客户端跑一遍解析并返回 (parsed, 首次调用 messages)。不读库、不调模型。

    retry_content：第 2 次及以后的 call_api 固定返回该内容（② 缺码定向重试用）；
    不传时所有调用都返回拆分响应（重试会因缺 codes 列表而 fail-open）。
    calls_out：传入列表则追加全部 call_api kwargs，供断言重试提示词。
    locations：拆分响应 locations 数组（缺码补写按它把 location_id 换成场景名）。
    """
    monkeypatch.chdir(tmp_path)
    if segment_context is None:
        segment_context = _three_segment()
    content = json.dumps(
        {
            "characters": [],
            "locations": list(locations or []),
            "props": [],
            "shot_groups": [{"group_id": "grp_001", "group_name": "撞见", "shots": shots}],
        },
        ensure_ascii=False,
    )
    calls = []

    class FakeClient:
        def call_api(self, **kwargs):
            calls.append(kwargs)
            body = retry_content if retry_content is not None and len(calls) > 1 else content
            message = SimpleNamespace(content=body)
            if reasoning is not None:
                message.reasoning_content = reasoning
            choice = SimpleNamespace(message=message, finish_reason=finish_reason)
            return SimpleNamespace(choices=[choice])

    async def _no_scene_images(*args, **kwargs):
        return []

    monkeypatch.setattr(script_parser, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    monkeypatch.setattr(script_parser, "load_scene_ref_images", _no_scene_images)
    parsed = asyncio.run(script_parser.parse_script_to_shots(
        script_content="李卫国站在更衣室里，王小胖推门进来。",
        model="fake-model",
        auth_token=TOKEN,
        segment_context=segment_context,
        strict_json=True,
    ))
    if calls_out is not None:
        calls_out.extend(calls)
    return parsed, calls[0]["messages"]


def _diag_records(caplog):
    return [r for r in caplog.records if "[split-three-diag]" in r.getMessage()]


def _flat_shots(parsed):
    return [shot for group in parsed["shot_groups"] for shot in group["shots"]]


def _suffix(name):
    return next(suffix for suffix in SUFFIXES if name.endswith("_" + suffix))


def _read_snapshot(suffix):
    paths = list(SNAPSHOT_DIR.glob(f"*_{suffix}"))
    assert len(paths) == 1, f"期望恰好一个 *_{suffix}，实际 {paths}"
    return paths[0].read_text(encoding="utf-8")


def test_three_code_requested_is_the_single_source_for_injection():
    # 三态判定同源（three_code_gate）：资产齐备 → requested
    from config.three_scene_constants import ThreeCodeGateConstants
    from services.storyboard_spatial.three_code_gate import three_code_gate

    assert three_code_gate({"quality_mode": True}) == ThreeCodeGateConstants.REQUESTED
    assert three_code_gate(
        {"quality_mode": True, "enable_three_scene_code": False}
    ) == ThreeCodeGateConstants.NOT_REQUESTED
    assert script_parser._three_code_requested({"quality_mode": True}) is True
    assert script_parser._three_code_requested({"quality_mode": True, "enable_three_scene_code": True}) is True
    assert script_parser._three_code_requested({"quality_mode": True, "enable_three_scene_code": False}) is False
    assert script_parser._three_code_requested({"quality_mode": False}) is False
    assert script_parser._three_code_requested({}) is False
    assert script_parser._three_code_requested(None) is False
    assert script_parser._three_code_requested("not-a-dict") is False


def test_missing_code_writes_snapshot_and_warns(monkeypatch, tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        parsed, messages = _run(monkeypatch, tmp_path, [_shot("s001", None), _shot("s002", CODE)])

    # 诊断不改解析结果：缺代码的镜原样保留，交给段校验裁决
    assert [shot["shot_id"] for shot in _flat_shots(parsed)] == ["s001", "s002"]
    assert "three_scene_code" not in _flat_shots(parsed)[0]

    summaries = [r for r in _diag_records(caplog) if r.getMessage().startswith("[split-three-diag] {")]
    warnings = [r for r in _diag_records(caplog) if "缺少 three_scene_code" in r.getMessage()]
    assert [r.levelno for r in summaries] == [logging.INFO]
    assert [r.levelno for r in warnings] == [logging.WARNING]

    meta = json.loads(summaries[0].getMessage().split("[split-three-diag] ", 1)[1])
    assert meta["task_id"] == 76
    assert meta["segment_id"] == "seg_0002"
    assert meta["missing_shots"] == ["s001"]
    assert [row["code_chars"] == 0 for row in meta["shots"]] == [True, False]
    # 提示词形态：3D 条款确实注入了，但它排在 user prompt 后段（块 ≥ 条款正文：
    # 相邻镜同侧轴线条款等附加资产按注入实况累计）
    assert meta["prompt"]["three_code_block_chars"] >= len(SPLIT_THREE_SCENE_CODE_REQUIREMENTS)
    assert meta["prompt"]["chars_from_three_block_to_end"] > len(SPLIT_THREE_SCENE_CODE_REQUIREMENTS)
    # 提示词事实：system prompt 仍不含该字段；JSON 输出示例已恢复注入
    # three_scene_code（2026-12-22 缺码修复，见 split_prompts._inject_three_code_example）
    assert meta["prompt"]["system_mentions_three_code"] is False
    assert meta["prompt"]["json_example_mentions_three_code"] is True
    assert meta["prompt"]["scene_image_count"] == 0
    assert meta["response"]["reasoning_chars"] == len(REASONING)
    assert meta["response"]["finish_reason"] == "stop"
    # 判定三态落进摘要：只有 requested 才会落缺码快照
    assert meta["three_code_gate"] == "requested"

    names = sorted(path.name for path in SNAPSHOT_DIR.iterdir())
    assert len(names) == 5
    assert all(name.startswith("task76_seg_0002_") for name in names)
    assert sorted(_suffix(name) for name in names) == sorted(SUFFIXES)

    # user prompt 与实际发给模型的文字一致（无 base64 图），且含 3D 条款
    assert isinstance(messages[1]["content"], str)
    assert _read_snapshot("user_prompt.txt") == messages[1]["content"]
    assert SPLIT_THREE_SCENE_CODE_REQUIREMENTS in _read_snapshot("user_prompt.txt")
    # 拆分注入的是拆分口径条款，不是 3D 生成任务真源
    assert THREE_SCENE_CODE_REQUIREMENTS not in _read_snapshot("user_prompt.txt")
    assert _read_snapshot("system_prompt.txt") == messages[0]["content"]
    assert meta["response"]["content_chars"] == len(_read_snapshot("response.txt"))
    assert json.loads(_read_snapshot("response.txt"))["shot_groups"][0]["shots"][0]["shot_id"] == "s001"
    assert json.loads(_read_snapshot("meta.json"))["missing_shots"] == ["s001"]
    assert _read_snapshot("reasoning.txt") == REASONING
    # 凭据不落盘
    assert all(TOKEN not in _read_snapshot(suffix) for suffix in SUFFIXES)


def test_complete_code_logs_summary_without_snapshot(monkeypatch, tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        _run(monkeypatch, tmp_path, [_shot("s001", CODE), _shot("s002", CODE)])

    records = _diag_records(caplog)
    assert [r.levelno for r in records] == [logging.INFO]
    meta = json.loads(records[0].getMessage().split("[split-three-diag] ", 1)[1])
    assert meta["missing_shots"] == []
    assert not SNAPSHOT_DIR.exists()


def test_non_3d_calls_stay_silent(monkeypatch, tmp_path, caplog):
    """非效果模式（或导演台关闭）本就不要求代码：缺字段不算事故，不记日志、不落盘。"""
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        _run(monkeypatch, tmp_path, [_shot("s001", None)], segment_context={"segment_id": "seg_0001"})
        _run(
            monkeypatch, tmp_path, [_shot("s001", None)],
            segment_context=_three_segment(enable_three_scene_code=False),
        )

    assert _diag_records(caplog) == []
    assert not SNAPSHOT_DIR.exists()


def test_asset_missing_is_not_reported_as_missing_code(monkeypatch, tmp_path, caplog):
    """商业资产缺失＝本次没要求该字段：不落缺码快照，只记一条明确告警。

    2026-12-22 前「资产取不到」与「模型自己漏写」在快照里完全一样（两个
    mentions 字段都是 false），事后无法区分。
    """
    from config.three_scene_constants import ThreeCodeGateConstants
    from services.storyboard_spatial import provider as spatial_provider_module

    class _PartialProvider:
        available = True

        def __getattr__(self, name):
            if name == ThreeCodeGateConstants.CLAUSE_ASSET:
                raise AttributeError(name)
            from services.storyboard_spatial.commercial_provider import (
                EnterpriseStoryboardSpatialProvider,
            )

            return getattr(EnterpriseStoryboardSpatialProvider(), name)

    monkeypatch.setattr(spatial_provider_module, "_provider", _PartialProvider())
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        _run(monkeypatch, tmp_path, [_shot("s001", None)])

    assert not SNAPSHOT_DIR.exists()
    warnings = [r for r in _diag_records(caplog) if "商业资产缺失" in r.getMessage()]
    assert len(warnings) == 1 and warnings[0].levelno == logging.WARNING


def test_empty_segment_is_not_treated_as_missing(monkeypatch, tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        _run(monkeypatch, tmp_path, [])

    assert [r.levelno for r in _diag_records(caplog)] == [logging.INFO]
    assert not SNAPSHOT_DIR.exists()


def test_malformed_context_fields_do_not_drop_summary(monkeypatch, tmp_path, caplog):
    """上下文字段形态异常时摘要照常输出（计数按 0），诊断自身出错不丢日志。"""
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        _run(
            monkeypatch, tmp_path, [_shot("s001", CODE)],
            segment_context=_three_segment(previous_tail_summary="not-a-list", location_worlds="oops"),
        )

    summaries = [r for r in _diag_records(caplog) if r.getMessage().startswith("[split-three-diag] {")]
    assert len(summaries) == 1
    meta = json.loads(summaries[0].getMessage().split("[split-three-diag] ", 1)[1])
    assert meta["prompt"]["tail_shot_count"] == 0
    assert meta["prompt"]["location_worlds"] == []


def test_response_without_reasoning_attribute_is_tolerated(monkeypatch, tmp_path):
    """客户端 Response 缺 reasoning_content/finish_reason 字段时按空值处理，不报错。"""
    parsed, _messages = _run(monkeypatch, tmp_path, [_shot("s001", None)], reasoning=None, finish_reason=None)

    assert [shot["shot_id"] for shot in _flat_shots(parsed)] == ["s001"]
    names = sorted(path.name for path in SNAPSHOT_DIR.iterdir())
    assert len(names) == 4
    # 无推理内容时不产生 reasoning.txt
    assert sorted(_suffix(name) for name in names) == [
        "meta.json", "response.txt", "system_prompt.txt", "user_prompt.txt",
    ]


def test_snapshot_failure_does_not_break_parse(monkeypatch, tmp_path, caplog):
    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(script_parser, "_write_three_code_snapshot", _boom)
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        parsed, _messages = _run(monkeypatch, tmp_path, [_shot("s001", None)])

    assert [shot["shot_id"] for shot in _flat_shots(parsed)] == ["s001"]
    # 形态摘要已打出（快照之前），快照失败只告警
    assert any(r.getMessage().startswith("[split-three-diag] {") for r in _diag_records(caplog))
    failures = [r for r in _diag_records(caplog) if "诊断日志失败" in r.getMessage()]
    assert len(failures) == 1 and failures[0].levelno == logging.WARNING


def test_snapshot_io_runs_off_event_loop(monkeypatch, tmp_path):
    main_thread_id = threading.get_ident()
    worker_thread_ids = []
    original = script_parser._write_three_code_snapshot

    def tracking(*args, **kwargs):
        worker_thread_ids.append(threading.get_ident())
        return original(*args, **kwargs)

    monkeypatch.setattr(script_parser, "_write_three_code_snapshot", tracking)
    _run(monkeypatch, tmp_path, [_shot("s001", None)])

    assert worker_thread_ids
    assert all(thread_id != main_thread_id for thread_id in worker_thread_ids)


def test_snapshot_truncates_oversized_file_and_keeps_lf(tmp_path):
    from config.three_scene_constants import ThreeCodeDiagConstants

    limit = ThreeCodeDiagConstants.SNAPSHOT_MAX_CHARS
    directory = tmp_path / "snap"
    returned = script_parser._write_three_code_snapshot(
        directory, "task1_seg_0001_x", {"reasoning.txt": "x" * (limit + 10), "response.txt": "{}"},
    )

    assert returned == str(directory)
    truncated = (directory / "task1_seg_0001_x_reasoning.txt").read_bytes()
    assert truncated.startswith(b"x" * limit)
    assert "已截断".encode("utf-8") in truncated
    assert b"\r\n" not in truncated
    assert (directory / "task1_seg_0001_x_response.txt").read_bytes() == b"{}"


# ---- ② 解析处单镜定向重试（_retry_missing_three_codes，双保险②）----
#
# 真机背景（2026-12-18 故事板11 分镜2）：段内 LLM 响应里该镜整个缺失
# three_scene_code 键（同段其余镜正常），链路只记诊断快照不补救 →
# 前端常驻缺码横幅。这里在解析收尾对缺代码镜追加一次定向生成。

def test_retry_fills_missing_three_code_and_suppresses_snapshot(monkeypatch, tmp_path, caplog):
    retry_content = json.dumps(
        {"codes": [{"shot_id": "s001", "three_scene_code": CODE}]},
        ensure_ascii=False,
    )
    calls: list = []
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        parsed, _messages = _run(
            monkeypatch, tmp_path, [_shot("s001", None), _shot("s002", CODE)],
            retry_content=retry_content, calls_out=calls,
            locations=[{"id": "loc_001", "name": "更衣室"}],
        )

    shots = _flat_shots(parsed)
    assert shots[0]["three_scene_code"] == CODE
    # 补写成功 → 对账缺码为空，不再落现场快照
    assert not SNAPSHOT_DIR.exists()
    summaries = [r for r in _diag_records(caplog) if r.getMessage().startswith("[split-three-diag] {")]
    assert len(summaries) == 1
    meta = json.loads(summaries[0].getMessage().split("[split-three-diag] ", 1)[1])
    assert meta["missing_shots"] == []
    # 拆分调用 1 次 + 定向重试 1 次；重试提示词带 3D 条款与缺代码镜信息
    # （合并 develop 2026-12-22 缺码根因修复后，three_code_block 注入的是拆分口径
    # 条款 SPLIT_THREE_SCENE_CODE_REQUIREMENTS，不再是 3D 生成任务真源）
    assert len(calls) == 2
    retry_prompt = calls[1]["messages"][1]["content"]
    assert SPLIT_THREE_SCENE_CODE_REQUIREMENTS in retry_prompt
    assert "s001" in retry_prompt
    assert "three_scene_code" in retry_prompt
    # 补写明细只带内部 location_id 时模型得自己猜场景（2026-12-20 画布工作流 14：
    # 补写出的 15 镜全部靠猜）→ 同时给场景名
    assert "location_id=loc_001 location_name=更衣室 " in retry_prompt


# ---- 参照物锚定条款（glb_object_anchor，2026-12-20 画布工作流 14「点名了卷帘门
# 却站反」）：场景带空间元数据时，拆分主调用与缺码补写共用的 3D 条款里要求模型
# 在角色调用 options 里用 near 点名站位参照物，服务端据此校验/吸附。----

GLB_ENTRY = {
    "id": "loc_001",
    "name": "更衣室",
    "glb_url": "/assets/scenes/locker.glb",
    "spatial": {
        "room": {"width": 5.02, "depth": 4.5, "height": 3.2},
        "objects": [{"name": "顶部卷帘门", "position": [0.0, 1.25, -2.17],
                     "size": [3.0, 2.5, 0.16], "rotation_y": 0}],
    },
}


def test_main_call_prompt_carries_anchor_clause_when_glb_scene_has_spatial_meta(monkeypatch, tmp_path):
    parsed, messages = _run(
        monkeypatch, tmp_path, [_shot("s001", CODE)],
        segment_context=_three_segment(env_glbs=[GLB_ENTRY]),
    )

    user_prompt = messages[1]["content"]
    assert "【现成 3D 环境（GLB）清单" in user_prompt
    assert build_glb_anchor_clause() in user_prompt
    # 条款紧跟在空间元数据小节之后
    assert user_prompt.index("顶部卷帘门") < user_prompt.index(build_glb_anchor_clause())


def test_main_call_prompt_without_spatial_meta_has_no_anchor_clause(monkeypatch, tmp_path):
    parsed, messages = _run(
        monkeypatch, tmp_path, [_shot("s001", CODE)],
        segment_context=_three_segment(env_glbs=[{k: v for k, v in GLB_ENTRY.items() if k != "spatial"}]),
    )

    user_prompt = messages[1]["content"]
    assert "【现成 3D 环境（GLB）清单" in user_prompt
    # 3D 条款的 API 说明行会提到 near（「见下方条款」），这里只断言条款正文没注入
    assert build_glb_anchor_clause() not in user_prompt


def test_retry_prompt_carries_anchor_clause_too(monkeypatch, tmp_path):
    retry_content = json.dumps(
        {"codes": [{"shot_id": "s001", "three_scene_code": CODE}]}, ensure_ascii=False)
    calls: list = []

    _run(
        monkeypatch, tmp_path, [_shot("s001", None), _shot("s002", CODE)],
        segment_context=_three_segment(env_glbs=[GLB_ENTRY]),
        retry_content=retry_content, calls_out=calls,
    )

    assert len(calls) == 2
    assert build_glb_anchor_clause() in calls[1]["messages"][1]["content"]


def test_retry_rejects_code_without_setcamera(monkeypatch, tmp_path):
    """重试响应缺 setCamera（坏镜）：不采纳，仍走快照诊断 + 发布后兜底①。"""
    retry_content = json.dumps(
        {"codes": [{"shot_id": "s001", "three_scene_code": "makeActor('李卫国', 0, 0);"}]},
        ensure_ascii=False,
    )
    parsed, _messages = _run(monkeypatch, tmp_path, [_shot("s001", None)], retry_content=retry_content)

    assert "three_scene_code" not in _flat_shots(parsed)[0]
    assert SNAPSHOT_DIR.exists()


def test_retry_garbage_response_is_fail_open(monkeypatch, tmp_path, caplog):
    """重试响应不是 JSON：只告警，解析结果原样保留（缺码走快照+兜底①）。"""
    with caplog.at_level(logging.INFO, logger="llm.script_parser"):
        parsed, _messages = _run(
            monkeypatch, tmp_path, [_shot("s001", None)],
            retry_content="抱歉，我无法生成代码。",
        )

    assert "three_scene_code" not in _flat_shots(parsed)[0]
    assert SNAPSHOT_DIR.exists()
    retries = [r for r in caplog.records if "[split-three-retry]" in r.getMessage()]
    assert any(r.levelno == logging.WARNING and "补写失败" in r.getMessage() for r in retries)


def test_retry_skipped_when_async_3d_pipeline_enabled(monkeypatch, tmp_path):
    """异步 3D 管线开启时代码由 spatial_3d_task 全量负责，解析处不重复重试。

    合并 develop_f1399 判定同源后：异步接管时 three_code_gate 返回 NOT_REQUESTED，
    缺码诊断整条不执行（此前「只换条款不参与判定」会每次误报缺码并落快照），
    所以本镜既不重试也不落快照。
    """
    from config.constant import SpatialPromptConstants

    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", True)
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_3D_ASYNC_ENABLED", True)
    calls: list = []
    parsed, _messages = _run(
        monkeypatch, tmp_path, [_shot("s001", None)], calls_out=calls,
    )

    assert len(calls) == 1  # 只有拆分调用，无定向重试
    assert "three_scene_code" not in _flat_shots(parsed)[0]
    assert not SNAPSHOT_DIR.exists()  # 判定为 NOT_REQUESTED，不诊断缺码
