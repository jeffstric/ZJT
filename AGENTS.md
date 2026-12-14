0. 请说中文
1. 所有的web调用的接口（非定时脚本任务），内部使用的函数 都必须是非阻塞函数，不允许阻塞其他接口访问。禁止在异步函数中调用同步函数，例如request库，会阻塞整个事件循环（Event Loop），导致异步特性失效
2. 功能相关的改动后，请你同步 docs 目录下的文档
3. video_workflow.html 中，需要将css以及js等相关代码，尽量独立成文件，降低token消耗。
4. 涉及到video_workflow.html 工作流相关改动时，注意工作流有重新加载功能，新建的节点需要考虑重新加载后复原。
5. 后端代码中所有的常量都位于 config/constant.py 和 config/unified_config.py 中，请你注意参考，必要时新增。
6. 系统需要兼容windows\linux\macos 三种系统，注意路径以及字符集编码问题。
7. 新建表或者修改表结构,请你同步更新下 alembic/versions, 新建迁移脚本，并更新对应model目录下的具体模型文件末尾sql内容。迁移脚本一律用 `python scripts/new_migration.py <描述>` 脚手架生成，命名必须为 `no_<N>_<YYYYMMDD>_<描述>.py`（存量 dated 文件为历史豁免，禁止新增 dated 格式）。
8. 数据库表名类似 user_token, 常见字段 create_at, update_at
9. 【超时红线·进程池/线程池】所有 `concurrent.futures.Future.result()` 调用必须显式指定 `timeout=` 参数，禁止无超时等待；任何 `ProcessPoolExecutor` / `ThreadPoolExecutor` 提交后必须在 future 层包超时保护（超时常量统一在 `config/constant.py` 维护）。违例由 CI `scripts/lint_blocking_calls.py` R4 拦截。
10. 【超时红线·同步包装异步】用 `ThreadPoolExecutor.submit(asyncio.run, coro)` 跨事件循环包装时，**禁止用 `with ThreadPoolExecutor()` 上下文管理器**（with 退出会触发 `shutdown(wait=True)`，使 `.result(timeout=)` 假超时；调用线程仍卡死）。必须用模块级长寿 executor。`asyncio.wait_for(coro, timeout=)` 包装时，被包装 coroutine 必须用 `try/finally` 清理临时文件/资源。违例由 CI R6 拦截。
11. 【作用域红线·函数内 import】禁止在函数体内 `import` 该函数更早就会引用的名字（尤其 `asyncio`）。Python 会把该名字变成整个函数的局部变量，import 之前的引用触发 `UnboundLocalError`；若再写在 `except asyncio.Xxx:` 里，异常求值会遮蔽原始错误，被 `gather(return_exceptions=True)` 静默吞掉。import 一律放模块顶部。违例由 CI `scripts/lint_blocking_calls.py` R7 拦截。
12. 【迁移红线·no_xxx 单头】新增迁移脚本必须是 `no_<N>_<YYYYMMDD>_<描述>.py` 形式（用 `scripts/new_migration.py` 生成），N 不得重复，且必须挂在当前迁移图唯一 head 上（任何时候只允许 1 个 head，多头会导致启动时 `alembic upgrade head` 整体报错）。违例由 CI `scripts/lint_migration_names.py` M1/M2/M3 拦截。禁止对存量库执行 `alembic stamp`（只写版本号不执行迁移，数据迁移会静默丢失）。
13. 【接口红线·鸭子类型签名一致】`execute_tool` 是鸭子类型接口（`ExpertAgent.tool_executor` 运行期可能是 `ToolExecutor` 或 services/ 下故事板包装器，无共同基类）。给任一 `.execute_tool()` 调用点新增关键字参数时，必须同步更新所有定义 `execute_tool` 的实现者（含测试 fake），否则运行期才抛 `TypeError: unexpected keyword argument`（事故参见修复提交 f2f5074b）。违例由 CI `scripts/lint_tool_executor_signature.py` T1 拦截；新鸭子接口可加入该脚本顶部 `INTERFACE_METHODS` 清单。
14. 【前端安全红线·不可信内容渲染与凭据】LLM 输出/用户输入/历史消息等不可信文本渲染为 HTML 时，必须走 `window.secureRenderMarkdown`（或 parse 后立即 `window.secureSanitize`，见 web/js/security.js）；HTML 转义统一用 `web/js/escape.js` 的 `window.escapeHtml`/`window.escapeHtmlAttr`，禁止新增本地副本；禁止把 `auth_token` 拼进 URL（query 会经 Referer/浏览器历史/服务端日志泄漏），认证一律走 Authorization 头（浏览器 cookie 会话由服务端中间件自动翻译）。违例由 CI `scripts/lint_frontend_xss.py` X1/X2/X3/X4 拦截（见 docs/security/xss_stored_chain_fix_plan.md）。

15. 【资产红线·参考图字段所有权】`location/character.reference_images` 是混合所有权容器：无 `source` 的条目归草稿（文件仓）所有，带系统 `source`（见 `config/reference_images_constants.py`）的条目归运行时（DB）所有。任何"文件仓→DB / DB→文件仓"的桥接写入必须走 `services/reference_images_merge.py` 的条目级合并，禁止整字段直传；给 `LocationModel.update` / `CharacterModel.update` / `*.create_or_update` 传 `reference_images=` 的新调用点必须登记 allowlist。违例由 CI `scripts/lint_reference_images_overwrite.py` 拦截。
