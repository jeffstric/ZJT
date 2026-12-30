# 前端内容违规识别与提醒弹框（P2 兜底层）

> 上层设计见 `docs/image/content_moderation_error_design.md`（方案 A+D）。
> 本文档记录 2026-08-30 基于 30 天真实日志的特征提取，以及前端「内容违规提醒」的落地实现。

## 1. 日志证据（/nas/tmp/api_request_log/ 2026-08-01 ~ 2026-08-30，270MB / 30 文件）

任务级失败藏在 `data.state` / `data.msg` / `message` / `error_message` 字段中（顶层 `code`/`msg` 恒为成功）。
30 天内各供应商内容审核拒绝话术及出现次数：

| 供应商 / 渠道 | 原始话术（节选） | 30 天次数 | 携带字段 |
|---|---|---|---|
| Grok（grok-video-channel / grok_huimengi_v1） | `Content security audit did not pass \| 内容安全审查未通过` | 5225 | `error_message` |
| Gemini duomi（gemini_duomi_v1） | `任务执行失败: gemini blocked: finish_reason:STOP (candidate stopped before producing an image)` | 29 | `data.msg` |
| GPT Image（duomi_gpt_image / gpt_image_common_site） | `Your request was rejected by the safety system. (request id: ...)` | 29 | `data.msg` / `message` |
| Gemini 网关 | `Gemini image generation blocked [IMAGE_OTHER]: ...copyright or trademark...` | 28 | `message` |
| Gemini 网关 | `The generated images appear to be unsafe. Try modifying the prompts or the seeds.` | 62+20 | `message` / 其它字段 |
| Gemini 网关 | `Gemini image generation blocked [IMAGE_SAFETY]: ...` | 10 | `message` |
| Gemini 网关 | `Gemini image generation blocked [PROHIBITED_CONTENT / IMAGE_PROHIBITED_CONTENT]` | 5+2 | `message` |
| 火山 Seedream / Seedance | `InputImageSensitiveContentDetected.PrivacyInformation: The input image may contain real person.` | 数十 | `data.msg` |
| 火山 Seedance | `InputVideoSensitiveContentDetected(.PrivacyInformation): ...sensitive information...` / `OutputVideoSensitiveContentDetected` | 数十 | `data.msg` |
| 火山 Seedance | `OutputAudioSensitiveContentDetected.PolicyViolation`（版权） | 少量 | `data.msg` |
| Gemini duomi | `任务执行失败: sensitive_words_detected` / `任务执行失败: The provided prompt is considered unsafe...` | 1+1 | `data.msg` |

**必须排除的误报**（同为任务失败，但不是内容违规）：

- `AI服务繁忙，请稍后重试` / `抱歉，系统繁忙，请稍后重试` / `抱歉，任务处理遇到了一点小问题`
- `图片大小超过 10MB` / `exceeds limit (N > 10485760)`
- `Total reference images and elements cannot exceed 4, got 5.`
- `模型 grok-video-channel 并发上限(10)已达` / `无可用渠道` / `APIKEY_TASK_NOT_FOUND`
- `图片下载HTTP错误` / `The model load is too high` / `未知原因,可能是当前官方算力问题`

**特别注意**：原始日志中 `blocked` / `审核` / `拦截` / `违规` 的裸命中大量来自**用户提示词正文**
（如 "roads blocked by debris"）。因此英文特征只匹配完整短语（`generation blocked`、`safety system` 等），
绝不允许裸 `blocked` 作为触发词。

## 2. 前端模块：`web/js/content_violation.js`

普通 `<script>`（非 ES module），video_workflow 与 storyboard 两个页面共用，挂载 `window.ContentViolation`：

| API | 说明 |
|---|---|
| `isViolation(text)` | 是否命中内容违规特征。优先走后端友好文案快速通道（`内容审核未通过` 前缀），再匹配英文/中文特征表 |
| `describe(text)` | 生成友好中文文案；非违规返回 `null`；已是「内容审核未通过…」开头的不二次包裹。模板与后端 `_SOURCE_HINT_MESSAGES` 同源（prompt / reference_image / output / copyright / general 五类），并解析 `safety_violations=[...]` 与 Gemini `[REASON]` 标签为中文；HappyWan `DataInspectionFailed` 额外展示供应商错误码及数字 HTTP 状态码 |
| `notify(key, text, opts)` | 命中违规时弹出「⚠️ 内容违规提醒」弹框（友好文案 + 可展开的原始错误 + 「我知道了」按钮，z-index 100001，样式自注入无外部依赖）；返回是否实际弹出 |
| `_resetForTest()` | 测试辅助：重置去重状态 |

### 2.1 去重（防连环弹窗）

- **同 key 冷却**：同一任务/分镜资产（key 如 `wf:{project_id}`、`sb:{scene_id}:video`）120s 内只提醒一次；
- **全局冷却**：任意两个弹框间隔 8s，批量生成（几十个分镜同时失败）不会连环弹；
- key 表超过 500 条时整体清空（冷却语义等价于全部过期，防内存增长）。

### 2.2 特征表与后端同源

英文特征（小写匹配）：`safety system` / `safety policy` / `safety_violations` / `moderation_blocked` /
`invalid_prompt` / `content policy` / `content_filter` / `content moderation` / `content security` /
`data_inspection_failed` / `sensitive content` / `sensitive information` / `sensitivecontent` /
`sensitive_words` / `image generation blocked` / `generation was stopped` / `generation blocked` /
`candidate stopped before producing` / `prohibited content` / `prohibited material` / `policy violation` /
`image_safety` / `image_other` / `image_prohibited` / `copyright` / `trademark` / `appear(s) to be unsafe` /
`considered unsafe` / `real person` / `gemini blocked`。

中文特征：`内容审核` / `内容安全` / `敏感内容` / `敏感信息` / `违禁` / `违规` / `审核未通过` / `审核不通过` / `版权` / `商标`。

### 2.3 HappyWan 绿网审核原因与错误码（2026-12-28）

数据宝 HappyWan 的异步失败响应可能把完整错误对象放进 `output.message` 字符串：

```json
{"name":"DataInspectionFailed","code":400,"message":"Green net check rejected image (input)","internal_name":"DataInspectionError"}
```

后端 `extract_api_error_fields` 解析该 JSON，并组合 `name` 与数字 HTTP `code`；`classify_content_moderation` 识别 `datainspectionfailed` / `green net check` 和输入图片来源。前端 `ContentViolation.describe` 对历史未归一数据执行同样兜底，最终展示：

```text
内容审核未通过：参考图片包含敏感内容，请更换参考图后重试（错误码：DataInspectionFailed / 400）
```

HTTP 状态码只接受三位数字，不拼接上游其他不可信字段。原始 JSON 仍可在违规弹框的「查看原始错误信息」中查看。

## 3. 接入点

### 3.1 video_workflow.html（工作流页）

- `video_workflow.html`：在 `api.js` 之前加载 `<script src="/js/content_violation.js">`；
- **2026-09-03 起本页不再弹「内容违规提醒」弹框**：节点上的行内失败文案已能完整展示违规原因，
  弹框属重复打扰。`web/js/api.js` `checkVideoStatus` 中的 `notifyContentViolations` 及
  `image_node.js` / `image_to_video_node.js` 提交 catch 中的 `notify` 调用均已移除；
- `web/js/nodes.js` `friendlyContentModerationMessage`：委托 `window.ContentViolation.describe`（特征表更完整、文案与后端严格对齐），
  模块不存在时（如 Vitest 环境）回退本地规则。节点上的 `✗ 生成失败: …` 行内文案因此也自动获得新特征覆盖。

### 3.2 storyboard.html（故事板页，此前无任何审核处理，失败候选只显示「生成失败」）

- `storyboard.html`：module 引导前加载 `content_violation.js` 普通 script；
- `web/js/storyboard/polling.js` `applyTaskStatus`（4s 分镜任务轮询）：
  记录 `scene.firstFrameError / lastFrameError / videoError`，候选项 `upsertSceneCandidateFromTask` 记录 `candidate.error`；
- `web/js/storyboard/render.js` `renderCandidatePlaceholder(status, kind, error)`：
  失败且命中违规时占位符文案为「生成失败：内容违规」，`title` 悬浮展示友好原因；
  `assetBadge` / `mediaFrame` / `renderTimelineMediaFrame` 失败态命中违规时显示「内容违规」红色变体；
- 提交/智能体流错误经 `notify()`（alert）或聊天气泡直接展示错误文案。

### 3.3 marketing_agent.html（营销助手页）

- `marketing_agent.html`：在 `task_config.js` 之后加载 `content_violation.js`（早于 `marketing_agent.js`）；
- `web/js/marketing_agent.js` `describeFailedTasks(tasks, type)`：任务失败收口。取失败任务的 `reason/error`，
  命中违规时返回红色气泡文案（`ContentViolation.describe` 友好文案，缺失时回退 i18n `generation_violation`），
  否则返回通用失败文案。
  覆盖 5 个失败分支：`checkDirectGenerationStatus`（直出图/视频 anyFailed）、`checkImageStatus`、
  `checkVideoStatus`、Agent 图片/视频轮询（`allDone` 且无结果 URL）；
- `describeSubmitViolation(raw, type)`：提交阶段 catch 用。图片提交 catch、视频提交 catch、
  `sendMessageToApi` catch 命中违规时返回气泡红色违规文案，否则返回 `null` 走原通用文案；
- **XSS 防护（两层）**：上述两个函数的文案最终经 `v-html`（`renderMarkdown`）渲染，
  拼接 `<span>` 前必须 `escapeHtml` 整体转义；来源侧 `content_violation.js`
  `extractLabels` 对白名单外的未知标签做字符净化（仅保留字母/数字/-/_/空格），
  防止上游错误消息中的 HTML 片段透传进 innerHTML 通道（回归用例见
  `web/tests/content_violation.test.js`「未知标签净化」）；
- i18n：`zh-CN/en marketing_agent.json` 新增 `generation_violation` 键（describe 缺失时的违规兜底文案）。

### 3.4 弹窗策略（2026-09-03 起）

三个页面均**不再弹出「内容违规提醒」模态框**——违规信息已通过节点行内文案 / 分镜候选占位符与角标 /
聊天气泡红色文案展示，弹窗属重复打扰。`content_violation.js` 的 `notify/showModal` 能力保留在模块中
（含冷却去重与单测），页面侧全部改为行内展示；模态框在原文与友好文案相同（后端已归一改写）时
也不再重复展示「查看原始错误信息」。

## 4. 后端规则补齐（`utils/content_moderation_error.py`）

按「后端归一为主」原则，把 30 天日志中**未被改写**的 duomi/Gemini 话术补入 `_MODERATION_MESSAGE_MARKERS`：

- `sensitive_words`（`任务执行失败: sensitive_words_detected`）
- `unsafe`（`The generated images appear to be unsafe.` / `The provided prompt is considered unsafe...`）
- `content security`（`Content security audit did not pass` 纯英文形态）
- `gemini blocked` / `candidate stopped before producing`（`gemini blocked: finish_reason:STOP ...`）

来源提示（`_MESSAGE_SOURCE_HINTS` prompt 段）同步新增 `sensitive_words` / `considered unsafe` /
`candidate stopped before producing`，保证上述样本落「提示词」类文案而非通用类。
修复前约 33 次/月的 duomi 违规会以原始英文透传到前端，修复后全部归一为「内容审核未通过…」中文。

## 5. 测试

- 前端：`web/tests/content_violation.test.js`（56 用例）—— 30 天日志全部真实话术的正例、
  繁忙/限额/基础设施错误的反例（含提示词正文 `blocked` 误报用例）、`describe` 五类文案模板、
  弹框渲染/关闭/去重冷却/回调。
- 后端：`tests/utils/test_content_moderation_error.py` 新增 `TestDuomiAndGrokLogPatterns`（8 用例）——
  Grok 中英/纯英文、duomi 三类 Gemini 话术的来源分类与文案、9 条非违规话术不误判。

## 6. 边界与不做的事

- **范围仅图片/视频生成**：配音（TTS/ai_audio）不会出现内容违规，不做识别与提醒
  （`api.js` 的 `pollTaskStatus` 仅 TTS/对白节点使用，不接入）；
- 只在**任务失败**路径提醒，提交成功后的进行中状态不弹框；
- 不改动失败任务本身的展示逻辑（行内错误文案、候选占位符的既有行为保留）；
- 不处理 `web/js/pages/*`（index.html 页面，非本次范围）；
- 弹框纯展示，不内嵌「降低违规」改写入口（方案 D 入口在既有节点/分镜降低违规联动中）。

## 7. video_workflow 失败原因持久化（lastError）

行内失败文案（含违规友好文案）此前重载工作流后丢失。现失败时把 `truncateErrorMessage(...)`
结果写入节点 `node.data.lastError`（`serializeWorkflow` 全量序列化 `node.data`，无需额外字段），
重载时恢复逻辑检测到 `lastError` 非空即以红色重新渲染状态行：

- `image_to_video_node.js`：提交 catch / 轮询失败回调写入图生视频节点；onTaskUpdate 逐任务
  FAILED 分支写入对应视频节点；新一轮生成开始时清空；
- `image_node.js`：图片编辑轮询失败回调 / 提交 catch 写入图片节点；重新提交时清空；
- `workflow.js` `createImageToVideoNodeWithData` / `createVideoNodeWithData` 显式拷贝
  `lastError` 并恢复 `.gen-status` / `.video-status` 显示；`createImageNodeWithData`
  经 `Object.assign` 自动携带，仅补 `.image-edit-status` 恢复渲染。
