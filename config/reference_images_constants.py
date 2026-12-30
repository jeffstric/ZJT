"""reference_images 条目所有权常量。

独立于 config/constant.py 维护（AGENTS.md 规则 5 的"必要时新增"分支，惯例同
config/scene_plate_isolation_constants.py）。

location.reference_images 是混合所有权容器：不带 source 的条目归草稿（文件仓）所有，
带系统 source 的条目归运行时（DB）所有——由顶视图 / 对面图服务生成、只写 DB。
文件仓 <-> DB 之间的桥接写入（入库发布 / 新会话同步）据此判断哪些条目不归草稿所有。
规则见 docs/backend/reference_images_ownership.md。
"""
from config.constant import StoryboardAutoGenerateConstants


class ReferenceImagesConstants:
    """系统条目来源标记（写在条目的 source 字段上）。"""
    _CONSTANT_GROUP = True

    # 对面图桶图：scene_plate_angle_service 落库，每场景每画幅一张
    SCENE_PLATE_SOURCE = "scene_plate_t2i"
    # 3D 俯视鸟瞰图条目（预留位；截至 2026-12-14 全仓无写入者）
    SCENE_TOPVIEW_SOURCE = "scene_top_view"

    # 全部「运行时所有」的条目来源。新增系统条目类型时必须同步加进来，
    # 否则入库发布会把它当草稿条目覆盖掉（2026-12-14 故事板 25 事故同款）。
    SYSTEM_ENTRY_SOURCES = frozenset({
        SCENE_PLATE_SOURCE,
        SCENE_TOPVIEW_SOURCE,
        # 场景顶视图：字面量以 StoryboardAutoGenerateConstants 为准，这里只做聚合
        StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_SOURCE,
        # 场景宽幅环境图：同为运行时生成、DB 所有的系统条目
        StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE,
    })
