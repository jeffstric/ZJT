"""效果模式空镜底图：同一视线方向共用一张，新角度从已定稿空镜改机位。

速度模式和均衡模式不走这里。不写回场景库，不附 3D 人偶截图。
"""
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.constant import StoryboardAutoGenerateConstants

from services.storyboard_spatial.three_framing import parse_three_code

Vector = Tuple[float, float, float]


def camera_forward(code: Any) -> Optional[Vector]:
    """机位看向焦点的单位向量。没有可用 setCamera 时返回 None。"""
    camera = parse_three_code(code or "")["camera"]
    if not camera:
        return None
    eye = camera["eye"]
    target = camera["target"]
    dx = float(target[0]) - float(eye[0])
    dy = float(target[1]) - float(eye[1])
    dz = float(target[2]) - float(eye[2])
    norm = math.sqrt(dx * dx + dy * dy + dz * dz)
    if norm < 1e-6:
        return None
    return (dx / norm, dy / norm, dz / norm)


def view_angle_degrees(left: Vector, right: Vector) -> float:
    """两条视线的夹角，单位是度。"""
    dot = left[0] * right[0] + left[1] * right[1] + left[2] * right[2]
    dot = max(-1.0, min(1.0, dot))
    return math.degrees(math.acos(dot))


def cluster_scenes_by_view(
    scenes: Sequence[Dict[str, Any]],
    threshold_degrees: Optional[float] = None,
) -> List[List[Dict[str, Any]]]:
    """按镜序把同一地点的镜头分成视线簇。簇的代表是簇里第一镜。

    和代表视线的夹角不超过阈值就并进该簇。解析不出机位的镜头单独成簇。
    """
    limit = float(
        StoryboardAutoGenerateConstants.SCENE_PLATE_SAME_VIEW_DEGREES
        if threshold_degrees is None else threshold_degrees
    )
    clusters: List[Dict[str, Any]] = []
    for scene in scenes or []:
        forward = camera_forward(scene.get("code") or "")
        placed = False
        if forward is not None:
            for cluster in clusters:
                canonical = cluster.get("forward")
                if canonical is None:
                    continue
                if view_angle_degrees(forward, canonical) <= limit:
                    cluster["scenes"].append(scene)
                    placed = True
                    break
        if not placed:
            clusters.append({"forward": forward, "scenes": [scene]})
    return [list(cluster["scenes"]) for cluster in clusters]


def build_quality_plate_prompt(
    code: Any,
    *,
    from_master: bool,
    location_name: str = "",
) -> str:
    """效果模式单张空镜文案。没有 setCamera 时抛出 ValueError。"""
    camera = parse_three_code(code or "")["camera"]
    if not camera:
        raise ValueError("没有可用的 setCamera")
    eye = tuple(float(value) for value in camera["eye"])
    target = tuple(float(value) for value in camera["target"])
    distance = math.dist(eye, target)
    fov = camera.get("fov")
    fov_text = f"，视角 {float(fov):.0f} 度" if fov not in (None, "") else ""
    room = str(location_name or "").strip() or "这间房"
    if from_master:
        lock = (
            f"图1是场景库里「{room}」的照片，只提供这间房的家具、材质和灯光。"
            "去掉人、手、脸、衣服和人手里的东西。"
            "被挡住的地方按周围已经露出来的家具补上，不要换成另一种柜门或另一种凳子。"
        )
    else:
        lock = (
            f"图1是「{room}」已经确定的空镜，家具构造以这张图为准。"
            "不要改柜门怎么分，不要改长凳底下有没有格，不要新加搁板。"
            "图1没拍到的一面，按已经露出来的结构接过去。"
        )
    camera_line = (
        f"这一镜的机位：眼睛在 ({eye[0]:.2f}, {eye[1]:.2f}, {eye[2]:.2f})，"
        f"看向 ({target[0]:.2f}, {target[1]:.2f}, {target[2]:.2f}){fov_text}，"
        f"距焦点约 {distance:.1f} 米。画面左右和远近以这个机位为准，不要照抄图1的机位。"
    )
    return "\n".join([
        "纯场景空镜。不要人，不要手，不要脸，不要衣服，不要灰人偶，不要人台，不要文字。",
        lock,
        camera_line,
        "图1里没有的大件家具不要凭空添加。不要改成另一间房。",
    ])
