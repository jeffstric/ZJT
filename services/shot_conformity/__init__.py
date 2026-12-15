# -*- coding: utf-8 -*-
"""分镜成图「3D 一致性审查」独立模块：用视觉大模型判断分镜图是否符合 3D 空间与场景图。

解决的问题：分镜成图经常与 3D 空间对不上——人不对/多出人、机位视角不对（照抄了
场景照片或对面图的视角）、幻觉出 3D 里没有的家具、该入画的人缺失——而此前没有任何
「成图 vs 3D」的视觉校验。

判定 100% 由视觉大模型完成（规则全在提示词 services/shot_conformity/constants.py
的 ShotConformityPrompts）；模块代码只做：取材料 → 调模型 → 解析结构化结论 →
落库 → 提供查询接口。

【独立模块约定】本目录可整体搬走（如移到商业版），对现有代码的要求只有：
- 只读复用，不修改现有业务代码：
  * 生图参考图清单 StoryboardAgentCliService.scene_context（审查对照的就是生图
    当时注入的同一批空间参考）；
  * 构图指令 build_directive_for_scene（文字事实）；
  * VL 网关 vl_gateway（call_vl / pick_vl_model / image_url_to_base64）；
- 现有代码里的挂点共 3 处，均带 `[shot-conformity]` 注释，删掉即摘除本模块：
  * api/storyboard.py：get_scene_task_status 选中切换处调用
    spawn_shot_conformity_review；文件末尾 include_router 挂载模块路由；
  * services/storyboard_agent_cli_service.py：_complete_image_batch_item 调用
    spawn_shot_conformity_review。
设计文档：docs/storyboard/shot_conformity_review.md
"""
from .api import build_shot_conformity_router
from .service import (
    get_shot_conformity,
    is_enabled,
    list_storyboard_conformity,
    review_shot_conformity,
    spawn_shot_conformity_review,
)

__all__ = [
    "build_shot_conformity_router",
    "get_shot_conformity",
    "is_enabled",
    "list_storyboard_conformity",
    "review_shot_conformity",
    "spawn_shot_conformity_review",
]
