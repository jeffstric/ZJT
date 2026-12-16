# -*- coding: utf-8 -*-
"""成图审查路由在真实 server 流程里的挂载（2026-12-06 事故回归，端到端）。

主仓 tests/ 的夹具把配置打桩成社区版（edition.mode=community），那里 import
server 只能验证「社区版不挂载」。本用例在子进程里按**真实配置** import server
——与 gunicorn worker 导入时走同一段 server.py：先 include 故事板主路由（逐条
复制），再 enterprise_loader.load(app) 注册商业 Provider，最后把审查路由挂到
app。全程不打桩许可证：许可证未激活时挂载也必须成功，请求在授权门被 403。

事故修复的第一版只在手工复刻顺序的脚本里验证过（先挂载、后 include 主路由），
漏掉了真实 server.py 的相反顺序，线上仍然 405；单元测试同样全绿。所以这条
流程必须对真实 app 断言。
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
# import server 在冷启动的开发机上约 10s，留足余量；超时即失败，不无限等
_SERVER_IMPORT_TIMEOUT_SECONDS = 180

_SCRIPT = r'''
import json
import os
import sys

import server
from starlette.routing import Match
from utils.enterprise_loader import enterprise_loader


def finish(code, payload):
    sys.stdout.write("\n@@RESULT@@" + json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    os._exit(code)


if not enterprise_loader.loaded:
    finish(3, {"reason": "enterprise 未加载（edition.mode 非 enterprise 或版本校验未过）"})

SPA = "/{full_path:path}"
PREFIX = "/api/storyboard/shot-conformity/"
# (方法, 真实路径, 期望匹配到的路由模板)
ENDPOINTS = [
    ("GET", PREFIX + "storyboards/134", PREFIX + "storyboards/{storyboard_id:int}"),
    ("GET", PREFIX + "scenes/2816", PREFIX + "scenes/{scene_id:int}"),
    ("GET", PREFIX + "scenes/2816/inputs", PREFIX + "scenes/{scene_id:int}/inputs"),
    ("POST", PREFIX + "scenes/2816/review", PREFIX + "scenes/{scene_id:int}/review"),
]


def matched(method, path):
    scope = {"type": "http", "method": method, "root_path": "", "path_params": {}, "path": path}
    return [
        route.path for route in server.app.routes
        for match in [route.matches(scope)[0]] if match is Match.FULL
    ]


problems, report = [], {}
for method, path, template in ENDPOINTS:
    hits = [p for p in matched(method, path) if p != SPA]   # 排除 SPA 兜底
    report["route " + method + " " + path] = hits
    if hits != [template]:
        problems.append("%s %s 应匹配 %s，实际 %s" % (method, path, template, hits))

from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import perseids_server.utils.permission as permission_mod


async def fake_resolve(auth_value):
    # 只打桩登录解析；许可证用进程内真实状态（lifespan 未跑，runtime 未启动）
    if not auth_value:
        return None, JSONResponse(status_code=401, content={"detail": "未登录"})
    return 7, None


permission_mod.resolve_authorization_user_id = fake_resolve
client = TestClient(server.app)

for method, path, _template in ENDPOINTS:
    status = client.request(method, path, json={} if method == "POST" else None).status_code
    report["http %s %s (anonymous)" % (method, path)] = status
    if status != 401:            # 修复前：POST 405 / GET 404
        problems.append("%s %s 未登录应 401，实际 %s" % (method, path, status))

headers = {"Authorization": "Bearer short-lived-token"}
response = client.request("POST", PREFIX + "scenes/2816/review", json={}, headers=headers)
report["http POST review (logged in)"] = [response.status_code, response.json()]
if response.status_code != 403 or response.json().get("code") != "COMMERCIAL_LICENSE_REQUIRED":
    problems.append("已登录但许可证未激活应 403 COMMERCIAL_LICENSE_REQUIRED，实际 %s %s"
                    % (response.status_code, response.text[:200]))

finish(1 if problems else 0, {"problems": problems, "report": report})
'''


@pytest.mark.integration
def test_real_server_mounts_review_routes_after_enterprise_load():
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=str(_PROJECT_ROOT), capture_output=True, text=True,
        timeout=_SERVER_IMPORT_TIMEOUT_SECONDS,
    )
    line = next(
        (ln for ln in reversed(proc.stdout.splitlines()) if ln.startswith("@@RESULT@@")),
        None,
    )
    if proc.returncode == 3 and line:
        pytest.skip(json.loads(line[len("@@RESULT@@"):])["reason"])
    assert line is not None, "子进程未产出结果\nstdout 尾部:\n%s\nstderr 尾部:\n%s" % (
        proc.stdout[-1500:], proc.stderr[-3000:],
    )
    payload = json.loads(line[len("@@RESULT@@"):])
    assert proc.returncode == 0, "真实 server 流程断言失败:\n%s\n报告: %s\nstderr 尾部:\n%s" % (
        "\n".join(payload["problems"]), json.dumps(payload["report"], ensure_ascii=False, indent=2),
        proc.stderr[-3000:],
    )
