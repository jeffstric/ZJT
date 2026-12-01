"""场景 3D 空间「根据默认图生成」专用常量与提示词。

独立于 config/constant.py 维护（AGENTS.md 规则 5 的"必要时新增"分支，惯例同
config/three_world_binding_constants.py）：只服务剧本工作台场景编辑处的
「生成 3D 空间」——按场景默认图一键生成布景世界，不依赖剧本拆分上提
（docs/storyboard/location_3d_space_design.md §4.6）。超时常量按 AGENTS.md
规则 9 统一放 config/constant.py（LOCATION_WORLD_GEN_*）。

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


# 任务包装（system）：只说明「本次不做拆分、只为一个场景生成布景世界」的任务
# 形态与输出格式。代码要求不在这里重写——由 GENERATE_USER_PROMPT_TMPL 的
# {requirements} 原样带入拆分首镜条款 THREE_SCENE_CODE_REQUIREMENTS。
GENERATE_SYSTEM_PROMPT = """你是影视场景的空间建模师。现在不做剧本拆分，只为一个场景生成它的「布景世界」——一份只含静态布景的代码，之后故事板分镜都在它上面摆演员、定机位。

请按用户消息里的「效果模式 · three.js 3D 空间代码」要求，写出这个场景「空间序列首镜」的 `three_scene_code`：
- 以 `startScene('场景名')` 开头，按照片用 `makeStage` 摆出地面、墙、门窗、固定陈设和大件家具；每行一条调用，参数全部是数字字面量。
- 本次没有剧本、没有角色和手持道具：不要 `makeActor`、`makeProp`、`moveActor`、`moveProp`。
- 最后一行 `setCamera` 写**照片拍摄者所在的位置**朝屋内看、能总览整个空间的机位（眼高约 1.6 米，fov 45）：拍照者通常站在房内背对或侧对入口、把门和房间主体拍进画面——机位端以「照片里看得到什么」为准，不要默认站到门那一端（会把门挤到机位背后，与照片矛盾）。
- 只输出一个 JSON 对象：{"three_scene_code": "<代码字符串，换行用 \\n 转义>"}。不要 markdown 代码块，不要任何解释文字。"""

# 任务包装（user）：场景名称 + 描述 + 任务指令 + 拆分代码要求原文。
# {name} {description} {requirements} 由调用方填入。
GENERATE_USER_PROMPT_TMPL = """场景名称：{name}
场景描述：{description}
附件是这张场景的默认照片。请根据照片生成这个场景的布景世界。

{requirements}"""

# 重试时追加在用户提示词后的纠错反馈。{errors} 为上一次输出的具体问题。
GENERATE_RETRY_PROMPT_TMPL = """

上一次的输出不能用，原因：
{errors}
请严格按要求重新输出一个 JSON 对象 {"three_scene_code": "..."}：代码第一行 startScene(...)，随后每行一条 makeStage(...)（参数全部是数字字面量），最后一行 setCamera(...)；不要代码块，不要解释文字。"""

# 场景描述为空时注入提示词的占位说明。
EMPTY_DESCRIPTION_TEXT = "（未填写）"
