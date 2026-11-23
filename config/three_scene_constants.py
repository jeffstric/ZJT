"""3D 场景（three_scene_code）构图指令常量。"""


class ThreeSceneStageRelationConstants:
    """构图指令「人物与家具关系行」常量（three_composition 消费，2026-11-23）。

    背景（真机 2026-11-23 分镜2/scene808 嵌凳事故）：构图指令只翻 actors+props，
    makeStage 家具（长凳）零文字锚定，生图模型在「侧视横贯近景前景家具 + 人物
    贴家具后方」构成下把 0.45m 凳面画到人物髋部、吞掉双腿（成图凳齐髋 0.85m vs
    正确透视 0.38~0.70m，误差 0.43m≈凳画高 2 倍）。A/B 实验：尾部加一句家具
    关系行 2/2 翻正（G0 对照 2/2 复现）。
    """
    _CONSTANT_GROUP = True

    # 站立者参考身高（米）：与前端 GLB 人偶 GLB_MANNEQUIN_HEIGHT 同源
    # （web/js/storyboard/spatial_mannequin_glb.js），档词按「凳面齐站立者哪里」换算。
    MANNEQUIN_HEIGHT = 1.75

    # 块顶高度 → 档词（凳面高约X米、约到站立者的Y）：上界闭区间，命中即返。
    # 覆盖常见体块：长凳 0.45→膝盖，台面/桌面 0.85→大腿中部，吧台 1.1→腰部。
    HEIGHT_LABELS = (
        (0.25, "脚踝"),
        (0.60, "膝盖"),
        (0.95, "大腿中部"),
        (1.30, "腰部"),
        (float("inf"), "胸口"),
    )

    # 单镜最多输出的家具关系块数（防噪：全屋 10+ 体块时只报与人物构成
    # 前景遮挡的前 N 个，按近缘距机位从近到远排序）。
    MAX_BLOCKS_PER_SCENE = 2

    # 视线参数容差：块进入点须明显先于角色（t_enter < t_actor - EPS）才算
    # 前景遮挡；贴着角色中心的重合由碰撞守卫管辖，不在这里出关系句。
    T_EPS = 1e-3
