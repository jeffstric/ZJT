"""现成 3D 环境（GLB）绑定解析：location.glb_url 的校验、归一与清单收集。

背景（docs/storyboard/spatial_3d_preview_design.md §29）：部分场景有
Blender 导出的现成 GLB 房间环境（web/assets/scenes/*.glb，Y-up 米制、原点
在地板中心）。location.glb_url 非空即视为该场景绑定 GLB 环境：
- 拆分/补全 3D 代码：注入【现成 3D 环境清单】，首镜 startScene +
  loadEnv('<url>') 替代 makeStage 房间布景；
- 预览载荷：GLB 优先于 location.three_scene_code 体块世界（不叠加渲染）。

URL 口径（与前端 spatial_env_glb.js resolveEnvUrl 对齐）：
- 站内相对路径：`/` 开头（如 /assets/scenes/xxx.glb），由 ZJT web 静态服务直出；
- 绝对地址：http(s):// 开头（外链 CDN/对象存储）。
两者都必须以 .glb 结尾（允许 ?query/#hash 后缀）。其余一律判非法返回 ""。

所有函数 fail-open：脏数据只丢该条/该场景的 GLB 绑定，绝不让拆分、补全、
预览因坏 glb_url 中断。DB 读取为同步函数，异步调用方须自行 to_thread 包裹。
"""
from __future__ import annotations

import json
import logging
import math
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from model.location import LocationModel
from services.storyboard_spatial.three_code import normalize_three_scene_code

logger = logging.getLogger(__name__)


def _num3(value: Any) -> Optional[List[float]]:
    """[x,y,z] 数值三元组；脏/缺 → None。"""
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return None
    out: List[float] = []
    for v in value[:3]:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            return None
    return out


def normalize_spatial_meta(raw: Any) -> Dict[str, Any]:
    """世界坐标空间元数据归一（location.spatial_json / 编辑器 serializeSceneToSpec 口径）。

    返回 {'room': {width,depth,height}, 'objects': [{name,position,size,rotation_y?}]}；
    脏数据/空 → {}（fail-open：下游 prompt 注入无元数据=维持旧行为）。
    objects 截断 40 件（与编辑器序列化上限同口径）。
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    room = raw.get('room')
    if isinstance(room, dict):
        dims: List[float] = []
        ok = True
        for key in ('width', 'depth', 'height'):
            try:
                dims.append(max(0.5, float(room.get(key))))
            except (TypeError, ValueError):
                ok = False
                break
        if ok:
            out['room'] = {'width': dims[0], 'depth': dims[1], 'height': dims[2]}
    objs: List[Dict[str, Any]] = []
    for item in (raw.get('objects') or [])[:40] if isinstance(raw.get('objects'), list) else []:
        if not isinstance(item, dict):
            continue
        pos = _num3(item.get('position'))
        size = _num3(item.get('size'))
        if not pos or not size:
            continue
        entry: Dict[str, Any] = {
            'name': str(item.get('name') or '物件').strip() or '物件',
            'position': pos, 'size': size,
        }
        try:
            ry = float(item.get('rotation_y') or 0.0)
        except (TypeError, ValueError):
            ry = 0.0
        if abs(ry) > 1e-6:
            entry['rotation_y'] = ry
        objs.append(entry)
    if objs:
        out['objects'] = objs
    return out


def format_spatial_meta_prompt(meta: Any) -> str:
    """空间元数据 → prompt 文本块（世界坐标、Y-up 米制、原点=地板中心口径）。

    无 room 且无 objects → ""（零回归：旧行为不变）。
    """
    meta = normalize_spatial_meta(meta)
    if not meta:
        return ""
    lines: List[str] = []
    room = meta.get('room') or {}
    if room:
        lines.append(
            f"房间约 {room['width']:.2f}m(宽)×{room['depth']:.2f}m(深)"
            f"×{room['height']:.2f}m(高)"
        )
    objs = meta.get('objects') or []
    if objs:
        lines.append("家具布局（名称 @ 世界中心 [x,y,z] 米，尺寸 宽×高×深 米，rot=绕Y轴旋转角）：")
        for o in objs:
            px, py, pz = o['position']
            w, h, d = o['size']
            rot = o.get('rotation_y')
            rot_s = f"，rot{math.degrees(rot):.0f}°" if rot else ""
            lines.append(
                f"- {o['name']} @ ({px:.2f},{py:.2f},{pz:.2f}) "
                f"{w:.2f}×{h:.2f}×{d:.2f}{rot_s}"
            )
    return "\n".join(lines)


def room_bounds_from_spatial_meta(spatial_meta: Any) -> Optional[Dict[str, float]]:
    """spatial_json（原文或已归一）的房间矩形 → XZ 包围盒（越界钳制用）。

    编辑器口径：原点=地板中心、房间矩形居中对称，即
    x∈[-width/2, width/2]、z∈[-depth/2, depth/2]。height 不参与 XZ 包围盒，
    故不经 normalize_spatial_meta（其 room 归一要求三维齐备，缺 height 会
    整体丢弃 room——钳制守卫不应因此静默失效），直接从原文取 width/depth。
    无 room/尺寸非法 → None（fail-open，钳制守卫跳过该场景，与无元数据
    时代行为一致）。
    """
    raw = spatial_meta
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    if not isinstance(raw, dict):
        return None
    room = raw.get('room')
    if not isinstance(room, dict):
        return None
    try:
        width = float(room.get('width') or 0)
        depth = float(room.get('depth') or 0)
    except (TypeError, ValueError):
        return None
    if width <= 0 or depth <= 0:
        return None
    return {
        'min_x': -width / 2,
        'max_x': width / 2,
        'min_z': -depth / 2,
        'max_z': depth / 2,
    }


def normalize_env_glb_url(raw: Any) -> str:
    """校验并归一 glb_url；非法/空返回 ""。

    规则：
    - 非字符串、纯空白 → ""；
    - 以 "/" 开头（站内路径）或 http://、https:// 开头 → 候选；
      协议相对 "//host/..." 不接受（页面本身可能 http/https 混跑，语义不明）；
    - 候选取 path 部分（去 query/fragment）须以 .glb 结尾（大小写不敏感）；
    - 通过则返回 strip 后的原始串（保留 query，前端 loader 原样 fetch）。
    """
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not text:
        return ""
    if text.startswith('//'):
        return ""  # 协议相对（页面 http/https 混跑语义不明）
    if text.startswith('/'):
        pass  # 站内相对路径
    elif text.startswith('http://') or text.startswith('https://'):
        pass
    else:
        return ""
    try:
        path = urlsplit(text).path or ''
    except ValueError:
        return ""
    if not path.lower().endswith('.glb'):
        return ""
    return text


def env_glb_from_row(row: Any) -> str:
    """从 location 行对象（LocationModel.get_by_id 结果）取归一后的 glb_url。

    行对象缺属性/None → ""（fail-open，兼容旧行数据）。
    """
    if row is None:
        return ""
    return normalize_env_glb_url(getattr(row, 'glb_url', None))


def env_glb_of(location: Any) -> str:
    """location 行对象**或 dict**（to_dict 结果）的归一 glb_url；未绑定/脏 → ""。

    与 env_glb_from_row 同口径，只是兼容属性访问与键访问两种形态（下游有的
    拿模型行、有的拿 prompt 参考图收集时的 dict）。朝向类消费点（锚点/朝向
    基准）判「是否以 GLB 为权威」统一用它。
    """
    if isinstance(location, dict):
        return normalize_env_glb_url(location.get('glb_url'))
    return env_glb_from_row(location)


def location_world_code(row: Any) -> str:
    """GLB 唯一权威（§30）消费点统一入口：取 location 的「可用世界代码」。

    绑定合法 glb_url 的场景一律返回 ""——房间由序列首镜 loadEnv 承载，
    体块世界不再被任何下游消费（预览/拆分/补全/转换/任务链同口径，
    spatial_3d_preview_design.md §29.2）。未绑定场景返回归一后的
    three_scene_code（无世界为 ""）。

    行对象缺属性/None/脏 glb_url 全部 fail-open：脏 GLB 只丢绑定，
    绝不因此把世界代码误判为可用之外的形态。
    """
    if row is None:
        return ""
    if env_glb_from_row(row):
        return ""
    return normalize_three_scene_code(getattr(row, "three_scene_code", None)) or ""


def collect_env_glbs_by_world(world_id: int) -> List[Dict[str, str]]:
    """收集一个世界下绑定了合法 GLB 环境的场景清单。

    返回 [{'name': 场景名, 'glb_url': 归一地址}]（保持 list_by_world 顺序）；
    glb_url 为空或非法的场景跳过。DB 异常整体 fail-open 返回 []。
    同步 DB 调用：异步调用方必须 asyncio.to_thread 包裹。
    """
    try:
        result = LocationModel.list_by_world(int(world_id), 1, 500)
        rows = (result or {}).get('data') or []
    except Exception:
        logger.exception("env_glbs: load locations for world %s failed", world_id)
        return []
    entries: List[Dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = normalize_env_glb_url(row.get('glb_url'))
        if not url:
            continue
        name = str(row.get('name') or '').strip()
        if not name:
            continue
        entry: Dict[str, Any] = {'name': name, 'glb_url': url}
        # 世界坐标空间元数据（编辑器保存落库 spatial_json，Image #81）：
        # prompt 注入据此摆人物站位/机位；无元数据的场景不带该键（零回归）
        meta = normalize_spatial_meta(row.get('spatial_json'))
        if meta:
            entry['spatial'] = meta
        entries.append(entry)
    return entries


def pick_env_glb(env_glbs: Optional[List[Dict[str, str]]], location_name: str) -> str:
    """按场景名从清单取 GLB 地址；无匹配/入参异常返回 ""。"""
    name = str(location_name or '').strip()
    if not name or not env_glbs:
        return ""
    for entry in env_glbs:
        if not isinstance(entry, dict):
            continue
        if str(entry.get('name') or '').strip() == name:
            return normalize_env_glb_url(entry.get('glb_url'))
    return ""