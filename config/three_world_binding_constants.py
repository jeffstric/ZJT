"""场景级 3D「生成侧世界绑定 + 取景可见性」专用常量。

独立于 config/constant.py 维护（AGENTS.md 规则 5 的"必要时新增"分支，
惯例同 config/three_scene_constants.py）：这些阈值只服务
scene_3d_world_binding_design.md 的 P0/P1 改动（世界注入、一致性校验），
与门位检测（three_scene_constants.py）、取景几何（three_framing.py
模块内常量）分属不同功能面，不混放。
"""


class ThreeWorldBindingConstants:
    """世界绑定阈值（script_split_engine / api/storyboard 分解循环共用）。"""
    _CONSTANT_GROUP = True

    # —— P0-A 生成侧世界注入（segment_context['location_worlds']）——
    # 单个 world_code 注入提示词的最大字符数。正常 world 1.5KB 级；
    # 超限截断并 logger.warning，防止异常膨胀的世界把段提示词撑爆。
    WORLD_CODE_PROMPT_MAX_CHARS = 8192

    # —— P1-E 世界一致性几何校验（fail-open，只诊断不改坐标）——
    # makeActor/moveActor 站位越界判定：world_bounds 内缩余量（米）。
    # 贴墙站位（贴着墙站）不告警，只拦"明显站到墙外/屋外"。
    ACTOR_BOUNDS_INSET = 0.2
    # setCamera eye 出界判定：地面包围盒外扩余量（米）。分镜5 真机案例
    # 机位在墙外 0.76m，外扩 0.5m 既容纳贴墙机位又拦穿墙机位。
    CAMERA_OUTSIDE_MARGIN = 0.5
