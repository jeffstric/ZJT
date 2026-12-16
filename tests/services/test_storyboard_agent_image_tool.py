from services.storyboard_agent_image_tool import StoryboardAgentImageToolExecutor


class FakeToolExecutor:
    def __init__(self):
        self.calls = []

    def get_tool_definitions(self, allowed_tools):
        return [{"function": {"name": name}} for name in allowed_tools]

    def execute_tool(
        self,
        tool_name,
        tool_args,
        user_id,
        world_id,
        auth_token,
        language="zh-CN",
        model=None,
        vendor_id=None,
        model_id=None,
    ):
        self.calls.append({
            "tool_name": tool_name,
            "tool_args": tool_args,
            "user_id": user_id,
            "world_id": world_id,
            "auth_token": auth_token,
            "language": language,
            "model": model,
            "vendor_id": vendor_id,
            "model_id": model_id,
        })
        return {"project_ids": [123]}


def _build_executor():
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        style="水墨动画",
    )
    return executor, delegate


def test_image_tools_append_storyboard_visual_settings_to_prompt_tail():
    for tool_name in ("generate_text_to_image", "edit_image"):
        executor, delegate = _build_executor()

        result = executor.execute_tool(
            tool_name,
            {"prompt": "女孩站在雨中", "image_url": "https://example.com/a.png"},
            "1",
            "2",
            "token",
        )

        prompt = delegate.calls[0]["tool_args"]["prompt"]
        assert prompt == (
            "女孩站在雨中\n\n"
            "图片风格：水墨动画\n\n"
            "画面要求：单幅静止画面，只呈现一个定格瞬间的完整构图；"
            "禁止宫格、多格拼图、分屏、对比图、连环画式多个画面。\n\n"
            "人物肢体结构准确：单个人物只出现两只手，每只手五根手指；"
            "画面中不得出现多余的手臂、手指或肢体。"
        )
        # 构图倾向 2026-12-08 起不再注入
        assert "构图倾向" not in prompt
        assert result == {"project_ids": [123]}


def test_image_tool_visual_suffix_is_idempotent_and_preserves_caller_args():
    executor, delegate = _build_executor()
    original_prompt = (
        "女孩站在雨中\n\n"
        "图片风格：水墨动画"
    )
    original_args = {"prompt": original_prompt}

    executor.execute_tool("edit_image", original_args, "1", "2", "token")

    submitted = delegate.calls[0]["tool_args"]["prompt"]
    assert submitted.count("图片风格：水墨动画") == 1
    # 构图倾向已下线：历史提示词里的残留块会被清掉
    assert "构图倾向" not in submitted
    # 调用方传入的 args 不被改写
    assert original_args["prompt"] == original_prompt
    # 单幅画面守卫恰好追加一次
    assert submitted.count("画面要求：单幅静止画面") == 1
    # 肢体结构守卫恰好追加一次（幂等）
    assert submitted.count("单个人物只出现两只手") == 1
    assert submitted.startswith(original_prompt)


def test_non_image_tool_is_delegated_without_visual_prompt_changes():
    executor, delegate = _build_executor()
    args = {"prompt": "不要改写", "question": "是否继续？"}

    executor.execute_tool("ask_user", args, "1", "2", "token")

    assert delegate.calls[0]["tool_args"] == args
    assert delegate.calls[0]["tool_args"] is not args


def test_tool_definitions_are_delegated_unchanged():
    executor, _delegate = _build_executor()

    assert executor.get_tool_definitions(["edit_image"]) == [
        {"function": {"name": "edit_image"}}
    ]


def test_generation_snapshot_hard_overrides_llm_task_type():
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        generation_snapshot={
            "task_id": 27,
            "model_key": "locked-model",
            "media_type": "image",
            "mode": "image_edit",
        },
    )

    executor.execute_tool(
        "edit_image",
        {"prompt": "edit", "image_url": "https://example.com/a.png", "task_type": 999},
        "1",
        "2",
        "token",
    )

    assert delegate.calls[0]["tool_args"]["task_type"] == 27


def test_generation_snapshot_hard_overrides_aspect_ratio_to_workflow_ratio():
    """对话改图：即使 Agent 漏传 aspect_ratio，也必须注入 storyboard.workflow_ratio。"""
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        generation_snapshot={
            "task_id": 26,
            "ratio": "9:16",
            "media_type": "image",
            "mode": "image_edit",
        },
        workflow_ratio="9:16",
    )

    executor.execute_tool(
        "edit_image",
        {
            "prompt": "edit",
            "image_url": "https://example.com/a.png",
            # 故意不传 aspect_ratio，模拟工具 schema「无需传入」时 Agent 省略参数
        },
        "1",
        "2",
        "token",
    )

    assert delegate.calls[0]["tool_args"]["aspect_ratio"] == "9:16"


def test_workflow_ratio_overrides_wrong_llm_aspect_ratio():
    """Agent 传错 16:9 时，仍强制使用故事板 9:16。"""
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        generation_snapshot={"task_id": 26, "ratio": "9:16"},
        workflow_ratio="9:16",
    )

    executor.execute_tool(
        "edit_image",
        {
            "prompt": "edit",
            "image_url": "https://example.com/a.png",
            "aspect_ratio": "16:9",
        },
        "1",
        "2",
        "token",
    )

    assert delegate.calls[0]["tool_args"]["aspect_ratio"] == "9:16"


def test_edit_image_merges_forced_reference_urls_when_llm_drops_characters():
    """双角色参考清单存在时，LLM 只传 1 个 URL 也必须补齐。"""
    from services.storyboard_agent_image_tool import merge_forced_reference_urls

    forced = [
        "https://cdn.test/role-a.png",
        "https://cdn.test/role-b.png",
        "https://cdn.test/location.png",
    ]
    assert merge_forced_reference_urls(forced, ["https://cdn.test/role-a.png"]) == forced

    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        forced_reference_urls=forced,
    )
    executor.execute_tool(
        "edit_image",
        {
            "prompt": "两人同框",
            "image_url": "https://cdn.test/role-a.png",
        },
        "1",
        "2",
        "token",
    )
    assert delegate.calls[0]["tool_name"] == "edit_image"
    assert delegate.calls[0]["tool_args"]["image_url"] == ",".join(forced)


def test_generate_text_to_image_converts_to_edit_image_when_forced_refs_exist():
    """有场景参考图时禁止降级文生图，强制走 edit_image 并带全量 URL。"""
    forced = [
        "https://cdn.test/role-a.png",
        "https://cdn.test/role-b.png",
    ]
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        forced_reference_urls=forced,
        style="水墨",
    )
    executor.execute_tool(
        "generate_text_to_image",
        {"prompt": "两人同框"},
        "1",
        "2",
        "token",
    )
    assert delegate.calls[0]["tool_name"] == "edit_image"
    assert delegate.calls[0]["tool_args"]["image_url"] == ",".join(forced)
    assert "图片风格：水墨" in delegate.calls[0]["tool_args"]["prompt"]


def test_forced_reference_urls_keep_extra_llm_urls_after_authoritative_list():
    forced = ["https://cdn.test/role-a.png", "https://cdn.test/role-b.png"]
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        forced_reference_urls=forced,
    )
    executor.execute_tool(
        "edit_image",
        {
            "prompt": "edit",
            "image_url": "https://cdn.test/role-a.png,https://cdn.test/user-extra.png",
        },
        "1",
        "2",
        "token",
    )
    assert delegate.calls[0]["tool_args"]["image_url"] == (
        "https://cdn.test/role-a.png,"
        "https://cdn.test/role-b.png,"
        "https://cdn.test/user-extra.png"
    )


# ---- 参考图去重按归一化路径判同（2026-12-12 任务 88870）：强制列表（task.image_urls）
#      是带域名的绝对 URL，edit_image 的工具 schema 要求 LLM 传 /upload/ 相对路径，
#      LLM 照抄同一批图时按原字符串比较永不相等，6 张参考图整批翻倍 ----

_HOST = "http://ailive.perseids.cn"
# 88870 的强制列表原样（角色 / 道具 / 场景 / 当前首帧 / 前一分镜首帧 / 后一分镜首帧）
_FORCED_88870 = [
    f"{_HOST}/upload/character/pic/87271_20261212112417_fff20e78.png",
    f"{_HOST}/upload/props/pic/83145_20261206140000_1dceed7f.png",
    f"{_HOST}/upload/location/pic/83135_20261206140040_b01c4912.png",
    f"{_HOST}/upload/storyboard/first_frame/sb_first_frame_20261212_164742_5ff1369d.png",
    f"{_HOST}/upload/cache/2026-12-12/88867_20261212163815_83af4713.png",
    f"{_HOST}/upload/storyboard/first_frame/750ac642-d0d5-4ae7-ac7c-2717ce5e016e.png",
]
# LLM 实际回传的 image_url：同一批图，去掉域名后的相对路径
_LLM_88870 = [url[len(_HOST):] for url in _FORCED_88870]


def test_merge_treats_absolute_and_relative_forms_of_same_image_as_one():
    from services.storyboard_agent_image_tool import merge_forced_reference_urls

    assert merge_forced_reference_urls(_FORCED_88870, _LLM_88870) == _FORCED_88870
    # LLM 额外补的新图仍排在强制列表之后；非本站链接仍按原字符串判同
    assert merge_forced_reference_urls(
        _FORCED_88870[:1],
        [
            _LLM_88870[0],
            "/upload/cache/2026-12-12/88868_20261212163816_ab12cd34.png",
            "https://cdn.test/extra.png",
        ],
    ) == [
        _FORCED_88870[0],
        "/upload/cache/2026-12-12/88868_20261212163816_ab12cd34.png",
        "https://cdn.test/extra.png",
    ]


def test_edit_image_does_not_duplicate_forced_refs_echoed_by_llm_as_relative_paths():
    """88870：LLM 把 6 张强制参考图原样回传（相对路径），最终只应提交这 6 张。"""
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        forced_reference_urls=_FORCED_88870,
    )
    executor.execute_tool(
        "edit_image",
        {"prompt": "去掉篮球", "image_url": ",".join(_LLM_88870)},
        "1",
        "2",
        "token",
    )
    assert delegate.calls[0]["tool_args"]["image_url"] == ",".join(_FORCED_88870)


def test_reference_legend_stays_typed_when_llm_repeats_forced_refs():
    """88870：重复项曾让图例多出「图7是参考图……图12是参考图」。"""
    items = [
        {"type": "角色", "name": "林小满", "url": _FORCED_88870[0]},
        {"type": "道具", "name": "篮球", "url": _FORCED_88870[1]},
        {"type": "场景", "name": "篮球馆", "url": _FORCED_88870[2]},
        {"type": "当前分镜已有首帧", "name": "分镜4", "url": _FORCED_88870[3]},
        {"type": "前一分镜首帧", "name": "分镜3", "url": _FORCED_88870[4]},
        {"type": "后一分镜首帧", "name": "分镜5", "url": _FORCED_88870[5]},
    ]
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        forced_reference_urls=_FORCED_88870,
        forced_reference_items=items,
    )
    executor.execute_tool(
        "edit_image",
        {
            "prompt": "去掉篮球\n\n参考图说明：图1是角色：林小满。",
            "image_url": ",".join(_LLM_88870),
        },
        "1",
        "2",
        "token",
    )
    prompt = delegate.calls[0]["tool_args"]["prompt"]
    assert prompt.count("参考图说明：") == 1
    assert (
        "参考图说明：图1是角色：林小满。图2是道具：篮球。图3是场景：篮球馆。"
        "图4是当前分镜已有首帧：分镜4。图5是前一分镜首帧：分镜3。图6是后一分镜首帧：分镜5。"
    ) in prompt
    assert "是参考图" not in prompt


def test_legend_lookup_matches_reference_items_in_either_url_form():
    """URL 列表与条目的形态不一致（一个绝对、一个相对）时也要对上类型。"""
    from services.storyboard_agent_image_tool import build_legend_items_for_urls

    items = [
        # 条目是相对路径，URL 列表是绝对地址（或反之）
        {"type": "角色", "name": "林小满", "url": _LLM_88870[0]},
        {"type": "场景", "name": "篮球馆", "url": "https://cdn.other.test/upload/location/pic/83135_1.png?sign=x"},
    ]
    legend = build_legend_items_for_urls(
        [_FORCED_88870[0], "/upload/location/pic/83135_1.png", "https://cdn.test/extra.png"],
        items,
    )
    assert [(item["type"], item["name"]) for item in legend] == [
        ("角色", "林小满"),
        ("场景", "篮球馆"),
        ("参考图", ""),
    ]


def test_edit_image_rebuilds_reference_legend_to_match_forced_urls():
    """补齐 URL 后，prompt 末尾图例必须与最终 image_url 顺序一致。"""
    forced = [
        "https://cdn.test/role-a.png",
        "https://cdn.test/role-b.png",
        "https://cdn.test/location.png",
    ]
    items = [
        {"type": "角色", "name": "德保罗", "url": "https://cdn.test/role-a.png"},
        {"type": "角色", "name": "梅西", "url": "https://cdn.test/role-b.png"},
        {"type": "场景", "name": "街道", "url": "https://cdn.test/location.png"},
    ]
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        forced_reference_urls=forced,
        forced_reference_items=items,
    )
    executor.execute_tool(
        "edit_image",
        {
            "prompt": "两人同框\n\n参考图说明：图1是角色：德保罗。",
            "image_url": "https://cdn.test/role-a.png",
        },
        "1",
        "2",
        "token",
    )
    prompt = delegate.calls[0]["tool_args"]["prompt"]
    assert delegate.calls[0]["tool_args"]["image_url"] == ",".join(forced)
    assert prompt.count("参考图说明：") == 1
    assert "图1是角色：德保罗" in prompt
    assert "图2是角色：梅西" in prompt
    assert "图3是场景：街道" in prompt


def test_execute_tool_accepts_and_forwards_model_id():
    """回归：ExpertAgent 透传 model_id（受信模型路由），包装器签名必须接受并转发。"""
    executor, delegate = _build_executor()

    result = executor.execute_tool(
        "get_user_computing_power",
        {},
        "1",
        "2",
        "token",
        model="deepseek-v4-flash",
        vendor_id=3,
        model_id=34,
    )

    assert result == {"project_ids": [123]}
    assert delegate.calls[0]["model_id"] == 34
    assert delegate.calls[0]["vendor_id"] == 3


# ---- 3D 构图指令强制注入（2026-12-10 故事板144分镜3：Agent 写的 prompt 不带
#      机位投影，画面左右无从判断；指令由工具层固定拼在最前面）----

_DIRECTIVE = (
    "【构图指令（以 3D 空间的机位和站位为准）】夏朋捷太太位于画面中偏右、"
    "爱莉丝·夏朋捷位于画面中偏左。"
)


def test_composition_directive_is_prepended_to_agent_prompt():
    for tool_name in ("generate_text_to_image", "edit_image"):
        delegate = FakeToolExecutor()
        executor = StoryboardAgentImageToolExecutor(
            delegate,
            composition_directive=_DIRECTIVE,
        )

        executor.execute_tool(
            tool_name,
            {"prompt": "两人同框", "image_url": "https://example.com/a.png"},
            "1",
            "2",
            "token",
        )

        prompt = delegate.calls[0]["tool_args"]["prompt"]
        assert prompt.startswith(_DIRECTIVE)
        assert "两人同框" in prompt
        assert prompt.count("【构图指令") == 1


def test_agent_written_directive_line_is_replaced_by_system_directive():
    """Agent 自造的指令行整行换成系统注入的最新指令，同一提示词只留一份。"""
    stale = "【构图指令】夏朋捷太太位于画面左侧。"
    delegate = FakeToolExecutor()
    executor = StoryboardAgentImageToolExecutor(
        delegate,
        composition_directive=_DIRECTIVE,
    )

    executor.execute_tool(
        "edit_image",
        {"prompt": f"两人同框\n{stale}", "image_url": "https://example.com/a.png"},
        "1",
        "2",
        "token",
    )

    prompt = delegate.calls[0]["tool_args"]["prompt"]
    assert prompt.startswith(_DIRECTIVE)
    assert stale not in prompt
    assert prompt.count("【构图指令") == 1
    assert "两人同框" in prompt


def test_without_composition_directive_agent_prompt_is_unchanged():
    """无 3D 空间（未传构图指令）时行为不变：Agent 提示词不加任何指令行。"""
    executor, delegate = _build_executor()

    executor.execute_tool(
        "edit_image",
        {"prompt": "两人同框", "image_url": "https://example.com/a.png"},
        "1",
        "2",
        "token",
    )

    assert "【构图指令" not in delegate.calls[0]["tool_args"]["prompt"]
