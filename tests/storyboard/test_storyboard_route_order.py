from pathlib import Path
import sys

from fastapi import APIRouter, FastAPI
from starlette.routing import Match

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import api.storyboard as api_storyboard
from api.storyboard import router
from services.storyboard_spatial import provider as spatial_provider_module


def test_storyboard_models_route_is_not_captured_by_storyboard_id_route():
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/storyboard/models",
        "root_path": "",
        "path_params": {},
    }

    matches = [
        (route, child_scope)
        for route in router.routes
        for match, child_scope in [route.matches(scope)]
        if match == Match.FULL
    ]

    assert matches
    route, child_scope = matches[0]
    assert route.name == "get_storyboard_models"
    assert child_scope.get("path_params") == {}


_CONFORMITY_PREFIX = "/api/storyboard/shot-conformity/"
_REVIEW_ROUTE_PATH = _CONFORMITY_PREFIX + "scenes/{scene_id:int}/review"


def test_shot_conformity_review_route_mounts_only_after_provider_registration(monkeypatch):
    """审查路由不在 api.storyboard 导入期挂载，由 server.py 在商业 Provider 注册
    之后显式挂到 app（2026-12-06 事故回归，两层）。

    第一层（时机）：生产顺序是先 import api.storyboard、后 enterprise_loader.load(app)
    注册 Provider。挂载写在模块顶层时导入期 Provider 必为空，整组路由被当成社区版
    永久跳过——POST review 405（落空到 SPA 兜底的 GET 路由）、GET 404，而
    /api/edition 能力位为 true。

    第二层（目标）：主路由早已被 include 进 app，而 include_router 是逐条复制——
    事后追加到主 router 上的路由进不了 app 的路由表。

    这里用协议形状的桩 Provider 按 server.py 的同一顺序搭 app，不依赖商业包。
    """
    monkeypatch.setattr(spatial_provider_module, "_provider", None)
    review_scope = {
        "type": "http",
        "method": "POST",
        "path": _CONFORMITY_PREFIX + "scenes/2816/review",
        "root_path": "",
        "path_params": {},
    }

    # server.py:694 —— 先 include 故事板主路由（逐条复制进 app）
    app = FastAPI()
    app.include_router(router)

    def review_full_matches():
        return [
            route for route in app.routes
            for match in [route.matches(review_scope)[0]] if match is Match.FULL
        ]

    # Provider 未注册（社区版）：不挂载，POST 无路由可接
    assert api_storyboard.mount_shot_conformity_router(app) is False
    assert review_full_matches() == []

    class _ReviewRouterProvider:
        def build_shot_conformity_router(self, *, ensure_scene_access):
            sub = APIRouter(prefix="/shot-conformity")

            @sub.post("/scenes/{scene_id:int}/review")
            async def review(scene_id: int):
                return {"scene_id": scene_id}

            return sub

    monkeypatch.setattr(spatial_provider_module, "_provider", _ReviewRouterProvider())
    assert api_storyboard.mount_shot_conformity_router(app) is True
    assert [r.path for r in review_full_matches()] == [_REVIEW_ROUTE_PATH]

    # 幂等（按 app）：重复调用不重复注册
    mounted = len(app.routes)
    assert api_storyboard.mount_shot_conformity_router(app) is True
    assert len(app.routes) == mounted
