"""场景 3D 空间「根据默认图生成」专用生成参数。

独立于 config/constant.py 维护（AGENTS.md 规则 5 的"必要时新增"分支，惯例同
config/three_world_binding_constants.py）：只服务剧本工作台场景编辑处的
「生成 3D 空间」——按场景默认图一键生成布景世界，不依赖剧本拆分上提
（docs/storyboard/location_3d_space_design.md §4.6）。超时常量按 AGENTS.md
规则 9 统一放 config/constant.py（LOCATION_WORLD_GEN_*）。

**提示词资产不在本文件**：`GENERATE_SYSTEM_PROMPT` / `GENERATE_USER_PROMPT_TMPL`
/ `PREVIOUS_WORLD_SECTION_TMPL` / `GENERATE_RETRY_PROMPT_TMPL` 等提示词正文属
商业实现，2026-12-08 已迁入企业包
`enterprise/services/storyboard_spatial/location_world_generate_prompts.py`，
不随社区仓分发。本文件只保留**非敏感的生成参数**（温度 / token 上限 /
重试次数 / 尺寸上限），供企业包 `location_world_generate.py` 读取。

生成逻辑复用效果模式拆分（storyboard.html「生成3D空间」）的同一套，不另立
契约：
- 代码要求：THREE_SCENE_CODE_REQUIREMENTS（llm/script_parser.py）——坐标系、
  照片→世界映射、门洞规则、makeStage 语义都在那里（单一真源）；
- 附图说明：scene_ref_image_caption（scene_ref_images.py）；
- 回复提取：extract_three_scene_code_reply / strip_json_code_fence
  （three_code.py，拆分解析共用）；
- 分解与锚点：split_world_and_camera / solve_photo_camera /
  append_anchor_lines（与拆分落库「空则上提」同一组函数）。
"""


class LocationWorldGenerateConstants:
    """按默认图生成布景世界的生成参数（location_world_generate 专用）。"""
    _CONSTANT_GROUP = True

    # 生成温度：空间布局要稳定可复现，取低值。
    TEMPERATURE = 0.2
    # 单次生成的输出 token 上限：世界代码通常 1~2KB，留足余量防截断。
    MAX_OUTPUT_TOKENS = 8192
    # 生成尝试上限：模型输出不构成有效世界（无 startScene / 无体块 / 数值非法）
    # 时带上错误原因重试一次；传输层失败同样占用尝试次数。
    MAX_ATTEMPTS = 2
    # 场景描述注入提示词的长度上限（字符）：超长截断，防把提示词撑爆。
    DESCRIPTION_MAX_CHARS = 800
    # 有效世界的最少布景体块数（makeStage）：地面之外至少要有墙体或陈设。
    MIN_STAGE_BLOCKS = 2
    # 布景包围盒单边跨度上限（米）：超过视为模型把尺寸写错数量级（如把厘米
    # 当米），按无效输出重试。
    MAX_SPAN_METERS = 60.0
    # 单个体块尺寸上限（米）：同上，拦数量级错误。
    MAX_BLOCK_SIZE_METERS = 60.0
    # 重新生成时注入的上一版世界代码最大字符数（只做坐标/结构参考，避免
    # prompt 无限膨胀）。超出时截断——门与主墙通常在代码前部。
    PREVIOUS_WORLD_MAX_CHARS = 6000
    # 门体中心对齐的最大平移量（米）：超过视为新旧世界识别到的门不是同一
    # 件（或单位/坐标系异常），不强行平移，只给 warning。
    DOOR_ALIGN_MAX_SHIFT_METERS = 20.0
