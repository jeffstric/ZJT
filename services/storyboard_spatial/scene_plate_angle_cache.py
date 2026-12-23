"""场景朝向分桶缓存（Scene Plate Angle Cache）。

机位朝向与场景基准的偏角落在对面半圈（|Δ| ≥ SCENE_PLATE_DELTA_MIN，90°）时，
生成分镜图前用一张空场景图替换场景库照片。同一 location 的同一画幅只保留
这一张，标签固定为「对面」。已有则复用，绝不另建（多图必然互相矛盾）；
没有才新建，新建失败降级为默认照片，不阻断生图。

铁律（实验结论，勿偏离，见 docs/storyboard/scene_plate_angle_cache.md）：
1. 对面图参考序列按实际可用项注入
   [opposite 平视 3D 截图, 俯视图, 默认场景照片]：3D 截图是机位/左右/构图真源，
   俯视图只辅助墙门窗布局，照片只锚定材质/脏旧/外观。只有照片时走纯 t2i，
   不让照片成为唯一构图锚。edit 失败仍降级纯 t2i。坐标约定见
   docs/storyboard/world_chirality_convention.md。
2. 方位清单程序化：从 three_scene_code 重放状态按相机坐标系算方位词，
   不经 LLM。左右判据以 three_framing._camera_basis 的相机 x 轴（真·相机
   右侧）为准——.tmp_e2e/annot14.html 的 ``cross(fwd, up).negate()`` 与
   lookAt 基相反（v4 实验 prompt 为手写，该 overlay 缺陷未暴露），勿照抄。
3. 材质描述文本化缓存：prompt 的材质段来自 location.material_caption，
   一次性生成（VLM 识图 / 简化降级）写库复用，禁止每次现编——否则对面图
   与默认照片之间材质漂移。

数据契约：
- 对面图条目存 location 级 ``reference_images``（跨故事板共享），元素含
  source="scene_plate_t2i" + ratio + label="对面"。同一画幅只留一条。
  3D 鸟瞰图条目同址存放，source="scene_top_view"。
- 朝向基准 location.reference_yaw：**罗盘方位角口径**（与 compass.py 同一
  约定，2026-12-19 起；历史值为 atan2(dx, dz)，已由 alembic no_191 换算）。
  取自场景 default 锚点（location.anchor_json，世界元数据唯一权威）；GLB
  绑定场景没有 anchor_json 即无基准（不回退旧体块世界、不拿首镜机位猜），
  对面图机制对该场景 fail-open 不启用。基准一经写入不再变动——变动会把
  已有镜的偏角整圈重算；
- 分镜级缓存放 ``prompt_json.scene_plate = {url, ratio, generated_at}``，
  后端 _collect_reference_image_items 据此把场景项替换为对面图。
"""
import hashlib
import json
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.constant import StoryboardAutoGenerateConstants
from config.reference_images_constants import ReferenceImagesConstants
from config.scene_plate_isolation_constants import ScenePlateIsolationConstants as _ISO
from config.three_scene_constants import ThreeSceneEntranceConstants as _ENT
from services.reference_images_merge import merge_entries
from services.storyboard_reference_prompt_service import build_shot_top_view_item
from .scene_plate_prompt import (
    _BEHIND_DEPTH,
    _split_ground,
    _stage_placement,
    _stage_samples,
    replay_plate_state,
)
from services.storyboard_spatial.three_code import (
    SCENE_START_MARKER,
    audit_entrance,
    extract_last_set_camera,
    normalize_three_scene_code,
    world_bounds,
)
from .compass import azimuth_deg
from .env_glbs import env_glb_of
from .location_anchors import parse_anchor_json
from .three_framing_repair import _camera_basis

SCENE_PLATE_SOURCE = ReferenceImagesConstants.SCENE_PLATE_SOURCE

# 3D 俯视鸟瞰图条目 source（存 location.reference_images，与桶图并列）。
# 前端 WebGL 渲染上传，服务端只在桶图生成时把它当 image_edit 参考图，不进分镜生图。
SCENE_TOPVIEW_SOURCE = ReferenceImagesConstants.SCENE_TOPVIEW_SOURCE

# 图例注明文案：挂在被替换后的场景项上（variant_label）。
# 不硬编码「图N」——参考序列里 3D 构图是否为图1取决于该镜是否带机位截图。
# 不写「本镜机位方向」——每场景一张后桶图可能来自其他桶的触发镜视角。
# 2026-11-21 路线A升级为逐图归属表述（防远档全景镜照抄对面图构图）：
# 静态文案只声明「仅材质+禁照抄视角」，机位归属细节由隔离指令段按镜程序化注入。
SCENE_PLATE_LEGEND_NOTE = (
    "同场景对面视角空场景图，仅提供材质与空间结构，严禁照抄它的视角与构图；"
    "本镜机位与画面左右以3D构图截图为准"
)

_PROMPT_RATIO_VERTICAL = ("9:16", "2:3", "3:4", "4:5")
_PROMPT_RATIO_HORIZONTAL = ("16:9", "3:2", "4:3", "5:4", "21:9")

# 简化材质段兜底用的颜色调色板（hex → 中文色名，取最近邻）。
# 拆分 LLM 写的 makeStage color 是示意灰调，这里只求桶与桶之间措辞稳定。
_PLATE_COLOR_PALETTE: Tuple[Tuple[int, str], ...] = (
    (0xffffff, "白色"), (0xeeeeee, "白色"), (0xd9d9d9, "浅灰色"),
    (0xbfbfbf, "灰色"), (0x8c8c8c, "深灰色"), (0x595959, "炭灰色"),
    (0xf5deb3, "米色"), (0xd2b48c, "浅棕色"), (0x8b4513, "棕色"),
    (0x6b4226, "深棕色"), (0xa0522d, "赭色"), (0xc0c0c0, "银灰色"),
    (0xffd700, "金黄色"), (0xdaa520, "暗金色"), (0x4682b4, "钢蓝色"),
    (0x1e3a5f, "深蓝色"), (0x228b22, "深绿色"), (0x90ee90, "浅绿色"),
    (0x8b0000, "深红色"), (0xcd5c5c, "砖红色"), (0x2f2f2f, "黑色"),
    (0x800080, "紫色"), (0xffa500, "橙色"),
)


# ============ 角度换算（纯函数，pytest 边界覆盖） ============


def normalize180(deg: float) -> float:
    """归一化到 (-180, 180]。±180 一律归到 180（正差方向优先）。"""
    value = float(deg) % 360.0
    if value > 180.0:
        value -= 360.0
    if value == -180.0:
        value = 180.0
    return value


def yaw_delta(yaw: float, reference_yaw: float) -> float:
    """机位罗盘方位角相对照片基准的偏角，范围 (-180, 180]。

    正值 = 机位在基准的顺时针侧（世界元数据约定：方位角顺时针增大，
    即基准的右手边），负值 = 逆时针侧。对面图判定只看 |Δ|。
    """
    return normalize180(float(yaw) - float(reference_yaw))


def uses_opposite_plate(delta: float) -> bool:
    """偏角是否落在对面半圈。|Δ| ≥ 90° 用对面图，不到 90° 用默认照片。"""
    return abs(float(delta)) >= float(StoryboardAutoGenerateConstants.SCENE_PLATE_DELTA_MIN)


def _xyz(point: Any, axis: int) -> float:
    """兼容 {'x','y','z'} 字典与 (x, y, z) 序列两种机位坐标形态。"""
    if isinstance(point, dict):
        return float(point.get('x' if axis == 0 else 'y' if axis == 1 else 'z') or 0.0)
    return float(point[axis])


def camera_yaw_deg(eye: Any, target: Any) -> Optional[float]:
    """setCamera 机位朝向（度）：罗盘方位角 ∈ [0, 360)，与 compass.azimuth_deg 同口径。

    世界元数据约定（services/storyboard_spatial/compass.py，全链路唯一真源）：
    0=北(-Z)、90=东(+X)、180=南(+Z)、270=西(-X)，顺时针增大。机位 yaw、
    location.reference_yaw 与偏角 yaw_delta 全部按此口径读写，与对话调整、
    罗盘球、prompt 方位话术同一套数。
    历史（2026-11-19 ~ 2026-12-19）为 atan2(dx, dz)（0=+Z、逆时针）；存量
    reference_yaw 已由 alembic no_191 换算：新值 = (180° − 旧值) mod 360，
    表示的方向不变。退化（eye/target 重合）返回 None。
    """
    dx = _xyz(target, 0) - _xyz(eye, 0)
    dz = _xyz(target, 2) - _xyz(eye, 2)
    if abs(dx) < 1e-9 and abs(dz) < 1e-9:
        return None
    return azimuth_deg((dx, dz), (0.0, 0.0))


# ============ 对面图条目（location.reference_images 元素） ============


def scene_plate_record(
    url: str,
    ratio: str,
    *,
    material_caption_version: int = 1,
    generated_at: str = "",
) -> Dict[str, Any]:
    """对面图条目。一个场景、一种画幅只有这一张，标签固定为「对面」。"""
    return {
        "url": str(url or "").strip(),
        "label": StoryboardAutoGenerateConstants.SCENE_PLATE_OPPOSITE_LABEL,
        "ratio": str(ratio or "").strip(),
        "source": SCENE_PLATE_SOURCE,
        "material_caption_version": int(material_caption_version),
        "generated_at": str(generated_at or ""),
    }


def find_reusable_plate(
    reference_images: Any,
    ratio: str,
) -> Optional[Dict[str, Any]]:
    """按画幅查这一张对面图。没有返回 None，调用方才新建。

    同一画幅只认第一条带 url 的 scene_plate_t2i。60° 桶号不再参与匹配。
    """
    ratio_text = str(ratio or "").strip()
    items = reference_images
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except (TypeError, ValueError):
            return None
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("source") or "") != SCENE_PLATE_SOURCE:
            continue
        if str(item.get("ratio") or "").strip() != ratio_text:
            continue
        if str(item.get("url") or "").strip():
            return item
    return None


def merge_bucket_plate(
    reference_images: Any,
    entry: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """把对面图写进 reference_images：全部 scene_plate_t2i 只留最新这一张。

    2026-11-21 起对面图画幅固定 16:9（画幅口径见 docs 同名文档），每场景一张；
    旧口径（如 9:16 竖图）的条目在写回时一并清掉，避免场景库一竖一横两条
    「对面」并存。手传的多角度图（没有 source=scene_plate_t2i）不受影响。
    ⚠️ reference_images 兼容 JSON 字符串（LocationModel.get_by_id 返回原始
    text 列，不经过 to_dict 解析）——字符串直接当空数组会把已有条目整组丢掉。
    """
    return merge_entries(reference_images, drop_sources={SCENE_PLATE_SOURCE}, append=[entry])


# ============ 场景顶视图条目（location.reference_images 元素，照片衍生） ============
#
# 与 3D 渲染的「本镜绿标鸟瞰」（prompt_json.shot_top_view_image）完全是两回事：
# 这里是**由场景默认照片经 image_edit 生成的俯视顶视图**（提示词「我需要本图的顶视图」），
# location 级一张，替代默认照片作为生图的场景项参考。
# 保鲜键 = source_photo_url：默认照片换了这张顶视图就作废，必须重做。


def scene_photo_topview_record(
    url: str,
    source_photo_url: str,
    *,
    ratio: str = "",
    generated_at: str = "",
) -> Dict[str, Any]:
    """场景顶视图条目。一个场景只有这一张，标签固定为「顶视图」。"""
    return {
        "url": str(url or "").strip(),
        "label": StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_LABEL,
        "ratio": str(ratio or "").strip(),
        "source": StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_SOURCE,
        # 保鲜键：生成时用的源照片。读取侧比对当前 location.reference_image。
        "source_photo_url": str(source_photo_url or "").strip(),
        "generated_at": str(generated_at or ""),
    }


def find_scene_photo_topview(
    reference_images: Any,
    source_photo_url: str,
) -> Optional[Dict[str, Any]]:
    """查当前可用的场景顶视图；没有 / 源照片已变（过期）返回 None。

    保鲜口径：条目的 source_photo_url 必须与当前 location.reference_image 一致，
    否则说明默认照片已换，旧顶视图作废（否则会把旧布局的材质带进新场景）。
    source_photo_url 传空串时不做保鲜比对（调用方拿不到默认照片时的降级）。
    """
    items = reference_images
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except (TypeError, ValueError):
            return None
    if not isinstance(items, list):
        return None
    wanted = str(source_photo_url or "").strip()
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("source") or "") != StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_SOURCE:
            continue
        if not str(item.get("url") or "").strip():
            continue
        if wanted and str(item.get("source_photo_url") or "").strip() != wanted:
            continue
        return item
    return None


def merge_scene_photo_topview(
    reference_images: Any,
    entry: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """把场景顶视图写进 reference_images：只清自己的 source，其它条目原样保留。

    与 merge_bucket_plate 的区别：对面图会清掉**所有画幅**的 scene_plate_t2i，
    这里只清 scene_photo_top_view（每场景固定一张），scene_plate_t2i、手传多角度图、
    迁移遗留条目一律不动。
    ⚠️ reference_images 兼容 JSON 字符串（LocationModel.get_by_id 返回原始 text 列）。
    """
    return merge_entries(
        reference_images,
        drop_sources={StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_SOURCE},
        append=[entry],
    )


# ============ 场景宽幅环境图条目（球面展开全景风格，按 style_version 换代失效） ============


def scene_photo_wide_record(
    url: str,
    source_photo_url: str,
    *,
    ratio: str = "",
    generated_at: str = "",
) -> Dict[str, Any]:
    """场景宽幅环境图条目；source_photo_url 是默认照片保鲜键，style_version 管画法换代。"""
    return {
        "url": str(url or "").strip(),
        "label": StoryboardAutoGenerateConstants.SCENE_WIDE_LABEL,
        "ratio": str(ratio or "").strip(),
        "source": StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE,
        "source_photo_url": str(source_photo_url or "").strip(),
        "generated_at": str(generated_at or ""),
        "style_version": StoryboardAutoGenerateConstants.SCENE_WIDE_STYLE_VERSION,
    }


def find_scene_photo_wide(
    reference_images: Any,
    source_photo_url: str,
) -> Optional[Dict[str, Any]]:
    """查当前可用的宽幅环境图；没有、源照片已变或 style_version 过期返回 None。"""
    items = reference_images
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except (TypeError, ValueError):
            return None
    if not isinstance(items, list):
        return None
    wanted = str(source_photo_url or "").strip()
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("source") or "") != StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE:
            continue
        if not str(item.get("url") or "").strip():
            continue
        if item.get("style_version") != StoryboardAutoGenerateConstants.SCENE_WIDE_STYLE_VERSION:
            continue
        if wanted and str(item.get("source_photo_url") or "").strip() != wanted:
            continue
        return item
    return None


def merge_scene_photo_wide(
    reference_images: Any,
    entry: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """只替换自己的 source；顶视图、对面图和手传参考图均原样保留。"""
    return merge_entries(
        reference_images,
        drop_sources={StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE},
        append=[entry],
    )


# ============ 方位清单（程序化生成，移植自 annot14 实验，左右以 _camera_basis 为真源） ============

# 贴机位带：最近前向距离小于该值的实体视为「贴在相机旁」，不进方位清单
# （真机 2026-11-19 分镜8：洗手台最近采样 f=0.44m 被标「右侧」，实际在
# 相机右后侧画缘之外——单侧方位词对贴机位实体是误导信号）。
_NEAR_CAMERA_BAND = 0.6

# 内部 ID 形态名（如 prop_003）：写进 t2i prompt 会被当成要画的文字/编号，
# 且对画面构图毫无信息量——直接跳过该实体。
_INTERNAL_ID_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]*$")


def _is_internal_id_name(name: str) -> bool:
    return bool(_INTERNAL_ID_NAME_RE.fullmatch(name)) and not re.search(r"[\u4e00-\u9fff]", name)


# 结构性表面（墙/顶/地）：2026-11-22 真机校准——任何室内照片都有"尽头的墙"，
# VL 按"尽头墙"泛化匹配画面里的任意背墙（1304 干跑误 FAIL 实锤）；墙面的
# 出现/缺席不构成照抄证据（门的判别由门洞显式行承担）。实验验证过的强特征
# 全是具体器物（洗手台/方镜/挂衣钩）。窗/门是可判别的开口，不在豁免之列。
_STRUCTURAL_SURFACE_RE = re.compile(r"墙|天花板|吊顶|地面|地板")


def _orientation_word(f: float, r: float) -> str:
    """相机系方位词：背后 / 正前方 / 左侧 / 右侧（annot14 dirWord 的口径）。"""
    if f < 0:
        return "背后"
    if abs(r) / max(f, 0.001) < 0.5:
        return "正前方"
    return "右侧" if r > 0 else "左侧"


def _stage_front_word(stage: Dict[str, Any], basis, eye: Tuple[float, float, float]) -> Optional[Tuple[float, float]]:
    """体块的 (f, r)：沿长边采样，任一采样点在前方即可见，取最近的算方位。

    长墙/走廊的中心点可能在机位背后而边缘在画面里，中心判定会整段误标
    「背后勿画」——与 scene_plate_prompt._stage_placement 同口径。
    返回 None 表示全部采样点都在机位背后。
    """
    z_axis = basis[2]

    def _forward(point: Sequence[float]) -> float:
        # z 轴指向机位后方：f = -dot(rel, z)
        return -((point[0] - eye[0]) * z_axis[0] + (point[2] - eye[2]) * z_axis[2])

    front = [point for point in _stage_samples(stage) if _forward(point) > _BEHIND_DEPTH]
    if not front:
        return None
    nearest = min(front, key=_forward)
    f = _forward(nearest)
    r = (nearest[0] - eye[0]) * basis[0][0] + (nearest[2] - eye[2]) * basis[0][2]
    return f, r


def _point_word(x: float, z: float, basis, eye: Tuple[float, float, float]) -> Tuple[float, float]:
    z_axis = basis[2]
    f = -((x - eye[0]) * z_axis[0] + (z - eye[2]) * z_axis[2])
    r = (x - eye[0]) * basis[0][0] + (z - eye[2]) * basis[0][2]
    return f, r


# ============ 门洞显式行（2026-11-21 门位纠偏，纯几何） ============
# 阈值单一真源在 config/three_scene_constants.py（与拆分提示词/audit 三处
# 共用）——本模块不重复定义数值。


def _code_hash(world_code_text: str) -> str:
    return hashlib.md5(str(world_code_text or "").encode("utf-8")).hexdigest()[:8]


def _entrance_candidates_from_store(
    stored: Any,
    world_code_text: str,
) -> Optional[List[Dict[str, Any]]]:
    """解析 location.entrances 门位登记；code_hash 不匹配/为空返回 None。

    登记版是拆分落库/编辑器保存时「3D 认可的门」的固化快照——hash 与
    当前布景代码一致才采用，保证对面图与拆分时的门同一口径；场景被
    编辑过（hash 变了）回退实时检测，绝不用过期门位。
    """
    if stored is None or isinstance(stored, bool):
        return None
    data = stored
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict):
        return None
    if str(data.get("code_hash") or "") != _code_hash(world_code_text):
        return None
    entries = data.get("entries")
    if not isinstance(entries, list):
        return None
    return [entry for entry in entries if isinstance(entry, dict)]


def _entrance_gap_lines(
    world_code_text: str,
    others: List[Dict[str, Any]],
    basis,
    eye: Tuple[float, float, float],
    stored_entrances: Optional[Any] = None,
) -> List[str]:
    """墙体缺口 → 门洞位置显式指令行，缺口判定直接复用 audit_entrance。

    方位清单只列体块名（近墙左段/近墙右段/门楣），图像模型不知道两段墙之间
    的缺口就是门洞——真机 2026-11-21 保安更衣室对面图把门画到了右侧墙中部
    （两个参照都错：默认照片的门在右墙近端、3D 的门洞在正前方尽头中央）。

    门位候选优先读 location.entrances 登记快照（拆分落库/编辑器保存时固化，
    code_hash 匹配才采用）——「3D 认可的门」一次解析永久一致；未登记（存量
    location）或场景被编辑过（hash 不匹配）回退实时 audit_entrance。
    真源口径与拆分落库时的入口校验完全相同。door_block（实心门体）跳过——
    门体本身是可见体块，清单已有「{名}（方位）」行。缺口中心按相机系出
    方位词；缺口在机位背后（该机位看不到门）不输出。
    墙段名从重放状态反查（端点最贴近缺口两侧），与缺口判定解耦。
    """
    candidates = _entrance_candidates_from_store(stored_entrances, world_code_text)
    if candidates is None:
        diagnostics = audit_entrance(world_code_text)
        candidates = []
        for item in diagnostics:
            if item.get("code") == "entrance_candidates":
                candidates = list(item.get("candidates") or [])
    if not candidates:
        return []
    bounds = world_bounds(world_code_text)
    if not bounds:
        return []

    def _half_along(stage: Dict[str, Any], along: str) -> float:
        return abs(float(stage["width" if along == "x" else "depth"] or 0)) / 2

    def _wall_like(stage: Dict[str, Any]) -> bool:
        # 与 audit 的 _is_wall_like 同阈值（薄 ≤0.6、长 ≥1.5、高 ≥1.2、落地；
        # 贴边在 on_edge 判定里做）
        w = abs(float(stage.get("width") or 0))
        d = abs(float(stage.get("depth") or 0))
        return (
            min(w, d) <= 0.6
            and max(w, d) >= 1.5
            and abs(float(stage.get("height") or 0)) >= 1.2
            and float(stage.get("y") or 0) <= 0.2
        )

    lines: List[str] = []
    for cand in candidates:
        if cand.get("door_block") or cand.get("kind") == "door_block":
            continue
        edge = str(cand.get("edge") or "")
        lo = float(cand.get("from") or 0.0)
        hi = float(cand.get("to") or 0.0)
        if hi - lo > _ENT.DOOR_LINE_WIDTH_MAX:
            continue  # 整面开放侧（房间缺一面墙的敞开口），不是门洞
        mid = (lo + hi) / 2
        if edge == "x-":
            cx, cz = bounds["min_x"], mid
        elif edge == "x+":
            cx, cz = bounds["max_x"], mid
        elif edge == "z-":
            cx, cz = mid, bounds["min_z"]
        elif edge == "z+":
            cx, cz = mid, bounds["max_z"]
        else:
            continue
        f, r = _point_word(cx, cz, basis, eye)
        if f <= _BEHIND_DEPTH:
            continue  # 缺口在机位背后：该机位看不到门，不输出
        # 墙段名：反查贴该边的落地薄墙段，取覆盖端最贴近缺口两侧者。
        # 吞名防御：不同边的墙会在墙角重叠零点几米（左墙 Z 端点越过
        # min_z 边 0.1m），按端点最近取名而不是区间合并。
        fixed_axis = "x" if edge in ("x-", "x+") else "z"
        along_axis = "z" if fixed_axis == "x" else "x"
        edge_line = bounds[{"x-": "min_x", "x+": "max_x", "z-": "min_z", "z+": "max_z"}[edge]]
        on_edge: List[Tuple[float, float, str]] = []
        for stage in others:
            if not _wall_like(stage):
                continue
            fx = float(stage[fixed_axis])
            half_fx = _half_along(stage, fixed_axis)
            if (
                abs((fx - half_fx) - edge_line) > _ENT.DOOR_LINE_NAME_TOL
                and abs((fx + half_fx) - edge_line) > _ENT.DOOR_LINE_NAME_TOL
            ):
                continue
            a = float(stage[along_axis]) - _half_along(stage, along_axis)
            b = float(stage[along_axis]) + _half_along(stage, along_axis)
            name = str(stage.get("name") or "").strip()
            if name:
                on_edge.append((a, b, name))
        left_names = [n for a, b, n in on_edge if b <= hi + 0.05]
        right_names = [n for a, b, n in on_edge if a >= lo - 0.05]
        if not left_names or not right_names:
            # 边端开放（包围盒边到首/末墙段之间）是敞开侧不是门洞：audit 把
            # 它算入口候选（供编辑器标注），但那里没有门扇可画，不出门洞行
            continue
        name_a = max(left_names, key=lambda n: max(b for a, b, nn in on_edge if nn == n))
        name_b = min(right_names, key=lambda n: min(a for a, b, nn in on_edge if nn == n))
        where = f"在「{name_a}」和「{name_b}」之间"
        word = _orientation_word(f, r)
        lines.append(
            f"门洞（{word}）：{where}是一扇通向外部的门洞，"
            "门扇和门框必须画在这个缺口正中，禁止把门画在画面左右两侧的墙上"
        )
        if len(lines) >= _ENT.DOOR_LINE_MAX:
            break
    return lines


def build_orientation_lines(
    codes: Sequence[Any],
    camera: Dict[str, Any],
    stored_entrances: Optional[Any] = None,
) -> List[str]:
    """从 three_scene_code 重放状态生成相机系方位清单（不经 LLM）。

    codes 为该镜及之前全部的 three_scene_code（重放出最终场景状态）；
    camera 为本镜 setCamera 参数 {'eye','target','fov'}。
    可见物行：``{名称}（{方位词}）``，按前向距离近→远排序；
    横跨画面的长体块（墙/成排柜子）单列：``{名称}横在画面里，左右都占到``；
    门洞显式行（墙体缺口检测，见 _entrance_gap_lines）；
    背后物单独成行：``{名称}位于相机背后，一律不要出现在画面中``。
    地面/地板跳过（贯穿全场，方位词无意义）；内部 ID 形态名（prop_003）
    跳过；贴机位带（最近前向 < 0.6m）实体跳过。
    机位坐标兼容 (x,y,z) 序列与 {'x','y','z'} 字典两种形态。
    stored_entrances：location.entrances 门位登记（拆分落库/编辑器保存
    时固化，code_hash 匹配才采用；不匹配/为空回退实时检测）。
    """
    eye_raw = camera.get("eye") or (0.0, 0.0, 0.0)
    target_raw = camera.get("target") or (0.0, 0.0, 0.0)
    eye = (_xyz(eye_raw, 0), _xyz(eye_raw, 1), _xyz(eye_raw, 2))
    target = (_xyz(target_raw, 0), _xyz(target_raw, 1), _xyz(target_raw, 2))
    basis = _camera_basis(eye, target)
    if basis is None:
        return []

    stages, props = replay_plate_state(codes)
    ground, others = _split_ground(stages)
    entries: List[Tuple[str, float]] = []  # (行文, 前向距离 f)
    behind_lines: List[str] = []
    for stage in others:
        name = str(stage.get("name") or "").strip()
        if not name or re.search(r"地面|地板", name) or _is_internal_id_name(name):
            continue
        placement = _stage_placement(stage, basis, eye)
        if placement.get("behind"):
            behind_lines.append(f"{name}位于相机背后，一律不要出现在画面中")
            continue
        word_pair = _stage_front_word(stage, basis, eye)
        if word_pair is None:
            behind_lines.append(f"{name}位于相机背后，一律不要出现在画面中")
            continue
        f, r = word_pair
        if f < _NEAR_CAMERA_BAND:
            continue  # 贴机位：方位词无意义，不进清单误导模型
        if placement.get("spans"):
            # 长墙/成排柜子横跨画面左右：单侧方位词与材质描述自相矛盾
            # （真机 2026-11-19：储物柜行标「右侧」，成图跟材质段画在左侧）
            entries.append((f"{name}横在画面里，左右都占到", f))
            continue
        entries.append((f"{name}（{_orientation_word(f, r)}）", f))
    for prop in props:
        if prop.get("held"):
            continue
        name = str(prop.get("name") or "").strip()
        if not name or re.search(r"地面|地板", name) or _is_internal_id_name(name):
            continue
        x = float(prop.get("x") or 0.0)
        z = float(prop.get("z") or 0.0)
        f, r = _point_word(x, z, basis, eye)
        if f <= _BEHIND_DEPTH:
            behind_lines.append(f"{name}位于相机背后，一律不要出现在画面中")
            continue
        if f < _NEAR_CAMERA_BAND:
            continue  # 贴机位道具不进清单
        entries.append((f"{name}（{_orientation_word(f, r)}）", f))
    entries.sort(key=lambda item: item[1])
    # 门洞显式行只在单场景码上跑：audit_entrance 不处理 startScene 清空边界，
    # 链式多镜码会把历史镜的墙也提进来误检——多段 startScene 时跳过
    # （fail-open；标准路径 opposite 锚点 codes=[world_code] 必单码）。
    code_text = normalize_three_scene_code("\n".join(str(c) for c in codes))
    gap_lines: List[str] = []
    if code_text and code_text.count(SCENE_START_MARKER) <= 1:
        gap_lines = _entrance_gap_lines(
            code_text, others, basis, eye, stored_entrances=stored_entrances)
    return [item[0] for item in entries] + gap_lines + behind_lines


# ============ 机位隔离指令（路线A三件套之二，2026-11-21 拍板实施） ============
# 背景：|Δ|≥90° 分镜注入固定 180° 对面图后，远档全景镜（人物占幅小、无锚定力）
# 成图机位被对面图带偏——真机 storyboard16 分镜6（task 1291）实锤：真机位紧邻
# 洗手台、方镜在身后，成图却把洗手台+方镜+挂衣钩全景搬进画面（构图=对面图
# 元素布局+塞人）。A/B 实验（G2'，temp/scene4_camera_reference_agent_review）：
# 鸟瞰绿标shot机位 + 隔离指令点名不可见实体 + 显式覆盖 scene_desc 矛盾句
# 2/2 消除照抄；只加鸟瞰不加指令无增量（指令是必要项）。
# 阈值单一真源在 config/scene_plate_isolation_constants.py。


def compute_isolation_entities(
    world_code: Any,
    camera: Dict[str, Any],
) -> Dict[str, List[str]]:
    """点名清单：布景世界中对本镜机位不可见的有名实体（prompt 点名 + VL 自检双清单）。

    数据源 = location.three_scene_code（world 布景，makeStage/makeProp）+
    本镜 setCamera。投影用 **xz 水平投影**（handoff §4.2 原口径：
    view_dir = normalize(target-eye) 仅 x,z 分量）——2026-11-22 真机校准：
    早期版本复用带俯仰的 3D 相机基，把 1m 前方头顶的顶灯算成"0.44m 身旁"
    而点名，VL 自检因此把成图天花板上的灯误判为入画（假 FAIL → 空烧重试）。

    判定（不可见候选）：
    - 机位身后：体块沿长边采样点的 xz 前向投影全部 ≤ 0（真·相机平面后方，
      任何向前拍摄的照片都不可能包含）；
    - 机位身旁：存在前方采样且最近前向距离 < NEAR_CAMERA_DISTANCE（0.8m，
      紧贴机身被挡），且实体最大边 ≤ NEAR_ENTITY_MAX_SIZE（1.6m——长墙/
      成排柜近端贴机位但主体沿纵深延伸，透视边是合法画面内容）；
    - 吊顶类豁免：身旁候选的底面高于视点（y > eye_y，顶灯/吊柜）不点名——
      自然照片本就会带到天花板，出现不构成照抄证据（身后候选不豁免）。
    同款孪生豁免：点名清单按"去尾号基名"分组（顶灯一/顶灯二 → 顶灯，
    更衣柜N → 更衣柜），同基名下**任一实体明显在前方**（前向 > NEAR_CAMERA_
    DISTANCE，大概率入画）时，整基不点名——VL 无法区分孪生个体（画面里的
    顶灯是灯一还是灯二？），点名必然误判；对更衣柜类，柜子入画也是文字
    自然的构成（scene_desc 提及），不是对面图证据。

    返回 {"prompt": [...], "check": [...]}：prompt 点名清单（隔离指令
    「不得出现 X、Y」）与 VL 自检判定清单，当前口径下两者一致（单清单，
    拆双清单留扩展）。按距机位水平距离由近到远排序，截断 MAX_NAMED_ENTITIES。
    地面/内部 ID 形态名（prop_003）/手持道具跳过；world 缺失或解析不出实体
    返回空清单（fail-open：指令只注入机位几何描述，不点名）。
    """
    text = normalize_three_scene_code(world_code)
    camera = camera or {}
    eye_raw = camera.get("eye") or (0.0, 0.0, 0.0)
    target_raw = camera.get("target") or (0.0, 0.0, 0.0)
    eye = (_xyz(eye_raw, 0), _xyz(eye_raw, 1), _xyz(eye_raw, 2))
    target = (_xyz(target_raw, 0), _xyz(target_raw, 1), _xyz(target_raw, 2))
    if not text or math.hypot(target[0] - eye[0], target[2] - eye[2]) < 1e-6:
        return {"prompt": [], "check": []}
    # xz 水平视线单位向量（handoff §4.2 口径，不含俯仰）
    vx = target[0] - eye[0]
    vz = target[2] - eye[2]
    norm = math.hypot(vx, vz)
    vx, vz = vx / norm, vz / norm

    stages, props = replay_plate_state([text])
    if not stages and not props:
        return {"prompt": [], "check": []}
    ground, others = _split_ground(stages)

    # (名, 基名, 类别 behind/near, 距机位水平距离, 是否身旁吊顶类)
    candidates: List[Tuple[str, str, str, float, bool]] = []

    def _forward(point: Tuple[float, float]) -> float:
        return (point[0] - eye[0]) * vx + (point[1] - eye[2]) * vz

    def _base_name(name: str) -> str:
        return re.sub(r"[0-9０-９一二三四五六七八九十]+$", "", name) or name

    for stage in others:
        name = str(stage.get("name") or "").strip()
        if not name or re.search(r"地面|地板", name) or _is_internal_id_name(name):
            continue
        if _STRUCTURAL_SURFACE_RE.search(name):
            continue  # 结构面（墙/顶）不点名：任何室内照片都有，非照抄证据
        width = abs(float(stage["width"]))
        depth = abs(float(stage["depth"]))
        # 长边采样（同 _stage_samples 口径），xz 前向投影
        samples = _stage_samples(stage)
        forwards = [_forward((p[0], p[2])) for p in samples]
        center = (float(stage["x"]), float(stage["z"]))
        dist = math.hypot(center[0] - eye[0], center[1] - eye[2])
        size = max(width, depth)
        base = _base_name(name)
        if all(f <= 0.0 for f in forwards):
            candidates.append((name, base, "behind", dist, False))
        elif min(forwards) < _ISO.NEAR_CAMERA_DISTANCE and size <= _ISO.NEAR_ENTITY_MAX_SIZE:
            # 身旁候选：底面高于视点 = 吊顶类（顶灯/吊柜），自然照片会带到，豁免
            ceiling = float(stage.get("y") or 0.0) > eye[1]
            candidates.append((name, base, "near", dist, ceiling))
    for prop in props:
        if prop.get("held"):
            continue
        name = str(prop.get("name") or "").strip()
        if not name or re.search(r"地面|地板", name) or _is_internal_id_name(name):
            continue
        x = float(prop.get("x") or 0.0)
        z = float(prop.get("z") or 0.0)
        f = _forward((x, z))
        dist = math.hypot(x - eye[0], z - eye[2])
        base = _base_name(name)
        if f <= 0.0:
            candidates.append((name, base, "behind", dist, False))
        elif f < _ISO.NEAR_CAMERA_DISTANCE:
            candidates.append((name, base, "near", dist, False))

    # 同款孪生豁免：同基名下任一实体明显在前方（前向 > NEAR_CAMERA_DISTANCE）
    # → 该基名大概率入画，整基不点名（VL 无法区分孪生个体）
    sample_stage_positions: Dict[str, List[float]] = {}
    for stage in others:
        name = str(stage.get("name") or "").strip()
        if not name:
            continue
        base = _base_name(name)
        forwards = [_forward((p[0], p[2])) for p in _stage_samples(stage)]
        sample_stage_positions.setdefault(base, []).extend(forwards)
    for prop in props:
        name = str(prop.get("name") or "").strip()
        if not name:
            continue
        f = _forward((float(prop.get("x") or 0.0), float(prop.get("z") or 0.0)))
        sample_stage_positions.setdefault(_base_name(name), []).append(f)
    ahead_bases = {
        base
        for base, forwards in sample_stage_positions.items()
        if any(f > _ISO.NEAR_CAMERA_DISTANCE for f in forwards)
    }

    def _kept(item: Tuple[str, str, str, float, bool]) -> bool:
        _name, base, kind, _dist, ceiling = item
        if base in ahead_bases:
            return False
        if kind == "near" and ceiling:
            return False
        return True

    named = [item for item in candidates if _kept(item)]
    named.sort(key=lambda item: item[3])
    seen: set = set()
    out: List[str] = []
    for name, _base, _kind, _dist, _ceiling in named:
        if name in seen:
            continue
        seen.add(name)
        out.append(name)
        if len(out) >= _ISO.MAX_NAMED_ENTITIES:
            break
    return {"prompt": out, "check": out}


def _zone_word(value: float, low: float, high: float, axis: str) -> str:
    """实体/机位在包围盒横向（x：西/东）或纵向（z：南/北）的三分区方位词。

    与 photo_camera_solver 布局清单同一坐标系约定：+z=后(北)、-z=前(南)。
    三分位落在中部返回空串（组合时省略）。
    """
    span = float(high) - float(low)
    if span <= 1e-6:
        return ""
    if value < float(low) + span / 3:
        return "西" if axis == "x" else "南"
    if value > float(high) - span / 3:
        return "东" if axis == "x" else "北"
    return ""


def _zone_phrase(x: float, z: float, bounds: Dict[str, float]) -> str:
    words = [
        word for word in (
            _zone_word(x, bounds["min_x"], bounds["max_x"], "x"),
            _zone_word(z, bounds["min_z"], bounds["max_z"], "z"),
        ) if word
    ]
    if not words:
        return "中部"
    if len(words) == 1:
        return f"{words[0]}侧"
    return f"{''.join(words)}角"


def build_isolation_geometry_line(
    world_code: Any,
    camera: Dict[str, Any],
) -> str:
    """机位几何描述行（程序化，setCamera 真源）：站位区域 + 距焦点距离 + 视线朝向。

    G2' 实验模板中「机位站在更衣室内右侧、距门约4.4米」的程序化等价物；
    bounds 缺失（异常布景）退化为只报距焦点距离（fail-open）。
    """
    camera = camera or {}
    eye_raw = camera.get("eye") or (0.0, 0.0, 0.0)
    target_raw = camera.get("target") or (0.0, 0.0, 0.0)
    eye = (_xyz(eye_raw, 0), _xyz(eye_raw, 1), _xyz(eye_raw, 2))
    target = (_xyz(target_raw, 0), _xyz(target_raw, 1), _xyz(target_raw, 2))
    distance = math.dist(eye, target)
    bounds = world_bounds(normalize_three_scene_code(world_code))
    if not bounds:
        return f"本镜机位距焦点约 {distance:.1f} 米"
    return (
        f"本镜机位站在布局{_zone_phrase(eye[0], eye[2], bounds)}"
        f"（俯视鸟瞰图中绿色标记处），距焦点约 {distance:.1f} 米，"
        f"视线朝向布局{_zone_phrase(target[0], target[2], bounds)}"
    )


def _contradiction_clause(scene_desc: str, entities: Sequence[str]) -> str:
    """scene_desc 中与机位矛盾的原文短句（首个命中点名实体的逗号/句号子句）。

    G2' 实验验证的显式覆盖句素材：引用原文并声明以隔离段为准。未命中返回
    空串（不加覆盖句——长凳是 scene_desc 原文自带的弱特征，不点名就别覆盖）。
    """
    text = str(scene_desc or "").strip()
    if not text or not entities:
        return ""
    for clause in re.split(r"[。；！？\n，,]", text):
        clause = clause.strip()
        if not clause:
            continue
        for name in entities:
            if name and name in clause:
                return clause
    return ""


def build_plate_isolation_prompt(
    *,
    entities: Sequence[str],
    geometry_line: str,
    scene_desc: str,
    has_three_shot: bool,
    has_top_view: bool,
) -> str:
    """机位隔离指令段（G2' 实验模板的程序化参数化版，追加到生图 prompt 尾部）。

    图号与实际注入顺序联动：3D构图截图（若有）→ 俯视鸟瞰（若有）→ 对面图，
    编号按该序从 1 递增；前端未产出鸟瞰（has_top_view=False）时整句去掉
    图号引用（图序会变）。点名清单为空时只声明机位归属，不点名（fail-open）；
    scene_desc 命中点名实体词时追加显式覆盖句（实验验证有效）。
    """
    index = 1
    three_shot_text = ""
    if has_three_shot:
        three_shot_text = (
            f"图{index}（3D构图截图）是本镜唯一构图真源：{geometry_line}。"
        )
        index += 1
    top_view_text = ""
    if has_top_view:
        # 2026-12-07 起分镜级鸟瞰只画绿标本镜机位（蓝/红锚点标记仅 location 级
        # 鸟瞰保留，供对面图 t2i 建图用）。故此处不再提蓝/红，避免指向不存在的标记。
        top_view_text = (
            f"图{index}（俯视鸟瞰示意图）仅供理解空间布局：绿色标记是本镜机位——"
            f"{geometry_line if not has_three_shot else '机位位置与朝向以绿标为准'}。"
        )
        index += 1
    plate_text = (
        f"图{index}（写实空场景参考图）只提供墙面、陈设、地面与灯光的材质风格"
        f"——严禁照抄图{index}的视角与构图。"
    )
    if entities:
        names = "、".join(entities)
        special = (
            f"特别注意：本镜机位身后或身旁的{names}在真实视野中不可见，"
            f"画面中不得出现{names}。"
        )
        clause = _contradiction_clause(scene_desc, entities)
        if clause:
            special += f"（上文「{clause}」一句与本镜机位几何矛盾，以本段为准，忽略该句）"
    else:
        special = (
            "特别注意：画面只呈现本镜机位的真实视野，"
            "不要参照写实参考图的取景范围与元素布局。"
        )
    parts = [
        "【机位归属（最高优先级，与上文任何描述冲突时以本段为准）】",
        three_shot_text + top_view_text + plate_text,
        special,
    ]
    return "".join(parts)


# ============ prompt 组装 ============


def _ratio_orientation_word(ratio: str) -> str:
    text = str(ratio or "").strip()
    if text in _PROMPT_RATIO_HORIZONTAL:
        return "横"
    if text in _PROMPT_RATIO_VERTICAL:
        return "竖"
    return ""


# 参考类型固定顺序：prompt 图号与 edit_image URL 数组由同一列表生成。
SCENE_PLATE_REFERENCE_KIND_ORDER = ("opposite_view", "top_view", "photo")

# 角色口径（图号由 build_scene_plate_prompt 按实际 kinds 动态填）。
SCENE_PLATE_OPPOSITE_VIEW_ROLE = (
    "本次成图机位的平视 3D 示意截图（白模/程序渲染，不是照片）："
    "它是本次成图唯一的机位、视角、画面左右和构图真源，不提供写实材质。"
    "成图必须沿用这张图的机位与左右关系，绝不要画成俯视图。"
)
SCENE_PLATE_TOPVIEW_LEGEND = (
    "本场景的俯视布局示意图（程序渲染的示意图，不是照片）："
    "它只辅助墙、门、窗和固定陈设的空间位置与相互关系。"
    "图中红色地面标记是本次成图要用的拍摄机位，机位与视角以红色标记的方向为准；"
    "蓝色地面标记（若图中出现）是场景照片的拍摄机位，仅作对照参考。"
    "成图必须是平视机位的照片级空场景，绝不要画成俯视图、平面图或示意图。"
)
SCENE_PLATE_PHOTO_REFERENCE_ROLE = (
    "本场景的实景照片：只提供墙面/地面颜色与材质、脏旧磨损、家具外观和灯光氛围。"
    "严禁照抄它的机位、视角、左右或构图，不得把远端窗画到对面镜头尽头。"
    "不要把照片左右对调，那不是反方向。画面左右以方位清单和对面 3D 截图为准。"
)


def _reference_legends(kinds: Sequence[str]) -> List[str]:
    """按实际参考种类生成带图号的角色段，与 image_url 数组同序。"""
    ordered = [kind for kind in SCENE_PLATE_REFERENCE_KIND_ORDER if kind in set(kinds or ())]
    index = {kind: i for i, kind in enumerate(ordered, start=1)}
    parts: List[str] = []
    if "opposite_view" in index:
        parts.append(f"图{index['opposite_view']}是{SCENE_PLATE_OPPOSITE_VIEW_ROLE}")
    if "top_view" in index:
        n = index["top_view"]
        if "opposite_view" in index:
            parts.append(
                f"图{n}是本场景的俯视布局示意图（程序渲染的示意图，不是照片）："
                "它只辅助墙、门、窗和固定陈设的空间位置与相互关系，"
                f"不得覆盖图{index['opposite_view']}的机位、视角和画面左右。"
                "成图必须是平视机位的照片级空场景，绝不要画成俯视图、平面图或示意图。"
            )
        else:
            parts.append(f"图{n}是{SCENE_PLATE_TOPVIEW_LEGEND}")
    if "photo" in index:
        n = index["photo"]
        if "opposite_view" in index:
            parts.append(
                f"图{n}是本场景的实景照片：只提供墙面/地面颜色与材质、脏旧磨损、"
                "家具外观和灯光氛围。严禁照抄它的机位、视角、左右或构图，"
                "不得把远端窗画到对面镜头尽头。不要把照片左右对调，那不是反方向。"
                f"画面左右以方位清单和图{index['opposite_view']}为准。"
            )
        else:
            parts.append(
                f"图{n}是本场景的实景照片：只提供墙面/地面颜色与材质、脏旧磨损、"
                "家具外观和灯光氛围。严禁照抄它的机位、视角、左右或构图，"
                "不得把远端窗画到对面镜头尽头。不要把照片左右对调，那不是反方向。"
                "画面左右以方位清单为准。"
            )
    return parts


def build_scene_plate_prompt(
    location_name: str,
    orientation_lines: Sequence[str],
    material_caption: str,
    ratio: str,
    *,
    reference_kinds: Optional[Sequence[str]] = None,
    top_view: bool = False,
    photo_reference: bool = False,
) -> str:
    """空场景 prompt。方位清单/材质段由调用方程序化提供。

    reference_kinds 按固定类型顺序生成实际图号，必须与 edit_image URL 数组同源。
    兼容旧调用：top_view/photo_reference 在未传 reference_kinds 时折成 kinds。
    无参考时纯 t2i，不出现任何图号。
    """
    name = str(location_name or "").strip() or "房间"
    caption = str(material_caption or "").strip()
    orientation_word = _ratio_orientation_word(ratio)
    ratio_line = f"照片级真实感，{orientation_word}构图，画幅比例 {str(ratio or '').strip()}。" if orientation_word else (
        f"照片级真实感，画幅比例 {str(ratio or '').strip()}。"
    )
    if reference_kinds is None:
        kinds: List[str] = []
        if top_view:
            kinds.append("top_view")
        if photo_reference:
            kinds.append("photo")
    else:
        kinds = [kind for kind in SCENE_PLATE_REFERENCE_KIND_ORDER if kind in set(reference_kinds)]
    parts = [
        f"写实摄影风格，{name}内景空场景，画面中没有任何人物。",
        "机位视角与画面构图按以下清单严格组织：",
    ]
    parts.extend(str(line).strip() for line in orientation_lines if str(line).strip())
    if caption:
        parts.append(caption)
    parts.append(ratio_line)
    parts.extend(_reference_legends(kinds))
    return "\n".join(parts)


def material_caption_fallback(location_name: str, codes: Sequence[Any]) -> str:
    """VLM 识图不可用时的简化材质段（doc §8 v1 口径：场景代码颜色词 + 场景名）。

    只做桶间措辞稳定的兜底；真正生效的材质描述仍以 VLM 生成并缓存到
    location.material_caption 为准。
    """
    hexes: List[str] = []
    for code in codes or []:
        text = str(code or "")
        for match in re.finditer(r"color\s*:\s*(0x[0-9a-fA-F]{6})", text):
            hexes.append(match.group(1))
    words: List[str] = []
    seen = set()
    for hex_text in hexes:
        value = int(hex_text, 16)

        def _color_distance(pair: Tuple[int, str]) -> float:
            reference = pair[0]
            return sum(
                ((reference >> shift & 0xff) - (value >> shift & 0xff)) ** 2
                for shift in (0, 8, 16)
            )

        color_name = min(_PLATE_COLOR_PALETTE, key=_color_distance)[1]
        if color_name not in seen:
            seen.add(color_name)
            words.append(color_name)
    tone = "、".join(words[:4]) if words else "中性"
    name = str(location_name or "").strip() or "房间"
    return (
        f"{name}内景：主色调为{tone}，材质与光照风格保持写实日常，"
        "与场景库照片一致——同一种墙面、地面与灯光，不引入照片里没有的新陈设。"
    )


# ============ 生图注入侧：把场景项替换为桶图 ============


def resolve_scene_plate_override(
    prompt_json: Any,
    location: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """解析可用的桶图覆盖（生图收集参考图用）。

    |Δ|≥90° 的镜，只要 location 还有同画幅对面图就注入。偏角不到 90° 不注入。
    校验（任一不过返回 None 走默认照片，重建只能走 ensure 接口）：
    - prompt_json.scene_plate = {url, ratio}（分镜级标记，url 兜底）；
    - location 带 reference_yaw（未启用过本机制的 location 无基准）；GLB
      绑定场景还须有权威 default 锚点（anchor_json）——没有就不拿库内
      reference_yaw 当基准（与 ensure_scene_plate_phase1 同口径）；
    - 用当前 three_scene_code 机位重算 |Δ|≥DELTA_MIN（偏角不够不注入，
      仍走默认照片）；
    - location.reference_images 里仍存在可复用桶图条目（场景库清桶后缓存
      立即失效），url 以条目为真源。

    路线A机位隔离（2026-11-21 拍板）：返回结构追加
    - entities：机位身后/身旁不可见实体点名清单（compute_isolation_entities，
      VL 自检兜底复用同一清单）；
    - isolation_prompt：机位隔离指令段（含图号联动/点名/矛盾覆盖），生图侧
      追加到 prompt 尾部。world 缺失时 entities=[] 且指令退化为纯机位归属声明。
    """
    if not isinstance(prompt_json, dict):
        return None
    plate = prompt_json.get("scene_plate")
    if not isinstance(plate, dict):
        return None
    url = str(plate.get("url") or "").strip()
    if not url:
        return None
    if not isinstance(location, dict):
        return None
    reference_yaw = location.get("reference_yaw")
    if reference_yaw is None:
        return None
    # 以世界元数据为准：GLB 绑定场景的基准只认 anchor_json 的 default 锚点；
    # 没有（库内 reference_yaw 多半是旧体块世界遗留）即不注入。
    glb_bound = bool(env_glb_of(location))
    if glb_bound and not parse_anchor_json(location.get("anchor_json")).get("default"):
        return None
    code = prompt_json.get("three_scene_code")
    if not isinstance(code, str) or not code.strip():
        return None
    camera = extract_last_set_camera(code)
    if not camera:
        return None
    yaw = camera_yaw_deg(camera["eye"], camera["target"])
    if yaw is None:
        return None
    delta = yaw_delta(yaw, reference_yaw)
    if not uses_opposite_plate(delta):
        return None
    entry = find_reusable_plate(location.get("reference_images"), str(plate.get("ratio") or ""))
    if entry is None:
        return None
    # GLB 绑定场景不重放旧体块世界（隔离实体清单退化为空）
    world_code = "" if glb_bound else normalize_three_scene_code(location.get("three_scene_code"))
    isolation_lists = compute_isolation_entities(world_code, camera) if world_code else {"prompt": [], "check": []}
    entities = isolation_lists["prompt"]
    check_entities = isolation_lists["check"]
    has_three_shot = bool(str(prompt_json.get("three_shot_ref_image") or "").strip())
    has_top_view = build_shot_top_view_item(prompt_json) is not None
    isolation_prompt = build_plate_isolation_prompt(
        entities=entities,
        geometry_line=build_isolation_geometry_line(world_code, camera) if world_code else "",
        scene_desc=str(prompt_json.get("scene_desc") or ""),
        has_three_shot=has_three_shot,
        has_top_view=has_top_view,
    )
    return {
        "url": str(entry.get("url") or "").strip() or url,
        "ratio": str(entry.get("ratio") or "").strip(),
        "note": SCENE_PLATE_LEGEND_NOTE,
        "entities": entities,
        # VL 自检判定清单（2026-11-22 真机校准：吊顶类/同款孪生豁免后，
        # 只有"出现即照抄证据"的实体才进判定；与 entities 保持同构可拆）
        "check_entities": check_entities,
        "isolation_prompt": isolation_prompt,
    }
