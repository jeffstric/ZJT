# 分镜 3D 场景补建与效果模式首帧宫格（商业实现）

> **迁回说明（2026-12-13）**：本文档描述的 3D 空间实现已整体回迁社区仓（`services/storyboard_spatial/` 与 `services/shot_conformity/`，经 `services/storyboard_spatial/commercial_provider.py` 注册、许可证门控不变），本文随之自主企业仓 `enterprise/doc/` 迁入；文内实现路径已改写为主仓路径，对仍留在企业仓的文档（如 `enterprise/doc/spatial_docs_migration.md`）的引用保持原样。


> 本文承载 2026-12-08 起从社区仓迁出的**商业实现细节**：3D 场景覆盖检测与补建、
> 分镜 3D 场景补建接口（`supplement-three-scene`）、效果模式（`quality`）首帧宫格策略
> 与宫格失败降级规则，以及 Agent CLI 侧的 3D 拆分参数、3D 审查预判字段与效果模式
> 首帧画风注入策略。
>
> 社区侧保留数据契约、接口语义、界面可见行为、批量排队/计费/幂等/CDN 分发/鉴权，
> 见主仓 `docs/storyboard/storyboard_auto_missing_images.md` 与主仓
> `docs/storyboard/storyboard_agent_cli.md`（两文中被迁走的章节留有指针块）。
> 分层判定依据见 `enterprise/doc/spatial_docs_migration.md`。

## 1. 文件边界（主仓 / 企业包）

主仓（社区）：

- `api/storyboard.py`：`POST /scene/{scene_id}/supplement-three-scene` 路由本体
  （3D 空间商业能力门，社区未注册 Provider 时统一 403 `enterprise_only`）；
- `services/storyboard_spatial/__init__.py`：`supplement_scene_three_scene`
  委托入口（延迟导入商业包，无商业包时 fail-open）；
- `services/storyboard_spatial/three_code.py`：3D 代码解析与审计公共层
  （`extract_three_scene_code_reply` / `audit_three_scene_code` 等）；
- `config/three_scene_constants.py`：`ShotThreeSceneGenerateConstants`
  （重试上限等常量）；
- `services/storyboard_first_frame_grid_service.py`、`task/grid_image_task.py`、
  `task/pipeline_drivers/storyboard_grid_split_driver.py`：宫格提交与拆分回写链路；
- `web/js/storyboard/auto_missing_images.js`、`web/js/storyboard/three_shot_capture.js`、
  `web/js/storyboard/spatial_3d_preview.js`：补全提交前置、机位截图与预览缓存前端。

Enterprise（本文档所在仓）：

- `services/storyboard_spatial/shot_three_scene_generate.py`：分镜 3D 场景
  补建的生成实现（提示词构造、LLM 调用、校验与落库）；
- `services/storyboard_spatial/split_prompts.py`：`THREE_SCENE_CODE_REQUIREMENTS`
  （代码要求全文，属商业提示词资产）；
- `services/storyboard_spatial/three_composition.py`：three_scene_code 链
  重放为构图指令文字；
- `services/storyboard_spatial/three_framing_repair.py`
  （`repair_code_sequence`）、`services/storyboard_spatial/three_slot_anchor.py`
  （`repair_slot_anchor_sequence`）：补建链上的取景/碰撞与站位-槽位锚定守卫；
- `enterprise/services/storyboard_quality_sequence/`：效果模式幕级推进策略
  （`strategy.py`）、首帧宫格提示词策略（`prompt_policy.py`）、场景参考图依赖协调
  （`location_references.py`）、契约（`contract.py`）；社区侧经主仓
  `services/storyboard_quality_sequence.py` 延迟加载门面调用。

## 2. 提交前置：3D 场景覆盖检测与补建（2026-12-01 优化）

> 本节自 2026-12-08 自主仓 `docs/storyboard/storyboard_auto_missing_images.md` 迁入（商业实现细节不随社区仓分发）。

`submitMissingFirstFrameBatch`（主仓 `web/js/storyboard/auto_missing_images.js`）在调用
`auto-generate-missing-images` 接口前的提交前置（pre-flight）为 **3D 场景覆盖检测与补建 +
3D 机位截图就绪**：生成分镜图前检测各分镜是否有对应 3D 场景（`three_scene_code`）——效果模式拆分「生成3D空间」已为每镜产出 3D 场景；拆分漏写的镜先补建 3D 场景再生成，全部已覆盖则直接生成。

> 该前置替代了原先的「3D 构图参考图全量重拍（`ensureThreeShotRefImages(refresh:true)`，主仓 `web/js/storyboard/three_shot_capture.js`）+ 场景朝向参考图预热（`ensureScenePlatesQuiet`）」两段中的**重复部分**：场景朝向参考图预热是 LLM 生成，与拆分「生成3D空间」功能重复且阻塞提交数分钟，已移除；3D 机位截图是本地离屏渲染（无 LLM、无算力，每镜亚秒级），不与拆分重复，且是生图的最强空间参考与审查对照材料，**保留但改为只拍缺截图的镜**（`refresh:false`，2026-12-01 恢复——缺截图时服务端降级纯文字生图，成图易与 3D 空间大幅偏差，审查也因 `has_three_ref=false` 不敢判 fail，见 305室内 分镜2 便签墙方位颠倒误判「有瑕疵」案）。单镜手动生图路径（`sendDirectImage`）的 3D 截图/朝向图 ensure 不受影响。

检测与补建口径：

- **仅 3D 故事板需要检测**：任一分镜带 `three_scene_code`（`state.scenes.some(hasThreeSceneCode)`，即拆分时开了「生成3D空间」）才进入；全板无代码的故事板（旧 JSON 方案存量 / 关闭 3D 导演台拆分）不检测、直接生成。
- **补建对象**：目标镜（缺首帧）中无 `three_scene_code` 的镜，按 `sortOrder` 逐镜串行补建——后端按当前库内链式上下文（场景布景世界 + 上一镜代码）生成，排序保证前一镜先补、后一镜可继承。
- **补建接口**：`POST /api/storyboard/scene/{scene_id}/supplement-three-scene`（主仓 `api/storyboard.py` 路由；商业实现见本文档 §3）；成功后把返回的 `prompt_json` 写回 `scene._fullPrompt`。
- **失败降级**：单镜补建失败不阻断批次（该镜按无 3D 空间降级生成，与既有缺代码行为一致），汇总 toast 提示。
- **预览缓存失效**：有补建成功时调 `invalidateSpatialPreviewCache()`（主仓 `web/js/storyboard/spatial_3d_preview.js`）——截图步骤按预览缓存查各镜 preview，不失效则新补建的镜截不到图。
- **3D 机位截图就绪**：检测/补建完成后，对目标镜中有 `three_scene_code` 的镜跑 `ensureThreeShotRefImages(targets, { refresh:false })`——缺截图、代码 hash/渲染契约版本（`CAPTURE_VER=5`）过期，或截图记录的 `three_shot_ref_actor_color_hash` 与本次后端下发颜色表 `actor_colors_hash` 不一致的镜会重拍（含刚补建成功的）；截图按后端下发的 `actor_colors` 染色，写回时同时记录颜色表 hash 并清掉旧 `three_shot_actor_colors` 键。新鲜截图直接复用，截图异常不阻断批次。

busy 与阶段进度约定：计算完 `missing` 集合后**立即** `setAutoImageBatchSubmitting(true)` 并刷新头部，前置全程保持 submitting：

- 按钮转 loading 并锁定（`data-batch-locked`），重复点击被拦截并提示；
- 补建阶段把进度写入 `state.autoImageBatch.message`（「正在为 i/n 个分镜补充 3D 场景」），截图阶段同理（「正在准备 N 个分镜的 3D 构图参考图」），按钮有 message 时直接展示该文案，无 message 回退默认「正在提交补全任务」；
- 所有出口（gate 202/409、成功、异常）均复位 submitting，不会把按钮永久锁死。

## 3. 分镜 3D 场景补建接口（supplement-three-scene）

> 本节自 2026-12-08 自主仓 `docs/storyboard/storyboard_auto_missing_images.md` 迁入（商业实现细节不随社区仓分发）。

`POST /api/storyboard/scene/{scene_id}/supplement-three-scene`（主仓 `api/storyboard.py` 路由）为单个既有分镜补建 `three_scene_code`（商业实现 `services/storyboard_spatial/shot_three_scene_generate.py`；社区侧经主仓 `services/storyboard_spatial/__init__.py` 的 `supplement_scene_three_scene` 委托入口调用）。生成契约复用效果模式拆分同一套，不另立规则：

- 代码要求 `THREE_SCENE_CODE_REQUIREMENTS`（企业包 `services/storyboard_spatial/split_prompts.py`）、回复提取 `extract_three_scene_code_reply`（主仓 `services/storyboard_spatial/three_code.py`）、校验 `audit_three_scene_code`（同上）、取景/碰撞守卫 `repair_code_sequence`（企业包 `services/storyboard_spatial/three_framing_repair.py`；seed = 场景布景世界 + 段内增量链，与前端重放同口径）、站位-槽位锚定守卫 `repair_slot_anchor_sequence`（企业包 `services/storyboard_spatial/three_slot_anchor.py`；触碰类槽位写飞挪回 + 布景道具抓持撤销，见主仓 `docs/storyboard/spatial_3d_preview_design.md` §12.9，2026-12-01 起与拆分守卫链同口径）；
- 链式上下文：场景权威布景世界（`location.three_scene_code`）+ 上一镜代码；有世界时按增量形态（禁 startScene），无世界且无上一镜时按「空间序列首镜」自建；
- 人偶名对账（主仓 `services/storyboard_spatial/actor_name_reconcile.py`，2026-12-18 故事板 8 真机案）：LLM 常按对白称呼写 `makeActor` / `moveActor` 的名字（辉哥/莲姐…），与角色卡和 `character_desc` 的全名对不上号；补建在守卫链之前按「包含关系 / 称谓剥核」把称呼确定性映射到名单全名（名单 = 本镜 `character_desc` + 描述里的 `【【名】】` + 世界角色卡；映射须单射，不唯一 fail-open 保留原名），只改写人偶名字实参与 `makeProp` 的 `hold:` 引用。**链上已建立的名字不改**：人偶身份是整条重放链共用的，对账却只作用于当前这一镜——上游各镜已按称呼 `makeActor` 出来的人偶，本镜若被改成 `moveActor('全名')`，沙箱对不认识的名字会隐式新建，同一个人变成两个、原人偶停在旧位置。因此补建把上游链代码（世界 + 段首→上一镜，与守卫 seed 同口径）里出现过的人偶名作为 `established_names` 传入：代码名与之相同的保留称呼，只对账本镜新入场的；上游用的是全名、本镜写称呼时照常对账回全名。这是最小修复，遗留与边界见主仓 `docs/storyboard/spatial_3d_preview_design.md` §30.7.23；
- 模型解析优先级与拆分一致：显式入参 > 故事板 `config_json.selectedScriptSplitLlmModel` > 服务端默认拆分模型；
- 无效输出（空 / audit error）带原因重试（上限 `ShotThreeSceneGenerateConstants.MAX_ATTEMPTS`，主仓 `config/three_scene_constants.py`），达上限抛 `invalid_output`；落库写 `prompt_json.three_scene_code` + `three_scene_code_initial`。

幂等与门控：分镜已有代码返回 `reused=true`（不调 LLM，显式 `force=true` 时跳过短路重新生成，供 3D 预览弹窗「重新生成3D场景」用，覆盖落库并同步刷新 `three_scene_code_initial` 基准）；故事板未开启 3D（全板无代码）返回 `409 three_not_enabled`。前端在补全分镜图前置中逐镜调用（见本文档 §2）；防回归测试 `tests/services/test_shot_three_scene_generate.py`、`web/tests/storyboard_three_supplement.test.js`。

## 4. 效果模式首帧宫格策略（quality + first_frame）

> 本节自 2026-12-08 自主仓 `docs/storyboard/storyboard_auto_missing_images.md` 迁入（商业实现细节不随社区仓分发）。

### 4.1 按镜分流（2026-11-03 终稿）

`quality + first_frame`：**按镜分流（2026-11-03 终稿）**——scene 带 `three_scene_code`（3D 空间代码）的镜**一律单镜直出**（`StoryboardFirstFrameGridService.process_job(skip_scene_ids=...)` 排除；幕级串行状态机收全量 items 不受 skip 影响）；**无 3D 的镜保持宫格拼图**（旧行为）。实验依据：E1/E2 对照证实宫格多格拼图对构图服从度随格子序号衰减（格 2+ 主体丢失），单镜直出 9/9 正确。

- **3D 空间 → 生图同时走文字构图指令和机位截图**。`three_composition.py`（企业包 `services/storyboard_spatial/three_composition.py`）把 three_scene_code 链重放为构图指令文字：机位在焦点哪一侧、到焦点多少米、机位高低、人和道具在画面左还是右。不按距离命名景别，不写「右前 / 右后」这类方位词，不按离人远近把道具写成「在手中」或「在身旁」，也不写「必须以某个人物为构图中心」。画面左右以测量出的位置为准，画面描述里的三分线不能把人或道具改到另一侧。图例写明成图左右以 3D 截图为准，后面的场景图只提供材质和气氛。物体特写可以只拍物体。用户改机位后，下一次生图会按最新代码重算这段文字。
- 前端 `three_shot_capture.js`（主仓 `web/js/storyboard/three_shot_capture.js`）在每次生图前按当前预览重放并上传机位截图，写入 `prompt_json.three_shot_ref_image`。`generate_image` 把这张图插到**图片**参考图首位，图例为「图1是3D空间构图：本镜机位视角」。场景库照片留在参考图里。它不进入 `scene_context`，因此不会混进视频参考图。缺截图时降级为纯文字，不阻断生图。整批强制单镜可用 `StoryboardFeatureFlags.QUALITY_GRID_FIRST_FRAME_ENABLED = False`（实验临时态）。
- **已有场景图时，不再另生成去掉人的场景图。** 效果模式、速度模式、均衡模式都不在人物图之前提交空镜底图，也不再按视线夹角或 2×2 宫格重做一张不含人物的场景照片。分镜上已经写下的 `scene_background_plate` 不参与这次出图，不顶替场景库 `reference_image`。每个分镜图同时参考场景库里已有的场景图和这一镜的 3D 截图（截图缺失时只留场景图和文字构图指令）。效果模式和均衡模式规划时，写了 `three_scene_code` 的镜头不写 `dependency_scene_id`：不等前一镜人物图，也不把前一镜成图附在参考图末尾。没有机位的镜头仍按原链等待并引用前一镜；前一镜带机位时，这条链继续挂在它上面。速度模式不建依赖。视频批次本来就不走出镜。进程要重启后，新的人物图批次才会按这条规则出图。

### 4.2 宫格生成细则（Quality grid details）

Quality grid details (only applies when `QUALITY_GRID_FIRST_FRAME_ENABLED=True`):

- 企业版效果模式由 `enterprise.services.storyboard_quality_sequence` 决定幕级推进顺序。每个调度周期只允许最早未完成的一幕进入宫格生成；同一幕超过一个宫格时，也必须等待当前宫格完成并回写分镜首帧后才会提交下一宫格。
- 下一幕只能引用前一幕最后一个分镜的已拆分首帧，不能引用完整宫格图，也不能在参考图缺失时降级无参考生成。前一幕失败会将所有后续未开始幕标记为 `previous_group_failed`；前一幕已经结束但首帧长期未回写时，下一幕以 `previous_group_reference_timeout` 失败。注意：宫格终态失败（`grid_first_frame_failed`）默认会先走"宫格失败降级单图直出"（见本文档 §5），只有降级提交也失败或开关关闭时才会触发 `previous_group_failed` 级联。
- 拆分发布阶段会调用企业版策略预提交场景参考图：新建且缺图的顶层场景先按最多 4 个一批提交 2x2 t2i 宫格；父图就绪后，再为其子场景提交 3x3 i2i 宫格。两条路径都携带 `location.id`，切图结果按数据库 ID 回写。场景图生成不会阻止分镜数据发布。
- `quality + first_frame` 在创建 `storyboard_image_batch_job` 前执行全批场景参考图预检。宫格运行中返回 HTTP 202 `waiting_location_references`，不创建 job/item，前端按 `retry_after_ms` 补偿轮询；顶层父场景缺图返回 HTTP 409 `quality_parent_reference_missing`，展示 `blockers` 和受影响分镜，同样不创建 batch。
- 每次 202 复检都会从数据库恢复状态：顶层 t2i 参考图回写后提交下一层子场景 i2i 宫格，直到所有目标分镜场景就绪才在全局创建锁内复检并创建首帧 batch。宫格失败返回 409 `location_reference_generation_failed`，禁止自动无限重提，也不回退到普通分镜 t2i。
- `active_batch_exists` 仍按原语义恢复已有批次；202/409 的场景预检响应不是批次状态，前端不得传给 `applyImageBatchStatus()`。
- **缺场景参考图的超时降级（balanced/speed 模式）**：`generate_image` 在 `_check_location_grid_readiness` 发现 scene 引用的 location 缺 `reference_image` 且有运行中九宫格任务时抛 `WAITING_GRID`。quality 模式严格失败（见上文）；**balanced/speed 模式保持 PENDING 等待，但累加 `extra_json.location_grid_wait_count`，超过 `BALANCED_LOCATION_REFERENCE_WAIT_MAX_TICKS`（默认 30，与 quality 对齐）后放弃等待，降级走 `text_to_image` 文生图**（`generate_image(mode="text_to_image", force_bypass=True)`），保证九宫格卡死时分镜仍能生成。降级后 `extra_json.degraded_from_location_reference=True` 供诊断，诊断日志 tag `[batch-loc] degraded to t2i after N ticks`。这是 balanced/speed 与 quality 的关键差异：前者宁可降级也不卡住，后者宁可失败也不降级。
- 1-4 ready scenes use a 2x2 grid; 5-9 use a 3x3 grid; a single ready scene still uses 2x2 with placeholders to keep the quality-mode grid path uniform.
- Grid size is decided after parsed-group partitioning. For example, if one displayed act contains multiple parsed groups of 3, 2, and 1 shots, each group is processed independently instead of being merged into one 3x3 grid.
- `limit` keeps its planning meaning: maximum real scenes planned for the batch (omitted/`0` = no cap; positive value clamped to `MAX_BATCH_LIMIT`). Per scheduler tick throughput is controlled separately by `StoryboardAutoGenerateConstants.QUALITY_GRID_BATCHES_PER_TICK`.
- The grid uses the storyboard/job ratio (`job.ratio` or `storyboard.workflow_ratio`), not a hard-coded `16:9`.
- Each real cell prompt is built with a two-layer prompt flow. In enterprise edition, `storyboard_scene.prompt_json.spatial_world` provides an episode-level registry of multiple local `space_units`; `storyboard_scene.prompt_json.spatial_layout` references the current shot's `space_unit_refs`, anchors, and `camera_pose`. The commercial spatial engine (`services.storyboard_spatial`, registered via enterprise bootstrap) derives `derived_screen_position` from `camera_pose + position_3d`, so raw LLM `screen_position` is only a fallback. The community facade (`services.storyboard_spatial`) keeps legacy v1 `spatial_layout` payloads readable but does not enable quality-grid projection. The optional LLM prompt rewriter receives `spatial_layout`, `visible_entities`, `hidden_continuity_entities`, and the derived projection context, so it can reason about continuity without inventing new seat/slot positions. The final image-generation prompt stays clean: it describes only visible/partial entities in natural image language; `offscreen`/`occluded` continuity entities are not written as visible subjects, their names are removed from the final prompt if the source text leaks them, and they do not enter that cell's reference indices. The service stores each submitted cell's final prompt and spatial summary in `storyboard_image_batch_item.extra_json.grid_prompt_cell_context`; the group-level summary is stored in `grid_prompt_group_context` and is passed to the next act/group as `previous_grid_prompt_context` for continuity reference.
- In quality mode, QS performs one compact two-dimensional review after prompt rewriting when a shot provides fixed `point_id`, `physical_position.side`, raw `screen_position`, and a complete `screen_axis_mapping`. The reviewer rejects only an explicit left/right reversal, then sends the issue and the previous QS output back to the same model for one targeted repair. Mirrored axis mappings are valid; center, center-left/center-right, depth, occlusion, missing facts, and ambiguous descriptions do not trigger review failure.
- Quality-grid `style` is emitted once at the grid JSON root as `global_visual_guidance.image_style`; it is no longer repeated in every `shots[].prompt_text`. (`composition_preference` was dropped from `global_visual_guidance` on 2026-12-08 — the composition preference feature was retired; see 主仓 `docs/storyboard/composition_preference_removal.md`.) Grid-canvas formatting rules such as no text, captions, numbers, or blank caption bars live separately in `grid_output_constraints`, so they cannot be confused with visual style guidance. The root visual object also carries one `application_rule`: it applies to every non-placeholder cell, while explicit per-cell camera, framing, subject placement, and composition constraints take precedence. The commercial policy is implemented by `enterprise.services.storyboard_quality_sequence.QualityStoryboardPromptPolicy` and loaded through the shared delayed-import facade. The optional LLM rewriter receives the same root guidance as separate input, is instructed not to copy it into cell prompts, and the policy removes exact duplicate visual blocks before final submission. Multi-line textarea values are normalized from CRLF/CR to LF and matched as complete line-aligned blocks, preserving unrelated body lines while keeping repeated helper calls idempotent. `grid_prompt_group_context` stores the guidance once at group scope for diagnostics and continuity. Empty visual values are omitted.
- Quality-grid reference images are resolved from visible/partial structured spatial entities first. A `slot` or `loose_position` with `character_id` / `character_db_id` and no explicit `occupant_type` is treated as a character, matching the shared spatial schema; an explicit non-character type is not. If structured references are incomplete, `【【角色名】】` and `〖〖道具名〗〗` markers in the shot prompt are resolved by `world_id + name` as a fallback. Explicitly `offscreen`/`occluded` characters remain excluded even when their names occur in source text. A fallback asset is appended only when its database record has a usable reference image, and the resulting character/prop/location URLs are stored in `grid_image_tasks.reference_images` and sent to `/api/image-edit` through `ref_image_urls`.
- `submit_grid_image_task(item_type=8)` creates an `ai_tool_pipeline_steps` record with `step_type=storyboard_first_frame_grid_split`. The step params store `grid_task_id`, grid layout, and per-cell bindings (`grid_index`, `scene_id`, `batch_item_id`, `placeholder`).
- At an act/group boundary, quality first-frame grids wait for the previous group’s last storyboard frame before submitting the next group. The reference is the split first-frame asset/result URL for that previous storyboard scene, not the full grid image. If that previous frame is still pending/running, the next group remains pending with `waiting=previous_group_first_frame`; once ready, the previous frame is added to the next grid’s `reference_images` and every real cell prompt mentions it as the previous storyboard frame for continuity.
- `waiting=previous_group_first_frame` has its own cap: `StoryboardAutoGenerateConstants.QUALITY_PREVIOUS_REFERENCE_WAIT_MAX_TICKS` (default 30 scheduler ticks). If the previous group reference never becomes available, pending items in the waiting group fail with `previous_group_reference_timeout`, so the batch job can settle as `failed` or `partial` instead of staying active forever.
- After the grid `ai_tools` task succeeds, `task/grid_image_task.py` records the downloaded grid image on `ai_tools.result_url` and dispatches the pipeline step. The global pipeline scheduler and before-finish stage-completion path intentionally skip `storyboard_first_frame_grid_split`; otherwise a failed upstream image submission can enter implementation retry and accidentally execute split before the grid image exists. The pipeline driver splits the grid, skips placeholder cells, creates `storyboard_scene_asset(asset_type="first_frame")`, sets it selected, and updates the owning `storyboard_image_batch_item`. It uses `batch_item_id` first and falls back to `grid_task_id + scene_id` for older records.
- If a grid task times out before the bound `ai_tools` record writes its `result_url`, `task/grid_image_task.py` also scans terminal grid rows whose `ai_tools` result arrived late and sends them through the same download, validation, split, and scene-asset writeback path. This keeps slow synchronous providers from leaving storyboard scenes permanently blank after a local grid polling timeout.
- Before dispatching the split step, the downloaded grid is checked by `utils.image_grid_validator.validate_grid_image()`. If the geometry is not a valid 2x2/3x3 grid, the grid generation is retried up to 2 times. Only after those retries fail are the related batch items marked failed（随后默认转入"宫格失败降级单图直出"，见本文档 §5）, allowing the whole storyboard image batch job to finish instead of binding bad cell crops.
- At the start of every scheduler tick, `StoryboardAgentCliService._process_one_image_batch_job()` reconciles running batch items before checking dependencies. It completes items whose bound `storyboard_scene_asset` now has a result URL, fails items whose bound asset failed, and for quality first-frame grids checks `extra_json.grid_task_id`: terminal grid failures (`FAILED`, `TIMEOUT`, `CANCELLED`, `DOWNLOAD_FAILED`) or completed grids without successful split/writeback mark the owning batch item failed with `grid_first_frame_failed`（quality 批任务会先尝试转入单图降级，见本文档 §5；降级后的 RUNNING item 不再受陈旧 `grid_task_id` 影响）. As a last-resort stale guard, any item that remains `running` for more than `StoryboardAutoGenerateConstants.BATCH_RUNNING_ITEM_TIMEOUT_SECONDS` is marked failed with `batch_item_running_timeout`, so dependent items cannot wait forever.
- If the user deletes all scenes or re-splits the script while a quality first-frame grid batch is still active, pending batch items may point to `storyboard_scene` rows that no longer exist. `StoryboardFirstFrameGridService` now marks those items failed with `scene_deleted` instead of silently filtering them out. This lets the old batch reach a terminal state and prevents it from blocking the next `speed` / `balanced` / `quality` auto-generation request with `active_batch_exists`.
- **生图模型快照透传与对账（2026-08-15 线上事故修复）**：quality 首帧宫格链路此前未透传用户在拆分界面选择的生图模型，`submit_grid_image_task` 内部回退到当时的默认模型（nano-banana-Pro，`task_id=7`），导致用户选择 GPT Image 2（task_id=26）实际按 nano-banana-Pro 生图。现行无偏好兜底已改为 GPT Image 2（`DEFAULT_TEXT_TO_IMAGE_TASK_ID=26`）。规则：
  - `StoryboardFirstFrameGridService._submit_chunk` 必须从**批任务创建时锁定的快照**解析模型（`extra_json.generation_snapshots['image.image_edit'].task_id`，回退 `extra_json.task_type`），通过 `submit_grid_image_task(task_type=...)` 显式透传。禁止在提交时实时读用户偏好：quality 跨幕串行执行时间长，中途偏好变化会导致前后分镜模型/画风不一致。
  - `submit_grid_image_task` 收到显式 `task_type` 后原样使用；所选模型不属于 IMAGE_EDIT 类别时整批 item 明确失败（报错带模型名，禁止静默换模型）。未显式指定时才回退偏好/默认解析，并打 `[GRID] ... 未显式指定生图模型` warning 让隐式解析点在日志中现形。
  - 运行时对账防线：宫格提交后校验返回值 `model_task_id` 与快照一致（`[quality-grid] 宫格提交模型与批任务快照不一致`）；非 quality 批任务提交后同样校验 `submission.model_task_id`（`[batch-model-audit] 批任务提交模型与快照不一致`）。不一致仅打 error 供日志/Sentry 告警，不改变已提交结果。新增链路接入生图时必须透传批任务快照模型，防回归测试见主仓 `tests/services/test_storyboard_first_frame_grid_service.py::test_submit_chunk_passes_locked_task_type_from_batch_snapshot` 与主仓 `tests/script_writer_core/test_submit_grid_image_task_model_passthrough.py`。

## 5. 宫格失败降级单图直出（quality 首帧）

> 本节自 2026-12-08 自主仓 `docs/storyboard/storyboard_auto_missing_images.md` 迁入（商业实现细节不随社区仓分发）。

线上事故背景：模型在"少格 + 空占位格"的宫格 prompt 下经常直接输出满幅单图（无 2x2 分割线），几何校验正确拒收，但宫格失败后整条幕级串行链被 `fail_downstream` 级联判死（一次失败 = 整批报废，后续所有分镜只带 `previous_group_failed` 标记，不再发起任何生成）。为此引入受控降级路径：

- **开关**：`StoryboardFeatureFlags.GRID_FIRST_FRAME_SINGLE_FALLBACK_ENABLED`（默认开，进管理员常量页）。关闭即回到旧的级联判死行为。
- **触发条件**（全部满足）：quality + first_frame 批任务；item `error_code=grid_first_frame_failed`（覆盖几何校验失败、宫格超时、ComfyUI FAILED、下载失败、拆分回写失败等全部宫格终态失败）；item 尚未带降级标记（每 item 每批任务仅降级一次，防循环）。
- **执行位置**：`StoryboardAgentCliService._process_one_image_batch_job()` 在 reconcile 之后、quality 决策分支之前：`_prepare_grid_fallback_items()` 把 FAILED item 复活为 PENDING 并写 `extra_json.degraded_from_grid_to_single=True`（同时清 `error_code/error_message`，并通过 JSON_MERGE_PATCH null 删除陈旧 `grid_task_id`，防止降级后的单图任务再被宫格对账误杀）；`_submit_grid_fallback_items()` 随后逐 item 调 `generate_image()` 提交单图直出。
- **单图提交语义**：模型沿用批任务创建时锁定的快照（item `extra_json.generation_snapshots` 优先，回退 job 快照，禁止回退实时偏好）；`source_image` 用 `extra_json.previous_group_reference_url`（宫格提交时已存好的前一幕末帧，保持跨幕连贯性）；prompt 复用 `extra_json.grid_prompt_cell_context.prompt_text`（LLM 精修过的格子提示词，缺省回退场景默认 prompt）；`force_bypass=True` 跳过 location 参考图 readiness 检查（降级已是兜底路径）。
- **快照 slot 不匹配兜底**：批任务以 `mode=text_to_image` 创建时快照只锁了 `image.text_to_image` 一个 slot，而带 `previous_group_reference_url` 的 item 默认走 `image_edit` 提交，必被 `generate_image` 以 `MODEL_MODE_UNSUPPORTED` 拒收。此时降级提交退化为纯文生图（放弃前一幕参考图，打 `[grid-fallback] ... 退化为 text_to_image` warning），与批任务声明的 mode 语义一致；快照为空（旧数据）时不做此检查，维持实时偏好重建的既有行为。
- **结果**：提交成功 → item 置 RUNNING，由既有 asset 轮询对账自然完成（`resolve_scene_generation_bindings` 自动选中）；提交失败 → item FAILED（`grid_fallback_submit_failed`），**不再二次降级**，此时后续组按既有 `fail_downstream` 语义判死。
- **与"quality 宁可失败也不降级"原则的关系**：该原则针对的是**参考图缺失时不得无参考生成**（避免画面一致性崩坏），本降级针对的是**宫格格式失败后换用单图通道**（参考图照常携带、模型快照不变），不违反一致性目标。设计约束修订见主仓 `docs/storyboard/storyboard_quality_strict_act_sequence_design.md`。
- 状态接口 `_batch_item_summary` 透出 `degraded_from_grid_to_single` 布尔字段供前端/排查感知；前端无需改造（item 走 failed → running → completed 的既有展示路径）。
- 诊断日志 tag：`[grid-fallback]`。防回归测试：主仓 `tests/storyboard/test_storyboard_agent_cli_service.py::test_grid_fallback_*`（8 例）。

## 6. Agent CLI：3D 空间拆分参数与能力

> 本节自 2026-12-08 自主仓 `docs/storyboard/storyboard_agent_cli.md` 迁入（商业实现细节不随社区仓分发）。

**3D 空间拆分**（2026-11-28）：CLI/命令面拆分透传 `--enable-director-stage`（store_true）与
`--sequence-mode`（speed/balanced/quality）。three_scene_code（分镜级 3D 空间代码 + location
world 上提）的生成前提是两者**同时**传 `enable_director_stage=true` + `sequence_mode=quality`
（效果模式，仅商业版，社区版返回 `enterprise_only`——命令入口与 web 路由双层拦截）。此前
CLI 缺这两个参数，agent/CLI 拆分永远拿不到 3D（HTTP 命令面 2026-11-18 已修，本次补齐 CLI 侧）。

- 参数定义位置：主仓 `scripts/storyboard_agent_cli.py`（`split-from-script` 子命令；
  `--enable-director-stage` 为 `store_true`，`--sequence-mode` 取值 `speed` / `balanced` /
  `quality`）；服务侧透传见主仓 `services/storyboard_agent_cli_service.py`。
- 拆出带 3D 空间故事板的调用形态（命令形态同时保留在主仓
  `docs/storyboard/storyboard_agent_cli.md`）：

  ```bash
  python -m scripts.storyboard_agent_cli split-from-script --storyboard-id 10 --user-id 1 \
    --auth-token "<auth_token>" --model deepseek-v4-flash \
    --enable-director-stage --sequence-mode quality
  ```

- 拆分完成后用 `list-scenes` 逐镜核对 `has_three_scene_code:true`（字段语义见本文档 §7）；
  重拆已有故事板：`delete-storyboard` → `create-storyboard-from-script` →
  `split-from-script`（id 会变）。

## 7. Agent CLI：3D 审查预判字段

> 本节自 2026-12-08 自主仓 `docs/storyboard/storyboard_agent_cli.md` 迁入（商业实现细节不随社区仓分发）。

**3D 审查预判字段**（2026-11-28）：`list-scenes` 每镜摘要与 `scene-context` 返回均新增
`has_three_scene_code` / `has_three_ref`（与 shot_conformity 模块字段同名同口径）。code 有而截图无
→ 批次生图完成后的自动 3D 一致性审查将**降级**（无机位截图，机位判断把握有限）；code 无 → 审查
不受理。详见主仓 `docs/storyboard/shot_conformity_review.md` §6/§7 与 SKILL.md「3D conformity review」节。

## 8. Agent CLI：效果模式首帧画风注入（QualityStoryboardPromptPolicy）

> 本节自 2026-12-08 自主仓 `docs/storyboard/storyboard_agent_cli.md` 迁入（商业实现细节不随社区仓分发）。

商业版 `quality + first_frame` 使用独立的首帧宫格链路。画风注入、LLM 约束文案和润色后恢复由
`enterprise.services.storyboard_quality_sequence.QualityStoryboardPromptPolicy` 实现，公共层通过延迟加载门面调用；
每格 prompt 在 LLM 润色前携带画风约束，润色后、提交宫格任务前再次兜底，避免 LLM 改写造成画风丢失。
