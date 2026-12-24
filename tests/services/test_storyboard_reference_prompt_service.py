import re
from pathlib import Path

from config.constant import SpatialPromptConstants
from services.storyboard_reference_prompt_service import (
    hash_three_scene_code,
    append_reference_legend,
    append_storyboard_visual_suffix,
    append_voice_casting_note,
    append_voice_reference_note,
    build_reference_legend,
    build_storyboard_reference_items,
    build_voice_casting_note,
    collect_character_voice_references,
    ensure_composition_directive,
    extract_speaking_character_ids,
    extract_storyboard_reference_names,
    normalize_character_mention_tokens,
    remove_storyboard_visual_suffix,
)


def test_visual_suffix_is_appended_at_tail_without_duplication():
    """构图倾向 2026-12-08 起不再注入；画风照旧拼在尾部且幂等。"""
    prompt = append_storyboard_visual_suffix(
        "镜头内容\n图片风格：电影写实\n参考图说明：图1是场景。",
        style="电影写实",
        composition_preference="三分法构图",
    )

    assert prompt.endswith("图片风格：电影写实")
    assert prompt.count("图片风格：电影写实") == 1
    assert "构图倾向" not in prompt

    repeated = append_storyboard_visual_suffix(
        prompt,
        style="电影写实",
        composition_preference="三分法构图",
    )
    assert repeated == prompt

    cleaned = remove_storyboard_visual_suffix(
        repeated,
        style="电影写实",
        composition_preference="三分法构图",
    )
    assert cleaned == "镜头内容\n参考图说明：图1是场景。"


def test_legacy_composition_block_is_stripped_from_stored_prompt():
    """历史分镜的画面提示词带着「构图倾向：」落库，重新生图时必须清掉。"""
    legacy = "镜头内容\n构图倾向：三分法构图\n参考图说明：图1是场景。"

    cleaned = append_storyboard_visual_suffix(legacy, style="电影写实")

    assert "构图倾向" not in cleaned
    assert cleaned.endswith("图片风格：电影写实")
    assert "镜头内容" in cleaned and "参考图说明：图1是场景。" in cleaned


def test_legacy_multiline_composition_block_is_stripped():
    legacy = "镜头内容\n构图倾向：三分法构图\n动态平衡\n参考图说明：图1是场景。"

    cleaned = append_storyboard_visual_suffix(legacy, style="")

    assert "构图倾向" not in cleaned
    assert "动态平衡" not in cleaned
    assert cleaned == "镜头内容\n参考图说明：图1是场景。"


def test_composition_suffix_returns_when_feature_flag_enabled(monkeypatch):
    """回滚开关打开后恢复旧行为：构图倾向重新拼到尾部且幂等。"""
    from config.constant import StoryboardFeatureFlags

    monkeypatch.setattr(
        StoryboardFeatureFlags, "COMPOSITION_PREFERENCE_SUFFIX_ENABLED", True
    )

    prompt = append_storyboard_visual_suffix(
        "镜头内容",
        style="电影写实",
        composition_preference="三分法构图",
    )
    assert prompt.endswith("图片风格：电影写实\n构图倾向：三分法构图")
    assert append_storyboard_visual_suffix(
        prompt, style="电影写实", composition_preference="三分法构图"
    ) == prompt


def test_multiline_visual_suffix_is_idempotent_and_removable():
    style = "皮克斯3D动画\r\n高品质建模\n柔和电影光照"
    composition = "三分法构图\r动态平衡"

    once = append_storyboard_visual_suffix(
        "镜头内容\n参考图说明：图1是场景。",
        style=style,
        composition_preference=composition,
    )
    repeated = append_storyboard_visual_suffix(
        once,
        style=style,
        composition_preference=composition,
    )

    assert repeated == once
    assert repeated.count("图片风格：") == 1
    assert "构图倾向" not in repeated
    assert "图片风格：皮克斯3D动画\n高品质建模\n柔和电影光照" in repeated
    assert remove_storyboard_visual_suffix(
        repeated,
        style=style,
        composition_preference=composition,
    ) == "镜头内容\n参考图说明：图1是场景。"


def test_multiline_visual_suffix_removal_keeps_similar_body_lines():
    prompt = (
        "镜头正文包含高品质建模，但不是后缀块。\n"
        "高品质建模\n\n"
        "图片风格：皮克斯3D动画\n高品质建模\n"
        "构图倾向：三分法构图\n动态平衡"
    )

    cleaned = remove_storyboard_visual_suffix(
        prompt,
        style="皮克斯3D动画\n高品质建模",
        composition_preference="三分法构图\n动态平衡",
    )

    assert cleaned == "镜头正文包含高品质建模，但不是后缀块。\n高品质建模"


def test_reference_items_only_use_prompt_mentions_not_character_desc():
    prompt_json = {
        "scene_desc": "高空俯视，【【德保罗】】举着【【梅西】】位于最前方。",
        "character_desc": "德保罗、梅西、裁判、因凡蒂诺",
        "props": [
            {"name": "公文包", "db_id": 6754},
            {"name": "裁判哨子", "db_id": 6757},
        ],
        "location": {"id": 609, "name": "城市街道"},
    }
    characters = [
        {"id": 1, "name": "德保罗", "reference_image": "/upload/character/depaul.png"},
        {"id": 2, "name": "梅西", "reference_image": "/upload/character/messi.png"},
        {"id": 3, "name": "裁判", "reference_image": "/upload/character/referee.png"},
        {"id": 4, "name": "因凡蒂诺", "reference_image": "/upload/character/infantino.png"},
    ]
    props = [
        {"id": 6754, "name": "公文包", "reference_image": "/upload/props/briefcase.png"},
        {"id": 6757, "name": "裁判哨子", "reference_image": "/upload/props/whistle.png"},
    ]
    location = {"id": 609, "name": "城市街道", "reference_image": "/upload/location/street.png"}

    items = build_storyboard_reference_items(
        prompt_json=prompt_json,
        video_prompt="镜头继续跟随队伍冲刺。",
        characters=characters,
        props=props,
        location=location,
    )

    assert [(item["type"], item["name"]) for item in items] == [
        ("角色", "德保罗"),
        ("角色", "梅西"),
        ("场景", "城市街道"),
    ]
    assert [item["url"] for item in items] == [
        "/upload/character/depaul.png",
        "/upload/character/messi.png",
        "/upload/location/street.png",
    ]


def test_reference_items_include_user_added_second_character_tag():
    """用户后在提示词新增【【角色】】时，只要库记录在 characters 列表中就会挂上参考图。"""
    prompt_json = {
        "scene_desc": "【【德保罗】】与【【梅西】】并肩站在镜头前。",
        "character_desc": "德保罗",  # 拆分时可能只有一人；不应阻止第二人标记
    }
    characters = [
        {"id": 1, "name": "德保罗", "reference_image": "/upload/character/depaul.png"},
        {"id": 2, "name": "梅西", "reference_image": "/upload/character/messi.png"},
    ]

    items = build_storyboard_reference_items(
        prompt_json=prompt_json,
        characters=characters,
        location=None,
    )

    assert [(item["type"], item["name"]) for item in items] == [
        ("角色", "德保罗"),
        ("角色", "梅西"),
    ]
    assert [item["url"] for item in items] == [
        "/upload/character/depaul.png",
        "/upload/character/messi.png",
    ]


def test_reference_items_ignore_dialogue_only_character_without_tag():
    """仅对白/character_desc 有角色、提示词未【【】】标记时，不进参考图。"""
    prompt_json = {
        "scene_desc": "【【德保罗】】独自站在街角。",
        "character_desc": "德保罗、梅西",
    }
    characters = [
        {"id": 1, "name": "德保罗", "reference_image": "/upload/character/depaul.png"},
        {"id": 2, "name": "梅西", "reference_image": "/upload/character/messi.png"},
    ]

    items = build_storyboard_reference_items(
        prompt_json=prompt_json,
        characters=characters,
        location=None,
    )

    assert [(item["type"], item["name"]) for item in items] == [("角色", "德保罗")]


def test_reference_items_include_prompt_matched_props_and_append_legend():
    prompt_json = {
        "scene_desc": "【【德保罗】】抓起〖〖公文包〗〗冲出房间。",
        "location": {"id": 7, "name": "布冯的房间"},
    }
    characters = [{"name": "德保罗", "reference_image": "/upload/character/depaul.png"}]
    props = [{"name": "公文包", "reference_image": "/upload/props/briefcase.png"}]
    location = {"name": "布冯的房间", "reference_image": "/upload/location/room.png"}

    items = build_storyboard_reference_items(
        prompt_json=prompt_json,
        video_prompt="",
        characters=characters,
        props=props,
        location=location,
    )
    prompt = append_reference_legend("请生成图片", items)

    assert [(item["type"], item["name"]) for item in items] == [
        ("角色", "德保罗"),
        ("道具", "公文包"),
        ("场景", "布冯的房间"),
    ]
    assert "参考图说明：图1是角色：德保罗。图2是道具：公文包。图3是场景：布冯的房间。" in prompt


def test_build_reference_legend_renders_empty_name_without_colon():
    # asset items (e.g. previous storyboard frame) carry an empty name and must
    # render as "图N是前一分镜。" without a trailing "：".
    items = [
        {"type": "角色", "name": "奶酪", "url": "https://cdn.test/cheese.png"},
        {"type": "角色", "name": "奶昔", "url": "https://cdn.test/milkshake.png"},
        {"type": "前一分镜", "name": "", "url": "https://cdn.test/prev.png"},
    ]
    legend = build_reference_legend(items)
    assert legend == (
        "参考图说明：图1是角色：奶酪。图2是角色：奶昔。图3是前一分镜。"
    )


def test_reference_selection_uses_valid_character_variant():
    prompt_json = {
        "scene_desc": "【【奶昔】】站在大厅。",
        "reference_selections": {
            "schema_version": 1,
            "characters": {
                "4": {
                    "character_id": 4,
                    "name": "奶昔",
                    "url": "/upload/character/milkshake_business.png",
                    "label": "商务服装",
                    "source": "reference_images",
                }
            },
        },
    }
    characters = [{
        "id": 4,
        "name": "奶昔",
        "reference_image": "/upload/character/milkshake.png",
        "reference_images": [
            {"url": "/upload/character/milkshake_business.png", "label": "商务服装"},
        ],
    }]

    items = build_storyboard_reference_items(
        prompt_json=prompt_json,
        characters=characters,
        location=None,
    )

    assert items[0]["url"] == "/upload/character/milkshake_business.png"
    assert items[0]["variant_label"] == "商务服装"
    assert "图1是角色：奶昔，商务服装" in build_reference_legend(items)


def test_reference_selection_rejects_cross_asset_url_and_falls_back():
    prompt_json = {
        "scene_desc": "【【奶昔】】站在大厅。",
        "reference_selections": {
            "schema_version": 1,
            "characters": {
                "4": {
                    "character_id": 4,
                    "name": "奶昔",
                    "url": "/upload/character/other_role.png",
                    "label": "伪造服装",
                    "source": "reference_images",
                }
            },
            "location": {
                "location_id": 9,
                "name": "大厅",
                "url": "/upload/location/other_room.png",
                "label": "伪造角度",
                "source": "reference_images",
            },
        },
    }
    characters = [{
        "id": 4,
        "name": "奶昔",
        "reference_image": "/upload/character/milkshake.png",
        "reference_images": [{"url": "/upload/character/milkshake_business.png", "label": "商务服装"}],
    }]
    location = {
        "id": 9,
        "name": "大厅",
        "reference_image": "/upload/location/hall.png",
        "reference_images": [{"url": "/upload/location/hall_right.png", "label": "右侧视角"}],
    }

    items = build_storyboard_reference_items(
        prompt_json=prompt_json,
        characters=characters,
        location=location,
    )

    assert [item["url"] for item in items] == [
        "/upload/character/milkshake.png",
        "/upload/location/hall.png",
    ]
    assert all("variant_label" not in item for item in items)


def test_reference_selection_keeps_legacy_url_only_asset_fallback():
    prompt_json = {"scene_desc": "【【奶昔】】站在大厅。"}
    characters = [{"id": 4, "name": "奶昔", "url": "/upload/character/legacy.png"}]

    items = build_storyboard_reference_items(
        prompt_json=prompt_json,
        characters=characters,
        location=None,
    )

    assert items[0]["url"] == "/upload/character/legacy.png"


def test_storyboard_image_skill_requires_reference_legend_and_prompt_matched_assets():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    skill_paths = [
        root / "script_writer_core" / "skills" / "storyboard-image" / "SKILL.md",
        root / "agents" / "skills" / "storyboard-image" / "SKILL.md",
    ]
    for path in skill_paths:
        content = path.read_text(encoding="utf-8")
        assert "参考图说明" in content
        assert "edit_image.prompt" in content
        assert "不要加入未出现在当前画面提示词或视频提示词中的角色/道具参考图" in content


# ── 角色音色参考注入（supports_voice_input 门控）─────────────────────────────

VOICE_CHARACTERS = [
    {"name": "林悦", "default_voice": "/upload/character/voice/linyue.wav"},
    {"name": "张三", "default_voice": "/upload/character/voice/zhangsan.wav"},
    {"name": "无音色角色", "default_voice": ""},
    {"name": "王五", "default_voice": "/upload/character/voice/wangwu.wav"},
]


def test_extract_speaking_character_ids():
    """说话角色 = 对话记录里 text 非空的角色；text 空或无 character_id 不算。"""
    dialogues = [
        {"character_id": 42, "text": "李保国！你看看你扫的什么地！"},
        {"character_id": 43, "text": ""},          # 占位/已清空，不开口
        {"character_id": None, "text": "旁白"},     # 未绑定角色
        {"character_id": "44", "text": "知道了"},   # 字符串 id 也接受
        "not-a-dict",
    ]
    assert extract_speaking_character_ids(dialogues) == {42, 44}
    assert extract_speaking_character_ids(None) == set()
    assert extract_speaking_character_ids([]) == set()


def test_voice_references_filtered_by_speaking_characters():
    """H3 单人/少人说话镜头只注入开口说话角色的音色；None 不过滤（seedance 现状）。"""
    characters = [
        {"id": 1, "name": "赵志高", "default_voice": "/upload/character/voice/zhao.wav"},
        {"id": 2, "name": "李卫国", "default_voice": "/upload/character/voice/li.wav"},
    ]
    # 只有赵志高说话：只注入他的音色（分镜 2 事故修复：第二路不挂槽）
    items, note = collect_character_voice_references(
        supports_voice_input=True,
        characters=characters,
        image_mode="multi_reference",
        speaking_character_ids={1},
    )
    assert [item["name"] for item in items] == ["赵志高"]
    assert note == "参考音频说明：音频1是角色：赵志高的音色样本，角色说话时请保持相同音色。"

    # 两人都说话：都注入
    both, _ = collect_character_voice_references(
        supports_voice_input=True,
        characters=characters,
        image_mode="multi_reference",
        speaking_character_ids={1, 2},
    )
    assert [item["name"] for item in both] == ["赵志高", "李卫国"]

    # None = 不过滤（现行为，seedance 等链路）
    unfiltered, _ = collect_character_voice_references(
        supports_voice_input=True,
        characters=characters,
        image_mode="multi_reference",
        speaking_character_ids=None,
    )
    assert [item["name"] for item in unfiltered] == ["赵志高", "李卫国"]

    # 空集合：一个都不注入（有对话记录但角色不在库等边界）
    empty, empty_note = collect_character_voice_references(
        supports_voice_input=True,
        characters=characters,
        image_mode="multi_reference",
        speaking_character_ids=set(),
    )
    assert empty == [] and empty_note == ""


def test_voice_references_collected_when_model_supports():
    items, note = collect_character_voice_references(
        supports_voice_input=True,
        characters=VOICE_CHARACTERS,
        image_mode="multi_reference",
    )

    # 截断到 MAX_VOICE_REFERENCE_AUDIOS=2，无音色角色跳过
    assert [item["name"] for item in items] == ["林悦", "张三"]
    assert note == (
        "参考音频说明：音频1是角色：林悦的音色样本，"
        "音频2是角色：张三的音色样本，角色说话时请保持相同音色。"
    )


def test_voice_references_skipped_for_unsupported_model_or_mode():
    assert collect_character_voice_references(
        supports_voice_input=False,
        characters=VOICE_CHARACTERS,
        image_mode="multi_reference",
    ) == ([], "")
    assert collect_character_voice_references(
        supports_voice_input=True,
        characters=VOICE_CHARACTERS,
        image_mode="first_last_frame",
    ) == ([], "")
    assert collect_character_voice_references(
        supports_voice_input=True,
        characters=VOICE_CHARACTERS,
        image_mode="first_last_with_ref",
    ) == ([], "")


def test_voice_references_dedupe_against_existing_audio_and_offset_index():
    items, note = collect_character_voice_references(
        supports_voice_input=True,
        characters=VOICE_CHARACTERS,
        image_mode="multi_reference",
        existing_audio_urls="http://x/voice.wav, /upload/character/voice/linyue.wav",
    )

    # 与用户已携带音频同 URL 的角色音色去重；序号对齐最终合并列表位置（2 条已有 → 从 3 起）
    assert [item["url"] for item in items] == [
        "/upload/character/voice/zhangsan.wav",
        "/upload/character/voice/wangwu.wav",
    ]
    assert "音频3是角色：张三的音色样本" in note
    assert "音频4是角色：王五的音色样本" in note


def test_append_voice_reference_note_is_idempotent():
    _, note = collect_character_voice_references(
        supports_voice_input=True,
        characters=VOICE_CHARACTERS[:1],
        image_mode="multi_reference",
    )
    prompt = append_voice_reference_note("镜头内容", [{"name": "林悦", "url": "u"}])
    assert prompt.endswith(note)
    assert append_voice_reference_note(prompt, [{"name": "林悦", "url": "u"}]) == prompt


VOICE_DESC_CHARACTERS = [
    {"name": "林悦", "voice_desc": "25岁左右的年轻女性，声音清脆圆润，音量轻柔，语速轻快"},
    {"name": "张三"},
    {"name": "王五", "voice_desc": "  "},
]


def test_voice_casting_note_lists_only_characters_with_fingerprint():
    note = build_voice_casting_note(VOICE_DESC_CHARACTERS)
    assert note.startswith("角色音色说明：")
    assert "林悦的音色特征：25岁左右的年轻女性" in note
    assert "张三" not in note and "王五" not in note
    assert note.endswith("。描述这些角色说话的声音时必须遵循对应音色特征。")


def test_voice_casting_note_empty_without_fingerprints():
    assert build_voice_casting_note(VOICE_CHARACTERS) == ""
    assert build_voice_casting_note(None) == ""


def test_append_voice_casting_note_is_idempotent_and_skips_empty():
    note = build_voice_casting_note(VOICE_DESC_CHARACTERS)
    prompt = append_voice_casting_note("镜头内容", note)
    assert prompt.endswith(note)
    assert append_voice_casting_note(prompt, note) == prompt


def test_normalize_character_mention_tokens_collapses_bracket_depth():
    names = ["赵志高", "王小胖"]
    assert normalize_character_mention_tokens(
        "中景：【赵志高】看向【【王小胖】】，旁边【【【赵志高】】】。",
        names,
    ) == "中景：【【赵志高】】看向【【王小胖】】，旁边【【赵志高】】。"
    # 非角色单层括号、道具标记内部、裸名字都不改
    raw = "拿起【扫帚】，〖〖【赵志高】哨子〗〗仍在赵志高手里。"
    assert normalize_character_mention_tokens(raw, names) == raw


def test_single_bracket_known_character_is_a_reference():
    """分镜 2 真机：画面提示词是单层【赵志高】，角色在库中，必须能挂上参考图。"""
    prompt_json = {"scene_desc": "中景：【赵志高】位于画面中偏右，拿起【扫帚】。"}
    characters = [{"id": 5, "name": "赵志高", "reference_image": "/upload/character/zhao.png"}]
    assert extract_storyboard_reference_names(prompt_json)["characters"] == []
    assert extract_storyboard_reference_names(
        prompt_json, known_character_names=["赵志高"]
    )["characters"] == ["赵志高"]
    # 三层括号即使没有角色表，也要剥掉多余括号
    assert extract_storyboard_reference_names(
        {"scene_desc": "【【【赵志高】】】撇嘴。"}
    )["characters"] == ["赵志高"]

    items = build_storyboard_reference_items(
        prompt_json=prompt_json,
        characters=characters,
        location=None,
    )
    assert [(item["type"], item["name"], item["url"]) for item in items] == [
        ("角色", "赵志高", "/upload/character/zhao.png"),
    ]
    assert append_voice_casting_note("镜头内容", "") == "镜头内容"


def test_voice_reference_capability_flag_wired_on_expected_models_only():
    from config.unified_config import UnifiedConfigRegistry

    expected = {
        "minimax_h3_r2v",
        "minimax_h3_kfr",
        "seedance_2_0_fast",
        "seedance_2_0",
        "seedance_2_0_mini",
        "seedance_2_5",
        # Seedance 2.5 Flash（develop_f1165）：参考生自动带入角色音色
        "seedance_2_5_flash",
        # Seedance 2.6 / 2.6 Flash（develop_f1400）：参考生自动带入角色音色
        "seedance_2_6",
        "seedance_2_6_flash",
    }
    enabled = {
        config.short_key or config.key
        for config in UnifiedConfigRegistry.get_all()
        if getattr(config, "supports_voice_input", False)
    }
    assert enabled == expected

    # 前端下发同步携带能力位
    grok = next(
        config for config in UnifiedConfigRegistry.get_all() if "grok" in config.key
    )
    assert grok.to_frontend_dict()["supports_voice_input"] is False


def test_append_single_frame_guard_appends_and_is_idempotent():
    from services.storyboard_reference_prompt_service import append_single_frame_guard

    guarded = append_single_frame_guard("中景：【【赵志高】】站在仓库门口，怒视前方。")

    assert "单幅静止画面" in guarded
    assert guarded.startswith("中景：【【赵志高】】站在仓库门口，怒视前方。")
    assert "禁止宫格" in guarded

    # 幂等：重复追加不产生第二段守卫
    assert append_single_frame_guard(guarded) == guarded

    # 空提示词不追加
    assert append_single_frame_guard("") == ""
    assert append_single_frame_guard("   ") == ""


# ==================== 3D 空间参考图（spatial_reference_image） ====================

def _snapshot(camera=None, url="https://cdn.test/spatial.jpg"):
    return {"url": url, "camera": camera, "generated_at": "2026-10-27T10:00:00Z"}


def _shot_camera():
    return {
        "eye": {"x": -1.8, "y": 1.2, "z": 0.5},
        "target": {"x": 0.0, "y": 0.9, "z": 0.0},
        "fov": 55,
    }


def _spatial_prompt(camera=None, code="setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);"):
    from services.storyboard_spatial import extract_last_set_camera

    prompt = {"three_scene_code": code}
    snapshot_camera = camera
    if snapshot_camera is None and code:
        snapshot_camera = extract_last_set_camera(code)
    if snapshot_camera is not None:
        prompt["spatial_reference_image"] = _snapshot(snapshot_camera)
    return prompt


def test_cameras_match_tolerates_rounding_but_not_real_change():
    from services.storyboard_reference_prompt_service import cameras_match

    base = _shot_camera()
    assert cameras_match(base, _shot_camera()) is True
    # rewriteSetCamera 落库 2 位小数舍入误差在容差内
    rounded = {
        "eye": {"x": -1.8, "y": 1.2, "z": 0.5},
        "target": {"x": 0.004, "y": 0.9, "z": 0.0},
        "fov": 55.004,
    }
    assert cameras_match(base, rounded) is True
    # 机位真实变化（超出容差）必须判不一致
    moved = {
        "eye": {"x": -1.8, "y": 2.6, "z": 0.5},
        "target": {"x": 0.0, "y": 0.9, "z": 0.0},
        "fov": 55,
    }
    assert cameras_match(base, moved) is False
    assert cameras_match(base, None) is False
    assert cameras_match(None, base) is False


def test_build_spatial_reference_item_returns_item_when_fresh():
    from services.storyboard_reference_prompt_service import build_spatial_reference_item

    item = build_spatial_reference_item(_spatial_prompt())
    assert item == {
        "type": "3D空间参考",
        "name": "",
        "url": "https://cdn.test/spatial.jpg",
        "source_type": "spatial",
    }


def test_build_spatial_reference_item_skips_stale_snapshot():
    from services.storyboard_reference_prompt_service import build_spatial_reference_item

    changed_camera = {
        "eye": {"x": 3.0, "y": 1.2, "z": 0.5},
        "target": {"x": 0.0, "y": 0.9, "z": 0.0},
        "fov": 55,
    }
    # 代码机位已改，快照机位仍是旧值 → 过期不注入
    assert build_spatial_reference_item(_spatial_prompt(camera=changed_camera)) is None


def test_build_spatial_reference_item_edge_cases():
    from services.storyboard_reference_prompt_service import build_spatial_reference_item

    # 无快照 / 快照无 URL → None
    assert build_spatial_reference_item({"three_scene_code": "setCamera(1,2,3,0,1,0);"}) is None
    assert build_spatial_reference_item({"spatial_reference_image": _snapshot(url="")}) is None
    assert build_spatial_reference_item({}) is None
    # 代码无 setCamera（如直接操作 camera.position）：无法比对，有快照即注入
    unverifiable = {
        "three_scene_code": "camera.position.set(1, 2, 3);",
        "spatial_reference_image": _snapshot(_shot_camera()),
    }
    assert build_spatial_reference_item(unverifiable) is not None
    # 无代码（存量 JSON 方案）同样无法比对
    assert build_spatial_reference_item({"spatial_reference_image": _snapshot(_shot_camera())}) is not None


def test_has_spatial_reference_item_detector():
    from services.storyboard_reference_prompt_service import has_spatial_reference_item

    assert has_spatial_reference_item([{"source_type": "spatial"}]) is True
    assert has_spatial_reference_item([{"source_type": "character"}]) is False
    assert has_spatial_reference_item([]) is False


# ==================== 本镜绿标鸟瞰注入项（路线A，2026-11-21 拍板） ====================

def _topview_snapshot(camera=None, url="https://cdn.test/topview.png", capture_ver=SpatialPromptConstants.TOPVIEW_VER):
    snapshot = dict(_snapshot(camera, url), capture_ver=capture_ver)
    return snapshot


def test_build_shot_top_view_item_returns_item_when_fresh():
    from services.storyboard_reference_prompt_service import build_shot_top_view_item

    prompt = {"three_scene_code": "setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);"}
    prompt["shot_top_view_image"] = _topview_snapshot(_shot_camera(), url="https://cdn.test/topview.png")
    item = build_shot_top_view_item(prompt)
    assert item == {
        "type": "3D俯视鸟瞰",
        "name": "",
        "url": "https://cdn.test/topview.png",
        "source_type": "shot_top_view",
    }


def test_build_shot_top_view_item_skips_stale_snapshot():
    from services.storyboard_reference_prompt_service import build_shot_top_view_item

    prompt = {"three_scene_code": "setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);"}
    # 机位已改未重渲 → 过期不注入（与 build_spatial_reference_item 同保鲜契约）
    prompt["shot_top_view_image"] = _topview_snapshot({
        "eye": {"x": 9.0, "y": 1.2, "z": 0.5},
        "target": {"x": 0.0, "y": 0.9, "z": 0.0},
        "fov": 55,
    })
    assert build_shot_top_view_item(prompt) is None


def test_build_shot_top_view_item_edge_cases():
    from services.storyboard_reference_prompt_service import build_shot_top_view_item

    code = "setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);"
    assert build_shot_top_view_item({}) is None
    assert build_shot_top_view_item({"three_scene_code": code}) is None
    assert build_shot_top_view_item({"three_scene_code": code, "shot_top_view_image": _topview_snapshot(url="")}) is None
    # capture_ver 过期 / 缺失（色板或染色变更前的旧色人偶鸟瞰）→ 不注入
    for bad_ver in (SpatialPromptConstants.TOPVIEW_VER - 1, None, True):
        stale_ver = _topview_snapshot(_shot_camera(), capture_ver=bad_ver)
        assert build_shot_top_view_item({"three_scene_code": code, "shot_top_view_image": stale_ver}) is None
    missing_ver = {"url": "https://cdn.test/topview.png", "camera": _shot_camera()}
    assert build_shot_top_view_item({"three_scene_code": code, "shot_top_view_image": missing_ver}) is None
    # 代码无 setCamera（无法比对）：capture_ver 现行时有快照即注入
    unverifiable = {
        "three_scene_code": "camera.position.set(1, 2, 3);",
        "shot_top_view_image": _topview_snapshot(_shot_camera()),
    }
    assert build_shot_top_view_item(unverifiable) is not None


# ==================== 机位截图真实角色可见性（three_shot_actor_visibility） ====================

def test_resolve_three_shot_actor_visibility_returns_fresh_actors():
    from services.storyboard_reference_prompt_service import resolve_three_shot_actor_visibility

    prompt = {
        "three_scene_code": "setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);",
        "three_shot_actor_visibility": {
            "camera": _shot_camera(),
            "aspect": 9 / 16,
            "actors": {"李卫国": False, "王小胖": True, "坏值": "yes"},
        },
    }

    assert resolve_three_shot_actor_visibility(prompt, aspect=9 / 16) == {
        "李卫国": False,
        "王小胖": True,
    }


def test_resolve_three_shot_actor_visibility_rejects_stale_camera_or_aspect():
    from services.storyboard_reference_prompt_service import resolve_three_shot_actor_visibility

    prompt = {
        "three_scene_code": "setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);",
        "three_shot_actor_visibility": {
            "camera": _shot_camera(),
            "aspect": 9 / 16,
            "actors": {"李卫国": False},
        },
    }
    assert resolve_three_shot_actor_visibility(prompt, aspect=16 / 9) is None

    prompt["three_shot_actor_visibility"]["camera"] = {
        "eye": {"x": 9.0, "y": 1.2, "z": 0.5},
        "target": {"x": 0.0, "y": 0.9, "z": 0.0},
        "fov": 55,
    }
    assert resolve_three_shot_actor_visibility(prompt, aspect=9 / 16) is None


def test_resolve_three_shot_actor_visibility_rejects_malformed_payload():
    from services.storyboard_reference_prompt_service import resolve_three_shot_actor_visibility

    assert resolve_three_shot_actor_visibility({}) is None
    assert resolve_three_shot_actor_visibility({"three_shot_actor_visibility": "bad"}) is None
    assert resolve_three_shot_actor_visibility({
        "three_shot_actor_visibility": {"actors": {"甲": "false"}},
    }) is None


# ==================== 后端唯一颜色表与截图新鲜度门 ====================

def test_actor_color_palette_and_capture_versions_match_frontend_source():
    """12 色顺序/色名/色值与截图/鸟瞰渲染版本由跨端源码对拍防漂移。"""
    web_root = Path(__file__).resolve().parents[2] / "web/js/storyboard"
    source = (web_root / "spatial_actor_palette.js").read_text(encoding="utf-8")
    palette_block = re.search(r"ACTOR_PALETTE\s*=\s*\[(.*?)\];", source, re.S)
    names_block = re.search(r"ACTOR_COLOR_NAMES\s*=\s*\[(.*?)\];", source, re.S)
    assert palette_block and names_block
    hexes = [int(value, 16) for value in re.findall(r"0x([0-9a-fA-F]{6})", palette_block.group(1))]
    names = re.findall(r"'([^']+)'", names_block.group(1))
    assert tuple(zip(names, hexes)) == SpatialPromptConstants.THREE_SHOT_ACTOR_PALETTE
    assert len(hexes) == len(names) == 12

    capture_source = (web_root / "three_shot_capture.js").read_text(encoding="utf-8")
    cap_ver = re.search(r"export const CAPTURE_VER\s*=\s*(\d+)", capture_source)
    assert cap_ver and int(cap_ver.group(1)) == SpatialPromptConstants.THREE_SHOT_CAPTURE_VER

    topview_source = (web_root / "three_topview_capture.js").read_text(encoding="utf-8")
    top_ver = re.search(r"export const TOPVIEW_VER\s*=\s*(\d+)", topview_source)
    assert top_ver and int(top_ver.group(1)) == SpatialPromptConstants.TOPVIEW_VER


def test_hash_three_scene_code_matches_js_djb2():
    # 以下期望值由 Node 按前端 hashThreeSceneCode 实跑生成（含中文与 UTF-16 surrogate emoji）
    assert hash_three_scene_code("startScene('a');") == "heuc54s"
    assert hash_three_scene_code("setCamera(0, 1.6, 4, 0, 1.5, 0, 45);") == "h1kaaxlw"
    assert hash_three_scene_code("😀甲") == "h485o5w"
    assert hash_three_scene_code("a") != hash_three_scene_code(" a")


def _fresh_ref_prompt():
    code = "moveActor('甲', 1, 0); setCamera(0, 1.6, 4, 0, 1.5, 0, 45);"
    return {
        "three_scene_code": code,
        "three_shot_ref_image": "/upload/three.png",
        "three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER,
        "three_shot_ref_code_hash": hash_three_scene_code(code),
        "three_shot_ref_actor_color_hash": "map-h1",
    }


def test_is_three_shot_ref_usable_freshness_gates():
    from services.storyboard_reference_prompt_service import is_three_shot_ref_usable

    base = _fresh_ref_prompt()
    assert is_three_shot_ref_usable(base) is True
    assert is_three_shot_ref_usable(base, actor_colors_hash="map-h1") is True

    for patch in (
        {"three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER - 1},
        {"three_shot_ref_capture_ver": None},
        {"three_shot_ref_capture_ver": True},
        {"three_shot_ref_code_hash": "h-stale"},
        {"three_shot_ref_actor_color_hash": ""},
        {"three_shot_ref_actor_color_hash": None},
        {"three_shot_ref_actor_color_hash": "other-map"},
        {"three_shot_ref_image": "  "},
    ):
        assert is_three_shot_ref_usable({**base, **patch}, actor_colors_hash="map-h1") is False

    assert is_three_shot_ref_usable(base, actor_colors_hash="") is False
    assert is_three_shot_ref_usable(base, actor_colors_hash=None) is True
    assert is_three_shot_ref_usable({}) is False

    # visibility 机位不一致同样判过期
    bad_camera = {
        **base,
        "three_shot_actor_visibility": {
            "camera": {"eye": {"x": 9, "y": 1.6, "z": 4}, "target": {"x": 0, "y": 1.5, "z": 0}, "fov": 45},
            "aspect": 16 / 9,
            "actors": {"甲": True},
        },
    }
    assert is_three_shot_ref_usable(bad_camera) is False


def test_append_limb_integrity_guard_appends_and_is_idempotent():
    from services.storyboard_reference_prompt_service import (
        append_limb_integrity_guard,
        append_single_frame_guard,
    )

    guarded = append_limb_integrity_guard("中景：【【赵志高】】左手撑伞，右手推门。")

    assert "肢体结构准确" in guarded
    assert "单个人物只出现两只手" in guarded
    assert guarded.startswith("中景：【【赵志高】】左手撑伞，右手推门。")

    # 幂等：同一 prompt 重复调用不重复追加
    assert append_limb_integrity_guard(guarded) == guarded
    assert guarded.count("单个人物只出现两只手") == 1

    # 空 prompt 原样返回
    assert append_limb_integrity_guard("") == ""
    assert append_limb_integrity_guard("   ") == ""

    # 与单帧守卫可级联且互不重复
    both = append_limb_integrity_guard(append_single_frame_guard("双人同框"))
    assert "单幅静止画面" in both
    assert "单个人物只出现两只手" in both
    assert append_limb_integrity_guard(append_single_frame_guard(both)) == both


def test_append_scene_no_people_guard_appends_and_is_idempotent():
    from services.storyboard_reference_prompt_service import append_scene_no_people_guard

    guarded = append_scene_no_people_guard("完整环境设计参考图，场景：仓库大门。")

    assert "纯环境空镜" in guarded
    assert "不出现任何人物" in guarded
    assert guarded.startswith("完整环境设计参考图，场景：仓库大门。")

    # 幂等：同一 prompt 重复调用不重复追加
    assert append_scene_no_people_guard(guarded) == guarded
    assert guarded.count("纯环境空镜") == 1

    # 空 prompt 原样返回
    assert append_scene_no_people_guard("") == ""
    assert append_scene_no_people_guard("   ") == ""


def test_reference_legend_priority_covers_three_shot_source():
    """three_shot 是主流程的自动机位截图，也必须带参考优先级。

    门窗那句（REFERENCE_PRIORITY_DOOR_NOTE）自 2026-12-08 起改为按需注入：
    只有构图指令含【门窗状态】时才拼，因此默认不带，include_door_note=True 才带。
    """
    three_shot = [{"type": "3D空间构图", "name": "本镜机位", "source_type": "three_shot"}]
    prompt = append_reference_legend("请生成", three_shot)
    assert "参考图使用优先级" in prompt
    assert "不得覆盖 3D 空间的结构、人物位置、门窗位置及开闭状态" in prompt
    assert "不得自行画成敞开" not in prompt
    assert "不得自行画成敞开" in append_reference_legend(
        "请生成", three_shot, include_door_note=True
    )

    location_only = [{"type": "场景", "name": "305室内", "source_type": "location"}]
    assert "参考图使用优先级" not in append_reference_legend("请生成", location_only)


# ---- 构图指令强制注入（2026-12-10 故事板144分镜3：UI 直填生图丢了构图指令，
#      成图左右与 3D 机位相反；任何入口的最终提示词都必须带机位投影）----

_DIRECTIVE = "【构图指令（以 3D 空间的机位和站位为准）】夏朋捷太太位于画面中偏右、爱莉丝·夏朋捷位于画面中偏左。"


def test_ensure_composition_directive_prepends_to_caller_prompt():
    caller = "平视 / 中景，中景：【【夏朋捷太太】】坐扶手沙发左座；【【爱莉丝.夏朋捷】】坐右座。"
    result = ensure_composition_directive(caller, _DIRECTIVE)

    assert result == f"{_DIRECTIVE}\n{caller}"
    assert result.startswith("【构图指令")


def test_ensure_composition_directive_replaces_caller_directive_line():
    """调用方自带旧/自造指令行时整行换成最新指令，同一提示词只留一份。"""
    stale = "【构图指令（旧机位）】夏朋捷太太位于画面左侧。"
    caller = f"中景两人\n{stale}\n参考图说明：图1是3D空间构图：本镜机位视角。"
    result = ensure_composition_directive(caller, _DIRECTIVE)

    assert result.count("【构图指令") == 1
    assert stale not in result
    assert result.startswith(_DIRECTIVE)
    assert "中景两人" in result
    assert "参考图说明：图1是3D空间构图：本镜机位视角。" in result


def test_ensure_composition_directive_without_directive_is_noop():
    """无 3D 空间 / 商业能力不可用时没有构图指令，调用方提示词原样返回。"""
    caller = "中景两人"
    assert ensure_composition_directive(caller, "") == caller
    assert ensure_composition_directive(caller, None) == caller
    assert ensure_composition_directive(caller, "   ") == caller


def test_ensure_composition_directive_handles_empty_and_directive_only_prompt():
    assert ensure_composition_directive("", _DIRECTIVE) == _DIRECTIVE
    assert ensure_composition_directive(None, _DIRECTIVE) == _DIRECTIVE
    assert ensure_composition_directive(_DIRECTIVE, _DIRECTIVE) == _DIRECTIVE
