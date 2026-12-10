"""对面图机位隔离指令（Scene Plate Isolation）专用常量。

独立于 config/constant.py 维护（AGENTS.md 规则 5 的"必要时新增"分支，惯例同
config/three_world_binding_constants.py）：这些阈值只服务「对面图机位吸附修复
路线A」（temp/scene_plate_shot_camera_impl_handoff_20261121.md，2026-11-21 拍板）——
|Δ|≥90° 分镜注入固定 180° 对面图后，远档全景镜成图机位被对面图带偏（真机
storyboard16 分镜6/任务1291 实锤：成图出现真机位身后的洗手台/方镜）。三件套 =
带本镜机位绿标的俯视鸟瞰图 + 程序化机位隔离指令（点名机位身后/身旁不可见实体）
+ VL 自检兜底。

VL 自检的超时常量按 AGENTS.md 规则 9 统一放 config/constant.py（PLATE_ISOLATION_*）。
"""


class ScenePlateIsolationConstants:
    """机位隔离阈值（scene_plate_angle_cache / plate_isolation_check 共用）。"""
    _CONSTANT_GROUP = True

    # —— 点名判定（scene_plate_angle_cache.compute_isolation_entities）——
    # 机位身旁带（米）：实体前向投影 > 0 但最近前向距离小于该值 → 紧贴机身被
    # 机身挡住，真实视野不可见（分镜6 实锤：洗手台距真机位约 0.16m，成图入画
    # 即照抄对面图）。
    NEAR_CAMERA_DISTANCE = 0.8
    # 身旁点名仅限小实体（米）：实体最大边不超过该值才点名。长墙/成排柜的近端
    # 虽贴机位，但主体沿纵深延伸（透视边是合法画面内容，实验模板原句「画面左侧
    # 可以有近处更衣柜的透视边」），点名"不得出现"会误伤。
    NEAR_ENTITY_MAX_SIZE = 1.6
    # 点名清单上限：异常布景（成百实体）不把隔离指令撑爆，按距机位由近到远截断。
    MAX_NAMED_ENTITIES = 6

    # —— VL 自检兜底（plate_isolation_check）——
    # 入画重试上限：首次提交 attempt=1；FAIL 重试一次 attempt=2；仍 FAIL 降级
    # attempt=3 不传写实场景图重新生成（宁缺毋错），降级镜不再自检。
    # 仅在 AUTO_RESUBMIT_ON_FAIL=True 时生效。
    MAX_ISOLATION_RETRY = 1
    # 自动重提开关：自检判 FAIL 后是否自动重新提交生图。默认 False（2026-11-24
    # 用户要求临时关闭）——未经用户同意不替用户重新生成；且点名清单误判率高时
    # （2026-11-24 故事板18 分镜1/2/9：13 次自检 10 次只因储物柜孪生误点名），
    # 重提链会把本来没有的陈设画进降级图并换掉首帧。关闭时自检只回写 verdict
    # 与日志，是否重新生成由用户决定。
    # ⚠️ 重新打开前必须先修两处缺陷（docs/storyboard/scene_plate_angle_cache.md
    # §0.11.3）：① 降级镜摘掉了隔离指令段与点名禁令；② 降级镜不盖章、不再自检。
    AUTO_RESUBMIT_ON_FAIL = False


class ScenePlateChiralityConstants:
    """对面场景图手性自检阈值（plate_chirality_check 专用）。

    只检查刚生成的对面空场景图左右是否与方位清单一致，不并入首帧隔离链。
    明确反侧最多重试一次；缺席/居中/无法判断 fail-open。
    """
    _CONSTANT_GROUP = True

    # 强侧别清单上限：异常布景不把 VL 名单撑爆。
    MAX_SIDE_ENTITIES = 8
    # 明确反侧重试上限：首次 attempt=1；FAIL 重提交一次 attempt=2；仍 FAIL 接受。
    MAX_CHIRALITY_RETRY = 1
