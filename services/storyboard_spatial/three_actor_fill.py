"""角色定向补写的提示词资产（系统提示词 + 摘要）。

主仓 ``services/storyboard_spatial/three_actor_presence.py`` 负责确定性部分
（检测"提示词提到但 3D 链上没有"、验收模型判定、落 ``makeActor``、检查点标记）；
本模块只提供商业提示词资产：系统提示词 ``ACTOR_FILL_SYSTEM`` 与用户消息
``build_actor_fill_digest``。

核心口径：**提到 ≠ 在场**。提示词里点名一个角色，只说明他可能在这个场景里；
台词/旁白/画外音里被提到、人在别的场景、出现在照片或回忆里，都不在场。是否
补人偶由模型逐角色判定，后端不替模型决定，也不沿用旧站位静默补位（位置只有
模型能给）。

回复按（name, anchor_shot_ref）与候选精确配对：候选是按「角色 × location 段」
产出的，同一角色在多个场景段会各有一条，只回 name 无法区分（主仓按名字索引会
让后者覆盖前者，段首镜因此补不到人偶）。
"""

from typing import Any, Dict, List, Sequence

# 每镜文本字段（与主仓 three_actor_presence 的候选来源同口径）。
_IMAGE_PROMPT_KEYS = ("opening_frame_description", "scene_detail", "scene_desc")
_VIDEO_PROMPT_KEYS = ("description", "action")
_MAX_FIELD_CHARS = 600


ACTOR_FILL_SYSTEM = """你在核对一组镜头的「提示词」与「3D 空间人偶」是否一致。

系统检测到下面列出的角色在提示词里被点名，但当前场景段的 3D 空间里没有对应人偶。
对每个角色判断：在锚点镜的时点，他/她是否**物理在场**——也就是真的站在这个场景
空间里（可能在画内，也可能在画外但同处一室）。

**提到不等于在场。** 下列情况一律按不在场：
- 只在台词、旁白、画外音里被提到（例如门外传来说话声）；
- 人在别的场景/别的房间，这个场景里只有他的声音、影子或照片；
- 出现在回忆、想象、比喻里。

在场就给站位：
- x、z：世界坐标，单位米，地面 y=0。坐标轴方向以场景布景世界代码为准。
- 站位必须落在场景地面范围内（墙体与家具围出的 XZ 范围），不要写到墙外或屋外。
- 离 3D 空间里已有的每个角色至少 0.8 米；不要和已有站位重叠。
- 不要把站位写进家具、楼梯体块或墙里；站在体块边缘外至少 0.35 米。
- facing：脸朝向的角度（度），0 看向 +Z，90 看向 +X。按这一镜他在看什么写。
- pose：身体高度相对站姿的比例，站着 1，蹲着约 0.62，坐着约 0.55。

不在场就不给坐标，写一句理由。

拿不准时按不在场处理——宁可 3D 空间里少一个人偶，也不要摆错位置。

同一个角色可能在多个场景段各出现一次，清单里会有多条同名候选：它们是不同的候选，
必须靠锚点镜编号区分，分别判断、分别给站位，不要合并成一条。

只输出一个 JSON 对象，不要解释，不要 markdown，不要 three.js 代码：
{"characters":[{"name":"角色名","anchor_shot_ref":"锚点镜编号","present":true,"x":0.2,"z":1.5,"facing":180,"pose":1,"reason":"为什么在场/不在场"}]}
每个候选角色恰好一条，一条都不能漏；name 必须与候选清单里的名字逐字一致，
anchor_shot_ref 必须与该候选的锚点镜编号逐字一致。"""


def _iter_shots(parsed: Any) -> List[Dict[str, Any]]:
    shots: List[Dict[str, Any]] = []
    for group in ((parsed or {}).get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if isinstance(shot, dict):
                shots.append(shot)
    return shots


def _field(shot: Dict[str, Any], key: str) -> str:
    text = str(shot.get(key) or "").strip()
    if len(text) > _MAX_FIELD_CHARS:
        return text[:_MAX_FIELD_CHARS] + "…"
    return text


def _prompt_lines(shot: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    image_text = " ".join(_field(shot, key) for key in _IMAGE_PROMPT_KEYS).strip()
    video_text = " ".join(_field(shot, key) for key in _VIDEO_PROMPT_KEYS).strip()
    if image_text:
        lines.append(f"  画面提示词：{image_text}")
    if video_text:
        lines.append(f"  视频提示词：{video_text}")
    return lines


def _fmt(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    text = f"{number:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def build_actor_fill_digest(
    parsed: Any,
    candidates: Sequence[Dict[str, Any]],
) -> str:
    """把候选角色、锚点镜提示词、场景布景与链上人偶写成一次补写请求的用户消息。

    candidates 来自主仓 ``detect_missing_actors``（每个（角色, 段）一条，
    ``anchor_index`` / ``mentioned_in`` 为全量镜序下标）。无有效候选时返回空串
    （调用方据此跳过付费调用）。
    """
    shots = _iter_shots(parsed)
    valid = [
        candidate for candidate in (candidates or [])
        if isinstance(candidate, dict)
        and isinstance(candidate.get("anchor_index"), int)
        and 0 <= candidate["anchor_index"] < len(shots)
    ]
    if not valid:
        return ""

    blocks: List[str] = [
        "下面是需要你判断的角色清单。锚点镜是系统检测到「提示词点名、3D 空间没有」"
        "的那一镜；段内其它提到他的镜一并给出，供你判断他这一段是否在这个场景里。",
    ]

    seen_worlds: set = set()
    for order, candidate in enumerate(valid, 1):
        name = str(candidate.get("name") or "")
        anchor = shots[candidate["anchor_index"]]
        world_code = str(candidate.get("world_code") or "")
        world_name = str(candidate.get("world_name") or "")
        lines = [f"【候选 {order}】角色「{name}」"]
        lines.append(
            f"锚点镜（回复里原样回填为 anchor_shot_ref）：{candidate.get('anchor_shot_ref')}"
            f"（景别：{_field(anchor, 'shot_type') or '未写'}）"
        )
        lines.extend(_prompt_lines(anchor))
        others = [
            mention for mention in (candidate.get("mentioned_in") or [])
            if isinstance(mention, dict)
            and mention.get("index") != candidate["anchor_index"]
            and isinstance(mention.get("index"), int)
            and 0 <= mention["index"] < len(shots)
        ]
        if others:
            lines.append("  段内其它提到他的镜：")
            for mention in others:
                other = shots[mention["index"]]
                summary = " ".join(
                    _field(other, key) for key in _IMAGE_PROMPT_KEYS + _VIDEO_PROMPT_KEYS
                ).strip()
                lines.append(
                    f"    - {mention.get('shot_ref')}（景别：{_field(other, 'shot_type') or '未写'}）"
                    f" {summary[:_MAX_FIELD_CHARS]}"
                )
        chain_actors = candidate.get("chain_actors") or {}
        if chain_actors:
            lines.append("  锚点镜 3D 空间里已有的人偶（世界坐标）：")
            for actor_name, position in chain_actors.items():
                try:
                    x, z = position[0], position[1]
                except (TypeError, ValueError, IndexError):
                    continue
                lines.append(f"    - {actor_name} 站位 ({_fmt(x)}, {_fmt(z)})")
        else:
            lines.append("  锚点镜 3D 空间里目前没有任何人偶。")
        if world_code and world_code not in seen_worlds:
            seen_worlds.add(world_code)
            lines.append(
                f"  场景「{world_name or '（未命名）'}」的布景世界代码"
                "（坐标与墙体/家具位置的唯一真源）：\n```js\n"
                f"{world_code}\n```"
            )
        blocks.append("\n".join(lines))

    blocks.append(
        "请对上面每个候选角色各输出一条判定：带上该候选的 name 与 anchor_shot_ref，"
        "在场给 x/z/facing/pose，不在场给理由。"
    )
    return "\n\n".join(blocks)


__all__ = ["ACTOR_FILL_SYSTEM", "build_actor_fill_digest"]
