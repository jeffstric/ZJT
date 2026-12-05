"""Storyboard spatial facade.

Community edition exposes legacy-compatible helpers only. Enterprise edition
registers the full spatial engine implementation through
``services.storyboard_spatial.provider`` (loaded from
``enterprise.services.storyboard_spatial`` at startup).
"""

from .exceptions import StoryboardEnterpriseFeatureRequired
from .provider import (
    get_spatial_provider,
    register_provider,
    require_spatial_provider,
    reset_provider,
)


def _impl():
    provider = get_spatial_provider()
    if provider is not None:
        return provider

    from . import community

    return community


def build_spatial_prompt_context(spatial_layout, spatial_world=None):
    return _impl().build_spatial_prompt_context(spatial_layout, spatial_world)


def build_spatial_world_index(parsed_or_prompt):
    return _impl().build_spatial_world_index(parsed_or_prompt)


def derive_screen_projection(entity, camera_pose, world_index):
    return _impl().derive_screen_projection(entity, camera_pose, world_index)


def repair_spatial_layout_continuity(parsed_data):
    return _impl().repair_spatial_layout_continuity(parsed_data)


# three.js 代码契约（LLM 直出 three.js 空间方案）为纯字符串处理，
# 社区版/企业版行为一致，不进 edition 分发。
from .three_code import (  # noqa: E402
    audit_three_scene_code,
    audit_three_scene_codes_for_shots,
    build_three_code_preview,
    compose_chain,
    extract_anchor_cameras,
    extract_last_set_camera,
    is_sequence_start_code,
    normalize_three_scene_code,
)

# 存量 spatial_layout → three_scene 场景 JSON 转换为纯确定性几何计算，
# 社区版/企业版行为一致，不进 edition 分发（社区实现为唯一真源；2026-11-30
# 修复：此前经 facade 分发到企业包，老投递包缺 three_scene 模块导致
# spatial-previews 接口 AttributeError 500）。
from .three_scene import (  # noqa: E402
    audit_spatial_layout,
    build_three_scene,
)

# 景别取景守卫（纯字符串/几何处理，社区版/企业版通用，不进 edition 分发）。
from .three_framing import (  # noqa: E402
    aspect_from_ratio,
    repair_code_sequence,
    rewrite_set_camera,
)


__all__ = [
    "StoryboardEnterpriseFeatureRequired",
    "get_spatial_provider",
    "register_provider",
    "require_spatial_provider",
    "reset_provider",
    "build_spatial_prompt_context",
    "build_spatial_world_index",
    "derive_screen_projection",
    "repair_spatial_layout_continuity",
    "build_three_scene",
    "audit_spatial_layout",
    "audit_three_scene_code",
    "audit_three_scene_codes_for_shots",
    "build_three_code_preview",
    "compose_chain",
    "extract_anchor_cameras",
    "extract_last_set_camera",
    "is_sequence_start_code",
    "normalize_three_scene_code",
    "aspect_from_ratio",
    "repair_code_sequence",
    "rewrite_set_camera",
]
