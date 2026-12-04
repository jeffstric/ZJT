"""MiniMax H3 提示词优化：变体判定、模板组装、结构校验与 extra_config 合并。"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from config.constant import (
    H3_PROMPT_OPTIMIZE_VARIANT_FL2VA,
    H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
    H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
    H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
)
from config.unified_config import DriverKey
from task.pipeline_drivers.h3_prompt_optimize_driver import H3PromptOptimizePipelineDriver
from task.pipeline_drivers.h3_prompt_optimize_util import (
    assign_h3_keyframe_ref_pictures,
    build_h3_optimize_user_message,
    has_quoted_dialogue,
    h3_slot_source_prompt,
    kfref_required_clauses,
    load_h3_prompt_template,
    merge_h3_prompt_extra_config,
    parse_h3_optimize_kfref_output,
    strip_h3_silent_audio_refs,
    strip_leading_json_object,
    parse_storyboard_dialogue_model,
    resolve_h3_prompt_variant,
    ref2va_marked_frame_clauses,
    validate_h3_optimized_prompt,
)


def test_first_frame_only_is_i2va():
    tool = SimpleNamespace(image_path="/a.png", reference_images=None, extra_config=None)
    assert resolve_h3_prompt_variant(tool) == H3_PROMPT_OPTIMIZE_VARIANT_I2VA


def test_first_and_last_frame_is_fl2va():
    tool = SimpleNamespace(image_path="/a.png,/b.png", reference_images=None, extra_config=None)
    assert resolve_h3_prompt_variant(tool) == H3_PROMPT_OPTIMIZE_VARIANT_FL2VA


def test_no_image_returns_none():
    tool = SimpleNamespace(image_path="", reference_images=None, extra_config=None)
    assert resolve_h3_prompt_variant(tool) is None


def test_reference_task_key_is_ref2va():
    """参考生视频：有任一参考资产（图/视频/音频）即为 Ref2VA"""
    tool = SimpleNamespace(
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path="v1.mp4",
        audio_path="a1.wav",
        extra_config=None,
    )
    assert resolve_h3_prompt_variant(tool, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO) == H3_PROMPT_OPTIMIZE_VARIANT_REF2VA


def test_reference_task_key_without_assets_returns_none():
    """参考生视频：只认参考资产，image_path 首尾帧不触发 Ref2VA"""
    tool = SimpleNamespace(
        image_path="a.png",
        reference_images=None,
        video_path=None,
        audio_path=None,
        extra_config=None,
    )
    assert resolve_h3_prompt_variant(tool, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO) is None


def test_ref2va_message_lists_assets_and_duration():
    message = build_h3_optimize_user_message(
        "两个人在房间里跳舞",
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        8,
        template="GUIDE",
        ref_counts={"images": 3, "videos": 1, "audios": 1},
    )
    assert "GUIDE" in message
    assert "8.00" in message
    assert "3 张输入参考图片" in message
    assert "<picture_1>~<picture_3>" in message
    assert "1 个输入参考视频" in message
    assert "1 个输入参考音频" in message
    assert "两个人在房间里跳舞" in message


def test_ref2va_template_selected_by_variant():
    template = load_h3_prompt_template(H3_PROMPT_OPTIMIZE_VARIANT_REF2VA)
    assert "subject_definitions" in template
    assert "retention_analysis" in template
    assert "Ref2VA" in template


def test_validate_ref2va():
    ref2va = (
        "subject_definitions: <subject_1> is the woman in <picture_1>.\n\n"
        "summary: [reference generation] The target video shows <subject_1> dancing.\n\n"
        "retention_analysis: <subject_1> (appears in [Shot 1]): fully_preserved - kept.\n\n"
        "detailed_description: [Shot 1] ...\n\n"
        "overall_soundscape: quiet\n\n"
        "non_diegetic_music: N/A"
    )
    assert validate_h3_optimized_prompt(ref2va, H3_PROMPT_OPTIMIZE_VARIANT_REF2VA)
    assert not validate_h3_optimized_prompt("just a shot", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA)
    # 缺任一六段字段不通过
    assert not validate_h3_optimized_prompt(
        ref2va.replace("non_diegetic_music: N/A", ""), H3_PROMPT_OPTIMIZE_VARIANT_REF2VA
    )


def test_user_message_keeps_original_and_guide():
    original = "镜头缓推，女主转头微笑"
    message = build_h3_optimize_user_message(
        original,
        H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
        5,
        template="GUIDE_BODY",
    )
    assert "GUIDE_BODY" in message
    assert "首帧图" in message
    assert original in message
    assert "I2VA" in load_h3_prompt_template()
    assert "FL2VA" in load_h3_prompt_template()
    assert "T2VA" not in load_h3_prompt_template() or "Do not invent T2VA" in load_h3_prompt_template()


def test_fl2va_message_includes_duration():
    message = build_h3_optimize_user_message(
        "walk forward",
        H3_PROMPT_OPTIMIZE_VARIANT_FL2VA,
        8,
        template="GUIDE",
    )
    assert "8.00" in message
    assert "尾帧图" in message


def test_user_message_includes_fidelity_note_for_quoted_chinese_dialogue():
    """引号内中文对话：点名片段 + 条件式保真指令（线上案例：说：“原来是这样！”）"""
    message = build_h3_optimize_user_message(
        "镜头拉进，女主思考过程中，突然顿悟，说：“原来是这样！”",
        H3_PROMPT_OPTIMIZE_VARIANT_FL2VA,
        5,
        template="GUIDE",
    )
    assert "引号包裹的 Chinese 片段" in message
    assert '- "原来是这样！"' in message
    assert "[Chinese]" in message
    assert "严禁翻译或改写" in message
    # 条件式措辞：角色判断交给 LLM，而非断言引号内容必为对话
    assert "若它们是角色说出的台词" in message
    assert "描述性用法" in message


def test_user_message_fidelity_note_covers_emphasis_quotes():
    """引号表强调/术语（非对话）同样出现指令，但措辞为条件式，由 LLM 判断"""
    message = build_h3_optimize_user_message(
        "女主做出“思考”的动作",
        H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
        5,
        template="GUIDE",
    )
    assert '- "思考"' in message
    assert "描述性用法" in message


def test_user_message_no_fidelity_note_for_plain_prompts():
    """纯英文、无引号中文、空 prompt 不追加保真点名指令，但追加禁止虚构对白提示"""
    for original in ("walk forward, she smiles", "镜头缓推，女主转头微笑", ""):
        message = build_h3_optimize_user_message(
            original,
            H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
            5,
            template="GUIDE",
        )
        assert "引号包裹的" not in message
        assert "严禁虚构" in message
        assert "不得出现 <d> 标签" in message


def test_user_message_no_dialogue_note_for_timbre_only_prompt():
    """线上案例 ai_tools 231:原文仅音色参考无台词,注入反幻觉提示,禁止 LLM 虚构 <d> 对白"""
    message = build_h3_optimize_user_message(
        "参考音频说明：音频1是角色：李卫国的音色样本，角色说话时请保持相同音色。",
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        5,
        template="GUIDE",
    )
    assert "严禁虚构" in message
    assert "音色参考仅约束" in message
    assert "不得出现 <d> 标签" in message
    # 反幻觉提示位于指令区，原文仍完整附在消息末尾
    assert message.rstrip().endswith("角色说话时请保持相同音色。")


def test_user_message_adds_voice_casting_instruction_with_fingerprint():
    """原文携带「角色音色说明」（voice_desc 声学指纹）时追加配音规格指令"""
    original = (
        "赵志高瞪着李保国说：“你看看你扫得什么地！”\n\n"
        "角色音色说明：赵志高的音色特征：45岁左右的男性，声音低沉沙哑，音量洪亮，语速缓慢。"
    )
    for variant in (
        H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
        H3_PROMPT_OPTIMIZE_VARIANT_FL2VA,
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
    ):
        message = build_h3_optimize_user_message(
            original, variant, 5, template="GUIDE",
            keyframe_slots=None, ref_counts={"images": 2, "videos": 0, "audios": 0},
        )
        assert "角色配音规格" in message, variant
        assert "禁止增删或改写" in message, variant
        assert "不要抄进最终提示词" in message, variant
        # 原文（含指纹说明块）完整附在消息末尾
        assert message.rstrip().endswith("语速缓慢。")


def test_user_message_skips_voice_casting_instruction_without_fingerprint():
    """原文没有指纹说明块时不追加配音指令（旧任务/非 H3 注入链路零变化）"""
    message = build_h3_optimize_user_message(
        "女主说：“原来是这样！”",
        H3_PROMPT_OPTIMIZE_VARIANT_FL2VA,
        5,
        template="GUIDE",
    )
    assert "角色配音规格" not in message


def test_h3_templates_carry_voice_casting_rules():
    """三个模板都有 Voice casting 段：指纹特征转写进说话句、说明块不抄进结果"""
    for variant in (
        H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
    ):
        guide = load_h3_prompt_template(variant)
        assert "Voice casting" in guide, variant
        assert "never drop, soften, or invent traits" in guide, variant
        assert "casting input only" in guide, variant


def test_strip_leading_json_object_variants():
    """非 KFRef 变体的防御剥离：模型偶发自发的判断性 JSON 前缀被剥掉，其余原样"""
    # 首行 JSON 对象被剥，正文保留
    assert strip_leading_json_object('{"has_dialogue": false}\n六段正文') == '六段正文'
    # 无 JSON 前缀原样
    assert strip_leading_json_object('六段正文') == '六段正文'
    # 首行非法 JSON（非闭合）原样保留
    assert strip_leading_json_object('{abc\n正文') == '{abc\n正文'
    # 首行 JSON 数组（非对象）原样保留
    assert strip_leading_json_object('[1, 2]\n正文') == '[1, 2]\n正文'
    # 整体就是一个 JSON 对象（无正文）→ 剥后为空
    assert strip_leading_json_object('{"has_dialogue": true}') == ''
    # 整体就是一个 JSON 对象（无正文）→ 剥后为空
    assert strip_leading_json_object('{"has_dialogue": true}') == ''


def test_fidelity_note_language_tag_japanese_and_korean():
    """假名→[Japanese]，谚文→[Korean]，标签按片段字符集自适应"""
    japanese = build_h3_optimize_user_message(
        "彼は「そうだったのか！」と叫んだ",
        H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
        5,
        template="GUIDE",
    )
    assert "[Japanese]" in japanese
    assert '- "そうだったのか！"' in japanese

    korean = build_h3_optimize_user_message(
        "그녀는 “안녕!”라고 말했다",
        H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
        5,
        template="GUIDE",
    )
    assert "[Korean]" in korean
    assert '- "안녕!"' in korean


def test_system_prompt_requires_dialogue_fidelity():
    """system prompt 不再要求整段全英文：对话/歌词保留原语言；可见文字不进 <d>"""
    from task.pipeline_drivers.h3_prompt_optimize_driver import _SYSTEM_PROMPT
    assert "never" in _SYSTEM_PROMPT and "translate" in _SYSTEM_PROMPT
    # <d> 只放说出的内容；可见文字（背景板/横幅）用英文双引号写进描述
    assert "spoken or sung" in _SYSTEM_PROMPT
    assert "never inside <d>" in _SYSTEM_PROMPT
    assert "Output only the final English prompt" not in _SYSTEM_PROMPT


def test_validate_i2va_and_fl2va():
    i2va = (
        "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
        "integrated_multimodal_description: [Shot 1] hello\n\n"
        "overall_soundscape: rain\n\n"
        "non_diegetic_music: N/A"
    )
    fl2va = (
        "How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the 8.00-second mark of the target video.\n\n"
        "integrated_multimodal_description: [Shot 1] hello\n\n"
        "overall_soundscape: rain\n\n"
        "non_diegetic_music: N/A"
    )
    assert validate_h3_optimized_prompt(i2va, H3_PROMPT_OPTIMIZE_VARIANT_I2VA)
    assert not validate_h3_optimized_prompt(i2va, H3_PROMPT_OPTIMIZE_VARIANT_FL2VA)
    assert validate_h3_optimized_prompt(fl2va, H3_PROMPT_OPTIMIZE_VARIANT_FL2VA)
    assert not validate_h3_optimized_prompt("just a shot", H3_PROMPT_OPTIMIZE_VARIANT_I2VA)


def test_merge_extra_config_keeps_first_original():
    first = merge_h3_prompt_extra_config(
        {"resolution": "720P"},
        original_prompt="old",
        optimized_prompt="new",
        variant="I2VA",
        fallback=False,
    )
    second = merge_h3_prompt_extra_config(
        first,
        original_prompt="changed",
        optimized_prompt="newer",
        variant="I2VA",
        fallback=True,
    )
    import json
    data = json.loads(second)
    assert data["original_prompt"] == "old"
    assert data["h3_prompt_optimize"]["optimized_prompt"] == "newer"
    assert data["h3_prompt_optimize"]["fallback"] is True
    assert data["resolution"] == "720P"


def test_merge_extra_config_stores_has_dialogue_flag():
    """KFRef 成功优化存 LLM 判断；回退原文存 None（驱动回退正则兜底）。"""
    import json
    ok = json.loads(merge_h3_prompt_extra_config(
        None,
        original_prompt="原文",
        optimized_prompt="rewritten",
        variant="KFRef",
        fallback=False,
        has_dialogue=False,
    ))
    assert ok["h3_prompt_optimize"]["has_dialogue"] is False

    fallback = json.loads(merge_h3_prompt_extra_config(
        None,
        original_prompt="原文",
        optimized_prompt="原文",
        variant="KFRef",
        fallback=True,
    ))
    assert fallback["h3_prompt_optimize"]["has_dialogue"] is None


def test_parse_h3_optimize_kfref_output():
    """首行 JSON 头协议：代码强校验格式，格式正确才提取正文作为视频提示词。"""
    body = "<Picture 1> is the EXACT starting key frame at 0.00 seconds.\n\n[Shot 1] ..."
    prompt, flag = parse_h3_optimize_kfref_output('{"has_dialogue": false}\n\n' + body)
    assert prompt == body
    assert flag is False
    prompt, flag = parse_h3_optimize_kfref_output('{"has_dialogue": true}\n' + body)
    assert prompt == body
    assert flag is True
    # 额外字段忽略；围栏包裹先剥再解析
    prompt, _ = parse_h3_optimize_kfref_output('```{"has_dialogue": false, "extra": 1}\n\n' + body + "\n```")
    assert prompt == body
    # 头后正文又被包进围栏：剥掉围栏再返回，围栏不得残留进最终提示词
    prompt, _ = parse_h3_optimize_kfref_output('{"has_dialogue": false}\n\n```text\n' + body + "\n```")
    assert prompt == body
    assert "```" not in prompt
    # 各类非法格式整条拒绝：(None, None) 触发重试，两次失败回退原文
    for bad in (
        "",                                     # 空
        "no header\n\n" + body,                 # 首行不是 JSON
        '["has_dialogue"]\n\n' + body,          # 非 dict
        '{"dialogue": true}\n\n' + body,        # 缺 has_dialogue
        '{"has_dialogue": "yes"}\n\n' + body,   # 非布尔
        '{"has_dialogue": null}\n\n' + body,    # null 不是布尔
        '{"has_dialogue": true}\n\n   ',        # 头后无正文
    ):
        assert parse_h3_optimize_kfref_output(bad) == (None, None), bad


def _kfref_ok_body(audio_line: str = "") -> str:
    return (
        "<Picture 1> is the EXACT starting key frame at 0.00 seconds.\n\n"
        + audio_line
        + "[Shot 1] The older man sweeps the ground. Ambient sound of footsteps only."
    )


def test_optimize_kfref_returns_dialogue_flag_from_header():
    driver = H3PromptOptimizePipelineDriver()
    driver.logger = MagicMock()
    slots = assign_h3_keyframe_ref_pictures(["first.png"], "图1是首帧。")

    async def fake_llm(original, variant, duration, step_params, image_data_urls=None):
        return '{"has_dialogue": false}\n\n' + _kfref_ok_body()

    driver._call_llm = fake_llm
    optimized, fallback, error, flag = asyncio.run(driver._optimize(
        "无对白，只有扫帚声", H3_PROMPT_OPTIMIZE_VARIANT_KF_REF, 5.0, {"keyframe_slots": slots},
    ))
    assert fallback is False and error is None
    assert flag is False
    assert optimized.startswith("<Picture 1> is the EXACT starting key frame")

    async def fake_llm_spoken(original, variant, duration, step_params, image_data_urls=None):
        return '{"has_dialogue": true}\n\n' + _kfref_ok_body(
            "<Audio 1> is the voice-timbre reference for the older man in <Picture 2> (S1): "
            "it provides voice timbre, vocal identity, speaking tone, rhythm, intonation, and lip-sync pacing.\n\n"
        )

    driver._call_llm = fake_llm_spoken
    _, fallback, _, flag = asyncio.run(driver._optimize(
        "李卫国说「今天到此为止」", H3_PROMPT_OPTIMIZE_VARIANT_KF_REF, 5.0, {"keyframe_slots": slots},
    ))
    assert fallback is False
    assert flag is True


def test_optimize_kfref_falls_back_when_header_or_forbid_fails():
    driver = H3PromptOptimizePipelineDriver()
    driver.logger = MagicMock()
    slots = assign_h3_keyframe_ref_pictures(["first.png"], "图1是首帧。")
    calls = {"n": 0}

    # LLM 不守协议（无 JSON 头）：两次都失败 → 回退原文，has_dialogue=None
    async def no_header(original, variant, duration, step_params, image_data_urls=None):
        calls["n"] += 1
        return _kfref_ok_body()

    driver._call_llm = no_header
    optimized, fallback, error, flag = asyncio.run(driver._optimize(
        "原文", H3_PROMPT_OPTIMIZE_VARIANT_KF_REF, 5.0, {"keyframe_slots": slots},
    ))
    assert fallback is True and flag is None
    assert optimized == "原文" and calls["n"] == 2

    # 判无台词却仍写 <Audio 1>：删掉该句，槽位原句还在则采用，不回退原文
    async def says_false_but_writes_audio(original, variant, duration, step_params, image_data_urls=None):
        return '{"has_dialogue": false}\n\n' + _kfref_ok_body(
            "<Audio 1> is a reference audio for voice timbre.\n\n"
        )

    driver._call_llm = says_false_but_writes_audio
    optimized, fallback, error, flag = asyncio.run(driver._optimize(
        "无对白原文", H3_PROMPT_OPTIMIZE_VARIANT_KF_REF, 5.0, {"keyframe_slots": slots},
    ))
    assert fallback is False and error is None and flag is False
    assert "<audio" not in optimized.lower()
    assert optimized.startswith("<Picture 1> is the EXACT starting key frame")


def test_step_configs_pass_image_prompt_note_for_kfref():
    """extra_config.image_prompt_note → KFRef 步骤参数；其他变体不携带。"""
    from task.pipeline_drivers import PipelineDriverFactory

    kfref_tool = SimpleNamespace(
        prompt="图1是首帧",
        image_path=None,
        reference_images='["first.png"]',
        extra_config=json.dumps({"image_mode": "multi_reference", "image_prompt_note": "左侧是李卫国"}),
        duration=5,
        video_path=None,
        audio_path=None,
    )
    with patch('task.pipeline_drivers.get_dynamic_config_value', return_value=True):
        configs = PipelineDriverFactory.build_h3_prompt_optimize_step_configs(
            kfref_tool, task_key="minimax_h3_keyframe_ref_to_video",
        )
    assert len(configs) == 1
    assert configs[0]["params"]["image_prompt_note"] == "左侧是李卫国"

    no_note_tool = SimpleNamespace(
        prompt="图1是首帧",
        image_path=None,
        reference_images='["first.png"]',
        extra_config=json.dumps({"image_mode": "multi_reference"}),
        duration=5,
        video_path=None,
        audio_path=None,
    )
    with patch('task.pipeline_drivers.get_dynamic_config_value', return_value=True):
        configs = PipelineDriverFactory.build_h3_prompt_optimize_step_configs(
            no_note_tool, task_key="minimax_h3_keyframe_ref_to_video",
        )
    assert "image_prompt_note" not in configs[0]["params"]


def test_parse_storyboard_dialogue_model_object():
    cfg = json.dumps({'selectedLlmModel': {'model': 'qwen-plus', 'vendor_id': 5}})
    assert parse_storyboard_dialogue_model(cfg) == ('qwen-plus', 5)


def test_parse_storyboard_dialogue_model_string():
    cfg = json.dumps({'selectedLlmModel': 'gemini-3-flash-preview'})
    assert parse_storyboard_dialogue_model(cfg) == ('gemini-3-flash-preview', None)


def test_parse_storyboard_dialogue_model_missing():
    assert parse_storyboard_dialogue_model(None) is None
    assert parse_storyboard_dialogue_model('{}') is None


@patch('llm.llm_client_factory.is_llm_client_configured', return_value=True)
@patch('llm.llm_client_factory.get_llm_client')
@patch('config.config_util.get_dynamic_config_value')
def test_resolve_prefers_chat_model(mock_config, mock_get_client, mock_configured):
    """优先使用 step.params 的对话模型（storyboard 用户个性化选择）"""
    mock_config.return_value = 'deepseek-v4-flash'
    model, vendor_id = H3PromptOptimizePipelineDriver.resolve_h3_optimize_model(
        {'chat_model': 'qwen-plus', 'chat_vendor_id': 5}
    )
    assert model == 'qwen-plus'
    assert vendor_id == 5
    mock_get_client.assert_called_once_with('qwen-plus', vendor_id=5)


def test_keyframe_ref_two_images_is_kfref_not_fl2va():
    """两张参考图不能掉进 FL2VA，否则 Picture 2 会被写成尾帧。"""
    tool = SimpleNamespace(
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        tool, task_key=DriverKey.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_KF_REF


def test_reference_task_with_keyframe_ref_impl_dispatches_by_marks():
    """type=37 + implementation=100（首帧参考混合实现方，类型 37 默认）按点名分派

    提示词点名「图N是首帧/尾帧」→ KFRef 变体（锚点 EXACT 校验 + 槽位锁帧）；
    没点名 → 同一混合 webapp 全参考图模式，走 Ref2VA 变体（与 impl=67 同路）。
    """
    named = SimpleNamespace(
        type=37,
        implementation=100,
        prompt="图1是首帧，图3是尾帧。",
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        named, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_KF_REF

    unnamed = SimpleNamespace(
        type=37,
        implementation=100,
        prompt="一只猫在草地上奔跑",
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        unnamed, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_REF2VA


def test_reference_task_with_keyframe_ref_impl_and_mention_token_is_kfref():
    """agent 链路原文保留 @首帧图 token（排图结果不回传）：token 命中同样走 KFRef"""
    tool = SimpleNamespace(
        type=37,
        implementation=100,
        prompt="从 @首帧图 走到 @尾帧图。",
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        tool, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_KF_REF


def test_reference_task_with_compshare_kfref_impl_dispatches_by_marks():
    """优云智算 kfref（134，继承仙宫云混合 webapp）与 100/130 同口径按点名分派。

    实现方 2026-11-27 起搁置出选择列表，但驱动已注册、偏好可锁定：点名首尾帧
    必须走 KFRef（槽位锁帧），不能掉进任务键分支被硬分派 Ref2VA。
    """
    named = SimpleNamespace(
        type=37,
        implementation=134,
        prompt="图1是首帧，图3是尾帧。",
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        named, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_KF_REF

    unnamed = SimpleNamespace(
        type=37,
        implementation=134,
        prompt="一只猫在草地上奔跑",
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        unnamed, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_REF2VA


def test_reference_task_without_impl_id_falls_back_to_task_key():
    """旧行（implementation=0）按任务键兜底：37 → Ref2VA，50 → KFRef"""
    tool = SimpleNamespace(
        type=37,
        implementation=0,
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        tool, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_REF2VA
    legacy = SimpleNamespace(
        type=50,
        implementation=0,
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        legacy, task_key=DriverKey.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_KF_REF


def test_unknown_impl_id_falls_back_to_task_key():
    """implementation id 反查失败（实现方已下线）：忽略 id，走任务键"""
    tool = SimpleNamespace(
        type=37,
        implementation=99999,
        image_path=None,
        reference_images='["a.png", "b.png"]',
        video_path=None,
        audio_path=None,
        extra_config='{"image_mode": "multi_reference"}',
    )
    assert resolve_h3_prompt_variant(
        tool, task_key=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO
    ) == H3_PROMPT_OPTIMIZE_VARIANT_REF2VA


def test_assign_keyframe_ref_pictures():
    """六槽矩阵：首帧固定 P1、尾帧固定 P6，中间 P2~P5 参考；没点名全参考"""
    both = assign_h3_keyframe_ref_pictures(
        ["first.png", "ref.png", "last.png"],
        "图1是首帧，图2是林月，图3是尾帧。",
    )
    assert both["picture_1"] == "first.png" and both["roles"]["picture_1"] == "start"
    assert both["picture_2"] == "ref.png" and both["roles"]["picture_2"] == "reference"
    assert all(both["roles"][f"picture_{i}"] == "empty" for i in (3, 4, 5))
    assert both["picture_6"] == "last.png" and both["roles"]["picture_6"] == "end"
    assert both["unused_urls"] == []

    only_first = assign_h3_keyframe_ref_pictures(
        ["first.png", "ref1.png", "ref2.png"],
        "图1是首帧，图2是甲，图3是乙。",
    )
    assert only_first["picture_1"] == "first.png" and only_first["roles"]["picture_1"] == "start"
    assert only_first["picture_2"] == "ref1.png" and only_first["picture_3"] == "ref2.png"
    assert all(only_first["roles"][f"picture_{i}"] == "reference" for i in (2, 3))
    assert all(only_first["roles"][f"picture_{i}"] == "empty" for i in (4, 5, 6))
    assert only_first["unused_urls"] == []

    only_last = assign_h3_keyframe_ref_pictures(
        ["ref.png", "last.png"],
        "图2是尾帧。",
    )
    assert only_last["picture_1"] == "ref.png" and only_last["roles"]["picture_1"] == "reference"
    assert only_last["picture_6"] == "last.png" and only_last["roles"]["picture_6"] == "end"

    no_mark = assign_h3_keyframe_ref_pictures(
        ["a.png", "b.png", "c.png", "d.png", "e.png", "f.png"],
        "一只猫在草地上奔跑。",
    )
    assert [no_mark[f"picture_{i}"] for i in range(1, 7)] == ["a.png", "b.png", "c.png", "d.png", "e.png", "f.png"]
    assert all(no_mark["roles"][f"picture_{i}"] == "reference" for i in range(1, 7))

    overloaded = assign_h3_keyframe_ref_pictures(
        ["a.png", "b.png", "c.png", "d.png", "e.png", "f.png", "g.png", "h.png"],
        "一只猫在草地上奔跑。",
    )
    assert overloaded["unused_urls"] == ["g.png", "h.png"]

    named_overload = assign_h3_keyframe_ref_pictures(
        ["first.png", "r1.png", "r2.png", "r3.png", "r4.png", "r5.png", "last.png"],
        "图1是首帧，图7是尾帧。",
    )
    assert named_overload["picture_1"] == "first.png"
    assert [named_overload[f"picture_{i}"] for i in (2, 3, 4, 5)] == ["r1.png", "r2.png", "r3.png", "r4.png"]
    assert named_overload["picture_6"] == "last.png"
    assert named_overload["unused_urls"] == ["r5.png"]


def test_kfref_instruction_uses_real_slots_and_capital_picture():
    slots = assign_h3_keyframe_ref_pictures(
        ["first.png", "ref.png", "last.png"],
        "图1是首帧，图3是尾帧。",
    )
    message = build_h3_optimize_user_message(
        "从首帧走到尾帧，林月说「快到了」",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        6,
        template="GUIDE",
        ref_counts={"images": 3, "videos": 1, "audios": 1},
        keyframe_slots=slots,
    )
    # 前缀基础由代码按图槽事实写死；audio reference 段由 LLM 按台词判断自选
    assert "类型前缀基础为 [keyframe completion + reference generation]" in message
    assert " + audio reference" in message
    assert "<Picture 1> is the EXACT starting key frame at 0.00 seconds." in message
    assert "<Picture 6> is the EXACT ending key frame at 6.00 seconds (ref_image6)." in message
    picture2 = next(line for line in message.splitlines() if "<Picture 2>" in line)
    assert "not an ending key frame" in picture2
    assert "尾帧" not in picture2
    assert "last frame" not in picture2.lower()
    assert "<video_N>" in message
    assert "不要把起始姿势写成结尾姿势" in message
    kfref_guide = load_h3_prompt_template(H3_PROMPT_OPTIMIZE_VARIANT_KF_REF)
    assert "subject_definitions:" not in kfref_guide
    assert "mandatory keyframe sentence" in kfref_guide
    assert "subject_definitions" in load_h3_prompt_template(H3_PROMPT_OPTIMIZE_VARIANT_REF2VA)


def test_kfref_instruction_names_second_audio_when_two_are_present():
    slots = assign_h3_keyframe_ref_pictures(
        ["first.png", "ref.png", "last.png"],
        "图1是首帧，图3是尾帧。",
    )
    message = build_h3_optimize_user_message(
        "两段音色，赵志高呵斥「李保国！」",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        10,
        template="GUIDE",
        ref_counts={"images": 3, "videos": 0, "audios": 3},
        keyframe_slots=slots,
    )
    # 3 路截断到 2：指令给「可用 2 路」事实与绑定句骨架，只给说话人写声明
    assert "有 2 个可用参考音频。第一段是 <Audio 1>，第二段是 <Audio 2>" in message
    assert "voice-timbre reference for <该说话人在画面中的具体描述> (S1)" in message
    assert "只给实际开口说话的角色写绑定句" in message
    assert "原文没有台词：不写任何 <Audio N>" in message
    assert "不要写 <Audio 3>" in message
    # 模板同步：未声明的音频不上传
    guide = load_h3_prompt_template(H3_PROMPT_OPTIMIZE_VARIANT_KF_REF)
    assert "only for each character who actually speaks" in guide
    assert "without a binding sentence are not uploaded" in guide
    # 输出协议段：首行 JSON 头由代码强校验
    assert '{"has_dialogue": true} 或 {"has_dialogue": false}' in message
    assert "Speaker binding rules" in guide
    assert "Never use a bare position word alone" in guide
    assert "mean nothing to the video model" in guide
    assert "ambient and environmental sound" in guide
    assert "voice-timbre reference only. Do not copy" not in guide


def test_kfref_audio_sentence_depends_on_spoken_lines():
    slots = assign_h3_keyframe_ref_pictures(["first.png", "ref.png"], "图1是首帧。")
    # 0 路音频（注入跳过/无角色音色）：无论 LLM 判有无台词，都不写任何 <Audio N>
    zero_audio = build_h3_optimize_user_message(
        "参考音频说明：音频1是角色：李卫国的音色样本，角色说话时请保持相同音色。",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        10,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 0},
        keyframe_slots=slots,
    )
    assert "没有可用参考音频：无论原文有无台词，都不要写任何 <Audio N>。" in zero_audio
    assert "类型前缀基础为 [keyframe completion + reference generation]" in zero_audio

    # 有 2 路音频：条件式指令让 LLM 先判台词再选句式（语义判断不在这层做）
    two_audio = build_h3_optimize_user_message(
        "参考音频说明：音频1是角色：李卫国的音色样本，角色说话时请保持相同音色。",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        10,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 2},
        keyframe_slots=slots,
    )
    assert "先判断原文有没有角色说出或唱出的台词" in two_audio
    assert "店名/标语" in two_audio
    assert "原文没有台词：不写任何 <Audio N>" in two_audio
    # 只给开口说话的角色写绑定句：未声明的音频不上传（单人镜头不挂第二路）
    assert "只给实际开口说话的角色写绑定句" in two_audio
    assert "编号取音色说明「音频N是角色：X」中该角色对应的音频号" in two_audio
    assert "不说话的角色不写绑定句；未写绑定句的音频不会上传" in two_audio

    # Ref2VA 不出现 KFRef 的条件式音频指令，但 2026-10 起同走 JSON 头协议（语义判台词）
    ref2va = build_h3_optimize_user_message(
        "参考音频说明：音频1是角色：李卫国的音色样本，角色说话时请保持相同音色。",
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        5,
        template="GUIDE",
        ref_counts={"images": 1, "videos": 0, "audios": 1},
    )
    assert "先判断原文有没有角色说出或唱出的台词" not in ref2va
    assert "has_dialogue" in ref2va
    assert "画面可见文字不算台词" in ref2va


def test_kfref_instruction_carries_image_prompt_note():
    """分镜画面构成作为绑定原料进指令；无 note 时指令自动降级（不出现原料块）。"""
    slots = assign_h3_keyframe_ref_pictures(["first.png", "ref.png"], "图1是首帧。")
    with_note = build_h3_optimize_user_message(
        "赵志高在右侧呵斥",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        5,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 1},
        keyframe_slots=slots,
        image_prompt_note="李卫国穿灰色工装站在画面左侧，赵志高在右侧",
    )
    assert "绑定原料（生成本分镜图片所用的画面构成，含人物站位与外观）" in with_note
    assert "李卫国穿灰色工装站在画面左侧" in with_note
    without_note = build_h3_optimize_user_message(
        "赵志高在右侧呵斥",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        5,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 1},
        keyframe_slots=slots,
    )
    assert "绑定原料" not in without_note
    assert "说话人绑定规则" in without_note


def test_has_quoted_dialogue_shared_gate():
    """音色注入、KFRef 驱动与优化共用的无对白判断口径。"""
    assert has_quoted_dialogue("林月说「今天到此为止」。")
    assert has_quoted_dialogue('他说："走吧"')
    assert not has_quoted_dialogue("无对白，只有扫帚和脚步声。")
    assert not has_quoted_dialogue("参考音频说明：音频1是角色：李卫国的音色样本，角色说话时请保持相同音色。")
    assert not has_quoted_dialogue("")
    assert not has_quoted_dialogue(None)  # type: ignore[arg-type]


def test_kfref_instruction_omits_the_unused_keyframe_sentence():
    first_only = assign_h3_keyframe_ref_pictures(["first.png", "ref.png"], "图1是首帧。")
    first_message = build_h3_optimize_user_message(
        "只有首帧",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        5,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 0},
        keyframe_slots=first_only,
    )
    assert "<Picture 1> is the EXACT starting key frame at 0.00 seconds." in first_message
    assert "EXACT ending key frame" not in first_message
    assert "不要把起始姿势写成结尾姿势" not in first_message

    last_only = assign_h3_keyframe_ref_pictures(["ref.png", "last.png"], "图2是尾帧。")
    last_message = build_h3_optimize_user_message(
        "只有尾帧",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        10,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 0},
        keyframe_slots=last_only,
    )
    assert "EXACT starting key frame" not in last_message
    assert "<Picture 6> is the EXACT ending key frame at 10.00 seconds (ref_image6)." in last_message


def test_kfref_instruction_start_keyframe_timeline_rule():
    """首帧在场规则：首帧图外的角色必须写明入画时刻，禁止 throughout 全程在场。

    事故 ai_tools 13131（2026-10-31）：首帧图只有一人，优化结果却把第二个角色写成
    「stays silent throughout」，视频模型第 0 帧就生成双人构图，推翻首帧句。
    """
    first_only = assign_h3_keyframe_ref_pictures(["first.png", "ref.png"], "图1是首帧。")
    message = build_h3_optimize_user_message(
        "王福成说「说啥？」",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        5,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 0},
        keyframe_slots=first_only,
    )
    assert "0.00 秒的画面只允许出现起始关键帧图里可见的人物" in message
    assert "walks into frame around the 2-second mark" in message
    assert "stays silent throughout" in message
    assert "不要在开头安排切镜" in message

    # 只有尾帧时不存在起始关键帧，不注入该规则
    last_only = assign_h3_keyframe_ref_pictures(["ref.png", "last.png"], "图2是尾帧。")
    last_message = build_h3_optimize_user_message(
        "只有尾帧",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        5,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 0},
        keyframe_slots=last_only,
    )
    assert "起始关键帧图里可见的人物" not in last_message

    # 全局指南同步携带同口径英文规则
    guide = load_h3_prompt_template(H3_PROMPT_OPTIMIZE_VARIANT_KF_REF)
    assert "Only the people visible in the starting key frame may appear at 0.00 seconds" in guide
    assert "walks into frame around the 2-second mark" in guide


def test_kfref_instruction_preserves_camera_directives():
    """镜头指令保留规则常驻：原文带固定/推拉等镜头描述时必须原样遵守（ai_tools 13134）。

    事故：原文「固定镜头」被优化结果改写成 pushes in slowly，视频模型照做。
    规则常驻指令由 LLM 按原文判断有无镜头描述，代码不做关键词枚举。
    """
    slots = assign_h3_keyframe_ref_pictures(["first.png", "ref.png"], "图1是首帧。")
    message = build_h3_optimize_user_message(
        "固定镜头\r\n王福成说「说啥？」",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        5,
        template="GUIDE",
        ref_counts={"images": 2, "videos": 0, "audios": 0},
        keyframe_slots=slots,
    )
    assert "镜头指令保留" in message
    assert "static locked-off shot" in message
    assert "通过人物走位和动作实现，不通过镜头运动实现" in message
    # 无尾帧：固定镜头不让位，规则里写明例外只挂结束关键帧
    assert "存在结束关键帧时例外" in message
    assert "不要把起始姿势写成结尾姿势" not in message

    # 有尾帧时规则仍在，且与 end_override 并存（首尾帧过渡优先）
    both_slots = assign_h3_keyframe_ref_pictures(
        ["first.png", "ref.png", "last.png"], "图1是首帧，图3是尾帧。"
    )
    both_message = build_h3_optimize_user_message(
        "固定镜头，从首帧走到尾帧",
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        6,
        template="GUIDE",
        ref_counts={"images": 3, "videos": 0, "audios": 0},
        keyframe_slots=both_slots,
    )
    assert "镜头指令保留" in both_message
    assert "不要把起始姿势写成结尾姿势" in both_message

    # 全局指南同步：镜头指令约束力 + fixed camera 禁令限定在尾帧场景
    guide = load_h3_prompt_template(H3_PROMPT_OPTIMIZE_VARIANT_KF_REF)
    assert "Camera directives from the source prompt are binding" in guide
    assert "realize composition preferences" in guide and "through blocking and action" in guide
    assert (
        "In that case do not write fixed camera, camera locked, or a held opening shot" in guide
    )


def test_kfref_validator_requires_exact_keyframe_sentences():
    slots = assign_h3_keyframe_ref_pictures(
        ["first.png", "ref.png", "last.png"],
        "图1是首帧，图3是尾帧。",
    )
    paraphrased = (
        "subject_definitions: <Subject 1> is the woman.\n\n"
        "summary: [keyframe completion] The shot starts on <Picture 1>.\n\n"
        "retention_analysis: <Subject 1> (appears in [Shot 1]): fully_preserved - kept.\n\n"
        "detailed_description: [Shot 1] ...\n\n"
        "overall_soundscape: quiet\n\n"
        "non_diegetic_music: N/A"
    )
    assert not validate_h3_optimized_prompt(
        paraphrased,
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        keyframe_slots=slots,
        duration=10,
    )
    written_by_model = (
        "<Picture 1> is the EXACT starting key frame at 0.00 seconds. "
        "The opening frame must not be reinterpreted.\n\n"
        "<Picture 2> is a character reference.\n\n"
        "<Picture 6> is the EXACT ending key frame at 10.00 seconds (ref_image6). "
        "It is the target last frame.\n\n"
        "[Shot 1] The supervisor speaks."
    )
    assert kfref_required_clauses(slots, 10) == [
        "<Picture 1> is the EXACT starting key frame at 0.00 seconds.",
        "<Picture 6> is the EXACT ending key frame at 10.00 seconds (ref_image6).",
    ]
    assert validate_h3_optimized_prompt(
        written_by_model,
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        keyframe_slots=slots,
        duration=10,
    )
    assert not validate_h3_optimized_prompt(
        written_by_model,
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        keyframe_slots=slots,
        duration=5,
    )


def test_kfref_validator_forbids_audio_refs_for_silent_shots():
    """无对白镜头（KFRef）优化结果不得出现任何音频引用；有台词镜头不受影响。"""
    slots = assign_h3_keyframe_ref_pictures(
        ["first.png", "ref.png", "last.png"],
        "图1是首帧，图3是尾帧。",
    )
    silent_with_audio = (
        "<Picture 1> is the EXACT starting key frame at 0.00 seconds.\n\n"
        "<Picture 2> is a character reference.\n\n"
        "<Picture 6> is the EXACT ending key frame at 10.00 seconds (ref_image6). "
        "It is the target last frame.\n\n"
        "<Audio 1> is a reference audio for voice timbre.\n\n"
        "[Shot 1] Broom sweeps the ground."
    )
    silent_clean = (
        "<Picture 1> is the EXACT starting key frame at 0.00 seconds.\n\n"
        "<Picture 2> is a character reference.\n\n"
        "<Picture 6> is the EXACT ending key frame at 10.00 seconds (ref_image6). "
        "It is the target last frame.\n\n"
        "[Shot 1] Broom sweeps the ground. Ambient sound of footsteps only."
    )
    assert not validate_h3_optimized_prompt(
        silent_with_audio,
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        keyframe_slots=slots,
        duration=10,
        forbid_audio_refs=True,
    )
    assert validate_h3_optimized_prompt(
        silent_clean,
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        keyframe_slots=slots,
        duration=10,
        forbid_audio_refs=True,
    )
    # 有台词镜头（forbid_audio_refs=False）写 <Audio 1> 是合法的
    assert validate_h3_optimized_prompt(
        silent_with_audio,
        H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
        keyframe_slots=slots,
        duration=10,
    )


def test_slot_source_prompt_prefers_optimizer_original():
    extra = {
        "original_prompt": "外层原文 图1是首帧",
        "h3_prompt_optimize": {
            "original_prompt": "优化前 图2是尾帧",
            "optimized_prompt": "subject_definitions: rewritten",
        },
    }
    assert h3_slot_source_prompt(extra, "当前提示词没有标记") == "优化前 图2是尾帧"
    assert h3_slot_source_prompt({"original_prompt": "只有外层 图1是首帧"}, "fallback") == "只有外层 图1是首帧"
    assert h3_slot_source_prompt(None, "图1是首帧") == "图1是首帧"


@patch("task.pipeline_drivers.get_dynamic_config_value", return_value=True)
def test_kfref_step_config_passes_slot_plan(_mock_cfg):
    from task.pipeline_drivers import PipelineDriverFactory

    tool = SimpleNamespace(
        prompt="从图1走到图3\n\n图1是首帧，图2是林月，图3是尾帧。",
        reference_images='["first.png", "ref.png", "last.png"]',
        video_path="clip.mp4",
        audio_path="voice.wav",
        duration=6,
        image_path=None,
        extra_config='{"image_mode":"multi_reference"}',
    )
    configs = PipelineDriverFactory.build_h3_prompt_optimize_step_configs(
        tool,
        task_key=DriverKey.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO,
    )
    assert len(configs) == 1
    params = configs[0]["params"]
    assert params["variant"] == H3_PROMPT_OPTIMIZE_VARIANT_KF_REF
    assert params["keyframe_slots"]["roles"]["picture_1"] == "start"
    assert params["keyframe_slots"]["roles"]["picture_2"] == "reference"
    assert params["keyframe_slots"]["roles"]["picture_6"] == "end"
    assert params["keyframe_slots"]["picture_6"] == "last.png"
    assert params["ref_counts"]["audios"] == 1


@patch('llm.llm_client_factory.is_llm_client_configured', side_effect=[False, True])
@patch('llm.llm_client_factory.get_llm_client')
@patch('config.config_util.get_dynamic_config_value')
def test_resolve_falls_back_to_pipeline_config(mock_config, mock_get_client, mock_configured):
    """对话模型未配置密钥 → 回退 pipeline 全局配置模型"""
    mock_config.return_value = 'deepseek-v4-flash'
    model, vendor_id = H3PromptOptimizePipelineDriver.resolve_h3_optimize_model(
        {'chat_model': 'qwen-plus', 'chat_vendor_id': 5}
    )
    assert model == 'deepseek-v4-flash'


@patch('llm.llm_client_factory.is_llm_client_configured', return_value=False)
@patch('llm.llm_client_factory.get_llm_client')
@patch('config.config_util.get_dynamic_config_value')
def test_resolve_returns_none_when_all_unconfigured(mock_config, mock_get_client, mock_configured):
    """所有候选模型均未配置密钥 → 返回 (None, None)，驱动将回退原文不做空跑"""
    mock_config.return_value = 'deepseek-v4-flash'
    model, vendor_id = H3PromptOptimizePipelineDriver.resolve_h3_optimize_model(
        {'chat_model': 'qwen-plus', 'chat_vendor_id': 5}
    )
    assert model is None
    assert vendor_id is None


def _ref2va_ok_body(extra: str = "") -> str:
    """结构合法的 Ref2VA 优化输出骨架（六段字段齐全）。"""
    return (
        "subject_definitions: <subject_1> is the man in <picture_1>.\n\n"
        "summary: [reference generation] A quiet office scene.\n\n"
        "retention_analysis: <subject_1> (appears in [Shot 1]): fully_preserved - identity kept.\n\n"
        "detailed_description: [Shot 1] He nods silently and glances around the room.\n"
        + extra
        + "\n\noverall_soundscape: Room tone only.\n\n"
        "non_diegetic_music: N/A"
    )


def test_user_message_no_dialogue_note_rewrites_speaking_intent():
    """线上案例 ai_tools 56837：无台词但动作写「准备开口」，note 要求改写为无声动作。"""
    message = build_h3_optimize_user_message(
        "描述：胡敏环视一圈团队成员，准备开口。音频备注：无对白",
        H3_PROMPT_OPTIMIZE_VARIANT_I2VA,
        5,
        template="GUIDE",
    )
    # note 特有措辞（原文不含「欲言又止/嘴唇闭合」，命中即说明指令已注入）
    assert "欲言又止" in message
    assert "改写为无声动作" in message
    assert "嘴唇闭合" in message
    assert "无法识别的含糊语音" in message


def test_validate_forbid_dialogue_blocks_speaking_intent():
    """forbid_dialogue 拦 <d> 与说话意图短语；无声动作与普通名词（loudspeaker）不误伤。"""
    ok = _ref2va_ok_body()
    assert validate_h3_optimized_prompt(ok, H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, forbid_dialogue=True)
    assert validate_h3_optimized_prompt(
        _ref2va_ok_body("A loudspeaker on the wall plays static noise."),
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        forbid_dialogue=True,
    )
    for bad in (
        _ref2va_ok_body("He says: <d>[Chinese] 你好</d>"),
        _ref2va_ok_body("He gives a slight nod, ready to speak."),
        _ref2va_ok_body("She opens her mouth to speak."),
        _ref2va_ok_body("He is about to say something."),
        _ref2va_ok_body("他准备开口说话。"),
    ):
        assert not validate_h3_optimized_prompt(
            bad, H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, forbid_dialogue=True
        ), bad
        # 有台词场景不开 forbid_dialogue，同样内容不拦
        assert validate_h3_optimized_prompt(
            bad, H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, forbid_dialogue=False
        ), bad


def test_ref2va_marked_frame_clauses_follow_picture_index():
    start = "<Picture 1> is the EXACT starting key frame at 0.00 seconds."
    start_two = "<Picture 2> is the EXACT starting key frame at 0.00 seconds."
    end = "<Picture 5> is the EXACT ending key frame at 6.00 seconds (ref_image5)."
    assert ref2va_marked_frame_clauses("图1是首帧，图2是李卫国。", 5, 5) == [start]
    assert ref2va_marked_frame_clauses("图2是首帧。", 5, 5) == [start_two]
    assert ref2va_marked_frame_clauses("图1是首帧，图5是尾帧。", 6, 5) == [
        start,
        end,
    ]
    assert ref2va_marked_frame_clauses("没有帧标记", 5, 5) == []
    assert ref2va_marked_frame_clauses("图9是首帧", 5, 5) == []
    assert ref2va_marked_frame_clauses("图1是首帧", 5, 0) == []


def test_ref2va_user_message_requires_exact_frame_clause():
    message = build_h3_optimize_user_message(
        "扫地。\n\n图1是首帧，图2是李卫国。",
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        5,
        template="GUIDE",
        ref_counts={"images": 5},
    )
    assert "<Picture 1> is the EXACT starting key frame at 0.00 seconds." in message
    assert "不得改写 EXACT" in message
    plain = build_h3_optimize_user_message(
        "扫地，没有帧标记。",
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        5,
        template="GUIDE",
        ref_counts={"images": 5},
    )
    assert "EXACT starting key frame" not in plain


def test_ref2va_validator_requires_marked_frame_clause():
    body = _ref2va_ok_body()
    clause = "<Picture 1> is the EXACT starting key frame at 0.00 seconds."
    assert not validate_h3_optimized_prompt(
        body,
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        frame_clauses=[clause],
    )
    assert validate_h3_optimized_prompt(
        body + "\n" + clause,
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        frame_clauses=[clause],
    )
    assert validate_h3_optimized_prompt(body, H3_PROMPT_OPTIMIZE_VARIANT_REF2VA)


def test_optimize_ref2va_retries_until_frame_clause_present():
    driver = H3PromptOptimizePipelineDriver()
    driver.logger = MagicMock()
    calls = {"n": 0}
    clause = "<Picture 1> is the EXACT starting key frame at 0.00 seconds."
    params = {"ref_counts": {"images": 5}}

    async def missing_then_present(original, variant, duration, step_params, image_data_urls=None):
        calls["n"] += 1
        extra = "" if calls["n"] == 1 else "\n" + clause
        return '{"has_dialogue": false}\n\n' + _ref2va_ok_body(extra)

    driver._call_llm = missing_then_present
    optimized, fallback, error, flag = asyncio.run(driver._optimize(
        "扫地。图1是首帧。", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, params,
    ))
    assert calls["n"] == 2
    assert fallback is False and error is None and flag is False
    assert clause in optimized

    async def always_missing(original, variant, duration, step_params, image_data_urls=None):
        return '{"has_dialogue": false}\n\n' + _ref2va_ok_body()

    driver._call_llm = always_missing
    optimized, fallback, _, flag = asyncio.run(driver._optimize(
        "扫地。图1是首帧。", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, params,
    ))
    assert fallback is True and flag is False
    assert optimized == "扫地。图1是首帧。"


def test_strip_h3_silent_audio_refs_keeps_section_sentences():
    raw = (
        "subject_definitions: <picture_1> is the first frame of the lobby. "
        "<audio_1> is the voice-timbre reference for <subject_1> (S1).\n\n"
        "summary: [reference generation + audio reference] He sweeps the floor. "
        "<Audio 1> is referenced only for timbre.\n\n"
        "overall_soundscape: Broom and footsteps."
    )
    stripped = strip_h3_silent_audio_refs(raw)
    assert "<audio" not in stripped.lower()
    assert "audio reference" not in stripped.lower()
    assert "subject_definitions:" in stripped
    assert "<picture_1> is the first frame of the lobby." in stripped
    assert "summary:" in stripped
    assert "He sweeps the floor." in stripped
    assert "overall_soundscape:" in stripped
    clause = "<Picture 1> is the EXACT starting key frame at 0.00 seconds."
    mixed = (
        "detailed_description: A static medium shot. "
        + clause
        + " [Shot 1] He sweeps. <audio_1> is the voice-timbre reference for <subject_1> (S1)."
    )
    kept = strip_h3_silent_audio_refs(mixed)
    assert clause in kept
    assert "<audio" not in kept.lower()


def test_optimize_ref2va_no_dialogue_strips_audio_and_forbids_speaking_intent():
    """Ref2VA 无台词：<audio_N> 整句删掉后六段仍在则采用；说话意图仍回退原文。"""
    driver = H3PromptOptimizePipelineDriver()
    driver.logger = MagicMock()
    calls = {"n": 0}

    async def writes_audio(original, variant, duration, step_params, image_data_urls=None):
        calls["n"] += 1
        return '{"has_dialogue": false}\n\n' + _ref2va_ok_body(
            "<audio_1> is the voice-timbre reference for <subject_1> (S1)."
        )

    driver._call_llm = writes_audio
    optimized, fallback, _, flag = asyncio.run(driver._optimize(
        "无对白镜头，只有环境音", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, {},
    ))
    assert fallback is False and flag is False
    assert calls["n"] == 1
    assert "<audio" not in optimized.lower()
    assert "subject_definitions:" in optimized
    assert "non_diegetic_music:" in optimized
    assert optimized != "无对白镜头，只有环境音"

    async def keeps_speaking_intent(original, variant, duration, step_params, image_data_urls=None):
        return '{"has_dialogue": false}\n\n' + _ref2va_ok_body(
            "He gives a slight nod, ready to speak."
        )

    driver._call_llm = keeps_speaking_intent
    optimized, fallback, _, _ = asyncio.run(driver._optimize(
        "胡敏环视众人，准备开口。音频备注：无对白", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, {},
    ))
    assert fallback is True and optimized.startswith("胡敏环视众人")

    async def clean(original, variant, duration, step_params, image_data_urls=None):
        return '{"has_dialogue": false}\n\n' + _ref2va_ok_body()

    driver._call_llm = clean
    optimized, fallback, error, flag = asyncio.run(driver._optimize(
        "无对白镜头", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, {},
    ))
    assert fallback is False and error is None and flag is False

    # 语义判断优先于正则：原文引号是背景板可见文字（正则会误判有台词），
    # LLM 判 false 时无对白防护照常生效
    driver._call_llm = clean
    optimized, fallback, _, flag = asyncio.run(driver._optimize(
        '背景板上的"拱墅区产改试点企业品牌故事演讲比赛决赛"字样清晰可见，无对白',
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, {},
    ))
    assert fallback is False and flag is False

    # 有台词（JSON 头 true）：音色引用与 <d> 均合法，forbid 不开
    async def with_dialogue(original, variant, duration, step_params, image_data_urls=None):
        return '{"has_dialogue": true}\n\n' + _ref2va_ok_body(
            "<audio_1> is the voice-timbre reference for <subject_1> (S1). "
            "He says: <d>[Chinese] 今天到此为止</d>"
        )

    driver._call_llm = with_dialogue
    optimized, fallback, _, flag = asyncio.run(driver._optimize(
        "李卫国说「今天到此为止」", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, {},
    ))
    assert fallback is False and flag is True and "<audio_1>" in optimized


def test_fidelity_note_routes_visible_text_out_of_d():
    """dev3 案例 ai_tool 1815：可见文字进 <d> 被角色音色念成台词，note 必须
    明确可见文字改用英文双引号写进画面描述。

    注：背景板/字样等典型形态已被 has_quoted_dialogue 启发式排除（走
    no-dialogue note，见 test_has_quoted_dialogue_excludes_visible_text）；
    这里用未命中启发式的变体验证 fidelity note 的可见文字改写指令。"""
    message = build_h3_optimize_user_message(
        '"欢迎光临本店"四个大字挂在门口。音频备注：环境音',
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
        5,
        template="GUIDE",
    )
    assert "欢迎光临本店" in message
    assert "不得放入 <d>" in message
    assert "the backdrop reads" in message
    # 台词仍要求逐字保留进 <d>
    assert "必须逐字保留在 <d> 内" in message


def test_validate_rejects_mismatched_d_tags():
    """<d>/</d> 不配对（如 "<d> <d>[Chinese]…</d>" 畸形嵌套）一律拦截。"""
    assert not validate_h3_optimized_prompt(
        _ref2va_ok_body("The backdrop reads X. <d> <d>[Chinese] 比赛</d>"),
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
    )
    assert not validate_h3_optimized_prompt(
        _ref2va_ok_body("He says: </d>[Chinese] 比赛"),
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
    )
    # 配对的不受影响
    assert validate_h3_optimized_prompt(
        _ref2va_ok_body("He says: <d>[Chinese] 今天到此为止</d>"),
        H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
    )


def test_has_quoted_dialogue_excludes_visible_text():
    """dev3 案例 ai_tool 1816：背景板引号文字被正则误判成台词，音色注入与
    驱动音频门控全被绕过。可见文字形态（后缀「字样/标题…」/前缀「背景板/
    写着…」）排除，真实台词不受影响。"""
    visible = (
        '背景板上的"拱墅区产改试点企业品牌故事演讲比赛决赛"字样清晰可见',
        '横幅上写着"安全生产月"标题',
        '牌匾"老王饭店"',
    )
    for text in visible:
        assert not has_quoted_dialogue(text), text
    spoken = (
        '他说："今天天气真好。"',
        '李卫国喊道「今天到此为止」',
        '字幕打上"未完待续"后他念道："下次再见。"',  # 同句有真实台词
    )
    for text in spoken:
        assert has_quoted_dialogue(text), text


# ===== 多模态注入：参考图随优化调用一起发给 VL 模型（2026-10-29 会话 5d72a44f） =====

def test_user_content_without_images_is_plain_text():
    """无图：与旧 build_h3_optimize_user_message 输出逐字一致（纯文本 str）。"""
    from task.pipeline_drivers.h3_prompt_optimize_util import build_h3_optimize_user_content
    kwargs = dict(
        ref_counts={"images": 1, "videos": 0, "audios": 0},
        keyframe_slots=None,
        image_prompt_note="",
    )
    assert build_h3_optimize_user_content("原文", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, **kwargs) == \
        build_h3_optimize_user_message("原文", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, **kwargs)


def test_user_content_with_images_returns_multimodal_parts():
    """有图：text part（含防幻觉指令）在前，K 个 image parts 在后。"""
    from task.pipeline_drivers.h3_prompt_optimize_util import build_h3_optimize_user_content
    images = ["data:image/jpeg;base64,AAA", "data:image/jpeg;base64,BBB"]
    content = build_h3_optimize_user_content(
        "乌灵喊麦", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 10.0,
        ref_counts={"images": 2, "videos": 0, "audios": 0},
        image_data_urls=images,
    )
    assert isinstance(content, list) and len(content) == 3
    assert content[0]["type"] == "text"
    assert "一律以图片为准" in content[0]["text"]
    assert "2 张参考图片" in content[0]["text"]
    assert content[1] == {"type": "image_url", "image_url": {"url": images[0]}}
    assert content[2] == {"type": "image_url", "image_url": {"url": images[1]}}


def test_user_content_clamps_ref_count_to_injected_images():
    """防御性截断时指令张数随实际注入数修正，picture_N 与附图严格对应。"""
    from task.pipeline_drivers.h3_prompt_optimize_util import build_h3_optimize_user_content
    content = build_h3_optimize_user_content(
        "原文", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0,
        ref_counts={"images": 9, "videos": 0, "audios": 0},
        image_data_urls=["data:image/jpeg;base64,AAA"],
    )
    assert "1 张参考图片" in content[0]["text"]
    assert "9 张" not in content[0]["text"]

    # 非 data URL 的杂项不注入，等同无图（纯文本回退）
    assert build_h3_optimize_user_content(
        "原文", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0,
        image_data_urls=["/upload/a.png", ""],
    ) == build_h3_optimize_user_message("原文", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0)


def test_collect_images_by_variant_and_all_or_nothing(monkeypatch, tmp_path):
    """Ref2VA 取 reference_images；I2VA 取 image_path 前两张；任一张失败整体返回 []。"""
    from task.pipeline_drivers import h3_prompt_optimize_util as util

    img = tmp_path / "a.jpg"
    img.write_bytes(b"fake")

    def fake_resolve(url):
        return str(img) if url else None

    def fake_compress(path, max_size_mb=2.0, max_pixels=0, cleanup=False):
        return True, "data:image/jpeg;base64,AAA", None

    monkeypatch.setattr(util, "_resolve_h3_local_image_path", fake_resolve)
    monkeypatch.setattr(
        "utils.image_compressor.compress_local_image_to_base64", fake_compress
    )

    ref2va_tool = SimpleNamespace(reference_images='["/upload/a.jpg", "/upload/b.jpg"]', image_path=None)
    assert util.collect_h3_optimize_image_data_urls(ref2va_tool, H3_PROMPT_OPTIMIZE_VARIANT_REF2VA) == \
        ["data:image/jpeg;base64,AAA", "data:image/jpeg;base64,AAA"]

    i2va_tool = SimpleNamespace(reference_images=None, image_path="/upload/a.jpg")
    assert len(util.collect_h3_optimize_image_data_urls(i2va_tool, H3_PROMPT_OPTIMIZE_VARIANT_I2VA)) == 1

    # 第二张映射失败 → 整体 []（防 picture_N 编号错位，退纯文本优化）
    def fake_resolve_second_missing(url):
        return str(img) if url == "/upload/a.jpg" else None

    monkeypatch.setattr(util, "_resolve_h3_local_image_path", fake_resolve_second_missing)
    assert util.collect_h3_optimize_image_data_urls(ref2va_tool, H3_PROMPT_OPTIMIZE_VARIANT_REF2VA) == []


def test_collect_images_swallows_unexpected_errors(monkeypatch):
    """压缩函数抛异常：图片注入是增强能力，意外异常不阻断优化主流程。"""
    from task.pipeline_drivers import h3_prompt_optimize_util as util

    def boom(path, max_size_mb=2.0, max_pixels=0, cleanup=False):
        raise RuntimeError("disk broken")

    monkeypatch.setattr(util, "_resolve_h3_local_image_path", lambda url: "/tmp/x.jpg")
    monkeypatch.setattr("utils.image_compressor.compress_local_image_to_base64", boom)
    tool = SimpleNamespace(reference_images='["/upload/a.jpg"]', image_path=None)
    assert util.collect_h3_optimize_image_data_urls(tool, H3_PROMPT_OPTIMIZE_VARIANT_REF2VA) == []


def test_resolve_model_require_vl_filters_non_vl(monkeypatch):
    """require_vl=True：vl=0 的 chat_model 被跳过，vl=1 的全局默认命中；
    全链无 VL 返回 (None, None)。纯文本口径优先级不变。"""
    vl_flags = {"deepseek-v4-flash": 1, "some-text-model": 0, "gemini-3.5-flash": 0}

    # 直接 patch driver 模块级名字：全量跑时其他测试会污染 model.model 模块
    # 状态（真实查库连不上），跨模块字符串 patch 不稳。
    monkeypatch.setattr(
        "task.pipeline_drivers.h3_prompt_optimize_driver._model_supports_vl",
        lambda name: vl_flags.get(name, 0) == 1,
    )
    monkeypatch.setattr(
        "task.pipeline_drivers.h3_prompt_optimize_driver.get_dynamic_config_value",
        lambda *a, **k: 0,
    )
    monkeypatch.setattr(
        "llm.llm_client_factory.get_llm_client", lambda model, vendor_id=None: object()
    )
    monkeypatch.setattr(
        "llm.llm_client_factory.is_llm_client_configured", lambda client: True
    )

    params = {"chat_model": "some-text-model", "chat_vendor_id": None}
    # 多模态：chat_model 非 VL 跳过 → 全局 deepseek-v4-flash（vl=1）命中
    assert H3PromptOptimizePipelineDriver.resolve_h3_optimize_model(params, require_vl=True) == \
        ("deepseek-v4-flash", None)
    # 纯文本：chat_model 仍第一优先（现状优先级不变）
    assert H3PromptOptimizePipelineDriver.resolve_h3_optimize_model(params, require_vl=False) == \
        ("some-text-model", None)

    # 全链无 VL（deepseek 也未开启）→ (None, None)，调用方退纯文本
    vl_flags["deepseek-v4-flash"] = 0
    assert H3PromptOptimizePipelineDriver.resolve_h3_optimize_model(params, require_vl=True) == (None, None)


def test_call_llm_drops_images_when_no_vl_model(monkeypatch):
    """无可用 VL 模型：丢弃图片退纯文本，且不抛"no llm configured"。"""
    driver = H3PromptOptimizePipelineDriver()
    driver.logger = MagicMock()

    monkeypatch.setattr(
        "task.pipeline_drivers.h3_prompt_optimize_driver._model_supports_vl",
        lambda name: False,
    )
    monkeypatch.setattr(
        "task.pipeline_drivers.h3_prompt_optimize_driver.get_dynamic_config_value",
        lambda *a, **k: 0,
    )
    monkeypatch.setattr(
        "llm.llm_client_factory.get_llm_client", lambda model, vendor_id=None: object()
    )
    monkeypatch.setattr(
        "llm.llm_client_factory.is_llm_client_configured", lambda client: True
    )
    captured = {}

    class _FakeClient:
        def call_api(self, **kwargs):
            captured["messages"] = kwargs["messages"]
            resp = MagicMock()
            resp.choices = [MagicMock(message=MagicMock(content=_ref2va_ok_body("He says: <d>[Chinese] 你好</d>")))]
            return resp

    import llm.llm_client_factory as factory
    monkeypatch.setattr(factory, "get_llm_client", lambda model, vendor_id=None: _FakeClient())

    raw = asyncio.run(driver._call_llm(
        "他说：\"你好\"", H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, 5.0, {},
        ["data:image/jpeg;base64,AAA"],
    ))
    assert raw.startswith("subject_definitions:")
    user_content = captured["messages"][1]["content"]
    assert isinstance(user_content, str), "无 VL 模型时应退回纯文本"


def test_merge_extra_config_records_used_reference_images():
    merged = json.loads(merge_h3_prompt_extra_config(
        {}, original_prompt="原文", optimized_prompt="optimized",
        variant=H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, fallback=False,
        has_dialogue=True, used_reference_images=2,
    ))
    assert merged["h3_prompt_optimize"]["used_reference_images"] == 2

    merged_default = json.loads(merge_h3_prompt_extra_config(
        {}, original_prompt="原文", optimized_prompt="optimized",
        variant=H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, fallback=False,
    ))
    assert merged_default["h3_prompt_optimize"]["used_reference_images"] is None
