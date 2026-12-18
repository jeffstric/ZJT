"""
Storyboard ↔ Video Workflow 互转 API - 故事板与工作流画布内容互转

路由前缀: /api/storyboard（与 api/storyboard.py 同前缀的独立 router）

转换语义（一次性）：只支持「对方不存在」时的转换。
- POST /from-workflow                工作流画布 → 故事板：按 workflow_id 查找，
  已有关联故事板时直接返回该故事板（不做场景同步）；否则创建故事板并一次性迁移
  分镜帧的首帧图 / 尾帧图 / 视频节点产物。
- POST /{storyboard_id}/to-workflow  故事板 → 工作流画布：已关联画布时直接返回
  该画布（不覆盖）；否则创建画布并一次性带入选中首帧/尾帧/视频资产。

所有 DB 操作均为同步 pymysql，在异步路由中必须用 asyncio.to_thread() 包装。
"""
import asyncio
import json
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from fastapi import APIRouter, Request, Header
from fastapi.responses import JSONResponse
from perseids_server.utils.auth_identity import check_claimed_user_id, get_auth_user_id
from perseids_server.utils.permission import require_permission

from api.storyboard import (
    build_storyboard_scenes_from_parsed_script,
    build_storyboard_defaults,
    resolve_storyboard_create_ratio,
    _compact_join,
)
from services.storyboard_reference_prompt_service import normalize_character_mention_tokens
from config.constant import (
    Edition,
    Action,
    GridConfig,
    StoryboardConversionConstants,
)
from config.unified_config import SceneVideoType
from model.storyboard import (
    StoryboardModel,
    StoryboardSceneModel,
    StoryboardDialogueModel,
    StoryboardSceneAssetModel,
)
from model.database import (
    execute_query,
    execute_query_in_transaction,
    execute_update_in_transaction,
    transaction,
)
from model.video_workflow import VideoWorkflowModel
from model.character import CharacterModel
from model.world import WorldModel
from model.script import ScriptModel
from model.media_file_mapping import MediaFileMappingModel
from services.storyboard_spatial import (
    aspect_from_ratio,
    ensure_glb_load_env,
    refresh_load_env_urls,
    is_available as is_spatial_available,
    is_sequence_start_code,
    normalize_three_scene_code,
    repair_code_sequence,
)
from utils.cdn_util import CDNUtil
from utils.resource_access import (
    ensure_resource_access,
    ensure_world_access,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/storyboard", tags=["storyboard"])


def _resolve_login_user_id(request: Request, claimed_user_id: Optional[int]):
    """登录身份为属主。X-User-Id 可省略；携带时必须与登录用户一致。"""
    auth_user_id = get_auth_user_id(request)
    if auth_user_id is None:
        return None, JSONResponse(status_code=401, content={'error': '未获取到登录身份，请重新登录'})
    mismatch = check_claimed_user_id(claimed_user_id, auth_user_id)
    if mismatch is not None:
        return None, mismatch
    return auth_user_id, None


class StoryboardConversionError(Exception):
    """转换过程中的业务错误（消息直接透出给前端）。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ============================================================
# 工作流画布 → 故事板
# ============================================================

def _extract_script_meta(nodes: List[Dict]) -> Dict:
    """取第一个剧本节点的元信息（scriptId/原文/解析数据），无剧本节点时返回空骨架。"""
    for node in nodes:
        if node.get('type') != 'script':
            continue
        data = node.get('data') or {}
        parsed = data.get('parsedData')
        return {
            'node_id': node.get('id'),
            'script_id': data.get('scriptId'),
            'script_content': data.get('scriptContent') or '',
            'name': data.get('name') or '',
            'parsed_data': parsed if isinstance(parsed, dict) else {},
        }
    return {'node_id': None, 'script_id': None, 'script_content': '', 'name': '', 'parsed_data': {}}


def _frame_sort_key(node: Dict) -> Tuple:
    """分镜帧排序：优先 shot_number（数值），缺失时按画布位置（y, x）。"""
    shot = (node.get('data') or {}).get('shotJson') or {}
    try:
        shot_number = float(shot.get('shot_number'))
        return (0, shot_number, float(node.get('y') or 0), float(node.get('x') or 0))
    except (TypeError, ValueError):
        return (1, 0.0, float(node.get('y') or 0), float(node.get('x') or 0))


def _usable_asset_url(url: Any) -> str:
    """资产 URL 有效性：http(s) 绝对地址或站内 /upload 相对路径。

    blob:/data: 是本地临时产物，不迁移；站内相对路径交给前端
    normalizeImageUrl 在恢复时补全 origin。
    """
    text = str(url or '').strip()
    if text.startswith(('http://', 'https://', '/')):
        return text
    return ''


_LOCAL_ABS_URL_RE = re.compile(r'^https?://(?:127\.0\.0\.1|localhost)(?::\d+)?(/.+)$')


def _relativize_asset_url(url: Any) -> str:
    """本机绝对 URL（127.0.0.1/localhost 任意端口）转为站内相对路径。

    生成链路写入的资产 URL 可能带生成时的服务地址（如
    http://127.0.0.1:13010/upload/...），换端口打开画布就会裂图；
    相对路径由前端 normalizeImageUrl 按当前页面 origin 补全，天然可移植。
    """
    text = str(url or '').strip()
    m = _LOCAL_ABS_URL_RE.match(text)
    return m.group(1) if m else text


def _lookup_media_mapping(local_path: str):
    """按本地相对路径取已上传 CDN 的映射（无映射/无 cloud_path 返回 None）。

    口径与 server.py 的 cdn_redirect_middleware 完全一致（同一个
    local_path_hash + status='active' 查询），保证只有「302 重签名一定
    能命中」的地址才被改写成站内相对路径。
    """
    if not local_path:
        return None
    mapping = MediaFileMappingModel.get_by_local_path_hash(
        MediaFileMappingModel._compute_local_path_hash(local_path)
    )
    return mapping if mapping and mapping.cloud_path else None


def _normalize_own_cdn_asset_url(url: Any) -> Tuple[str, Optional[int]]:
    """自有 CDN 绝对地址 → (站内相对路径, media_mapping_id)。

    私有 bucket 的签名 URL 只有 28 小时有效期（utils/cdn_util.py 的
    expires=100800），画布节点里存的就是这种带 e/token 的地址，原样落库后
    过期即 401，而且绝对地址绕过了 cdn_redirect_middleware（只处理
    /upload/ 相对路径）。改存站内相对路径后，每次请求都由中间件查映射重新
    签名后 302，天然不过期。

    非自有 CDN 地址、查不到映射（文件没上传 CDN / 映射已删）时原样返回，
    绝不把可用地址改成 404。查询异常同样降级原样返回，不阻断转换。
    """
    text = str(url or '').strip()
    if not text.startswith(('http://', 'https://')):
        return text, None
    try:
        if not CDNUtil.is_cdn_url(text):
            return text, None
        local_path = unquote(urlparse(text).path).lstrip('/')
        mapping = _lookup_media_mapping(local_path)
        # 落库值取映射里的 local_path（而非请求路径），避免把 .. 之类的
        # 用户可控路径写进资产表；中间件只对 /upload/ 前缀做重定向。
        if not mapping or not str(mapping.local_path or '').startswith('upload/'):
            logger.warning(f"[storyboard-conversion] 自有 CDN 地址无有效映射，保持原样: {text[:120]}")
            return text, None
        return '/' + str(mapping.local_path).lstrip('/'), mapping.id
    except Exception as e:
        logger.warning(f"[storyboard-conversion] 归一化自有 CDN 地址失败，保持原样: {e}")
        return text, None


def _resolve_asset_url_and_mapping(url: Any) -> Tuple[str, Optional[int]]:
    """落库前统一取 (result_url, media_mapping_id)。

    自有 CDN 绝对地址走 _normalize_own_cdn_asset_url；已是站内相对路径的
    只补查映射 id（用于回填 media_mapping_id）；其余原样返回。
    """
    text, mapping_id = _normalize_own_cdn_asset_url(url)
    if mapping_id is None and text.startswith('/upload/'):
        try:
            mapping = _lookup_media_mapping(text.lstrip('/'))
            mapping_id = mapping.id if mapping else None
        except Exception as e:
            logger.warning(f"[storyboard-conversion] 查询媒体映射失败，media_mapping_id 留空: {e}")
    return text, mapping_id


def _normalize_asset_urls(urls: Any, with_mapping: bool = False) -> Tuple[List[str], List[Optional[int]]]:
    """批量归一化资产 URL：去空、按归一化后的地址去重（保序）。

    同一张图在画布不同槽位可能带着不同签名串，归一化后会变成同一个相对
    路径，必须去重，否则落库会出现完全相同的重复资产。

    with_mapping=True 时逐个补查 media_mapping_id（落库用）；比对口径
    只需要地址本身，默认不查库。
    """
    normalized: List[str] = []
    mapping_ids: List[Optional[int]] = []
    seen = set()
    for url in urls or []:
        if with_mapping:
            text, mapping_id = _resolve_asset_url_and_mapping(url)
        else:
            text, mapping_id = _normalize_own_cdn_asset_url(url)
        if not text or text in seen:
            continue
        seen.add(text)
        normalized.append(text)
        mapping_ids.append(mapping_id)
    return normalized, mapping_ids


def _collect_frames_from_workflow(workflow_data: Dict) -> Tuple[List[Dict], Dict, Dict[Any, List[str]], Dict[Any, List[str]]]:
    """
    收集画布分镜帧及其产物：
    - 按 shot_group 归组（组间按画布位置，组内按 shot_number，未连线帧归入「未分组」）；
    - frame_videos: {frame_node_id: [视频URL...]}，视频来自普通连线下挂的
      video 类型节点（分镜/幕视频生成产物，见 shot_frame_video_generator.js）；
    - frame_images: {frame_node_id: [图片URL...]}，图片来自普通连线下挂的
      image 类型节点（分镜图生成产物，见 shot_frame_generator.js；抽卡多张时
      全部收集，首张作为选中首帧）。
    """
    nodes = workflow_data.get('nodes') or []
    script_meta = _extract_script_meta(nodes)
    group_nodes: Dict[Any, Dict] = {}
    frame_nodes: Dict[Any, Dict] = {}
    video_nodes: Dict[Any, Dict] = {}
    image_nodes: Dict[Any, Dict] = {}
    for node in nodes:
        node_type = node.get('type')
        if node_type == 'shot_group':
            group_nodes[node.get('id')] = node
        elif node_type == 'shot_frame':
            frame_nodes[node.get('id')] = node
        elif node_type == 'video':
            video_nodes[node.get('id')] = node
        elif node_type == 'image':
            image_nodes[node.get('id')] = node

    frame_to_group: Dict[Any, Any] = {}
    frame_videos: Dict[Any, List[str]] = {}
    frame_images: Dict[Any, List[str]] = {}
    for conn in workflow_data.get('connections') or []:
        to_id, from_id = conn.get('to'), conn.get('from')
        if to_id in frame_nodes and from_id in group_nodes:
            frame_to_group[to_id] = from_id
        # 分镜帧 → 视频节点：分镜生成的视频产物
        if from_id in frame_nodes and to_id in video_nodes:
            url = _relativize_asset_url(_usable_asset_url((video_nodes[to_id].get('data') or {}).get('url')))
            if url:
                frame_videos.setdefault(from_id, []).append(url)
        # 分镜帧 → 图片节点：分镜生成的图片产物（抽卡多张时全部收集，按连线顺序去重）
        if from_id in frame_nodes and to_id in image_nodes:
            url = _relativize_asset_url(_usable_asset_url((image_nodes[to_id].get('data') or {}).get('url')))
            if url:
                urls = frame_images.setdefault(from_id, [])
                if url not in urls:
                    urls.append(url)

    ordered_group_ids = sorted(
        group_nodes,
        key=lambda nid: (float(group_nodes[nid].get('x') or 0), float(group_nodes[nid].get('y') or 0)),
    )
    groups: List[Dict] = []
    assigned = set()
    for gid in ordered_group_ids:
        gnode = group_nodes[gid]
        gdata = gnode.get('data') or {}
        members = sorted(
            [frame_nodes[fid] for fid, owner in frame_to_group.items() if owner == gid],
            key=_frame_sort_key,
        )
        if not members:
            continue
        assigned.update(node.get('id') for node in members)
        groups.append({
            'group_id': gdata.get('groupId') or gdata.get('group_id') or '',
            'group_name': gnode.get('title') or gdata.get('groupName') or '',
            # 组上的轻量剧本引用（故事板转来的画布用它携带角色/道具名册）
            'script_data': gdata.get('scriptData') if isinstance(gdata.get('scriptData'), dict) else {},
            'frames': members,
        })

    orphans = sorted(
        [fnode for fid, fnode in frame_nodes.items() if fid not in assigned],
        key=_frame_sort_key,
    )
    if orphans:
        groups.append({'group_id': 'ungrouped', 'group_name': '未分组', 'frames': orphans})
    return groups, script_meta, frame_videos, frame_images


def _scene_source_key(shot: Dict, scene_index: int) -> str:
    """与 build_storyboard_scenes_from_parsed_script 的 source_shot_key 规则保持一致。"""
    return str(shot.get('shot_id') or f'scene_{scene_index}')


def _build_parsed_data_from_frames(
    groups: List[Dict],
    script_meta: Dict,
    style: str,
    frame_videos: Dict[Any, List[str]],
    frame_images: Optional[Dict[Any, List[str]]] = None,
) -> Tuple[Dict, Dict]:
    """
    把画布分镜帧重建为 parse_script_to_shots 同构的 parsed_data，并收集每帧产物：

        {source_shot_key: {'first_frame': url|'', 'selected_first_frame': url|'',
                           'last_frame': url|'', 'videos': [url...],
                           'image_candidates': [url...]}}

    首帧图来源优先级：分镜「视频首帧」槽 previewImageUrl（画布选中态）>
    分镜帧自带 imageUrl > 连线 image 节点（原生"生成分镜图"产物只写图片
    节点）；连线全部图片作为候选（抽卡多张时首张选中）。

    角色名解析优先级：剧本节点 parsedData.characters（parsed id 保真）>
    shot.db_character_info（db id 兜底追加）。台词缺 character_id 时按名回填。
    """
    parsed = script_meta.get('parsed_data') or {}
    # 剧本节点缺失（或其解析数据为空）时，回退用分镜组 scriptData 携带的角色/道具名册
    # （故事板转画布时写入；见 _build_workflow_data_from_storyboard）
    group_script_characters: List[Dict] = []
    group_script_props: List[Dict] = []
    seen_group_char_ids = set()
    seen_group_prop_ids = set()
    for group in groups:
        script_data = group.get('script_data') or {}
        for c in script_data.get('characters') or []:
            if not isinstance(c, dict) or c.get('id') is None:
                continue
            key = str(c.get('id'))
            if key not in seen_group_char_ids:
                seen_group_char_ids.add(key)
                group_script_characters.append(dict(c))
        for p in script_data.get('props') or []:
            if not isinstance(p, dict) or p.get('id') is None:
                continue
            key = str(p.get('id'))
            if key not in seen_group_prop_ids:
                seen_group_prop_ids.add(key)
                group_script_props.append(dict(p))

    characters: List[Dict] = [dict(c) for c in (parsed.get('characters') or []) if isinstance(c, dict)]
    if not characters:
        characters = group_script_characters
    raw_props = parsed.get('props') if parsed.get('props') else group_script_props
    known_names = {str(c.get('name') or '') for c in characters}

    # 先扫一遍所有 shot，补齐 db_character_info 兜底角色
    all_shots = []
    for group in groups:
        for fnode in group['frames']:
            shot = (fnode.get('data') or {}).get('shotJson')
            if isinstance(shot, dict):
                all_shots.append(shot)
    for shot in all_shots:
        for info in shot.get('db_character_info') or []:
            if not isinstance(info, dict):
                continue
            db_id, name = info.get('db_character_id'), str(info.get('db_character_name') or '').strip()
            if db_id is None or not name or name in known_names:
                continue
            characters.append({'id': str(db_id), 'character_db_id': db_id, 'name': name})
            known_names.add(name)

    # name → parsed id 映射（供台词 character_id 回填）
    name_to_pid = {
        str(c.get('name') or ''): str(c.get('id'))
        for c in characters if c.get('id') is not None
    }
    resolvable_pids = set(name_to_pid.values())

    shot_groups: List[Dict] = []
    assets: Dict[str, Dict] = {}
    scene_index = 0
    for group in groups:
        shots = []
        for fnode in group['frames']:
            data = fnode.get('data') or {}
            raw_shot = data.get('shotJson')
            if not isinstance(raw_shot, dict):
                continue
            # 深拷贝，避免污染调用方数据
            shot = json.loads(json.dumps(raw_shot, ensure_ascii=False))
            scene_index += 1
            # 台词缺 character_id（工作流 shotJson 常见只有 character_name）时按名回填
            for dialogue in shot.get('dialogue') or []:
                if not isinstance(dialogue, dict) or dialogue.get('character_id') is not None:
                    continue
                pid = name_to_pid.get(str(dialogue.get('character_name') or '').strip())
                if pid is not None:
                    dialogue['character_id'] = pid
            # characters_present 含无法解析的 parsed id 时，退化为 db_character_info 的 db id
            present = [str(p) for p in (shot.get('characters_present') or [])]
            if not all(p in resolvable_pids for p in present):
                fallback_ids = [
                    str(info.get('db_character_id'))
                    for info in (shot.get('db_character_info') or [])
                    if isinstance(info, dict) and info.get('db_character_id') is not None
                    and str(info.get('db_character_id')) in resolvable_pids
                ]
                if fallback_ids:
                    shot['characters_present'] = fallback_ids
            shots.append(shot)
            key = _scene_source_key(shot, scene_index)
            # 候选首帧：选中优先——分镜「视频首帧」槽 previewImageUrl（画布选中态）
            # > 分镜帧自带图 imageUrl > 连线 image 节点（按连线顺序去重）。
            # 候选首位即落库选中（见 _create_scenes_with_assets），保证画布上
            # 用户重新选中的首帧转回故事板后选中不丢
            candidates: List[str] = []
            preview_url = _relativize_asset_url(_usable_asset_url(data.get('previewImageUrl')))
            if preview_url:
                candidates.append(preview_url)
            own_image = _relativize_asset_url(_usable_asset_url(data.get('imageUrl')))
            if own_image and own_image not in candidates:
                candidates.append(own_image)
            for url in (frame_images or {}).get(fnode.get('id')) or []:
                if url not in candidates:
                    candidates.append(url)
            frame_assets: Dict = {
                'first_frame': candidates[0] if candidates else '',
                'selected_first_frame': candidates[0] if candidates else '',
                'last_frame': _relativize_asset_url(_usable_asset_url(data.get('lastFrameUrl'))),
                'videos': [],
                'image_candidates': candidates,
            }
            for vid in (fnode.get('id'),):
                for url in (frame_videos.get(vid) or []):
                    if url not in frame_assets['videos']:
                        frame_assets['videos'].append(url)
            assets[key] = frame_assets
        if shots:
            # 一个画布幕可能合并了多个原故事板 act。反向转换时按镜头上的
            # sb_act_name 连续段拆开，恢复原 act_name；普通画布镜头没有该
            # 标记，仍沿用画布幕名，保持原有行为。
            current_group: Optional[Dict] = None
            for shot in shots:
                source_act = str(shot.get('sb_act_name') or '').strip()
                act_name = source_act or str(group.get('group_name') or '')
                if current_group is None or current_group['group_name'] != act_name:
                    current_group = {
                        'group_id': group.get('group_id') or '',
                        'group_name': act_name,
                        'shots': [],
                    }
                    if source_act:
                        current_group['act_title'] = source_act
                    shot_groups.append(current_group)
                current_group['shots'].append(shot)

    parsed_data = {
        'characters': characters,
        'locations': parsed.get('locations') or [],
        'props': raw_props or [],
        'style': parsed.get('style') or style or '',
        'shot_groups': shot_groups,
    }
    return parsed_data, assets


def _create_scenes_with_assets(
    storyboard_id: int,
    user_id: int,
    payloads: List[Dict],
    assets: Dict[str, Dict],
) -> int:
    """创建场景 + 台词 + 资产（一次性转换，无 upsert）。

    资产按 source_shot_key 关联：
    - first_frame（分镜首帧槽选中图 + 自带图 + 连线图片节点，抽卡多张全收）
      → 逐个建资产，选中 selected_first_frame（画布选中态，候选首位）；
    - last_frame（视频尾帧 lastFrameUrl）→ 建资产并选中；
    - videos（连线下挂 video 节点产物）→ 逐个建资产，选中第一个（连线序；
      故事板转来的画布已把选中视频排连线首位，往返选中还原）。
    """
    created = 0
    for i, payload in enumerate(payloads):
        key = str(payload.get('source_shot_key') or '')
        scene_id = StoryboardSceneModel.create(
            storyboard_id,
            sort_order=float(i),
            title=payload.get('title') or '分镜',
            duration=payload.get('duration') or 5,
            prompt_json=payload.get('prompt') or {},
            video_prompt=payload.get('video_prompt'),
            video_type=payload.get('video_type') or SceneVideoType.VIDEO,
            audio_embedded=payload.get('audio_embedded'),
            video_config_json=payload.get('video_config') or {},
            difficulty=payload.get('difficulty'),
            act_name=payload.get('act_name'),
            last_modified_user_id=user_id,
            source_shot_key=key or None,
        )
        for j, d in enumerate(payload.get('dialogues') or []):
            StoryboardDialogueModel.create(
                scene_id,
                sort_order=float(j),
                character_id=d.get('character_id'),
                text=d.get('text'),
                speed=d.get('speed', 1.0),
                volume=d.get('volume', 100),
                emo_vec=d.get('emo_vec'),
                last_modified_user_id=user_id,
            )

        frame_assets = assets.get(key) or {}
        image_candidates = frame_assets.get('image_candidates') or []
        # 选中首帧 = 画布选中态（候选首位）；不在候选中时回退首位。
        # 候选与选中槽都先归一化（自有 CDN 签名地址 → 站内相对路径）再比对，
        # 同一张图的不同签名串归一化后是同一个地址，不会重复建资产。
        candidates, candidate_mapping_ids = _normalize_asset_urls(image_candidates, with_mapping=True)
        selected_first = _normalize_own_cdn_asset_url(
            frame_assets.get('selected_first_frame') or '')[0]
        try:
            selected_first_index = candidates.index(selected_first)
        except ValueError:
            selected_first_index = 0
        for fi, image_url in enumerate(candidates):
            asset_id = StoryboardSceneAssetModel.create(
                scene_id, 'first_frame',
                result_url=image_url,
                media_mapping_id=candidate_mapping_ids[fi],
            )
            if fi == selected_first_index:
                StoryboardSceneAssetModel.set_selected(scene_id, 'first_frame', asset_id)
        last_frame, last_frame_mapping_id = _resolve_asset_url_and_mapping(
            frame_assets.get('last_frame') or '')
        if last_frame:
            asset_id = StoryboardSceneAssetModel.create(
                scene_id, 'last_frame',
                result_url=last_frame,
                media_mapping_id=last_frame_mapping_id,
            )
            StoryboardSceneAssetModel.set_selected(scene_id, 'last_frame', asset_id)
        videos, video_mapping_ids = _normalize_asset_urls(
            frame_assets.get('videos') or [], with_mapping=True)
        for vi, video_url in enumerate(videos):
            asset_id = StoryboardSceneAssetModel.create(
                scene_id, 'video',
                result_url=video_url,
                media_mapping_id=video_mapping_ids[vi],
            )
            if vi == 0:
                StoryboardSceneAssetModel.set_selected(scene_id, 'video', asset_id)
        created += 1

    StoryboardModel.recalc_total_duration(storyboard_id)
    return created


def _parse_workflow_data(workflow) -> Dict:
    data = workflow.workflow_data
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            data = {}
    return data if isinstance(data, dict) else {}


def _plan_scene_asset_sync(existing_rows: List[Dict], incoming: Dict) -> Dict:
    """计算单个场景的画布→故事板同步计划（只读，不落库）。

    existing_rows: [{'id','asset_type','result_url'}]（result_url 需带 ai_tools
    兜底口径，见 list_storyboard_assets）；incoming: _build_parsed_data_from_frames
    产出的 frame_assets。只增不删：画布产物 URL 场景缺失时 INSERT；选中跟随
    画布（入口=从画布跳故事板，画布是最后操作端），仅画布有对应产物时覆盖。

    比对口径是归一化后的地址：存量资产可能存着已过期的自有 CDN 签名地址，
    画布节点存的是另一串签名，两者只有归一化成站内相对路径后才能匹配上，
    否则同一张图会被当成新产物重复 INSERT。
    """
    seen: Dict[str, Dict[str, int]] = {}
    for row in existing_rows or []:
        url = _normalize_own_cdn_asset_url(
            _relativize_asset_url(_usable_asset_url(row.get('result_url'))))[0]
        if url:
            seen.setdefault(str(row.get('asset_type') or ''), {})[url] = row.get('id')

    plan = {
        'insert_first_frames': [],
        'insert_videos': [],
        'insert_last_frames': [],
        'select_first_frame': '',
        'select_video': '',
        'select_last_frame': '',
    }

    def _collect(asset_type: str, urls: Any, bucket_key: str) -> List[str]:
        # 归一化后去重，并把已排入计划的地址记进 seen，避免同一张图重复 INSERT
        normalized, _ = _normalize_asset_urls(urls)
        bucket = seen.setdefault(asset_type, {})
        for url in normalized:
            if url in bucket:
                continue
            bucket[url] = None
            plan[bucket_key].append(url)
        return normalized

    _collect('first_frame', incoming.get('image_candidates'), 'insert_first_frames')
    videos = _collect('video', incoming.get('videos'), 'insert_videos')
    last_frame = _normalize_own_cdn_asset_url(incoming.get('last_frame') or '')[0]
    if last_frame and last_frame not in seen.get('last_frame', {}):
        seen.setdefault('last_frame', {})[last_frame] = None
        plan['insert_last_frames'].append(last_frame)

    # 选中跟随画布：画布有对应产物才覆盖故事板选中指针
    plan['select_first_frame'] = _normalize_own_cdn_asset_url(
        incoming.get('selected_first_frame') or '')[0]
    plan['select_video'] = (videos or [''])[0] or ''
    plan['select_last_frame'] = last_frame
    return plan


def _sync_assets_to_existing_storyboard(storyboard_id: int, workflow) -> int:
    """已关联画布 → 故事板的增量资产同步（入口动作，画布为最后操作端）。

    与一次性转换不同：不重建场景/台词，只把画布分镜产物补进场景资产表
    （URL 去重、无 ai_tool_id 纯 URL 引用）并把选中指针同步为画布状态。
    画布上用户删除的节点会被再次补回（只增语义）；故事板侧删掉的场景/
    资产不受影响。行级写 + 调用方 video_workflow 行锁串行化，幂等可重跑。
    """
    workflow_data = _parse_workflow_data(workflow)
    if not (workflow_data.get('nodes')):
        return 0
    groups, script_meta, frame_videos, frame_images = _collect_frames_from_workflow(workflow_data)
    _, assets = _build_parsed_data_from_frames(
        groups, script_meta, workflow.style or '', frame_videos, frame_images)

    scene_rows = execute_query(
        "SELECT id, source_shot_key FROM storyboard_scene WHERE storyboard_id = %s",
        (storyboard_id,), fetch_all=True) or []
    key_to_scene = {
        str(r.get('source_shot_key') or ''): r.get('id')
        for r in scene_rows if r.get('source_shot_key')
    }
    if not key_to_scene:
        return 0

    # 该故事板全量资产一次取回，按场景分组（ai_tools result_url 兜底同口径）
    existing_by_scene: Dict[int, List[Dict]] = {}
    for row in StoryboardSceneAssetModel.list_storyboard_assets(storyboard_id):
        existing_by_scene.setdefault(row.get('scene_id'), []).append(row)

    total_inserted = 0
    for key, incoming in (assets or {}).items():
        scene_id = key_to_scene.get(str(key))
        if not scene_id:
            continue  # 画布新增分镜无对应场景：跳过（不自动建场景）
        plan = _plan_scene_asset_sync(existing_by_scene.get(scene_id), incoming)
        url_to_id: Dict[str, Dict[str, int]] = {'first_frame': {}, 'video': {}, 'last_frame': {}}
        for row in existing_by_scene.get(scene_id) or []:
            # 与 _plan_scene_asset_sync 同一归一化口径，存量签名地址才能和画布产物对上
            url = _normalize_own_cdn_asset_url(
                _relativize_asset_url(_usable_asset_url(row.get('result_url'))))[0]
            if url and row.get('asset_type') in url_to_id:
                url_to_id[row['asset_type']][url] = row.get('id')

        for asset_type, urls in (
            ('first_frame', plan['insert_first_frames']),
            ('video', plan['insert_videos']),
            ('last_frame', plan['insert_last_frames']),
        ):
            for url in urls:
                stored_url, mapping_id = _resolve_asset_url_and_mapping(url)
                new_id = StoryboardSceneAssetModel.create(
                    scene_id, asset_type,
                    result_url=stored_url,
                    media_mapping_id=mapping_id,
                )
                url_to_id[asset_type][stored_url] = new_id
                total_inserted += 1

        for asset_type, sel_url in (
            ('first_frame', plan['select_first_frame']),
            ('video', plan['select_video']),
            ('last_frame', plan['select_last_frame']),
        ):
            if not sel_url:
                continue
            asset_id = url_to_id.get(asset_type, {}).get(sel_url)
            if asset_id:
                StoryboardSceneAssetModel.set_selected(scene_id, asset_type, asset_id)

    return total_inserted


def _assemble_sync_payload(
    scenes: List[Dict],
    assets: List[Dict],
    location_worlds: Optional[Dict[int, str]] = None,
    location_glbs: Optional[Dict[int, str]] = None,
) -> Dict:
    """故事板 → 画布的增量同步包（纯函数，供前端合并）。

    scenes: list_by_storyboard 行（含 selected_*_id、first_frame_url/last_frame_url/
    video_url、source_shot_key、prompt_json）；assets: list_storyboard_assets 行；
    location_worlds: {location_id: 布景世界代码}（调用方预取，保持本函数无 DB 依赖）；
    location_glbs: {location_id: GLB 环境地址}（同前，段首镜漏写 loadEnv 时补齐）。
    URL 统一可用过滤 + 相对化 + 去重（与 S→W 一次性转换同口径）；无资产也
    无选中、且无 3D 空间代码的场景不进包。选中 URL 优先按资产 id 匹配，
    匹配不到回退场景的选中 URL 列（list_by_storyboard 已带 ai_tools 兜底）。

    3D 空间（three_scene_code / three_scene_seq_start / three_scene_world）与
    一次性转换同口径透传（见 _scene_to_shot）：已关联画布不再重建分镜帧，若不
    同步这些字段，故事板拆分产出的 3D 空间永远进不了画布，分镜帧的「创建导演台
    （3D 空间）」按钮不渲染（web/js/director_stage_from_storyboard.js 依赖
    shotJson.three_scene_code）；布景世界（location 行）缺失时导演台只有人偶与
    机位、没有场景体块。

    **同源校验由前端执行**：3D 空间是分镜级空间语义，只能回写到「由该故事板
    场景转换而来」的画布分镜帧。画布先于故事板拆分存在时，两边是两套独立
    拆分产物——shot_id 可能相同也可能错位 1~2 镜、内容完全不同（实测画布 304
    与故事板 138：21 镜描述全不一致），盲目按 shot_id / shot_number 回写会把
    A 镜的站位机位套到 B 镜。因此包内带 sb_scene_id（来源标记，一次性转换写入
    shotJson.sb_scene_id）与 match_texts（video_prompt / scene_desc / title，
    供存量无标记帧做文本同源校验），前端不通过校验则跳过 3D 并提示用户。
    """
    assets_by_scene: Dict[int, Dict[str, List[Dict]]] = {}
    seen_urls: set = set()
    for row in assets or []:
        url = _relativize_asset_url(_usable_asset_url(row.get('result_url')))
        if not url:
            continue
        dedup_key = (row.get('scene_id'), str(row.get('asset_type') or ''), url)
        if dedup_key in seen_urls:
            continue
        seen_urls.add(dedup_key)
        assets_by_scene.setdefault(row.get('scene_id'), {}).setdefault(
            str(row.get('asset_type') or ''), []).append({'id': row.get('id'), 'url': url})

    out_scenes = []
    # 段起点口径与一次性转换一致（_location_segment_start_ids）：导演台按
    # three_scene_seq_start 切段重放，新拆分产物无 startScene 时按 location 变更判段。
    # 该函数只认 dict 形态的 prompt_json，这里先归一化（list_by_storyboard 已解析，
    # 其他调用方可能仍是 JSON 字符串）
    segment_ids = _location_segment_start_ids([
        {**scene, 'prompt_json': _load_json_field(scene.get('prompt_json'))}
        for scene in (scenes or [])
    ])
    for scene in scenes or []:
        key = str(scene.get('source_shot_key') or '').strip()
        if not key:
            continue  # 画布按 shot_id 匹配分镜帧，无 key 无从匹配
        scene_assets = assets_by_scene.get(scene.get('id')) or {}
        first_frames = scene_assets.get('first_frame') or []
        videos = scene_assets.get('video') or []

        def _selected_url(asset_type: str, selected_id, fallback_url) -> str:
            for item in scene_assets.get(asset_type) or []:
                if item.get('id') == selected_id:
                    return item['url']
            return _relativize_asset_url(str(fallback_url or '').strip())

        last_frame_url = _relativize_asset_url(str(scene.get('last_frame_url') or '').strip())
        # 3D 空间代码（与 _scene_to_shot 同口径：normalize + 段起点标记）
        prompt_json = _load_json_field(scene.get('prompt_json'))
        three_code = normalize_three_scene_code(prompt_json.get('three_scene_code'))
        world_code = normalize_three_scene_code(
            (location_worlds or {}).get(_scene_location_id(scene) or 0, ''))
        if not first_frames and not videos and not last_frame_url and not three_code and not world_code:
            continue
        entry = {
            'source_shot_key': key,
            # 同源校验材料：sb_scene_id 对应一次性转换写入的 shotJson.sb_scene_id；
            # match_texts 供存量无标记帧按描述文本比对（转换产物 description =
            # video_prompt or scene_desc or title，见 _scene_to_shot）
            'sb_scene_id': scene.get('id'),
            'match_texts': [
                str(scene.get('video_prompt') or '').strip(),
                str(prompt_json.get('scene_desc') or '').strip(),
                str(scene.get('title') or '').strip(),
            ],
            'first_frames': first_frames,
            'videos': videos,
            'selected_first_frame_url': _selected_url(
                'first_frame', scene.get('selected_first_frame_id'), scene.get('first_frame_url')),
            'selected_video_url': _selected_url(
                'video', scene.get('selected_video_id'), scene.get('video_url')),
            'last_frame_url': last_frame_url,
        }
        if three_code:
            seq_start = bool(
                segment_ids.get(int(scene.get('id') or 0), False)
                or is_sequence_start_code(three_code)
            )
            # GLB 环境确定性注入（与 _scene_to_shot 同口径，2026-12-17 防复发）：
            # 段首镜漏写 loadEnv 时按 location.glb_url 补齐，导演台才有房间环境；
            # 烤死旧 URL 对齐当前绑定（2026-12-18 故事板8 椅子不更新防复发）
            glb_url = (location_glbs or {}).get(_scene_location_id(scene) or 0, '')
            three_code = ensure_glb_load_env(refresh_load_env_urls(three_code, glb_url), glb_url, seq_start)
            entry['three_scene_code'] = three_code
            entry['three_scene_seq_start'] = seq_start
        if world_code:
            entry['three_scene_world'] = world_code
        out_scenes.append(entry)
    return {'scenes': out_scenes}


def _build_sync_asset_payload(storyboard) -> Dict:
    """已关联画布时 to-workflow 返回的资产包（只读；画布前端在 loadWorkflow
    后合并——画布保存是前端整体覆盖写，后端直写会被下一次 autoSave 回滚）。"""
    scenes = StoryboardSceneModel.list_by_storyboard(storyboard.id)
    assets = StoryboardSceneAssetModel.list_storyboard_assets(storyboard.id)
    return _assemble_sync_payload(
        scenes, assets,
        _load_location_worlds(scenes),
        _load_location_glbs(scenes),
    )


def _resolve_int(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _convert_workflow_to_storyboard(workflow, user_id: int) -> Dict:
    """同步转换主体（运行在线程池）：一次性创建故事板 + 场景 + 资产迁移。

    以 video_workflow 行锁串行化同一画布的并发转换：锁内复查
    get_by_workflow_id，第二个并发请求会看到第一个已建好的故事板并直接返回，
    避免同一画布转换出多个故事板。
    """
    with transaction() as conn:
        execute_query_in_transaction(
            conn,
            "SELECT id FROM video_workflow WHERE id = %s FOR UPDATE",
            (workflow.id,),
            fetch_one=True,
        )
        storyboard = StoryboardModel.get_by_workflow_id(user_id, workflow.id)
        if storyboard:
            # 已关联 → 增量资产同步（入口动作，画布为最后操作端）：只补缺失
            # 资产 + 选中跟随画布，不重建场景/台词；行级写 + 画布行锁串行化
            synced = _sync_assets_to_existing_storyboard(storyboard.id, workflow)
            return {'storyboard_id': storyboard.id, 'created': False, 'synced_assets': synced}

        workflow_data = _parse_workflow_data(workflow)
        groups, script_meta, frame_videos, frame_images = _collect_frames_from_workflow(workflow_data)
        parsed_data, assets = _build_parsed_data_from_frames(
            groups, script_meta, workflow.style or '', frame_videos, frame_images)
        payloads = build_storyboard_scenes_from_parsed_script(parsed_data, style=workflow.style or '')

        world_id = _resolve_int(workflow.default_world_id)
        if not world_id:
            raise StoryboardConversionError('画布尚未关联世界，请先在画布顶部选择世界后再转换故事板')
        if not payloads:
            raise StoryboardConversionError('画布上没有可转换的分镜节点，请先拆分剧本生成分镜')
        ensure_world_access(world_id, user_id, Action.VIEW)

        episode_number = StoryboardModel.max_episode_number(user_id, world_id) + 1
        script_id = _resolve_int(script_meta.get('script_id'))
        workflow_ratio = (
            str(workflow.workflow_ratio or '').strip()
            or resolve_storyboard_create_ratio(user_id, world_id, {})
        )
        world = WorldModel.get_by_id(world_id)
        defaults = build_storyboard_defaults(world, {}, workflow_ratio=workflow_ratio)
        sb_id = StoryboardModel.create_with_scenes(
            user_id=user_id,
            world_id=world_id,
            episode_number=episode_number,
            scenes=[],
            workflow_id=workflow.id,
            script_id=script_id,
            title=f"{workflow.name or '工作流'}故事板",
            style=workflow.style or defaults['style'],
            style_reference_image=workflow.style_reference_image or defaults['style_reference_image'],
            workflow_ratio=workflow_ratio,
        )
        scene_count = _create_scenes_with_assets(sb_id, user_id, payloads, assets)
    return {'storyboard_id': sb_id, 'created': True, 'scene_count': scene_count}


@router.post('/from-workflow')
@require_permission("storyboard:update")
async def storyboard_from_workflow(
    request: Request,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """工作流画布 → 故事板（首次一次性转换；已有关联故事板时增量同步资产，
    返回 synced_assets 计数，不重复创建场景/台词）。"""
    user_id, auth_error = _resolve_login_user_id(request, user_id)
    if auth_error is not None:
        return auth_error
    data = await request.json()

    workflow_id = _resolve_int(data.get('workflow_id'))
    if not workflow_id:
        return JSONResponse(status_code=400, content={'error': 'workflow_id is required'})

    workflow = await asyncio.to_thread(VideoWorkflowModel.get_by_id, workflow_id)
    if not workflow:
        return JSONResponse(status_code=404, content={'error': '工作流不存在'})
    # 独立空间模式才检查属主，共享空间所有人可访问（与 GET /api/video-workflow/{id} 一致）
    if Edition.is_space_isolated() and getattr(workflow, 'user_id', None) != user_id:
        return JSONResponse(status_code=403, content={'error': '无权限访问该工作流'})

    try:
        result = await asyncio.to_thread(_convert_workflow_to_storyboard, workflow, user_id)
    except StoryboardConversionError as e:
        return JSONResponse(status_code=e.status_code, content={'error': e.message})
    except Exception as e:
        logger.error(f"[storyboard-conversion] from-workflow {workflow_id} failed: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={'error': f'转换失败: {str(e)}'})

    return JSONResponse({'success': True, **result})


# ============================================================
# 故事板 → 工作流画布
# ============================================================

def _load_json_field(value) -> Dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def _scene_to_shot(
    scene: Dict,
    shot_number: int,
    characters: Dict[int, str],
    segment_start: bool = False,
    world_code: str = '',
    env_glb: str = '',
) -> Tuple[Dict, List[Dict], List[Dict]]:
    """故事板场景 → 工作流 shotJson。返回 (shot, script_props, db_character_info)。

    segment_start：本镜是否 location 段起点（_location_segment_start_ids，
    startScene 旧口径 ∪ location 变更新口径）——导演台前端按
    three_scene_seq_start 切段重放，新拆分产物无 startScene 时不带它。

    world_code：本镜 location 的布景世界代码（location.three_scene_code，由
    调用方经 _load_location_worlds 预取后传入，保持本函数无 DB 依赖）。新拆分
    产物把布景（startScene + makeStage/makeProp）上提到 location 行，分镜
    prompt_json 只剩段内增量 + setCamera——不带布景世界，导演台只能还原人偶与
    机位、没有场景体块（见 docs/video/director_stage_node.md）。

    env_glb：本镜 location 的 GLB 环境地址（location.glb_url，调用方经
    _load_location_glbs 预取）。段首镜代码漏写 loadEnv 时按它确定性补齐
    （GLB 房间环境唯一载体，见 ensure_glb_load_env）。
    """
    prompt_json = _load_json_field(scene.get('prompt_json'))
    video_config = _load_json_field(scene.get('video_config_json'))
    location = prompt_json.get('location') or {}
    location_name = str(location.get('name') or '')
    location_pic = str(location.get('pic') or location.get('reference_image') or '')

    # 角色引用：台词角色 + character_desc 中的世界角色名（db id 精确匹配）
    db_character_info: List[Dict] = []
    seen_db: set = set()

    def _add_character(db_id: int, name: str):
        if db_id in seen_db:
            return
        seen_db.add(db_id)
        db_character_info.append({
            'character_id': str(db_id),
            'db_character_id': db_id,
            'db_character_name': name,
        })

    dialogue_entries = []
    for d in scene.get('dialogues') or []:
        if not isinstance(d, dict):
            continue
        text = str(d.get('text') or '').strip()
        if not text:
            continue
        char_db_id = _resolve_int(d.get('character_id'))
        char_name = characters.get(char_db_id) if char_db_id else None
        if char_db_id and char_name:
            _add_character(char_db_id, char_name)
        entry = {'character_name': char_name or '旁白', 'text': text}
        if char_db_id:
            entry['character_id'] = str(char_db_id)
        dialogue_entries.append(entry)

    world_name_to_id = {name: cid for cid, name in characters.items()}
    for raw_name in str(prompt_json.get('character_desc') or '').split('、'):
        name = raw_name.strip()
        db_id = world_name_to_id.get(name)
        if name and db_id:
            _add_character(db_id, name)

    script_props: List[Dict] = []
    for p in (prompt_json.get('props') or []):
        if not isinstance(p, dict):
            continue
        prop_id = p.get('id') if p.get('id') is not None else p.get('db_id')
        script_props.append({
            'id': prop_id,
            'name': p.get('name') or '',
            'props_db_id': p.get('db_id') or p.get('props_db_id') or prop_id,
        })

    mention_names = [name for name in (characters or {}).values() if name]
    scene_desc = normalize_character_mention_tokens(
        str(prompt_json.get('scene_desc') or '').strip(), mention_names,
    )
    video_prompt = normalize_character_mention_tokens(
        str(scene.get('video_prompt') or '').strip(), mention_names,
    )
    shot = {
        # 沿用场景原 source_shot_key（拆分/工作流来源）保证键稳定可追溯；
        # 手工场景无 key 时用 sb_{scene_id}（sb_ 前缀避免与拆分 shot_id 冲突）
        'shot_id': str(scene.get('source_shot_key') or f"sb_{scene['id']}"),
        'shot_number': shot_number,
        'duration': _safe_duration(scene.get('duration')),
        'location_name': location_name,
        'db_location_id': location.get('id'),
        # 画布分镜帧「场景」标签的兜底数据（shot_frame_refs.resolveSceneRef）：
        # allLocationInfo 与剧本拆分链路同构；db_location_pic 供无世界资产时展示。
        'db_location_pic': location_pic,
        'allLocationInfo': (
            [{'id': location.get('id'), 'name': location_name, 'pic': location_pic}]
            if (location.get('id') is not None or location_name) else []
        ),
        'shot_type': video_config.get('shot_type') or '',
        'camera_angle': video_config.get('camera_angle') or '',
        'camera_movement': video_config.get('camera_movement') or '',
        'description': video_prompt or scene_desc or scene.get('title') or '',
        'scene_detail': scene_desc,
        # 携带场景显式类型（含用户手动切换的数字人/视频选择）：
        # 反向转换时 resolve_scene_video_type 经 _explicit_video_type 优先采信，
        # 避免手动选择在往返中被规则重新推导覆盖
        'video_type': scene.get('video_type') or '',
        # 生图提示词与故事板组词规则对齐（perspective + scene_desc + character_desc）
        'opening_frame_description': _compact_join(
            [prompt_json.get('perspective'), scene_desc, prompt_json.get('character_desc')], '，'),
        'dialogue': dialogue_entries,
        'props_present': [str(p['id']) for p in script_props if p['id'] is not None],
        'characters_present': [str(info['db_character_id']) for info in db_character_info],
        'db_character_info': db_character_info,
        # 来源标记：画布分镜帧由哪个故事板场景转换而来。已关联画布的增量同步
        # 凭它判定「同源」才回写 3D 空间（不同源的两套拆分会张冠李戴，见
        # _assemble_sync_payload）。sb_act_name 保留原幕名，使多幕合并到一个
        # 画布幕后，反向新建故事板仍能恢复原来的 act_name。
        'sb_scene_id': scene.get('id'),
        'sb_act_name': str(scene.get('act_name') or '').strip(),
    }
    # 3D 空间透传：效果模式分镜的 three.js 场景代码随 shotJson 进入工作流
    # 分镜帧，供「打开导演台」按增量链重放还原该镜空间（体块/站位/机位）。
    # 序列首镜标记：旧数据 = 代码带 startScene；新拆分产物（startScene 已
    # 剥离）= location 变更段起点（segment_start 参数，见
    # _location_segment_start_ids）。前端重放切段不猜语义；反向转换经
    # build_storyboard_scenes_from_parsed_script 原样回写
    # prompt_json.three_scene_code，往返稳定。
    three_code = normalize_three_scene_code(prompt_json.get('three_scene_code'))
    if three_code:
        seq_start = bool(segment_start or is_sequence_start_code(three_code))
        # GLB 环境确定性注入（2026-12-17 画布导演台「再次打开没有场景建模」
        # 防复发）：GLB 绑定场景段首镜漏写 loadEnv 时导演台 environment=null、
        # 场景建模缺失——进画布前按 location.glb_url 补齐（同步包同口径）；
        # 烤死旧 URL 对齐当前绑定（GLB 唯一权威 §30）
        three_code = ensure_glb_load_env(refresh_load_env_urls(three_code, env_glb), env_glb, seq_start)
        shot['three_scene_code'] = three_code
        shot['three_scene_seq_start'] = seq_start
    # 布景世界（location 行）：导演台重放的 seed——先跑世界再跑分镜链，场景体块
    # （makeStage）与初始站位才完整。只读展示，导演台不提供体块编辑
    world = normalize_three_scene_code(world_code)
    if world:
        shot['three_scene_world'] = world
    return shot, script_props, db_character_info


def _location_segment_start_ids(scenes: List[Dict]) -> Dict[int, bool]:
    """按故事板顺序判定每镜是否 location 段起点（导演台 seq_start 用）。

    段口径与 spatial-previews 读侧（api/storyboard._build_location_segment_map）
    逐条对齐（location_3d_space_design.md §2.3）：
    - 代码显式 startScene（旧数据口径，任意镜出现即新段）；
    - 新拆分产物（startScene 已剥离）：本镜 prompt_json.location.id ≠ 前一镜；
    - 无 location 行且无 startScene 的镜**跟随前段**（不因 location 缺失切段）。

    2026-12-09 修复：此前用「prev_location_id is None」当起点条件，而
    prev 只在 location 非 None 时推进——存量/未资产化分镜（location.id 全为
    None）的序列里 prev 恒为 None，**每一镜都被判段首**，与读侧「跟随前段」
    矛盾：转换产物 three_scene_seq_start 全 true，导演台逐镜从零重放、
    站位链继承断裂。正确的「上一镜是链边界」条件是上一镜没有代码。
    """
    starts: Dict[int, bool] = {}
    prev_location_id: Optional[int] = None
    has_prev_code = False
    for scene in scenes or []:
        prompt_json = scene.get('prompt_json') if isinstance(scene.get('prompt_json'), dict) else {}
        code = str(prompt_json.get('three_scene_code') or '')
        if not code.strip():
            # 无代码镜（存量 JSON 镜）是链边界：切断段上下文（与读侧一致）
            starts[int(scene.get('id') or 0)] = False
            prev_location_id = None
            has_prev_code = False
            continue
        location = prompt_json.get('location') if isinstance(prompt_json.get('location'), dict) else {}
        try:
            location_id = int(location.get('id')) if location.get('id') is not None else None
        except (TypeError, ValueError):
            location_id = None
        is_start = bool(
            is_sequence_start_code(code)
            or not has_prev_code
            or (location_id is not None and location_id != prev_location_id)
        )
        starts[int(scene.get('id') or 0)] = is_start
        has_prev_code = True
        if location_id is not None:
            prev_location_id = location_id
    return starts


def _repair_scene_three_framing(scenes: List[Dict], ratio: Any) -> int:
    """场景列表的 three_scene_code 景别取景守卫（就地修 prompt_json），返回修复数。

    链输入走合成重放（location_3d_space_design.md §8.2）：按 location 段
    切片，composed 段以 location 布景世界作 seed（只贡献链头状态，修复
    结果仍写回分镜）；legacy 段（段首带 startScene）保持现状。

    景别守卫是商业实现（门面 _delegate）：未注册商业 Provider（社区版/
    旧商业包——同步抛 enterprise_only）或许可证失效（is_available=False）
    时跳过守卫、按未修复代码原样转换——转换本身是主仓能力，不能因商业
    附加修复缺席而整体失败（2026-12-09 审查 M4：商业版拆出的故事板在
    社区部署上一键转画布曾直接 500）。
    """
    if not is_spatial_available():
        logger.info("故事板→工作流转换：3D 商业能力不可用，跳过景别取景守卫")
        return 0
    segment_ids = _location_segment_start_ids(scenes)
    # 按段分组收集（保持分镜顺序），composed 段记录 world
    segments: List[List[Tuple[Dict, str, int]]] = []  # [(prompt_json, code, scene_id)]
    segment_worlds: List[str] = []
    for scene in scenes or []:
        prompt_json = scene.get('prompt_json') if isinstance(scene.get('prompt_json'), dict) else None
        code = str((prompt_json or {}).get('three_scene_code') or '')
        if not code.strip():
            continue
        scene_id = int(scene.get('id') or 0)
        if segment_ids.get(scene_id) or not segments:
            segments.append([(prompt_json, code, scene_id)])
            segment_worlds.append('')
            if not is_sequence_start_code(code):
                segment_worlds[-1] = _load_location_world(prompt_json)
        else:
            segments[-1].append((prompt_json, code, scene_id))
    repaired = 0
    for segment, world_code in zip(segments, segment_worlds):
        owners = [prompt_json for prompt_json, _code, _sid in segment]
        items = [
            {
                'code': code,
                'shot_type': (prompt_json or {}).get('perspective'),
                'in_frame_names': [
                    name.strip() for name in str((prompt_json or {}).get('character_desc') or '').split('、')
                    if name.strip()
                ],
                'shot_ref': str(scene_id or ''),
                'scene_text': str((prompt_json or {}).get('scene_desc') or ''),
            }
            for prompt_json, code, scene_id in segment
        ]
        seed_codes = [world_code] if world_code else []
        results = repair_code_sequence(items, aspect=aspect_from_ratio(ratio), seed_codes=seed_codes)
        for prompt_json, result in zip(owners, results):
            if not result['changed']:
                continue
            prompt_json['three_scene_code'] = result['code']
            repaired += 1
    if repaired:
        logger.info("故事板→工作流转换：景别取景守卫修复 %d 镜机位", repaired)
    return repaired


def _load_location_worlds(scenes: List[Dict]) -> Dict[int, str]:
    """场景列表涉及的 location 布景世界代码 {location_id: code}（同一 id 只查一次库）。

    fail-open：读不到返回空串，转换不因布景世界缺失而失败（导演台退化为
    只有人偶与机位，与修复前一致）。
    """
    out: Dict[int, str] = {}
    for scene in scenes or []:
        prompt_json = _load_json_field(scene.get('prompt_json'))
        location = prompt_json.get('location') if isinstance(prompt_json.get('location'), dict) else {}
        try:
            location_id = int(location.get('id')) if location.get('id') is not None else None
        except (TypeError, ValueError):
            location_id = None
        if location_id is None or location_id in out:
            continue
        out[location_id] = _load_location_world(prompt_json)
    return out


def _load_location_glbs(scenes: List[Dict]) -> Dict[int, str]:
    """场景列表涉及的 location GLB 环境地址 {location_id: glb_url}（同 id 只查一次库）。

    2026-12-17 画布导演台「再次打开没有场景建模」防复发：GLB 绑定场景的房间
    环境唯一由 three_scene_code 序列首镜的 loadEnv 承载（世界代码已停读写），
    拆分 LLM 漏写 loadEnv 时转换/同步侧确定性补齐（ensure_glb_load_env）。
    fail-open：读不到返回空串，转换不因 GLB 绑定缺失而失败。
    """
    out: Dict[int, str] = {}
    for scene in scenes or []:
        location_id = _scene_location_id(scene)
        if location_id is None or location_id in out:
            continue
        try:
            from model.location import LocationModel
            from services.storyboard_spatial.env_glbs import env_glb_from_row
            row = LocationModel.get_by_id(location_id)
        except Exception:
            logger.exception("location %s glb load failed for conversion", location_id)
            out[location_id] = ""
            continue
        out[location_id] = env_glb_from_row(row)
    return out


def _scene_location_id(scene: Dict) -> Optional[int]:
    """场景 prompt_json.location.id（缺失/非法返回 None）。"""
    prompt_json = _load_json_field(scene.get('prompt_json'))
    location = prompt_json.get('location') if isinstance(prompt_json.get('location'), dict) else {}
    try:
        return int(location.get('id')) if location.get('id') is not None else None
    except (TypeError, ValueError):
        return None


def _load_location_world(prompt_json: Optional[Dict]) -> str:
    """本镜 location 的布景世界代码（缺失/读取失败返回空串，fail-open）。"""
    if not prompt_json:
        return ""
    location = prompt_json.get('location') if isinstance(prompt_json.get('location'), dict) else {}
    try:
        location_id = int(location.get('id')) if location.get('id') is not None else None
    except (TypeError, ValueError):
        return ""
    if location_id is None:
        return ""
    try:
        from model.location import LocationModel
        from services.storyboard_spatial.env_glbs import location_world_code
        row = LocationModel.get_by_id(location_id)
    except Exception:
        logger.exception("location %s world load failed for conversion", location_id)
        return ""
    # GLB 唯一权威（§30）：绑定 GLB 环境的场景按无世界处理——房间由分镜代码
    # 里的 loadEnv 承载（导演台 GLB 环境类型，§29.4），不再带体块世界。
    return location_world_code(row)


def _canvas_grid_capacity(grid_size: Any = None) -> int:
    """故事板转画布的每幕镜头容量；非法/缺省统一用 9 宫格。"""
    try:
        capacity = int(grid_size)
    except (TypeError, ValueError):
        return GridConfig.SIZE_3X3
    return capacity if capacity in GridConfig.VALID_SIZES else GridConfig.SIZE_3X3


def _canvas_max_group_duration(value: Any = None) -> float:
    """镜头组总时长上限；缺省/非法值回退 15 秒。"""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return StoryboardConversionConstants.DEFAULT_MAX_GROUP_DURATION
    if not math.isfinite(seconds) or seconds <= 0:
        return StoryboardConversionConstants.DEFAULT_MAX_GROUP_DURATION
    return seconds


def _chunk_scenes_for_canvas(
    scenes: List[Dict],
    grid_size: Any = None,
    max_group_duration: Any = None,
) -> List[List[Dict]]:
    """按顺序贪心分块：同时遵守宫格容量和镜头组总时长上限。

    与直接拆剧本的画布二次分组同口径：不再因 act_name 不同而把相邻的单镜
    场景各自建幕；具体场景和资产仍保留在原顺序的 shot_frame 上。单个镜头
    自身超过时长上限时仍保留在一幕中（无法通过拆组拆分单个镜头）。
    """
    capacity = _canvas_grid_capacity(grid_size)
    duration_limit = _canvas_max_group_duration(max_group_duration)
    epsilon = StoryboardConversionConstants.DURATION_EPSILON
    chunks: List[List[Dict]] = []
    current: List[Dict] = []
    current_duration = 0.0
    for scene in scenes:
        duration = _safe_duration(scene.get('duration'))
        if current and (
            len(current) >= capacity
            or current_duration + duration > duration_limit + epsilon
        ):
            chunks.append(current)
            current = []
            current_duration = 0.0
        current.append(scene)
        current_duration += duration
    if current:
        chunks.append(current)
    return chunks


def _canvas_act_label(act_scenes: List[Dict]) -> Tuple[str, List[str]]:
    """返回合并幕后的展示名与全部原 act_name（供追溯/后续往返）。"""
    source_names: List[str] = []
    for scene in act_scenes:
        name = str(scene.get('act_name') or '').strip() or '分镜组'
        if name not in source_names:
            source_names.append(name)
    if len(source_names) == 1:
        return source_names[0], source_names
    first = source_names[0] if source_names else '分镜组'
    return f'{first} 等{len(source_names)}幕', source_names


def _build_workflow_data_from_storyboard(
    storyboard,
    scenes: List[Dict],
    characters: Dict[int, str],
    script,
    scene_assets: Optional[Dict[int, Dict[str, List[Dict]]]] = None,
    grid_size: Any = None,
    max_group_duration: Any = None,
) -> Dict:
    """故事板 → serializeWorkflow 同构的 workflow_data（剧本/分镜组/分镜帧/视频节点）。

    scene_assets: {scene_id: {asset_type: [{id, result_url}...]}}（全量资产，
    见 StoryboardSceneAssetModel.list_storyboard_assets）。携带时每分镜的
    首帧候选图与视频**全部**转为独立 image/video 节点，且选中资产排连线
    首位（画布 W→S 落库按连线序还原选中）；缺省回退旧的"仅选中单资产"行为。
    """

    def _scene_asset_items(scene_id, asset_type: str) -> List[Dict]:
        items = ((scene_assets or {}).get(scene_id) or {}).get(asset_type) or []
        out: List[Dict] = []
        seen = set()
        for it in items:
            url = _relativize_asset_url(_usable_asset_url(it.get('result_url')))
            if url and url not in seen:
                seen.add(url)
                out.append({'id': it.get('id'), 'url': url})
        return out

    def _selected_first(items: List[Dict], selected_id) -> List[Dict]:
        if selected_id is None:
            return items
        hit = [it for it in items if it.get('id') == selected_id]
        if not hit:
            return items
        return hit + [it for it in items if it.get('id') != selected_id]
    script_content = str(getattr(script, 'content', '') or '') if script else ''
    script_title = str(getattr(script, 'title', '') or '') if script else ''

    # 景别取景守卫：转换前按整故事板代码链顺序修复 three_scene_code 机位
    # （存量拆分数据机位过近会导致导演台取景同样裁切；就地修 scene 内
    # prompt_json，不落库），见 docs/storyboard/spatial_3d_preview_design.md §11
    _repair_scene_three_framing(scenes, getattr(storyboard, 'workflow_ratio', None))
    # 段起点判定（守卫改写代码后判定不受影响——startScene/location 段口径
    # 与代码内容无关）：导演台重放切段用，新拆分产物无 startScene 时按
    # location 变更判段（location_3d_space_design.md §2.3）
    segment_ids = _location_segment_start_ids(scenes)
    # 布景世界（location 行）：导演台重放的 seed，缺失时导演台退化为只有人偶+机位
    location_worlds = _load_location_worlds(scenes)
    # GLB 环境（location.glb_url）：段首镜代码漏写 loadEnv 时转换侧确定性补齐
    location_glbs = _load_location_glbs(scenes)

    # 按宫格容量 + 剧本节点镜头组时长顺序分块：相邻短 act 合并，超限则拆分。
    capacity = _canvas_grid_capacity(grid_size)
    duration_limit = _canvas_max_group_duration(max_group_duration)
    scene_chunks = _chunk_scenes_for_canvas(scenes, capacity, duration_limit)

    nodes: List[Dict] = []
    connections: List[Dict] = []
    first_frame_connections: List[Dict] = []
    next_node_id = 1
    next_conn_id = 1
    next_first_frame_conn_id = 1

    # 剧本节点（有关联剧本且能取到内容时创建）
    script_node_id = None
    if script_content:
        script_node_id = next_node_id
        next_node_id += 1
        nodes.append({
            'id': script_node_id,
            'type': 'script',
            'title': f"剧本：{script_title or storyboard.title or '未命名'}",
            'x': 120,
            'y': 160,
            'data': {
                'scriptId': getattr(script, 'id', None),
                'scriptContent': script_content,
                'name': script_title,
                'maxGroupDuration': duration_limit,
                'gridLayout': str(capacity),
            },
        })

    all_props: List[Dict] = []
    all_characters: List[Dict] = []
    seen_prop_ids = set()
    shot_number = 0
    # 时间轴柱子（pillar）：每分镜一格，转出画布即有完备格子模式。
    # scriptId 口径与前端 getPillarForNode/autoMigratePillars 一致：
    # 有剧本节点用剧本节点 id，无剧本时退回分镜组节点 id。
    pillars: List[Dict] = []
    # 分镜帧节点高度远超 900px（三列布局），间距必须大于节点实际高度，
    # 否则节点互相叠压——拖动图片节点整理布局时会误触到邻近分镜帧的
    # 首帧/尾帧端口（applyLastFrameFromImage），把图片误设为尾帧。
    # 组间距按组内帧数动态累进（游标布局），保证任意分组下节点都不重叠。
    frame_gap_y = 960
    group_gap_extra_y = 140
    cursor_y = 160

    for gi, act_scenes in enumerate(scene_chunks):
        act, source_act_names = _canvas_act_label(act_scenes)
        group_node_id = next_node_id
        next_node_id += 1
        group_y = cursor_y

        group_shots = []
        frame_entries = []
        for scene in act_scenes:
            shot_number += 1
            shot, script_props, db_character_info = _scene_to_shot(
                scene, shot_number, characters,
                segment_start=segment_ids.get(int(scene.get('id') or 0), False),
                world_code=location_worlds.get(_scene_location_id(scene) or 0, ''),
                env_glb=location_glbs.get(_scene_location_id(scene) or 0, ''),
            )
            group_shots.append(shot)
            for prop in script_props:
                prop_key = str(prop.get('id'))
                if prop_key not in seen_prop_ids:
                    seen_prop_ids.add(prop_key)
                    all_props.append(prop)
            for info in db_character_info:
                if not any(c.get('id') == str(info['db_character_id']) for c in all_characters):
                    all_characters.append({
                        'id': str(info['db_character_id']),
                        'name': info['db_character_name'],
                        'character_db_id': info['db_character_id'],
                    })
            frame_entries.append((shot, scene, script_props, db_character_info))

        # 轻量 scriptData：与前端 buildSlimScriptData 保留的引用字段对齐
        slim_script_data = {
            'title': script_title or storyboard.title or '',
            'props': all_props,
            'characters': all_characters,
        }
        nodes.append({
            'id': group_node_id,
            'type': 'shot_group',
            'title': act,
            'x': 760,
            'y': group_y,
            'data': {
                'groupId': f'sb_g_{gi + 1}',
                'group_id': f'sb_g_{gi + 1}',
                'groupName': act,
                'shots': group_shots,
                # 记录合并前的故事板幕名，避免多幕合并后丢失来源信息；
                # gridLayout 让幕节点后续单独生图时沿用相同容量。
                'sourceActNames': source_act_names,
                'gridLayout': str(capacity),
                'scriptData': slim_script_data,
                'scriptNodeId': script_node_id if script_node_id is not None else '',
                'scriptContent': script_content,
                'gridPreview': {},
            },
        })
        pillar_script_id = script_node_id if script_node_id is not None else group_node_id
        for shot in group_shots:
            if shot.get('shot_number'):
                pillars.append({
                    'id': f"{pillar_script_id}_{shot['shot_number']}",
                    'scriptId': pillar_script_id,
                    'shotNumber': shot['shot_number'],
                    # shot.duration 经 _safe_duration 已恒为正数
                    'defaultDuration': shot.get('duration') or 15,
                    'videoClipIds': [],
                    'audioClipIds': [],
                })
        if script_node_id is not None:
            connections.append({'id': next_conn_id, 'from': script_node_id, 'to': group_node_id})
            next_conn_id += 1

        for shot, scene, shot_script_props, shot_db_chars in frame_entries:
            frame_node_id = next_node_id
            next_node_id += 1
            frame_y = cursor_y
            # 首帧候选：全量资产（选中排首位）；无资产明细时回退选中 URL 单节点
            first_frames = _selected_first(
                _scene_asset_items(scene.get('id'), 'first_frame'),
                scene.get('selected_first_frame_id'),
            )
            if not first_frames:
                fallback = _relativize_asset_url(str(scene.get('first_frame_url') or '').strip())
                if fallback:
                    first_frames = [{'id': None, 'url': fallback}]
            # 首帧进 previewImageUrl（分镜「视频首帧」槽）= 选中（首位）候选。
            # 不要写入 imageUrl：该字段会在「视频尾帧」控件下方再画一张无标题图，
            # 打开画布时看起来就像把首帧当成了尾帧。
            first_frame_url = first_frames[0]['url'] if first_frames else ''
            last_frame_url = _relativize_asset_url(str(scene.get('last_frame_url') or '').strip())
            # 分镜帧自带本镜轻量 scriptData（props_present 只有脚本 id，前端
            # shot_frame_refs 需要它解析出道具名称）。只放进帧节点，不进分镜组
            # shots（避免整组数据逐镜翻倍）；与前端 buildSlimScriptData 的字段对齐。
            frame_shot = dict(shot)
            frame_shot['scriptData'] = {
                'props': shot_script_props,
                'characters': [
                    {'id': str(info['db_character_id']), 'name': info['db_character_name']}
                    for info in shot_db_chars
                ],
            }
            # 带分镜级 3D 代码或布景世界的分镜：画布首次加载时自动跟随创建
            # 导演台节点（前端消费后清除标记，仅一次性转换新建画布触发；
            # 增量同步/普通打开不带标记，不会重复补建——见
            # web/js/director_stage_from_storyboard.js
            # autoCreateDirectorStagesForConvertedCanvas）。
            if shot.get('three_scene_code') or shot.get('three_scene_world'):
                frame_shot['auto_director_stage'] = True
            nodes.append({
                'id': frame_node_id,
                'type': 'shot_frame',
                'title': f"分镜{shot['shot_number']}",
                'x': 1420,
                'y': frame_y,
                'data': {
                    'shotJson': frame_shot,
                    'imageUrl': '',
                    'previewImageUrl': first_frame_url,
                    'lastFrameUrl': last_frame_url,
                },
            })
            connections.append({'id': next_conn_id, 'from': group_node_id, 'to': frame_node_id})
            next_conn_id += 1

            # 全量首帧候选 → 独立 image 节点并普通连线（与画布原生抽卡产物形态
            # 一致：纵向 280 排布；连线序 = 节点序，选中资产排首位 → 回转故事板
            # 时落库选中按连线序还原）
            for fi, item in enumerate(first_frames):
                image_node_id = next_node_id
                next_node_id += 1
                multi = len(first_frames) > 1
                image_name = f"分镜{shot['shot_number']}图" + (str(fi + 1) if multi else '')
                nodes.append({
                    'id': image_node_id,
                    'type': 'image',
                    'title': image_name,
                    'x': 2320,
                    'y': frame_y + fi * 280,
                    'data': {
                        'url': item['url'],
                        'preview': item['url'],
                        'name': image_name,
                    },
                })
                connections.append({'id': next_conn_id, 'from': frame_node_id, 'to': image_node_id})
                next_conn_id += 1
                # 首帧连线画到分镜节点「视频首帧」端口（.first-frame-port）。
                # 视频节点没有该端口，连到视频上线画不出来。只连选中（首位）图。
                if fi == 0:
                    first_frame_connections.append(
                        {'id': next_first_frame_conn_id, 'from': image_node_id, 'to': frame_node_id})
                    next_first_frame_conn_id += 1

            # 全量视频 → 独立 video 节点并普通连线（与画布上分镜生成视频的产物
            # 形态一致；选中排首位）
            frame_videos = _selected_first(
                _scene_asset_items(scene.get('id'), 'video'),
                scene.get('selected_video_id'),
            )
            if not frame_videos:
                fallback_video = _relativize_asset_url(str(scene.get('video_url') or '').strip())
                if fallback_video:
                    frame_videos = [{'id': None, 'url': fallback_video}]
            for vi, item in enumerate(frame_videos):
                video_node_id = next_node_id
                next_node_id += 1
                multi_v = len(frame_videos) > 1
                video_name = f"分镜{shot['shot_number']}视频" + (str(vi + 1) if multi_v else '')
                nodes.append({
                    'id': video_node_id,
                    'type': 'video',
                    'title': '分镜视频',
                    'x': 2760,
                    'y': frame_y + vi * 280,
                    'data': {
                        'url': item['url'],
                        'name': video_name,
                        'project_id': None,
                    },
                })
                connections.append({'id': next_conn_id, 'from': frame_node_id, 'to': video_node_id})
                next_conn_id += 1

            # 游标推进：帧距取固定间距与产物列高（纵向 280/个）的较大者，
            # 多候选图/视频时下一帧产物不与本帧叠压
            column_height = max(len(first_frames), len(frame_videos)) * 280
            cursor_y = frame_y + max(frame_gap_y, column_height + 200)

        # 组间额外间隔（帧距已在循环内按产物动态累进）
        cursor_y += group_gap_extra_y

    return {
        'version': '1.0',
        'ratio': str(storyboard.workflow_ratio or '16:9'),
        'defaultWorldId': storyboard.world_id,
        'viewport': {'panX': 0, 'panY': 0, 'zoom': 1},
        'nextNodeId': next_node_id,
        'nextConnId': next_conn_id,
        'nextImgConnId': 1,
        'nextFirstFrameConnId': next_first_frame_conn_id,
        'nextLastFrameConnId': 1,
        'nextVideoConnId': 1,
        'nextReferenceConnId': 1,
        'nextAudioConnId': 1,
        'nextScriptId': 2 if script_node_id is not None else 1,
        'groups': [],
        'nextGroupId': 1,
        'nodes': nodes,
        'connections': connections,
        'imageConnections': [],
        'firstFrameConnections': first_frame_connections,
        'lastFrameConnections': [],
        'videoConnections': [],
        'referenceConnections': [],
        'audioConnections': [],
        'timeline': {
            'clips': [],
            'audioClips': [],
            'pillars': pillars,
            'nextClipId': 1,
            'nextAudioClipId': 1,
        },
        'style': {
            'name': storyboard.style or '',
            'referenceImageUrl': storyboard.style_reference_image or '',
        },
    }


def _safe_duration(value, default: float = 5.0) -> float:
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return default
    return duration if duration > 0 else default


def _load_world_characters(world_id) -> Dict[int, str]:
    """世界角色 db id → 名称映射（台词/角色描述解析用）。"""
    characters: Dict[int, str] = {}
    if not world_id:
        return characters
    result = CharacterModel.list_by_world(world_id, page=1, page_size=500) or {}
    for c in result.get('data') or []:
        cid = _resolve_int(c.get('id'))
        if cid is not None and c.get('name'):
            characters[cid] = str(c.get('name'))
    return characters


def _convert_storyboard_to_workflow(
    storyboard,
    user_id: int,
    grid_size: Any = None,
    max_group_duration: Any = None,
) -> Dict:
    """同步转换主体（运行在线程池）：构建画布 JSON、创建画布并回写关联。

    以 storyboard 行锁串行化同一故事板的并发转换：锁内复查 workflow_id 关联
    （画布存在 → 直接返回；画布被删 → 锁内重建回写，悬空引用就此收敛），
    避免并发请求为同一故事板创建出多个画布。
    """
    with transaction() as conn:
        row = execute_query_in_transaction(
            conn,
            "SELECT workflow_id FROM storyboard WHERE id = %s FOR UPDATE",
            (storyboard.id,),
            fetch_one=True,
        )
        linked_id = _resolve_int((row or {}).get('workflow_id'))
        if linked_id:
            linked = VideoWorkflowModel.get_by_id(linked_id)
            if linked and (not Edition.is_space_isolated() or linked.user_id == user_id):
                return {'workflow_id': linked.id, 'created': False}
            # 悬空引用（画布已删除）：继续走重建，最后回写覆盖

        scenes = StoryboardSceneModel.list_by_storyboard(storyboard.id)
        if not scenes:
            raise StoryboardConversionError('故事板上没有可转换的分镜，请先生成分镜')
        for scene in scenes:
            scene['dialogues'] = StoryboardDialogueModel.list_by_scene(scene['id'])

        script = None
        if storyboard.script_id:
            script = ScriptModel.get_by_id(storyboard.script_id)
        characters = _load_world_characters(storyboard.world_id)

        # 全量资产（首帧候选/视频）分组：转换后画布可切换候选，不再是
        # "只有选中的那一个"；选中标记由场景 selected_*_id 字段携带
        scene_assets: Dict[int, Dict[str, List[Dict]]] = {}
        for asset in StoryboardSceneAssetModel.list_storyboard_assets(storyboard.id):
            scene_assets.setdefault(asset.get('scene_id'), {}).setdefault(asset.get('asset_type'), []).append(asset)

        workflow_data = _build_workflow_data_from_storyboard(
            storyboard, scenes, characters, script, scene_assets,
            grid_size=grid_size, max_group_duration=max_group_duration,
        )
        workflow_id = VideoWorkflowModel.create(
            name=f"{storyboard.title or '故事板'}画布",
            user_id=user_id,
            description='由故事板转换生成',
            workflow_data=workflow_data,
            style=storyboard.style,
            style_reference_image=storyboard.style_reference_image,
            default_world_id=storyboard.world_id,
            workflow_ratio=storyboard.workflow_ratio,
        )
        execute_update_in_transaction(
            conn,
            "UPDATE storyboard SET workflow_id = %s WHERE id = %s",
            (workflow_id, storyboard.id),
        )
    return {'workflow_id': workflow_id, 'created': True}


@router.post('/{storyboard_id:int}/to-workflow')
@require_permission("video_workflow:create")
async def storyboard_to_workflow(
    request: Request,
    storyboard_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """故事板 → 工作流画布（一次性：已关联画布时直接返回，不覆盖画布内容）。"""
    user_id, auth_error = _resolve_login_user_id(request, user_id)
    if auth_error is not None:
        return auth_error
    storyboard = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not storyboard:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})
    ensure_resource_access(storyboard, user_id, Action.EDIT, "故事板")

    try:
        body = await request.json()
    except ValueError:
        body = {}
    requested_grid_size = body.get('grid_size') if isinstance(body, dict) else None
    if requested_grid_size is not None:
        try:
            requested_grid_size = int(requested_grid_size)
        except (TypeError, ValueError):
            return JSONResponse(
                status_code=400,
                content={'error': f"grid_size 仅支持 {list(GridConfig.VALID_SIZES)}"},
            )
        if requested_grid_size not in GridConfig.VALID_SIZES:
            return JSONResponse(
                status_code=400,
                content={'error': f"grid_size 仅支持 {list(GridConfig.VALID_SIZES)}"},
            )
    requested_group_duration = body.get('max_group_duration') if isinstance(body, dict) else None
    if requested_group_duration is not None:
        try:
            requested_group_duration = float(requested_group_duration)
        except (TypeError, ValueError):
            requested_group_duration = 0.0
        if not math.isfinite(requested_group_duration) or requested_group_duration <= 0:
            return JSONResponse(
                status_code=400,
                content={'error': 'max_group_duration 必须为正数'},
            )

    # 已关联画布 → 直接返回该画布（不覆盖画布内容），并附带增量同步资产包：
    # 由画布前端在 loadWorkflow 后合并（画布保存是前端整体覆盖写，后端直写
    # 会被下一次 autoSave 静默回滚——见 docs/storyboard/storyboard_workflow_conversion.md）
    linked_workflow_id = _resolve_int(storyboard.workflow_id)
    if linked_workflow_id:
        linked = await asyncio.to_thread(VideoWorkflowModel.get_by_id, linked_workflow_id)
        if linked and (not Edition.is_space_isolated() or linked.user_id == user_id):
            sync_assets = await asyncio.to_thread(_build_sync_asset_payload, storyboard)
            return JSONResponse({
                'success': True,
                'workflow_id': linked.id,
                'created': False,
                'sync_assets': sync_assets,
            })

    try:
        result = await asyncio.to_thread(
            _convert_storyboard_to_workflow, storyboard, user_id,
            requested_grid_size, requested_group_duration,
        )
    except StoryboardConversionError as e:
        return JSONResponse(status_code=e.status_code, content={'error': e.message})
    except Exception as e:
        logger.error(f"[storyboard-conversion] to-workflow {storyboard_id} failed: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={'error': f'转换失败: {str(e)}'})

    return JSONResponse({'success': True, **result})
