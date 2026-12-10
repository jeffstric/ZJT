# 故事板编辑器 - 画风设置与模型动态选择设计

> **状态**：已实现并验证（2026-07-02）。画风移至 header 紧凑展示+点击编辑；左侧卡片已删除；模型配置弹窗支持 tabs 切换对话/生图/视频模型（分组LLM + 分类图像/视频模型）；默认选择逻辑已实现。
> **验证方式**：通过 Playwright 打开 http://localhost:9003/storyboard?... 实际浏览器检查 + 代码审查。

## 1. 背景与需求

用户针对 `web/storyboard.html` 提出三点明确设计要求：

1. **支持调整画风（style）和构图倾向（composition_preference）**  
   这两个字段已存在于 `model/storyboard.py`、`Storyboard` 实体、数据库表以及 `api/storyboard.py` 的创建/更新逻辑中。当前仅在左侧信息卡片只读展示，缺少编辑入口。

   > ⚠️ **2026-12-08 更新**：构图倾向（composition_preference）已整体下线，
   > 本文档中涉及构图倾向的部分均已失效（只保留画风）。见
   > `docs/storyboard/composition_preference_removal.md`。

2. **左下角“分镜助手”（AI 对话框）需要支持图片模型和视频模型的动态显示**  
   参考 `web/index.html` 及 `js/pages/text_to_image.js` / `image_to_video.js` 的逻辑，区分 **文生图 / 图生图**、**文生视频 / 图生视频**（见 `config/unified_config.py` TaskCategory）。  
   当前实现硬绑定固定分类，需要改进为按类型动态呈现模型列表。

3. **支持修改“对话模型”（LLM 模型）**  
   参考 `web/script_writer.html` 的模型选择器实现（从 `/api/models` 加载、vendor 分组、localStorage 记忆）。

4. **思考模式（2026-07 补充）**  
   对齐 script_writer：当所选 LLM 的 `supports_thinking` 为真时，在「对话模型」「拆分剧本模型」选择器下方显示「思考」开关。  
   - **DeepSeek**：默认开启思考（用户明确关闭后记住 `lastThinkingState.explicitlyDisabled`）。  
   - **Doubao / volcengine**：开启思考后显示强度 low/medium/high。  
   - 请求透传 `enable_thinking` / `thinking_effort` 到 `generate-from-script` 与分镜智能体 `create_task`。  
   - 状态与 script_writer 共用 `localStorage.lastThinkingState`。

**约束**：
- 必须说中文。
- 所有 web 接口内部函数必须非阻塞。
- 功能改动后同步更新 `docs/` 目录。
- 工作流重新加载友好（通过 `config_json` + `restoreUiConfig`）。
- 兼容 Windows/Linux/macOS。

## 2. 第一版实现范围（保守策略 - 关键决策）

根据 review 反馈，**第一版只开放当前后端已完全支持的能力**：

### 完整可用
- 全局画风编辑
- “图片生成”模式 → **仅文生图**（TEXT_TO_IMAGE）
- “视频生成”模式 → **仅图生视频**（IMAGE_TO_VIDEO）

### 准备但禁用 / 弱化（明确标注“待接入”）
- 图生图 / 图片编辑（IMAGE_EDIT）：后端 `generate_scene_image` 目前**不传 image_path**，无法真正条件生成。
- 文生视频（TEXT_TO_VIDEO）：全能参考（`image_mode=multi_reference`）且收集不到任何参考图时，直连 `generate_scene_video` 回退文生视频；首尾帧模式仍要求首帧。详见 `docs/storyboard/storyboard_reference_to_video.md`。
- 对话改图（LLM 驱动）：后端 `/scene/{scene_id}/ai-chat` 仍是占位，前端已有“正在接入中”提示。

**好处**：后端 `/models` 接口一次扩展全部分类（为 v2 做准备），但前端第一版**不渲染类型切换 toggle**，避免用户点击到 400 错误或误解功能已完成。

后续当后端支持 `image_path` 传递 和 文生视频无图路径 后，再开放对应切换。

## 3. UI 布局设计（实际实现）

### 3.1 画风（全局）

- **位置**：header 顶部左侧，紧邻 “第X集 · 16:9” 右侧。
- 显示为紧凑文本：`画风：xxx`（超长截断 ~15 字 + title tooltip 完整内容）。
- **可点击编辑**：点击 `.header-style-info` 弹出专用编辑弹窗（只有画风一个输入框），保存到后端，立即刷新 header 显示。
- 左侧不再有 style-settings-card 或 thumbnail-card（已按反馈删除）。
- 初始化：后端 create 时从 World.visual_style 继承（model/storyboard.py）。

### 3.2 左下角 AI 对话框（分镜助手）

结构：
- 聊天输入 + 发送
- 模式下拉：对话改图 / 图片生成 / 视频生成 （chatMode 映射）
- 齿轮按钮打开模型配置弹窗（data-action="open-model-config"）
- 模型配置弹窗（tabs）：
  - 对话模型：按供应商分组（optgroup），使用 /api/vendors + /api/models（参考 script_writer）
  - 生图模型：展示 text_to_image / image 模型
  - 视频模型：展示 image_to_video 模型
- 选择后立即更新 state 并 persistUiConfig

无 toolbar 上的小 LLM select（已移除）。

### 3.3 默认模型选择

bootstrap 中实现优先级（仅首次无保存值时）：
场景目录性价比档 `deepseek-v4-flash`（效果档为 `deepseek-v4-pro`） > 任意 qwen3.5-plus > 第一个。
详见 `docs/backend/model_catalog_and_recommendations.md`。
同时支持从 storyboard.config_json 恢复。

### 3.4 空故事板拆分语言与小屏布局（2026-07-21）

- “从剧本生成分镜”弹窗新增可折叠的“语言”面板，支持分别设置对话语言与提示词语言；选项与 `video_workflow.html` 剧本节点一致：中文（默认）、English、Deutsch、Français、Русский和自定义语言。
- 面板默认折叠，摘要直接显示当前两项语言；展开后在宽屏双列、窄屏单列展示，避免常驻控件挤占拆分选项空间。
- “镜头组时长”位于右栏拆分选项下方，缩短左右栏高度差；左栏保留拆分模型、生图模型和默认视频模型。
- 拆分弹窗内「文生图模型」默认折叠，摘要显示当前模型名；点击后展开下拉。齿轮「图片」Tab 仍同时展示文生图与图片编辑。
- 误关拆分弹窗后，空故事板右上角（与拆分进度徽章同一区域）出现「开始拆分」；左栏空态同步提供同一入口。有分镜、拆分进行中或弹窗已打开时不显示。
- 拆分模型、生图模型和镜头组时长选择框铺满所在栏位，不再受助手工具栏下拉框的 `max-width` 限制。
- 弹窗改为“固定标题/说明 + 中部设置滚动 + 固定底部操作栏”。小屏幕即使展开语言或质检选项，“暂不生成”和“生成分镜”仍始终可见。
- 切换底部「分镜图生成模式」只更新卡片 `active` 类（`syncSequenceModeIntroCards`），不整窗 `innerHTML` 重建，避免 `.gfs-body` 滚动跳回顶部。其它仍走 `rerenderModals()` 的控件由 `syncModals()` 恢复 `.gfs-body` 滚动位置。
- 选择结果写入故事板 `config_json`，刷新后恢复，并在提交拆分任务时分别透传为 `dialogue_language`、`prompt_language`；空值继续表示中文默认。

### 3.5 拆分弹窗默认视频模型与人脸遮盖（2026-08）

空故事板「从剧本生成分镜」弹窗左栏，在生图模型与镜头组时长之间新增：

| 控件 | 说明 |
|------|------|
| **默认视频模型** | 仅 **支持首帧/首尾帧** 的图生视频模型（`video.image_to_video`）；**不展示文生视频**，也不展示仅参考图模型（如 Vidu-Q2、MiniMax H3 参考、Happy Horse 多参考）。参考图专用模型请到齿轮「参考视频模型」选择 |
| **是否处理人脸** | 仅当所选模型 `needs_face_mask === true`（Seedance 2.0 / Fast / Mini / 2.5）时显示；交互对齐 `index.html` 生视频界面 |

行为约定：

- 商业版可勾选，默认不勾选；社区版 checkbox 禁用并提示「此功能为商业版功能…」。
- 写入 `selectedImageToVideoTaskId` + `enableFaceMask`（`config_json`），并同步 `media_pref.storyboard_ui.video.image_to_video`（含 `enable_face_mask`）。
- 前端用 `getImageToVideoSlotModels()` 过滤下拉：只保留 `supported_image_modes` 含 `first_last_frame` 的模型。缺省该字段视为支持首尾帧。Vidu-Q2 等仅 `multi_reference` 的模型出现在齿轮「参考视频模型」（`getReferenceToVideoSlotModels()`），避免 PUT `/api/storyboard/media-preferences` 触发 `MODEL_INPUT_UNSUPPORTED`。
- 齿轮「视频模型」Tab 的「图生视频模型」使用同一过滤；「参考视频模型」仍展示多参考 / 参考音视频模型。无历史选择时参考视频模型默认性价比档 MiniMax H3 参考生视频（`minimax_h3_r2v`），效果档为 Seedance 2.0。
- 齿轮「视频模型」Tab 在图生视频选择器下挂同一人脸遮盖控件，共用 state。
- 直连 `generate-video`、Agent 生视频、批量缺失视频均透传有效 `enable_face_mask`（`enterprise && needs_face_mask && 用户勾选`）。
- `GET /api/storyboard/models` 图生视频项返回 `needs_face_mask`，前端不依赖 `TaskConfig`。
- `GET /api/storyboard/models` 只返回驱动可用的生图/视频/数字人任务（`VideoDriverFactory.get_driver_availability()` 为 false 的不出现）。对话模型仍走 `/api/models`，只含已配置供应商。已保存但已不可用的 task_id 由 `resolveAvailableTaskId` 回落到性价比档或列表第一项。

### 3.6 新用户默认取性价比档（2026-10）

**背景**：图生视频分类按 `sort_order` 升序返回（`sort_order=30` 的 LTX2.3 是分类内最小的可见启用模型），而故事板各视频槽位无记忆时的默认回退是"列表第一项"——新注册用户首次进入故事板默认选中 LTX2.3（文生视频槽位同理落到 Grok），与目录推荐（`video.image_to_video` 性价比档 MiniMax H3）相悖。

**修复**：`web/js/storyboard/state.js` 的 `pickRememberedTaskId` 无 localStorage 记忆时的默认回退改为优先取列表中 `track === 'value'` 的项（`track` 标注由后端 `annotate_task_models` 按 `config/model_catalog.py` 打在每个模型项上，且经 `get_scene_recos_merged()` 联动管理员热更新），再回退各槽位显式指定的 `preferredModelKey`（均为 value 档 canonical），最后列表第一项。适用于全部五个槽位（文生图/图片编辑/文生视频/图生视频/参考生视频），其中前两类与参考生视频的既有 preferred 本就是 value 档，行为不变。

**恢复优先级（不变部分）**：state 当前值（仍可用）→ localStorage 上次选择（仍可用）→ 性价比档（`track='value'`）→ 槽位 `preferredModelKey` → 列表第一项。

**存量用户**：沿用已有 localStorage 记忆（含曾被固化为 LTX2.3 的用户），**不做**存储键升级重置——区别于 2026-08 图片编辑槽位 `_v2` 那次一次性作废，本次仅影响无记忆的新用户/新浏览器。

**同批联动（video_workflow.html）**：工作流页各视频节点（图生视频/分镜组/分镜帧创建路径与模式切换 populate）默认视频模型同样显式 `findTaskByTrack(..., 'value')` 优先，catalog 参数统一改传 `TaskConfig.getCatalog()`（后端真实目录，含管理员热更新；此前部分调用点传 null 回退前端 FALLBACK 副本）；多参考模式场景映射为 `video.reference_to_video`（默认 MiniMax H3 参考生视频）。营销智能体页（marketing_agent.html）默认链路（`modelForMediaSlot` / LLM `collapseLlmModels + findCollapsedByTrack('value')`）已按性价比档，无需改动。

## 4. 技术实现要点

### 后端（api/storyboard.py）
- `get_storyboard_models`：
  - 返回 text_to_image / image_edit / text_to_video / image_to_video 分类列表。
  - 保留 `image_models` / `video_models` 键以向前兼容。
  - 图生视频项增加 `needs_face_mask`（`SEEDANCE_FACE_MASK_DRIVER_KEYS`）。
- `generate_scene_video`：接受 `enable_face_mask`；满足闸门时 `create_with_pipeline_steps` + `WAITING_PARAM_PREPARE`。
- Agent 视频偏好：`_build_storyboard_agent_video_preferences(..., enable_face_mask=)` 显式入参，不读 Marketing 共享偏好。
- 批量缺失视频：body / snapshot 透传 `enable_face_mask`。

### 前端（web/js/storyboard/）
- `state.js`：
  - 新增字段接收 4 类模型 + llmModels + selectedLlmModel。
  - 更新 `serializeUiConfig` / `restoreUiConfig` 以支持 reload 复原。
- `bootstrap.js`：加载 LLM / vendors / models；实现默认 LLM 优先级选择 + restore。
- `render.js`：renderHeader 内联 header-style-info（右侧）；renderModelConfigModal + render*ModelConfig（tabs + 条件内容 + 单个 grouped dialogue select）；删除 renderStyleSettings 和 thumbnail 渲染；使用 truncate。
- `events.js`：configTab（closest 早处理）、configSelect（String 比较 + mainSel sync）、open-model-config 设置 tab；新增 edit-global-style / save-global-style / close-global-style，使用 renderGlobalStyleDialog 实现双字段弹窗编辑。

### 算力与分辨率展示（模型 option 内联）

模型配置弹窗的下拉 option 内联显示算力消耗，视频模型额外显示支持的分辨率，让用户选模型时一眼看到成本与能力：

| 模型类型 | 展示格式示例 |
|----------|-------------|
| 图片模型（固定计费） | `nano-banana（2算力）` |
| 视频模型（固定计费） | `LTX2.0（6算力）`、`LTX2.3（6算力）` |
| 视频模型（按时长计费） | `Wan2.2（8-18算力）`、`可灵v2.5-turbo（38-70算力）` |
| 视频模型（按时长+分辨率） | `Seedance 2.0（303-454算力，480P/720P/1080P/4K）` |

**后端**（`api/storyboard.py::get_storyboard_models` 的 `_list()`）：
- `computing_power`：最小时长档位的算力值（int）
- `computing_power_mode`：`'fixed'`（固定）或 `'by_duration'`（按时长 dict 计费）
- `computing_power_range`：dict 计费时返回 `[min, max]`，否则 `None`
- 辅助函数 `_resolve_effective_power_config(c)`：统一解析最终生效算力（**任务层优先，空则取实现方层 `default_computing_power`**），覆盖算力定义在实现方层的模型（LTX2.3/可灵/Vidu/Grok/Seedance 1.5 Pro 等，它们的 `UnifiedTaskConfig.computing_power=0`）
- 辅助函数 `_computing_power_range(cp)`：dict → `[min, max]`，int/None → `None`

**前端**（`web/js/storyboard/render.js`）：
- `formatComputingPower(m)`：按 mode/range 格式化，固定→`X算力`，多档位→`X-Y算力`
- `formatVideoResolutions(m)`：从 `supported_video_resolutions` 拼成 `480P/720P/...`
- `formatModelOptionLabel(m)`：组装 `Name（算力，分辨率）`；`renderImageModelConfig` / `renderVideoModelConfig` 的 option 文本改用此函数

> 注：齿轮「视频」tab 中，分辨率 chip（`data-action="set-video-resolution"`）绑定 **当前图生视频模型**（`getSelectedImageToVideoModel()`）的 `supported_video_resolutions`，不再跟 `getSelectedVideoModel()` 动态 slot（避免无输入图时落到文生视频导致分辨率空白）。  
> option 内联的分辨率信息是**选模型时预览**，两者互补。  
> Seedance / Happy Horse / MiniMax 等配置了 `supported_video_resolutions` 的模型会显示 chip；对口型 MiniMax 共用该分辨率偏好并映射为最长边。

### i18n & CSS
- 在 `web/i18n/locales/zh-CN/storyboard.json`（及 en）补充画风、构图、待接入等文案。
- CSS 复用现有 `.info-card`、`.chat-mode-select` 样式，新增少量 `.style-settings-card`。
- 左下角工具栏模式切换仍限制宽度（`.chat-toolbar .chat-mode-select` 120px / 窄屏 92px）。齿轮「模型配置」与拆分弹窗的模型下拉取消该上限（`max-width: none`），弹窗宽 600px，避免「MiniMax H3 参考生视频（5算力）（性价比）」这类长 option 被截断。

## 5. 重新加载与状态持久化

所有新增 UI 状态（当前选中模型、LLM 模型、画风编辑临时态）通过 serializeUiConfig 纳入 `config_json`，同时 localStorage 作为 fallback。启动时优先 config_json，其次 localStorage。

### 5.1 生图/视频模型的跨故事板记忆

`selectedImageTaskId` / `selectedVideoTaskId` 除写入当前故事板 `config_json` 外，另新增 localStorage 跨故事板兜底键：

| 字段 | localStorage 键 | 写入点 | 读取/兜底点 |
|------|----------------|--------|-------------|
| 生图模型 | `storyboard_lastSelectedImageTaskId` | `events.js` 的 `data-config-select="image"` change 处理 | `state.js` `setModels` → `pickRememberedTaskId` |
| 图片编辑模型 | `storyboard_lastSelectedImageEditTaskId_v2` | `events.js` 的 `data-config-select="image"` change 处理 | `state.js` `setModels` → `pickRememberedTaskId` |
| 视频模型 | `storyboard_lastSelectedVideoTaskId` | `events.js` 的 `data-config-select="video"` change 处理 | `state.js` `setModels` → `pickRememberedTaskId` |

**生图模型优先级链路**：`config_json`（当前故事板，主记忆）> `localStorage`（跨故事板兜底）> GPT Image 2（`short_key=gpt-image-2`）> 模型列表第一项。

**图片编辑模型优先级链路**：与生图模型一致，默认同样优先 GPT Image 2（`short_key=gpt-image-2`）。2026-08 默认模型从 nano-banana 切换为 GPT Image 2 时，存储 key 从 `storyboard_lastSelectedImageEditTaskId` 升级为 `_v2` 后缀，旧 key 中的历史记忆一次性作废（强制切换）；此后用户手动改选仍在新 key 下记住。同时 `GPT_IMAGE_2_EDIT` 的 `sort_order` 调为 5，成为 IMAGE_EDIT / TEXT_TO_IMAGE 类目列表首项，各端"取列表第一项"的兜底默认随之变为 GPT Image 2。

**视频模型优先级链路**：`config_json`（当前故事板，主记忆）> `localStorage`（跨故事板兜底）> 模型列表第一项。

`pickRememberedTaskId(models, storageKey, preferredModelKey)` 在读取 localStorage 后会**校验该 task_id 仍存在于当前可用模型列表**，避免读到已下线模型的 task_id 造成空选中。有效历史选择会继续保留；只有没有有效历史选择时，生图/图片编辑模型才优先选择 GPT Image 2。若 GPT Image 2 不可用则回退到列表第一项，并同步回写 localStorage 以固化默认。该兜底对齐已有 LLM 模型的 `storyboard_lastSelectedLlmModel` / `storyboard_lastScriptSplitLlmModel` 设计。

`GET /api/storyboard/models` 的列表按各任务 `UnifiedTaskConfig.sort_order` **升序**返回（越小越靠前）。无记忆时默认视频模型即为列表第一项；当前代码配置下 LTX2.3 的 `sort_order=30` 小于 Wan2.2 的 `32`，因此默认会是 LTX2.3。不在前端再硬编码某个模型 key。

### 5.2 预览区与分镜序列缩略图的比例适配

竖屏（9:16）故事板下，预览区与底部分镜序列缩略图原先会出现显示异常或严重裁切。修复后两者均按故事板 `workflowRatio` 自适应：

**主预览区（`.preview-wrapper` / `.preview-media`）** —— 纯 CSS 修复（`storyboard.css`）：

- `.preview-wrapper`：移除 `display:grid; place-items:center`，背景改为纯黑 `#000` 作为信箱留白。
- `.preview-media`：新增 `position:absolute; inset:0` 强制铺满容器，规避 grid item 对带固有宽高比的 `<img>`/`<video>` 解析不稳定的怪异行为；保留 `object-fit:contain`，竖屏图高度 100%、左右留纯黑黑边。
- `.preview-empty`：补 `position:absolute; inset:0; display:grid; place-items:center` 维持空状态居中。
- `.storyboard-thumb .preview-media`：补 `position:static` 让网格卡缩略图回归普通流（防回归）。

**分镜序列缩略图（`.scene-timeline-list` / `.scene-timeline-thumb`）** —— JS + CSS 配合：

- `render.js` 在 `.scene-timeline-list` 上输出 `data-ratio="${state.workflowRatio}"`。
- `storyboard.css` 将缩略图框调整为更小的固定横向黑底胶片框（`180×101.25`），不再随 `[data-ratio]` 变成窄竖框；`.add-scene-btn` 与插入槽同步使用同一高度，保证队列布局稳定。
- 缩略图图片统一包在 `.scene-timeline-media-frame` 中，frame 负责黑底与完整展示；内部 `<img>` 显式 `width:100%; height:100%; object-fit:contain !important; background:#000`，竖屏图按高度 100% 显示并左右留黑边，和上方 preview 一致；横屏图也不裁切。`storyboard.html` 对 `storyboard.css` 使用 `?v=__VERSION__`，避免浏览器继续使用旧 CSS。

### 5.3 视频候选选择与主预览播放

右侧“视频候选”保持窄栏缩略图设计，不在候选卡片内部播放视频：

- 点击缩略图的非播放区域只执行候选选择：调用现有 `selectSceneAsset`，更新 `selectedVideoId` / `videoUrl` / `previewAssetType`，然后局部刷新主预览、候选区和时间轴；主预览不自动播放。
- 中央圆形播放入口使用语义化 `<button data-candidate-play>`。点击后先在本地把目标候选设为选中并刷新主预览，再在同一用户手势内调用主预览 `<video>.play()`，因此“正在播放的视频”与“当前选中视频”保持一致。
- 播放启动后异步调用相同的 `selectSceneAsset` 接口持久化 `selected_video_id`。接口失败时用 `candidate_selection_state.js` 的快照恢复原 `selectedVideoId`、URL、预览类型及候选 selected 标志，并重新局部刷新。
- 浏览器若拒绝自动播放，不回滚已选中的视频；主预览保留原生 controls，用户可以手动继续播放。
- 全流程只使用 Region 分区刷新。播放中的主预览继续受 `isPreviewMediaBusy()` 保护，轮询不会通过全量 `innerHTML` 拆掉 video。
- 分镜图/视频仍在生成、候选卡没有可播放地址时，占位卡上显示「取消」（`.candidate-task-cancel`，按钮动作 `cancel-scene-task`）。它调用 `POST /api/ai-tool/{id}/cancel`，只取消还在排队的任务；已经提交上游时接口返回 409，卡片继续显示生成中。取消成功后占位变为「已取消」。图片候选卡是正方形（84×84），按钮直接放得下；生成中的视频卡是 16:9 扁盒，会加高避免把按钮裁掉。

效果：底部分镜序列统一为较小的横向黑底胶片框（`180x101.25`），竖屏图高度 100% 显示并左右自然留黑边，和上方 preview 的显示方式一致；横屏图也不裁切。切换 `workflowRatio` 时无需刷新即生效（rerender 重写 `data-ratio`）。

## 6. 风险与缓解（已纳入设计）

| 风险 | 缓解措施 |
|------|----------|
| 文生视频被误用导致 400 | 第一版完全不暴露文生视频模型切换 |
| 图生图看起来可用但实际无图输入 | 第一版不暴露图片编辑模型切换；名称如临时展示必须加“（待参考图支持）” |
| 用户以为对话改图已可用 | LLM 选择器必须带明确“功能开发中”文案 |
| 文档与实现脱节 | 实施前先行落盘本设计文档，实现后补充实际结果 |

## 7. 后续演进（v2 计划）

1. 后端支持 `generate_scene_image` 传入 `image_path`（首帧图生图）。
2. 后端支持 `generate_scene_video` 的 TEXT_TO_VIDEO 无图路径。
3. 实现真正的“对话改图” LLM 逻辑（使用选中的对话模型改写 prompt）。
4. 在 UI 增加类型切换控件 + 智能默认（根据是否有首帧自动推荐）。
5. 可选引入 `TaskConfig` 统一模型加载逻辑，与 index 页面对齐。

## 8. 验证清单（已通过浏览器检查 2026-07-02）

- [x] 画风/构图显示位置在 header “第x集 · 16:9” 右侧，紧凑+tooltip，点击打开双输入框弹窗编辑，保存成功并立即在 header 更新显示两个字段。
- [x] 左侧 style-settings-card 和 thumbnail-card 已彻底删除
- [x] 模型配置弹窗 tabs 正常切换；生图模型 tab 显示图片类模型，视频模型 tab 显示视频类模型；对话模型为 optgroup 分组
- [x] 工具栏无遗留小 LLM <select>
- [x] AI 助手模式下拉区分对话改图/图片生成/视频生成，gear 打开对应配置；魔法棒（AI 优化）按钮仅图片/视频模式出现，对话改图不显示。
- [x] LLM 默认逻辑代码存在（优先 deepseek-v4-flash）；实际选中受 config_json 影响（合理）
- [x] 切换/刷新状态通过 config_json + local 恢复
- [x] 生图/视频模型在新建故事板的拆分剧本弹框中，能记住并回显上一次的选择（localStorage 跨故事板兜底，键 `storyboard_lastSelectedImageTaskId` / `storyboard_lastSelectedVideoTaskId`）
- [x] 主预览区竖屏图高度 100%、左右纯黑黑边；横屏/方图行为无回归；网格卡缩略图未受影响（`position:static` 防回归）
- [x] 分镜序列缩略图随 `workflowRatio` 自适应（竖屏变窄高框、横屏维持宽扁框），`data-ratio` 切换比例后立即生效
- [x] 文档已更新
- [ ] 后续：当对话改图真正后端支持后，完善提示与实际调用

浏览器实测 URL: http://localhost:9003/storyboard?world_id=98&episode_number=1&user_id=1 （登录 15088613226）

### 画面/视频提示词的 @ 角色/道具下拉提示与可见性修复
- 在「画面提示词」和「视频提示词」区域上方增加轻提示文案：「提示：输入 @ 可插入角色或道具」。
- 角色/道具选择下拉框（输入 `@` 或中文输入法全角 `＠` 触发）现在通过 `document.body` + `position:fixed` + `getBoundingClientRect` 挂载（复用 `positionDropdown` 辅助），并在空间不足时自动上翻，避免被 `.info-card` / `.sidebar-content`（固定高度+overflow:auto）裁剪。
- 位置/尺寸计算允许下拉完整显示（min/max-width 适配），与资产场景/道具下拉统一策略。
- 提示词进入编辑态时光标默认位于末尾；下拉样式仅作用于单个选项，避免整段提示词或整个列表被误选中。
- 角色按 `【【角色】】`、道具按 `〖〖道具〗〗` 插入并持久化。

---

**附注**：本设计基于 2026-07-02 已批准的计划修订版。所有实现必须严格遵守第一版保守范围。
