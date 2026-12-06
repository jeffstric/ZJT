"""成图审查路由（/api/storyboard/shot-conformity/*）的挂载（2026-12-06 事故回归）。

本文件直接 import server，对生产同一个 app 的路由表断言，不手工复刻挂载顺序。
事故修复的第一版只在手工复刻的脚本里验证过（先挂载、后 include 主路由），漏掉了
真实 server.py 的相反顺序，线上仍然 405。

守护两层（见 api.storyboard.mount_shot_conformity_router）：

1. 时机：挂载不在 api/storyboard.py 模块顶层——该模块先于商业 Provider 注册被
   导入，导入期挂载等于把整组路由永久当成社区版跳过；
2. 目标：挂载直接挂到 app——server.py 更早已 app.include_router(主路由)，那是
   逐条复制，事后追加到主 router 上的路由进不了 app 的路由表。

主仓测试夹具把配置打桩成社区版（tests/conftest.py：edition.mode=community），
所以这里守护的是社区分支：真实 server.app 上一条审查路由都不挂。商业分支
（enterprise 加载成功后挂上）由商业仓的同名流程测试覆盖——它在子进程里按真实
配置 import server（enterprise/tests/services/test_shot_conformity_server_mount.py）。
"""
import server
from utils.enterprise_loader import enterprise_loader

_SPA_FALLBACK = "/{full_path:path}"
_REVIEW = ("POST", "/api/storyboard/shot-conformity/scenes/2816/review")
_READS = (
    ("GET", "/api/storyboard/shot-conformity/storyboards/134"),
    ("GET", "/api/storyboard/shot-conformity/scenes/2816"),
    ("GET", "/api/storyboard/shot-conformity/scenes/2816/inputs"),
)


def _full_match_paths(method, path):
    from starlette.routing import Match

    scope = {
        "type": "http", "method": method, "root_path": "",
        "path_params": {}, "path": path,
    }
    return [
        route.path for route in server.app.routes
        for match in [route.matches(scope)[0]] if match is Match.FULL
    ]


def test_community_server_does_not_mount_review_routes():
    """社区版（商业包未加载）：审查路由不挂载，行为与修复前一致——POST 无路由
    可接（线上表现为落空到 SPA 兜底后的 405），GET 只落到 SPA 兜底（它内部把
    api/ 前缀转成 404）。"""
    assert enterprise_loader.loaded is False

    for method, path in (_REVIEW, *_READS):
        matched = [p for p in _full_match_paths(method, path) if p != _SPA_FALLBACK]
        assert matched == [], f"{method} {path} 不应挂载，却匹配到 {matched}"
        assert _full_match_paths(method, path) in ([], [_SPA_FALLBACK])
    assert getattr(server.app.state, "shot_conformity_mounted", False) is False
