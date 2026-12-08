# 剧本智能体：视频上传与剧本改写

## 功能入口

`/script-writer` 提供两种改写方式：

- **视频改写剧本**：点击欢迎区“视频改写剧本”或输入框左侧上传按钮，选择 MP4 / MOV / WebM / AVI / MKV。上传成功后可直接发送，也可补充“改成悬疑风格”“压缩到 1 分钟”等要求。
- **改写已有剧本**：点击“改写已有剧本”，或在对话中说明要改写的剧本和要求。智能体新增 `sop-rewrite-script`，负责读取原稿、调用 `story-writer` 改写、确认、合规检查和资产同步。

视频上传后显示本地预览、文件名和上传状态，可移除重选。上传未完成时不能发送；提取失败时保留附件，便于修改要求后重试。提取成功但后续任务创建失败时，重试会复用提取稿，不重复执行关键帧、ASR 和视觉模型调用；未成功发送的用户气泡会撤回，原要求恢复至输入框。上传按钮的悬浮提示由 `refreshTranslations()` 更新，说明按钮用途、支持格式、15 分钟上限及“提取画面与对白后改写”的处理方式；翻译缺失时回退中文，不会把 i18n 键名展示给用户。发送失败提示包含具体错误原因，状态栏恢复为“就绪”。

## 完整链路

```text
本地视频
  → POST /api/upload-agent-video（purpose=script_extract）
  → POST /api/session/{session_id}/video-script-extract
  → 关键帧 + 镜头切换 + 运动信号 + 音轨 ASR
  → 多模态 VL 生成视频提取稿
  → GET /api/video-script-extract/status/{task_id} 轮询结果
  → 提取稿 + 用户改写要求
  → POST /api/session/{session_id}/task（同时携带 video_urls）
  → sop-rewrite-script → story-writer 保存改写版本
```

提取阶段复用 `services/video_script_extract_service.py`，不把视频 URL 直接当成“模型已经看懂视频”。提取稿放入 `[视频剧本提取结果]` 区块，编排器据此优先路由到 `sop-rewrite-script`。

## 前端等待与超时守卫

提取（关键帧 → ASR → VL 生成）是分钟级等待，与发送消息共用的发送链路里有两层独立的超时语义：

| 守卫 | 覆盖阶段 | 上限 | 行为 |
| --- | --- | --- | --- |
| 5 分钟 AbortController（`script_writer.js`） | 仅「任务创建请求 + SSE 首包」，在视频提取完成**之后**才启动 | 300s | abort 在途请求 → catch 统一收尾（撤回气泡、恢复草稿、解锁发送） |
| 提取轮询上限（`script_writer_video.js`） | 提取任务状态轮询 | 600 次 × 3s = 30 分钟 | 超限报“视频理解超时”，附件保留便于重试 |

两个上限的数值都没有随修复调整，调整的只有 5 分钟守卫的启动时刻；纯文字消息的守卫仍从发送起算。提取成功后提取稿缓存在附件上，后续任务创建失败时重试不会重复提取。

历史上 5 分钟守卫在提取阶段之前就启动：2 分钟视频的提取普遍超过 5 分钟（实测 9 分 26 秒，其中视觉模型生成约 8 分 43 秒），守卫先报「请求超时」并 abort 尚未发出的任务请求，但既不重置 `isProcessing` 也不解锁发送按钮——后端继续跑，前端就此锁死，提取完成后创建改写任务的请求也因 controller 已中断而立即失败（2026-12-08 事故）。现已把守卫移到提取完成之后。

轮询容错与终态：

| 状态查询结果 | 处理 |
| --- | --- |
| 网络中断、瞬时 5xx、单次请求超时（20s） | 按瞬时失败处理，连续 5 次才报「视频理解进度查询失败」；最坏约 115s 报错 |
| 401 登录过期 / 账号不一致 | 立即终止并交给页面统一的 `checkTokenExpired`（自动续期刷新页面或跳登录页），发送链路只复位状态，不叠加报错 |
| 其余 403、404（任务记录已消失） | 立即失败并透出原因；404 提示「提取任务已失效」 |

取消与进度：等待中点附件的「×」会立即停止等待（`clear()` 自增 `waitToken`，进行中的轮询发现令牌变化即抛出 `cancelled`），发送链路按「未发送」收尾——撤回气泡、恢复草稿、解锁发送、不弹错误，也不会创建改写任务。后端没有取消接口，已创建的提取任务会跑完，但结果不被使用。状态栏在阶段文案后显示「已等待 mm:ss」，让用户看得出前端仍在等待。

未覆盖的场景（已知限制）：刷新页面或关闭标签页会丢失内存中的附件和等待，后端提取照常跑完；此时重新上传同一视频发送，会命中单飞锁（409「已有剧本提取任务进行中」），或等前一个任务结束后重新提取一遍（视觉模型重复计费）。只有同一页面内轮询看到提取成功，提取稿才缓存在附件上。

## 与营销智能体的链路隔离

`POST /api/session/{session_id}/task` 同时服务剧本智能体（`session_type=1`）与营销智能体（`session_type=2`）。剧本智能体**不支持视频生成**：`pm_agent.allowed_expert_types` 仅含 `script`，可达专家的 `allowed_tools` 里没有任何视频工具（`generate_text_to_video` / `image_to_video` / `list_video_models` 只挂在 `storyboard-image` / `marketing-video` 等非 script 类专家上），SOP 也用 `include_extra_sops=False` 隔离了企业版营销视频 SOP。

因此剧本链路不参与任何视频生成逻辑：

| 环节 | 剧本智能体（session_type=1） | 营销智能体（session_type=2） |
| --- | --- | --- |
| 任务快照 `generation_snapshots` | 只含 `image.text_to_image` / `image.image_edit` | 5 个槽位（含 3 个 video） |
| `[用户视频偏好]` 注入 | 不注入 | 注入 |
| `[视频模型时长能力]` 注入 | 不注入 | 注入 |
| 视频偏好回写（`set_video_preferences` 等） | 不回写 | 回写 |

历史上剧本链路因缺少 `session_type` 判定，会把上传的视频当成“参考视频生视频”的素材：上传视频使 `task_request.video_urls` 非空，参考视频槽位遂按“本次要用参考视频生成”校验模型能力，而该槽位持久化的模型（历史遗留默认 Vidu-Q2，`supports_ref_audio_video=False`）并不支持参考视频，任务创建遂返回 400「模型 Vidu-Q2 不支持参考视频或参考音频」。同时该槽位还会连带触发 `default_model` 的驱动可用性查询（同步 DB），无任何消费者。

实现见 `api/script_writer.py`：`_marketing_media_preferences_sync`（`include_video` 参数）、`_build_marketing_task_execution_context_sync`（`session_type` 参数）、`create_agent_task`（`is_marketing_session` 门控注入与回写）。

> 后续加固项（本次未做）：`ToolExecutor.execute_tool` 本身不校验 `allowed_tools`，目前依赖 `expert_agent` / `pm_agent` / `base_agent` 三层拦截；`POST /video-model` 权限为 `script_session:update`，剧本会话理论上可写视频偏好污染同 world 的营销链路（前端不调用）。

## 上传限制与兼容性

`upload-agent-video` 新增可选表单字段 `purpose`：

| purpose | 用途 | 校验规则 |
| --- | --- | --- |
| `reference`（默认） | 营销/视频生成参考素材 | 保持原行为：动态时长上限、最低像素、最高帧率 |
| `script_extract` | 剧本智能体视频理解 | 最长 15 分钟；不套用时长大约 30 秒、最低像素和生成参考帧率限制 |

两种用途共用 `upload.max_video_size_mb` 大小限制、扩展名白名单、空文件和可解析性校验。视频仍保存在 `upload/marketing/video/{session_id}/`，沿用会话文件清理机制；生产环境返回 CDN URL 时，本地文件保留供提取使用。

## 权限与文件定位

- 创建提取任务前校验 `chat_sessions` 属主，非本人会话不可创建。
- 状态接口按登录用户校验任务属主，其他用户一律 404。
- 本地 URL 和 CDN URL 都必须以 `marketing/{session_id}/video/{filename}` 结尾，服务端只映射到当前会话的上传目录；跨会话、外部 URL、路径穿越均拒绝。
- 每个用户同时只能有一个视频提取任务，与画布“剧本提取”节点共享单飞限制。执行进程是否存活由租约（`worker_id` + `lease_until`，心跳续租）判定，租约过期即释放占用；服务重启会打断进行中的任务，启动时自动释放这些残留记录，重启后可立即重新导入。详见 [剧本提取节点 · 执行进程租约](../video/script_extract_node.md#执行进程租约)。

## 改写保护

- 默认用 `create_script_json()` 另存为“原标题-改写”，**不覆盖原稿**。
- 仅用户明确要求覆盖时，SOP 才允许 `update_script_json()` 更新原文件。
- 视频提取稿是画面和台词事实来源；用户未要求改编时，不得无依据更换核心剧情、人物、场景或台词原意。
- 改写稿需经过用户确认和合规检查，新增角色/场景/道具再同步资产，已有形象不无故重新生成。

## 网络与失败重试

OpenAI 兼容视觉模型默认尊重系统代理。代理连接失败时，`llm/openai_base_client.py` 会关闭本次代理客户端并直连重试一次；未配置代理、目标已在绕过代理清单或直连仍失败时，不会反复重试。视频提取接口把最终网络异常转成“视觉模型网络连接失败”的可操作提示，不再只显示英文 `Connection error`。该兜底对所有使用 `OpenAIBaseClient` 的模型调用生效，新建会话和新建工作流无需额外配置。

## 相关文件

- 前端：`web/js/script_writer_video.js`、`web/css/script_writer_video.css`、`web/script_writer.html`
- 发送链路：`web/js/script_writer.js`
- 后端接口：`api/script_writer.py`
- 提取服务：`services/video_script_extract_service.py`
- 改写流程：`script_writer_core/skills/script-orchestrator/sops/sop-rewrite-script.md`
- 测试：`tests/api/test_script_writer_video_extract.py`、`tests/api/test_script_writer_session_type_video_isolation.py`、`web/tests/script_writer_video_rewrite.test.js`

## 本次验证

- 后端相关回归：66 项通过。
- 前端相关回归：68 项通过。
- `scripts/lint_blocking_calls.py` 通过（仅项目既有 R5 advisory warning）；`scripts/lint_frontend_xss.py` 通过。
- 13015 实际页面已出现视频上传和改写入口，静态 JS/CSS 均返回 200。
- 使用临时凭据上传真实 2 秒 MP4：HTTP 200，文件成功落盘。
- 使用同一视频创建真实提取任务（4 帧、360P）：视觉模型成功返回 1002 字剧本。
- 全新世界复测：通过 API 创建空世界和全新会话，视频上传、真实提取（返回 1338 字剧本）、重载后会话复用均成功；新增回归同时验证新世界不读取已有剧本、换会话后使用最新 `sessionId`。
- 跨会话视频 URL：真实接口返回 HTTP 400，任务未创建。
- 验证用临时 token、会话、提取任务和上传文件均已清理。

### 代理故障修复复测（2026-12-04）

- 会话 `84952c3d-7476-46f5-b4ca-6b4e8270d4c9` 原视频此前连续 5 次因代理 `WinError 10061` 失败；修复后用同一视频、4 帧、360P 真实提取成功，返回 4282 字剧本，临时 token 与任务已删除。
- 故意将 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` 指向失效的本机端口，真实模型请求在代理连接失败后自动直连，最终返回 `OK`。
- 最新相关回归：后端 75 项、前端 25 项全部通过；JavaScript 语法检查、阻塞调用检查（仅既有 R5 advisory）、前端 XSS 检查通过。

### 提取阶段误报超时修复（2026-12-08）

- 症状：上传约 2 分钟视频发送后，5 分钟整前端报「请求超时」且发送按钮持续锁死，后端提取任务仍在跑；即使提取成功，后续任务请求也因 controller 已 abort 直接失败。
- 修复：5 分钟守卫移至视频提取完成之后（只守护任务创建请求 + SSE 首包），守卫与轮询上限数值均未调整；提取轮询容忍瞬时失败（连续 5 次才放弃）、单次查询 20s 超时、401/403/404 终态即断（登录过期交 `checkTokenExpired` 统一处理）、等待中「×」取消（`waitToken`，不创建改写任务）、状态栏显示已等待时长；新增文案 `script_video_extract_status_lost` / `script_video_extract_cancelled` / `script_video_elapsed`（zh-CN/en）。
- 验证：`web/tests/script_writer_video_rewrite.test.js` 25 项通过（守卫次序、瞬时失败恢复 / 连续失败上限 / 挂起超时 / 404 与 401 / 403 即断 / × 取消 / 已等待时长 / 取消与登录过期静默收尾 / 上限数值不变）；web 全量 141 文件 1429 项通过；`lint_frontend_xss.py` 通过。
