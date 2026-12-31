# 营销智能体（Marketing Agent）

## 功能概述

营销智能体是系统两大创作模式之一（另一为短剧模式），面向营销内容创作场景。它提供对话式交互能力，集成 LLM 对话、图片生成、视频生成三大核心功能，帮助用户创作带货脚本、广告创意、产品文案等营销内容。

### 双模式系统

用户首次进入系统时通过模式选择弹窗选择创作模式，选择结果保存在 `localStorage` 的 `creation_mode` 字段中（`short_drama` 或 `marketing`）。两种模式共享后端基础设施，但前端入口和交互风格不同：

| 模式 | 入口 | 主题 | 适用场景 |
|------|------|------|----------|
| 短剧模式 | `/video-workflow-list` | 深色主题 | AI 短剧创作全流程 |
| 营销模式 | `/marketing-inspiration`（首页"开始创作"落地页）→ `/marketing-agent`（生成对话页） | 浅色主题（白底蓝调） | 营销内容创作 |

模式切换入口位于 `web/index.html` 的模式选择弹窗（约第 630-660 行），`selectCreationMode(mode)` 方法仅保存模式状态，不自动跳转。

## 页面架构

### 技术栈

- **框架**：Vue 3（CDN 引入 `vue.global.prod.js`，使用 Composition API）
- **HTTP 客户端**：axios（`axios.min.js`）
- **Markdown 渲染**：marked.js（`marked.min.js`）
- **代码高亮**：highlight.js（`github.min.css` 主题）
- **任务配置**：`task_config.js`（统一任务类型/模型/算力配置模块）
- **视频压缩**：`video_compressor.js`（Canvas + MediaRecorder 方案，按参考视频最低像素要求转码）
- **国际化**：`i18n-core.js` + `i18n-vue-plugin.js` + `i18n-dom.js`

### 挂载前防闪烁（FOUC）

Vue 挂载前（含 i18n 异步加载期间），模板中的 `v-if` 不会生效，页面里「联系我们 / 算力日志 / 算力充值」等弹窗会以原始 HTML 短暂露出，并显示未编译的 `{{ $t(...) }}` 文本。处理方式：

1. `#app` 增加 `v-cloak`，CSS `[v-cloak] { display: none !important; }` 在挂载前隐藏整个应用根节点
2. `#app` 外放置静态 `#pre-mount-loader` 加载遮罩，避免纯白屏；`app.mount('#app')` 后立即 `remove()`
3. 挂载后由 Vue 内 `isInitializing` 加载遮罩接力，直至鉴权/会话初始化完成

### 三栏布局

页面为 Vue 3 单页应用（SPA），采用三栏布局，整体高度 100vh：

```
+--------+------------------+--------------------------------+
| 左侧   | 左侧边栏          | 主内容区                        |
| 窄导航  |                  |                                |
| (64px) | (260px)          | (flex: 1)                      |
+--------+------------------+--------------------------------+
```

| 区块 | 类名 | 宽度 | 说明 |
|------|------|------|------|
| 左侧窄导航 | `.marketing-nav` | 64px | Logo、灵感、生成（高亮）、资产 |
| 左侧边栏 | `.sidebar` | 260px | 新对话按钮、搜索框、最近对话列表、用户信息 |
| 主内容区 | `.main-content` | flex: 1 | 顶部栏 + 消息流 + 底部输入区 |

**响应式**：768px 以下侧边栏变为固定定位的抽屉，通过 `.sidebar.open` 类控制显示。

### 组件结构

页面内所有 UI 均在单个 Vue 3 `createApp()` 实例中实现，无外部组件拆分。主要 UI 区块：

1. **顶部栏** (`.top-bar`)：当前日期、搜索框、算力余额显示
2. **消息流** (`.chat-messages`)：欢迎卡片、用户/AI 消息气泡、打字指示器、继续按钮
3. **底部输入区** (`.input-area`)：文件上传按钮、文本输入框、媒体缩略图条、类型选择、模型选择、比例/分辨率选择、发送按钮
4. **弹窗层**：联系反馈弹窗、算力日志弹窗（iframe）、算力充值弹窗、图片放大模态框

#### 消息流自动滚动（sticky 贴底）

`.chat-messages` 的自动滚动由 `web/js/marketing_agent.js` 中的 `scrollToBottom` 统一控制，采用 **贴底跟随** 策略，避免图片/视频生成轮询、SSE 流式输出把用户从上方历史消息拽回底部：

| 场景 | 行为 |
|------|------|
| 用户已接近底部（距底 ≤100px） | 新内容出现时继续自动滚底 |
| 用户已上滑离开底部 | **不**自动滚动，保留当前阅读位置 |
| 用户主动发送消息 / 新建对话 / 切换会话 / 图转视频等 | `scrollToBottom({ force: true })` 强制滚底 |

Agent 图/视频状态轮询在增量内容（已完成结果集 + 进度文案，见「任务状态轮询」）未变化时会跳过写入消息内容，减少无意义 re-render 与图片重载闪烁。

#### 输入栏「自定义」设置面板（矮屏适配）

Agent 模式下的「自定义」面板（`.marketing-settings-panel`）内容较多（生成偏好图片/视频、比例、时长、模型列表等）。原先仅用 `position: absolute; bottom: 100%` 向上弹出且无整体高度上限，在视口偏矮时展开模型列表会把顶部的「图片 / 视频」等选项顶出屏幕。

处理策略：

1. `.marketing-panel` 统一限制 `max-height` 并支持内部滚动
2. 自定义面板拆成 sticky 标题栏 + 可滚动 `.marketing-panel-body`
3. 面板内模型列表使用 `.marketing-model-list`（`max-height: min(200px, 32vh)`）
4. 图片/视频模型列表与 LLM 列表互斥展开（`toggleModelSelect` / `toggleLLMModelSelect`）
5. 视口高度 ≤760px 或宽度 ≤720px 时改为视口内 `fixed` 面板；宽度 ≤499px 时全屏抽屉
5. **资产库视图** (`.asset-library`)：通过左侧导航切换 `activeView` 为 `assets` 显示，展示用户历史生成结果（图片/视频），每页 60 条，支持分页。视频预览用 `max-width/max-height: 100%` + `object-fit: contain`，竖屏不再按宽度 100% 撑开后裁掉上下；有 `9:16` 等竖屏比例时卡片按 `9 / 16` 增高，缺比例时用 `loadedmetadata` 的真实宽高兜底。图片资产支持"生成视频"操作（`useAssetForVideo`），会将图片带入生成页输入区并自动切换到视频模式。图片放大弹窗中的"生成视频"按钮（`imageToVideo`）同样会自动切换回生成视图。

## 核心功能详解

### 三种创作类型

底部输入栏的类型选择器提供三种创作模式：

| 类型 | key | 图标 | 说明 |
|------|-----|------|------|
| Agent 模式 | `agent` | ✨ | LLM 对话驱动，可调用图片/视频生成工具，支持多模态输入 |
| 图片生成 | `image` | 🖼️ | 直接调用文生图/图生图 API，轮询获取结果 |
| 视频生成 | `video` | 📹 | 直接调用文生视频/图生视频 API，轮询获取结果 |

Agent 模式为默认推荐模式，走 LLM 对话流程，后端 PM Agent 可自主调用图片/视频生成工具。图片/视频模式为直接生成模式，前端直接调用生成 API 并轮询状态。

#### 生成次数（批量生成）

图片/视频直连模式与 Agent 模式在输入栏提供「生成次数」选择器（×1 ~ ×4），选中值持久化在 `localStorage`（key：`marketing_generation_count`），与其他下拉（类型/模型/比例/时长）互斥弹出，点击面板外部自动关闭。按钮上只显示「×N」缩写（2026-10-28 起去掉「生成次数」文字前缀以缩短底部工具栏横向占位），含义通过 hover 提示（`title`）展示。

- **直连模式**：单次提交向后端 `/api/text-to-image`、`/api/image-edit`、`/api/ai-app-run`、`/api/ai-app-run-image` 的 `count` 字段传入选定值，后端按次数循环创建多个生成任务并逐个扣费（算力按数量累计），前端轮询与结果渲染天然支持多任务/多结果。
- **Agent 模式**：count 随 `image_preferences` / `video_preferences` 下发，后端持久化到世界偏好（图片侧经 `sync_agent_image_preferences` 的 STORABLE_PREFS，视频侧随 `/api/video-model` 整包存储），并在用户消息偏好摘要中注入「生成数量」提示。MCP 生成工具（`generate_text_to_image` / `edit_image` / `generate_text_to_video` / `image_to_video`）执行时按「已由系统注入」语义读取偏好 count 覆盖 LLM 传参（`_resolve_generation_count_from_prefs`，合法范围 1-4），不依赖 LLM 遵从提示；工具 schema 的 count 描述已同步改为系统注入语义。4 宫格生图（`is_grid=True`）跳过注入，保持固定 1 组。视频侧注入点：营销/Agent 链路在 `enterprise/tools/video_tools.py`（`_resolve_video_count_from_prefs`，算力预估前覆盖）；故事板链路由 `/scene/{scene_id}/ai-chat` 请求的 `count` 经 `_build_storyboard_agent_video_preferences` 写入任务级 preferences，再由 `services/storyboard_agent_video_tool.py` 的 wrapper 在委托前写入 `args["count"]`（合法范围 1-4，会话级 preferences 不走 DB 偏好路径）。
- 隔离性：count 不在 `MediaGenerationPreferenceService.PROFILE_FIELDS` 白名单内，不进入 generation snapshot 槽位快照；故事板等其他 surface 的快照链路不受营销页偏好影响。

#### Agent 视频意图路由（企业版）

Agent 模式中的视频生成能力由 `enterprise/` 模块提供。企业版加载后，`enterprise/sops/sop-video-generation.md` 和 `enterprise/skills/marketing-video/SKILL.md` 会覆盖开源目录中的同名占位 SOP/skill，并注册 `generate_text_to_video`、`image_to_video` 工具。社区版没有视频生成工具，开源目录中的 `sop-video-generation` 只负责提示用户视频生成功能为商业版专属。

企业版通过 `SopLoader.add_sops_dir()` 注册的 SOP 目录（含 `sop-video-clone`）**仅注入营销链路（session_type=2）**：营销 PM 的 `SopLoader` 默认合并额外目录，而剧本创作链路（script_writer.html，session_type=1）初始化 `SopLoader` 时传入 `include_extra_sops=False`，其 system prompt 的 `{{SOP_INDEX}}` 与 `load_sop` 工具均不可见企业版营销 SOP。否则剧本 PM 会向用户宣称"可生成营销视频/视频克隆"，实际却在 `call_agent` 阶段被 `allowed_expert_types=["script"]` 拦截（修复前事故：剧本会话 2a19d838 的欢迎语错误承诺营销视频能力）。

企业版 Agent 模式中的视频请求分为普通视频和营销视频：

- **普通视频**：用户只描述主体、动作、场景或镜头，例如"生成一个视频，一个女孩在跳舞"、"赛博城市航拍镜头"。这类请求应直接进入视频生成流程，不应询问商品展示、广告宣传、品牌宣传等营销用途。
- **营销视频**：用户明确提到商品、广告、品牌、带货、产品宣传、社交媒体投放、本地生活推广等商业目的。只有这类请求才需要补充商品、品牌、卖点、投放平台等营销信息；其中餐饮、酒旅、旅游、丽人、休闲娱乐、到店零售、生活服务等按本地生活规则处理，非本地生活则按普通营销视频处理。
- **图生视频**：用户上传图片并要求图片动起来、生成动作或镜头运动时，保留真实图片上下文并进入视频生成流程，不得编造图片 URL。

当用户的普通视频描述已经足够明确时，PM Agent 应直接调用视频专家提交生成任务；只有缺少主体、动作、场景或必要素材时，才使用 `ask_user` 补充关键生成信息。

#### 「继续」按钮 = 自动触发轮次

「继续」按钮的点击**不是用户指令**。前端 `web/js/marketing_agent.js::sendContinue` 发送的消息为 `window.t('continue') + AUTO_CONTINUE_DIRECTIVE`，后端常量 `config/constant.py::AUTO_CONTINUE_DIRECTIVE`（`（本轮由“继续”按钮自动触发，不是用户指令：…先用 ask_user 让用户确认下一步）`）与前端括号文字**必须逐字一致**（由 `tests/script_writer_core/test_pm_auto_continue_guard.py` 校验），PM 以该指令出现在 `task.user_message` 中识别本轮为自动触发。

设计原则：自动触发轮次中，用户在本轮通过 `ask_user` 给出明确回答之前，PM 不执行 `call_agent`，也不执行任何计费生成工具（`GENERATION_TOOLS_BILLABLE`）。实现要点：

- `pm_agent.execute()` 开头调用 `_init_auto_turn_state(task)` 重置本轮两个标记（PM 实例按会话复用）；`ask_user` 结果带非空 `user_input` 时置 `_explicit_user_answer_in_turn=True` 解除限制，超时（`user_input` 为空）不解除。
- 拦截点在 `pm_agent._execute_tool`（`_handle_agent_call` 的唯一调用点，所有委托必经）：`_block_auto_triggered_generation` 对 `call_agent` 与计费生成工具直接返回工具错误，引导 PM 先 `ask_user`。该拦截是策略行为，不计入 `consecutive_failures / total_failures`，不会误触"连续失败停止"。
- PM 即使无视消息里的说明直接委托也会被拦截（兜底）；用户手打的"继续"不含指令后缀，不受影响；英文界面按钮文案为 Continue，拦截认的是括号内文字，不受 locale 影响。
- 入库后该轮 `agent_tasks.user_message` 为"继续（本轮由…）"，用户气泡会显示这段文字，产品已确认接受。

（2026-11-25，事故会话 `ffefba7a`：按钮发送裸文本"继续"被 PM 当作用户同意，自动委托视频专家提交了 23 算力任务——根因即按钮消息与用户指令不可区分。）

### 会话管理

#### 创建会话

- 调用 `POST /api/session/create`，传入 `user_id`、`world_id`、`auth_token`、`session_type: 2`（营销模式标识）
- 营销智能体使用固定 `world_id = '1'`，无需多世界概念
- 创建成功后将新会话加入本地 `sessions` 列表头部并持久化到 `localStorage`（`marketing_sessions` 键）
- 点击「新对话」时，先将 `currentSessionId` 置空并关闭 `activeTaskStreams` 中的全部旧 SSE，再清空页面和创建新会话，避免创建接口等待期间旧图片/视频任务事件通过会话守卫并写入新对话；`sessionActiveTaskId` 保留，切回历史会话后仍可查询任务状态并恢复流。
- 从 `/marketing-inspiration` 输入框发送或做同款跳转时会携带 `new_session=1`，生成页在加载历史后先创建新会话，再应用 URL 中的 prompt、模式、模型和媒体参数，避免继续写入最近一次对话。

#### 搜索

侧边栏搜索框通过 `v-model` 绑定 `searchQuery`，`filteredSessions` 计算属性对会话标题进行大小写不敏感的模糊过滤。

#### 重命名

- 悬浮会话项显示 `···` 按钮，点击弹出上下文菜单
- 选择"重命名"后，会话标题变为内联输入框（`.history-rename-input`）
- 支持 Enter 确认、Escape 取消、失焦自动确认
- 调用 `PUT /api/session/{session_id}/title` 保存到后端

#### 删除

- 调用 `DELETE /api/session/{session_id}` 进行软删除
- 至少保留一个会话，删除最后一个时提示 `keep_one_session`
- 删除当前活跃会话后自动切换到列表中的第一个会话

#### 加载会话列表

页面初始化时调用 `GET /api/sessions?user_id=xxx&world_id=1&session_type=2&limit=50` 从后端加载，失败时回退到 `localStorage` 缓存。

> 注意（2026-10-12 鉴权收紧）：该接口要求登录，且 `user_id` 必须与登录身份一致（不一致返回 403，不再返回他人会话列表）。营销页 URL 带他人 `user_id` 时列表会回退到本地缓存；新建会话归属以登录身份为准。

### 消息交互

#### 消息类型

| 角色 | 头像 | 气泡样式 | 说明 |
|------|------|----------|------|
| `user` | 👤 | 蓝色背景，右对齐 | 用户输入 |
| `ai` | 🤖 | 白色背景，左对齐 | AI 回复 |
| `system` | - | 居中标签 | 任务状态标签（已完成等） |

#### 多模态消息

- 用户上传的图片在消息气泡中以 `<img>` 标签渲染，最大高度 160px，点击可放大
- 视频以 `<video>` 标签渲染，支持 controls
- 音频以 `<audio>` 标签渲染
- 历史消息中的多模态内容（JSON 数组格式的 `image_url` + `text`）在 `parseHistoryMessage` 中解析为文本+图片分别渲染

#### 灵感页输入

`/marketing-inspiration` 顶部输入框中，Enter 会触发送出并跳转到生成页；Shift+Enter 保留为输入换行。该发送路径会带上 `new_session=1`，因此每次从灵感页发起都会在 `/marketing-agent` 新建一条对话。

#### Markdown 渲染

`renderMarkdown(text)` 函数的处理流程：

1. 保护已有的 Markdown 图片语法 `![alt](url)` 和链接语法 `[text](url)`（占位符替换）
2. 将裸图片 URL（以 `.png/.jpg/.gif/.webp` 等结尾）自动转换为 Markdown 图片格式
3. 处理 URL 后紧跟中文等非空白字符的边界问题
4. 恢复占位符
5. 调用 `marked.parse()` 解析为 HTML
6. 为所有 `<img>` 标签添加点击放大事件和样式

#### Verification 交互（ask_user）

当后端 Agent 通过 `ask_user` 工具向用户提问时，SSE 流会推送 `human_verification_required` 事件：

1. 前端解析 `verification` 对象，提取 `title`、`description`、`options`
2. 渲染为特殊消息气泡，包含预设选项按钮和"其他"自由输入按钮
3. 用户选择后调用 `POST /api/verification/{verification_id}` 提交回答
4. 验证期间（`pendingVerificationId` 不为 null）禁止正常发送消息
5. 如果用户在等待 `ask_user` 回答期间上传了图片、视频或音频，`marketing_agent.html` 会等待上传完成，并在提交验证回答时携带 `image_urls`、`video_urls`、`audio_urls` 和 `thumbnail_urls`。后端会把这些媒体 URL 合并进当前 `agent_tasks`，并写入验证回答历史，确保 PM Agent 和后续专家能看到真实 `[图片N]（URL: ...）` 等标签，而不是只看到纯文本回答。

切换会话或刷新页面后，前端会从 `chat_messages` 历史中查找最后一个未被 `verification_answer` 覆盖、且 `agent_verifications.status` 仍为 `pending` 的 `verification_request`，并恢复 `pendingVerificationId`。只有 `verificationId` 等于当前 `pendingVerificationId` 的问题卡片可点击，历史中的旧问题保持禁用，避免误把旧选项提交到当前等待项。主输入框在等待用户回答时仍可提交自定义答案，但不会发送新的普通对话消息。

如果用户切换会话期间 `ask_user` 已超时，后端会在历史接口中为该 verification 返回 `verification_status='cancelled'`。前端加载到非 `pending` 状态时不会恢复等待状态，因此输入框和发送按钮会恢复为普通对话模式；超时后的历史问题仍可展示，但不再阻塞用户继续输入。

#### 高算力确认（系统硬门）

Agent 模式提交文生图 / 图生图 / 文生视频 / 图生视频 / 数字人等计费工具前，后端会先按与扣费相同的规则预估算力，再决定是否打断用户：

| 情况 | 行为 |
|---|---|
| 单笔 ≤ 用户软阈值 | 直接提交，不弹确认 |
| 单笔超过用户软阈值 | 弹出「算力确认」卡片，选项：确认生成 / 取消本次生成 / 本次对话不再询问 |
| 余额不足 | 不弹确认，直接告诉模型算力不足 |
| 用户点「确认生成」 | 同意写在该次算力确认记录里。之后任意 worker 读取本会话已同意记录的最高价，不超过不再问；更贵再问一次 |
| 用户点「本次对话不再询问」 | 本会话后续生成不再问。免打扰同样写在确认记录里，各 worker 都能读到 |
| 底部「图片 / 视频」直出模式 | 不走此门（用户已主动点生成） |

阈值分层：

1. **用户软阈值**：每人可在自定义面板「自动确认上限」自行设置，存 `user_preferences.pref_type=power_confirm`（`world_id=_global`，换对话/换世界共用）。
2. **平台默认软阈值**：用户未设置时使用 `agent.power_confirm_threshold`，默认 35。
3. **平台硬阈值**：`agent.power_confirm_hard_threshold`，默认 200。仅用于免打扰后单笔超硬的放行标记（该笔生成计入任务预算的已授权消耗）。多笔小额累计触发确认的机制已移除（进程内累计在多 worker 部署下不可靠；连续小额的失控由单次任务算力上限按真实余额兜底）。

企业版走 `enterprise/routes/user.py` 注册同一组接口（社区版走 `api/user.py`）。商业版不会加载社区用户路由，因此两端都要挂上。

读写接口（需登录，只能改自己的）：

- `GET /api/user/power-confirm` → `{ threshold, is_custom, default_threshold, hard_threshold }`
- `PUT /api/user/power-confirm` body `{ threshold }`
- `DELETE /api/user/power-confirm` 回退平台默认

确认不可被模型绕过：拦截点在 `ExpertAgent._execute_tool`，确认完成前不会调用 `generate_*`。模型也不应再自己用 `ask_user` 问算力。

已同意单价和「不再询问」不写在对话正文上，也不放在进程内存里当唯一依据。判断前读取本会话 `agent_verifications` 中 `verification_type=computing_power_confirm` 且 `status=approved` 的记录，用 `result.user_input` 区分确认、免打扰和取消（三个按钮提交时 `approved` 都是 true）。超时取消的记录不计入。读取失败时继续询问。

> **作用范围**：算力确认门仅对营销智能体（`MarketingPMAgent`，`session_type=2`）及分镜（storyboard）链路开启。剧本创作页（`script_writer.html`，`PMAgent`）已于 2026-09-01 关闭此门（`power_confirm_enabled=False`，见 `docs/backend/incidents/2026-09-01-script-writer-power-confirm-loop.md`）：生成前不弹「算力确认」，也不在系统提示中注入阈值说明。

#### 单次任务算力上限（power budget）

自定义面板中「自动确认上限」下方另有「单次任务算力上限」输入框（2026-10-28 起，与剧本创作页 `script_writer.html` 顶栏的「本次任务算力上限」共用同一用户级设置）。它是任务级护栏：单次任务（从发送消息到任务结束）累计消耗超过上限即自动停止并提示，0 表示不限制。营销智能体（`MarketingPMAgent` 继承 `PMAgent.execute`）与剧本智能体任务统一生效，实现见 `script_writer_core/agents/power_budget.py`。

- 用户级设置存 `user_preferences.pref_type=power_budget`（`world_id=_global`）；未设置时用平台默认 `agent.power_budget_default`（常量兜底 `AGENT_POWER_BUDGET_DEFAULT`）。
- 读写接口（社区版 `api/user.py`、企业版 `enterprise/routes/user.py` 都挂载）：
  - `GET /api/user/power-budget` → `{ limit, is_custom, default_limit }`
  - `PUT /api/user/power-budget` body `{ limit }`（非负整数，0=不限制）
  - `DELETE /api/user/power-budget` 回退平台默认
- 前端实现：`web/js/marketing_agent.js` `loadPowerBudgetSettings` / `savePowerBudgetLimit` / `resetPowerBudgetLimit`；UI 使用 `.settings-compact` 紧凑单行样式（`web/css/marketing_agent.css`，2026-11-15 起设置面板顶部三个配置项——自动确认上限 / 单次任务算力上限 / 输出语言——压缩为单行布局，说明文字移入悬浮 tooltip，为下方模型选择腾出空间），i18n 词条 `power_budget_title/unit/hint`（zh-CN / en）。

### SSE 流式响应

#### 连接建立

Agent 模式下发送消息的完整流程：

1. `POST /api/session/{session_id}/task` 创建任务，获取 `task_id`
2. `EventSource` 连接到 `/api/task/{task_id}/stream`
3. 超时设置为 900 秒（15 分钟）

#### 事件类型

| 事件类型 | 处理逻辑 |
|----------|----------|
| `message` | 追加文本到当前 AI 消息气泡 |
| `status` | 忽略 |
| `progress` | 忽略 |
| `human_verification_required` | 触发 Verification 交互流程 |
| `verification_timeout` | 清除验证状态，提示超时 |
| `context_compression` | 忽略 |
| `image_task_submitted` | 前端开始轮询图片生成状态 |
| `video_task_submitted` | 前端开始轮询视频生成状态 |
| `error` | 关闭 SSE，显示错误消息 |
| `done` | 关闭 SSE，显示"继续"按钮，刷新算力余额 |

#### 去重与续传

- `/api/task/{task_id}/stream` 会为数据库中的任务消息输出 SSE `id`，取值为 `agent_task_messages.id`。
- 浏览器原生重连时，后端会读取 `Last-Event-ID`；手动恢复连接时也可通过 `last_id` 查询参数指定已处理的最后一条消息。
- 前端维护已处理的 SSE 消息 id 集合，重复 id 会被跳过，避免重连重放时把同一条完整 `message` 再次渲染为 AI 气泡。
- `handleStream` 对每个 `message` 事件**独立成一条气泡**，不累加到同一条：后端 `push_message` 只推整段内容、无流式分片，而 PM 在一次任务里会推送多条完整 `message`（透传的专家输出、「专家 X 执行完成」、PM 自己的收尾等）。曾按 `fullContent +=` 累加，气泡内容成为多条落库记录的拼接体，与会话对账 `_historyMessageOnScreen` 的全等比对任何一条都不相等，watcher 便把专家总结与 PM 续写各补渲染一遍（2026-12-02 会话 `b4a14e1e` 双份工作总结事故）。内容去重 `AgentMessageDedupe.hasDisplayedAssistantMessage` 比对屏幕上全部已有气泡，PM 续写与透传的专家输出完全相同时不重复成泡。回归测试：`web/tests/marketing_agent_sse_message_bubbles.test.js`。
- 当页面或会话切换后恢复活跃 Agent 任务时，前端还会对比当前历史中已展示的 assistant 内容；如果恢复流重放了同样的完整 `message`，会跳过该消息，避免“历史气泡 + 恢复流气泡”重复显示。
- Agent SSE 文本回复的持久化以任务完成回调中的 `session_storage.save_session()` 为准；前端收到 `done` 后不再调用 `/session/{session_id}/message` 追加同一段 assistant 文本，避免“后端保存 + 前端追加”产生相邻重复历史。
- Agent 模式下用户消息的持久化以后端增强版为准：前端发送时只在当前页面即时展示用户气泡，不再调用 `/session/{session_id}/message` 保存展示版；任务完成后 PM Agent 保存包含媒体 URL 标签和用户偏好的增强版 user 消息。历史加载时前端会把 `[用户图片偏好]`、`[用户视频偏好]` 折叠为“查看发送偏好”，避免同一用户输入以 UI 展示版和 LLM 增强版各保存一次。
- `/session/{session_id}/message` 也会跳过与最后一条历史记录 role 和 content 都相同的消息，作为其他追加路径的兜底保护。
- `call_agent` 成功返回的专家结果会在 `_handle_agent_call()` 阶段作为 SSE `message` 推送给前端，确保“图片内容分析”等专家输出立即可见；结果仍会进入 PM 上下文和会话历史，若 PM 后续 assistant 回复复述同一段内容，前端会通过内容去重跳过重复气泡。
- `handleStream` 在建立连接时捕获发起会话 `streamSessionId`，并在 `onmessage` 顶部校验：若用户已切换到其他会话，残留的 SSE 事件（`message` / `image_task_submitted` / `video_task_submitted` / `verification_timeout` 等）会被丢弃并关闭旧连接，避免把上一会话的 AI 回复、任务结果或验证提示串到当前对话。切回原会话时由会话恢复机制重新建立 SSE。

#### 任务状态轮询

Agent 提交图片/视频生成任务后，前端通过 `setInterval` 轮询 `GET /api/get-status/{project_ids}`：

- 图片轮询间隔：5 秒（启动后立即查询一次，不必等待第一个周期）
- 视频轮询间隔：10 秒（启动后立即查询一次）
- 任务完成后将结果（图片/视频 URL）渲染到消息气泡中
- **已完成结果增量展示（2026-12-02）**：多图/多视频批量生成时，每轮轮询把已完成（拿到结果 URL）的媒体经 `buildProgressiveTaskContent` 先行渲染进气泡、末尾附进度文案，不再只显示「生成中 (x/y)」干等全部完成。变更检测用 `getProgressiveContentKey`（完成数 + 归一化去签名 URL），完成集未变时跳过重写，避免 CDN 签名每轮换新导致气泡反复重写、图片闪烁。增量内容仅存于前端内存不落库，全部终态后仍由 `buildGeneratedTaskContent` 全量替换并经 `replacePendingTask` 持久化。三条轮询路径（`pollAgentImageStatus` / `pollAgentVideoStatus` / `checkDirectGenerationStatus`）均已接入。两个配套语义：① 终态去重 `hasGeneratedImageResult` / `hasGeneratedVideoResult` 新增 `excludeUid` 入参排除轮询气泡自身——否则增量内容会被误判为「已有重复结果」导致气泡被 splice 删除；② 直连轮询终态从「全部成功才展示结果」对齐为 Agent 语义「全部终态后有结果即展示结果，全失败才走失败文案」，部分失败不再掩盖已生成的结果
- 生成进行中的进度文案不再以纯文本展示：`renderMarkdown` 入口的 `buildGeneratingPendingCard` 识别已知进度文案（`image_generating_progress` / `video_generating_progress` / `generating_placeholder` / `generating_image` / `generating_video` 及提交后缀 `image_task_suffix` / `video_task_suffix`），渲染为「生成中」可视化卡片（图片/视频图标 + 缩略图扫光动画 + 进度条 + done/total 计数徽章）。匹配正则由当前语言的 i18n 模板动态构造（`{done}` 兼容数字与错误退避的 `?`，按 locale 缓存、语言切换自动重建），未命中的文案原样走 Markdown 管线；done/total 均为数字时进度条按比例填充，否则走不定进度滑块动画。卡片标题用独立键 `image_generating_label` / `video_generating_label`（generic 占位复用 `generating_placeholder`），样式位于 `web/css/marketing_agent.css` 的 `.gen-pending-*` 段（含 `prefers-reduced-motion` 降级）。渲染层拦截同时覆盖提交初始气泡、轮询错误退避与刷新后的历史恢复占位，这些场景都只写纯文本 content
- 使用 `sessionTaskRegistry` 注册表跟踪所有活跃任务，支持会话切换后恢复
- 直接图片/视频生成使用 `directGenerationTasks` 为每次提交创建独立任务实例，实例内绑定 `type`、`project_ids`、`msgUid`、`sessionId` 和 `intervalId`。轮询只读取实例内的 `projectIds`，避免多轮对话中后提交的图片任务覆盖先提交的视频任务。
- 直接生成任务完成后优先调用 `replacePendingTask(sessionId, task_type, project_ids, content)` 精确替换原 `__PENDING_TASK__` 历史行；只有匹配失败时才 fallback 追加 assistant 消息，且追加到任务所属的原 session。未找到 pending 行时后端会做服务端判重（见「任务恢复机制」第 2 条），历史中已有同批 project 的结果卡片时返回 `duplicate: true`，前端跳过追加。
- 生成结果去重（`hasGeneratedImageResult` / `hasGeneratedVideoResult`）采用「去签名 URL + 项目 ID」双重判定：CDN 结果 URL 每次轮询都会换签名（`?e=..&token=..`），比对时必须剥离 query，并同时匹配原文与 `encodeURIComponent` 编码形态（结果卡片经 `proxyDownloadUrl` 代理后 `/` 编码为 `%2F`）；URL 匹配失败时继续走 ID 兜底，不能只信 URL。`contentHasGeneratedTaskId` 覆盖 `data-publish-tool-id="{pid}"`、`data-tool-id="{pid}"`、`/{pid}_` 与 `%2F{pid}_` 等卡片形态。事故（会话 66875523）：旧实现只按 `/{pid}_` 原文匹配且 URL 精确比对，编码形态与跨轮询签名变化双双漏判，导致每次刷新页面都误判“尚无结果”、重启轮询后重复追加“视频已生成”消息。
- 生成结果统一通过媒体类型过滤后渲染：图片结果会排除 `.mp4/.webm/.mov/.avi/.mkv`，视频结果会排除图片扩展名，避免视频 URL 被 `<img class="generated-image">` 包裹。
- `GET /api/get-status/{project_ids}` 对 CDN 结果采用 CDN 优先策略；如果生成任务已完成但 CDN 仍处于 pending，会先返回本地 `result_url` 作为 `file_url`，并附带 `cdn_status: "pending"`，避免聊天框一直显示生成中
- 前端轮询统一识别 `SUCCESS`/`COMPLETED`/`DONE` 等完成状态，并从 task 本身和 `results[]` 中提取 `file_url`、`result_url`、`video_url`、`image_url`、`output_url`、`download_url` 等字段
- 如果 `video_task_submitted` SSE 事件缺失，但专家工作总结中包含 `project_ids: [...]` 且文本语义为视频任务，前端会自动补启动视频轮询；加载历史会话时也会执行同样的兜底恢复
- 如果 `image_task_submitted` SSE 事件缺失，但专家回复中包含 `project_ids: [...]` 或 `项目ID: 744` 这类图片任务标识，前端会自动补启动图片轮询；图片轮询会绑定触发时的会话，避免切换会话后把结果写入当前对话
- 文本兜底恢复会优先识别视频摘要，包含“视频参数”“图生视频”“文生视频”“时长”“first_last_frame”“multi_reference”等视频信号的工作总结不会再触发图片轮询，避免“图片模式 first_last_frame”被误判为图片生成任务
- Agent 图片/视频轮询启动后均立即查询一次状态，已完成的任务可直接渲染结果，不必等待第一个轮询周期
- 视频兜底恢复按会话绑定轮询结果，异步返回时如果用户已切换到其他会话，不会把结果写入当前对话；历史加载时会过滤空 AI 气泡和重复的视频结果（`normalizeLoadedMessages` 以归一化 URL——解出代理内层 URL、解码、去签名——为去重 key，同一视频即使签名不同也只保留最早一条），避免切换会话后重复显示
- 直接发起模式（`checkDirectGenerationStatus`）的轮询在每次 `await` 获取状态返回后，会再次校验 `currentSessionId` 是否仍等于任务实例的 `task.sessionId`：任务进行中切换会话时，旧轮询回调立即停止并清理，不再向当前（已切换的）`messages` 或全局 `imageResults/videoResults` 写入，杜绝"视频生成失败/图片生成失败"提示串到其他对话
- 直接发起模式的轮询错误兜底与 Agent 路径对齐：连续 `MAX_CONSECUTIVE_TASK_ERRORS`（3）次错误后**不判死**——占位气泡转中性「生成中...」（`generating_placeholder`），高频 interval 降频为 `TASK_ERROR_BACKOFF_INTERVAL`（30s）继续探测；任一次轮询成功后照常走结果/失败分支。修复前此处是显示「请求超时，请稍后重试」并彻底停掉轮询，页面不刷新就永远拿不到结果（2026-10-28 事故，会话 3941fc69：视频服务端已生成完成，前端轮询已死，结果未回传对话）
- `handleImageTaskSubmitted` / `handleVideoTaskSubmitted` 支持显式 `explicitSessionId` 入参；由 SSE 流派发任务时传入该流的 `streamSessionId`，使轮询与结果持久化归属发起会话，而非事件被处理时的"当前会话"
- 生成任务终态处理幂等（`terminalGenerationKeys`，2026-11-26 会话 ae0435d2 事故修复）：已处理过终态（成功/失败）的任务 pollKey 记入该集合，`pollAgentVideoStatus` / `pollAgentImageStatus` / `checkDirectGenerationStatus` 的终态分支先查重再写入（并发轮询实例只放行首个），`handleVideoTaskSubmitted` / `handleImageTaskSubmitted` 与 `recoverPendingTasks` 拒绝重启已终结任务的轮询。修复前失败任务的去重键在终态时被删除，切换会话/刷新触发的恢复扫描（历史「工作总结」消息含 `project_ids`）会把已失败任务重新拉起轮询，get-status 秒回 FAILED 后 fallback append 又写一条「视频生成失败」，刷新几次冒几条。该集合仅存活于页面内存、随 `clearAllTaskIntervals`（切换会话）重置，跨刷新的重复追加由服务端判重兜底（见「任务恢复机制」第 2 条）
- 图生视频提交前图片存在性校验（`POST /api/ai-app-run-image`，同事故修复）：LLM/前端可能传入幻觉路径（如 `/upload/asset_library/xxx.png`），缺失文件会拖到驱动层上传图床时才失败——任务白建、算力白扣，用户只看到「服务异常」。端点在扣费/建任务前用 `utils/image_upload_utils.find_missing_local_image_urls` 校验 `image_urls` + `reference_image_urls`：映射到本站 `upload/`、`files/` 目录的 URL（含 `/api/proxy-image?url=` 代理形态与 server.host 同域绝对 URL）必须真实存在于本地，缺失即 400 返回「图片不存在或已被删除」；外链 CDN URL 不预检（驱动层自会下载上报）

#### 生成结果卡：参数元数据与重新编辑/重新生成（2026-10-30）

针对「生成后忘记参数选择、重新生成需重贴提示词/重传参考图」的痛点，每张生成结果卡（Agent 轮询与直连轮询共用 `buildGeneratedMediaRowsHtml`）新增两层能力：

1. **参数元数据条**（`.gen-meta-bar`，样式对齐即梦结果卡）：`模型名 | 时长s | 比例 | 分辨率 | 详细信息ⓘ`。数据来自 `GET /api/get-status` 新增的 `task.meta`（后端 `server.py::_build_task_meta_payload`，从 ai_tools 记录提取 `task_type`/`model_name`/`ratio`/`duration`/`image_size`/`resolution`(extra_config)/`image_mode`/`enable_face_mask`/`output_format`(extra_config)/`quality`(extra_config)/`prompt`/`reference_images`(多参考 JSON)/`frame_images`(image_path 逗号分隔，即图片编辑参考图与图生视频首尾帧)/`reference_video`/`reference_audio`；任何字段异常仅告警不抛，不影响状态轮询主流程）。同时元数据写入卡片 `data-gen-type/model/ratio/duration/resolution` 属性随结果 HTML 持久化到会话历史，刷新/重进会话后元数据条仍可展示（属性已加入 `web/js/security.js` DOMPurify 白名单）。旧消息无 data-gen-* 属性时自然降级为不显示元数据条。
2. **详细信息面板**：点击「详细信息」按 `data-tool-id` 懒加载 `get-status` 拉全量参数（含完整提示词），以 DOM `textContent` 渲染（提示词是不可信文本，不拼 HTML），再次点击收起。
3. **重新编辑**（`data-regen-edit` + 事件委托 `handleGeneratedResultEdit`）：点击时按 `data-tool-id` 拉取元数据，并**先把底部创作类型从智能体切到图片模式或视频模式**（`selectType`），再把该次生成的参数写进对应模式的输入栏。提示词回填输入框；模型按 `task_type` 经 `TaskConfig.getTaskById` 反查，在当前模式的模型池里按 key / short_key / 显示名匹配（Seedream 5.0 与 5.0 Pro 不会互相串）。比例、时长、分辨率在切到目标模型并刷新可选项之后再写入，因此 9:16、2K、3K 会落在该模型自己的档位上，而不是沿用智能体模式里另一套模型的选项。图片分辨率回填要经过界面文案映射：落库 `2K`/`4K` 对应「高清 2K」「超清 4K」，`3K`（Seedream 5.0 / 5.0 Pro）保持 `3K`。视频同时恢复 `image_mode`（多参考 / 首尾帧）和人脸遮盖开关。参考图/视频/音频以服务端 URL 直接加入媒体条（不重新上传）；图片编辑的 URL 再发送时走 `/api/image-edit` 的 `ref_image_urls`，图生视频的 URL 再发送时走 `image_urls`。回填期间 `restoringGenerationParams` 挡住模式、参考图和模型监听，避免它们把刚恢复的模型改回偏好默认值。成功后绿色 notice-toast 提示（`noticeMessage` / `.notice-toast`，区别于红色 error-toast）。用户接着点发送时，请求使用这套已恢复的模型、比例、分辨率和参考图。
4. **重新生成**（`data-regen-submit` + `handleGeneratedResultRegenerate`）：不经 LLM 编排，按原参数直接重提任务——图片按有无参考图走 `/api/image-edit`（`ref_image_urls`，需 task 类别含 image_edit）或 `/api/text-to-image`，`image_size` 经同一档位映射提交（`2K`/`3K`/`4K` 与重新编辑一致）；视频按 `image_mode` 走 `/api/ai-app-run-image`（首尾帧→`image_urls`、多参考→`reference_image_urls`，附 `audio_urls`/`video_urls`/`enable_face_mask`）或 `/api/ai-app-run`，`task_id` 直接复用 ai_tools.type，比例、时长、分辨率沿用 meta，count 固定 1。**数字人任务（task 类别 digital_human，2026-12-02 修复，事故会话 `d66446d3`：type 35 误投 `/api/ai-app-run` 被 400「不是文生视频任务」拒绝）改走 `/api/digital-human-minimax-h3`**：ai_tools 落库的 prompt 即 H3 锁镜头提示词（→`text`）、`frame_images[0]`→`image_url`、`reference_audio`→`audio_url`、`max_edge`/`duration` 原样回放（端点新增 `image_url`/`audio_url` Form 参数替代文件上传，仅接受本站 /upload/ 资源并校验本地文件存在，URL 归一化为相对路径落库）；H3 返回单数 `project_id`，前端归一化为数组后复用直连链路；分段拼接（duration>15）不支持直连重提，提示 `gen_regen_dh_segment_unsupported` 引导对话内重发。提交后复用直连链路：占位气泡 → `__PENDING_TASK__` 标记入库 → `startImage/VideoStatusCheck` 轮询 → `persistDirectGenerationResult` 替换为含元数据条与操作按钮的结果卡。

安全与兼容注意：`data-gen-*`/`data-regen-*` 属性值均为参数快照（不含 URL 与提示词，提示词点击时才拉取），构建时经 `escapeHtml` 转义；`bindGeneratedMediaDelegation` 中元数据条/详情面板区域内的点击先于「点击放大」分支短路返回，避免面板在 `data-modal-src` 卡片内部被冒泡误判为放大请求。`tests/js/test_marketing_agent_digital_human_single_video.js` 对 `buildGeneratedMediaRowsHtml` 的静态断言窗口由 1600 放宽至 2600 字符（图片行模板加入元数据条与操作按钮后变长）。

#### 参考媒体相对路径兼容：重新生成/重新编辑不再丢参考图（2026-11-18）

事故（会话 da844815-ebb3-4371-90e1）：用户上传 5 张水杯实拍图生成双十一海报（`edit_image`，参考图以 `/upload/...` 相对路径落库），点击结果卡「重新生成」后产出的图片与水杯毫无关系。根因是 13572 修复（2026-11-14）把参考图落库标准形态统一为**本站相对路径**后，前端「重新编辑/重新生成」链路仍在用 `isHttpUrl`（要求 `http` 开头）过滤 `get-status` meta 返回的 `frame_images`/`reference_images`/`reference_video`/`reference_audio`，相对路径全部被滤掉 → `handleGeneratedResultRegenerate` 误判为无参考图，退化成 `/api/text-to-image` 纯文生图（prompt 相同、参考图为空，`extra_config.mode=text_to_image`）。

修复：meta 参考媒体判定统一改用与持久化守卫/`collectUrlOnlyImageUrls` 同口径的 `isReusableMediaUrl`（http(s) 绝对 URL 或站内 `/` 路径均可，blob:/data: 仍排除），覆盖 `web/js/marketing_agent.js` 中 7 处——`handleGeneratedResultRegenerate`（图片+视频重新生成，含 `audio_urls`/`video_urls` 附加条件）、`metaImageUrls`/`inferVideoImageModeFromMeta`/`restoreGenerationReferenceMedia`/`applyRestoredGenerationModel`（重新编辑恢复与模型推断）、`collectAgentMediaPayload`（验证回答媒体收集）、`sendMessageToApi`（agent 模式发送收集与最终校验；否则重新编辑恢复的相对路径参考图在发送时会被二次丢弃）。提交端无需转绝对 URL：`/api/image-edit` 的 `normalize_site_upload_image_url` 与 visual_drivers 消费链原生支持 `/upload/` 相对路径（host 无关）。回归测试：`web/tests/marketing_agent_regen_relative_ref.test.js`（相对路径走 image-edit、存量绝对 URL 不回归、无参考图退化文生图、blob/data 仍拦截、视频多参考相对路径）。

#### 任务恢复机制

页面刷新或切换会话时，系统通过以下机制恢复未完成的任务：

1. **`__PENDING_TASK__` 标记**：后端在 `chat_messages` 表中保存 `__PENDING_TASK__:{type}:{project_ids}` 标记（`message_type='pending_task'`）。写入方有两处——pm_agent 后端落库，以及前端直连模式经 `POST /session/{id}/message` 追加（该接口对 `__PENDING_TASK__` 开头内容统一存为 `pending_task`，与 pm_agent 路径一致；修复前存为 `normal`，导致 `replace_pending_task` 永远匹配 0 行只能 append 兜底）。这是内部恢复用行，前端解析后标为 `_isPendingTask`，模板不渲染；切回会话时不会把 `__PENDING_TASK__` 交给 Markdown（否则两侧 `__` 会被收成加粗的 `PENDING_TASK`）
2. **`recoverPendingTasks()`**：加载历史后先恢复 pending 轮询，再跑工作总结文本兜底，避免同一 `project_ids` 再插一条「生成中」。完成时优先替换 pending 消息（通过 `PUT /session/{id}/message/{message_id}`），替换失败则 fallback 追加新消息。追加前有服务端判重兜底：`POST /session/{id}/replace-pending-task` 未找到 pending 行时做两层判重——① `ChatMessagesModel.has_generated_result` 检查会话历史中是否已含该批 project 的结果卡片（匹配 `data-publish-tool-id="{pid}"` 属性或 `{pid}_` 文件名片段）；② `ChatMessagesModel.has_replaced_pending_task` 凭 pending 行幂等键（`pending:{session}:{event_type}:{sorted ids}`，pm_agent 建键）识别"pending 行已被替换为终态内容"——失败文案（"视频生成失败"）不含结果卡片 HTML，①识别不了，必须靠②兜住，否则恢复轮询会对已失败任务重复追加失败消息。任一命中返回 `duplicate: true`，前端视为已处理、跳过追加，防止跨页签双写或恢复流程重复触发时重复写入终态消息
3. **`sessionActiveTaskId` 注册表**：记录每个 session 的活跃 Agent task_id，切换回来时检查任务状态并重连 SSE
4. **`directGenerationTasks` / Agent 轮询注册表**：直接生成任务在内存中按任务实例跟踪 project_ids；Agent 图片/视频轮询按 `sessionId:type:project_ids` 去重，支持会话内恢复和并发任务隔离
5. **并发安全**：`clean-pending-tasks` 支持按 `task_type` + `project_ids` 精确清理，并发任务互不影响。轮询和 `recoverPendingTasks(sessionId)` 的 fallback 追加也必须显式传入原始 sessionId，避免用户切换会话后把上一会话的图片/视频结果写入当前会话。

### 模型选择

#### 图片模型

通过 `TaskConfig.getModelOptionsForCategory('text_to_image')` 动态加载，默认优先选择 Seedream 5.0。用户选择保存到 `localStorage`（`marketing_selected_image_model` 键），并通过 `POST /api/text-to-image-model` 同步到后端 `user_preferences` 表。

#### 视频模型

- **文生视频**：`TaskConfig.getModelOptionsForCategory('text_to_video')`
- **图生视频**：`TaskConfig.getModelOptionsForCategory('image_to_video')`，根据 `videoImageMode` 过滤支持的模型
- 模型偏好从后端 `GET /api/video-model` 获取，回退到 `localStorage`
- **驱动可用性过滤**：`initTaskConfig()` 先拉取 `GET /api/computing-power-config` 的 `driver_status`，文生图 / 图片编辑 / 文生视频 / 图生视频四个模型列表统一经 `TaskConfig.filterAvailableModelOptions` 过滤——某厂商驱动未配置（如未配置火山引擎 API Key）时，其模型（Seedream / Seedance 等）不在营销页显示，与 workflow / nodes / image_to_video 页面口径一致；接口失败时 `driver_status` 保持 `{}`，视为全部可用（不过滤）。若过滤后某分类为空，对应初始化恢复逻辑有空列表保护，不会选中不可用模型。
- 用户在 Agent 模式下切换视频模型时，前端 `syncVideoModelToBackend()` 会调用 `POST /api/video-model` 并携带完整 `video_preferences`（含 `model_name`、`ratio`、`duration`、`resolution`、`image_mode`、`enable_face_mask`），后端合并更新 `_video_preferences_cache`，确保 MCP 视频工具执行时读取到最新偏好
- **性价比 / 效果双轨切换**：视频模型列表（Agent 模式「其他设置」内联列表与非 Agent 模式底部弹窗两处）顶部提供与 LLM 模型一致的 `model-track-toggle` 按钮。Agent 模式下视频模型列表内联展开于模型选择按钮正下方、对话模型（LLM）选择之上。场景推导口径与模型列表过滤一致：无参考图 → `video.text_to_video`，首尾帧模式 → `video.image_to_video`，多参考模式 → `video.reference_to_video`（复用 `ModelCatalog.sceneForVideoImageMode`）。当前选中模型所处轨道由 `currentVideoTrack` 计算（优先读 `task_config` 下发的 `track` 字段，回退 `ModelCatalog.inferTrack`），点击按钮时 `selectVideoTrack()` 通过 `ModelCatalog.findTaskByTrack` 在当前列表中选中该轨道推荐模型（文生/图生视频：性价比 `minimax_h3`、效果 `seedance_2_0`；多参考：性价比 `minimax_h3_r2v`），并复用 `selectModel()` 完成偏好同步与持久化。选中 Grok、Happy Horse 等非推荐模型时两按钮均不高亮（custom）；若某轨道推荐模型不在当前过滤后的列表中，点击无动作。图片模式不显示该切换。

#### 模型选择状态

页面 UI 仍保持一个可见的模型选择器，但内部状态已拆分为图片模型和视频模型两套。`selectedImageModel` / `selectedImageModelKey` 保存生图选择，`selectedVideoModelName` / `selectedVideoModelKey` 保存生视频选择，`selectedModel` / `selectedModelKey` 仅作为当前模式的可写计算属性供模板和发送逻辑读取。用户在 Agent 模式下切换“生图 / 生视频”时，不会再用视频模型覆盖图片模型；`image_preferences.model_name` 始终取图片模型，`video_preferences.model_name` 始终取视频模型。

#### LLM 模型（Agent 模式）

调用 `GET /api/models` 加载所有可用 LLM 模型，支持 VL（视觉理解）和 Thinking（深度思考）标签。同名模型可能来自不同供应商，前端使用 `model_id + vendor_id` 作为唯一选择键，避免同名模型同时高亮。默认选择 `doubao-seed-2-0-lite` 时优先使用 `volcengine`，没有火山引擎配置时再回退到 `zjt_api` 或其他供应商。用户选择保存到 `localStorage`（`marketing_selected_llm_model_id` + `marketing_selected_llm_vendor_id` 键），发送消息时通过 `model`、`model_id`、`vendor_id` 字段传给后端。

### 图像比例选择

比例选项通过 `TaskConfig.getRatioOptions(modelKey)` 动态获取，支持的比例如下（定义在 `aspectRatioMap` 中）：

| 比例 | 可视化尺寸 |
|------|-----------|
| auto（智能） | 20x20 |
| 21:9 | 28x12 |
| 16:9 | 24x14 |
| 3:2 | 22x15 |
| 4:3 | 20x15 |
| 1:1 | 18x18 |
| 3:4 | 15x20 |
| 2:3 | 14x22 |
| 9:16 | 12x24 |

用户选择保存到 `localStorage`（`marketing_selected_ratio` 键），并通过 `POST /api/text-to-image-model` 同步到后端。全新用户没有保存偏好时，前端按当前生图模型的 `default_ratio` 初始化；默认 Seedream 5.0 使用 `9:16` 竖屏比例。

### 分辨率选择

图片模式下显示分辨率选项，通过 `TaskConfig.getSizeOptions(modelKey)` 动态获取。选项前自动添加 `auto`（自动根据模型选择最佳分辨率）。分辨率映射：`1K` -> `1K`，`2K` -> 高清 2K，`4K` -> 超清 4K，其余档位（如 Seedream 的 `3K`）按原样显示。重新编辑把落库档位映射回这些选项后再选中，再次发送时再映射回 `2K`/`3K`/`4K` 提交。

Agent 模式下，如果用户没有在本轮偏好、历史对话或明确指令中说明分辨率，专家不再向用户追问清晰度选项，而是直接选择当前模型支持的最低输出分辨率。例如模型支持 1K/2K/4K 时默认 1K，支持 2K/3K 时默认 2K。只有用户主动表达“高清”“大图”“印刷”“海报大图”等需求时，才按需求选择更高分辨率。

前端选择 `auto` 时会显式把 `resolution: "auto"` 同步到后端，用于覆盖旧的固定分辨率偏好；直接图片生成/编辑请求会在提交前将 `auto` 解析为当前模型支持的最低输出分辨率，避免落入接口层的通用 1K 默认值。

分辨率选项表示生成或编辑结果的目标输出清晰度，不用于校验用户上传原图的像素尺寸。例如 Seedream 5.0 支持 2K/3K 时，用户上传 1K 或普通尺寸照片仍可发起图片编辑；系统应将 2K/3K 作为 `image_size` 输出参数传递，而不是要求用户重新上传 2K/3K 原图。

### 输出格式选择（GPT Image 2.6）

图片模式下，若当前模型的 task-configs `params_schema` 配置了 `output_format`（`type === 'select'`，目前仅 GPT Image 2.6 系列），Agent 模式「自定义」设置面板和直连模式底部比例面板的图片分辨率附近会显示「输出格式」选项（`png`/`jpeg`/`webp`/`gif`/`svg`，选项与默认值以后端下发为准）。选中值由 `imageOutputFormat` ref 保存，切换模型时经 watcher 自动重置为该模型 schema 的 `default`（无 schema 的模型清空、不显示选择器）。

直连文生图请求（`/api/text-to-image`）在选中值非空时以 `extra_config={"output_format":"..."}` 随表单提交，由通用站点驱动透传上游；图片编辑（`/api/image-edit`）分支不支持 gif/svg，**不携带** `extra_config`。结果卡「重新生成」按 meta 回放：原任务 `meta.output_format` 有值时随重提请求携带（编辑任务同样不传）。`get-status` meta（`server.py::_build_task_meta_payload`）从 `ai_tools.extra_config` 解析 `output_format`/`quality` 字段返回。

### 视频时长和生成方式

#### 视频时长

通过 `TaskConfig` 的 `supported_durations` 动态获取，前端会在模型支持时长前追加 `auto`，默认选择 `auto`。直连视频提交时，`auto` 会解析为当前模型支持的最长时长；Agent 模式偏好中保留 `duration: "auto"`，语义为「不把创作意图锁死为固定秒数，由 LLM 按提示词灵活选档」（2026-12-04 变更，此前为「模型自动/优先最长」导致自动档恒出最长视频）：`api/script_writer.py` 注入 PM 上下文的 `[用户视频偏好]` 文案引导 LLM 按提示词内容与叙事需要选档（单镜头/简单画面选短档、多镜头/完整叙事才选长档、不默认最长），并显式传入视频工具的 `duration_seconds` 参数；`generate_text_to_video` / `image_to_video` 的 `duration_seconds` schema 描述同步声明该契约（固定时长=系统注入无需传入，auto=LLM 选定必传）。算力预估（`power_confirm._resolve_estimate_duration`）本就优先取工具入参 `duration_seconds`，LLM 显式传值后预估与实际扣费口径一致；LLM 未传时回退按模型最长档预估（高估兜底，避免低估扣费 surprises）。企业版解析器（`enterprise/tools/video_tools.py::_resolve_video_duration_seconds`，2026-12-06 补齐，此前偏好为 `auto` 时直接 `max(supported)`，LLM 传什么都被丢弃）的时长来源优先级为「界面固定时长偏好 > LLM 传入 > 模型默认时长」，最后吸附到模型支持档位：偏好为 `auto` 时采用 LLM 传入的 `duration_seconds`；LLM 未传（两个工具函数的 `duration_seconds` 默认值为 `None`）时回退 `default_duration` → 最小档位 → 兜底常量 `VIDEO_FALLBACK_DURATION_SECONDS`，与算力预估同序，因此未传时预估（最长档）高于实际提交。企业版专家 skill（`enterprise/skills/marketing-video/SKILL.md`）与 PM SOP（`sop-video-generation.md` 步骤 2.5）同步该语义，不再把 `auto` 表述为「最长时长」。

自定义面板中的时长控件按**数字档位数**自适应（不含 `auto`）：

| 数字档位数 | 模式 | 交互 |
|------------|------|------|
| ≤3（如 `5/8/10` 非连续） | 紧凑点选 | 「自动」与全部合法秒数一排铺开；无滚动条、无输入框；**不伪造**中间秒数 |
| ≥4（如 Seedance `5–15`） | 横滚 + 输入 | 「自动」固定左侧；中间横滚 chips；右侧数字输入，失焦/Enter 时吸附到最近合法秒数 |

合法值始终来自当前模型的 `supported_durations`，输入不得提交列表外整数。工具栏快捷时长下拉仍为纵向列表，本期未改。

#### 生成方式（videoImageMode）

视频模式下有图片时可选择：

| 模式 | key | 说明 |
|------|-----|------|
| 智能适配 | `auto` | **智能体模式默认**。不预设图片角色，由大模型根据用户意图与素材自动判定首尾帧或全能参考（详见下节） |
| 首尾帧 | `first_last_frame` | 第一张为首帧，第二张为尾帧（可选） |
| 全能参考 | `multi_reference` | 所有图片作为风格参考，上限按所选模型的 `max_multi_ref_images`（如 Seedance 2.5 最多 30 张，其余模型 3~10 张不等）；前后端均在提交前校验 |

##### 首尾帧/全能参考智能适配（auto，2026-11-28）

智能体模式下"生成方式"默认为 `auto`（智能适配），用户仍可手动切回首尾帧/全能参考强制指定。数据流：

1. **前端**：`videoImageMode = ref('auto')`（三值）。`auto` 状态下：模型列表不过滤（`currentModels` 展示全部图生视频模型）、`@主体`按钮可用、上传分支按参考图处理、`watch(videoImageMode)` 不切模型不裁图。`buildAgentVideoPreferences` 将 `auto` 原样写入 `video_preferences.image_mode` 下发。
2. **后端偏好注入**（`api/script_writer.py::create_agent_task`）：`[用户视频偏好]` 中 `image_mode=auto` 翻译为指令文案"图片模式: 智能适配（用户未指定，请根据用户意图与素材判断：控制起止画面选 first_last_frame，多素材融合参考选 multi_reference…）"；`_build_marketing_task_execution_context_sync` 在写执行上下文槽位前摘除 `auto`（`auto` 不是可落库的具体模式，避免污染 `save_profile`/快照）。
3. **LLM 判定**：`enterprise/skills/marketing-video/SKILL.md` 注意事项 9 提供意图判定表（参考视频/音频或图片>2 张 → 必须 multi_reference；用户偏好明确指定 → 遵循；控制起止画面/单图动起来 → first_last_frame；多图融合参考 → multi_reference；2 张图意图模糊 → 先 ask_user；无法判定 → 传 auto），工具 schema（`script_writer_core/mcp_tool.py::image_to_video`）同步该指引。
4. **工具层兜底**（`enterprise/tools/video_tools.py::image_to_video`）：调 `MediaGenerationPreferenceService.resolve_image_mode_for_materials(image_mode, image_count, has_reference_audio_video)` 归一化——`auto`/空值按素材形态落定（有参考音视频或图>2 张 → `multi_reference`，否则 `first_last_frame`）；显式 `first_last_frame` 与素材硬约束冲突（带参考音视频或图>2 张）时纠正为 `multi_reference`（INFO 日志记录，当次不报错保证提交成功）。归一化先于 `determine_mode`，保证模型槽位判定口径一致。

直连视频模式不提供 auto 选项：`videoImageModeDisplay` 计算属性在 `selectedType !== 'agent'` 且状态为 `auto` 时按素材形态显示落定后的具体模式，`/api/ai-app-run-image` 提交时经 `resolveConcreteVideoImageMode()` 落定具体值（避免接口层 422）；算力预估 context 同口径（2 张图按 `first_last_with_tail` 保守预估）。URL 参数 `?video_mode=auto` 合法（用于灵感页跳转智能体模式）。

**直连模式模型列表按落定模式过滤（2026-12-16 修复，事故会话 `866fb904`）**：此前 `currentModels` 在 `auto` 状态下一律展示全部图生视频模型（为智能体模式大模型判定设计），但直连提交会把 `auto` 落定为具体 `image_mode`，导致用户选中「万相3.0 (参考生)」（task 41，仅支持 `multi_reference`）后，提交却带 `first_last_frame`，后端 `validate_model` 抛出 `MODEL_INPUT_UNSUPPORTED`「模型 万相3.0 (参考生) 不支持首帧/首尾帧输入」。修复后：
- `currentModels` 在直连模式（`selectedType !== 'agent'`）且状态为 `auto` 时，先经 `resolveConcreteVideoImageMode()` 落定，再按落定模式过滤模型列表（与 `videoImageModeDisplay`、提交逻辑口径一致）；智能体模式 `auto` 仍展示全部模型。
- 新增 `watch(currentModels)` 兜底：直连视频模式下，若当前选中模型被过滤（典型场景为 Agent 模式残留的「参考生」模型切到直连首帧后不在列表中），自动切换到列表首个兼容模型，避免 `selectedVideoModelKey` 残留导致 `task_id` 与 `image_mode` 不匹配。

**直连视频模式生成模式选择器始终可见（2026-12-16 需求）**：此前工具栏「生成方式」选择器（`showVideoModeBtn`）要求 `hasMedia`（有图片）才显示，直连视频模式下看不到「首尾帧/多图参考」切换入口。调整后：
- `showVideoModeBtn`：直连视频模式（`selectedType === 'video'`）下始终显示生成模式选择器（二选一，不含 auto），不再要求 `hasMedia`；智能体模式保持有媒体才显示（含 auto 智能适配项）。
- 新增 `watch(selectedType)`：切入直连视频模式时，把 `videoImageMode` 从 `auto`（智能体模式默认值）经 `resolveConcreteVideoImageMode()` 落定为具体模式，与「首尾帧/多图参考」二选一 UI 语义一致，避免 `auto` 残留到提交/偏好同步环节；切回智能体模式不强制改回 `auto`（保留用户选择）。

### 素材输出语言（output_language）

自定义设置面板提供「输出语言」下拉，控制生成素材中呈现给观众的文字与口播语言（图片中的海报文案/招牌/包装文字、视频口播旁白/字幕、数字人播报文案、营销文案交付物）。选项：`自动（跟随界面语言）` / `中文` / `English` / `日本語` / `한국어` / `Español` / `自定义…`（自由输入，≤50 字符），选择持久化在 localStorage（`marketing_output_language` / `marketing_output_language_custom`）。

仅 Agent 模式生效：`sendMessageToApi()` 随 `/api/session/{session_id}/task` 请求体携带 `output_language`（`auto` 不传）；直连模式下用户自己编写提示词，语言自控。

后端 `create_agent_task`（`api/script_writer.py`）解析规则（`resolve_material_output_language`）：

| 场景 | 结果 |
|------|------|
| 显式选择语言 | 注入该语言（最高优先级） |
| `auto` + 界面语言 `en` | 回落注入 `English`（`MATERIAL_LANGUAGE_LOCALE_FALLBACK`） |
| `auto` + zh 系/未知界面语言 | 不注入，维持现状默认中文语境 |

命中后以 `OUTPUT_LANGUAGE_INSTRUCTION_TEMPLATE`（`config/constant.py`）拼成 `[输出语言要求]` 指令块追加到任务 user_message，随 `agent_tasks.user_message` 天然持久化（无需数据库迁移），由 PM Agent 在 `call_agent` 的 `task_description` 中传导给各专家。

注意与请求体 `language` 字段的语义分离：`language` 是 UI 界面语言（`zjt_locale`），控制 agent 对话回复语言；`output_language` 只控制素材语言。

Prompt 侧配套规则（`[输出语言要求]` 优先于「提示词用英文」默认规则；提示词可继续用英文编写，但其中引用的画面文字与口播内容须按指定语言原样书写）：

- 主仓库：`agents/skills/marketing-video/SKILL.md`（占位版）、`agents/skills/marketing-image/SKILL.md`、`agents/skills/marketing-pm/SKILL.md`（PM 传导要求）、`script_writer_core/mcp_tool.py` 的 `generate_text_to_video` 工具 schema
- enterprise（实际生效，独立一份）：`enterprise/skills/marketing-video/SKILL.md`（含本地生活口播旁白语言跟随输出语言）、`enterprise/sops/sop-video-generation.md`（需求收集与委托模板）、`enterprise/sops/sop-video-clone.md`（克隆中文指令模板保持不变，输出语言仅影响口播/字幕文案）

### 文件上传

#### Agent 对话模式

支持同时上传多种媒体文件：

| 类型 | 最大数量 | 大小限制 | 时长限制 | 说明 |
|------|----------|----------|----------|------|
| 图片 | 9 张 | 10MB（`upload.max_image_size_mb`） | - | 上传到 `/api/upload-agent-image` 获取 HTTP URL |
| 视频 | 3 个 | 50MB（`upload.max_video_size_mb`） | 总时长平台上限 30 秒（`upload.max_video_duration_seconds`） | 前端按 480px 目标短边和 409600 最低总像素转码后上传到 `/api/upload-agent-video` |
| 音频 | 5 个 | 20MB（`upload.max_audio_size_mb`） | 总时长平台上限 30 秒（`upload.max_video_duration_seconds`） | 上传到 `/api/upload-agent-audio` |

音视频实际时长上限取平台配置与所选模型最大生成时长的较小值。文件选择、拖拽和粘贴统一走 `processSelectedFiles`；独立参考图入口同样执行图片大小校验。后端拒绝上传时，页面优先展示具体原因。

除文件选择和拖拽外，支持直接粘贴剪贴板媒体文件（截图/视频/音频，文件管理器多选复制后可一次粘贴多张/多个，Agent 对话模式按各自上限累积：图片 9 张、视频 3 个、音频 5 个）。实现要点：`marketing_agent.js` 在 `document` 上全局监听 `paste` 事件（`handleDocumentPaste`），由 `extractClipboardMediaFiles` 从 `clipboardData` 提取 `kind === 'file'` 且 MIME 为 `image/*`/`video/*`/`audio/*` 的文件；因 Chromium 在 Windows 从文件管理器复制多文件时文件列表只在 `files` 暴露而 `items` 可能为空（chromium:41071856），提取时合并 `files` 与 `items` 两个来源并按 名字|大小|修改时间 去重；截图等来源的 File 常缺少文件名扩展名，图片按扩展名白名单、音视频按"名字无扩展名"判断，命中时按 MIME 映射重建带扩展名的 File（`clipboard_<时间戳>_<序号>.<ext>`）。提取到媒体时拦截默认粘贴行为并走统一上传链路 `processSelectedFiles`（与文件选择/拖拽共用的校验与上传逻辑，数量、格式、大小、时长限制一致；非 Agent 模式按既有规则只取第一个文件）；剪贴板无媒体文件时不干预，纯文本/富文本粘贴行为不变。注意系统剪贴板同一时刻只保存最后一次复制的内容：逐个复制的文件需逐个粘贴累积，"一次粘贴多个"依赖源端一次性放入多文件（如文件管理器多选复制）。视频粘贴同样经过压缩（Canvas+MediaRecorder）与上传链路，要求页面处于前台（浏览器对后台标签页会暂停视频播放导致压缩失败，与文件选择上传行为一致）。页面卸载时随 `onUnmounted` 移除监听。

#### Agent 视频模式

支持上传参考图（首尾帧/全能参考）、参考视频和参考音频。图片上传到 `/api/upload-agent-image`，通过 `image_urls` 字段传给后端。
切换视频模型时已上传图片的保留规则按模式区分：仅首尾帧模式下切到 `supports_last_frame=false` 的模型才裁剪到 1 张主图；全能参考模式切模型不删除参考图（该模式下模型天然不使用尾帧，`supports_last_frame` 与参考图数量无关，上限由各模型 `max_multi_ref_images` 在上传时限制）。
Agent 视频模式下，主图和后续参考图都会等待上传完成并转换为 HTTP URL；发送给后端时按输入区显示顺序去重收集到 `image_urls`，避免 blob 预览地址或未上传完成的参考图遗漏。
当前页面即时渲染的用户气泡统一通过 `collectCurrentMessageMedia()` 收集媒体，再由 `buildUserMessageContent()` 渲染；图片、视频、音频模式和 Agent 模式不再分别拼接预览 HTML。Agent 发送给后端的 `image_urls`、`video_urls`、`audio_urls` 也复用同一媒体集合，确保即时显示、请求 payload 和后端保存的增强版用户消息尽量一致。

**媒体入库持久化守卫**（修复"上传中发送 → 刷新后图片丢失"）：消息内容会经 `/api/session/{id}/message` 原样落库，`blob:`/`data:` 本地预览地址刷新后失效，因此落库内容永不携带这类地址，三层防御：

1. `renderMediaPreview()`（`buildUserMessageContent` 唯一的媒体渲染出口）以 `isReusableMediaUrl()` 守卫：url 不可持久化（blob:/data:）时输出占位文本 `media_not_persisted_hint`（"（媒体上传未完成，未能保存）"），不输出 `<img>/<video>/<audio>` 标签；
2. `handleSend` 在 image/video 模式（agent 模式原有守卫不变）发送前限时等待图片上传完成（`waitForAgentImagesUploaded(10000)`），超时不阻断发送（生成请求走文件直传不依赖 serverUrl），未就绪图片由第 1 层落为占位文本；`submitVerificationAnswer`（验证回答不经 handleSend）同样先限时等待，减少 `collectAgentMediaPayload` 静默过滤未上传图导致模型少收图；
3. `appendMessageToBackend()` 入口经 `stripNonPersistentMediaTags()` 兜底清洗：src 为 blob:/data: 的 img/video/audio 标签一律替换为占位文本，拦截任何绕过上游守卫的路径。

纯视频参考文件上传到 `/api/upload-agent-video`，只进入 `video_urls` 流程，不会设置图片上传状态，也不会触发图片 HTTP URL 等待。

会话历史从 `chat_messages` 恢复时依赖媒体标签重新渲染图片、视频和音频。`/api/session/{session_id}/task` 写入用户消息时必须把上传接口返回的 URL 拼入 `[图片N]（URL: ... thumb: ...）`、`[视频N]（URL: ...）`、`[音频N]（URL: ...）` 标签后再落库；上传接口已经根据 `server.is_local` 决定返回本地 URL 还是 CDN URL，历史持久化层只保存返回值，不重新判断或改写 CDN。

生成状态轮询和 Agent SSE 流使用连续失败保护。图片/视频状态轮询、Agent 图片/视频轮询，以及 SSE 连接错误/超时在同一任务上连续失败 3 次后，会停止对应定时器或断开流，并清理活跃任务归属，避免对话区持续追加“请求超时，请稍后重试”之类的错误气泡。

#### 图片/视频模式

图片直接通过 `FormData` 上传到 `/api/text-to-image` 或 `/api/image-edit`。有本地文件，或重新编辑带回的参考图 URL 时走图片编辑（URL 放在 `ref_image_urls`）；否则走文生图。视频上传到 `/api/ai-app-run-image`（图生视频）或 `/api/ai-app-run`（文生视频）。重新编辑带回的参考图没有 File 对象，图生视频按 URL 列表提交 `image_urls`。图片/视频模式发送用户消息前同样限时等待图片上传完成；未就绪媒体在落库消息中以占位文本呈现（见上文"媒体入库持久化守卫"），不影响生成请求本身（参考图以文件本体随 FormData 直传）。

#### 视频压缩

使用 `VIDEO_COMPRESSOR` 模块（Canvas + MediaRecorder 方案）：

- 目标短边：480px；若总像素低于 409600，会按原比例补足到下游参考视频最低要求
- 帧率：24fps
- 视频码率：1.5Mbps
- 压缩阈值：文件 > 10MB、短边 > 480px、总像素 < 409600 或超过最大时长
- 支持 WebM (VP9/VP8) 和 MP4 格式
- 超过最大时长的视频自动截断
- **0 字节产物降级重试与回退**：个别浏览器（实测 360极速浏览器）的 MediaRecorder `isTypeSupported` 通过但编码器实际不吐数据（VP9 硬编静默失败，采集正常 `drewFrames>0` 但 `recordedBytes=0`），录制结果为 0 字节 Blob。处理链：首选编码 0 字节 → `vp8RetryMime()` 降级 VP8 变体重录一次 → 仍 0 字节则 `buildRecorderResult()` 回退上传原始文件（`compressed: false`，后端 `/api/upload-agent-video` 校验兜底）；关键节点（编码支持表、录制开始/停止、帧绘制计数、产物字节数、降级重试）均有 `[VideoCompressor]` 前缀的 console 日志便于定位
- 后端 `/api/upload-agent-video` 对空文件、ffprobe 无法解析（损坏）的视频一律 400 拒绝并删除落盘文件，不再跳过校验当成功放行（曾致 0 字节 webm 入库 → 下游 ffmpeg EBML 解析失败 → 视频编辑任务缺参考视频被火山 400）

#### @ 引用系统

输入框支持 `@` 触发媒体引用下拉框，列出已上传的媒体文件。选中后插入引用标签到文本中，支持模糊搜索过滤。`mentionDropdown` 状态管理下拉框的显示、查询和选中索引。

**资产胶囊镜像层**：@ 选择共享资产库图片后，输入框中以「缩略图 + 名称」胶囊直观呈现引用（纯文本 textarea 无法内嵌图片，由 `web/js/marketing_mention_chips.js` 在 textarea 上方盖同字距透明镜像层，把 `@资产:{id}` token 文本位置盖成胶囊，机制同 storyboard 的 `chat_mention_chips.js`）。选中下拉条目时 `insertMention` 先经 `MAMentionChips.register` 注入资产池（零请求），`inputText` watcher（`syncMentionChips`）幂等重渲染镜像层——发送清空、URL 参数/meta.prompt 恢复等所有赋值路径都经 watcher 覆盖。胶囊支持悬停大图预览（`data-hover-preview`）、点击定位光标到 token 之后、原子删除（退格整枚删除、token 中间插入被阻止）、折行截断自动独占一行；历史恢复等池外 token 走 `AssetLibrary.api('/assets/{id}')` 详情兜底，每 id 只尝试一次，失败退化纯文本。底层文本仍是 token 本身，提交链路（`handleSend` → `resolveMentionTokens`）不变。

**LLM 图片工具仅接受本站相对路径**：@ 引用还原出的 `/upload/...` 相对路径进入对话后，`edit_image` / `validate_image_url`（角色/场景/道具 reference_image）等图片工具只接受本站 `/upload/` 资源并统一归一化为相对路径（`normalize_site_upload_image_url`），不再要求 http/https 绝对 URL——绝对 URL 形态会诱发 LLM 被拒后拼造域名前缀（13572 事故），`/api/image-edit` 落库前同样归一化防止绝对 URL 随「重新编辑/重新生成」回灌扩散。详见 docs/backend/asset_library.md §5。

### 算力显示

#### 余额显示

顶部栏右侧显示算力余额，每 30-45 秒随机间隔自动刷新（`startComputingPowerRefresh`）。余额根据数值自动变色：

| 余额范围 | CSS 类 | 颜色 |
|----------|--------|------|
| < 100 | `.low-power` | 红色 |
| 100-999 | `.medium-power` | 黄色 |
| >= 1000 | `.high-power` | 绿色 |

点击余额打开算力日志弹窗（iframe 加载 `/computing_power_logs.html`）。

#### 消耗预估

输入区右侧根据当前选中模型和参数实时计算本次操作的算力消耗，使用 `TaskConfig.getComputingPower()` 方法。

#### 算力充值

算力日志弹窗中点击"算力充值"按钮打开充值弹窗：

1. 调用 `GET /api/recharge/packages` 加载套餐列表
2. 用户选择套餐后调用 `POST /api/recharge/wechat-pay` 创建支付订单
3. 通过第三方 QR 码服务生成微信支付二维码
4. 支持自动检测到账

### i18n 国际化

使用自研 i18n 框架（`i18n-core.js`），支持：

- Vue 模板中的 `$t('key')` 翻译
- JS 代码中的 `window.t('key')` 翻译
- 带参数的翻译：`$t('duration_seconds', { dur: 5 })` -> `5秒`
- DOM 属性的 `data-i18n` 自动翻译
- 语言切换器组件（`i18n-switcher.js`）

翻译文件位于 `web/i18n/locales/zh-CN/marketing_agent.json`，共约 215 个翻译键，覆盖页面标题、导航、侧边栏、输入区、模型选择、错误提示等所有用户可见文本。

## API 接口列表

### 会话管理

> 统一鉴权（P0 安全修复）：会话端点均要求 `Authorization: Bearer <auth_token>`，
> 服务端以 token 解析出的 user_id 做属主校验；请求体中的 user_id 仅做一致性
> 校验（与登录身份不一致返回 403）。详见 `docs/backend/auth_unification.md`。

| 端点 | 方法 | 说明 | 请求参数 |
|------|------|------|----------|
| `/api/session/create` | POST | 创建新会话 | `{ user_id, world_id, auth_token, session_type: 2 }` |
| `/api/sessions` | GET | 获取会话列表（须登录，user_id 与登录身份一致，否则 403） | `?user_id=&world_id=&session_type=2&limit=50` |
| `/api/session/{session_id}/history` | GET | 获取会话历史 | Headers: `Authorization`, `X-User-Id` |
| `/api/session/{session_id}/message` | POST | 追加消息到会话 | `{ role, content }` |
| `/api/session/{session_id}/title` | PUT | 更新会话标题 | `{ title }` |
| `/api/session/{session_id}` | DELETE | 删除会话（软删除） | - |
| `/api/session/{session_id}/latest-task` | GET | 获取最新活跃任务 | - |
| `/api/session/{session_id}/clean-pending-tasks` | POST | 精确清理 pending task 标记 | `{ task_type?, project_ids? }`（不传则清理全部） |
| `/api/session/{session_id}/message/{message_id}` | PUT | 更新消息内容（pending→结果替换） | `{ content, message_type? }` |

### 智能体任务

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/session/{session_id}/task` | POST | 创建 Agent 任务 |
| `/api/task/{task_id}/stream` | GET (SSE) | 流式获取任务消息 |
| `/api/task/{task_id}/status` | GET | 查询任务状态 |
| `/api/verification/{verification_id}` | POST | 提交人工验证回答 |

#### 任务创建请求体

```json
{
  "message": "用户输入文本",
  "auth_token": "认证令牌",
  "image_urls": ["http://..."],
  "video_urls": ["http://..."],
  "audio_urls": ["http://..."],
  "model": "LLM模型名称",
  "model_id": 1,
  "vendor_id": 1,
  "image_preferences": {
    "ratio": "9:16",
    "model_name": "Seedream 5.0",
    "resolution": "2K"
  },
  "video_preferences": {
    "ratio": "16:9",
    "duration": 5,
    "image_mode": "first_last_frame",
    "model_name": "可灵 2.0",
    "task_id": 1
  }
}
```

Agent 模式下，`image_preferences.ratio`、`image_preferences.resolution` 会在创建任务时同步写入后端图片偏好，后续专家调用 `generate_text_to_image` / `edit_image` 工具时会由工具层强制应用当前偏好。`ratio: "auto"` 也会被保存，表示本次任务不强制覆盖专家或模型默认比例。图片编辑场景中，`image_preferences.resolution` 只代表输出结果的目标分辨率；专家不应因为输入原图分辨率低于该值而中断任务或要求用户重传高清原图。如果没有有效的 `image_preferences.resolution`，也没有历史/本轮文本分辨率要求，专家应直接使用当前模型支持的最低输出分辨率，不触发 `ask_user`。

Agent 对话模式即使当前自定义面板停留在“图片”，前端也会随 `/api/session/{session_id}/task` 携带 `video_preferences`，让 PM Agent 能看到用户历史生视频模型、比例、时长和图片模式偏好。前端按本轮真实上传媒体判断模型类别：有图片 URL、参考视频或参考音频时使用图生视频历史模型（`marketing_selected_i2v_model`），都没有时使用文生视频历史模型（`marketing_selected_t2v_model`）。后端在旧客户端未传 `video_preferences` 时，会从 `get_video_preferences(user_id, world_id)` 读取历史视频偏好并追加 `[用户视频偏好]`。

`video_preferences.enable_face_mask` 由「是否处理人脸」勾选状态（`processFace`）和上述图生视频判定共同决定：只传参考视频/音频（视频克隆场景，无图片）时同样视为图生视频，勾选后会携带 `enable_face_mask: true`，后端据此为 Seedance 2.0 / Fast / Mini / 2.5 创建 `face_mask` pipeline step（RUNNINGHUB_FACE_MASK 视频人脸遮盖预处理）。`syncVideoModelToBackend()` 切换视频模型同步偏好时采用同一判定口径。

视频时长选择支持 `auto`。在前端偏好和 Agent 上下文中，`auto` 表示不把创作意图锁死为 5 秒；直连视频提交时，`auto` 会解析为当前模型支持的最长时长，避免底层接口收到非数字时长；Agent 模式下企业版 `video_tools` 在偏好为 `auto` 时采用 LLM 按提示词选定并传入的 `duration_seconds`（详见上文「视频时长」一节），LLM 未传时回退模型默认时长。本地生活营销视频如果选择 3/5/8 秒，但内容包含门店/产品/卖点/口播/BGM/音效/店招等完整信息，PM Agent 应提醒用户改为 `auto`（由 AI 按内容需要选定时长）或更长的固定时长；只有用户明确坚持短时长时，才压缩为单一核心镜头。

### 媒体上传

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/upload-agent-image` | POST | 上传 Agent 图片，返回 HTTP URL |
| `/api/upload-agent-video` | POST | 上传 Agent 视频 |
| `/api/upload-agent-audio` | POST | 上传 Agent 音频 |

### 生成任务

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/text-to-image` | POST | 文生图 |
| `/api/image-edit` | POST | 图生图/图片编辑 |
| `/api/ai-app-run` | POST | 文生视频 |
| `/api/ai-app-run-image` | POST | 图生视频 |
| `/api/get-status/{project_ids}` | GET | 查询生成任务状态 |

### 模型和配置

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/system/task-configs` | GET | 获取任务配置（模型/算力/比例等） |
| `/api/system/server-config` | GET | 获取服务器配置（文件大小限制等） |
| `/api/models` | GET | 获取可用 LLM 模型列表 |
| `/api/video-model` | GET | 获取用户视频模型偏好 |
| `/api/video-model` | POST | 设置视频模型偏好（含 task_id + video_preferences 完整字段） |
| `/api/text-to-image-model` | POST | 同步图片模型偏好到后端 |

### 用户和算力

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/user/computing_power` | GET | 查询算力余额 |
| `/api/user/computing_power_logs` | GET | 查询算力日志 |
| `/api/recharge/packages` | GET | 获取充值套餐列表 |
| `/api/recharge/wechat-pay` | POST | 创建微信支付订单 |

## 认证与登录跳转

### 登录状态检查

页面初始化时检查 `localStorage` 中的 `user_id` 和 `auth_token`，如果缺失则自动跳转到登录页面。

### 401 自动跳转

所有带 `Authorization` 头的 API 请求均通过 `checkAuthResponse()` 函数统一检查 HTTP 状态码。当后端返回 `401`（未授权/token 过期）时，自动跳转到登录页面并携带当前页面路径，登录成功后可跳回原页面。

跳转目标格式：`/index.html?redirect_url={当前页面路径}`

`index.html` 已内置 `redirect_url` 参数支持：
1. 解析 `redirect_url` 参数并保存到 `localStorage` 的 `redirect_after_login`
2. 未登录时自动弹出登录窗口
3. 登录成功后检查 `redirect_after_login`，存在则跳转到指定路径

### 世界观

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/worlds` | GET | 获取世界列表 |
| `/api/worlds` | POST | 创建世界 |

## 前端依赖库

| 文件 | 用途 |
|------|------|
| `web/js/vue.global.prod.js` | Vue 3 生产版 |
| `web/js/axios.min.js` | HTTP 客户端 |
| `web/js/marked.min.js` | Markdown 解析器 |
| `web/js/task_config.js` | 任务配置统一管理模块 |
| `web/js/video_compressor.js` | 前端视频压缩模块 |
| `web/css/github.min.css` | 代码高亮主题 |
| `web/i18n/i18n-core.js` | i18n 核心模块 |
| `web/i18n/i18n-vue-plugin.js` | i18n Vue 插件 |
| `web/i18n/i18n-dom.js` | i18n DOM 翻译 |
| `web/i18n/i18n-switcher.js` | 语言切换器组件 |

## 配置项

### localStorage 键

| 键名 | 用途 | 示例值 |
|------|------|--------|
| `creation_mode` | 当前创作模式 | `marketing` |
| `marketing_sessions` | 本地会话历史缓存 | JSON 数组 |
| `marketing_selected_image_model` | 用户选择的图片模型名称 | `Seedream 5.0` |
| `marketing_selected_image_model_key` | 用户选择的图片模型 key | `seedream_5` |
| `marketing_selected_t2v_model` | 文生视频模型名称 | `可灵 2.0` |
| `marketing_selected_i2v_model` | 图生视频模型名称 | `可灵 2.0` |
| `marketing_selected_ratio` | 用户选择的比例 | `9:16` |
| `marketing_selected_llm_model_id` | LLM 模型 ID | `1` |
| `marketing_selected_llm_vendor_id` | LLM 供应商 ID | `1` |
| `marketing_media_type` | Agent 模式的生成偏好 | `image` / `video` |
| `auth_token` | 认证令牌 | JWT token |
| `user_id` | 用户 ID | 数字字符串 |
| `phone` | 用户手机号 | 手机号 |

### 服务端配置（`/api/system/server-config`）

| 字段 | 默认值 | 说明 |
|------|--------|------|
| `max_image_size_mb` | 10 | 图片上传**生效**大小限制（MB）= min(动态配置 `upload.max_image_size_mb`, 安全硬上限 20MB) |
| `max_video_size_mb` | 50 | 视频上传**生效**大小限制（MB）= min(动态配置 `upload.max_video_size_mb`, 安全硬上限 200MB) |
| `max_audio_size_mb` | 20 | 音频上传**生效**大小限制（MB）= min(动态配置 `upload.max_audio_size_mb`, 安全硬上限 50MB)，前端所有音频入口与后端共用该配置 |
| `max_video_duration_seconds` | 30 | 视频/音频上传总时长的平台级上限（秒）；前端实际生效上限 = min(该配置, 所选视频模型 `supported_durations` 最大值)，未选模型或模型无时长档位时取该配置值（如 Seedance 2.5 支持 30s 生成，克隆参考视频可传至 30s；10s 模型则限制为 10s） |
| `is_enterprise` | false | 是否为商业版 |

### 前端常量

| 常量 | 值 | 说明 |
|------|-----|------|
| `AGENT_IMAGE_MAX_COUNT` | 9 | Agent 模式最大图片数 |
| `AGENT_VIDEO_MAX_COUNT` | 3 | Agent 模式最大视频数 |
| `AGENT_AUDIO_MAX_COUNT` | 5 | Agent 模式最大音频数 |
| `VIDEO_COMPRESSOR.TARGET_SHORT_EDGE` | 480 | 视频压缩目标短边（px） |
| `VIDEO_COMPRESSOR.MIN_REFERENCE_VIDEO_PIXELS` | 409600 | 参考视频最低总像素数 |
| `VIDEO_COMPRESSOR.FPS` | 24 | 视频压缩帧率 |
| `VIDEO_COMPRESSOR.VIDEO_BITRATE` | 1500000 | 视频压缩码率（bps） |

## 样式与主题

### 主题色变量（CSS 自定义属性）

定义于 `web/css/marketing_agent.css` 的 `:root` 中：

```css
--bg-primary: #f5f5f5;         /* 主背景 */
--bg-secondary: #ffffff;       /* 卡片/输入框背景 */
--bg-sidebar: #fafafa;         /* 侧边栏背景 */
--accent-color: #00a8e6;       /* 主题色（亮蓝） */
--accent-hover: #0095cc;       /* 主题色悬停 */
--accent-light: #e6f7ff;       /* 主题色浅底 */
--user-bubble: #e6f7ff;        /* 用户气泡背景 */
--ai-bubble: #ffffff;          /* AI 气泡背景 */
--text-primary: #1a1a1a;       /* 主文本 */
--text-secondary: #666666;     /* 次要文本 */
--text-muted: #999999;         /* 弱化文本 */
--border-color: #e8e8e8;       /* 边框 */
--shadow: 0 2px 8px rgba(0,0,0,0.06);
--radius-sm: 8px;
--radius-md: 12px;
--radius-lg: 16px;
--header-height: 56px;
--sidebar-width: 260px;
```

### 下拉菜单和弹窗

所有下拉菜单（类型选择、模型选择、比例选择等）采用统一的向上弹出定位（`position: absolute; bottom: 100%`），带 `fadeInUp` 动画。大面板弹窗使用 `box-shadow: 0 -8px 32px` 阴影。

## 与其他模块的关系

### 世界观系统

营销智能体使用固定 `world_id = '1'`，复用 `script_writer` 的世界观基础设施。会话通过 `session_type: 2` 区分营销模式和短剧模式（`session_type: 1`）。

### 算力系统

- 模型选择时通过 `TaskConfig.getComputingPower()` 实时预估消耗
- 发送消息时后端扣减算力，SSE 流结束后前端刷新余额
- 算力不足时后端返回错误，前端提示充值

### PM Agent 后端

Agent 模式的消息通过 PM Agent（`pm_agent.py`）处理：

- PM Agent 根据用户意图委托专家（如 `marketing-image` 专家生图）
- 专家返回结果后，PM Agent 自动提取图片 URL 并注入对话历史（多模态消息）
- PM Agent 通过 `call_agent` 委托专家时会透传本次任务的 `image_urls`、`audio_urls`、`video_urls`；专家会以 `[图片N]`、`[音频N]`、`[视频N]` 标签注入上下文，避免数字人等任务只知道"用户已提供音频"但拿不到真实 URL
- **图片标签不等于图片内容**：注入专家上下文的 `[图片N]（URL: ...，注意：此为图片地址文本，不包含图片内容）` 只是地址文本，LLM 看不到图片本身。需要看图的专家（`image-understanding`）必须先调用 `fetch_image_as_base64(image_url)`，工具成功后 base64 图片才会作为多模态 user 消息注入对话（`expert_agent.py` 的 deferred 多模态注入机制）。2026-09-01 修复：此前 `image-understanding/SKILL.md` 残留旧设计的"正常情况下你能直接看到图片内容"表述（旧版曾直接注入 base64，2026-05-19 提交 20ef0a68 改为按需工具获取），导致模型不调工具就编造图片描述（实际为大虾面被描述成"红烧牛肉面"）；现 SKILL.md、工具描述与标签文案三处均已明确"分析前必须先获取图片数据"。2026-09-09 起，注入历史的图片只保留最近 `EXPERT_HISTORY_MAX_IMAGES`（默认 6）张，更旧的 `image_url` 会被 `ExpertAgent._prune_history_images()` 替换为文本占位（防止多图累积击穿 VL 模型上下文，事故见 `docs/backend/incidents/2026-09-09-asset-readiness-context-overflow.md`）
- Agent 前端发送任务前会等待音频上传完成，并只把真实 HTTP 音频 URL 写入 `audio_urls`；上传完成后会同步更新 `mediaItems.serverUrl` 和 `mediaItems.fileUrl`
- 数字人 RunningHub v1 驱动提交 node 185 的音频前会检查音频地址：`localhost`、内网地址和本地文件路径会先上传到 RunningHub 文件存储，并改用返回的 `openapi/...` fileName；已经是 `openapi/...` 的 RunningHub 文件名会直接复用，公网 URL 保持原值
- 通过 `ask_user` 工具实现向用户提问的交互
- 专家通过 `script_writer_core/config/agents_config.json` 中的 `expert_type` 声明所属模式；剧本 PM 只允许 `script` 类型专家，营销 PM 只允许 `marketing` 类型专家
- `call_agent.AgentName` 的工具枚举会按当前 PM 的 `allowed_expert_types` 动态过滤，`_handle_agent_call()` 也会做后端校验，避免营销模式误调用剧本专家或反向串线
- 营销视频克隆必须走 `sop-video-clone` 并委托 `marketing-video`；数字人口播必须走 `sop-digital-human` 并委托 `digital-human-creator`，且数字人专家必须实际调用 `generate_digital_human` 并返回非空 `project_ids` 才算提交成功
- 营销视频克隆当前支持 Seedance2.0、Seedance2.0 Fast、Seedance2.0 Mini（seedance2.0-mini）、Seedance 2.5（seedance2.5）、Seedance 2.5 Flash（seedance2.5-flash）、Seedance 2.6（seedance2.6）、Seedance 2.6 Flash（seedance2.6-flash）、MiniMax H3 参考生视频（MiniMax H3 / minimax_h3-r2v）和万相3.0 参考生视频（wan3_r2v，2026-11-12 加入，参考视频硬上限：最多 5 段且总时长 ≤15 秒、参考总时长+输出时长 ≤30 秒）；白名单单一事实来源为 `config/unified_config.py::VIDEO_CLONE_DRIVER_KEYS`。用户选择普通 MiniMax H3（首尾帧）做克隆时，由 `resolve_video_clone_task_config` 自动改用 MiniMax H3 参考生视频；选择万相3.0 文生视频时自动改用万相3.0 参考生视频（`VIDEO_CLONE_FAMILY_FALLBACK`）。创建营销任务时，界面选中的视频模型会写入全部兼容 video 槽位（含 `video.reference_to_video`），`image_to_video` 工具优先使用 `model_source=request` 的快照，避免参考槽里初始化留下的 MiniMax H3 覆盖界面上的 Seedance 2.5。专家提示词必须通过 `video_urls` 传入参考视频。人脸遮盖对 Seedance 2.0 / Fast / Mini / 2.5 / 2.5 Flash / 2.6 / 2.6 Flash 显示「是否处理人脸」（`SEEDANCE_FACE_MASK_DRIVER_KEYS`，不含 MiniMax H3）；克隆提示词基线**不含**「将人脸位置的黑色方框修改为真人人脸」句，该句由 seedance 系 driver 在执行时按 pipeline steps 的素材实际遮盖状态动态决定：volcengine / oversea / kkidc（消费遮盖结果，画面有黑框）自动追加，huimengi（网关 `human_review` 自动处理人脸，使用原始素材）自动移除，保证供应商轮换（跨实现方重试）下提示词与素材状态始终一致。公共逻辑位于 `task/visual_drivers/face_mask_prompt.py`，常量为 `config/constant.py::FaceMaskPromptConstants`。Seedance 2.5 克隆（带参考视频）时驱动将 `ratio` 改为 `adaptive`、`duration` 改为 `-1`，输出跟随参考视频，避免火山 `TaskTypeConstraint`。

### 任务失败通知大模型（2026-11-12）

营销会话的图片/视频生成任务到达 FAILED 终态（企业版换供应商重试耗尽、无可用候选）后，失败原因会回传给发起会话的大模型，由 PM 主动向用户解释并按 SOP 引导（音频版权失败 → 询问是否去音轨重试）。此前终态失败只有前端轮询 `reason` 展示，大模型完全不知道任务失败（用户追问"为什么失败"时模型无上下文）。

**通知文案按任务类型分流（2026-11-25）**：`notify_agent_task_failure` 通过 `_resolve_media_kind` 将 `ai_tools.id` → `ai_tools.type` → `UnifiedTaskConfig.category` → `config/constant.py::TASK_FAILURE_NOTIFY_MEDIA_KIND_BY_CATEGORY` 解析为媒体类型，图片任务出"图片生成任务"称呼与图片向建议选项（更换参考图片/修改描述重试），视频任务出"视频生成任务"与视频向选项（更换素材/去音轨重试）；数字人、音频等未登记分类与任何解析异常均回落中性文案"生成任务"，不影响通知触发。此前文案把任务名硬编码为"视频生成任务"，生图任务失败时 PM 被误导去追问视频处理（事故会话 `ffefba7a`）。

- **钩子**：`task/visual_task.py::register_agent_failure_notifier`（仿 `register_enterprise_failure_handler` 注册模式）。`_handle_task_failure` 在社区版 FAILED 落库 CAS 获胜后以 daemon 线程调用通知器；企业版重试接管的任务（进 WAITING_BEFORE_FINISH）提前 return 不会触发——只有真正终态失败才通知。社区版不注册，零影响。
- **通知器**：`enterprise/services/agent_failure_notifier.py::notify_agent_task_failure`。project_id → session_id 反查走 chat_messages pending 行的幂等键 `pending:{session_id}:{event_type}:{ids}`（前端 `replace_pending_task` 原位替换 content 后幂等键仍保留），兜底查未替换行的 `__PENDING_TASK__` content；仅 `session_type=2`（营销会话）注入；防重复标记 `task-failed-notify:{project_id}` 随消息文本落库。
- **触发一轮**：通知器内部 HTTP 自调用 `POST /api/session/{session_id}/task`（复用完整建任务链路：消息落库、SSE、PM daemon 线程执行），auth_token 取 `chat_sessions.auth_token` 走 Authorization 头（X3 红线：不拼 URL）。大模型读到 `[系统通知] {任务称呼}（ID: xxx）生成失败：{reason}`（任务称呼按类型分流，见上）后按 SOP 引导用户。
- **去音轨重试**：`enterprise/tools/video_tools.py::strip_reference_audio`（LLM 可见工具）。ffmpeg `-c:v copy -an` 流复制去音轨（不重编码），本系统 `/upload/` URL 直接本地映射、远程 URL 下载临时文件（try/finally 清理）；本地环境直出 `/upload/marketing/video/strip_audio/` URL，生产上传 CDN（30 天签名，失败降级本地 URL）。大模型用新 URL 作为 `video_urls` 重新提交克隆。超时常量 `config/constant.py::STRIP_AUDIO_*`。
- 测试：`tests/task/test_agent_failure_notifier.py`（钩子注册/异常吞掉/反查双通道/营销过滤/幂等跳过/Authorization 头断言）。

- 本地生活营销视频（餐饮、酒旅、旅游、丽人、休闲娱乐、到店零售、生活服务等）仍走 `sop-video-generation` 并委托 `marketing-video`。此类视频推荐 10~15秒，且推荐使用 Seedance2.0、Seedance2.0 Fast、Seedance2.0 Mini（seedance2.0-mini），因为该系列更适合完整短视频叙事，并能更好表达 BGM、TTS 口播和音效
- Seedance2.0 系列是普通本地生活视频的推荐模型，不是全局硬限制。若用户当前选择其他视频模型，PM Agent 可以提醒效果差异，但不能拒绝、不得拒绝继续调用当前模型；只有视频克隆等明确限制场景才按硬限制处理
- 本地生活视频提示词由 `enterprise/skills/marketing-video/SKILL.md` 组织为画面提示词、口播旁白、BGM 与音效提示、店招/品牌文字要求；涉及中文店名、中文口播和招牌文字时可使用中文结构化提示词，避免翻译破坏品牌信息
- 本地生活视频的追问应优先收集店名、主推菜品、核心卖点和参考图片，而不是默认询问通用画风。餐饮、酒旅、旅游等场景默认真实实拍；只有用户明确要求卡通、插画、二次元等特殊表达时，才继续确认非真实风格。需要提供风格选项时，应使用 `真实探店感`、`暖色食欲感`、`高级精致感`、`烟火气市井感`、`清爽干净感` 等营销语义。
- 图生视频必须以真实上传媒体为准。用户在 `ask_user` 中选择“有参考图片”只代表意图，不代表系统已经拿到图片；只有验证回答或任务上下文中存在真实 `[图片N]（URL: ...）` 标签，或 `image_urls` 非空时，才能按图生视频委托。若 `image_urls` 为 null/空，必须提醒用户上传图片或确认改用文生视频，不得把 `https://example.com/...` 这类占位 URL 当作参考图提交。工具层的 `enterprise/tools/video_tools.py::image_to_video` 会在提交 `/api/ai-app-run-image` 前对图片 URL 做轻量级真实性校验：先拒绝示例域名占位 URL，再用短超时 HEAD 探测图片是否可访问；HEAD 不支持时退化为 Range GET 获取 1 字节，探测失败则不提交任务。
- 数字人口播缺少用户音频时，专家应调用通用 `generate_reference_audio` 生成参考音频；数字人专家不暴露角色耦合的 `generate_character_reference_audio`
- 火山 TTS 未配置时，数字人口播降级用预置 mp3 + IndexTTS。文件在 `web/voice_presets/`，本地解析必须带 `web` 前缀（与角色套用预置音色一致）
- `confirm_digital_human` 在 H3 返回 `project_id` 后才消费草案。配置缺失、素材读取失败或 H3 提交失败会放回原草案，同一 `draft_id` 可再确认；成功后不可重复出片。草案仍是 30 分钟内存 TTL
- **数字人默认模型为 wan2.2**（2026-09-30 确认）。`generate_digital_human`（`script_writer_core/mcp_tool.py`）在 DIGITAL_HUMAN 分类下优先选 `TaskTypeId.DIGITAL_HUMAN`（id=13），并把所选 `task_id` 透传给 `/api/digital-human`（接口支持 `task_id` Form 参数，白名单 13=wan2.2 / 35=MiniMax H3，默认 13）。**⚠️ 音频语义差异，禁止默认切到 H3/LTX2.3 等其他数字人**：wan2.2 的 `audio_url` 是「参考音频」（只提取音色，口播内容由 `text` 驱动）；MiniMax H3 等的 `audio_url` 是「驱动说话的音频」（音频本身即最终声音）。本链路传入的音频是按口播文本合成的通用参考音频，只有 wan2.2 的语义匹配（曾于 2026-09-30 短暂默认 H3，当日确认语义不匹配后切回，事故会话 `10eb0496`）
- **数字人口播时长自动路由（2026-10-16 v2：H3 单段/分段拼接，LTX2.3 撤下）**：两段式链路（`prepare_digital_human_draft` + `confirm_digital_human`，见 `script_writer_core/digital_human_tts_tools.py`）按口播时长自动选择生成方式——**≤15 秒走 MiniMax H3 单段**（档位 4-15）；**15 秒以上走 H3 分段拼接**（段数随时长增加，600s 异常兜底上限）（端点 `/api/digital-human-minimax-h3` 新增 `segment_audio` 多文件 + `segment_durations` JSON，confirm 侧按静音切分音频对齐整数秒，driver 侧不再有分段流水线——端点按段创建**标准任务**（各段独立计费/重试/退费，角色图统一首帧 + **固定镜头提示词** `SEGMENTED_MOTION_PROMPT` 保证段间构图一致），再由 `compose_job` 编排器（`task/compose_task.py`）聚合段状态、缺口补段并 ffmpeg 拼接成片，对外 `project_id = compose_<id>`，见 `docs/digital_human_compose_job_plan.md`）；**超 30 秒拒绝**并提示拆分文案分段生成。**LTX2.3 数字人不再参与营销路由**（效果问题：画面失真、尾部唇动无声），模型与 `/api/digital-human-v2` 端点保留供画布使用。路由阈值常量在 `config/constant.py`（`DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS=15` / `DIGITAL_HUMAN_SEGMENT_MAX_TOTAL_SECONDS=600` / `DIGITAL_HUMAN_SEGMENT_LENGTH_SECONDS=15` / `DIGITAL_HUMAN_WAN22_MAX_TEXT_SECONDS=10`）。时长来源优先级：TTS 实测 > 用户直供音频补 probe（`probe_audio_duration`）> 文案长度估算（4 字/秒）。草案新增 `model_task_type` / `routing_reason` / `segment_mode` / `billable_duration` / `video_computing_power` / `effective_motion_prompt` 字段，confirm 对缺 `model_task_type` 的存量草案缺省按 H3 单段提交（升级兼容）。分段模式的预计耗时按每段 4~10 分钟给出区间（总耗时 = 段数×4 ~ 段数×10，常量 `DIGITAL_HUMAN_SEGMENT_EST_MINUTES_MIN` / `DIGITAL_HUMAN_SEGMENT_EST_MINUTES_MAX`）。设计文档：`docs/marketing_agent_digital_human_duration_routing_plan.md`
- **数字人分辨率改用档位参数（2026-10-21，事故会话 `d0fa692f`：LLM 把用户偏好「720P」误当 `max_edge=720` 像素传入，720 像素实为 480P 档，成片最长边只有约 720px）**：`prepare_digital_human_draft` 的 `max_edge` 裸像素参数改为 `resolution` 档位参数（480P/720P/1080P，默认 720P），服务端统一按 `StoryboardDigitalHumanConstants.RESOLUTION_TO_MAX_EDGE` 映射最长边（480P→720 / 720P→1280 / 1080P→1920，与故事板数字人同口径），工具 schema 与 SKILL/SOP 同步写明「档位与像素值同名不同义」。旧 `max_edge` 像素参数仍兼容（720/1280/1920 归位为对应档位），草案新增 `resolution` 字段，message 回显「分辨率：720P（最长边 1280）」便于向用户展示正确档位
- **数字人支持用户上传音频作音色参考（2026-12-02，事故会话 `d66446d3`：用户说「参考这个音色@音频1」并给口播文案，专家把音色参考音频当驱动音频传入 `audio_url`，TTS 被跳过，数字人复述了音频台词而非口播文案）**：`prepare_digital_human_draft` 新增 `reference_audio_url` 参数——用户想用上传音频的音色说口播文案时传入，经自建 IndexTTS 克隆该音色朗读 `script_text`（零 TTS 字符算力，合成走 `_synthesize_clone_from_user_audio`，本地路径解析复用 `_resolve_local_media_path`）；与 `audio_url`（驱动音频，人物复述音频内容）互斥，同时传入直接报错。工具 schema、`digital-human-creator` SKILL 规则 2 与 `sop-digital-human.md` 判定矩阵同步写明两种语义区分。回归测试：`tests/agents/test_digital_human_tts_tools.py`
- **数字人任务必须推 `video_task_submitted`**（2026-09-30 修复，事故会话 `5847bc38`）：`pm_agent.py::_resolve_generation_task_event` 的视频类专家清单为 `marketing-video` / `article-to-video` / `digital-human-creator`。此前数字人视频被推成 `image_task_submitted`，前端按图片轮询，任务完成后拿不到图片 URL，把 pending 行替换成"图片生成失败，请稍后重试"——视频实际已生成但从未展示。前端 `extractProjectIdsFromText` 同步兼容 `project_ids：12548`（复数键 + 中文冒号）格式，SSE 事件丢失时兜底恢复也能提取到数字人总结里的 project_ids
- **数字人 image_url 臆造路径防御**（2026-09-30，事故会话 `3c746a8d`：PM 只写"project_id:12555 的图"，专家臆造 `/upload/project/12555.png` 传入，格式校验通过但文件不存在，任务在驱动上传图片环节 4 秒内 SYSTEM 失败）。修复：`generate_digital_human` 的 `_resolve_digital_human_image_url`（`script_writer_core/mcp_tool.py`）对本地路径（`/` 或 `upload/` 开头）先做项目根下存在性校验，不存在的路径自动提取数字查 `ai_tools.result_url` 纠正为真实图片地址；解析不到立即报错并引导调用 `check_image_status`（该工具已加入数字人专家 allowed_tools 与 SKILL）。公网 URL 保持直通（存在性由驱动下载环节校验）。SOP 同步规定 PM 委托时人物图片必须写真实 URL 或明确让专家先查 `check_image_status`。2026-10-09 收紧（#5）：查库纠正只认定向模式（`/upload/project/{id}`、`project_id` 引用、缓存文件名 `{id}_时间戳` 前缀），路径中随机数字串（如年份 2026）不再用于查库，且命中记录的 `result_url` 必须是图片扩展名——防误配无关记录静默换图
- **状态轮询工具内置等待与死循环豁免**（2026-09-30，事故会话 `3d07080b`：专家每 3~4 秒轮询一次 `check_reference_audio_status`，连续 3 次相同签名被 `ExpertAgent._check_progress` 误判死循环并优雅关闭，而 RunningHub TTS 44 秒后才完成，`generate_digital_human` 从未提交）。双保险修复：
  1. `check_reference_audio_status` / `check_image_status`（`script_writer_core/mcp_tool.py::_wait_for_terminal_task_status`）在任务仍为 `queued/processing` 时服务端同步等待并重查（最长 `AGENT_CHECK_TOOL_WAIT_SECONDS`（2026-11-30 起 20s→60s，排队场景下单次调用更可能直接拿到终态，避免专家失去耐心误发 ask_user 打断创作），间隔 `AGENT_CHECK_TOOL_POLL_INTERVAL_SECONDS`（3s→5s）），单次调用尽量拿到终态，返回 `processing` 时附引导文案（明确「排队可能需要数分钟，继续查询即可，不要向用户提问」）；agent 循环跑在 task_manager 的 daemon 线程，同步 sleep 不阻塞事件循环。2026-12-21 起 `get_task_status` 同样接入该等待（此前即时返回，15 轮≈14 秒即被误判"任务异常卡住"而单图实际需 70-120 秒，见 `docs/image/grid_image_generation_logic.md`）
  2. `ExpertAgent._check_progress` 豁免"纯状态轮询"轮次（本轮全部工具为 `check_*_status`/`get_task_status` 且结果无 error、仍在进行中）：不计入 `consecutive_no_progress`，改由独立上限 `AGENT_STATUS_POLL_MAX_ROUNDS`=15 轮约束（常量见 `config/constant.py`）
  3. 提示词同步：PM 侧（`marketing-pm/SKILL.md` 与 `sop-digital-human.md`）规定专家总结无 `project_ids`（任务未提交）时必须如实告知用户卡点并给出后续选项，严禁承诺"系统会自动处理后续流程"（前端自动轮询展示只对已提交任务生效）；数字人专家 SKILL 说明轮询工具会自动等待约 20 秒

### 用户偏好同步

用户在前端选择的图片模型、比例、分辨率等偏好通过 API 同步到后端 `user_preferences` 数据库表，确保跨设备/会话的一致性。

Agent 对话任务还会在 `/api/session/{session_id}/task` 入口同步本次请求携带的 `image_preferences`，避免只把“9:16”等偏好写入提示词、但专家实际调用生图工具时仍读取旧偏好。该同步只影响生成/编辑工具的输出参数，不表示上传图片必须与所选分辨率一致。分辨率缺省时按最低可用输出分辨率执行，避免为了清晰度选项反复向用户确认。LLM 调用日志会输出 `Agent` 与 `Agent scope` 字段，可在 `llm.log` 中按 `Agent scope: expert` 或具体专家 ID 筛选专家智能体；OpenAI 兼容模型返回的 `reasoning_content` 会按日志截断规则记录正文，便于排查专家决策过程。

## 灵感发布页（Inspiration）

灵感页（`/marketing-inspiration`，由 `web/marketing_inspiration.html` + `web/js/marketing_inspiration.js` + `web/css/marketing_inspiration.css` 实现）展示已审核通过的公开作品（`marketing_publications` 表），支持瀑布流浏览、Lightbox 详情、"做同款/用作参考图"（携带参数跳转到生成页），以及上传参考图直接发起 Agent 创作。后台灵感审核（`web/admin.html` 营销审核表）视频缩略图用 `max-width/max-height: 100%` + `object-fit: contain`，竖屏用 `loadedmetadata` 把容器改成真实宽高比，避免固定 96×96 + `cover` 裁掉上下。

> 首页（`web/index.html`）在营销模式下点击"开始创作"横幅（`handleStartCreation`）即跳转到本页（`/marketing-inspiration?user_id=...`），灵感页左侧导航再进入生成对话页 `/marketing-agent`。

灵感页上传参考图的大小预检统一读 `/api/system/server-config` 下发的生效上限（图片 = min(动态配置 `upload.max_image_size_mb`, 安全硬上限 20MB)，视频 = min(`upload.max_video_size_mb`, 200MB)），不再写死 100MB；拉取失败退回与后端一致的默认值（图片 10MB / 视频 50MB）。

### 发布与资产固化

用户在生成页将 `ai_tools` 记录"发布为灵感"时，`POST /api/marketing-publications` 触发 `MarketingPublicationAssetService.promote_assets`：

1. 将生成结果、参考图、参考音视频从临时缓存（`/upload/cache/...`、`/upload/temp/...`）复制到长期目录 `/upload/marketing_publications/{publication_id}/`，避免缓存过期导致链接失效。
2. 为每个固化文件创建一条 `media_file_mapping` 记录（`entity_type=6`、`policy_code=never_expire`、`label` 区分 result/reference/audio/video）。
3. 发布时写入数据库的仍是**本地路径**（`result_url`/`cover_url` 指向 `/upload/marketing_publications/...`）。

### CDN 透明加速

灵感页图片/视频统一通过 `server.py` 的 `cdn_redirect_middleware`（约第 391 行）提供 CDN 访问，前端无需感知 URL 变化：

- 浏览器请求任意 `/upload/*.{媒体扩展名}` 时，中间件按 `local_path_hash` 查 `media_file_mapping`；若记录已有 `cloud_path`，则 302 重定向到新鲜的七牛签名 URL（28 小时有效），否则直接返回本地文件。
- `promote_assets` 在创建映射后，通过守护线程 fire-and-forget 调用 `CDNUtil.trigger_cdn_upload` 触发异步上传。因发布接口为 async 端点，此处用独立守护线程而非直接调用，避免 `trigger_cdn_upload` 内部 `ThreadPoolExecutor` 阻塞事件循环（遵守 CLAUDE.md 规则 1：Web 接口不得阻塞）。
- 上传是否触发受 `server.auto_upload_to_cdn` 配置门控：未启用时只建映射不上传，中间件也直接走本地文件，行为与无 CDN 一致。

> 设计说明：**无需在 API 层（`list_public`/`to_dict`）替换 CDN URL**。这与 `ai_tools` 的处理方式一致（保持本地路径，依赖中间件透明重定向）。在 API 层每次生成签名 URL 既冗余又会绕过中间件统一的刷新逻辑。

### 做同款/参考图跳转

Lightbox 中"做同款"调用 `GET /api/marketing-inspirations/{id}/template` 获取参数快照与输入媒体（注意：模板返回的是参考图/参考视频，**不包含**生成的结果本身），再跳转到生成页；"用作参考图"将作品 URL 作为参考图带入 Agent 模式。跳转前对 `src` 做绝对 URL 判断（`/^https?:\/\//`），避免已是完整 URL 时重复拼接 `window.location.origin`。

## 文件清单

| 文件路径 | 类型 | 说明 |
|----------|------|------|
| `web/marketing_agent.html` | 页面 | 营销智能体对话页面（Vue 3 SPA） |
| `web/js/marketing_agent.js` | 脚本 | 对话页逻辑：轮询、媒体渲染、`proxyImageUrl`/`proxyDownloadUrl` 图床刷新 |
| `web/css/marketing_agent.css` | 样式 | 对话页面样式（浅色主题，约 1460 行） |
| `web/js/task_config.js` | 脚本 | 任务配置统一管理模块 |
| `web/js/video_compressor.js` | 脚本 | 前端视频压缩模块（Canvas + MediaRecorder） |
| `web/i18n/locales/zh-CN/marketing_agent.json` | 翻译 | 中文翻译文件（约 215 个键） |
| `web/i18n/locales/en/marketing_agent.json` | 翻译 | 英文翻译文件 |
| `server.py` | 路由 | `/marketing-agent` 静态页面路由（约第 8281 行）；`cdn_redirect_middleware`（约第 391 行）为 `/upload/` 媒体提供透明 CDN 重定向 |
| `api/script_writer.py` | API | 会话管理、任务创建、流式响应、文件上传等 API |
| `api/marketing_publications.py` | API | 灵感发布/审核/列表/模板等接口（`/api/marketing-publications`、`/api/marketing-inspirations`） |
| `model/marketing_publications.py` | 模型 | `marketing_publications` 表模型与查询 |
| `services/marketing_publication_asset_service.py` | 服务 | 发布时资产固化（复制到长期目录）+ 异步触发 CDN 上传 |
| `web/marketing_inspiration.html` | 页面 | 灵感瀑布流页面 |
| `web/js/marketing_inspiration.js` | 脚本 | 灵感页交互（瀑布流、Lightbox、工具栏、做同款/参考图跳转） |
| `web/css/marketing_inspiration.css` | 样式 | 灵感页专用样式 |
| `web/i18n/locales/{zh-CN,en}/marketing_inspiration.json` | 翻译 | 灵感页国际化文案 |
| `web/index.html` | 页面 | 模式选择弹窗入口 |

### 图床图片签名刷新

当 `server.auto_upload_to_cdn=true` 且 `server.is_local=false` 时，营销智能体页不会把图床图片的过期签名 URL 直接写死给 `<img>` 使用。`web/js/marketing_agent.js` 中的 `proxyImageUrl()` 会将外部 HTTP/HTTPS 图片包装为 `/api/proxy-image?url=...`；后端 `proxy_image` 接口识别 CDN 域名后重新生成签名并 302 到新鲜 URL，非 CDN 外链则使用异步 `httpx.AsyncClient` 代理读取，避免在 Web 接口中阻塞事件循环。视频结果播放走 `proxyDownloadUrl()` → `/api/download`，同样由后端重签名后 302。放大图的「下载」不走这颗 cookie 跳转，而调用 `web/js/download_attachment.js` 的 `downloadWithAuth`：`Authorization` 头请求 `/api/download?format=json`，再跳到返回的 CDN `redirect_url`。

生成结果卡片、历史 Markdown 图片/视频、以及历史中已保存的 `generated-image` HTML 都会在渲染时经过代理。这样旧会话重新打开、图床签名超时或点击放大时，媒体仍会自动走代理刷新并显示。轮询完成时若已拿到结果 URL，`hasGeneratedImageResult` / `hasGeneratedVideoResult` 只按 URL 去重，避免把日期路径里的 `/2026` 误判成已展示的任务 ID，从而把新结果从界面删掉。

## 视频分辨率选择

`web/marketing_agent.html` 在直接“视频生成”模式和 Agent 模式的视频设置区都会根据当前视频模型展示分辨率选项；状态、默认值降级和提交逻辑位于 `web/js/marketing_agent.js`。

- 选项来源优先使用 `TaskConfig.getVideoResolutionOptions(selectedModelKey)`，保证 `seedance_2_0_image_to_video`、`seedance_2_0_fast_image_to_video`、`seedance_2_0_mini_image_to_video` 等完整模型 key 能直接读取后端统一配置下发的 `supported_video_resolutions`。
- 默认值优先使用 `TaskConfig.getDefaultVideoResolution(selectedModelKey)`，无默认值时回退到模型配置缓存里的 `default_video_resolution` 或第一项。
- 普通“生成视频”底部比例设置面板在视频模式下显示视频分辨率按钮组；图片模式仍显示图片分辨率。提交视频任务时使用 `selectedVideoResolution` 作为 `resolution` 参数。
- Agent 视频对话任务会把同一分辨率写入 `video_preferences.resolution`，后端视频工具据此透传到实际 `/api/ai-app-run` 或 `/api/ai-app-run-image` 请求。
- Seedance 2.0 Fast / Mini 展示 `480P`、`720P`；Seedance 2.0 标准版展示 `480P`、`720P`、`1080P`、`4K`，具体支持范围以 `config/unified_config.py` 的实现方配置为准。

## 媒体模型偏好隔离

营销页使用 `marketing_ui` 下五个独立槽位：文生图、图片编辑、文生视频、图生视频、参考视频。当前模型下拉框会按真实输入切换槽位；选择结果通过 `GET/PUT /api/marketing/media-preferences` 持久化，不再让文生/编辑或普通/参考视频共享一个运行时模型值。

每次创建 Agent 任务时，五个槽位全部写入 `agent_tasks.execution_context_json.generation_snapshots`。工具按真实输入选槽位并强制覆盖 `task_type`，最终快照同时写入 `ai_tools.extra_config.generation_snapshot`。任务提交后再修改界面偏好不会影响运行中任务。

视频模式下 `hasUploadedImage` 由 true→false（用户删图，或发送成功后 `clearAllMedia` 清空媒体）时，选中模型按以下顺序落定，避免界面被"自动换模型"：

1. 当前模型本身在文生视频列表（双分类，如 Seedance 2.5）→ 保留用户选择；
2. 否则优先同家族文生模型（`findSameFamilyTextToVideoModel`：如 MiniMax H3 首尾帧 `minimax_h3_image_to_video` → MiniMax H3 (文生) `minimax_h3_text_to_video`），避免直接落到 `video.text_to_video` 槽位偏好而跨厂商跳模型（事故：用户选 MiniMax H3 点生成后界面被换成槽位偏好的 Seedance 2.5，实际生成仍是 MiniMax H3）；
3. 无家族匹配才回退：槽位偏好 → `localStorage marketing_selected_t2v_model` → 列表第一项。
