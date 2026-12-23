# -*- coding: utf-8 -*-
"""人偶名 ↔ 角色卡全名对齐（actor_name_reconcile）单测。

守护点（2026-12-18 故事板 8 真机案）：
- 对白称呼（明仔/辉哥/阿怡/威叔/莲姐）→ 角色卡全名的确定性映射；
- 包含关系与称谓剥核两条规则、单射约束、不唯一 fail-open；
- 只改写 makeActor/moveActor/removeActor 名实参与 makeProp 的 hold 引用；
- 幂等：对齐后再跑一次不变化。
"""
from services.storyboard_spatial.actor_name_reconcile import (
    build_name_mapping,
    extract_actor_names,
    reconcile_actor_names,
)

ROSTER = ["李健明", "张兆辉", "苏嘉怡", "何秀莲", "陈国威"]

NICK_CODE = (
    "startScene('303室案发现场');\n"
    "makeActor('明仔', -1.2, 2.4, {facing: 90});\n"
    "makeActor('辉哥', 0.5, 1.2, {facing: 0});\n"
    "makeActor('阿怡', 1.8, 0.4, {facing: 180});\n"
    "makeActor('威叔', -2.0, -1.0, {facing: 270});\n"
    "makeActor('莲姐', 0.2, 2.8, {facing: 45});\n"
    "makeProp('辉哥的维修钥匙串', 0.5, 1.0, {id: 'prop_001', hold: '辉哥'});\n"
    "moveActor('威叔', -1.5, 0.5);\n"
    "setCamera(0, 1.5, 4, 0, 1, 0, 45);\n"
)


def test_nicknames_map_to_full_names():
    new_code, mapping = reconcile_actor_names(NICK_CODE, ROSTER)
    assert mapping == {
        "明仔": "李健明",
        "辉哥": "张兆辉",
        "阿怡": "苏嘉怡",
        "威叔": "陈国威",
        "莲姐": "何秀莲",
    }
    assert "makeActor('李健明'" in new_code
    assert "makeActor('张兆辉'" in new_code
    assert "makeActor('苏嘉怡'" in new_code
    assert "makeActor('陈国威'" in new_code
    assert "makeActor('何秀莲'" in new_code
    # moveActor / hold 引用同步改名（持握链不断）
    assert "moveActor('陈国威', -1.5, 0.5)" in new_code
    assert "hold: '张兆辉'" in new_code
    # 未被改动的行原样保留
    assert "startScene('303室案发现场')" in new_code
    assert "setCamera(0, 1.5, 4, 0, 1, 0, 45)" in new_code


def test_already_canonical_names_untouched():
    code = "makeActor('张兆辉', 0, 0);\nmoveActor('张兆辉', 1, 1);\n"
    new_code, mapping = reconcile_actor_names(code, ROSTER)
    assert mapping == {}
    assert new_code == code


def test_containment_rule():
    # 代码名多带修饰但包含全名 → 映射到该全名
    new_code, mapping = reconcile_actor_names("makeActor('演员张兆辉', 0, 0);", ROSTER)
    assert mapping == {"演员张兆辉": "张兆辉"}
    assert "makeActor('张兆辉'" in new_code


def test_ambiguous_core_not_guessed():
    # 剥核后多个全名含该核 → 不唯一，保留原名（fail-open）。
    # 用「阿明/明仔」避开包含关系规则（「小明」是「王小明」子串会直接命中）
    roster = ["王小明", "王大明", "李健明"]
    code = "makeActor('阿明', 0, 0);\nmakeActor('明仔', 1, 1);\n"
    new_code, mapping = reconcile_actor_names(code, roster)
    assert mapping == {}
    assert new_code == code


def test_fragment_of_full_name_maps():
    # 代码名是全名的片段（辉 ⊂ 张兆辉）→ 包含规则命中
    new_code, mapping = reconcile_actor_names("makeActor('辉', 0, 0);", ROSTER)
    assert mapping == {"辉": "张兆辉"}
    assert "makeActor('张兆辉'" in new_code


def test_unique_core_but_conflicting_roster():
    # 核唯一但两个称呼争同一个全名：单射，第二个不映射
    roster = ["张兆辉"]
    code = "makeActor('辉哥', 0, 0);\nmakeActor('小辉', 1, 1);\n"
    _new, mapping = reconcile_actor_names(code, roster)
    assert mapping == {"辉哥": "张兆辉"}


def test_suffix_priority_over_containment():
    # 真机案：名单同时有「何秀莲」与「莲姐的儿子」两张卡，
    # 称呼「莲姐」按名后缀（末字=核）命中何秀莲，不能掉进包含关系陷阱；
    # 已是名单名的「莲姐的儿子」原样保留。
    roster = ["何秀莲", "张兆辉", "莲姐的儿子"]
    code = (
        "makeActor('莲姐', 0, 0);\n"
        "makeActor('莲姐的儿子', 1, 1);\n"
        "moveActor('莲姐', 0.5, 0.5);\n"
    )
    new_code, mapping = reconcile_actor_names(code, roster)
    assert mapping == {"莲姐": "何秀莲"}
    assert "makeActor('何秀莲', 0, 0)" in new_code
    assert "moveActor('何秀莲', 0.5, 0.5)" in new_code
    assert "makeActor('莲姐的儿子', 1, 1)" in new_code


def test_unknown_nickname_kept():
    code = "makeActor('神秘人', 0, 0);\n"
    new_code, mapping = reconcile_actor_names(code, ROSTER)
    assert mapping == {}
    assert new_code == code


def test_double_quotes_and_remove_actor():
    code = 'makeActor("辉哥", 0, 0);\nremoveActor("辉哥");\n'
    new_code, mapping = reconcile_actor_names(code, ROSTER)
    assert mapping == {"辉哥": "张兆辉"}
    assert 'makeActor("张兆辉", 0, 0);' in new_code
    assert 'removeActor("张兆辉")' in new_code


def test_idempotent():
    once, _ = reconcile_actor_names(NICK_CODE, ROSTER)
    twice, mapping2 = reconcile_actor_names(once, ROSTER)
    assert twice == once
    assert mapping2 == {}


def test_empty_roster_or_code_fail_open():
    assert reconcile_actor_names(NICK_CODE, [])[1] == {}
    assert reconcile_actor_names("", ROSTER)[0] == ""
    # 名单脏数据不炸
    assert reconcile_actor_names(NICK_CODE, [None, "", "  "] )[1] == {}


def test_actor_roster_merges_character_desc_and_world_names(monkeypatch):
    """生成接线用的名单：character_desc + 【【名】】 ∪ 世界角色卡全名（去重保序）。"""
    from services.storyboard_spatial import shot_three_scene_generate as gen

    prompt = {"character_desc": "李健明、张兆辉", "scene_desc": "【【苏嘉怡】】看着"}

    class _NoWorld:
        world_id = None

    assert gen._actor_roster_names(prompt, _NoWorld()) == ["李健明", "张兆辉", "苏嘉怡"]

    monkeypatch.setattr(
        gen.CharacterModel, "list_names_by_world",
        staticmethod(lambda world_id: ["陈国威", "李健明"]),
    )

    class _World:
        world_id = 2

    assert gen._actor_roster_names(prompt, _World()) == [
        "李健明", "张兆辉", "苏嘉怡", "陈国威",
    ]


def test_extract_actor_names_order_and_dedup():
    names = extract_actor_names(NICK_CODE)
    assert names[:5] == ["明仔", "辉哥", "阿怡", "威叔", "莲姐"]
    assert names.count("威叔") == 1
    assert "辉哥的维修钥匙串" not in names  # 道具名不算人偶名