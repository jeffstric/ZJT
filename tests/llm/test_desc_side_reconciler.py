"""描述方位校对（LLM 语义级）测试。

第一版词表方案（硬编码方位短语正则）被否决——枚举不完备。本套测试针对
LLM 校对器：确定性投影打包、字素预筛、JSON 解析应用、fail-open，以及
生成侧提示词规则（THREE_SCENE_CODE_REQUIREMENTS 第 11 条）的静态断言。
LLM 判断本身不可单测，真机验证走真实拆分。
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from services.storyboard_spatial.desc_side_reconciler import (
    _collect_desc_shots,
    reconcile_desc_sides,
)
from services.storyboard_spatial.split_prompts import THREE_SCENE_CODE_REQUIREMENTS

# ===== 真实数据 fixture（scene 344，几何与真机一致）=====

SHOT_344_CODE = """startScene('霍格沃茨礼堂外长走廊');
makeStage('走廊地面', 4.2, 30, 0, 3, {h: 0.04, color: 0x4a423a});
makeActor('埃文', -1.2, 0, {facing: 180, pose: 0.62});
makeProp('南瓜灯', -1.2, -0.42, {id: 'prop_001', y: 0.45});
setCamera(0.9, 1.8, -6.5, -0.6, 1.0, 8.0, 55);"""

SHOT_344_DESC = (
    "远景：夜色中的哥特石砌长走廊沿纵深向画面右上方收束，暗褐色的暗部占画面"
    "大半。画面左下前景的石阶角落，【【埃文】】蹲踞在石阶边缘，右手握着魔杖。"
)


def _make_parsed(code=SHOT_344_CODE, desc=SHOT_344_DESC):
    return {
        "characters": [{"id": "char_1", "name": "埃文"}],
        "shot_groups": [
            {
                "group_id": "g1",
                "shots": [
                    {
                        "shot_number": 1,
                        "shot_id": "s1",
                        "three_scene_code": code,
                        "opening_frame_description": desc,
                        "scene_detail": "",
                        "characters_present": ["char_1"],
                    }
                ],
            }
        ],
    }


def _mock_llm(monkeypatch, content):
    """monkeypatch 校对器的 LLM 客户端，记录调用并返回固定内容。"""
    calls = []

    class FakeClient:
        def call_api(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
            )

    import services.storyboard_spatial.desc_side_reconciler as mod
    monkeypatch.setattr(mod, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    return calls


def test_collect_shots_packs_directive_and_keeps_chain():
    parsed = _make_parsed()
    items = _collect_desc_shots(parsed, None)
    assert len(items) == 1
    it = items[0]
    assert it["shot_number"] == "1"
    # 投影事实由确定性链重放生成：远景 14.6m 机位下埃文的横向偏移在
    # 归一化画面坐标上视觉居中（旧世界米数尺把 0.5m 级偏移判成右侧）
    assert "埃文位于画面中央" in it["directive"]
    assert "画面左下前景" in it["desc"]


def test_collect_shots_projects_stored_camera():
    """collect 投影 = 落库机位投影。守卫会改写的怼头顶机位，校对仍报原距离。"""
    import math
    from services.storyboard_spatial.three_framing import parse_three_code
    from services.storyboard_spatial.three_framing_repair import repair_framing_sequence

    code = (
        "startScene('走廊');\n"
        "makeActor('德拉科莉亚·马尔福', 0, 0, {facing: 0, pose: 1});\n"
        "setCamera(0.55, 1.62, 0.95, 0, 1.66, 0, 30);"
    )
    desc = "近景，画面左侧【【德拉科莉亚·马尔福】】看向镜头。"
    aspect = 9.0 / 16.0
    framing = repair_framing_sequence(
        [{
            "code": code,
            "shot_type": "近景",
            "in_frame_names": ["德拉科莉亚·马尔福"],
            "shot_ref": "1",
        }],
        aspect=aspect,
    )
    assert framing[0]["changed"] is True

    def _dist_text(scene_code):
        cam = parse_three_code(scene_code)["camera"]
        dist = math.dist(tuple(cam["eye"]), tuple(cam["target"]))
        return f"机位距焦点约 {dist:.1f} 米"

    stored_text = _dist_text(code)
    repaired_text = _dist_text(framing[0]["code"])
    assert stored_text != repaired_text
    items = _collect_desc_shots(_make_parsed(code=code, desc=desc), None, aspect=aspect)
    assert len(items) == 1
    assert stored_text in items[0]["directive"]
    assert repaired_text not in items[0]["directive"]


def test_collect_shots_routes_mentioned_but_offscreen_shot():
    """描述无方位词、全员提及，但机位只框住一人 → 投影级预筛命中（真机
    2026-11-18 第1集分镜1：三人中景、竖屏机位只框住王小胖，旧预筛整镜
    跳过，「画他」与「不要画」同时进生图提示词）。"""
    parsed = _make_parsed(
        code=(
            "startScene('凌云大厦大堂');\n"
            "makeActor('李卫国', -1.5, 0, {facing: 60, pose: 1});\n"
            "makeActor('赵志高', 1.5, 1.5, {facing: -120, pose: 1});\n"
            "makeActor('王小胖', 1.5, -1.2, {facing: -60, pose: 1});\n"
            "setCamera(0.05, 1.6, 4.07, 0.5, 1.1, 0.1, 45);"
        ),
        desc=(
            "中景：清晨大堂，【【李卫国】】握着扫帚扫地，【【赵志高】】叉腰大声"
            "呵斥，【【王小胖】】站在稍远处紧张旁观。"
        ),
    )
    parsed["characters"] = [
        {"id": "char_1", "name": "李卫国"},
        {"id": "char_2", "name": "赵志高"},
        {"id": "char_3", "name": "王小胖"},
    ]
    items = _collect_desc_shots(parsed, None, aspect=9.0 / 16.0)
    assert len(items) == 1
    assert "李卫国位于画面外" in items[0]["directive"]
    assert "赵志高位于画面外" in items[0]["directive"]
    # 主体警告照常生成：描述主体李卫国出画 → 要求替换为画面内的王小胖
    assert items[0]["in_frame_names"] == ["王小胖"]
    assert "描述主体「李卫国」不在画面内" in (items[0]["subject_warning"] or "")


def test_collect_shots_offscreen_route_needs_aspect():
    """未传画幅时投影只做相机后方判定（安全退化）：横向出画检不出，
    该镜退回跳过——与校对器既有退化语义一致。"""
    parsed = _make_parsed(
        code=(
            "startScene('凌云大厦大堂');\n"
            "makeActor('李卫国', -1.5, 0, {facing: 60, pose: 1});\n"
            "makeActor('赵志高', 1.5, 1.5, {facing: -120, pose: 1});\n"
            "makeActor('王小胖', 1.5, -1.2, {facing: -60, pose: 1});\n"
            "setCamera(0.05, 1.6, 4.07, 0.5, 1.1, 0.1, 45);"
        ),
        desc=(
            "中景：清晨大堂，【【李卫国】】握着扫帚扫地，【【赵志高】】叉腰大声"
            "呵斥，【【王小胖】】站在稍远处紧张旁观。"
        ),
    )
    items = _collect_desc_shots(parsed, None)
    assert items == []


def test_collect_shots_skips_desc_without_side_glyph():
    """描述无「左/右」二字素时预筛跳过（不进 LLM 候选），链状态仍推进。"""
    parsed = _make_parsed(desc="远景：夜色中的走廊，埃文蹲踞在石阶边缘。")
    items = _collect_desc_shots(parsed, None)
    assert items == []


def test_collect_shots_advances_chain_for_skipped_shots():
    """预筛跳过的镜仍推进代码链（后续镜投影依赖前镜状态）。"""
    parsed = _make_parsed()
    parsed["shot_groups"][0]["shots"].append({
        "shot_number": 2,
        "shot_id": "s2",
        "three_scene_code": "moveActor('埃文', 1.2, 0);\nsetCamera(-2.5, 1.2, -1.0, 1.2, 1.0, 0.0, 40);",
        "opening_frame_description": "画面左下前景，【【埃文】】走向走廊深处。",
        "scene_detail": "",
        "characters_present": ["char_1"],
    })
    items = _collect_desc_shots(parsed, None)
    assert len(items) == 2
    # 第二镜机位看东、埃文走位到东侧 —— 投影事实必须基于链推进后的站位
    assert "埃文位于画面左侧" in items[1]["directive"] or "埃文位于画面中央" in items[1]["directive"]


def test_reconcile_applies_llm_fix(monkeypatch):
    """LLM 返回改写 JSON → 就地更新 shot 的两个字段。"""
    parsed = _make_parsed()
    fixed_desc = SHOT_344_DESC.replace("画面左下前景", "画面右下前景")
    payload = {
        "fixed": {
            "1": {
                "opening_frame_description": fixed_desc,
                "scene_detail": "",
            }
        },
        "unchanged": [],
    }
    calls = _mock_llm(monkeypatch, json.dumps(payload, ensure_ascii=False))
    applied = _run(parsed)
    assert applied == 1
    assert "画面右下前景" in parsed["shot_groups"][0]["shots"][0]["opening_frame_description"]
    # 调用参数透传：消息里含投影事实与描述
    assert len(calls) == 1
    user_content = calls[0]["messages"][1]["content"]
    assert "埃文位于画面中央" in user_content
    assert "画面左下前景" in user_content


def _run(parsed, **kwargs):
    import asyncio

    return asyncio.run(
        reconcile_desc_sides(
            parsed,
            seed_chain_code=None,
            model="deepseek-v4-flash",
            auth_token="tok",
            **kwargs,
        )
    )


def test_reconcile_restores_single_bracket_character_tokens(monkeypatch):
    """方位校对把【【角色】】收成单层【角色】时，落库前收回两层，且不把【扫帚】收成角色。"""
    parsed = _make_parsed()
    fixed_desc = SHOT_344_DESC.replace("【【埃文】】", "【埃文】").replace(
        "右手握着魔杖", "右手握着【扫帚】"
    )
    payload = {
        "fixed": {
            "1": {
                "opening_frame_description": fixed_desc,
                "scene_detail": "【埃文】站起身。",
            }
        },
        "unchanged": [],
    }
    _mock_llm(monkeypatch, json.dumps(payload, ensure_ascii=False))
    applied = _run(parsed)
    assert applied == 1
    opening = parsed["shot_groups"][0]["shots"][0]["opening_frame_description"]
    detail = parsed["shot_groups"][0]["shots"][0]["scene_detail"]
    assert "【【埃文】】" in opening
    assert "【埃文】" not in opening.replace("【【埃文】】", "")
    assert "【扫帚】" in opening
    assert "【【扫帚】】" not in opening
    assert detail == "【【埃文】】站起身。"


def test_reconcile_fail_open_on_bad_json(monkeypatch):
    """LLM 返回坏 JSON → fail-open，parsed 保持原样。"""
    parsed = _make_parsed()
    _mock_llm(monkeypatch, "这不是 JSON")
    applied = _run(parsed)
    assert applied == 0
    assert "画面左下前景" in parsed["shot_groups"][0]["shots"][0]["opening_frame_description"]


def test_reconcile_fail_open_on_llm_error(monkeypatch):
    """LLM 调用抛异常 → fail-open。"""
    parsed = _make_parsed()

    class BrokenClient:
        def call_api(self, **kwargs):
            raise RuntimeError("upstream 5xx")

    import services.storyboard_spatial.desc_side_reconciler as mod
    monkeypatch.setattr(mod, "get_llm_client", lambda model, vendor_id=None: BrokenClient())
    applied = _run(parsed)
    assert applied == 0
    assert "画面左下前景" in parsed["shot_groups"][0]["shots"][0]["opening_frame_description"]


def test_reconcile_skips_llm_when_no_candidates(monkeypatch):
    """描述无左右字素 → 不发起 LLM 调用。"""
    parsed = _make_parsed(desc="远景：夜色中的走廊，埃文蹲踞在石阶边缘。")
    calls = _mock_llm(monkeypatch, "{}")
    applied = _run(parsed)
    assert applied == 0
    assert calls == []


def test_prompt_rule_bans_desc_side_words():
    """生成侧根治规则：THREE_SCENE_CODE_REQUIREMENTS 禁写画面方位（静态防漂移）。"""
    assert "画面描述禁写画面方位" in THREE_SCENE_CODE_REQUIREMENTS
    assert "opening_frame_description" in THREE_SCENE_CODE_REQUIREMENTS
    # 规则说明方位由机位决定 + 兜底存在
    assert "构图指令" in THREE_SCENE_CODE_REQUIREMENTS


def test_empty_scene_directive_covers_props_only():
    """纯环境镜（无 makeActor）也要输出构图指令——道具布局是空镜有效信号。

    真机案例：礼堂远景镜（377）无 makeActor，修复前 build_composition_directive
    返回 None，整条构图指令丢失。
    """
    from services.storyboard_spatial.three_composition import build_composition_directive
    code = """startScene('霍格沃茨礼堂');
makeStage('长桌', 8.0, 1.5, 0, 4.0, {h: 1.0});
makeProp('南瓜灯', 1.5, 4.2, {id: 'prop_001', y: 0.4});
setCamera(0.0, 1.6, -8.0, 0.0, 1.0, 0.0, 50);"""
    from services.storyboard_spatial.three_composition import (
        replay_actor_chain,
        replay_prop_chain,
    )
    from services.storyboard_spatial.three_framing import parse_three_code
    actors = replay_actor_chain([code])
    props = replay_prop_chain([code])
    camera = parse_three_code(code)["camera"]
    assert actors == {}
    directive = build_composition_directive(camera, actors, props)
    assert directive is not None
    assert "南瓜灯位于画面" in directive
    # 机位与道具都没有时仍返回 None
    assert build_composition_directive(camera, {}, None) is None


def test_screen_side_offscreen_back():
    """机位正后方的实体报「相机后方」——真机案例镜388：哈利 (0,-4) 出画，
    旧版横向五档误报「画面中央」，描述「画面右侧，哈利仍站在门口」漏改。"""
    from services.storyboard_spatial.three_composition import (
        build_directive_for_scene,
        screen_side,
    )
    from services.storyboard_spatial.three_framing_repair import _camera_basis
    # 镜388 机位：焦点对准德拉科莉亚 (0,0)，机位在南侧门口方向
    code = "moveActor('德拉科莉亚·马尔福', 0, 0, {facing: 0});\nmoveActor('哈利·波特', 0, -4, {facing: 0});\nsetCamera(0, 1.5, -2.0, 0, 1.2, 0, 50);"
    from services.storyboard_spatial.three_framing import parse_three_code
    camera = parse_three_code(code)["camera"]
    basis = _camera_basis(tuple(camera["eye"]), tuple(camera["target"]))
    # 哈利 (0,-4) 在机位 (0,1.5,-2) 后方 2m
    assert screen_side(basis, tuple(camera["eye"]), (0.0, -4.0)) == "相机后方"
    directive, _, _ = build_directive_for_scene(code, [])
    assert "哈利·波特位于相机后方、不在画面内" in directive


def test_framing_guard_repairs_headonly_camera():
    """取景守卫恢复验证：怼头顶机位（焦点 1.66/FOV30/距离 1.1）被修为
    焦点对准脸高并后退——第2集镜390/392 连续两镜的「怼后脑」形态。"""
    from services.storyboard_spatial.three_framing import parse_three_code
    from services.storyboard_spatial.three_framing_repair import repair_code_sequence, repair_framing_sequence
    import re
    code = (
        "moveActor('德拉科莉亚·马尔福', 0, 0, {facing: 0, pose: 1});\n"
        "moveActor('哈利·波特', 0, -1.2, {facing: 0, pose: 1});\n"
        "setCamera(0.55, 1.62, 0.95, 0, 1.66, 0, 30);"
    )
    items = [{"code": code, "shot_type": "近景",
              "in_frame_names": ["德拉科莉亚·马尔福"], "shot_ref": "s14"}]
    collision = repair_code_sequence(items)
    framing = repair_framing_sequence(
        [{"code": collision[0]["code"], "shot_type": "近景",
          "in_frame_names": ["德拉科莉亚·马尔福"], "shot_ref": "s14"}]
    )
    assert framing[0]["changed"] is True
    m = re.search(r"setCamera\(([^)]+)\)", framing[0]["code"])
    eye_y = float(m.group(1).split(",")[1])
    target_y = float(m.group(1).split(",")[4])
    assert abs(target_y - 1.5) < 0.1   # 焦点高度对准近景区间中心（脸高）
    codes = [d["code"] for d in framing[0]["diagnostics"]]
    assert "framing_repaired" in codes


def test_framing_guard_skips_without_in_frame_names():
    """无必须入画角色（characters_present 缺失且无【【名】】）→ fail-open 跳过。"""
    from services.storyboard_spatial.three_framing import parse_three_code
    from services.storyboard_spatial.three_framing_repair import repair_code_sequence, repair_framing_sequence
    code = "setCamera(0.55, 1.62, 0.95, 0, 1.66, 0, 30);"
    items = [{"code": code, "shot_type": "近景", "in_frame_names": [], "shot_ref": "s"}]
    collision = repair_code_sequence(items)
    framing = repair_framing_sequence(
        [{"code": collision[0]["code"], "shot_type": "近景",
          "in_frame_names": [], "shot_ref": "s"}]
    )
    assert framing[0]["changed"] is False


def test_screen_side_honours_real_fov_for_lateral_offscreen():
    """横向出画判定用机位真实 FOV/画幅（tan_h 参数化），不是拍脑袋常量。

    横向 0.3m 在前方 1m 处 ≈ 16.7°：FOV30 竖屏（水平半角 ≈ 8.6°）下出画，
    FOV50（水平半角 ≈ 25°）下在画面中央——同一位置随真实视场变化。
    不传 tan_h 时只做相机后方判定（宁缺勿错，不猜）。
    """
    from services.storyboard_spatial.three_composition import (
        screen_side,
        tan_h_from,
    )
    from services.storyboard_spatial.three_framing_repair import _camera_basis
    eye = (0.0, 1.5, -1.0)
    target = (0.0, 1.2, 1.0)
    basis = _camera_basis(eye, target)
    pos = (0.3, 0.0)
    tan_h_narrow = tan_h_from(30, 0.5625)   # ≈ 0.15（水平半角 ≈ 8.6°）
    tan_h_wide = tan_h_from(50, 1.0)        # ≈ 0.47（水平半角 ≈ 25°）
    assert tan_h_narrow is not None and tan_h_narrow < 0.2
    # 无实测网格可见性时按实体中心投影：窄视场下中心已出画，不再用
    # 固定人宽猜「可能露边」；远超边界同样画面外。
    assert screen_side(basis, eye, pos, tan_h=tan_h_narrow) == "画面外"
    assert screen_side(basis, eye, (-2.0, 0.0), tan_h=tan_h_narrow) == "画面外"
    # 宽视场下同一位置留在画面内（档位随真实视场变化）
    assert screen_side(basis, eye, pos, tan_h=tan_h_wide) in (
        "画面左侧", "画面中偏左", "画面中央", "画面中偏右", "画面右侧",
    )
    # 不传 tan_h：按绝对角度近似（0.3≈17°）分级，仍返回画面内五档
    assert screen_side(basis, eye, pos) in (
        "画面左侧", "画面中偏左", "画面中央", "画面中偏右", "画面右侧",
    )




def test_framing_guard_pose_aware_band():
    """蹲姿 band 按 pose 缩放：焦点修正到蹲姿脸高（≈0.93），不再用站姿尺子。

    人偶渲染不动（GLB 骨骼真蹲保持），只缩放守卫检查区间——用户拍板的边界。
    """
    from services.storyboard_spatial.three_framing import parse_three_code
    from services.storyboard_spatial.three_framing_repair import repair_code_sequence, repair_framing_sequence
    import re
    code = (
        "moveActor('德拉科莉亚·马尔福', 0, 0, {facing: 0, pose: 0.62});\n"
        "moveActor('哈利·波特', 0, -1.2, {facing: 0, pose: 1});\n"
        "setCamera(0.55, 1.62, 0.95, 0, 1.66, 0, 30);"
    )
    items = [{"code": code, "shot_type": "近景",
              "in_frame_names": ["德拉科莉亚·马尔福"], "shot_ref": "s14"}]
    collision = repair_code_sequence(items)
    framing = repair_framing_sequence(
        [{"code": collision[0]["code"], "shot_type": "近景",
          "in_frame_names": ["德拉科莉亚·马尔福"], "shot_ref": "s14"}]
    )
    assert framing[0]["changed"] is True
    m = re.search(r"setCamera\(([^)]+)\)", framing[0]["code"])
    target_y = float(m.group(1).split(",")[4])
    # 缩放 band 中心 (1.35+1.8)/2*0.62 ≈ 0.98 —— 蹲姿脸高区间
    assert 0.85 <= target_y <= 1.05



def test_reconcile_payload_lists_all_actors(monkeypatch):
    """payload 的投影事实列出全部在场角色（3D 唯一标准，不过滤）。"""
    import json as _json
    captured = {}

    class FakeClient:
        def call_api(self, **kwargs):
            captured['messages'] = kwargs['messages']
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=_json.dumps({"fixed": {}, "unchanged": []}))
            )])

    import services.storyboard_spatial.desc_side_reconciler as mod
    monkeypatch.setattr(mod, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    _run(_make_parsed())
    user_content = captured['messages'][1]['content']
    # 投影事实含全部在场角色（埃文），无论描述是否提及
    assert '埃文' in user_content


def test_reconcile_captures_payload_with_all_actors(monkeypatch):
    """payload 的投影事实列出全部在场角色（3D 唯一标准，不过滤），
    LLM 据此补齐描述缺席的角色。"""
    import json as _json
    captured = {}

    class FakeClient:
        def call_api(self, **kwargs):
            captured['messages'] = kwargs['messages']
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=_json.dumps({"fixed": {}, "unchanged": []}))
            )])

    import services.storyboard_spatial.desc_side_reconciler as mod
    monkeypatch.setattr(mod, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    applied = _run(_make_parsed())
    assert applied == 0
    user_content = captured['messages'][1]['content']
    assert '埃文' in user_content              # 投影事实含全部在场角色
    assert '画面左' in user_content or '画面右' in user_content


def test_reconcile_applies_missing_actor_fix(monkeypatch):
    """LLM 补齐缺席角色（弱化方式）→ 改写落库。"""
    import json as _json
    parsed = _make_parsed()
    fixed_desc = SHOT_344_DESC.replace(
        "【【埃文】】蹲踞在石阶边缘",
        "画面边缘站着【【李卫国】】；【【埃文】】蹲踞在石阶边缘",
    )
    _mock_llm(monkeypatch, _json.dumps({
        "fixed": {"1": {"opening_frame_description": fixed_desc, "scene_detail": ""}},
        "unchanged": [],
    }, ensure_ascii=False))
    applied = _run(parsed)
    assert applied == 1
    assert "画面边缘站着【【李卫国】】" in parsed["shot_groups"][0]["shots"][0]["opening_frame_description"]


def test_replay_actor_colors_follows_palette():
    """人偶颜色重放：makeActor 递增消耗色号（蓝橙绿紫黄），startScene 重置，
    moveActor 不消耗。修复前 BUG：moveActor 也被当 makeActor 递增。"""
    from services.storyboard_spatial.three_collision import (
        parse_actor_poses,
        replay_actor_colors,
    )
    codes = [
        "startScene('大堂');\n"
        "makeActor('李卫国', -2, 2, {facing: 79});\n"   # idx0 → 蓝
        "makeActor('赵志高', 0.5, 2.5, {facing: -101});\n"  # idx1 → 橙
        "makeActor('王小胖', -1.0, 1.5, {facing: 56});",  # idx2 → 绿
        "moveActor('李卫国', -2.0, 2.0, {facing: 79});",  # 不消耗色号
    ]
    colors = replay_actor_colors(codes)
    assert colors == {"李卫国": "蓝色", "赵志高": "橙色", "王小胖": "绿色"}
    # startScene 重置：新序列首个 makeActor 回到蓝
    codes2 = [
        codes[0],
        "startScene('更衣室');\nmakeActor('李卫国', 0.2, -0.65, {facing: 0});\n"  # idx0 → 蓝
        "makeActor('王小胖', 2.1, 1.0, {facing: 55});",  # idx1 → 橙
    ]
    colors2 = replay_actor_colors(codes2)
    assert colors2 == {"李卫国": "蓝色", "王小胖": "橙色"}


def test_replay_actor_colors_implicit_move_actor_create():
    """moveActor 隐式创建（前端沙箱容错语义）同样消耗色号。

    真机 2026-11-18 分镜4：王小胖在分镜3 才以 moveActor 首次登场（从未
    makeActor），前端给他分配紫色，后端旧逻辑只数 makeActor → 「站位身份
    标识」行漏掉王小胖（只剩橙色人偶=赵志高），颜色锚定少一人。
    """
    from services.storyboard_spatial.three_collision import replay_actor_colors
    codes = [
        "startScene('大厦大堂');\n"
        "makeActor('李卫国', -1.2, 0.5);\n"     # idx0 → 蓝
        "makeActor('赵志高', 2.2, -1.2);\n"     # idx1 → 橙
        "makeActor('上班族们', 3.2, 3.0);",     # idx2 → 绿
        "moveActor('王小胖', 1.9, 1.5, {facing: 223});",  # 隐式创建 → idx3 紫
        "moveActor('赵志高', 0.9, 0.4);",        # 已存在，不消耗
    ]
    assert replay_actor_colors(codes) == {
        "李卫国": "蓝色",
        "赵志高": "橙色",
        "上班族们": "绿色",
        "王小胖": "紫色",
    }
    # startScene 重置后，隐式创建同样从蓝色重新数
    assert replay_actor_colors([
        "startScene('更衣室');",
        "moveActor('李卫国', 0, 0);",  # 隐式创建 → 蓝
    ]) == {"李卫国": "蓝色"}


def test_directive_color_identity_line():
    """无底图镜（传机位截图）的构图指令含站位身份标识行：颜色与方位绑定。"""
    from services.storyboard_spatial.three_composition import (
        build_directive_for_scene,
        tan_h_from,
    )
    code = (
        "makeActor('李卫国', -2.0, 2.0, {facing: 70});\n"
        "makeActor('王小胖', 2.1, 1.0, {facing: 55});\n"
        "setCamera(0.35, 1.55, 7.55, -0.8, 1.15, 1.7, 45);"
    )
    # 16:9 横屏 tan_h：竖屏 9:16 下该机位横向视野装不下两人分居两侧
    #（王小胖会被判出画、跳过身份行）
    directive, _, _ = build_directive_for_scene(
        code, [], tan_h=tan_h_from(45, 16 / 9), include_color_identity=True
    )
    assert "站位身份标识" in directive
    assert "蓝色人偶=李卫国（画面中央）" in directive
    assert "橙色人偶=王小胖（画面右侧）" in directive
    assert "人偶颜色不保留在成图里" in directive
    # 不启用（有底图镜）时无身份行
    directive2, _, _ = build_directive_for_scene(code, [], include_color_identity=False)
    assert "站位身份标识" not in directive2


def test_framing_push_in_for_far_medium_shot():
    """方案A过远推进：中景+6.5m 机位被推进到占比达标（镜450 案例）。
    远景/全景不推进（本就该人小）；未传 shot_type 不检查。"""
    from services.storyboard_spatial.three_framing_repair import repair_camera_framing
    import re
    cam = {"eye": (-3.0, 1.55, 1.5), "target": (-3.0, 1.35, -5.0), "fov": 45.0}
    # 中景:推近到人占画面高 ≥35%
    new_cam, info = repair_camera_framing(
        cam, [(-3.0, -5.0)], (0.45, 1.8), aspect=9/16, shot_type="中景")
    assert info.get("pushed") is True
    assert info["new_dist"] < info["old_dist"]
    assert info["new_fill"] >= 0.35
    # 远景/全景:不推进
    for st in ("远景", "全景"):
        _, i2 = repair_camera_framing(
            cam, [(-3.0, -5.0)], (0.0, 1.8), aspect=9/16, shot_type=st)
        assert i2.get("changed") is False
    # 未传 shot_type:不检查
    _, i3 = repair_camera_framing(cam, [(-3.0, -5.0)], (0.45, 1.8), aspect=9/16)
    assert i3.get("changed") is False


def test_prompt_rule_quantifies_shot_distance():
    """方案C:提示词第 7 条要求景别词与机位距离自洽（量化参考表）。"""
    from services.storyboard_spatial.split_prompts import THREE_SCENE_CODE_REQUIREMENTS
    assert "距离必须与景别文字自洽" in THREE_SCENE_CODE_REQUIREMENTS
    for kw in ("特写 0.6", "近景 1.2", "中景 2.2", "全景 4", "远景 7"):
        assert kw in THREE_SCENE_CODE_REQUIREMENTS


# ===== 布景可见性预筛（2026-11-28 故事板19分镜1：竖屏 26° 视场，描述写
# 「房间中央横着长凳」「沿墙排开储物柜」，旧三条预筛全不触发整镜跳过）=====

_STAGE_WORLD = """startScene('保安更衣室');
makeStage('地面', 6.0, 9.0, 0, 0, {h: 0.05});
makeStage('储物柜A', 0.5, 1.8, 2.7, -3.2, {h: 2.0});
makeStage('储物柜B', 0.5, 1.8, 2.7, -1.4, {h: 2.0});
makeStage('长凳', 0.6, 2.6, 0.6, 1.2, {h: 0.45});
makeStage('洗手台', 0.6, 0.5, -2.6, 3.6, {h: 0.85});"""

_STAGE_CODE = (
    "makeActor('李卫国', 0.0, -3.4, {facing: 0, pose: 1});\n"
    "setCamera(-1.9, 1.65, 3.6, 0.0, 1.15, -2.4, 45);"
)

_STAGE_DESC = (
    "全景：【【李卫国】】站在门内侧的通道上，前方沿墙排开一组灰色金属储物柜，"
    "房间中央横着一张深色木质长凳，画面以纵深透视线条延伸。"
)


def _make_stage_parsed(desc=_STAGE_DESC):
    return {
        "characters": [{"id": "char_1", "name": "李卫国"}],
        "locations": [{"id": "loc_001", "name": "保安更衣室"}],
        "shot_groups": [
            {
                "group_id": "g1",
                "shots": [
                    {
                        "shot_number": 1,
                        "shot_id": "s1",
                        "location_id": "loc_001",
                        "three_scene_code": _STAGE_CODE,
                        "opening_frame_description": desc,
                        "scene_detail": "",
                        "characters_present": ["char_1"],
                    }
                ],
            }
        ],
    }


def _stage_blocks_by_location():
    from services.storyboard_spatial.three_code import parse_stage_blocks
    return {"保安更衣室": parse_stage_blocks(_STAGE_WORLD)}


def test_collect_shots_routes_stage_conflict_without_side_glyph():
    """描述无左右字素、角色都在场，但点名的布景在画外/擦边 → 第 4 条预筛命中。"""
    items = _collect_desc_shots(
        _make_stage_parsed(), None, aspect=9.0 / 16.0,
        stage_blocks_by_location=_stage_blocks_by_location(),
    )
    assert len(items) == 1
    labels = {c["label"] for c in items[0]["stage_conflicts"]}
    assert "储物柜" in labels
    assert "长凳" in labels
    assert items[0]["stage_facts"]


def test_collect_shots_skips_when_stage_visible_landscape():
    """横屏下同描述：储物柜/长凳入画 → 无布景冲突，旧预筛也不命中 → 整镜跳过。"""
    items = _collect_desc_shots(
        _make_stage_parsed(), None, aspect=16.0 / 9.0,
        stage_blocks_by_location=_stage_blocks_by_location(),
    )
    assert items == []


def test_collect_shots_stage_fail_open_without_blocks():
    """无世界/缺画幅：不出布景事实也不触发第 4 条预筛（fail-open）。"""
    assert _collect_desc_shots(
        _make_stage_parsed(), None, aspect=9.0 / 16.0,
        stage_blocks_by_location=None,
    ) == []
    assert _collect_desc_shots(
        _make_stage_parsed(), None, aspect=None,
        stage_blocks_by_location=_stage_blocks_by_location(),
    ) == []


def test_reconcile_payload_carries_stage_facts(monkeypatch):
    """payload 在投影事实外携带「布景可见性事实」，供模型按事实改写布局句。"""
    calls = _mock_llm(monkeypatch, json.dumps({"fixed": {}, "unchanged": ["1"]}))
    applied = asyncio.run(reconcile_desc_sides(
        _make_stage_parsed(), aspect=9.0 / 16.0,
        stage_blocks_by_location=_stage_blocks_by_location(),
    ))
    assert applied == 0
    user_content = calls[0]["messages"][1]["content"]
    assert "布景可见性事实" in user_content
    assert "长凳" in user_content


def test_system_prompt_treats_object_relative_left_right_as_screen_side():
    """物体自身的左右（沙发左座/床的右边）按画面左右处理：生图模型会当成画面
    左右来画，不能因为「沙发左座挨着沙发左扶手」就判为无矛盾
    （真机 2026-12-10 故事板144分镜3）。"""
    from services.storyboard_spatial.desc_side_reconciler import _RECONCILE_SYSTEM_PROMPT
    assert "物体自身的左右按画面左右处理" in _RECONCILE_SYSTEM_PROMPT
    assert "沙发左座" in _RECONCILE_SYSTEM_PROMPT
    assert "靠壁炉一侧" in _RECONCILE_SYSTEM_PROMPT


def test_prompt_rule_bans_object_relative_left_right():
    """生成侧规则 11 同步扩到「物体自身的左右」（静态防漂移）。"""
    assert "物体自身的左右同样禁写" in THREE_SCENE_CODE_REQUIREMENTS
    assert "沙发左座" in THREE_SCENE_CODE_REQUIREMENTS


def test_system_prompt_covers_env_layout_alignment():
    """系统提示词新增「环境布局对齐」改写规则；旧口径不再把环境布局列为不可动。"""
    from services.storyboard_spatial.desc_side_reconciler import _RECONCILE_SYSTEM_PROMPT
    assert "环境布局对齐" in _RECONCILE_SYSTEM_PROMPT
    assert "布景可见性事实" in _RECONCILE_SYSTEM_PROMPT
    assert "环境布局陈述（墙在左侧）" not in _RECONCILE_SYSTEM_PROMPT


# ===== 正反面矛盾（2026-11-28 板24 分镜2/3/5/7，temp/_invest_facing/）=====
#
# 调查结论：拆分 LLM 声明「机位在角色正前方」却把机位写进角色背后（facing
# 与 setCamera 环位不自洽）——描述照写脸/表情，成图与 3D 相反。该修的是
# 3D（回看/终检诊断），不是描述：正反面矛盾不预筛送检、不改描述。


def test_collect_shots_directive_carries_facing_label():
    """投影事实带每人水平朝向档位（P0-A）：背位机位 + 面部描述可见。"""
    code = (
        "makeActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
        "setCamera(0, 1.6, -1.37, 0, 1.6, 0, 45);"
    )
    desc = "近景，画面左侧的【【李卫国】】面部特写，眼神沉静。"
    items = _collect_desc_shots(_make_parsed(code=code, desc=desc), None, aspect=9.0 / 16.0)
    assert len(items) == 1
    assert "背位（背对镜头）" in items[0]["directive"]


def test_facing_conflict_alone_does_not_route_shot():
    """正反面矛盾不预筛送检：脸词+背位若无其他矛盾类型 → 整镜跳过（修 3D
    归回看/终检诊断，描述保持叙事原样）。"""
    code = (
        "makeActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
        "setCamera(0, 1.6, -1.37, 0, 1.6, 0, 45);"
    )
    desc = "【【李卫国】】的面部特写，眼神沉静而锐利，嘴角的笑意收敛。"
    assert _collect_desc_shots(_make_parsed(code=code, desc=desc), None, aspect=9.0 / 16.0) == []


def test_system_prompt_protects_facing_conflicts_from_rewrite():
    """系统提示词：正反面矛盾不改描述（改写成背影会固化摆错的机位）。"""
    from services.storyboard_spatial.desc_side_reconciler import _RECONCILE_SYSTEM_PROMPT
    assert "正反面矛盾不改描述" in _RECONCILE_SYSTEM_PROMPT
    assert "背位（背对镜头）" in _RECONCILE_SYSTEM_PROMPT


# ===== 2026-12-04 第12项：校对两次尝试共享总 deadline + 禁 SDK 隐式重试 =====


def test_reconcile_passes_request_timeout_and_disables_sdk_retries(monkeypatch):
    """每次应用层尝试都带剩余 request_timeout 且 request_max_retries=0；
    两次都失败时无第三次调用（应用层重试上界 = 2）。"""
    from config.constant import ScriptSplitConstants

    parsed = _make_parsed()
    calls = _mock_llm(monkeypatch, "这不是 JSON")
    applied = _run(parsed)
    assert applied == 0
    assert len(calls) == 2  # 无第三次调用
    for kwargs in calls:
        assert kwargs["request_max_retries"] == 0
        assert kwargs["request_timeout"] is not None
        assert 0 < kwargs["request_timeout"] <= (
            ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
        )
    # 第二次尝试共享总 deadline：剩余预算不超过第一次
    assert calls[1]["request_timeout"] <= calls[0]["request_timeout"]


def test_reconcile_fail_open_without_llm_call_when_budget_exhausted(monkeypatch):
    """总预算耗尽 → fail-open 保留原描述，不发起 LLM 调用。"""
    parsed = _make_parsed()
    calls = _mock_llm(monkeypatch, "{}")
    applied = asyncio.run(reconcile_desc_sides(
        parsed,
        seed_chain_code=None,
        model="deepseek-v4-flash",
        auth_token="tok",
        total_budget_seconds=0,
    ))
    assert applied == 0
    assert calls == []
    assert "画面左下前景" in parsed["shot_groups"][0]["shots"][0]["opening_frame_description"]


def test_reconcile_shared_deadline_passed_by_engine_budget(monkeypatch):
    """调用方传入 total_budget_seconds 时，首次尝试的 request_timeout 不超过该预算。"""
    parsed = _make_parsed()
    calls = _mock_llm(monkeypatch, "{}")
    applied = asyncio.run(reconcile_desc_sides(
        parsed,
        seed_chain_code=None,
        model="deepseek-v4-flash",
        auth_token="tok",
        total_budget_seconds=5,
    ))
    assert applied == 0
    assert len(calls) == 1
    assert 0 < calls[0]["request_timeout"] <= 5
