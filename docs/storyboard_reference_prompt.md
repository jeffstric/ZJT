# 分镜参考图提示词规则

分镜助手生成图片或视频时，**角色参考图以用户可编辑提示词中的 `【【角色名】】` 为权威来源**（对齐 `video_workflow` 分镜节点 `collectShotFrameRefImages`）。

## 匹配范围

- **角色**：只识别当前画面提示词或视频提示词中的 `【【角色名】】`。
  - 扫描字段：`scene_desc`、`opening_frame_description`、`image_prompt`、`video_prompt`（及 scene 级 `video_prompt`）。
  - 每个标记名独立按 `world_id + name_key 完整匹配` 查世界角色库（标点/空白差异不影响，不做子段匹配，见 [角色名匹配键](backend/character_name_key_design.md)）；**不依赖**剧本拆分时的 `characters_present` / 对白列表。
  - 用户后改提示词**新加**的 `【【角色】】`，只要库中同名且有参考图，同样会进入清单。
  - 已知角色全名被写成单层 `【角色名】`，或历史编辑把标记收成三层 `【【【角色名】】】` 时，先按世界角色库全名收成 `【【角色名】】` 再匹配。非角色库的单层括号（如 `【扫帚】`）不当成角色。`〖〖道具〗〗` 内部不改写。画面提示词的角色芯片用同一规则，避免括号层数不对时芯片变成橙色、无法选参考图。
- **道具**：优先识别 `〖〖道具名〗〗`，也兼容提示词正文中明确出现的道具名。
- **场景**：最多追加当前分镜场景的 1 张参考图。
- **`character_desc`、历史 `prompt_json.props`、剧本角色列表不能单独决定参考图**（例如对白里有角色 B，但提示词未 `【【B】】`，则不挂 B 的参考图）。

### 查不到 / 无图时

- 标记名与库全名不一致、库中无此角色、或无可用 `reference_image` / 变体：该标记**静默不进参考图**，并打 `[storyboard-ref]` warning 日志。
- 不做简称模糊匹配（别名/ID 重拼见 `docs/backend/character_reference_by_id_design.md` 另案）。

## 生视频链路的角色来源（2026-10-31 修订）

video_workflow 画布的两条生视频提交路径——分镜节点逐个生成（`shot_frame_video_generator.js`，`collectShotFrameRefImages(node, { characterSource: 'video' })`）与分镜组批量生成（`nodes.js collectReferenceImagesForGrid(shotFrameNodes, { characterSource: 'video' })`）——**角色参考只取生视频提示词中的 `【【角色名】】`**（`utils.js videoShotCharacterNames`），不再并入图片提示词的角色：

- 图片提示词的角色属于画面构成（分镜图可以画多个角色），不等于本镜生视频要带的参考资产。
- 事故 ai_tools 13137（2026-10-31）：视频提示词只点名王福成，李成建因图片提示词被并进参考清单（图3 + 音频2），KFRef 优化提示词凭空多出一个角色并上传了他的音色。
- 连带效果：`voiceCharacters` 只含视频提示词点名的角色——参考音频（`audio_urls`）与「角色音色说明」指纹块同步只注入这些人。
- 生成分镜图链路（`shot_frame_generator.js` 生图、宫格生图）维持「图片提示词 ∪ 生视频提示词」并集不变：画面构成需要图片提示词里的全部角色。
- 分镜助手对话链路（后端）本次不改：该链路已有说话人音频过滤（`extract_speaking_character_ids`）。

## 三条生图路径

| 路径 | 角色参考从哪来 | 如何提交给生图模型 | 备注 |
|------|----------------|--------------------|------|
| **智能体对话** | 提示词 `【【】】` → 查库 | `StoryboardAgentImageToolExecutor` **强制**把场景参考 URL 全量写入 `edit_image.image_url`（对齐节点直传，不靠 LLM 抄全） | 主修复路径 |
| **均衡/速度批量首帧** | 同上（`scene_context` / `generate_image`） | 服务端 `",".join(全部 URL)` | 无 LLM 漏传问题 |
| **效果（质量）首帧宫格** | spatial 可见角色（db_id）+ `【【】】` tag fallback | 整包 `reference_images` 确定性提交 | 新加标记角色会经 tag 补上；offscreen 故意排除 |

质量宫格额外规则：

- `spatial_layout` 中 `offscreen` / `occluded` 角色即使提示词仍有 `【【】】`，**不进入**该格参考图（连续性实体，非当前可见主体）。
- LLM 改写格文案时**不得改动**服务层给出的 `reference_indices`。

## 提示词输出

调用 `edit_image` 或参考图视频工具前，最终生成提示词必须追加图号说明：

```text
参考图说明：图1是角色：布冯。图2是场景：布冯的房间。
```

图号说明需要同时出现在智能体上下文和实际工具调用的 `prompt` 中，避免模型只看到 URL 而不知道每张图的语义。

### 2026-12-08 去重精简（删 369 字）

尾部 5 段（图例 / 参考图使用优先级 / 3D 空间说明 / 鸟瞰说明 / 顶视图说明）原先
706 字，其中大量句子互相重复或与构图指令重复。本次按「同一条规则只留一份」删除，
**每条被删的规则都仍由另一处原文承载**，未改写任何保留句：

| 删掉 | 仍由谁承载 |
|---|---|
| 图1 说明「成图的左右以这张图为准，不要左右对调」 | 构图指令站位句 + 固定尾段「画面左右…都以这些数字为准」 |
| 图1 说明「人物朝向…以构图指令的…标注为准」 | 固定尾段朝向档位释义 |
| 图1 说明「后面的场景图只提供材质和气氛，不改走廊朝向…」 | 参考图使用优先级第 3 句（且原句硬编码「走廊」，本镜可能是大堂） |
| 优先级末句「人物也不得离开 3D 标定的位置」 | 构图指令站位句 |
| 3D 空间说明第 1 句「景别/机位角度/构图/站位/朝向必须与该图一致」 | 优先级第 1 句 |
| 3D 空间说明第 2 句后半「外观/服装/表情/画风以参考图为准」 | 优先级第 2 句 |
| 鸟瞰说明第 2 句（与 3D 空间说明原第 1 句 **26 字逐字重复**） | 优先级第 1 句 |
| 鸟瞰说明第 3 句 | 3D 空间说明原第 2 句后半 |
| 顶视图说明第 1 句 | 优先级第 3 句 |
| 顶视图说明第 2 句后半（与优先级第 3 句 **15 字逐字重复**） | 优先级第 3 句 |

**保留的独有防线**：

- 顶视图说明「严禁照抄它的视角与构图」——唯一直接禁止照抄顶视图俯视构图的句子。
  整包删掉它的那一轮里，分镜1 出现过成图照抄场景顶视图的明确失败形态；
- 鸟瞰说明「绿色圆点=本镜机位、绿色短线=机位朝向」；
- 3D 空间说明「图中素色人偶与体块仅表示角色/场景的空间位置」；
- 优先级「角色参考图只决定人物身份与外观」（锚点未覆盖时的兜底）。

> ⚠️ 证据强度：4 次/臂的噪声约 ±2 张（对照组同一条提示词在两轮独立实验里
> 视角分别为 12/12 与 10/12）。因此「整包删 720 字」视角 9/12 与「删 369 字」
> 11/12 的差异**不显著**（p=0.590），保留这句属保守取舍，不是已证实的收益。

### A/B 实测（2026-12-08，3 分镜 × 2 臂 × 4 次 = 24 张）

| 指标 | 原样 | 删 369 字 | p |
|---|---|---|---|
| 站位左右对 | 12/12 | 12/12 | — |
| 视角未照抄俯视/顶视 | 10/12 | 11/12 | 1.000 |
| 场景结构未被带偏 | 12/12 | 12/12 | — |
| 无彩色人偶/体块残留 | 11/12 | 12/12 | 1.000 |
| 王小胖未被画成赵志高 | 7/12 | 5/12 | 0.684 |
| 人数对且无宫格 | 12/12 | 12/12 | — |

六项全部无显著差异，方向混合（2 项略好、1 项略差、3 项持平）→ 精简可上线。
身份是当前真正的弱项：原样两轮合计仅 15/24（62.5%），而加了角色外观锚点的
臂为 12/12（p=0.016）——身份靠锚点解决，不靠精简。

常量与文案锁定见 `tests/services/test_reference_prompt_dedup.py`。

### 门窗条件句按需注入（2026-12-08）

> 2026-12-14 临时停用门状态生成：`build_composition_directive` 中调用
> `_closed_door_state_lines` 的逻辑已注释，当前构图指令不再生成 `【门窗状态】`，
> 因此正常生图也不会触发下述门窗补充句。保留下文作为原逻辑与恢复参考。

`REFERENCE_PRIORITY_WITH_3D` 里的门窗那句（56 字）已拆成独立常量
`REFERENCE_PRIORITY_DOOR_NOTE`，**只在构图指令含 `【门窗状态】` 时才拼**。

判断是确定性的字符串标记检查，**不调模型**：`【门窗状态】` 由
`services/storyboard_spatial/three_composition.py` 在「3D 几何判定门板与
门框共面 = 关闭」且本镜文字未要求开门时输出；拼装侧用
`COMPOSITION_DOOR_STATE_MARKER in prompt` 判断（`config/constant.py`）。

事故背景：2026-12-03 分镜5 3D 截图不可读，模型照抄场景默认图里敞开的门并把人物
挪到门边；分镜1 两次复现「文字写保持关闭仍照抄开门」。该场景下 `generate_image`
还会直接摘掉场景写实参考图并追加 `【本镜硬约束】`，这一句是第二层保险。

两个调用点都已按标记注入：CLI/批量路径（`_append_reference_prompt_suffix`）与
智能体对话路径（`storyboard_agent_image_tool._align_prompt_legend`）。
`include_door_note` 默认 False，老调用方行为不变。

### 构图倾向整体下线（2026-12-08）

「构图倾向」（`composition_preference`）**整体下线**：不再采集、不再落库、不再进接口
响应、不再拼进任何生图/生视频提示词。

原因：它与分镜级权威信息（3D 机位 / 3D 站位 / 分镜景别词）抢方向盘，而项目既定原则
是「3D 空间是唯一标准」；第 4 轮 A/B（构图倾向与 3D 指令四维冲突）用户判读两臂无区别。

- 提示词拼装侧由 `StoryboardFeatureFlags.COMPOSITION_PREFERENCE_SUFFIX_ENABLED`
  （默认 False）控制；关闭时**主动清理**历史落库提示词里的「构图倾向：」块。
- 前端三条注入路径（`shot_frame_generator.js` / `nodes.js` / `shot_frame_video_generator.js`）
  与世界设置表单均已下线。
- DB 列未删、历史数据仍在，置 `True` 即一键回滚。

详见 `docs/storyboard/composition_preference_removal.md`。

### 角色外观锚点（防身份串味）

多人、外观相似的镜头里，模型容易把两个角色画成同一套外观。批量生图路径会在
「画面描述」之后、「参考图说明」之前插入一段角色外观锚点（`图N角色名——判别式外观特征`），
图号与本清单严格一致：

```text
角色外观（以角色参考图为准）：图4赵志高——戴大檐帽、深蓝长袖制服、系领带；图5王小胖——戴黑框眼镜、不戴帽子、深蓝短袖衬衫（袖口挽起）。两个角色外观必须区分开，不得画成同一个人；……
```

特征由 VL 读角色参考图自动提取并按角色缓存（不是每张图都调模型）；锚点缺失、过期
（参考图已换）或单人镜头时不注入，提示词与改动前完全一致。详见
`docs/storyboard/character_appearance_anchor.md`。

### 前一分镜图（连续性参考）

在批量生成（均衡/效果模式）或手动图生图传 `source_image` 时，前一个分镜的结果图会作为「连续性参考」追加到 image-edit URL 队列的末尾。该末尾项**也会同步纳入参考图说明**，以「图N是前一分镜。」的形式输出，保证图号与 URL 位置严格一一对应：

```text
参考图说明：图1是角色：奶酪。图2是角色：奶昔。图3是前一分镜。
```

- 前一分镜图在说明中不带名称（`name` 为空），只输出 `图N是前一分镜。`，没有冒号和名称。
- 若前一分镜图 URL 与已有角色/道具/场景参考图重复，会被去重，不重复出现在说明里。
- 速度模式（speed）不引入前一分镜图，说明中也不会出现该项。

### 3D 构图指令强制注入（2026-12-10）

构图指令（`【构图指令（以 3D 空间的机位和站位为准）】…`）由落库 `three_scene_code`
的机位**确定性投影**而来（谁在画面左/右、离机位多远、朝向档位、彩色人偶对应谁），
是「画面左右以 3D 相机为准」的唯一真源。**任何生图入口的最终提示词都必须带它，
不能被调用方自己拼的提示词覆盖掉。**

事故背景：2026-12-10 故事板144分镜3，UI「直填生图」把前端拼的
`perspective，style，scene_desc` 作为 `prompt` 传给 `/scene/{id}/generate-image`，
后端 `prompt or context["image_prompt"]` 整份丢弃了带构图指令的 `image_prompt`；
提示词只剩描述里的「太太坐沙发左座、爱莉丝坐右座」（沙发自身的左右），生图模型按
画面左右理解，成图与 3D 机位相反，一致性审查判 `fail`。同一镜 15:17 走批量路径
（带构图指令）的那张左右是对的。

| 入口 | 改动前 | 改动后 |
|---|---|---|
| 批量补图（不传 prompt） | 用 `image_prompt`（含指令） | 不变 |
| Agent 命令 / CLI `generate-image`（传 prompt） | 丢 | 指令拼在调用方 prompt 前 |
| UI 单镜「直填生图」 | 丢 | 同上（文本框内容保留） |
| 智能体聊天生图（Agent 调 `edit_image`） | Agent 自己写，不保证 | 工具层强制拼在 prompt 最前 |
| 宫格失败回退单图 | 丢 | 同 Agent 命令 |

实现：`services/storyboard_reference_prompt_service.ensure_composition_directive(prompt, directive)`
——指令固定拼在最前面；调用方提示词里自带的指令行（整行以
`COMPOSITION_DIRECTIVE_PREFIX` 开头，含 Agent 自造的「【构图指令…】」）整行剔除后
换成最新指令，同一提示词只留一份。`scene_context()` 随上下文返回
`composition_directive`；`generate_image()` 对传入的 `prompt` 调 helper，不传时仍用
`image_prompt`；`StoryboardAgentImageToolExecutor` 在 `execute_tool` 里对
`generate_text_to_image` / `edit_image` 调同一个 helper，指令由 ai-chat 写入
`execution_context_json.composition_directive` 下发。

无 3D 空间（速度/均衡模式）或商业能力不可用时没有构图指令，行为不变。指令按**当前
落库机位**算，用户在 3D 编辑器改机位后再生图会跟着变——所以画面左右不写进描述，
只由生图时的机位投影决定（描述侧禁用左右词见
`docs/storyboard/spatial_3d_preview_repair.md` §15.2）。

### 智能体路径参考图去重按归一化路径判同（2026-12-12 任务 88870）

`StoryboardAgentImageToolExecutor` 把强制参考列表（`task.image_urls`）与 Agent 自己传的
`edit_image.image_url` 合并后再提交。两者**判同必须按归一化后的本站路径**，不能按原字符串：

| 来源 | 形态 | 产生位置 |
|---|---|---|
| 强制列表 | `http://<server.host>/upload/...`（绝对） | `api/storyboard.py::_normalize_storyboard_agent_reference_url` |
| Agent 回传 | `/upload/...`（相对） | `edit_image` 工具 schema 明确要求「仅支持本站 /upload/ 相对路径，不要拼接域名」 |

事故背景：2026-11-14 任务 13572 的修复把图片工具改成只收相对路径，但
`merge_forced_reference_urls` 仍按原字符串去重，从此每次调用都是
`final = forced + llm`（12 月日志 207/207 次）。88870 的 6 张参考图（角色 / 道具 / 场景 /
当前首帧 / 前后分镜首帧）全部翻倍成 12 张，图例多出「图7是参考图……图12是参考图」；
`/api/image-edit` 截断到 10 张后仍有 4 张重复进入生图模型。

修复分三层，共用同一判同键 `utils/media_mapping_util.site_upload_image_url_key`
（本站 `/upload/` 资源取归一化相对路径，与 host、query 无关；其余取原字符串）：

- `merge_forced_reference_urls` / `build_legend_items_for_urls`：按归一化键去重、查表，
  URL 与「参考图说明」保持一一对应；
- `mcp_tool.edit_image`：归一化之后保序去重（`dedupe_site_upload_image_urls`）；
- `/api/image-edit`：**先去重再截断**到 `IMAGE_EDIT_MAX_REFERENCE_IMAGES`——先截断会让
  重复项占掉名额、挤掉排在后面的不同参考图。

回归测试：`tests/services/test_storyboard_agent_image_tool.py`、
`tests/script_writer_core/test_mcp_tool_edit_image_upload_only.py`、
`tests/api/test_image_edit_reference_dedupe.py`、`tests/utils/test_media_mapping_util.py`。

## 代码入口

当前复用 helper 位于 `services/storyboard_reference_prompt_service.py`：

- `build_storyboard_reference_items(...)`：生成最小参考图集合（仅提示词标记）。
- `extract_storyboard_reference_names(...)`：抽取有序角色/道具标记名。
- `reference_urls(...)`：按顺序提取工具调用 URL。
- `append_reference_legend(...)`：把“参考图说明”追加到最终工具提示词。
- `append_storyboard_visual_suffix(...)`：项目级画风/构图幂等后缀。
- `ensure_composition_directive(prompt, directive)`：把 3D 构图指令固定拼在生图提示词最前面（调用方自带的指令行整行替换）。

业务接入：

- `services/storyboard_agent_cli_service.py` 的 `scene_context()` / `_collect_reference_image_items`：每个 `【【】】` 独立查库（含新引用），生成 `reference_image_items`。
- `generate_image()`：确定性 `join` 全部参考 URL 后调用 `edit_image`。
- `/api/storyboard/scene/{scene_id}/ai-chat`：把 `reference_image_items` 与【参考图说明】注入智能体上下文；创建任务时把 URL 列表写入 `task.image_urls`。
- `StoryboardAgentImageToolExecutor`：在 `edit_image` / 误用的 `generate_text_to_image` 边界强制注入全量参考 URL（与 Agent 回传的 URL 按归一化路径去重），并按最终 URL 顺序重写尾部「参考图说明」，同时追加画风/构图/画幅。
- 质量宫格：`StoryboardFirstFrameGridService._scene_reference_items`（spatial + tag fallback）。

## 与 video_workflow 分镜节点对齐点

| 行为 | video_workflow 分镜节点 | 故事板智能体 / CLI |
|------|-------------------------|-------------------|
| 角色真源 | `imagePrompt` 中 `【【】】` | 提示词字段中 `【【】】` |
| 新引用 | 每标记独立查库 | 每标记独立查库 |
| 提交 | 前端 `ref_image_urls` 直传 | 工具层 / `generate_image` 强制全量 URL |
| 仅对白角色 | 不挂图 | 不挂图 |
