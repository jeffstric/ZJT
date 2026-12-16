# -*- coding: utf-8 -*-
"""模块自带的 HTTP 路由（相对前缀 /shot-conformity）。

挂进故事板主路由（前缀 /api/storyboard）后，完整路径是
/api/storyboard/shot-conformity/*——所以这里只写相对前缀：路由自带完整前缀再被
include 会拼成 /api/storyboard/api/storyboard/...（首轮测试抓出）。需要单独挂到
app 上时写 app.include_router(build_shot_conformity_router(...), prefix="/api/storyboard")。

模块不 import api.storyboard（避免循环依赖、保持可整体搬走）：分镜访问校验
由挂载方在 build_shot_conformity_router(...) 时注入（ensure_scene_access），
其余权限装饰器/用户解析用全站公共工具。全部接口 async；同步的库查询与 LLM
审查链一律 to_thread，并且每个 await 都直接包 asyncio.wait_for——任何一步
超时都不会拖住事件循环上的其它请求（AGENTS.md #1，lint_blocking_calls R5）。

挂载方是 api/storyboard.py 的 mount_shot_conformity_router（由 server.py 在
enterprise 加载之后触发），须在商业 Provider 注册之后、直接挂到 app：
    app.include_router(build_shot_conformity_router(
        ensure_scene_access=_ensure_scene_access), prefix="/api/storyboard")
构建路由不过许可证门（注册期不依赖授权状态）；四个端点逐请求过商业授权门
（_commercial_license_required），许可证未激活 / 运行中失效一律 403。
"""
import asyncio
import logging
from functools import wraps
from typing import Any, Awaitable, Callable, Optional, Tuple

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from perseids_server.utils.auth_identity import get_auth_user_id
from perseids_server.utils.permission import require_permission

from config.constant import Action, COMMERCIAL_LICENSE_REQUIRED
from enterprise.services.license import runtime as license_runtime
from enterprise.services.license.errors import LicenseAccessDenied
from .constants import ShotConformityConstants as _C
from model.storyboard import StoryboardModel
from .service import (
    get_generation_inputs,
    get_shot_conformity,
    list_storyboard_conformity,
    review_shot_conformity,
)
from utils.resource_access import ensure_resource_access, get_user_id_from_header

logger = logging.getLogger(__name__)

EnsureSceneAccess = Callable[[int, int, str], Awaitable[Tuple[Any, Any]]]


def _timeout_response() -> JSONResponse:
    return JSONResponse(status_code=503, content={'success': False, 'error': '读取超时，请稍后重试'})


def _license_denied_response() -> Optional[JSONResponse]:
    """逐请求商业授权门（fail-closed）。运行期按模块属性解析 require_commercial_license，
    与 Provider 的授权校验同一入口（测试可整体打桩）。"""
    try:
        license_runtime.require_commercial_license()
    except LicenseAccessDenied as exc:
        # 与主仓 3D 商业路由的能力门同形态（success/error/code 平铺）：
        # 前端 readJson 直接取 error 作提示文案。
        return JSONResponse(
            status_code=403,
            content={
                'success': False,
                'error': str(exc) or '商业版许可证不可用',
                'code': COMMERCIAL_LICENSE_REQUIRED,
            },
        )
    return None


def _commercial_license_required(func):
    """端点的逐请求商业授权门：置于 require_permission 内层（先登录校验 401，
    再判授权 403）。路由注册期挂载、不依赖当时的许可证状态，授权必须每个
    请求重判，否则许可证运行中失效后审查接口仍会放行。"""
    @wraps(func)
    async def wrapper(*args, **kwargs):
        denied = _license_denied_response()
        if denied is not None:
            return denied
        return await func(*args, **kwargs)

    return wrapper


def _resolve_uid(request: Request, claimed_user_id: Optional[int]) -> int:
    """接口用户解析：require_permission 已从 Authorization（或 ?auth_token=）解析并
    注入 request.state.user_id，优先用它——纯 Bearer 的 agent/HTTP 调用不再要求
    X-User-Id 头（2026-11-28 验收发现：agent 只带 Authorization 时这里 400 卡死
    轮询）。X-User-Id 仅作装饰器未注入时的兜底（理论上到不了）。"""
    uid = get_auth_user_id(request)
    if uid in (None, ""):
        return get_user_id_from_header(claimed_user_id)
    return int(uid)


def build_shot_conformity_router(*, ensure_scene_access: EnsureSceneAccess) -> APIRouter:
    """构建模块路由（相对前缀）。ensure_scene_access 由挂载方注入（见模块说明）。"""
    router = APIRouter(prefix="/shot-conformity", tags=["storyboard-shot-conformity"])

    # 注意：每个处理函数都必须声明 request: Request——权限装饰器靠它在参数里找到
    # Request 对象，找不到会直接 500（与 api/storyboard.py 现有接口的写法一致）。

    @router.get('/storyboards/{storyboard_id:int}')
    @require_permission("storyboard:view")
    @_commercial_license_required
    async def get_storyboard_reports(
        request: Request,
        storyboard_id: int,
        user_id: Optional[int] = Header(None, alias="X-User-Id"),
    ):
        """全故事板每镜「当前选中首帧」的审查结论摘要（分镜卡徽标用，不调模型）。"""
        uid = _resolve_uid(request, user_id)
        try:
            sb = await asyncio.wait_for(
                asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id), timeout=_C.READ_TIMEOUT,
            )
            if not sb:
                return JSONResponse(status_code=404, content={'success': False, 'error': '故事板不存在'})
            ensure_resource_access(sb, uid, Action.VIEW, "故事板")
            items = await asyncio.wait_for(
                asyncio.to_thread(list_storyboard_conformity, storyboard_id), timeout=_C.READ_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return _timeout_response()
        return JSONResponse({'success': True, 'items': items})

    @router.get('/scenes/{scene_id:int}')
    @require_permission("storyboard:view")
    @_commercial_license_required
    async def get_scene_report(
        request: Request,
        scene_id: int,
        asset_id: Optional[int] = None,
        user_id: Optional[int] = Header(None, alias="X-User-Id"),
    ):
        """某镜（默认当前选中首帧）的审查结论详情；不调模型。"""
        uid = _resolve_uid(request, user_id)
        try:
            _scene, err = await asyncio.wait_for(
                ensure_scene_access(scene_id, uid, Action.VIEW), timeout=_C.READ_TIMEOUT,
            )
            if err:
                return err
            result = await asyncio.wait_for(
                asyncio.to_thread(get_shot_conformity, scene_id, asset_id), timeout=_C.READ_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return _timeout_response()
        return JSONResponse({'success': True, **result})

    @router.get('/scenes/{scene_id:int}/inputs')
    @require_permission("storyboard:view")
    @_commercial_license_required
    async def get_scene_generation_inputs(
        request: Request,
        scene_id: int,
        asset_id: Optional[int] = None,
        user_id: Optional[int] = Header(None, alias="X-User-Id"),
    ):
        """某镜「成图 vs 3D 空间」对比 + 生成输入（徽标点击弹窗的数据源；不调模型）。

        成图与 3D 参考图与审查同源；生成输入（最终提示词/实际传入参考图）读
        ai_tools 行。无生成任务（上传图）时 generation.source=uploaded。
        """
        uid = _resolve_uid(request, user_id)
        try:
            _scene, err = await asyncio.wait_for(
                ensure_scene_access(scene_id, uid, Action.VIEW), timeout=_C.READ_TIMEOUT,
            )
            if err:
                return err
            result = await asyncio.wait_for(
                asyncio.to_thread(get_generation_inputs, scene_id, asset_id),
                timeout=_C.READ_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return _timeout_response()
        return JSONResponse({'success': True, **result})

    @router.post('/scenes/{scene_id:int}/review')
    @require_permission("storyboard:update")
    @_commercial_license_required
    async def review_scene(
        request: Request,
        scene_id: int,
        user_id: Optional[int] = Header(None, alias="X-User-Id"),
    ):
        """发起审查并等待结论（消耗一次视觉模型调用）。Body: {asset_id?, force?}"""
        uid = _resolve_uid(request, user_id)
        try:
            _scene, err = await asyncio.wait_for(
                ensure_scene_access(scene_id, uid, Action.EDIT), timeout=_C.READ_TIMEOUT,
            )
            if err:
                return err
        except asyncio.TimeoutError:
            return _timeout_response()
        # 请求体容错：空请求体 / 非 JSON / 非对象 / 读取超时一律当空参数
        try:
            data = await asyncio.wait_for(request.json(), timeout=_C.READ_TIMEOUT)
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    review_shot_conformity,
                    scene_id,
                    data.get('asset_id'),
                    trigger="manual",
                    force=bool(data.get('force')),
                ),
                timeout=_C.TOTAL_TIMEOUT + 60,
            )
        except asyncio.TimeoutError:
            # 只是等待超时：后台线程仍在跑并会落库，前端继续轮询结果即可
            return JSONResponse({
                'success': False, 'pending': True, 'error': '审查仍在进行，请稍后刷新查看',
            })
        return JSONResponse({'success': True, 'report': result})

    return router
