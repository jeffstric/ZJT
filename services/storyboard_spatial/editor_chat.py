# -*- coding: utf-8 -*-
"""网页版编辑器「对话改建模」队列服务（ZJT 内嵌 editor.html 专用）。

移植自 blender_building_projects 的 chat_requests 队列 + chat_worker
（planner/executor 两段式），适配 ZJT 平台差异：

- 规划不再用只读 claude 会话，改走站内 VLM 链路（vl_gateway.call_vl，
  与 scene_spec_generate / location_world_generate 同一条挑模型/出图路线）；
- 执行不再跑 Blender 构建脚本：产物是「场景规格 spec」（与
  buildSceneFromSpec 的拼装契约同形：room/floor_color/wall_color/objects/
  summary），由编辑器拉取后 three.js 重建 + 截图回传；
- 队列仍是磁盘目录 upload/editor_chat/<rid>/：message.json（状态机
  pending→processing→done/failed）、img_N.*（附件，只在规划时读一次，读入
  内存后即删，见 purge_attachments）、spec.json（产物）、shot.png（编辑器
  视口截图回传）、agent_log.txt / error_log.txt（排障）。

请求由接口层 asyncio.create_task 后台处理（FIFO 由前端串行发送保证，
服务端对同一 rid 幂等：非 pending 直接跳过）。
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import copy
import json
import logging
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from config.constant import (
    EDITOR_CHAT_ATTACHMENT_TTL_SECONDS,
    LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
    LOCATION_WORLD_GEN_LLM_TIMEOUT,
)
from services.storyboard_spatial.exceptions import LocationWorldGenerateError
from services.storyboard_spatial.location_world_generate import pick_generation_model
from services.storyboard_spatial.scene_spec_generate import parse_scene_spec
from services.vl_gateway import call_vl, image_url_to_base64

logger = logging.getLogger(__name__)

# 项目根 = services/storyboard_spatial/ 上溯三级；队列目录与 upload 静态挂载同根
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EDITOR_CHAT_ROOT = os.path.join(PROJECT_ROOT, "upload", "editor_chat")

RID_RE = re.compile(r"^[0-9a-f]{32}$")
STALE_PROCESSING_SEC = 2100        # processing 超 35 分钟视为卡死（服务重启丢任务）
TERMINAL_STATUSES = ("done", "failed")   # 终态：后台任务不再读写该请求
_TS_FORMAT = "%Y-%m-%d %H:%M:%S"          # message.json 时间戳（本地时间）
MAX_IMAGES = 4
MAX_IMAGE_DATAURL_CHARS = 11_000_000   # base64 文本上限（≈8MB 二进制）
MAX_TEXT_CHARS = 2000
_IMG_EXT = {"png": ".png", "jpeg": ".jpg", "jpg": ".jpg", "webp": ".webp", "gif": ".gif"}
_DATA_URL_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,", re.I)

# 附图登记项里的非法片段：任一平台的路径分隔符、父目录引用、空字节（与
# script_writer_core/file_manager.py 的纯文件名校验同口径）。判「裸文件名」
# 不能用 os.path.basename(name) == name：反斜杠只在 Windows 是分隔符，同一份
# message.json 在 Linux / macOS 上会被当成合法文件名，口径随平台漂移。
_UNSAFE_NAME_MARKS = ("/", "\\", "..", "\x00")

# 无图兜底：1x1 透明 PNG（纯文字改建模时 call_vl 仍需要一个 image  part）
_BLANK_PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
              "AAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")

_RETRY_FEEDBACK = ("上一次输出不是合法的场景规格 JSON（缺少 room/objects 或字段无法解析）。"
                   "请只输出一个合法 JSON 对象，不要任何其他文字。")

_MODIFY_SYSTEM_PROMPT = (
    "你是影视美术的 3D 场景布局师。用户在网页 3D 编辑器里用对话修改当前场景："
    "你看当前场景规格（JSON）+ 用户原话（和可选附图），输出修改后的完整场景规格。\n"
    "只返回一个 JSON 对象，不要 Markdown、代码块标记或任何解释文字。\n"
    "\n"
    "坐标系：原点 = 房间地面中心；+x 向右、+z 朝向观察者（0° 照片机位方向）、"
    "+y 向上；单位米。\n"
    "\n"
    "JSON 字段（与当前规格完全同形）：\n"
    '{"room": {"width": 宽, "depth": 进深, "height": 层高}, '
    '"floor_color": "#rrggbb", "wall_color": "#rrggbb", '
    '"objects": [{"name": 中文名, "type": "box|cylinder|sphere|cone", '
    '"size": [w, h, d], "position": [x, y, z], "color": "#rrggbb", '
    '"rotation_y": 弧度}], '
    '"summary": "一句话说明这次改了什么"}\n'
    "\n"
    "要求：\n"
    "1) 只改用户原话明确指出的部件和属性（移/缩/增删/旋转角度等）；未提及的部件"
    "name/type/size/position/color/rotation_y 一律照抄旧值原样输出——服务端会逐项"
    "硬校验，偏差直接回滚。不要引入用户没提的年代/风格/氛围等变化（「90°」是角度"
    "单位，不是年代）。\n"
    "2) 当前规格由编辑器从视口场景序列化而来，可能混入墙体/地板类大块头："
    "这类不属于家具的条目该清理就清理；家具只有被用户提及的才修正坐标/朝向，"
    "未提及的家具即使坐标看似不合理也照抄旧值（服务端硬校验）。\n"
    "3) 空间尺度：若附图或改动涉及空间范围，先按现实标准尺寸（门宽约 0.9 米、"
    "层高约 2.6~3.2 米、床长 1.9~2.0 米、桌高约 0.75 米）推断房间范围，"
    "再让 room 与相关部件比例一致地调整。\n"
    "4) 门和窗必须保留（关闭状态的贴墙薄板，宽边沿墙面、薄边垂直墙面："
    "侧墙上的门 rotation_y 必须是 ±π/2 而不是 0）；所有门保持关闭；"
    "规格里的楼梯护栏/踏步原样保留；"
    "不建模门洞/镜子/画中的景中景内间；床上的被子是一整块垂坠"
    "（顶面+侧垂/脚垂），不要堆叠色块。\n"
    "5) objects 总数不超过 40；position 必须落在房间内部且家具落地"
    "（y = h/2，叠放除外）；颜色 #rrggbb；看不清的宁缺毋滥；不要人物动物。\n"
    "6) 若改动涉及房间尺寸/布局（如「太挤了放大一些」），同步调整 room，"
    "保证视角仍能看全室内主要家具。\n"
)

_NEW_SYSTEM_PROMPT = (
    "你是影视美术的 3D 场景布局师。用户在网页 3D 编辑器里用对话新建场景："
    "按用户文字描述（和可选参考图）输出一份可直接拼装的「场景规格」JSON，"
    "由编辑器 three.js 建模并截图回传。\n"
    "只返回一个 JSON 对象，不要 Markdown、代码块标记或任何解释文字。\n"
    "\n"
    "坐标系：原点 = 房间地面中心；+x 向右、+z 朝向观察者（0° 照片机位方向）、"
    "+y 向上；单位米。\n"
    "\n"
    "JSON 字段：\n"
    '{"room": {"width": 宽, "depth": 进深, "height": 层高}, '
    '"floor_color": "#rrggbb", "wall_color": "#rrggbb", '
    '"objects": [{"name": 中文名, "type": "box|cylinder|sphere|cone", '
    '"size": [w, h, d], "position": [x, y, z], "color": "#rrggbb", '
    '"rotation_y": 弧度}], '
    '"summary": "一句话空间描述（含空间推断依据）"}\n'
    "\n"
    "第一步 · 空间推断（放任何部件之前先做）：\n"
    "- 按现实标准尺寸校准比例：门扇宽约 0.9 米、高约 2.0~2.1 米；双人床长约 2.0 米、"
    "宽 1.5~1.8 米；单人床长约 1.9 米；桌高约 0.75 米；椅坐高约 0.45 米；"
    "普通住宅层高约 2.6~3.2 米。有参考图时结合画面线索估计房间大致范围写入 room。\n"
    "\n"
    "第二步 · 建模（全部部件与 room 自洽）：\n"
    "1) 房间外壳由编辑器自动建（地板+四墙），objects 只列家具物件，6~20 个；"
    "每件用最接近的原体块表达（box/cylinder/sphere/cone），复杂家具可用相近尺寸的组合近似。\n"
    "2) 严禁建模小物件：杯子、瓶子、罐子、碗碟、遥控器、钥匙、水壶、玩具、书本、"
    "纸张、海报等桌面/墙面/地面杂物一律不要出现。\n"
    "3) 门和窗必须建模（空间关键元素）：门是关闭状态的贴墙薄长方体"
    "（约 0.9×2.0×0.08 米，中心 y≈1.0，贴在某面墙上），且门的宽边必须沿墙面、"
    "薄边垂直墙面：北/南墙（z≈±depth/2）上的门 rotation_y=0；"
    "东/西墙（x≈±width/2）上的门必须 rotation_y=±π/2（约 ±1.57 弧度），"
    "严禁侧墙门 rotation_y=0（否则门会垂直插出墙面）；窗是嵌墙薄板"
    "（约 1.2×1.2×0.06 米，中心 y≈1.3~1.6，贴墙，朝向规则同门）；"
    "name 里带「门」/「窗」字。\n"
    "3b) 空间里有楼梯口/天井开口时（如老居民楼楼道）：spec 必须自带分片"
    "「地板」件（name 含「地板」、绕开口留缝）和四面「墙_」件替代编辑器自动外壳"
    "（编辑器检测到这类外壳件就跳过自动建地板/墙）；并沿开口边缘建"
    "「楼梯护栏」节点：每段 size=[段长, 约1.0, 0.08]，position 在开口边线处"
    "（y≈0.5，段与段在开口转角处衔接，可多段围合），编辑器会自动拆成"
    "立柱+竖杆+横杆轮廓；不要建沉到地板以下的踏步（编辑器夹取 y≥0）。"
    "地板/墙/护栏这类大面积件的颜色要用够鲜明的 #rrggbb（编辑器会把过灰的"
    "主色按名字换成调色盘色，同族名物件会各换一色导致拼色）。\n"
    "3c) 参考图是**建筑外景**（立面/楼体外观/街景）时：不建室内四墙壳；"
    "四周墙壳件（墙_北/墙_南/墙_西/墙_东）可以舍弃、不强制保留"
    "（用户 directive：外景只需要照顾楼正面的大致建模）；spec 输出"
    "立面主墙「墙_立面」大板（size=[立面宽, 楼高, 约0.24]）、窗格可省略"
    "（编辑器会按立面墙自动合成完整窗格排布，提交的窗件会被丢弃避免重复）、中央入口"
    "（「单元门」+「单元门雨棚」+「台阶」2~3 级）、窗下「空调外机」（隔户一个即可）、"
    "1~2 根通高「落水管」、室外「地板_室外」地坪；room.height 写楼体真实高度"
    "（上限 30 米）。外景只要求大致轮廓（用户定稿），不要求室内级精细。\n"
    "4) 所有门保持关闭；不建模门洞/镜子/画中的景中景内间；床上的被子是一整块垂坠"
    "（顶面+侧垂/脚垂），不要堆叠色块。\n"
    "5) position 必须落在房间内部、家具落地（y = h/2，叠放除外）、不互相穿插；"
    "沿墙家具贴墙摆放。objects 总数不超过 80（外景立面窗格排布物件多）。\n"
    "6) 颜色用主色 #rrggbb；看不清的宁缺毋滥；不要人物动物。\n"
)


# ==================== 最小改动硬校验 ====================

# 用户实测 bug：只让电视机旋转 90°，VLM 把其他家具朝向/位置一并改了（甚至把
# 「90°」脑补成「90年代出租屋」整体换色）。提示词约束不可靠 → 解析新规格后
# 对着 spec_snapshot 逐项硬校验：用户原话未提及的部件回滚原样。

_SHELL_SIZE = 2.5          # 最大边 ≥ 此值视作墙体/壳类大块头，清理与否交给 VLM
_ROOM_KEYWORDS = ("宽", "深", "高", "空间", "放大", "缩小", "挤", "大小", "色", "颜")


def _is_mentioned(name: Any, text: str) -> bool:
    """用户原话是否提及该部件：名字任一字命中原话即算（宁可宽提不可漏护）。"""
    return any(ch in text for ch in str(name or ""))


def _names_related(a: Any, b: Any) -> bool:
    """旧/新名字是否指同一物：子串包含或共享任一字符（容忍 VLM 轻微改名）。"""
    sa, sb = str(a or "").strip(), str(b or "").strip()
    if not sa or not sb:
        return False
    return sa in sb or sb in sa or any(ch in sb for ch in sa)


def _obj_dims(obj: Dict[str, Any]) -> List[float]:
    size = obj.get("size")
    return size if isinstance(size, list) and len(size) >= 3 else [0.5, 0.5, 0.5]


def _reconcile_modify(old_spec: Dict[str, Any], new_spec: Dict[str, Any],
                      user_text: str) -> Dict[str, Any]:
    """modify 模式最小改动硬校验：原话未提及的部件按快照逐字回滚。

    - 未提及旧家具（非壳类大块头）：VLM 改了 → 回滚原样；被删了 → 补回原样；
    - 提及的旧家具：接受 VLM 新值（含删除）；
    - room/floor_color/wall_color：原话含空间/颜色关键词才接受 VLM 改动；
    返回的 spec 直接落盘供编辑器重建，summary 追加硬校验标记。
    """
    old_objs = [o for o in (old_spec.get("objects") or [])
                if isinstance(o, dict) and str(o.get("name") or "").strip()]
    if not old_objs:
        return new_spec
    text = str(user_text or "")
    rolled = False
    used: set = set()
    kept: List[Dict[str, Any]] = []
    for o in new_spec.get("objects") or []:
        idx = None
        for i, old in enumerate(old_objs):
            if i in used:
                continue
            if _names_related(o.get("name"), old.get("name")):
                idx = i
                break
        if idx is None:
            kept.append(o)      # 快照里没有的新部件（新增/改名）→ 保留
            continue
        used.add(idx)
        old = old_objs[idx]
        if _is_mentioned(old.get("name"), text):
            kept.append(o)      # 原话提及 → 接受 VLM 的改动
        elif max(_obj_dims(old)) >= _SHELL_SIZE:
            kept.append(o)      # 墙/壳类大块头：清理与否交给 VLM
        else:
            kept.append(copy.deepcopy(old))   # 未提及却被改 → 回滚原样
            rolled = True
    for i, old in enumerate(old_objs):
        if i in used or _is_mentioned(old.get("name"), text):
            continue
        if max(_obj_dims(old)) >= _SHELL_SIZE:
            continue            # 壳类大块头被清理 → 允许
        kept.append(copy.deepcopy(old))       # 未提及却被删 → 补回原样
        rolled = True
    if not any(k in text for k in _ROOM_KEYWORDS):
        old_room = old_spec.get("room")
        if isinstance(old_room, dict) and old_room and old_room != new_spec.get("room"):
            new_spec["room"] = copy.deepcopy(old_room)
            rolled = True
        for key in ("floor_color", "wall_color"):
            if old_spec.get(key):
                new_spec[key] = old_spec[key]
    new_spec["objects"] = kept
    if rolled:
        new_spec["summary"] = (str(new_spec.get("summary") or "").strip("；")
                               + "；未提及部件已按原样保留")[:120]
    return new_spec


# ==================== 队列文件 ====================

def _req_dir(root: str, rid: str) -> str:
    return os.path.join(root, rid)


def _msg_path(root: str, rid: str) -> str:
    return os.path.join(_req_dir(root, rid), "message.json")


def read_message(root: str, rid: str) -> Optional[Dict[str, Any]]:
    p = _msg_path(root, rid)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def write_message(root: str, msg: Dict[str, Any]) -> None:
    os.makedirs(_req_dir(root, str(msg.get("id") or "")), exist_ok=True)
    with open(_msg_path(root, str(msg["id"])), "w", encoding="utf-8") as f:
        json.dump(msg, f, ensure_ascii=False, indent=1)


def new_rid() -> str:
    return uuid.uuid4().hex


def create_request(
    root: str,
    *,
    location_id: int,
    text: str,
    images: List[Dict[str, Any]],
    spec: Optional[Dict[str, Any]],
    new_scene: bool,
) -> Dict[str, Any]:
    """建请求目录 + message.json（status=pending）。附件解码落盘 img_N.*
    （规划读入内存后即删，见 purge_attachments）。

    返回 message dict（含 id）。调用方负责校验 text/images/spec 合法性。
    """
    reset_stale_processing(root)
    rid = new_rid()
    rdir = _req_dir(root, rid)
    os.makedirs(rdir, exist_ok=True)
    img_files: List[str] = []
    for i, item in enumerate(images or []):
        data_url = str((item or {}).get("data") or "")
        m = _DATA_URL_RE.match(data_url)
        if not m:
            raise ValueError(f"第 {i + 1} 张附图不是合法的图片 data URL")
        subtype = m.group(1).lower()
        ext = _IMG_EXT.get("jpeg" if subtype == "jpeg" else subtype)
        if ext is None:
            raise ValueError(f"第 {i + 1} 张附图格式不支持：{subtype}")
        b64 = data_url.split(",", 1)[1]
        try:
            raw = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError(f"第 {i + 1} 张附图 base64 解码失败：{e}") from e
        if not raw:
            raise ValueError(f"第 {i + 1} 张附图为空")
        fn = f"img_{i}{ext}"
        with open(os.path.join(rdir, fn), "wb") as f:
            f.write(raw)
        img_files.append(fn)
    msg = {
        "id": rid,
        "location_id": int(location_id),
        "text": str(text or "")[:MAX_TEXT_CHARS],
        "mode": "new" if (new_scene or not spec) else "modify",
        "images": img_files,
        "spec_sent": bool(spec),
        # modify 模式的当前规格快照（编辑器序列化随请求带来；处理/排障用）
        "spec_snapshot": spec if isinstance(spec, dict) else None,
        "status": "pending",
        "reply": "",
        "created_ts": time.strftime(_TS_FORMAT),
        "started_ts": "",
        "shot_ts": "",
    }
    write_message(root, msg)
    return msg


def read_request(root: str, rid: str) -> Optional[Dict[str, Any]]:
    """GET 用：message + spec.json（若有）合并返回。"""
    msg = read_message(root, rid)
    if msg is None:
        return None
    spec_path = os.path.join(_req_dir(root, rid), "spec.json")
    if os.path.exists(spec_path):
        try:
            with open(spec_path, encoding="utf-8") as f:
                msg["spec"] = json.load(f)
        except (OSError, ValueError, json.JSONDecodeError):
            msg["spec"] = None
    else:
        msg["spec"] = None
    return msg


def save_shot(root: str, rid: str, data_url: str) -> bool:
    """编辑器视口截图回传：解码落盘 shot.png 并记 shot_ts。非法/失败返回 False。"""
    msg = read_message(root, rid)
    if msg is None:
        return False
    if not str(data_url or "").startswith("data:image/png;base64,"):
        return False
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except (binascii.Error, ValueError):
        return False
    if not raw:
        return False
    with open(os.path.join(_req_dir(root, rid), "shot.png"), "wb") as f:
        f.write(raw)
    msg["shot_ts"] = str(int(time.time()))
    write_message(root, msg)
    return True


def _parse_ts(value: Any) -> Optional[float]:
    """message.json 时间戳（本地时间）→ epoch 秒；缺失 / 格式错返回 None。"""
    try:
        return time.mktime(time.strptime(str(value or ""), _TS_FORMAT))
    except (ValueError, OverflowError):
        return None


def _is_plain_file_name(name: Any) -> bool:
    """登记项是否为裸文件名（非空字符串，不含 _UNSAFE_NAME_MARKS，不是 .）。

    Windows / Linux / macOS 结论一致（AGENTS.md 规则 6）。
    """
    return (isinstance(name, str) and name not in ("", ".")
            and not any(mark in name for mark in _UNSAFE_NAME_MARKS))


def purge_attachments(root: str, rid: str, msg: Optional[Dict[str, Any]] = None) -> int:
    """删除请求附图，返回删掉的文件数；单个文件删不掉只记日志（fail-open）。

    附图只在规划（_collect_images → VLM）时读一次，之后没有任何代码再读：
    读入内存后、请求终态时各删一次，reset_stale_processing 再兜底存量。
    只认 message.images 登记过的裸文件名（create_request 生成），含路径分隔符
    等非法片段的登记项原样保留（_is_plain_file_name，与平台无关），不会删到
    请求目录之外。msg 的 images 就地收敛为没删掉的文件（调用方负责写回
    message.json，之后不再重复尝试）；msg 未传时从磁盘读。同步磁盘 IO：
    协程里须经 asyncio.to_thread。
    """
    if msg is None:
        msg = read_message(root, rid) or {}
    registered = msg.get("images")
    remaining: List[str] = []
    removed = 0
    for name in registered if isinstance(registered, list) else []:
        if not _is_plain_file_name(name):
            remaining.append(name)  # 非法登记项：不猜，原样留着
            continue
        try:
            os.remove(os.path.join(_req_dir(root, rid), name))
            removed += 1
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("[editor-chat] %s 附图清理失败（忽略）: %s", rid, exc)
            remaining.append(name)
    msg["images"] = remaining
    return removed


def reset_stale_processing(root: str) -> None:
    """队列巡检（每次建请求前跑一遍；同步磁盘 IO，调用方放线程）。

    - 服务重启会丢后台任务：processing 超 35 分钟的卡回 pending（防双开冲突）；
    - 附图清理兜底：已终态（done / failed）的请求、以及创建超过
      EDITOR_CHAT_ATTACHMENT_TTL_SECONDS 仍没终态的遗弃请求（进程被杀、旧版本
      遗留），附图一律删除——正常路径读入内存后即删，这里收尾存量与漏网的。
    """
    if not os.path.isdir(root):
        return
    now = time.time()
    for rid in sorted(os.listdir(root)):
        msg = read_message(root, rid)
        if not msg:
            continue
        created = _parse_ts(msg.get("created_ts"))
        expired = (
            created is not None
            and now - created > EDITOR_CHAT_ATTACHMENT_TTL_SECONDS
        )
        if msg.get("status") in TERMINAL_STATUSES or expired:
            registered = list(msg.get("images") or [])
            purge_attachments(root, rid, msg)
            if msg.get("images") != registered:
                write_message(root, msg)
        if msg.get("status") != "processing":
            continue
        started = _parse_ts(msg.get("started_ts"))
        if started is None:
            continue
        if now - started > STALE_PROCESSING_SEC:
            msg["status"] = "pending"
            msg["reply"] = ""
            write_message(root, msg)
            logger.warning("[editor-chat] %s 卡死 processing → pending（重启丢任务）", rid)


def _append_text(path: str, text: str) -> None:
    """追加写文本日志（agent_log / error_log）。"""
    with open(path, "a", encoding="utf-8", errors="replace") as f:
        f.write(text)


def _write_json(path: str, data: Any) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


async def _read_message_async(root: str, rid: str) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(read_message, root, rid)


async def _write_message_async(root: str, msg: Dict[str, Any]) -> None:
    await asyncio.to_thread(write_message, root, msg)


# ==================== 规划（VLM） ====================

def _data_url_from_file(path: str) -> Optional[str]:
    ext = os.path.splitext(path)[1].lower()
    mime = {".png": "image/png", ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}.get(ext)
    if mime is None:
        return None
    try:
        with open(path, "rb") as f:
            return "data:%s;base64,%s" % (mime, base64.b64encode(f.read()).decode("ascii"))
    except OSError:
        return None


def _attached_image_urls(root: str, rid: str, msg: Dict[str, Any]) -> List[str]:
    """附件 data URL 列表（按序）：读盘 + base64，同步函数，调用方放线程。"""
    return [u for u in (_data_url_from_file(os.path.join(_req_dir(root, rid), fn))
                        for fn in msg.get("images") or []) if u]


async def _collect_images(root: str, rid: str, msg: Dict[str, Any],
                         location: Any) -> Tuple[List[str], Optional[str]]:
    """附件 data URL 列表（按序）；无附件时回退场景默认图。返回 (urls, 错误)。"""
    # 附件读盘（最多 4 张约 8MB）放线程，不阻塞事件循环（AGENTS.md 规则 1）
    urls = await asyncio.to_thread(_attached_image_urls, root, rid, msg)
    if urls:
        return urls, None
    photo = str(getattr(location, "reference_image", None) or "").strip()
    if photo:
        ok, data_url, err = await asyncio.wait_for(
            image_url_to_base64(
                photo,
                compress_timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
                allow_remote=True,
                remote_timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
                user_id=None,
            ),
            timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT + 5,
        )
        if ok and data_url:
            return [data_url], None
        logger.warning("[editor-chat] %s 默认图读取失败（按无图处理）: %s", rid, err)
    return [], None


async def _fail(root: str, rid: str, why: str) -> None:
    """失败收尾：完整输出进 error_log.txt，对话框只展示简短原因。

    只被后台协程调用：磁盘 IO 一律放线程（AGENTS.md 规则 1）。
    """
    msg = await _read_message_async(root, rid) or {"id": rid}
    short = why if len(why) <= 160 else why.splitlines()[0][:160] + "…（详见 error_log.txt）"
    msg["status"] = "failed"
    msg["reply"] = short
    try:
        await asyncio.to_thread(
            _append_text,
            os.path.join(_req_dir(root, rid), "error_log.txt"),
            "\n=== " + time.strftime(_TS_FORMAT) + " ===\n" + why + "\n",
        )
    except OSError:
        pass
    # 终态：附图不会再被读（规划前就失败的请求附图从未被读）——用完即删
    await asyncio.to_thread(purge_attachments, root, rid, msg)
    await _write_message_async(root, msg)


async def process_request(root: str, rid: str, location: Any, *,
                          auth_token: Optional[str] = None,
                          max_attempts: int = 2) -> None:
    """处理一个请求（接口层后台 task 调用）。非 pending 幂等跳过；异常全部落 failed。"""
    try:
        await _process_request(root, rid, location, auth_token=auth_token,
                               max_attempts=max_attempts)
    except Exception as e:  # 后台 task 兜底：任何漏网异常都必须落成 failed
        logger.exception("[editor-chat] %s 处理异常", rid)
        try:
            await _fail(root, rid, f"处理异常: {e}")
        except Exception:
            logger.exception("[editor-chat] %s 失败收尾也异常", rid)


async def _process_request(root: str, rid: str, location: Any, *,
                           auth_token: Optional[str] = None,
                           max_attempts: int = 2) -> None:
    msg = await _read_message_async(root, rid)
    if msg is None or msg.get("status") != "pending":
        return
    msg["status"] = "processing"
    msg["started_ts"] = time.strftime(_TS_FORMAT)
    await _write_message_async(root, msg)
    logger.info("[editor-chat] %s -> processing (location=%s mode=%s)",
                rid, msg.get("location_id"), msg.get("mode"))

    picked = await pick_generation_model(None)
    if not picked:
        await _fail(root, rid, "未配置可用的视觉模型（对话改建模需要能看图的模型）")
        return

    try:
        urls, _ = await _collect_images(root, rid, msg, location)
    except asyncio.TimeoutError:
        urls = []
    # 附图已读入内存（重试复用 urls，不再读盘）：用完即删，磁盘不留副本
    await asyncio.to_thread(purge_attachments, root, rid, msg)
    await _write_message_async(root, msg)
    main_url = urls[0] if urls else _BLANK_PNG
    extra_images = [{"caption": f"参考附图 {i + 1}", "data_url": u}
                    for i, u in enumerate(urls[1:], start=1)]
    if not urls:
        extra_images = []

    is_modify = msg.get("mode") == "modify"
    system = _MODIFY_SYSTEM_PROMPT if is_modify else _NEW_SYSTEM_PROMPT
    scene_name = str(getattr(location, "name", None) or "").strip()
    user_text = str(msg.get("text") or "").strip()
    if scene_name:
        user_text += f"（场景名：{scene_name}）"
    if not urls:
        user_text += "\n（本次没有参考图：请只依据用户文字与当前规格完成修改/生成）"

    sent_spec = ""
    if is_modify:
        # 当前规格：编辑器随请求带来（spec_sent 标记）；磁盘上没有旧 spec 副本，
        # 重发请求时把请求体里的规格快照存进 message 供重试/排障
        sent_spec = json.dumps(msg.get("spec_snapshot") or {}, ensure_ascii=False)

    feedback: Optional[str] = None
    attempts = 0
    while attempts < max_attempts:
        attempts += 1
        prompt = system + (("\n" + feedback) if feedback else "")
        if is_modify:
            prompt += ("\n\n当前场景规格（JSON）：\n" + sent_spec)
        try:
            ok, content, err = await asyncio.wait_for(
                call_vl(
                    prompt,
                    user_text,
                    main_url,
                    extra_images=extra_images or None,
                    model=str(picked.get("name") or ""),
                    llm_timeout=LOCATION_WORLD_GEN_LLM_TIMEOUT,
                    vendor_id=picked.get("vendor_id"),
                    model_id=picked.get("model_id"),
                    auth_token=auth_token,
                    temperature=0.3,
                    max_tokens=3000,
                ),
                timeout=LOCATION_WORLD_GEN_LLM_TIMEOUT + 15,
            )
        except asyncio.TimeoutError:
            feedback = _RETRY_FEEDBACK
            logger.warning("[editor-chat] %s 第 %s 次调用超时", rid, attempts)
            continue
        if not ok:
            feedback = _RETRY_FEEDBACK
            logger.warning("[editor-chat] %s 第 %s 次调用失败: %s", rid, attempts, err)
            continue
        try:
            await asyncio.to_thread(
                _append_text,
                os.path.join(_req_dir(root, rid), "agent_log.txt"),
                (content or "")[-8000:] + "\n",
            )
            spec = parse_scene_spec(content)
        except LocationWorldGenerateError as e:
            feedback = str(e)
            logger.warning("[editor-chat] %s 第 %s 次输出非法: %s", rid, attempts, e)
            continue
        except OSError:
            feedback = _RETRY_FEEDBACK
            continue
        if is_modify:
            # 最小改动硬校验：原话未提及的部件按快照回滚原样（防「只转电视
            # 机、别的家具跟着转」这类 VLM 顺手重写）
            spec = _reconcile_modify(msg.get("spec_snapshot") or {}, spec,
                                     str(msg.get("text") or ""))
        await asyncio.to_thread(
            _write_json, os.path.join(_req_dir(root, rid), "spec.json"), spec)
        msg = await _read_message_async(root, rid) or msg
        note = str(spec.get("summary") or "").strip()
        msg["status"] = "done"
        msg["reply"] = (
            (f"已按你的要求更新场景：{note}" if is_modify else f"已生成新场景规格：{note}")
            + f"（共 {len(spec.get('objects') or [])} 件物件）。"
            + ("编辑器会把改动应用到现有场景（精细部件原样保留），"
               "确认满意后点「💾 保存场景」落库。" if is_modify else
               "编辑器会按新规格重建场景，确认满意后点「💾 保存场景」落库。")
        )
        await _write_message_async(root, msg)
        logger.info("[editor-chat] %s -> done (%s)", rid, msg.get("mode"))
        return

    await _fail(root, rid, "视觉模型多次未产出合法场景规格，请稍后重试或更换模型")