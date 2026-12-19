"""场景朝向分桶缓存编排层：ensure 判定 / t2i 提交 / 出图落库。

纯函数（桶换算、方位清单、prompt 组装、复用判定）在
scene_plate_angle_cache；本模块只做 DB 读写与生图任务提交编排。
API 层以 asyncio.to_thread 调用（同步 DB/驱动调用不进事件循环，
符合接口非阻塞红线），VLM 材质描述在 API 层以原生异步调用补齐。

时序（用户点生图前的前置 ensure）：
1. ensure_scene_plate_phase1：机位 yaw → 基准初始化 → |Δ|≥90° 才走对面图 →
   已有同画幅对面图直接返回 ready（每场景一张，绝不重建）；
2. 无桶图时 API 层补材质描述（location.material_caption 空则 VLM 识图
   参考照片生成一次并缓存）；
3. ensure_scene_plate_submit：方位清单 + 材质段 → 提交。参考序列按实际
   可用项注入 [opposite 平视 3D 截图, 俯视图, 默认场景照片]；只有照片时
   走纯 t2i。edit 失败降级纯 t2i → 返回 project_id；
4. scene_plate_status：轮询 ai_tools 终态，落库前做对面图手性自检，
   明确反侧最多重试一次，完成后下载落盘、按画幅合并写回
   location.reference_images（同一画幅只留一张，标签为「对面」）。
"""
import logging
import os
import shutil
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx

from config.config_util import get_config
from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    GRID_IMAGE_DOWNLOAD_TIMEOUT,
)
from model.ai_tools import AIToolsModel
from model.location import LocationModel
from model.storyboard import StoryboardModel
from model.storyboard_scene import StoryboardSceneModel
from model.user_tokens import UserTokensModel
from script_writer_core.mcp_tool import edit_image, generate_text_to_image
from services.vl_gateway import resolve_upload_path
from utils.project_path import get_upload_dir

from .scene_plate_angle_cache import (
    SCENE_PLATE_SOURCE,
    build_orientation_lines,
    build_scene_plate_prompt,
    camera_yaw_deg,
    find_reusable_plate,
    material_caption_fallback,
    merge_bucket_plate,
    scene_plate_record,
    normalize180,
    uses_opposite_plate,
    yaw_delta,
)
from .plate_chirality_check import (
    extract_strong_side_entities,
    run_plate_chirality_check_sync,
    stamp_plate_chirality_meta,
)
from .scene_plate_job import _location_id, _prompt_dict
from .location_anchors import resolve_location_anchors
from .env_glbs import env_glb_of, location_world_code
from services.storyboard_spatial.three_code import extract_last_set_camera


logger = logging.getLogger(__name__)


def _load_scene(scene_id: int):
    return StoryboardSceneModel.get_by_id(int(scene_id))


def _storyboard_codes(storyboard_id: int) -> List[Dict[str, Any]]:
    """故事板按镜序的 (id, sort_order, location_id, three_scene_code)，供链式重放与基准初始化。"""
    rows = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
    ordered: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            scene_id = int(row.get("id") or 0)
            sort_order = float(row.get("sort_order") or 0)
        except (TypeError, ValueError):
            continue
        if not scene_id:
            continue
        prompt = _prompt_dict(row)
        ordered.append({
            "id": scene_id,
            "sort_order": sort_order,
            "location_id": _location_id(prompt),
            "code": str(prompt.get("three_scene_code") or ""),
        })
    ordered.sort(key=lambda item: (item["sort_order"], item["id"]))
    return ordered


def _init_reference_yaw(storyboard_id: int, location_id: int) -> Optional[float]:
    """首次启用：取 location 世界 default 锚点的罗盘方位角作朝向基准。

    基准的语义是「该场景照片的朝向」。default 锚点由多模态模型按场景照片
    推导（photo_camera_solver）或编辑器摆点落库（anchor_json），锚点方位角即
    照片机位朝向——与照片语义直接对齐。
    GLB 绑定场景（2026-12-19，以世界元数据为准）没有 anchor_json 就没有
    基准：不回退旧体块世界，也不拿首镜机位猜。
    未绑定 GLB 的存量世界保留旧口径回退：该场景（同 location）首条带
    setCamera 的机位方位角（拆分 LLM 给某场景写首镜机位时以场景库照片为
    参照的假设不总成立，真机故事板15 首镜机位与照片视角相反 180° 教训，
    故只作回退）。
    基准一经写入不再变动（变动会整体重排桶位，破坏既有桶图映射）。
    """
    try:
        location_row = LocationModel.get_by_id(int(location_id))
    except Exception:
        location_row = None
    # 锚点权威（GLB 唯一权威 §30）：anchor_json 优先；绑定 GLB 的场景不回退
    # 旧体块世界码（resolve_location_anchors 统一口径）。
    default_anchor = resolve_location_anchors(location_row).get("default")
    if default_anchor:
        anchor_yaw = camera_yaw_deg(default_anchor["eye"], default_anchor["target"])
        if anchor_yaw is not None:
            return anchor_yaw
    if env_glb_of(location_row):
        return None
    for item in _storyboard_codes(storyboard_id):
        if item.get("location_id") != int(location_id):
            continue
        code = str(item.get("code") or "")
        if not code.strip():
            continue
        camera = extract_last_set_camera(code)
        if not camera:
            continue
        yaw = camera_yaw_deg(camera["eye"], camera["target"])
        if yaw is not None:
            return yaw
    return None


def sync_reference_yaw_to_default_anchor(location: Any) -> Optional[float]:
    """库内 reference_yaw 对齐权威 default 锚点的罗盘方位角（朝向基准唯一写入规则）。

    锚点权威（GLB 唯一权威 §30）：anchor_json 优先，绑定 GLB 的场景不回退旧
    体块世界码（resolve_location_anchors 统一口径）。有 default 锚点时：库内
    为空、或与锚点方位角相差超过 1° 即改写库内值并同步内存行，返回生效的
    基准；没有 default 锚点（或锚点退化）返回 None、不动库。GLB 场景锚点生成
    （glb_anchor_service）落库后调它同步基准，与对面图 ensure 共用这一条规则。
    """
    default_anchor = resolve_location_anchors(location).get("default")
    if not default_anchor:
        return None
    anchor_yaw = camera_yaw_deg(default_anchor["eye"], default_anchor["target"])
    if anchor_yaw is None:
        return None
    stored = getattr(location, "reference_yaw", None)
    try:
        stored_value = float(stored) if stored is not None else None
    except (TypeError, ValueError):
        stored_value = None
    stale = (
        stored_value is None
        or abs(normalize180(stored_value - float(anchor_yaw))) > 1.0
    )
    if stale:
        LocationModel.update(int(location.id), reference_yaw=float(anchor_yaw))
        location.reference_yaw = float(anchor_yaw)
    return float(anchor_yaw)


def _photo_reference_yaw(location: Any, storyboard_id: int) -> Optional[float]:
    """朝向基准以场景世界的 default 锚点为准（罗盘方位角口径）。

    锚点是照片机位。重新拆分会换一份世界，旧的 reference_yaw 若留着，
    新机位会被算成另一个桶，对面机位反而落进 0°。锚点存在且与库存差值
    超过 1° 时改写库存（sync_reference_yaw_to_default_anchor）。
    GLB 绑定场景（以世界元数据为准）没有 anchor_json 的 default 锚点即无
    基准：库内 reference_yaw 多半是旧体块世界遗留，不作数（返回 None，
    对面图机制对该场景不启用）。未绑定 GLB 的存量世界沿用已有值，再没有
    才按首镜机位初始化。
    """
    anchor_yaw = sync_reference_yaw_to_default_anchor(location)
    if anchor_yaw is not None:
        return anchor_yaw
    if env_glb_of(location):
        return None
    stored = getattr(location, "reference_yaw", None)
    try:
        stored_value = float(stored) if stored is not None else None
    except (TypeError, ValueError):
        stored_value = None
    if stored_value is None:
        stored_value = _init_reference_yaw(storyboard_id, int(location.id))
        if stored_value is None:
            return None
        LocationModel.update(int(location.id), reference_yaw=float(stored_value))
        location.reference_yaw = float(stored_value)
    return stored_value


def _replay_codes_for_scene(scene: Any, storyboard_id: int) -> List[str]:
    """该镜及之前全部 three_scene_code（重放出最终场景状态）。"""
    current_prompt = _prompt_dict(scene)
    current_code = str(current_prompt.get("three_scene_code") or "")
    try:
        scene_sort = float(getattr(scene, "sort_order") or 0)
    except (TypeError, ValueError):
        scene_sort = 0.0
    codes: List[str] = []
    for item in _storyboard_codes(int(storyboard_id)):
        if item["id"] == int(getattr(scene, "id")):
            continue
        if item["sort_order"] >= scene_sort:
            continue
        if str(item.get("code") or "").strip():
            codes.append(str(item["code"]))
    if current_code.strip():
        codes.append(current_code)
    return codes


def _plate_token(storyboard: Any, auth_token: str) -> str:
    """服务端提交用令牌：请求头令牌优先，缺省回退故事板主人未过期令牌。"""
    token = str(auth_token or "").strip()
    if token:
        return token
    try:
        return str(UserTokensModel.get_token_by_user_id(int(storyboard.user_id)) or "").strip()
    except Exception:
        return ""


def _absolute_site_upload_url(url: str) -> str:
    """参考图地址公网化与本站校验：只接受本站 /upload/ 资源。

    edit_image 对 image_url 只收 http(s) 绝对 URL（SSRF 校验），相对路径会被
    拒掉导致参考图静默失效——/upload/ 相对路径在此拼 server.host 公网化；
    绝对 URL 必须 host 前缀等于本站且路径以 /upload/ 开头，否则同 host 的
    非上传路径会漏到 edit_image，导致整个多图请求被拒绝。
    无法判定/非本站返回空串，调用方按缺失单项降级。
    """
    text = str(url or "").strip()
    if not text:
        return ""
    host = str((get_config().get("server") or {}).get("host") or "").rstrip("/")
    if text.startswith("/upload/"):
        return f"{host}{text}" if host else ""
    if text.startswith(("http://", "https://")):
        if not host or not text.startswith(host + "/"):
            return ""
        path = urlparse(text).path or ""
        return text if path.startswith("/upload/") else ""
    return ""


def _collect_plate_references(
    opposite_view_url: str,
    top_view_url: str,
    photo_url: str,
    *,
    location_id: Any = None,
) -> List[Dict[str, str]]:
    """按固定顺序收集合法参考：opposite 平视 3D、俯视图、默认照片。单项降级。"""
    items: List[Dict[str, str]] = []
    for kind, raw in (
        ("opposite_view", opposite_view_url),
        ("top_view", top_view_url),
        ("photo", photo_url),
    ):
        text = str(raw or "").strip()
        if not text:
            continue
        abs_url = _absolute_site_upload_url(text)
        if abs_url:
            items.append({"kind": kind, "url": abs_url})
            continue
        logger.warning(
            "[scene-plate] location=%s %s 地址非本站 /upload/ 或 host 未配置，忽略该项: %s",
            location_id, kind, text[:120],
        )
    kinds = [item["kind"] for item in items]
    if kinds == ["photo"]:
        # 只有照片时不让它成为唯一构图锚，走纯 t2i。
        logger.info(
            "[scene-plate] location=%s 仅有场景照片，不作为构图参考，降级纯 t2i",
            location_id,
        )
        return []
    return items


def ensure_scene_plate_phase1(scene_id: int, ratio: str) -> Dict[str, Any]:
    """ensure 第一阶段（同步，to_thread 调用）：桶判定 + 复用查询。

    返回 status ∈ not_needed / ready / need_build；need_build 附带
    下一步所需的 location/storyboard/机位/链式代码上下文。
    """
    scene = _load_scene(int(scene_id))
    if scene is None:
        return {"status": "not_needed", "reason": "no_scene"}
    prompt_json = _prompt_dict(scene)
    code = str(prompt_json.get("three_scene_code") or "")
    camera = extract_last_set_camera(code) if code.strip() else None
    if not camera:
        return {"status": "not_needed", "reason": "no_camera"}
    yaw = camera_yaw_deg(camera["eye"], camera["target"])
    if yaw is None:
        return {"status": "not_needed", "reason": "no_camera"}
    location_id = _location_id(prompt_json)
    if not location_id:
        return {"status": "not_needed", "reason": "no_location"}
    location = LocationModel.get_by_id(int(location_id))
    if location is None:
        return {"status": "not_needed", "reason": "no_location"}

    try:
        storyboard_id = int(getattr(scene, "storyboard_id") or 0)
    except (TypeError, ValueError):
        storyboard_id = 0
    if not storyboard_id:
        return {"status": "not_needed", "reason": "no_storyboard"}

    reference_yaw = _photo_reference_yaw(location, storyboard_id)
    if reference_yaw is None:
        return {"status": "not_needed", "reason": "no_reference_yaw"}

    delta = yaw_delta(yaw, reference_yaw)
    if not uses_opposite_plate(delta):
        return {"status": "not_needed", "delta": round(delta, 1)}

    ratio_text = str(ratio or "").strip() or "16:9"
    # 每场景每画幅一张对面图：已有则复用，绝不新建。
    hit = find_reusable_plate(location.reference_images, ratio_text)
    if hit:
        return {
            "status": "ready",
            "url": str(hit.get("url") or ""),
            "delta": round(delta, 1),
            "ratio": ratio_text,
            "reused": True,
        }

    codes = _replay_codes_for_scene(scene, storyboard_id)
    # 每场景只生成一张对面图，机位固定为布景世界的 opposite 锚点（照片的对面）。
    # 不能用触发镜自己的机位：那一镜往往只剩道具增量，方位清单会变成
    # 「眼镜、领带、衬衫」，图像模型就照抄 0° 照片。没有锚点时回退触发镜。
    anchor_source = ""
    # 锚点权威（GLB 唯一权威 §30）：anchor_json 优先；绑定 GLB 的场景不回退
    # 旧体块世界码（resolve_location_anchors 统一口径）。
    opposite = resolve_location_anchors(location).get("opposite")
    if opposite:
        camera = {
            "eye": opposite["eye"],
            "target": opposite["target"],
            "fov": opposite.get("fov") or 45.0,
        }
        # 方位清单重放世界码体块；GLB 绑定场景按无世界处理（location_world_code
        # 统一口径）→ 空清单走 not_needed（fail-open，GLB 场景的朝向图由前端
        # 鸟瞰通道承载），不再重放旧体块世界。
        world_code = location_world_code(location)
        codes = [world_code] if world_code else []
        anchor_source = "opposite_anchor"
    # 以世界元数据为准：GLB 绑定场景的门位登记（旧体块世界提取）不作数
    glb_bound = bool(env_glb_of(location))
    lines = build_orientation_lines(
        codes, camera,
        stored_entrances=None if glb_bound else getattr(location, "entrances", None))
    if not lines:
        return {"status": "not_needed", "reason": "no_orientation", "delta": round(delta, 1)}

    return {
        "status": "need_build",
        "location_id": int(location.id),
        "location_name": str(getattr(location, "name") or ""),
        "storyboard_id": storyboard_id,
        "delta": round(delta, 1),
        "ratio": ratio_text,
        "orientation_lines": lines,
        "codes": codes,
        "anchor_source": anchor_source,
        "material_caption": str(getattr(location, "material_caption") or "").strip(),
        "reference_image": str(getattr(location, "reference_image") or "").strip(),
    }


def ensure_scene_plate_submit(
    state: Dict[str, Any],
    *,
    auth_token: str = "",
    opposite_view_url: str = "",
    top_view_url: str = "",
    chirality_attempt: int = 1,
) -> Dict[str, Any]:
    """ensure 第二阶段（同步，to_thread 调用）：组 prompt + 提交生成。

    材质段优先用 phase1 读到的缓存 / API 层刚补齐的 VLM 文本；都没有时
    用场景代码颜色词简化兜底（措辞桶间稳定，见 material_caption_fallback）。
    参考序列按实际可用项注入 [opposite 平视 3D, 俯视图, 默认照片]；
    只有照片时走纯 t2i。edit_image 抛错或返回失败时降级纯 t2i，
    并去掉全部图例。chirality_attempt 只写入新元数据，不改变外部请求。
    """
    location_id = state.get("location_id")
    if not location_id:
        return {"status": "failed", "error": "场景上下文缺失"}
    storyboard = StoryboardModel.get_by_id(int(state.get("storyboard_id") or 0))
    if storyboard is None:
        return {"status": "failed", "error": "故事板不存在"}
    token = _plate_token(storyboard, auth_token)
    if not token:
        return {"status": "failed", "error": "没有可用的登录令牌，无法提交空场景图生成"}

    caption = str(state.get("material_caption") or "").strip()
    if not caption:
        caption = material_caption_fallback(
            str(state.get("location_name") or ""), state.get("codes") or []
        )
    references = _collect_plate_references(
        opposite_view_url,
        top_view_url,
        str(state.get("reference_image") or ""),
        location_id=location_id,
    )
    kinds = [item["kind"] for item in references]
    image_url = ",".join(item["url"] for item in references)

    def _build_prompt(reference_kinds: List[str]) -> str:
        return build_scene_plate_prompt(
            str(state.get("location_name") or ""),
            state.get("orientation_lines") or [],
            caption,
            str(state.get("ratio") or ""),
            reference_kinds=reference_kinds,
        )

    submit_kwargs = dict(
        user_id=str(storyboard.user_id),
        world_id=str(storyboard.world_id),
        auth_token=token,
        aspect_ratio=str(state.get("ratio") or "16:9"),
        count=1,
        image_size="1K",
        # 桶键含画幅：ratio/count 必须按本次请求锁定，世界级偏好会把 9:16
        # 覆盖成 16:9（图与桶键不符）或把 1 张放大成 4 张（同桶浪费 4 份算力）
        lock_ratio=True,
        lock_count=True,
    )
    ref_mode = "t2i"
    result = None
    prompt = _build_prompt([])
    if references:
        edit_prompt = _build_prompt(kinds)
        try:
            candidate = edit_image(image_url=image_url, prompt=edit_prompt, **submit_kwargs)
            if candidate.get("success") and (candidate.get("project_ids") or []):
                result = candidate
                ref_mode = "+".join(kinds)
                prompt = edit_prompt
            else:
                logger.warning(
                    "[scene-plate] location=%s 多参考提交失败，降级纯 t2i: %s",
                    location_id, str(candidate.get("error") or "未知错误")[:200],
                )
        except Exception as exc:
            logger.warning(
                "[scene-plate] location=%s 多参考提交异常，降级纯 t2i: %s",
                location_id, exc,
            )
    if result is None:
        prompt = _build_prompt([])
        result = generate_text_to_image(prompt=prompt, **submit_kwargs)
    project_ids = result.get("project_ids") or []
    try:
        project_id = int(project_ids[0]) if project_ids else None
    except (TypeError, ValueError):
        project_id = None
    if not result.get("success") or not project_id:
        return {
            "status": "failed",
            "error": str(result.get("error") or "空场景图提交失败"),
        }
    try:
        attempt = int(chirality_attempt or 1)
    except (TypeError, ValueError):
        attempt = 1
    if attempt < 1:
        attempt = 1
    side_entities = extract_strong_side_entities(state.get("orientation_lines") or [])
    if side_entities:
        used = {item["kind"]: item["url"] for item in references}
        stamp_plate_chirality_meta(project_id, {
            "side_entities": side_entities,
            "attempt": attempt,
            "opposite_view_url": used.get("opposite_view") or _absolute_site_upload_url(opposite_view_url),
            "top_view_url": used.get("top_view") or _absolute_site_upload_url(top_view_url),
        })
    return {
        "status": "submitted",
        "project_id": project_id,
        "delta": state.get("delta"),
        "ratio": str(state.get("ratio") or ""),
        "location_id": int(location_id),
        "prompt": prompt,
        "ref_mode": ref_mode,
    }


def save_material_caption(location_id: int, caption: str) -> bool:
    """材质描述首次生成后写库缓存（后续直接复用，可人工改）。"""
    text = str(caption or "").strip()
    if not text:
        return False
    try:
        LocationModel.update(int(location_id), material_caption=text[:500])
        return True
    except Exception:
        return False


def _plate_local_path(result_url: str) -> Optional[str]:
    """t2i 结果落盘：本机已有文件直接复用，远程 URL 下载到 /upload/location/plate/。"""
    relative = str(result_url or "").strip().replace("\\", "/")
    if not relative:
        return None
    if relative.lower().startswith(("http://", "https://")):
        output_dir = os.path.join(get_upload_dir(), "location", "plate")
        os.makedirs(output_dir, exist_ok=True)
        destination = os.path.join(output_dir, f"scene_plate_{uuid.uuid4().hex}.png")
        timeout = float(GRID_IMAGE_DOWNLOAD_TIMEOUT)
        with httpx.Client(timeout=timeout, verify=False, trust_env=False) as client:
            response = client.get(relative)
            response.raise_for_status()
            with open(destination, "wb") as handle:
                handle.write(response.content)
        return destination
    resolved, _error = resolve_upload_path(relative, user_id=None)
    if resolved and os.path.isfile(resolved):
        plate_dir = os.path.join(get_upload_dir(), "location", "plate")
        os.makedirs(plate_dir, exist_ok=True)
        if os.path.abspath(resolved).startswith(os.path.abspath(plate_dir)):
            return resolved
        destination = os.path.join(plate_dir, f"scene_plate_{uuid.uuid4().hex}.png")
        shutil.copy2(resolved, destination)
        return destination
    return None


def _tool_result_url(tool: Any) -> str:
    raw = getattr(tool, "result_url", None)
    if isinstance(raw, dict):
        return str(raw.get("file_url") or raw.get("url") or "").strip()
    if isinstance(raw, list) and raw:
        first = raw[0]
        if isinstance(first, dict):
            return str(first.get("file_url") or first.get("url") or "").strip()
        return str(first or "").strip()
    return str(raw or "").strip()


def scene_plate_status(
    scene_id: int,
    project_id: int,
    *,
    ratio: str = "",
    bucket: Optional[int] = None,
) -> Dict[str, Any]:
    """轮询 t2i 终态并落库（同步，to_thread 调用）。

    ratio 由前端透传 ensure 响应。完成即按画幅写回 location.reference_images，
    同一画幅只留一张，标签为「对面」。bucket 参数已不再参与落库，保留是为了
    旧页面轮询不报错。之后 prompt_json.scene_plate 由前端写分镜级缓存。
    """
    tool = AIToolsModel.get_by_id(int(project_id))
    if tool is None:
        return {"status": "failed", "error": f"找不到生成任务 {project_id}"}
    status = int(tool.status if tool.status is not None else 0)
    if status != AI_TOOL_STATUS_COMPLETED:
        if status < 0:
            return {
                "status": "failed",
                "error": str(getattr(tool, "message", "") or "").strip() or "空场景图生成失败",
            }
        return {"status": "pending"}

    scene = _load_scene(int(scene_id))
    if scene is None:
        return {"status": "failed", "error": "分镜不存在"}
    prompt_json = _prompt_dict(scene)
    location_id = _location_id(prompt_json)
    if not location_id:
        return {"status": "failed", "error": "分镜没有场景 id"}
    location = LocationModel.get_by_id(int(location_id))
    if location is None:
        return {"status": "failed", "error": "场景不存在"}

    ratio_text = str(ratio or "").strip() or "16:9"

    # 幂等短路：对面图已在库则直接返回既有地址。
    # 不短路的话每次 poll 都重拷一份文件、覆盖条目（URL 漂移 + 文件泄漏，
    # 真机 2026-11-19：同一任务两次 poll 返回两个不同 uuid 文件名）。
    existing = find_reusable_plate(location.reference_images, ratio_text)
    if existing:
        relative_url = str(existing.get("url") or "").strip()
        host = str((get_config().get("server") or {}).get("host") or "").rstrip("/")
        public_url = f"{host}{relative_url}" if host else relative_url
        return {
            "status": "ready",
            "url": public_url,
            "relative_url": relative_url,
            "ratio": ratio_text,
            "location_id": int(location.id),
            "reused": True,
        }

    result_url = _tool_result_url(tool)
    if not result_url:
        return {"status": "failed", "error": "生成完成但没有结果地址"}

    chirality = None
    try:
        chirality = run_plate_chirality_check_sync(int(project_id), result_url)
    except Exception as exc:
        logger.warning(
            "[scene-plate] location=%s 手性自检异常（fail-open 继续落库）: %s",
            location.id, exc,
        )
        chirality = {"verdict": "error", "error": str(exc)[:300], "attempt": 1}

    if chirality and chirality.get("verdict") == "running":
        return {"status": "pending"}

    retry_response = _maybe_retry_plate_chirality(
        scene_id, location, ratio_text, chirality, project_id,
    )
    if retry_response is not None:
        return retry_response

    local_path = _plate_local_path(result_url)
    if not local_path:
        return {"status": "failed", "error": "生成结果不在本机且下载失败", "result_url": result_url}

    host = str((get_config().get("server") or {}).get("host") or "").rstrip("/")
    filename = os.path.basename(local_path)
    relative_url = f"/upload/location/plate/{filename}"
    public_url = f"{host}{relative_url}" if host else relative_url

    entry = scene_plate_record(
        relative_url,
        ratio_text,
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    merged = merge_bucket_plate(location.reference_images, entry)
    LocationModel.update(int(location.id), reference_images=merged)
    payload = {
        "status": "ready",
        "url": public_url,
        "relative_url": relative_url,
        "ratio": ratio_text,
        "location_id": int(location.id),
        "source": SCENE_PLATE_SOURCE,
    }
    if chirality and chirality.get("verdict"):
        payload["chirality_verdict"] = chirality.get("verdict")
        payload["chirality_mismatches"] = list(chirality.get("mismatches") or [])
    return payload


def _maybe_retry_plate_chirality(
    scene_id: int,
    location: Any,
    ratio_text: str,
    chirality: Optional[Dict[str, Any]],
    project_id: int,
) -> Optional[Dict[str, Any]]:
    """首次明确反侧 FAIL 时重提交一次；成功返回 submitted，失败返回 None 继续落库。"""
    if not chirality or chirality.get("verdict") != "fail":
        return None
    try:
        attempt = int(chirality.get("attempt") or 1)
    except (TypeError, ValueError):
        attempt = 1
    if attempt != 1:
        return None
    retry_id = chirality.get("retry_project_id")
    if retry_id:
        try:
            return {
                "status": "submitted",
                "project_id": int(retry_id),
                "ratio": ratio_text,
                "chirality_retry": True,
            }
        except (TypeError, ValueError):
            pass
    try:
        phase = ensure_scene_plate_phase1(int(scene_id), ratio_text)
    except Exception as exc:
        logger.warning(
            "[scene-plate] scene=%s 手性重试重建 phase1 失败（接受当前图）: %s",
            scene_id, exc,
        )
        return None
    if phase.get("status") == "ready":
        return {
            "status": "ready",
            "url": str(phase.get("url") or ""),
            "relative_url": str(phase.get("url") or ""),
            "ratio": str(phase.get("ratio") or ratio_text),
            "location_id": int(location.id),
            "reused": True,
            "chirality_verdict": "fail",
            "chirality_mismatches": list(chirality.get("mismatches") or []),
        }
    if phase.get("status") != "need_build":
        return None
    try:
        submitted = ensure_scene_plate_submit(
            phase,
            opposite_view_url=str(chirality.get("opposite_view_url") or ""),
            top_view_url=str(chirality.get("top_view_url") or ""),
            chirality_attempt=2,
        )
    except Exception as exc:
        logger.warning(
            "[scene-plate] scene=%s 手性重提交异常（接受当前图）: %s",
            scene_id, exc,
        )
        return None
    if submitted.get("status") != "submitted" or not submitted.get("project_id"):
        logger.warning(
            "[scene-plate] scene=%s 手性重提交失败（接受当前图）: %s",
            scene_id, submitted.get("error") or submitted.get("status"),
        )
        return None
    stamp_plate_chirality_meta(int(project_id), {
        "retry_project_id": int(submitted["project_id"]),
    })
    return {
        "status": "submitted",
        "project_id": int(submitted["project_id"]),
        "ratio": str(submitted.get("ratio") or ratio_text),
        "chirality_retry": True,
    }


def update_scene_plate_meta(location_id: int, **fields) -> Dict[str, Any]:
    """location.reference_yaw / material_caption 人工读写入口（管理侧）。"""
    allowed = {}
    if "reference_yaw" in fields:
        try:
            value = fields.get("reference_yaw")
            allowed["reference_yaw"] = float(value) if value is not None else None
        except (TypeError, ValueError):
            return {"updated": False, "error": "reference_yaw 必须是数字"}
    if "material_caption" in fields:
        text = str(fields.get("material_caption") or "").strip()
        allowed["material_caption"] = text[:500] if text else None
    if not allowed:
        return {"updated": False, "error": "没有可更新字段"}
    try:
        LocationModel.update(int(location_id), **allowed)
    except Exception as exc:
        return {"updated": False, "error": str(exc)}
    return {"updated": True, "fields": sorted(allowed.keys())}
