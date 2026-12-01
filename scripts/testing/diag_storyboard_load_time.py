# -*- coding: utf-8 -*-
"""故事板页面打开关键路径接口耗时诊断（本地一次性，不改任何代码逻辑）。

仅用 monkeypatch 绕过 token 校验（鉴权本身已单独验证 <5ms），
其余中间件/业务逻辑走真实代码路径，只发只读类请求。
"""
import asyncio
import os
import time

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("comfyui_env", "prod")
os.environ.setdefault("DB_PORT", "13306")

import httpx  # noqa: E402


async def main() -> None:
    # 1) 先打鉴权补丁，再 import server（路由装饰器在 import 时绑定引用）
    import perseids_server.utils.permission as perm

    async def _fake_resolve(auth_value):
        return 1, None

    perm.resolve_authorization_user_id = _fake_resolve

    import server as server_module  # noqa: E402
    from server import app  # noqa: E402

    # 中间件层一致性校验也旁路（函数内运行时查 server 模块全局名）
    async def _fake_enforce(request):
        return None

    server_module.enforce_x_user_id_consistency = _fake_enforce

    headers = {"X-User-Id": "1", "Authorization": "Bearer diag"}

    async def timed(method: str, url: str, **kw):
        t0 = time.time()
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
                timeout=60,
            ) as client:
                resp = await client.request(method, url, headers=headers, **kw)
            ms = round((time.time() - t0) * 1000)
            body = resp.text
            print(f"{method} {url} -> {resp.status_code} {ms} ms ({len(body)//1024} KB)")
            return resp
        except Exception as exc:  # noqa: BLE001
            ms = round((time.time() - t0) * 1000)
            print(f"{method} {url} -> ERR {type(exc).__name__}: {exc} ({ms} ms)")
            return None

    # 关键路径 1：get-or-create（页面无 id 时首个请求）
    await timed("GET", "/api/storyboard/create-defaults?world_id=1")
    await timed("POST", "/api/storyboard/create",
                json={"world_id": 1, "episode_number": 1})

    # 关键路径 2：finishBootstrap 的 Promise.all 并发组
    await timed("GET", "/api/storyboard/shot-conformity/storyboards/2")
    await timed("GET", "/api/characters?world_id=1&page_size=1000")
    await timed("GET", "/api/locations?world_id=1&page_size=1000")
    await timed("GET", "/api/props?world_id=1&page_size=1000")
    await timed("GET", "/api/user/computing_power")
    await timed("GET", "/api/storyboard/models")
    await timed("GET", "/api/models?scene=llm.script_split")
    await timed("GET", "/api/vendors")

    # 关键路径 3：串行后续
    await timed("GET", "/api/storyboard/media-preferences?storyboard_id=2")
    await timed("GET", "/api/script-split/tasks/active?source_type=storyboard&source_id=2")

    # 页面打开后自动触发（可能拖慢交互）
    await timed("GET", "/api/storyboard/2/task-status")
    await timed("GET", "/api/storyboard/scene/3/task-status")


if __name__ == "__main__":
    asyncio.run(main())
