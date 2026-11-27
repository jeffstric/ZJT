# -*- coding: utf-8 -*-
"""分镜成图「3D 一致性审查」独立模块专用常量与提示词。

模块代码在 services/shot_conformity/（用视觉大模型判断分镜成图是否符合
3D 空间与场景图，设计见 docs/storyboard/shot_conformity_review.md）。

本文件与该目录同等独立：除首选 VL 模型名（与其它 VL 业务同源）外不依赖任何
业务代码。后期把功能移到商业版时，本文件随 services/shot_conformity/ 一起
搬走即可。常量独立于 config/constant.py 维护（惯例同
config/scene_plate_isolation_constants.py）；超时也随模块放这里——本模块不
使用 Future.result()/进程线程池提交，模块自包含优先。
"""

from config.constant import (
    IMAGE_DESCRIBE_PREFERRED_MODEL,
    IMAGE_DESCRIBE_PREFERRED_VENDOR,
)


class ShotConformityConstants:
    """审查开关、限额与超时。"""
    _CONSTANT_GROUP = True

    # 模块总开关：False 时后台不审查、手动审查接口直接返回 disabled（路由仍注册）。
    ENABLED = True
    # 分镜图生成完成后是否自动审查（轮询选中切换 + 批次完成回写两处触发）。
    AUTO_REVIEW_ON_COMPLETE = True

    # —— 喂给审查模型的材料限额 ——
    # 角色参考图上限：多人镜只带前 N 个角色的参考图，防图过多拖慢/超限。
    MAX_ACTOR_REFS = 4
    # 画面描述截断长度（字符）：描述只作背景参考，不需要全文。
    SCENE_DESC_MAX_CHARS = 600

    # —— 并发 ——
    # 同时进行的审查数上限：逐镜一次多图 VL 调用，不限流会打爆供应商限流。
    # 后台自动审查经队列由固定数量的工作线程消费（线程数=此值），此名额
    # 实际约束的是「手动审查 vs 后台审查」的争用。
    MAX_CONCURRENT_REVIEWS = 2
    # 等待并发名额的秒数；超时不落 error（等不到名额≠审查失败，恢复旧结论
    # 返回 skipped），自动审查走队列本就无需抢名额。
    CLAIM_WAIT_TIMEOUT = 120
    # 同一分镜图并发互斥的锁条数（轮询侧 + 批次侧双触发只跑一次）。
    CLAIM_LOCK_STRIPES = 64

    # —— 超时（秒）——
    # 取图（本地压缩/远程下载）；模型挑选与单张参考图读取各自受此约束。
    FETCH_TIMEOUT = 30
    # 视觉模型调用：多图 + 长输出（观察 + 问题清单）比单图识图慢得多。
    LLM_TIMEOUT = 150
    # 整条审查链（取图 + 调用）的总上限。
    TOTAL_TIMEOUT = 240
    # 接口里只读查询（库查询 / 访问校验）的单步上限：任何一步超时都不拖住事件循环。
    READ_TIMEOUT = 15
    # 「审查中」戳的有效期：超过仍未出结果视为中断，界面不再转圈，可重新发起。
    PENDING_TTL_SECONDS = 420

    # —— 视觉模型 ——
    # 默认沿用全站首选 VL；需要更强的多图对比能力时只改这两项，不动其它业务。
    PREFERRED_VENDOR = IMAGE_DESCRIBE_PREFERRED_VENDOR
    PREFERRED_MODEL = IMAGE_DESCRIBE_PREFERRED_MODEL
    TEMPERATURE = 0.2
    MAX_OUTPUT_TOKENS = 2000

    # —— 结论落库（ai_tools.extra_config 的键，后端自有字段无前端写竞争）——
    EXTRA_KEY = "shot_conformity"

    # —— 结论规整（只裁剪/归一，不做任何判定）——
    # 问题条数上限、单条文字长度上限：防模型跑题把 JSON 撑爆界面。
    MAX_ISSUES = 12
    MAX_TEXT_CHARS = 600


class ShotConformityPrompts:
    """审查提示词：审查员的全部「判断规则」都在这里，代码里没有判定逻辑。"""
    _CONSTANT_GROUP = True

    # 审查维度代码（结论里的 dimension 取值，前端据此出标签）。
    DIMENSIONS = (
        "actor_identity",      # 人物身份
        "actor_position",      # 人物位置与朝向
        "camera",              # 机位视角
        "scene_layout",        # 布景方位
        "scene_appearance",    # 陈设外观
        "extra_object",        # 多出的物品
        "missing_object",      # 缺失的物品
    )
    CONFIDENCE_LEVELS = ("high", "medium", "low")

    OUTPUT_SCHEMA = (
        "{\n"
        '  "verdict": "pass 或 fail",\n'
        '  "summary": "一句话总体结论",\n'
        '  "confidence": "high 或 medium 或 low",\n'
        '  "observations": {\n'
        '    "shot_image": "成图里实际看到的：人物、位置、视角、场景",\n'
        '    "three_ref": "3D 截图里实际看到的：人偶、位置、机位、布景"\n'
        "  },\n"
        '  "issues": [\n'
        "    {\n"
        '      "dimension": "维度代码",\n'
        '      "severity": "major 或 minor",\n'
        '      "expected": "按 3D 空间/场景图应该是什么样",\n'
        '      "actual": "成图里实际是什么样",\n'
        '      "evidence": "依据哪张图或哪条事实"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "维度代码：actor_identity（人物身份）、actor_position（人物位置与朝向）、"
        "camera（机位视角）、scene_layout（布景方位）、scene_appearance（陈设外观）、"
        "extra_object（多出的物品）、missing_object（缺失的物品）。\n"
        "severity：major = 明显对不上、影响画面正确性；minor = 轻微偏差、不影响整体一致。\n"
        "verdict：存在任一 major 问题 → fail；只有 minor 问题或没有问题 → pass。"
    )

    SYSTEM_PROMPT = (
        "你是影视分镜的「3D 空间一致性审查员」。给你一张分镜成图，以及这一镜在"
        "3D 空间里的真源材料（3D 机位截图、场景图、角色参考图、文字事实）。"
        "请判断这张成图是否符合 3D 空间与场景图的要求，并把对不上的地方逐条说清楚。\n"
        "\n"
        "【以谁为准】优先级从高到低：\n"
        "1. 3D 机位截图——这一镜的机位、人物站位、布景布局的唯一真源；\n"
        "2. 场景图——场景陈设的外观、材质、风格的真源；\n"
        "3. 角色参考图——每个角色长什么样、穿什么；\n"
        "4. 文字事实——由 3D 空间换算出的机位与站位数据；\n"
        "5. 画面描述——只用来了解剧情意图。它与 3D 空间矛盾时以 3D 空间为准；"
        "成图即使符合画面描述，只要与 3D 空间对不上就算不符合。\n"
        "\n"
        "【怎么看 3D 机位截图】它是灰盒布局图：家具和墙体是纯色方块，人物是没有"
        "五官的彩色人偶，人偶颜色与角色的对应关系见文字事实的「站位身份标识」。"
        "合格的成图 = 把这张截图里的同一个机位、同样的人物站位、同样的布景布局，"
        "画成写实画面。\n"
        "\n"
        "【逐项检查】\n"
        "1. 人物身份：成图里的人是否正是这一镜 3D 空间里应该出现的人——人数是否"
        "一致；每人的长相、发型、服装是否与对应角色的参考图相符；有没有 3D 空间里"
        "不存在的人；有没有本应出现在画面里却没画的人。\n"
        "2. 人物位置与朝向：每人在画面的左侧/中间/右侧、离镜头的远近（占画面的大小）、"
        "身体朝向（正脸/侧脸/背影）是否与 3D 截图一致；人物是否站在 3D 里的位置上，"
        "有没有站进家具里、悬空、或与家具穿插。\n"
        "3. 机位视角：成图的景别（特写/近景/中景/全景）、机位高度（平视/俯拍/仰拍）、"
        "拍摄角度与朝向，是否与 3D 截图是同一个机位。特别留意：成图是否其实是"
        "场景图的视角——也就是机位被场景图带偏，没有站在 3D 空间规定的机位上。\n"
        "4. 场景空间：成图里墙、门窗、固定陈设的方位是否与 3D 截图一致；陈设外观"
        "是否符合场景图；有没有 3D 空间里没有的大件物品；有没有 3D 截图里清晰可见"
        "却没画出来的大件；有没有把机位背后或身旁、这个角度不可能看到的东西画进画面。\n"
        "\n"
        "【不算问题的情况】不要报为问题：人偶的姿势细节、表情、服装细节、手持的"
        "小道具、光影与色调、灰盒方块的具体形状——这些是 3D 空间表达不了、由画面"
        "描述和参考图决定的正常内容。3D 截图里的人偶是站姿，成图里的人物坐下、弯腰、"
        "行走等，只要位置与朝向合理就算一致。\n"
        "\n"
        "【工作方式】先分别写下你在成图里和 3D 截图里实际看到的内容，再逐项对比，"
        "最后给结论。只依据实际看到的证据下判断；看不清或无法判断的地方如实说明，"
        "不要猜。\n"
        "\n"
        "【输出】只输出 JSON，不要 markdown 代码块，不要任何解释：\n"
        + OUTPUT_SCHEMA
    )

    # 本镜没有 3D 机位截图时追加（CLI/批次生图时前端未截图）：只能靠文字事实判断。
    NO_THREE_REF_NOTE = (
        "\n\n【本次材料不全】本镜没有 3D 机位截图，只能依据文字事实与场景图判断。"
        "机位与站位的判断把握有限，confidence 不得为 high；"
        "无法判断的项如实说明，不要硬下结论。"
    )

    # —— 用户消息：本镜信息 + 文字事实 + 图片顺序（图片在消息里各自带附图说明）——
    USER_TEXT_TMPL = (
        "【本镜信息】\n"
        "- 景别：{perspective}\n"
        "- 在场角色：{character_desc}\n"
        "- 画面描述（仅背景参考，与 3D 空间矛盾时以 3D 空间为准）：{scene_desc}\n"
        "\n"
        "【文字事实】\n"
        "{facts}\n"
        "\n"
        "【图片顺序】\n"
        "图1：分镜成图（待审查的对象）\n"
        "{image_lines}\n"
        "\n"
        "请按要求审查，只输出 JSON。"
    )

    # —— 附图说明（每张图前的一句话，图号由代码按实际装入顺序填）——
    CAPTION_SHOT = "图{n}：分镜成图（待审查）"
    CAPTION_THREE_REF = "图{n}：本镜 3D 机位截图（灰盒布局图；彩色人偶=人物）"
    CAPTION_SCENE = "图{n}：场景图——{label}"
    CAPTION_ACTOR = "图{n}：角色「{name}」的参考图"
    CAPTION_TOP_VIEW = "图{n}：俯视鸟瞰图（绿色标记=本镜机位的位置与朝向）"
    LINE_NO_THREE_REF = "（本镜没有 3D 机位截图，机位与站位只能依据文字事实判断）"
    LINE_NO_ACTOR_REF = "（未提供角色参考图，人物身份只能依据名字与人数判断）"
