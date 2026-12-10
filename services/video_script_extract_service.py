# -*- coding: utf-8 -*-
"""视频提取剧本（工作流剧本提取节点 / 剧本智能体视频改写）后端服务。

链路：视频 → 关键帧多批收集（复用 extract-frame 的场景检测/翻页语义）
       + 运动信号分析（video_motion_analysis_service：帧间差/亮度/位移逐镜头实测）
       + 音轨提取 → SenseVoice 分段 ASR（段偏移还原全片时间戳）
       → 关键帧图片（压缩 base64）+ 镜头切换点 + 运动信号表 + 带时间戳转写稿
       → 多模态 VL 模型一次性生成分镜级文字剧本。

设计取舍：一次性多模态生成任务，不走 PM/ExpertAgent 重栈（无 ask_user / 工具循环 / SSE），
与 llm/script_parser.py、services/image_describe.py 同为"纯 LLM 提取模块"模式；
模型挑选 / 图片压缩 / LLM 调用复用 services/vl_gateway.py 共享网关。

任务模型：DB 状态表（script_extract_task，跨进程共享）+ asyncio.create_task 在创建
请求的进程内后台执行 + 前端轮询状态接口（链路分钟级耗时，不能像 extract-frame
一样同步返回）。gunicorn 多 worker 部署下 POST 与轮询 GET 可能落在不同进程，
内存注册表会 404；落库后任意 worker 均可查状态，重启也只丢失"进行中"任务
（updated_at 超 TTL 判失联，前端提示重新提取）。全链路异步（ffmpeg 子进程 /
httpx / to_thread），不阻塞事件循环（web 接口红线）；同步 pymysql 调用一律
经 asyncio.to_thread 包装。
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from openai import APIConnectionError

from config.constant import (
    MediaConstants as MC,
    VideoScriptExtractConstants as C,
    VL_GATEWAY_CLIENT_INIT_TIMEOUT,
)
from llm.llm_client_factory import get_llm_client
from model.script_extract_task import ScriptExtractTaskModel, new_worker_id
from services.video_frame_extract_service import (
    FrameExtractError,
    detect_scene_cut_points,
    extract_frame_at,
    extract_last_frame,
    probe_stream_duration,
)
from services.video_motion_analysis_service import (
    analyze_motion_signals,
    format_motion_signal_lines,
)
from services.voice_replace.ffmpeg_util import FfmpegError, extract_audio, slice_audio
from services.voice_replace.asr_driver import get_asr_driver
from services.vl_gateway import pick_vl_model
from utils.image_compressor import compress_local_image_to_base64
from utils.project_path import get_upload_temp_dir
from utils.time_label import format_time_label, format_time_label_precise

logger = logging.getLogger(__name__)


def _make_stamp() -> str:
    """临时文件命名戳：时间戳 + 短 uuid（与 extract-frame 接口的命名规则一致）。"""
    return f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"

# 剧本提取智能体（多模态 VL 一次性生成）的系统提示词。
# 输出为「场景分组 + 分镜级结构化」剧本（对标小云雀的分镜脚本形态）：
# 每分镜必须给出时长/起止/景别/机位/运镜/站位/画面/对白/音效，
# 对白必须归属到具体角色（依据口型/朝向/上下文推断），分镜边界对齐镜头切换点。
SCRIPT_EXTRACT_SYSTEM_PROMPT = (
    "你是资深影视编剧「剧本提取智能体」。用户会提供一段视频的若干关键帧截图"
    "（按时间顺序标注时间点）、检测到的镜头切换时间点列表，以及可选的语音转写稿（带时间戳）。"
    "请综合三类信息，还原撰写这部视频的**分镜级**文字剧本。\n"
    "\n"
    "输出要求（中文，Markdown 格式）：\n"
    "1. 第一行用「# 」输出剧本标题。\n"
    "2. 先按「场景」分组，场景内再逐分镜拆解：每个场景以"
    "「## 场景N（时间 00:00.0-00:35.0｜地点/环境）」的格式开头（序号依次为 场景1、场景2……）；"
    "场景内每个镜头以「### 分镜N（时长 3.5s｜00:01.2-00:04.7）」的格式输出"
    "（分镜在全片内连续编号，时长与起止时间精确到 0.1 秒，起止时间=上一分镜结束时间）。\n"
    "3. 每个分镜内依次输出以下结构化条目（该镜头确无内容时写「无」）：\n"
    "   - [景别] 远景/全景/中景/近景/特写/大特写，并附画面深度（如「近景｜浅景深」「特写｜极浅景深」）\n"
    "   - [机位] 相机相对人物的位置与角度（如「越过男方右肩平视拍摄」「低机位仰拍」「位于侧面平视」）\n"
    "   - [运镜] 固定镜头/缓慢推进/拉远/摇移/跟随等；画面无明显运动时写「固定镜头」\n"
    "   - [背景] 该镜头的背景环境：环境元素、光线与色调、虚化/散焦程度"
    "（如「散焦的灰蓝色落地窗帘与微弱冷光环绕」「黑暗深邃且带有微弱散焦光芒」）。"
    "每个分镜都必须写，即使与上一分镜相同也要换措辞简写；"
    "场景首个分镜的 [背景] 还应交代整体视觉基调（时段/光线/氛围）\n"
    "   - [站位] 逐个写清在场人物在画面中的位置与朝向（画面左/右/正中、前景遮挡、局部出镜、背景虚化等）\n"
    "   - [画面] 人物表演描述，以关键帧为依据做**导演视角的细致扩写**，必须满足：\n"
    "     · 动作写到身体部位级：写明哪只手/哪个部位、朝什么方向、接触或指向什么"
    "（如「左手指腹缓缓滑抚着对方的肩膀」，而不是只写「手搭在对方身上」）\n"
    "     · 用「随后/紧接着」把 2~4 个连续的动作或表情节拍串成时间链"
    "（如「微微垂下视线冷笑一声，紧接着抬眼盯紧对方」）\n"
    "     · 情绪必须具象到具体神态词（如冷笑、轻嘲、思索、不屑、倔强、委屈），"
    "禁止只用「神情投入」「气氛暧昧」这类笼统表述\n"
    "     · 关键帧是静止截图：允许依据相邻关键帧与叙事逻辑合理推补镜头内的动作与表情变化，"
    "但不得虚构新人物/新道具/新场景元素，不得与关键帧画面冲突\n"
    "     · 若多张关键帧画面高度重复（解说类视频常循环使用同一段背景素材），"
    "如实写明「重复使用同一/相似镜头」并概括其特征，不要虚构画面变化；"
    "画面中出现的醒目文字（片头标题、片尾大字、字幕、水印）应照实记录\n"
    "   - [对白] 「角色名：（语气），\"台词原文\"」逐句列出；确认为画外音才写「旁白：…」（见下方硬规则）\n"
    "   - [音效/配乐] （如有明确线索）\n"
    "4. 结尾附「## 角色表」，列出出场角色、一句话简介与标志性外观（服装/发型等）。\n"
    "\n"
    "分镜边界与时长规则：\n"
    "- 分镜边界优先对齐用户提供的镜头切换时间点：相邻两个切换点之间原则上为一个镜头；"
    "同一镜头内如出现明显的动作节拍或对白轮次切换，可依据关键帧时间点与转写稿时间戳再细分。\n"
    "- 全部分镜时长总和必须与视频总时长基本一致，不得凭空增减剧情时间。\n"
    "\n"
    "表演/运镜/光线必须与运动信号一致（硬规则）：\n"
    "- [运镜] 必须与位移信号一致：位移显示画面平移的必须写对应方向的摇镜"
    "（如「相机上摇」），禁止写「固定镜头」；位移为「无」时不得凭空编推拉摇移。\n"
    "- [画面] 表演幅度必须与帧间差一致：全片最静的镜头只写呼吸级微动或静止，"
    "禁止编造大幅动作；有运动峰值的镜头，动作必须写在峰值时刻的位置。\n"
    "- 峰值标注「镜尾动作，随后切镜」时，该动作是被切点打断的未完成表演，"
    "必须如实记录，不得写成完整动作。\n"
    "- [背景] 光线描述必须与亮度信号一致：只有全片最亮的镜头才可写明亮/暖光，"
    "全片最暗的镜头写昏暗/冷调；禁止把最暗镜头写成「光线明亮偏暖」。\n"
    "- 信号标注「与镜N构图高度相似」时，必须写明该镜与镜N是同构图的平行/呼应镜头"
    "（轴线保持），不得当成新机位重新描写。\n"
    "\n"
    "对白归属硬规则：\n"
    "- 台词文本的权威来源优先级：画面硬字幕 > 语音转写稿。台词必须逐字取自其中之一（含语气词），"
    "严禁写出来源中不存在的词句；有硬字幕时台词一律以字幕为准，"
    "即使转写稿把某个词听成了别的（背景音乐下 ASR 常见听错）。\n"
    "- 每句台词必须归属到具体说话角色：依据说话时刻的口型开合、人物朝向、表情、"
    "上下文逻辑综合推断是谁在说。\n"
    "- 画面字幕中的台词默认是画内角色的对白，禁止写成旁白；只有确认声源在画外"
    "（解说声与画面人物口型明显不符、画面中无人对应）才写「旁白：…」。\n"
    "- 相邻两句不同说话人的台词禁止合并成一句；禁止把前一镜头的台词复写到后一镜头。\n"
    "- 仅当台词在画面与转写稿中都找不到对应文本、且无法推断说话人时，才用「 voice 」占位提示。\n"
    "\n"
    "信息取舍：转写稿缺失或无声音的段落，依据画面推断叙事；"
    "叙事性信息画面与转写稿冲突时以转写稿为准，台词文本则以画面字幕为权威（见对白归属硬规则）。\n"
    "只输出剧本本身，不要解释说明，不要用代码块包裹。"
)


class ScriptExtractError(Exception):
    """剧本提取失败（message 面向接口调用方，可直接返回给前端）。"""


# ---------------------------------------------------------------------------
# DB 任务状态表（script_extract_task）：跨进程共享；执行进程内另起 asyncio 后台任务
# ---------------------------------------------------------------------------

# 本进程内后台 pipeline 的强引用集合（防止 asyncio task 被 GC 回收）
_BG_TASKS: Set[asyncio.Task] = set()


async def get_extract_task(task_id: str) -> Optional[Dict[str, Any]]:
    """查询任务状态（任意 worker 均可查到）。记录不存在或 running 超 TTL（执行进程
    失联/服务重启）返回 None，接口侧回 404 提示重新提取。"""
    task = await asyncio.to_thread(ScriptExtractTaskModel.get_by_task_id, str(task_id or ""))
    if task is None or task.is_expired(C.TASK_TTL_SECONDS):
        return None
    return {
        "task_id": task.task_id,
        "user_id": task.user_id,
        "status": task.status,
        "stage": task.stage,
        "progress": dict(task.progress or {}),
        "error": task.error,
        "result": task.result,
    }


async def _update_task(task_id: str, **fields: Any) -> None:
    """更新任务字段到 DB。DB 异常只记日志不打断 pipeline（提取结果优先落库成功，
    状态丢失最多导致前端多轮询几次）。"""
    try:
        await asyncio.to_thread(ScriptExtractTaskModel.update, task_id, **fields)
    except Exception:
        logger.exception("[script-extract] 任务状态落库失败 task=%s", task_id)


async def _heartbeat_loop(task_id: str, worker_id: str) -> None:
    """执行进程心跳：定期续租，让长阶段任务不被误判失联。

    LLM 阶段最长可跑 LLM_TIMEOUT_MAX（960s），其间没有任何状态更新，updated_at
    会冻结；若无租约，长视频任务跑到一半会被「超时未更新」判成失联并释放占用，
    用户即可提交第二个任务，形成双跑、烧双份 LLM 算力。心跳通过续租表达
    「进程仍存活」，占用判定与阶段推进解耦。
    """
    try:
        while True:
            await asyncio.sleep(C.HEARTBEAT_INTERVAL_SECONDS)
            try:
                await asyncio.to_thread(
                    ScriptExtractTaskModel.renew_lease,
                    task_id, worker_id, C.LEASE_SECONDS,
                )
            except Exception:
                # 心跳失败不打断 pipeline（可能只是 DB 抖动）；租约过期后由
                # 失联判定兜底释放。
                logger.exception("[script-extract] 任务心跳续租失败 task=%s", task_id)
    except asyncio.CancelledError:
        raise


# ---------------------------------------------------------------------------
# 纯函数（单测覆盖）
# ---------------------------------------------------------------------------

def build_slice_ranges(duration: float, slice_seconds: float) -> List[Tuple[float, float]]:
    """把 [0, duration] 按 slice_seconds 切成连续区间（末段可短）。"""
    total = max(0.0, float(duration))
    step = max(1.0, float(slice_seconds))
    if total <= 0:
        return []
    ranges: List[Tuple[float, float]] = []
    start = 0.0
    while start < total - 1e-6:
        ranges.append((round(start, 3), round(min(start + step, total), 3)))
        start += step
    return ranges


def merge_asr_slice_results(
    results: List[Tuple[float, List[Tuple[float, float, str]]]],
) -> List[Tuple[float, float, str]]:
    """合并各分段转写结果：(段偏移, [(start,end,text)...]) → 全片时间戳三元组列表。

    按全片起始时间排序；空文本段丢弃。
    """
    merged: List[Tuple[float, float, str]] = []
    for offset, segments in results:
        for start, end, text in segments:
            clean = (text or "").strip()
            if not clean:
                continue
            merged.append((round(offset + float(start), 3), round(offset + float(end), 3), clean))
    merged.sort(key=lambda item: item[0])
    return merged


def format_asr_transcript(segments: List[Tuple[float, float, str]]) -> str:
    """全片时间戳三元组 → 带时间标签的转写稿文本（[MM:SS.d] 文本 每行一段）。"""
    lines: List[str] = []
    for start, _end, text in segments:
        lines.append(f"[{format_time_label_precise(start)}] {text}")
    return "\n".join(lines)


def build_script_llm_messages(
    transcript: str,
    frames: List[dict],
    duration: float,
    scene_points: Optional[List[float]] = None,
    motion_lines: Optional[List[str]] = None,
) -> List[dict]:
    """构造多模态消息：user text（任务说明+镜头切换点+运动信号+转写稿）+ 逐帧。

    frames: [{"index": 1, "time_label": "00:00.0", "data_url": "data:image/jpeg;base64,..."}]
    scene_points: 镜头切换时间点（float 秒，0.1s 精度标签注入，供分镜边界对齐）。
    motion_lines: 逐镜头运动信号文本（帧间差/亮度/位移实测），供表演/运镜/光线对齐。
    """
    if transcript:
        transcript_block = (
            "以下是这段视频的语音转写稿（[时间] 文本），时间与关键帧时间点同一时间轴：\n"
            f"{transcript}"
        )
    else:
        transcript_block = "（这段视频没有可用的语音转写稿，请依据画面推断叙事与对白。）"
    if scene_points:
        cut_labels = "、".join(format_time_label_precise(p) for p in scene_points)
        cut_block = f"检测到的镜头切换时间点：{cut_labels}\n"
    else:
        cut_block = "（未检测到明显的镜头切换点，请依据关键帧时间点与转写稿时间戳划分分镜。）\n"
    if motion_lines:
        motion_block = (
            "以下是对该视频逐镜头的程序化运动分析实测信号（帧间差=相邻帧画面差异均值，"
            "越大运动越强；亮度为 0-255 灰度均值；位移为镜头首尾帧画面平移量，"
            "镜头编号按切换点顺序）：\n"
            + "\n".join(motion_lines) + "\n"
        )
    else:
        motion_block = "（运动信号分析不可用，请依据关键帧自行判断运动、运镜与光线。）\n"
    user_text = (
        f"视频总时长 {format_time_label_precise(duration)}，下面按时间顺序提供 {len(frames)} 个关键帧截图。\n"
        f"{cut_block}"
        f"{motion_block}"
        f"{transcript_block}\n"
        "请根据以上信息输出文字剧本。"
    )
    content: List[dict] = [{"type": "text", "text": user_text}]
    for frame in frames:
        content.append({
            "type": "text",
            "text": f"关键帧{frame['index']}（时间点 {frame['time_label']}）",
        })
        content.append({
            "type": "image_url",
            "image_url": {"url": frame["data_url"]},
        })
    return [
        {"role": "system", "content": SCRIPT_EXTRACT_SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]


def clean_script_text(content: str) -> str:
    """容错清洗模型回复：去代码块包裹/成对引号包裹/首尾空白，截断到上限。"""
    if not content:
        return ""
    text = str(content).strip()
    stripped = text
    if stripped.startswith("```"):
        # 去掉 ```xxx 开头行与结尾 ``` 行
        first_newline = stripped.find("\n")
        if first_newline != -1 and stripped.endswith("```"):
            stripped = stripped[first_newline + 1:-3].strip()
        elif first_newline != -1:
            stripped = stripped[first_newline + 1:].strip()
    text = stripped
    _QUOTE_PAIRS = ('"\'“「', '"\'”」')
    if len(text) >= 2 and text[0] in _QUOTE_PAIRS[0] and text[-1] == _QUOTE_PAIRS[1][_QUOTE_PAIRS[0].index(text[0])]:
        text = text[1:-1].strip()
    return text[:C.MAX_SCRIPT_CHARS].strip()


# ---------------------------------------------------------------------------
# Pipeline 各阶段
# ---------------------------------------------------------------------------

def frame_budget(frame_height: int) -> Tuple[int, float]:
    """分辨率档位 → (像素上限, 体积上限 MB)。未知档位回退默认 720p 档。"""
    return C.FRAME_BUDGET_BY_HEIGHT.get(
        int(frame_height), C.FRAME_BUDGET_BY_HEIGHT[C.DEFAULT_FRAME_HEIGHT]
    )


def estimate_llm_timeout(scene_point_count: int) -> float:
    """按镜头切换点数量估算剧本生成 LLM 超时（秒）。

    分镜级剧本的输出规模随镜头数线性增长：2026-11-12 实测 84.2s 视频 57 镜
    pro 档生成耗时 336s（含模型默认思考），固定 LLM_TIMEOUT=180s 时必然超时。
    2026-11-20 起 doubao-seed-2-0-pro 映射到 doubao-seed-2-1-pro-260915，该
    模型默认开启深度思考（enable_thinking=False 不会关闭），2026-12-01 实测
    35.2s 视频 9 个切换点按旧公式仅 234s，单次请求 234s 未返回即判失败。
    故保底抬到 LLM_TIMEOUT=360s、每镜追加 12s，封顶 960s（覆盖
    max_tokens=8000 最坏生成速率 + 深度思考与波动余量）。"""
    est = C.LLM_TIMEOUT + max(0, int(scene_point_count)) * C.LLM_TIMEOUT_PER_SCENE_SECOND
    return min(est, C.LLM_TIMEOUT_MAX)


def thin_points_by_time(points: List[float], limit: int) -> List[float]:
    """时间点超上限时按序均匀抽稀（保首尾）。"""
    total = len(points)
    if limit <= 0 or total <= limit:
        return list(points)
    if limit == 1:
        return [points[0]]
    idxs = sorted({round(i * (total - 1) / (limit - 1)) for i in range(limit)})
    return [points[i] for i in idxs]


def build_extract_sample_points(
    scene_points: List[float],
    duration: float,
    max_frames: int,
    min_gap: float,
) -> List[float]:
    """采样计划（纯函数）：场景切换点为主、不足 max_frames 时按时间均匀补点，
    合并去重（相邻间隔 ≥ min_gap）后超量抽稀（保首尾）。

    长视频（超过场景检测单次上限）切换点由调用方分段检测合并后传入，
    保证 60 帧级别的采样密度不因时长衰减。"""
    end = max(0.0, float(duration) - 0.05)
    limit = max(1, int(max_frames))
    pts = sorted({min(max(float(p), 0.05), end) for p in scene_points})
    if len(pts) < limit:
        # 均匀补点：在 [0, end] 上取 limit 个等分点（含首尾），与切换点合并
        if limit > 1:
            uniform = [round(end * i / (limit - 1), 2) for i in range(limit)]
        else:
            uniform = [0.0]
        pts = sorted(set(pts) | set(uniform))
    merged: List[float] = []
    for p in pts:
        if not merged or p - merged[-1] >= min_gap:
            merged.append(p)
    return thin_points_by_time(merged, limit)


async def _detect_scene_points_all(video_path: str, duration: float) -> List[float]:
    """全片场景切换检测：超过单次解码上限时长时按段多次检测合并。

    原实现直接跳过超长视频的检测（extract_keyframe_candidates 内单次上限），
    导致长视频翻页采样退化为每批 6 点且首批末点即视频结尾，帧数严重不足
    （实测 871s 视频设 60 帧只拿到 6 帧）。"""
    limit = MC.VIDEO_FRAME_SCENE_DETECT_MAX_DURATION_SECONDS
    points: List[float] = []
    start = 0.0
    while start < duration - 0.1:
        try:
            pts = await detect_scene_cut_points(
                video_path, start_time=start if start > 0 else 0.0,
            )
        except FrameExtractError:
            pts = []
        points.extend(pts)
        start += limit
    return sorted(set(round(p, 3) for p in points))


async def _collect_keyframes(
    video_path: str,
    temp_dir: str,
    stamp: str,
    duration: float,
    max_frames: int,
) -> Tuple[List[dict], List[float]]:
    """按采样计划逐点提取关键帧：全片场景检测（分段）+ 均匀补点，共 max_frames 上限。

    返回 (frames, scene_points)：切换点原样返回（float 秒），供 user prompt
    注入「镜头切换时间点列表」，让 LLM 的分镜边界与真实镜头切换对齐。"""
    prefix = f"scriptframe_{stamp}"
    scene_points = await _detect_scene_points_all(video_path, duration)
    points = build_extract_sample_points(
        scene_points, duration, max_frames, MC.VIDEO_FRAME_MIN_POINT_GAP_SECONDS,
    )
    if not points:
        raise ScriptExtractError("未能从视频中提取到关键帧，视频可能无法解码")
    frames: List[dict] = []
    for i, t in enumerate(points):
        image_path = os.path.join(temp_dir, f"{prefix}_{i:03d}.jpg")
        if i == len(points) - 1 and t >= duration - 0.5:
            # 尾点走尾帧链：流时长元数据虚高时 -ss 定位可能落在最后一帧之后
            await extract_last_frame(video_path, image_path)
        else:
            await extract_frame_at(video_path, image_path, t)
        frames.append({"path": image_path, "time_sec": t})
    return frames, scene_points


async def _extract_audio_track(video_path: str, temp_dir: str, stamp: str) -> Optional[str]:
    """提取音轨为 wav；无音轨/提取失败返回 None（画面推断继续，不强依赖声音）。"""
    wav_path = os.path.join(temp_dir, f"scriptaudio_{stamp}.wav")
    try:
        await extract_audio(video_path, wav_path)
        return wav_path
    except FfmpegError as exc:
        logger.info("[script-extract] 无可用音轨，跳过 ASR: %s", exc)
        return None


async def _transcribe_one_slice(
    driver: Any,
    sem: asyncio.Semaphore,
    wav_path: str,
    temp_dir: str,
    idx: int,
    offset: float,
    stamp: str,
) -> Tuple[float, List[Tuple[float, float, str]]]:
    slice_path = os.path.join(temp_dir, f"asr{idx:03d}_{stamp}.wav")
    await slice_audio(wav_path, slice_path, offset, offset + C.ASR_SLICE_SECONDS)
    try:
        async with sem:
            segments = await driver.transcribe_segments(slice_path, language="auto")
    finally:
        try:
            os.remove(slice_path)
        except OSError:
            pass
    return offset, [(seg.start, seg.end, seg.text) for seg in segments]


async def _transcribe_audio(
    wav_path: str,
    duration: float,
    temp_dir: str,
    task_id: str,
    stamp: str,
) -> str:
    """分段转写整段音轨并合并为带时间戳的转写稿；单段失败跳过（部分可用）。"""
    ranges = build_slice_ranges(duration, C.ASR_SLICE_SECONDS)
    driver = get_asr_driver()
    sem = asyncio.Semaphore(C.ASR_CONCURRENCY)
    total = len(ranges)
    done = 0

    async def _run_one(idx: int, offset: float):
        nonlocal done
        result = await _transcribe_one_slice(driver, sem, wav_path, temp_dir, idx, offset, stamp)
        done += 1
        await _update_task(task_id, progress={"asr_done": done, "asr_total": total})
        return result

    tasks = [_run_one(idx, offset) for idx, (offset, _end) in enumerate(ranges)]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    ok_results: List[Tuple[float, List[Tuple[float, float, str]]]] = []
    failed = 0
    for item in results:
        if isinstance(item, BaseException):
            failed += 1
            logger.warning("[script-extract] ASR 分段失败: %s", item)
            continue
        ok_results.append(item)
    if failed:
        logger.warning("[script-extract] ASR 分段失败 %s/%s", failed, total)
    if not ok_results:
        return ""
    return format_asr_transcript(merge_asr_slice_results(ok_results))


async def _compress_frame(path: str, max_pixels: int, max_mb: float) -> Tuple[bool, Optional[str], Optional[str]]:
    return await asyncio.wait_for(
        asyncio.to_thread(
            compress_local_image_to_base64,
            path,
            max_mb,
            max_pixels,
        ),
        timeout=C.FRAME_COMPRESS_TIMEOUT,
    )


async def _generate_script(
    transcript: str,
    frames: List[dict],
    duration: float,
    auth_token: Optional[str],
    frame_height: int = C.DEFAULT_FRAME_HEIGHT,
    model: Optional[str] = None,
    vendor_id: Optional[int] = None,
    model_id: Optional[int] = None,
    scene_points: Optional[List[float]] = None,
    motion_lines: Optional[List[str]] = None,
) -> Tuple[str, str, Optional[int]]:
    """多模态生成剧本。返回 (script, model, vendor_id)。

    model/vendor_id 为用户在节点上指定的提取模型；空则按 VL 偏好挑选
    （pick_vl_model：指定 model 精确匹配 > 偏好 vendor+model > 列表序）。
    scene_points 为镜头切换时间点（float 秒），motion_lines 为逐镜头运动
    信号文本；两者注入 user prompt，供分镜边界对齐与表演/运镜/光线实测对齐。
    """
    picked = await pick_vl_model(
        C.PREFERRED_VENDOR, C.PREFERRED_MODEL, model=model, vendor_id=vendor_id,
    )
    if not picked:
        raise ScriptExtractError("未配置可用的视觉模型，无法生成剧本")
    use_model = model or picked.get("name")
    use_vendor_id = vendor_id if vendor_id is not None else picked.get("vendor_id")
    use_model_id = model_id if model_id is not None else picked.get("model_id")

    budget_pixels, budget_mb = frame_budget(frame_height)
    frame_notes: List[dict] = []
    for i, frame in enumerate(frames, start=1):
        ok, data_url, err = await _compress_frame(frame["path"], budget_pixels, budget_mb)
        if not ok or not data_url:
            logger.warning("[script-extract] 帧压缩失败 %s: %s", frame["path"], err)
            continue
        frame_notes.append({
            "index": i,
            "time_label": format_time_label_precise(frame["time_sec"]),
            "data_url": data_url,
        })
    if not frame_notes:
        raise ScriptExtractError("关键帧图片处理失败")

    messages = build_script_llm_messages(
        transcript, frame_notes, duration, scene_points, motion_lines,
    )

    try:
        client = await asyncio.wait_for(
            asyncio.to_thread(get_llm_client, use_model, use_vendor_id),
            timeout=VL_GATEWAY_CLIENT_INIT_TIMEOUT,
        )
    except asyncio.TimeoutError as exc:
        raise ScriptExtractError("视觉模型客户端初始化超时") from exc

    call_kwargs: Dict[str, Any] = dict(
        model=use_model,
        messages=messages,
        temperature=C.LLM_TEMPERATURE,
        max_tokens=C.LLM_MAX_TOKENS,
        auth_token=auth_token or None,
        vendor_id=use_vendor_id,
        model_id=use_model_id,
    )
    # 超时按镜头切换点数动态放宽（长视频分镜剧本生成实测超 180s，见
    # estimate_llm_timeout）；外层 wait_for 仍为 HTTP 超时 + 15s 缓冲。
    llm_timeout = estimate_llm_timeout(len(scene_points) if scene_points else 0)
    if "request_timeout" in inspect.signature(client.call_api).parameters:
        call_kwargs["request_timeout"] = llm_timeout
    try:
        response = await asyncio.wait_for(
            asyncio.to_thread(client.call_api, **call_kwargs),
            timeout=llm_timeout + 15,
        )
    except asyncio.TimeoutError as exc:
        raise ScriptExtractError(f"剧本生成超时（上限 {int(llm_timeout)} 秒），请稍后重试") from exc
    except APIConnectionError as exc:
        logger.warning("[script-extract] VL 网络连接失败 (model=%s): %s", use_model, exc)
        raise ScriptExtractError("视觉模型网络连接失败，请检查模型服务、网络或代理配置后重试") from exc
    except Exception as exc:
        logger.exception("[script-extract] LLM 调用失败 (model=%s)", use_model)
        raise ScriptExtractError(f"剧本生成失败：{exc}") from exc

    content = ""
    truncated = False
    try:
        if response and response.choices:
            choice = response.choices[0]
            content = choice.message.content or ""
            # 截断检测（2026-12-10 事故复盘）：doubao-seed-2-1-pro 默认深度思考
            # 挤占输出预算，正文被 finish_reason=length 截断时若静默落库，
            # 用户拿到的就是只覆盖开头一小段的半截剧本。这里显式失败，让调用方
            # 重试或换更精简的生成参数，绝不把半截剧本当成功结果。
            truncated = bool(getattr(choice, "is_truncated", False))
    except Exception:
        content = ""
    if truncated:
        logger.warning(
            "[script-extract] 剧本被输出上限截断 model=%s max_tokens=%s",
            use_model, C.LLM_MAX_TOKENS,
        )
        raise ScriptExtractError(
            f"剧本超出单次输出上限（{C.LLM_MAX_TOKENS} token）被截断，已放弃不完整结果，请重试或缩短视频"
        )
    script = clean_script_text(content)
    if not script:
        raise ScriptExtractError("视觉模型返回内容为空，无法生成剧本")
    return script, str(use_model), use_vendor_id


def _cleanup_files(paths: List[Optional[str]]) -> None:
    for path in paths:
        if not path:
            continue
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 任务入口
# ---------------------------------------------------------------------------

async def _run_extract_task(
    task_id: str,
    video_path: str,
    auth_token: Optional[str],
    max_frames: int,
    frame_height: int,
    model: Optional[str] = None,
    model_id: Optional[int] = None,
    vendor_id: Optional[int] = None,
    worker_id: Optional[str] = None,
) -> None:
    temp_dir = get_upload_temp_dir()
    stamp = _make_stamp()
    wav_path: Optional[str] = None
    frame_paths: List[str] = []
    # 心跳：全程续租（含 LLM 长阶段），让占用判定与阶段推进解耦
    heartbeat: Optional[asyncio.Task] = None
    if worker_id:
        heartbeat = asyncio.create_task(_heartbeat_loop(task_id, worker_id))
    try:
        # 阶段 1：时长校验 + 关键帧收集
        await _update_task(task_id, stage=C.STAGE_FRAMES)
        duration = await probe_stream_duration(video_path)
        if duration is None or duration <= 0:
            raise ScriptExtractError("无法读取视频时长，请确认视频文件有效")
        if duration > C.MAX_VIDEO_DURATION_SECONDS:
            raise ScriptExtractError(
                f"视频时长 {format_time_label(duration)} 超过上限 "
                f"{format_time_label(C.MAX_VIDEO_DURATION_SECONDS)}，请先剪辑"
            )
        frames, scene_points = await _collect_keyframes(
            video_path, temp_dir, stamp, duration, max_frames,
        )
        frame_paths = [f["path"] for f in frames]

        # 阶段 1b：运动信号分析（确定性计算，失败降级为空表，不阻塞主链路）
        motion_signals: List[dict] = []
        try:
            motion_signals = await asyncio.wait_for(
                analyze_motion_signals(video_path, scene_points, duration),
                timeout=C.MOTION_ANALYSIS_TIMEOUT + 15,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("[script-extract] 运动信号分析失败，降级为无信号模式", exc_info=True)
        motion_lines = format_motion_signal_lines(motion_signals)

        # 阶段 2：音轨提取
        await _update_task(task_id, stage=C.STAGE_AUDIO)
        wav_path = await _extract_audio_track(video_path, temp_dir, stamp)

        # 阶段 3：分段 ASR
        transcript = ""
        if wav_path:
            await _update_task(task_id, stage=C.STAGE_ASR, progress={
                "asr_done": 0,
                "asr_total": len(build_slice_ranges(duration, C.ASR_SLICE_SECONDS)),
            })
            transcript = await _transcribe_audio(wav_path, duration, temp_dir, task_id, stamp)

        # 阶段 4：多模态 LLM 生成剧本
        await _update_task(task_id, stage=C.STAGE_LLM)
        script, used_model, used_vendor_id = await _generate_script(
            transcript, frames, duration, auth_token, frame_height,
            model=model, vendor_id=vendor_id, model_id=model_id,
            scene_points=scene_points, motion_lines=motion_lines,
        )

        await _update_task(task_id, status="success", stage=C.STAGE_DONE, error=None, result={
            "script": script,
            "meta": {
                "duration_sec": round(duration, 2),
                "duration_label": format_time_label(duration),
                "frame_count": len(frames),
                "scene_point_count": len(scene_points),
                "motion_signal_shots": len(motion_signals),
                "transcript_available": bool(transcript),
                "transcript_chars": len(transcript),
                "model": used_model,
                "vendor_id": used_vendor_id,
            },
        })
        logger.info(
            "[script-extract] 任务完成 task=%s duration=%.1fs frames=%s transcript=%s model=%s",
            task_id, duration, len(frames), len(transcript), used_model,
        )
    except ScriptExtractError as exc:
        logger.warning("[script-extract] 任务失败 task=%s: %s", task_id, exc)
        await _update_task(task_id, status="failed", error=str(exc))
    except FrameExtractError as exc:
        logger.warning("[script-extract] 任务失败(帧提取) task=%s: %s", task_id, exc)
        await _update_task(task_id, status="failed", error=str(exc))
    except asyncio.CancelledError:
        await _update_task(task_id, status="failed", error="任务已取消")
        raise
    except Exception as exc:
        logger.exception("[script-extract] 任务异常 task=%s", task_id)
        await _update_task(task_id, status="failed", error=f"剧本提取失败：{exc}")
    finally:
        if heartbeat is not None:
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("[script-extract] 心跳任务退出异常 task=%s", task_id)
        await _update_task(task_id, stage=C.STAGE_DONE)
        _cleanup_files(frame_paths + [wav_path])


async def create_extract_task(
    video_path: str,
    user_id: Optional[int],
    auth_token: Optional[str],
    max_frames: int = C.DEFAULT_MAX_FRAMES,
    frame_height: int = C.DEFAULT_FRAME_HEIGHT,
    model: Optional[str] = None,
    model_id: Optional[int] = None,
    vendor_id: Optional[int] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """创建提取任务。返回 (task_id, None) 或 (None, error)。

    max_frames / frame_height / model 为节点参数（用户可调），
    调用方需先做边界校验。任务状态落 script_extract_task 表（跨进程共享），
    每用户同时只允许 1 个活跃任务（防重复提交刷 LLM 算力）。

    占用判定用执行进程租约（worker_id + lease_until）：执行进程持有租约并定期
    续租，租约过期才算失联。租约相比「updated_at 超 TTL」的好处：
      - 服务重启后残留的 running 记录租约到期即释放（不必等满 30 分钟 TTL）；
      - LLM 长阶段（最长 960s）期间 updated_at 冻结也不会被误判失联而双跑。
    """
    if user_id is None:
        return None, "未获取到登录身份，请重新登录"

    # 先把该用户失联的 running 记录标记失败（执行 worker 重启/崩溃场景）
    await asyncio.to_thread(
        ScriptExtractTaskModel.mark_stale_running_failed,
        user_id, C.TASK_TTL_SECONDS, "执行进程已失联，请重新提取",
    )
    running = await asyncio.to_thread(
        ScriptExtractTaskModel.get_running_by_user, user_id, C.TASK_TTL_SECONDS
    )
    if running is not None:
        return None, "已有剧本提取任务进行中，请等待完成后再试"

    task_id = uuid.uuid4().hex
    worker_id = new_worker_id()
    await asyncio.to_thread(
        ScriptExtractTaskModel.create,
        task_id, int(user_id), C.STAGE_FRAMES, worker_id, C.LEASE_SECONDS,
    )

    # 惰性清理过期记录（含失联 running），防表膨胀；失败不影响任务创建
    try:
        await asyncio.to_thread(ScriptExtractTaskModel.cleanup_expired, C.TASK_TTL_SECONDS)
    except Exception:
        logger.exception("[script-extract] 过期任务清理失败")

    bg_task = asyncio.create_task(
        _run_extract_task(
            task_id, video_path, auth_token, max_frames, frame_height,
            model=model, model_id=model_id, vendor_id=vendor_id,
            worker_id=worker_id,
        )
    )
    _BG_TASKS.add(bg_task)
    bg_task.add_done_callback(_BG_TASKS.discard)
    logger.info("[script-extract] 任务创建 task=%s user=%s video=%s", task_id, user_id, video_path)
    return task_id, None


async def release_orphan_tasks_on_startup() -> int:
    """服务启动时释放「执行进程已不存在」的 running 提取任务，返回释放条数。

    服务重启会打断正在跑的提取任务（asyncio 后台任务随进程消失），但 DB 里的
    running 记录仍在，占住单飞锁 —— 用户提交新视频时被拒（409「已有剧本提取
    任务进行中，请等待完成后再试」），要等满 TTL（30 分钟）才自然释放。

    启动时清理让重启后立即可用。只释放能确认执行进程已不存在的记录：无有效
    租约的，或租约仍有效但按 worker_id 探测到其进程已不存在的。无法确认的
    （gunicorn 多 worker 部署下其他 worker 的任务、多主机部署下别的主机的进程）
    一律不动，它们仍在正常执行。
    """
    try:
        released = await asyncio.to_thread(
            ScriptExtractTaskModel.release_orphan_running_tasks,
            "服务已重启，任务已中断，请重新提取",
            C.TASK_TTL_SECONDS,
        )
    except Exception:
        logger.exception("[script-extract] 启动清理残留任务失败")
        return 0
    if released:
        logger.info("[script-extract] 启动清理残留 running 任务 %s 条", released)
    return released
