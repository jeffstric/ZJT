# -*- coding: utf-8 -*-
"""审查输入收集：把「这一镜在 3D 空间里应该是什么样」整理成喂给审查模型的材料。

只读复用现有能力，不改它们：
- 生图参考图清单：StoryboardAgentCliService.scene_context().reference_image_items
  ——生图时实际注入的同一批参考图（3D 机位截图 / 场景图 / 角色图），场景项已含
  「机位偏角≥90° 换对面图」的替换逻辑。审查对照的就是生图当时给的空间参考；
- 文字事实：构图指令 build_directive_for_scene——机位、每人的画面方位/距离/朝向、
  颜色人偶身份行，与生图提示词里的构图指令同一函数产出；
- 3D 空间指纹：location 布景世界 ⊕ 段内增量链 ⊕ 本镜代码 ⊕ 3D 截图 URL。审查后
  用户再改 3D（机位/站位/布景/重拍截图），指纹变化 → 已存结论标记为过期。
"""
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from config.constant import (
    SpatialPromptConstants,
    StoryboardAutoGenerateConstants,
)

from .constants import ShotConformityConstants as _C
from model.storyboard_scene import StoryboardSceneModel
from services.storyboard_agent_cli_service import (
    StoryboardAgentCliService,
    _compose_location_chain_for_scene,
)
from services.storyboard_reference_prompt_service import (
    build_shot_top_view_item,
    is_three_shot_ref_usable,
    resolve_three_shot_actor_visibility,
)
from services.storyboard_spatial.three_composition import (
    build_directive_for_scene,
    tan_h_from,
)
from services.storyboard_spatial.glb_layout import load_location_glb_boxes
from services.storyboard_spatial.plan_figure import build_shot_plan_item
from services.storyboard_spatial.three_framing import (
    aspect_from_ratio,
    parse_three_code,
)
from utils.media_mapping_util import normalize_site_upload_image_url


@dataclass
class ReviewInputs:
    """一次审查喂给模型的全部材料（url 均为生图参考图同源的站内/公网 URL）。"""
    scene_id: int
    shot_url: str                                   # 待审的分镜成图
    three_ref_url: str = ""                         # 本镜 3D 机位截图（空=无）
    scene_url: str = ""                             # 场景图（默认照片或对面图）
    scene_label: str = ""
    actor_refs: List[Dict[str, str]] = field(default_factory=list)   # [{name, url}]
    top_view_url: str = ""                          # 鸟瞰位的那张图（空=无），是哪种见 top_view_kind
    # 鸟瞰位放的是哪种图："plan" = 3D 场景平面图（绑定 GLB 的场景生图时注入的那张，
    # plan_figure.py）；"" = 前端渲染的俯视鸟瞰图（绿色机位标记）。审查模型的图注不同。
    top_view_kind: str = ""
    wide_scene_url: str = ""                      # 场景宽幅环境参考图（仅当次 image_path 实发时非空）
    perspective: str = ""
    character_desc: str = ""
    scene_desc: str = ""
    composition_directive: str = ""                 # 文字事实（构图指令）
    fingerprint: str = ""                           # 3D 空间指纹（过期判定用）
    # 空间核对清单（storyboard_spatial_prompt_plan.md P3）：3D 镜把冻结的
    # spatial_prompt 逐条拆成 yes/no 断言，判 by-claim 而不是让 judge 自己
    # 比对两个机位描述；非空时 scene_desc 不再传入（叙事空间词退出审查）。
    checklist: List[str] = field(default_factory=list)


def field_of(obj: Any, key: str, default: Any = None) -> Any:
    """dict 行 / ORM 行统一取字段。"""
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def scene_prompt_json(scene: Any) -> Dict[str, Any]:
    """分镜 prompt_json（dict 行 / ORM 行 / JSON 字符串都归一成 dict）。"""
    raw = field_of(scene, "prompt_json")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def has_three_code(prompt_json: Any) -> bool:
    """本镜是否有 3D 空间代码（没有就没有 3D 可比，不审查）。"""
    if not isinstance(prompt_json, dict):
        return False
    return bool(str(prompt_json.get("three_scene_code") or "").strip())


def chain_codes_for_scene(
    scene: Any,
    prompt_json: Dict[str, Any],
    ordered_rows: List[Any],
) -> List[str]:
    """本镜的「location 布景世界 ⊕ 段内增量链」合成链（与 spatial-previews 同口径）。

    复用生图侧 _compose_location_chain_for_scene；任何异常退化为空链
    （审查照常进行，只是文字事实少了前序站位）。
    """
    try:
        sort_value = float(field_of(scene, "sort_order", 0) or 0)
    except (TypeError, ValueError):
        sort_value = 0.0
    try:
        return list(_compose_location_chain_for_scene(scene, prompt_json, sort_value, ordered_rows) or [])
    except Exception:
        return []


def space_fingerprint(chain_codes: List[str], three_code: str, three_ref_url: str) -> str:
    """3D 空间指纹：合成链全部代码 + 本镜代码（含机位 setCamera）+ 本镜 3D 截图 URL 的 sha1。

    本镜代码必须单独计入：合成链（_compose_location_chain_for_scene）只含布景
    世界与之前各镜的增量，不含本镜——漏掉它，用户改了本镜机位结论也不会过期。
    """
    payload = "\n\u241e".join(
        [str(code or "") for code in chain_codes] + [str(three_code or "").strip()]
    )
    payload += "\n\u241e" + str(three_ref_url or "").strip()
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def scene_fingerprints(ordered_rows: List[Any]) -> Dict[int, str]:
    """按故事板顺序一次性算出每镜的 3D 空间指纹（无 3D 代码的镜不进结果）。"""
    rows = list(ordered_rows or [])

    def _sort_key(row: Any) -> float:
        try:
            return float(field_of(row, "sort_order", 0) or 0)
        except (TypeError, ValueError):
            return 0.0

    rows.sort(key=_sort_key)
    out: Dict[int, str] = {}
    for row in rows:
        prompt_json = scene_prompt_json(row)
        if not has_three_code(prompt_json):
            continue
        chain = chain_codes_for_scene(row, prompt_json, rows)
        out[int(field_of(row, "id"))] = space_fingerprint(
            chain,
            str(prompt_json.get("three_scene_code") or ""),
            str(prompt_json.get("three_shot_ref_image") or ""),
        )
    return out


def current_fingerprint(scene: Any) -> str:
    """按库内当前 3D 空间算某一镜的指纹（与 scene_fingerprints 同口径，单镜读取用）。"""
    prompt_json = scene_prompt_json(scene)
    rows = StoryboardSceneModel.list_by_storyboard(int(field_of(scene, "storyboard_id") or 0))
    chain = chain_codes_for_scene(scene, prompt_json, rows)
    return space_fingerprint(
        chain,
        str(prompt_json.get("three_scene_code") or ""),
        str(prompt_json.get("three_shot_ref_image") or ""),
    )


def build_review_inputs(
    scene: Any,
    prompt_json: Dict[str, Any],
    storyboard: Any,
    *,
    shot_url: str,
    chain_codes: Optional[List[str]] = None,
    generation_ref_urls: Optional[List[str]] = None,
) -> Optional[ReviewInputs]:
    """组装一次审查的材料；无 3D 空间代码返回 None。

    这里只收集与翻译，不做任何判定。参考图清单来自生图同一函数
    （scene_context），保证审查对照的材料与生图当时注入的一致。
    宽幅环境图例外：它只在 generate_image 本地清单按需注入、事后才异步落库，
    因此只认 ``generation_ref_urls``（当次 ai_tools.image_path 实发参考图）里
    实际发出的那张；未传或未实发一律不带（fail-closed）。
    """
    three_code = str(prompt_json.get("three_scene_code") or "").strip()
    if not three_code:
        return None

    if chain_codes is None:
        rows = StoryboardSceneModel.list_by_storyboard(int(field_of(storyboard, "id") or 0))
        chain_codes = chain_codes_for_scene(scene, prompt_json, rows)

    # 参考图清单：生图实际注入的同一批（场景项已含对面图替换）；context 里还有
    # 已解析的场景行与后端唯一颜色表版本——下面构图指令的 GLB 物体盒、颜色身份行
    # 与 3D 截图新鲜度校验都取自它，保证审查与生图同源。
    items: List[Dict[str, Any]] = []
    location: Any = None
    actor_colors_hash: Optional[str] = None
    actor_prompt_colors: Dict[str, str] = {}
    try:
        context = StoryboardAgentCliService().scene_context(int(field_of(scene, "id")))
        items = list((context or {}).get("reference_image_items") or [])
        location = (context or {}).get("location")
        actor_colors_hash = (context or {}).get("actor_colors_hash")
        actor_prompt_colors = dict((context or {}).get("actor_prompt_colors") or {})
    except Exception:
        items = []

    # 文字事实：与生图提示词里的构图指令同一函数产出。颜色真源是后端唯一颜色表
    # （actor_prompt_colors），只在 3D 机位截图本身通过统一新鲜度门（版本、代码 hash、
    # 配色表 hash、机位）时才带颜色身份行；否则既不传过期截图也不写身份行。
    three_ref_raw = str(prompt_json.get("three_shot_ref_image") or "").strip()
    three_item = next(
        (item for item in items if item.get("source_type") == "three_shot"), {},
    ) or {}
    three_ref_url = str(three_item.get("url") or three_ref_raw).strip() if is_three_shot_ref_usable(
        prompt_json, actor_colors_hash=actor_colors_hash,
    ) else ""
    directive = ""
    aspect = None
    plan_item: Optional[Dict[str, str]] = None
    try:
        camera = parse_three_code(three_code)["camera"]
        aspect = aspect_from_ratio(str(field_of(storyboard, "workflow_ratio", "") or ""))
        tan_h = tan_h_from(camera.get("fov"), aspect) if camera else None
        scene_text = " ".join(
            str(prompt_json.get(key) or "")
            for key in ("opening_frame_description", "scene_detail", "scene_desc")
        )
        # 绑定 GLB 的场景带上 GLB 物体盒：【机位朝向与背景】段里追加「本镜入画清单」。
        # 与生图提示词同一函数、同一场景行，审查核对的事实才是生图时真正下发的那些。
        glb_boxes = load_location_glb_boxes(location)
        directive = build_directive_for_scene(
            three_code, chain_codes, tan_h=tan_h, include_color_identity=bool(three_ref_url),
            actor_visibility=resolve_three_shot_actor_visibility(prompt_json, aspect=aspect),
            actor_color_names=actor_prompt_colors if three_ref_url else None,
            scene_text=scene_text,
            aspect=aspect,
            glb_boxes=glb_boxes,
        )[0] or ""
        # 鸟瞰位：绑定 GLB 的场景生图时放的是「3D 场景平面图」，审查对照同一张。
        plan_item = build_shot_plan_item(location, three_code, chain_codes, aspect, glb_boxes=glb_boxes)
    except Exception:
        directive = ""
    # 平面图拿不到（未绑定 GLB / 画不出来）→ 前端渲染的俯视鸟瞰图，与生图同口径。
    top_view = plan_item or build_shot_top_view_item(prompt_json) or {}

    # 空间核对清单（storyboard_spatial_prompt_plan.md P3）：冻结的 spatial_prompt
    # 逐条拆成断言（对照构图指令的派生事实 + 成图逐条 yes/no）。清单非空时
    # scene_desc 不传——叙事里的空间词退出审查（事故根因链第 4 环收口）。
    checklist: List[str] = []
    scene_desc = str(prompt_json.get("scene_desc") or "").strip()
    spatial_prompt = str(prompt_json.get("spatial_prompt") or "").strip()
    if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED and spatial_prompt:
        for clause in re.split(r"[。；;\n]", spatial_prompt):
            clause = clause.strip()
            if clause:
                checklist.append(clause)
    if checklist:
        scene_desc = ""

    # 参考图清单的取用（location / character 两类；three_shot 已经上方统一新鲜度门过滤）。
    def _first(source_type: str) -> Dict[str, Any]:
        return next((item for item in items if item.get("source_type") == source_type), {}) or {}

    scene_item = _first("location")
    # 宽幅环境图不在 scene_context.reference_image_items 里，且只在 generate_image
    # 本地清单按需注入（未就绪不加、事后异步落库，门/结构剪枝与参考图超上限也会摘除）。
    # 审查只认当次生成实际发出的参考图（ai_tools.image_path，已截断去重落库），按
    # 落盘 URL 前缀识别其中的 wide——不现查 DB、不复刻剪枝，避免拿事后才生成/换源
    # 重做的 wide 去审一张根本没参考它的成图。保留 image_path 原串，与弹窗 ref_images 一致。
    wide_scene_url = ""
    for ref_url in generation_ref_urls or []:
        raw = str(ref_url or "").strip()
        normalized = normalize_site_upload_image_url(raw) or ""
        if normalized.startswith(StoryboardAutoGenerateConstants.SCENE_WIDE_URL_PREFIX):
            wide_scene_url = raw
            break
    actor_items = [
        item for item in items if item.get("source_type") == "character" and item.get("url")
    ][:_C.MAX_ACTOR_REFS]

    return ReviewInputs(
        scene_id=int(field_of(scene, "id")),
        shot_url=str(shot_url or "").strip(),
        three_ref_url=three_ref_url,
        scene_url=str(scene_item.get("url") or "").strip(),
        scene_label=str(scene_item.get("label") or "场景").strip(),
        actor_refs=[
            {"name": str(item.get("name") or "").strip(), "url": str(item.get("url") or "").strip()}
            for item in actor_items
        ],
        top_view_url=str(top_view.get("url") or "").strip(),
        top_view_kind="plan" if plan_item else "",
        wide_scene_url=wide_scene_url,
        perspective=str(prompt_json.get("perspective") or "").strip(),
        character_desc=str(prompt_json.get("character_desc") or "").strip(),
        scene_desc=scene_desc[: _C.SCENE_DESC_MAX_CHARS],
        composition_directive=directive,
        fingerprint=space_fingerprint(chain_codes, three_code, three_ref_raw),
        checklist=checklist,
    )
