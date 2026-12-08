# Storyboard Auto Missing Images

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约、预览、手动编辑与普通生图，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。

> 总览选中范围生成、批量配音/视频和事务删除的交互及接口说明见
> `docs/storyboard/storyboard_batch_operations.md`。图片/视频接口的 `scene_ids` 为可选参数；省略时保持本文描述的全故事板补全行为。

## Goal

When `web/storyboard.html` opens a storyboard, the page automatically submits generation jobs for scene nodes that do not have a first-frame image yet. The same batch capability is exposed to external agents through CLI and HTTP, so frontend and agents share one implementation path.

## Shared Commands

CLI batch generation:

```bash
python -m scripts.storyboard_agent_cli auto-generate-missing-images \
  --storyboard-id 10 \
  --user-id 1 \
  --auth-token short-lived-auth-token \
  --asset-type first_frame \
  --limit 5 \
  --sequence-mode balanced
```

HTTP batch generation:

```bash
curl -X POST http://localhost:9003/api/storyboard/10/auto-generate-missing-images \
  -H "Authorization: Bearer short-lived-auth-token" \
  -H "Content-Type: application/json" \
  -d '{"asset_type":"first_frame","mode":"auto","limit":5,"sequence_mode":"balanced","task_type":7}'
```

The response includes `batch_id`. Use it to poll orchestration progress:

```bash
python -m scripts.storyboard_agent_cli storyboard-image-batch-status \
  --batch-id 88 \
  --user-id 1
```

```bash
curl http://localhost:9003/api/storyboard/image-batches/88/status \
  -H "Authorization: Bearer short-lived-auth-token"
```

CLI storyboard status:

```bash
python -m scripts.storyboard_agent_cli storyboard-task-status \
  --storyboard-id 10 \
  --user-id 1 \
  --asset-type first_frame
```

HTTP storyboard status:

```bash
curl http://localhost:9003/api/storyboard/10/task-status?asset_type=first_frame \
  -H "Authorization: Bearer short-lived-auth-token"
```

## 前端闪烁防护（宫格整图 vs 单格首帧）

效果模式九宫格/四宫格生成时，`ai_tools.result_url` 先是整张宫格图（常在 `storyboard/temp/`），拆分后 `storyboard_scene_asset.result_url` 才是单格 `first_frame/`。

若轮询里用宫格 URL 覆盖已有单格 URL，时间轴缩略图会在「整图 / 单格」间来回闪。前端约定：

- `preferSceneMediaUrl` / batch apply：**禁止用宫格整图覆盖非宫格首帧 URL**
- `updateSceneThumb` / 主预览：媒体签名未变时跳过 `innerHTML` 重建，避免同 URL 重复解码闪烁

后端 `_asset_task_info` 仅在 asset 无 `result_url` 时才用 `ai_tools.result_url` 兜底。

## 涂鸦编辑 / 手动选中首帧保护

自动补全 batch 轮询（`applyImageBatchStatus`）会带上 item 的 `asset_id` / `result_url`。  
若用户已通过**涂鸦编辑上传**或**右侧候选点击**把 `selectedFirstFrameId` 切到其它资产，batch item 往往仍指向生成时的旧 asset。

前端约定（`shouldApplyBatchFirstFrameToScene`）：

- 场景**无选中** → 允许 batch 写入（补全缺失）
- 场景选中 **===** batch `asset_id` → 允许同步 URL（宫格拆分、任务完成回写）
- 场景选中 **!==** batch `asset_id` → **禁止**覆盖 `firstFrameUrl` / `selectedFirstFrameId`

否则会出现：涂鸦保存成功后，因页面仍在「补全中 x/y」轮询，隔几秒预览又跳回原图。

## 批量完成后的候选区同步（develop_f1212）

场景轮询的收尾候选刷新（`finishScenePolling` → `loadSceneCandidates`）带 `pollHadActivity` 门控：
只有场景轮询恰好覆盖到「生成中→完成」迁移时才会执行。批量轮询（`pollImageBatchStatus`）通常
先于场景轮询看到完成，而此时场景轮询可能早已停止——右侧候选面板会停留在旧的失败占位卡，
新图不显示为选中候选（首帧 / 参考生两种模式同链路；参考生视频模式手动「补全分镜图」场景最易触发）。

修复（`auto_missing_images.js`）：`handleBatchUpdate` 在每轮 tick 对比前后 item 状态
（`pickNewlyCompletedSceneIds`，prev 未完成 → now completed/already_ready），对每个新完成分镜：

1. 调 `GET /scene/{id}/task-status` 触发服务端延迟选中绑定（`resolve_scene_generation_bindings`）；
2. `loadSceneCandidates` 拉最新候选（含 selected 标记）；
3. 局部重绘：缩略图 `updateSceneThumb`、当前分镜的候选区 `updateCurrentSceneDetail`、
   视频助手模式下同步媒体槽（`refreshSceneFirstFrameSlot`）并刷新 `Region.AGENT_PANEL`。

这样批量补图完成后，无论首帧还是参考生视频模式，新图都会立即以「选中候选」出现在右侧面板，
与场景轮询收尾路径行为一致。diff 为纯函数放在 `auto_missing_images_state.js`，vitest 单测覆盖。

## Billing Boundary

`auto-generate-missing-images` creates one orchestration job. In `speed` and `balanced` it selects scenes that need an image and calls the existing `StoryboardAgentCliService.generate_image()` method for each submitted scene. In `quality + first_frame` it submits same-act storyboard first-frame grids through `StoryboardFirstFrameGridService`, then `task/grid_image_task.py` cuts the grid and writes each cell back as `storyboard_scene_asset(first_frame)`.

That means billing and permission behavior remain on the existing image-generation chain:

1. `generate_image()` calls `generate_text_to_image` or `edit_image`; quality first-frame grid calls `submit_grid_image_task(item_type=8, mode="image_edit")`.
2. Those tools call the existing image endpoints with `auth_token`.
3. The image endpoints perform the current auth and computing-power deduction.

The batch command requires a non-empty `auth_token`. It skips scenes that already have a result URL and skips scenes whose selected task is already pending or processing.

`limit` semantics: **omitting `limit` (or passing `limit=0`) means "no cap"** — all missing scenes are planned in one batch. The scheduler still paces submission per tick (`QUALITY_GRID_BATCHES_PER_TICK`, etc.), so an uncapped batch does not flood the generation chain. Passing a positive `limit` caps the number of *planned* (pending) scenes for this batch; excess missing scenes are marked `limit_reached`/`skipped` within this batch and must be picked up by a later request. A positive `limit` is clamped to `[1, StoryboardAutoGenerateConstants.MAX_BATCH_LIMIT]`.

## Idempotency and Duplicate Click Protection

`auto-generate-missing-images` is idempotent while a matching orchestration job is still active. The backend stores an `idempotency_key` in `storyboard_image_batch_job.extra_json`, derived from the storyboard, user, asset type, sequence mode, image mode, selected image task, ratio, image size, count, limit, prompt, source image, and `stop_on_error`.

- If the same request is repeated while the previous batch is `pending` or `running`, the service returns the existing batch status with `idempotent_reuse=true` and does not create another job or another set of items.
- If the same storyboard and asset type already has an active batch with different generation parameters, the service raises `active_batch_exists`. The HTTP endpoint maps it to `409`, including the active batch id and mode in the response payload, plus `active_queue_state` / `active_queue_ahead` (see "批次排队态与界面反馈") so the frontend can say whether the existing batch is queued, waiting for sign-in, or already generating.
- Once a batch reaches a terminal state (`completed`, `failed`, or `partial`), a new request may be created. Scenes that already have a selected result URL are still skipped by planning, so failed or still-missing scenes can be retried without regenerating completed frames.

## Sequence Modes

`auto-generate-missing-images` creates a storyboard image batch orchestration job and returns `batch_id` immediately. The job is advanced solely by the scheduler (`task/storyboard_image_batch_task.py` → `process_image_batch_jobs`), which runs every `StoryboardAutoGenerateConstants.BATCH_SCHEDULER_INTERVAL_SECONDS` (7s). The HTTP handler intentionally does **not** advance the job synchronously: doing so would race with the scheduler and could double-submit the same pending item (producing two `ai_tools` records with identical prompts for one scene). The orchestration job never writes generation tasks directly; it calls `generate_image()` only when an item is ready.

Each tick advances only the oldest N active jobs (`StoryboardImageBatchJobModel.list_active`, ordered by `id ASC`), where N is the hot-updatable system config `storyboard.batch_scheduler_job_limit` (default `StoryboardAutoGenerateConstants.BATCH_SCHEDULER_JOB_LIMIT = 10`, clamped to `[BATCH_SCHEDULER_JOB_LIMIT_MIN, BATCH_SCHEDULER_JOB_LIMIT_MAX]` = 1–200; adjust it in the admin panel "系统配置" page, effective within ~30s without restart). When peak-hour active jobs exceed N, newer jobs queue behind older long-running batches (serial `balanced`/`quality` chains drain slowly) and their items stay `pending` — the user-visible symptom is "storyboard images never generate". Raising N widens fairness; the clamp bounds per-tick reconciliation cost.

Batches that are **waiting for the owner's session** (`extra_json.session_waiting=1`, see "批次与用户会话") are excluded from `list_active` and therefore do not consume any of the N slots: they never submit anyway, and holding a slot would only lengthen the queue at peak hours. They are picked up by `StoryboardImageBatchJobModel.list_session_waiting` (bounded by `SESSION_WAITING_SCAN_LIMIT`) and only reconciled / resumed / timed out in the same tick.

### 批次排队态与界面反馈

批次**一创建即置 `running`**（`_persist_image_batch_planned_counts` 发现有待提交项就置 running），单看 `status` 分不清「还没排到」和「已在生成」。2026-12-06 批次 2903 即典型：高峰期活跃批次超过调度上限，批次在队列里排了 23 分钟，界面一直显示「补全中 0/7」，后台没有任何 `ai_tools` 落库。为此补充两个口径：

- **调度器首次处理某个批次时**，在 `storyboard_image_batch_job.extra_json.scheduled_at` 落下时间戳（仅首次，与置 running 的那条 UPDATE 合并写入）。`scheduled_at` 存在 ⇔ 已拿到过调度名额。
- **状态接口 / 409 载荷**据此给出排队态（`StoryboardAgentCliService._batch_queue_state`）：

| `queue_state` | 含义 | `queue_ahead` |
|---------------|------|---------------|
| `queued` | 已创建，尚未拿到调度名额 | 排在前面、会占用调度名额的活跃批次数（`count_active_before`，过滤条件与 `list_active` 完全一致） |
| `waiting_session` | 等待归属用户重新登录 | `null` |
| `running` | 已被调度器处理过，正在推进 | `null` |
| `completed` / `failed` / `partial` | 终态，沿用 `status` 名 | `null` |

`scheduled_at` 上线前创建的存量批次没有该字段：只要已有 `running`/`completed` 的 item 就视为已开始，避免部署瞬间被误报成排队中。`status` 字段的取值保持不变，`queue_state` 是纯新增字段，旧客户端不受影响。

**界面反馈**（`web/js/storyboard/auto_missing_images*.js`）：

- 批次排队中，一键补全按钮显示「排队中（前面还有 N 个任务）」而不是「补全中 0/N」；按钮锁定时点按同样告知排在第几位。等待重新登录时显示「登录已失效，重新登录后自动继续」。
- 提交收到 `409 active_batch_exists` 或幂等复用已有批次时，前端接管该批次的轮询，并**给出提示**（`autoImageBatchTakenOverMessage`）——此前 409 被静默吞掉，用户点了按钮没有任何反馈。
- 批次进入 `failed` / `partial` 时弹出原因（`batchTerminalNotice`）：跳过 `previous_group_failed` / `dependency_failed` 这类级联码去找根因；已知技术码给短标签，其余剥掉 `grid fallback submit failed:` / `宫格生图失败:` 前缀后透出后端 `error_message`（截断 80 字）。提示只经 `showToast`（`textContent`）输出，不拼 `innerHTML`。

Because the handler returns before the scheduler submits anything, the response's `submitted_count` is **not** "tasks already pushed this tick". It is the fixed **planned count** for this round (`pending` + `already_running` items), written once at plan time and never mutated by later ticks. Poll the status endpoint to follow actual progress through the `pending` → `running` → `completed`/`failed` transitions (see "Status Response Fields" below). Do **not** interpret `submitted_count` as a live submission counter.

- `speed`: submit all missing images (up to `limit`; omitted/`0` = no cap) without referencing neighboring frames.
- `balanced` (default): scenes in different parsed groups can submit concurrently. Within the same group, each missing scene waits for the previous scene result and then submits as `image_edit` with the previous result URL as `source_image`.
- `quality + first_frame`: **按镜分流（2026-11-03 终稿）**——scene 带 `three_scene_code`（3D 空间代码）的镜**一律单镜直出**（`StoryboardFirstFrameGridService.process_job(skip_scene_ids=...)` 排除；幕级串行状态机收全量 items 不受 skip 影响）；**无 3D 的镜保持宫格拼图**（旧行为）。实验依据：E1/E2 对照证实宫格多格拼图对构图服从度随格子序号衰减（格 2+ 主体丢失），单镜直出 9/9 正确。
  - **3D 空间 → 生图同时走文字构图指令和机位截图**。`three_composition.py` 把 three_scene_code 链重放为构图指令文字：机位在焦点哪一侧、到焦点多少米、机位高低、人和道具在画面左还是右。不按距离命名景别，不写「右前 / 右后」这类方位词，不按离人远近把道具写成「在手中」或「在身旁」，也不写「必须以某个人物为构图中心」。画面左右以测量出的位置为准，画面描述里的三分线不能把人或道具改到另一侧。图例写明成图左右以 3D 截图为准，后面的场景图只提供材质和气氛。物体特写可以只拍物体。用户改机位后，下一次生图会按最新代码重算这段文字。
  - 前端 `three_shot_capture.js` 在每次生图前按当前预览重放并上传机位截图，写入 `prompt_json.three_shot_ref_image`。`generate_image` 把这张图插到**图片**参考图首位，图例为「图1是3D空间构图：本镜机位视角」。场景库照片留在参考图里。它不进入 `scene_context`，因此不会混进视频参考图。缺截图时降级为纯文字，不阻断生图。整批强制单镜可用 `StoryboardFeatureFlags.QUALITY_GRID_FIRST_FRAME_ENABLED = False`（实验临时态）。
  - **已有场景图时，不再另生成去掉人的场景图。** 效果模式、速度模式、均衡模式都不在人物图之前提交空镜底图，也不再按视线夹角或 2×2 宫格重做一张不含人物的场景照片。分镜上已经写下的 `scene_background_plate` 不参与这次出图，不顶替场景库 `reference_image`。每个分镜图同时参考场景库里已有的场景图和这一镜的 3D 截图（截图缺失时只留场景图和文字构图指令）。效果模式和均衡模式规划时，写了 `three_scene_code` 的镜头不写 `dependency_scene_id`：不等前一镜人物图，也不把前一镜成图附在参考图末尾。没有机位的镜头仍按原链等待并引用前一镜；前一镜带机位时，这条链继续挂在它上面。速度模式不建依赖。视频批次本来就不走出镜。进程要重启后，新的人物图批次才会按这条规则出图。

`quality` is an enterprise-only sequence mode. The storyboard UI keeps the "效果" option visible in community builds, but clicking it shows "效果模式仅商业版支持，请购买商业版后使用" and does not persist the mode. CLI/HTTP calls are guarded by the shared service as well: community edition requests with `sequence_mode=quality` fail with `enterprise_only` (`403` on HTTP). Enterprise edition keeps the behavior described below.

Quality grid details (only applies when `QUALITY_GRID_FIRST_FRAME_ENABLED=True`):

- 企业版效果模式由 `enterprise.services.storyboard_quality_sequence` 决定幕级推进顺序。每个调度周期只允许最早未完成的一幕进入宫格生成；同一幕超过一个宫格时，也必须等待当前宫格完成并回写分镜首帧后才会提交下一宫格。
- 下一幕只能引用前一幕最后一个分镜的已拆分首帧，不能引用完整宫格图，也不能在参考图缺失时降级无参考生成。前一幕失败会将所有后续未开始幕标记为 `previous_group_failed`；前一幕已经结束但首帧长期未回写时，下一幕以 `previous_group_reference_timeout` 失败。注意：宫格终态失败（`grid_first_frame_failed`）默认会先走"宫格失败降级单图直出"（见下节），只有降级提交也失败或开关关闭时才会触发 `previous_group_failed` 级联。
- 拆分发布阶段会调用企业版策略预提交场景参考图：新建且缺图的顶层场景先按最多 4 个一批提交 2x2 t2i 宫格；父图就绪后，再为其子场景提交 3x3 i2i 宫格。两条路径都携带 `location.id`，切图结果按数据库 ID 回写。场景图生成不会阻止分镜数据发布。
- `quality + first_frame` 在创建 `storyboard_image_batch_job` 前执行全批场景参考图预检。宫格运行中返回 HTTP 202 `waiting_location_references`，不创建 job/item，前端按 `retry_after_ms` 补偿轮询；顶层父场景缺图返回 HTTP 409 `quality_parent_reference_missing`，展示 `blockers` 和受影响分镜，同样不创建 batch。
- 每次 202 复检都会从数据库恢复状态：顶层 t2i 参考图回写后提交下一层子场景 i2i 宫格，直到所有目标分镜场景就绪才在全局创建锁内复检并创建首帧 batch。宫格失败返回 409 `location_reference_generation_failed`，禁止自动无限重提，也不回退到普通分镜 t2i。
- `active_batch_exists` 仍按原语义恢复已有批次；202/409 的场景预检响应不是批次状态，前端不得传给 `applyImageBatchStatus()`。
- **缺场景参考图的超时降级（balanced/speed 模式）**：`generate_image` 在 `_check_location_grid_readiness` 发现 scene 引用的 location 缺 `reference_image` 且有运行中九宫格任务时抛 `WAITING_GRID`。quality 模式严格失败（见上文）；**balanced/speed 模式保持 PENDING 等待，但累加 `extra_json.location_grid_wait_count`，超过 `BALANCED_LOCATION_REFERENCE_WAIT_MAX_TICKS`（默认 30，与 quality 对齐）后放弃等待，降级走 `text_to_image` 文生图**（`generate_image(mode="text_to_image", force_bypass=True)`），保证九宫格卡死时分镜仍能生成。降级后 `extra_json.degraded_from_location_reference=True` 供诊断，诊断日志 tag `[batch-loc] degraded to t2i after N ticks`。这是 balanced/speed 与 quality 的关键差异：前者宁可降级也不卡住，后者宁可失败也不降级。
- 1-4 ready scenes use a 2x2 grid; 5-9 use a 3x3 grid; a single ready scene still uses 2x2 with placeholders to keep the quality-mode grid path uniform.
- Grid size is decided after parsed-group partitioning. For example, if one displayed act contains multiple parsed groups of 3, 2, and 1 shots, each group is processed independently instead of being merged into one 3x3 grid.
- `limit` keeps its planning meaning: maximum real scenes planned for the batch (omitted/`0` = no cap; positive value clamped to `MAX_BATCH_LIMIT`). Per scheduler tick throughput is controlled separately by `StoryboardAutoGenerateConstants.QUALITY_GRID_BATCHES_PER_TICK`.
- The grid uses the storyboard/job ratio (`job.ratio` or `storyboard.workflow_ratio`), not a hard-coded `16:9`.
- Each real cell prompt is built with a two-layer prompt flow. In enterprise edition, `storyboard_scene.prompt_json.spatial_world` provides an episode-level registry of multiple local `space_units`; `storyboard_scene.prompt_json.spatial_layout` references the current shot's `space_unit_refs`, anchors, and `camera_pose`. The enterprise spatial engine (`enterprise.services.storyboard_spatial`) derives `derived_screen_position` from `camera_pose + position_3d`, so raw LLM `screen_position` is only a fallback. The community facade (`services.storyboard_spatial`) keeps legacy v1 `spatial_layout` payloads readable but does not enable quality-grid projection. The optional LLM prompt rewriter receives `spatial_layout`, `visible_entities`, `hidden_continuity_entities`, and the derived projection context, so it can reason about continuity without inventing new seat/slot positions. The final image-generation prompt stays clean: it describes only visible/partial entities in natural image language; `offscreen`/`occluded` continuity entities are not written as visible subjects, their names are removed from the final prompt if the source text leaks them, and they do not enter that cell's reference indices. The service stores each submitted cell's final prompt and spatial summary in `storyboard_image_batch_item.extra_json.grid_prompt_cell_context`; the group-level summary is stored in `grid_prompt_group_context` and is passed to the next act/group as `previous_grid_prompt_context` for continuity reference.
- In quality mode, QS performs one compact two-dimensional review after prompt rewriting when a shot provides fixed `point_id`, `physical_position.side`, raw `screen_position`, and a complete `screen_axis_mapping`. The reviewer rejects only an explicit left/right reversal, then sends the issue and the previous QS output back to the same model for one targeted repair. Mirrored axis mappings are valid; center, center-left/center-right, depth, occlusion, missing facts, and ambiguous descriptions do not trigger review failure.
- Quality-grid `style` is emitted once at the grid JSON root as `global_visual_guidance.image_style`; it is no longer repeated in every `shots[].prompt_text`. (`composition_preference` was dropped from `global_visual_guidance` on 2026-12-08 — the composition preference feature was retired; see `docs/storyboard/composition_preference_removal.md`.) Grid-canvas formatting rules such as no text, captions, numbers, or blank caption bars live separately in `grid_output_constraints`, so they cannot be confused with visual style guidance. The root visual object also carries one `application_rule`: it applies to every non-placeholder cell, while explicit per-cell camera, framing, subject placement, and composition constraints take precedence. The commercial policy is implemented by `enterprise.services.storyboard_quality_sequence.QualityStoryboardPromptPolicy` and loaded through the shared delayed-import facade. The optional LLM rewriter receives the same root guidance as separate input, is instructed not to copy it into cell prompts, and the policy removes exact duplicate visual blocks before final submission. Multi-line textarea values are normalized from CRLF/CR to LF and matched as complete line-aligned blocks, preserving unrelated body lines while keeping repeated helper calls idempotent. `grid_prompt_group_context` stores the guidance once at group scope for diagnostics and continuity. Empty visual values are omitted.
- Quality-grid reference images are resolved from visible/partial structured spatial entities first. A `slot` or `loose_position` with `character_id` / `character_db_id` and no explicit `occupant_type` is treated as a character, matching the shared spatial schema; an explicit non-character type is not. If structured references are incomplete, `【【角色名】】` and `〖〖道具名〗〗` markers in the shot prompt are resolved by `world_id + name` as a fallback. Explicitly `offscreen`/`occluded` characters remain excluded even when their names occur in source text. A fallback asset is appended only when its database record has a usable reference image, and the resulting character/prop/location URLs are stored in `grid_image_tasks.reference_images` and sent to `/api/image-edit` through `ref_image_urls`.
- `submit_grid_image_task(item_type=8)` creates an `ai_tool_pipeline_steps` record with `step_type=storyboard_first_frame_grid_split`. The step params store `grid_task_id`, grid layout, and per-cell bindings (`grid_index`, `scene_id`, `batch_item_id`, `placeholder`).
- At an act/group boundary, quality first-frame grids wait for the previous group’s last storyboard frame before submitting the next group. The reference is the split first-frame asset/result URL for that previous storyboard scene, not the full grid image. If that previous frame is still pending/running, the next group remains pending with `waiting=previous_group_first_frame`; once ready, the previous frame is added to the next grid’s `reference_images` and every real cell prompt mentions it as the previous storyboard frame for continuity.
- `waiting=previous_group_first_frame` has its own cap: `StoryboardAutoGenerateConstants.QUALITY_PREVIOUS_REFERENCE_WAIT_MAX_TICKS` (default 30 scheduler ticks). If the previous group reference never becomes available, pending items in the waiting group fail with `previous_group_reference_timeout`, so the batch job can settle as `failed` or `partial` instead of staying active forever.
- After the grid `ai_tools` task succeeds, `task/grid_image_task.py` records the downloaded grid image on `ai_tools.result_url` and dispatches the pipeline step. The global pipeline scheduler and before-finish stage-completion path intentionally skip `storyboard_first_frame_grid_split`; otherwise a failed upstream image submission can enter implementation retry and accidentally execute split before the grid image exists. The pipeline driver splits the grid, skips placeholder cells, creates `storyboard_scene_asset(asset_type="first_frame")`, sets it selected, and updates the owning `storyboard_image_batch_item`. It uses `batch_item_id` first and falls back to `grid_task_id + scene_id` for older records.
- If a grid task times out before the bound `ai_tools` record writes its `result_url`, `task/grid_image_task.py` also scans terminal grid rows whose `ai_tools` result arrived late and sends them through the same download, validation, split, and scene-asset writeback path. This keeps slow synchronous providers from leaving storyboard scenes permanently blank after a local grid polling timeout.
- Before dispatching the split step, the downloaded grid is checked by `utils.image_grid_validator.validate_grid_image()`. If the geometry is not a valid 2x2/3x3 grid, the grid generation is retried up to 2 times. Only after those retries fail are the related batch items marked failed（随后默认转入"宫格失败降级单图直出"，见下节）, allowing the whole storyboard image batch job to finish instead of binding bad cell crops.
- At the start of every scheduler tick, `StoryboardAgentCliService._process_one_image_batch_job()` reconciles running batch items before checking dependencies. It completes items whose bound `storyboard_scene_asset` now has a result URL, fails items whose bound asset failed, and for quality first-frame grids checks `extra_json.grid_task_id`: terminal grid failures (`FAILED`, `TIMEOUT`, `CANCELLED`, `DOWNLOAD_FAILED`) or completed grids without successful split/writeback mark the owning batch item failed with `grid_first_frame_failed`（quality 批任务会先尝试转入单图降级，见下节；降级后的 RUNNING item 不再受陈旧 `grid_task_id` 影响）. As a last-resort stale guard, any item that remains `running` for more than `StoryboardAutoGenerateConstants.BATCH_RUNNING_ITEM_TIMEOUT_SECONDS` is marked failed with `batch_item_running_timeout`, so dependent items cannot wait forever.
- If the user deletes all scenes or re-splits the script while a quality first-frame grid batch is still active, pending batch items may point to `storyboard_scene` rows that no longer exist. `StoryboardFirstFrameGridService` now marks those items failed with `scene_deleted` instead of silently filtering them out. This lets the old batch reach a terminal state and prevents it from blocking the next `speed` / `balanced` / `quality` auto-generation request with `active_batch_exists`.
- **生图模型快照透传与对账（2026-08-15 线上事故修复）**：quality 首帧宫格链路此前未透传用户在拆分界面选择的生图模型，`submit_grid_image_task` 内部回退到当时的默认模型（nano-banana-Pro，`task_id=7`），导致用户选择 GPT Image 2（task_id=26）实际按 nano-banana-Pro 生图。现行无偏好兜底已改为 GPT Image 2（`DEFAULT_TEXT_TO_IMAGE_TASK_ID=26`）。规则：
  - `StoryboardFirstFrameGridService._submit_chunk` 必须从**批任务创建时锁定的快照**解析模型（`extra_json.generation_snapshots['image.image_edit'].task_id`，回退 `extra_json.task_type`），通过 `submit_grid_image_task(task_type=...)` 显式透传。禁止在提交时实时读用户偏好：quality 跨幕串行执行时间长，中途偏好变化会导致前后分镜模型/画风不一致。
  - `submit_grid_image_task` 收到显式 `task_type` 后原样使用；所选模型不属于 IMAGE_EDIT 类别时整批 item 明确失败（报错带模型名，禁止静默换模型）。未显式指定时才回退偏好/默认解析，并打 `[GRID] ... 未显式指定生图模型` warning 让隐式解析点在日志中现形。
  - 运行时对账防线：宫格提交后校验返回值 `model_task_id` 与快照一致（`[quality-grid] 宫格提交模型与批任务快照不一致`）；非 quality 批任务提交后同样校验 `submission.model_task_id`（`[batch-model-audit] 批任务提交模型与快照不一致`）。不一致仅打 error 供日志/Sentry 告警，不改变已提交结果。新增链路接入生图时必须透传批任务快照模型，防回归测试见 `tests/services/test_storyboard_first_frame_grid_service.py::test_submit_chunk_passes_locked_task_type_from_batch_snapshot` 与 `tests/script_writer_core/test_submit_grid_image_task_model_passthrough.py`。

Inserted scenes that have no parsed group metadata inherit the previous scene's group. If the first scene has no group metadata, it uses a temporary manual group.

## 宫格失败降级单图直出（quality 首帧）

线上事故背景：模型在"少格 + 空占位格"的宫格 prompt 下经常直接输出满幅单图（无 2x2 分割线），几何校验正确拒收，但宫格失败后整条幕级串行链被 `fail_downstream` 级联判死（一次失败 = 整批报废，后续所有分镜只带 `previous_group_failed` 标记，不再发起任何生成）。为此引入受控降级路径：

- **开关**：`StoryboardFeatureFlags.GRID_FIRST_FRAME_SINGLE_FALLBACK_ENABLED`（默认开，进管理员常量页）。关闭即回到旧的级联判死行为。
- **触发条件**（全部满足）：quality + first_frame 批任务；item `error_code=grid_first_frame_failed`（覆盖几何校验失败、宫格超时、ComfyUI FAILED、下载失败、拆分回写失败等全部宫格终态失败）；item 尚未带降级标记（每 item 每批任务仅降级一次，防循环）。
- **执行位置**：`StoryboardAgentCliService._process_one_image_batch_job()` 在 reconcile 之后、quality 决策分支之前：`_prepare_grid_fallback_items()` 把 FAILED item 复活为 PENDING 并写 `extra_json.degraded_from_grid_to_single=True`（同时清 `error_code/error_message`，并通过 JSON_MERGE_PATCH null 删除陈旧 `grid_task_id`，防止降级后的单图任务再被宫格对账误杀）；`_submit_grid_fallback_items()` 随后逐 item 调 `generate_image()` 提交单图直出。
- **单图提交语义**：模型沿用批任务创建时锁定的快照（item `extra_json.generation_snapshots` 优先，回退 job 快照，禁止回退实时偏好）；`source_image` 用 `extra_json.previous_group_reference_url`（宫格提交时已存好的前一幕末帧，保持跨幕连贯性）；prompt 复用 `extra_json.grid_prompt_cell_context.prompt_text`（LLM 精修过的格子提示词，缺省回退场景默认 prompt）；`force_bypass=True` 跳过 location 参考图 readiness 检查（降级已是兜底路径）。
- **快照 slot 不匹配兜底**：批任务以 `mode=text_to_image` 创建时快照只锁了 `image.text_to_image` 一个 slot，而带 `previous_group_reference_url` 的 item 默认走 `image_edit` 提交，必被 `generate_image` 以 `MODEL_MODE_UNSUPPORTED` 拒收。此时降级提交退化为纯文生图（放弃前一幕参考图，打 `[grid-fallback] ... 退化为 text_to_image` warning），与批任务声明的 mode 语义一致；快照为空（旧数据）时不做此检查，维持实时偏好重建的既有行为。
- **结果**：提交成功 → item 置 RUNNING，由既有 asset 轮询对账自然完成（`resolve_scene_generation_bindings` 自动选中）；提交失败 → item FAILED（`grid_fallback_submit_failed`），**不再二次降级**，此时后续组按既有 `fail_downstream` 语义判死。
- **与"quality 宁可失败也不降级"原则的关系**：该原则针对的是**参考图缺失时不得无参考生成**（避免画面一致性崩坏），本降级针对的是**宫格格式失败后换用单图通道**（参考图照常携带、模型快照不变），不违反一致性目标。设计约束修订见 `docs/storyboard/storyboard_quality_strict_act_sequence_design.md`。
- 状态接口 `_batch_item_summary` 透出 `degraded_from_grid_to_single` 布尔字段供前端/排查感知；前端无需改造（item 走 failed → running → completed 的既有展示路径）。
- 诊断日志 tag：`[grid-fallback]`。防回归测试：`tests/storyboard/test_storyboard_agent_cli_service.py::test_grid_fallback_*`（8 例）。

Existing completed scenes participate in dependencies. For example, if A1 already has a first frame and A2 is missing, A2 can reference A1 without regenerating A1. Existing running scenes also participate; dependent scenes wait until their selected asset has a result URL.

### Status Response Fields

`GET /api/storyboard/image-batches/{batch_id}/status` returns aggregated progress fields computed live from `items[]`, so callers do not need to recount items themselves:

| Field | Meaning |
|-------|---------|
| `total` | Total batch item count. |
| `pending` | Items still waiting to be submitted (planned, not yet pushed to the generation chain). |
| `running` | Items currently being generated. |
| `completed` | Items with a successful result. |
| `failed` | Items that errored out. |
| `skipped` | Items skipped this round (`already_ready`, `already_running`, `limit_reached`, `missing_first_frame`, `missing_audio`, …). |
| `progress` | `completed / total` rounded to 4 decimals (`0` when `total == 0`). |
| `submitted_count` | **Planned count** for this round (`pending` + `running` at plan time). Fixed once written; does not change across scheduler ticks. Use `pending`/`running`/`completed` to follow live progress. |
| `completed_count` / `failed_count` / `skipped_count` | Legacy snake_case mirrors of `completed` / `failed` / `skipped` (kept for backward compatibility). |
| `status` | Job-level status name: `pending` / `running` / `completed` / `failed` / `partial`. |
| `queue_state` | Queue state: `queued` (created, not yet picked up by the scheduler) / `waiting_session` (waiting for the owner to sign in again) / `running` (already picked up). Terminal states pass the `status` name through. See "批次排队态与界面反馈". |
| `queue_ahead` | Number of schedulable active batches ahead of this one; only meaningful when `queue_state=queued`, otherwise `null`. |
| `scheduled_at` | Timestamp of the first scheduler tick that picked this batch up (`null` until then). |
| `items[]` | Per-scene detail (`status`, `plan_status`, `project_ids`, `result_url`, `error_code`, `waiting`, …). `waiting=user_session` marks an item held because the owner has no valid session. |

新增失败码（`items[].error_code`）：`session_wait_timeout`（等待用户会话超过 24 小时）、`user_unavailable`（账号不存在或已被禁用/待审核），详见「批次与用户会话」。

Polling rule of thumb: keep polling until `status` is terminal (`completed` / `failed` / `partial`) **and** there are no `pending`/`running` items.

### 诊断日志（排查链式参考未生效）

批量调度链路（`services/storyboard_agent_cli_service.py`）输出结构化诊断日志，可在 `logs/app.*.log` 中检索以下 tag 排查"前一分镜未作为参考图"类问题：

| Tag | 位置 | 作用 |
|-----|------|------|
| `[batch-plan]` | `_plan_image_batch_items` 末尾 | 规划出的依赖图：每个分镜的 group/status/dep_scene/result_url，确认同组串联链是否建对 |
| `[batch-create]` | `auto_generate_missing_images` 建 item 时 | 每个 item 的 dependency_item_id 是否成功解析 |
| `[batch-tick]` | `_process_one_image_batch_job` 每轮开始 | 本轮各 item 状态快照（pending/running/completed/failed + 依赖项） |
| `[batch-dep]` | 依赖检查处 | **核心**：pending item 的依赖项状态与 result_url 取值——`reference_url=None (依赖完成但无结果URL！)` 的 WARNING 即为链式参考丢失的直接证据 |
| `[batch-submit]` | 提交后 | 实际提交的 mode 与 source_image——`source_image=None (⚠️未使用前一分镜)` 的 WARNING 表示该分镜未带前帧参考 |
| `[batch-session]` | `_hold_image_batch_for_session` / `_release_image_batch_session_wait` | 批次进入等待会话（WARNING，仅首次）、会话恢复（INFO，含此前等待秒数）、超时/禁用收口（WARNING）。排查「批次迟迟不动」时先看有没有该 tag：有则是用户登出/被顶号，不是调度或生成故障 |

## 批次与用户会话（auth 快照失效）

**背景（2026-12-06，批次 2903）**：批次 job 行在创建时存入用户的 `auth_token` 快照，调度器每次提交（宫格、降级单图、视频批次）都复用它；`grid_image_tasks` 行同理。而系统是**单会话语义**——重新登录、登出、改密、管理员禁用都会删除旧 token（`docs/backend/auth_token_401_semantics.md`）。批次排队 23 分钟期间用户重新登录，轮到它时快照已失效：宫格提交被 `/api/image-edit` 以 `401 登录已过期` 打回，降级单图仍用同一个失效 token 再次 401，整批 7 项被判死；同一天另有 3 个批次同样倒在这条链路上。

**修复**：新增 `services/background_session_service.py` 作为批次调度器与宫格 worker 的公共咽喉，按任务归属 `user_id` 解析**当前有效会话**（`resolve_background_session`），提交/轮询凭证不再取快照：

| 状态 | 判定 | 调用方行为 |
|------|------|-----------|
| `ok` | 用户 `status=NORMAL` 且 `user_tokens` 中有未过期 token | 以该 token 继续；调度器把它挂在 job dict 的 `_session_auth_token` 上，各提交点经 `job_session_token(job)` 读取（宫格 worker 直接覆盖进程内 `task.auth_token`） |
| `waiting` | 用户当前没有任何有效 token（登出/被顶号/改密后尚未重新登录） | **原地等待，不判死**：批次保持 pending/running，待提交 item 标 `waiting=user_session`，job 标 `session_waiting=1` + `session_waiting_since`；宫格任务暂停轮询且不消耗 `try_count` |
| `forbidden` | 用户不存在或被禁用/待审核 | 立即失败收口（批次 item → `user_unavailable`；宫格任务 → FAILED 并联动批次项）。即使残留 token 也不得继续消耗算力，所以先校验状态再取 token |

关键语义：

- **先校验用户状态再取 token**：被禁用账号的 token 会被吊销，但不依赖这一点；状态非正常一律 `forbidden`。
- **等待上限** `SESSION_WAIT_TIMEOUT_SECONDS`（24 小时）：自**首次**进入等待起累计（跨多次等待累加为 `extra_json.session_waited_seconds`），超过后所有未收口 item 以 `session_wait_timeout` 失败、批次进入终态。
- **等待期间已提交项照常对账**：`_reconcile_running_image_batch_items` 与会话状态无关，先于会话判断执行。已提交到上游的任务（`ai_tools`）其轮询/入账/退费本就不依赖用户 token（`task/visual_task.py`）。
- **等待时长不计入运行超时**：`BATCH_RUNNING_ITEM_TIMEOUT_SECONDS`（2 小时）的判定会扣掉 `session_waited_seconds` + 当前仍在等待的部分；宫格任务则靠不递增 `try_count` 避免耗尽 `max_attempts`。否则长时间登出的用户一回来会发现自己的批次「运行超时」。
- **恢复**：会话重新可用时清掉等待标记、累计等待时长、清 item 的 `waiting`，并在**同一轮**直接续跑。等待中的批次不占调度名额，靠 `list_session_waiting` 的独立扫描回到调度。
- **宫格 worker**（`task/grid_image_task.py`）：轮询 `get-status`、成功回写（`update_*_json`）、失败重提交全部改用当前会话 token；无会话时暂停，等待起点只存进程内存（调度进程重启后重新计时，至多多等一个上限周期）；`user_id` 列是 varchar，解析不出正整数的历史脏任务沿用快照走旧行为，不因此被判死；E2E 挡板任务（mock project_id）跳过会话解析，保持挡板原有行为。
- **轮询鉴权改走 Authorization 头**：`get-status` 的 token 此前拼在 URL query 里（会经 Referer/访问日志泄漏），已按前端安全红线 X3 改为请求头。
- **连续 401 终止兜底保留**（`GridConfig.AUTH_FAILURE_TERMINATION_LIMIT`）：覆盖「解析成功后、请求发出前 token 恰好被删」的竞态。
- **快照列保留**：`storyboard_image_batch_job.auth_token` / `grid_image_tasks.auth_token` 照常写入，仅作未经会话解析时（如直接调用内部方法）的回落，不改表结构。
- **未纳入本次**：`agent_tasks`、`script_split_task`、`location_multi_angle_task` 等其它后台链路仍是 token 快照模式，存在同类风险。

诊断日志 tag：`[batch-session]`。防回归测试：`tests/services/test_background_session_service.py`、`tests/storyboard/test_storyboard_batch_session.py`、`tests/task/test_grid_image_session.py`、`web/tests/storyboard_batch_session_feedback.test.js`。

排查步骤：复现问题后 `grep "batch-dep\|batch-submit" logs/app.*.log`，定位目标分镜 item 编号，查看其依赖项在提交时刻的状态与 result_url 是否为空。

## Frontend Behavior

`web/js/storyboard/auto_missing_images.js` exposes two entry points:

- `autoGenerateMissingFirstFrames()`: used on first page load and after script splitting. It first attempts to recover a stored active batch, then falls back to the existing first-open auto-submit behavior.
- `autoCompleteMissingFirstFrames()`: used by the visible title-bar button. It submits only scenes that still do not have a first frame and are not already pending/running in the current batch.
- Grid-view batch selection calls `autoCompleteMissingFirstFrames(sceneIds, { existingPolicy: 'regenerate' })`. This explicit mode regenerates selected ready frames while retaining the current image until the new candidate succeeds. The default remains `skip`, so automatic completion never overwrites ready frames.

`web/js/storyboard/bootstrap.js` calls it after the storyboard is loaded and rendered. `web/js/storyboard/events.js` also calls it after `generate-from-script-confirm` succeeds and `loadStoryboardData(response)` has written the newly split scenes into state. Both paths use the browser user's normal API wrapper, so the request carries the current `Authorization` header and is handled as a user/cgi call.

Both timeline and grid views render the same `renderAutoCompleteHeader()` control in their title area:

- Timeline: `分镜序列 · {total} 个分镜 · {missing} 个待生成 [自动补全未生成分镜]`
- Grid: `故事板总览 · {total} 个分镜 · {missing} 个待生成 [自动补全未生成分镜] [时间轴]`

The button is driven by `state.autoImageBatch`, not by ad-hoc DOM state:

- no active batch and missing first frames: `自动补全未生成分镜`;
- `submitting=true`: `正在提交补全任务`（提交前置阶段展示各阶段进度，见下）;
- active `pending/running` batch: `补全中 {completed}/{target}`;
- no missing frames: `分镜已全部生成`.

Running buttons use `aria-disabled="true"` and `data-batch-locked="true"` instead of native `disabled`, so a duplicate click can show a clear message without submitting a second request. The target count excludes `already_ready` and `limit_reached` batch items; progress is computed only from real current-round targets (`plan_status in {pending, already_running}`).

### 提交前置：3D 场景覆盖检测与补建（2026-12-01 优化）

`submitMissingFirstFrameBatch` 在调用 `auto-generate-missing-images` 接口前的提交前置（pre-flight）为 **3D 场景覆盖检测与补建 + 3D 机位截图就绪**：生成分镜图前检测各分镜是否有对应 3D 场景（`three_scene_code`）——效果模式拆分「生成3D空间」已为每镜产出 3D 场景；拆分漏写的镜先补建 3D 场景再生成，全部已覆盖则直接生成。

> 该前置替代了原先的「3D 构图参考图全量重拍（`ensureThreeShotRefImages(refresh:true)`）+ 场景朝向参考图预热（`ensureScenePlatesQuiet`）」两段中的**重复部分**：场景朝向参考图预热是 LLM 生成，与拆分「生成3D空间」功能重复且阻塞提交数分钟，已移除；3D 机位截图是本地离屏渲染（无 LLM、无算力，每镜亚秒级），不与拆分重复，且是生图的最强空间参考与审查对照材料，**保留但改为只拍缺截图的镜**（`refresh:false`，2026-12-01 恢复——缺截图时服务端降级纯文字生图，成图易与 3D 空间大幅偏差，审查也因 `has_three_ref=false` 不敢判 fail，见 305室内 分镜2 便签墙方位颠倒误判「有瑕疵」案）。单镜手动生图路径（`sendDirectImage`）的 3D 截图/朝向图 ensure 不受影响。

检测与补建口径：

- **仅 3D 故事板需要检测**：任一分镜带 `three_scene_code`（`state.scenes.some(hasThreeSceneCode)`，即拆分时开了「生成3D空间」）才进入；全板无代码的故事板（旧 JSON 方案存量 / 关闭 3D 导演台拆分）不检测、直接生成。
- **补建对象**：目标镜（缺首帧）中无 `three_scene_code` 的镜，按 `sortOrder` 逐镜串行补建——后端按当前库内链式上下文（场景布景世界 + 上一镜代码）生成，排序保证前一镜先补、后一镜可继承。
- **补建接口**：`POST /api/storyboard/scene/{scene_id}/supplement-three-scene`（见下节）；成功后把返回的 `prompt_json` 写回 `scene._fullPrompt`。
- **失败降级**：单镜补建失败不阻断批次（该镜按无 3D 空间降级生成，与既有缺代码行为一致），汇总 toast 提示。
- **预览缓存失效**：有补建成功时调 `invalidateSpatialPreviewCache()`——截图步骤按预览缓存查各镜 preview，不失效则新补建的镜截不到图。
- **3D 机位截图就绪**：检测/补建完成后，对目标镜中有 `three_scene_code` 的镜跑 `ensureThreeShotRefImages(targets, { refresh:false })`——只拍缺 `three_shot_ref_image` 的镜（含刚补建成功的），已有截图复用不重拍；截图异常不阻断批次。

busy 与阶段进度约定：计算完 `missing` 集合后**立即** `setAutoImageBatchSubmitting(true)` 并刷新头部，前置全程保持 submitting：

- 按钮转 loading 并锁定（`data-batch-locked`），重复点击被拦截并提示；
- 补建阶段把进度写入 `state.autoImageBatch.message`（「正在为 i/n 个分镜补充 3D 场景」），截图阶段同理（「正在准备 N 个分镜的 3D 构图参考图」），按钮有 message 时直接展示该文案，无 message 回退默认「正在提交补全任务」；
- 所有出口（gate 202/409、成功、异常）均复位 submitting，不会把按钮永久锁死。

### 分镜 3D 场景补建接口（supplement-three-scene）

`POST /api/storyboard/scene/{scene_id}/supplement-three-scene` 为单个既有分镜补建 `three_scene_code`（`services/storyboard_spatial/shot_three_scene_generate.py`）。生成契约复用效果模式拆分同一套，不另立规则：

- 代码要求 `THREE_SCENE_CODE_REQUIREMENTS`、回复提取 `extract_three_scene_code_reply`、校验 `audit_three_scene_code`、取景/碰撞守卫 `repair_code_sequence`（seed = 场景布景世界 + 段内增量链，与前端重放同口径）、站位-槽位锚定守卫 `repair_slot_anchor_sequence`（触碰类槽位写飞挪回 + 布景道具抓持撤销，见 spatial_3d_preview_design.md §12.9，2026-12-01 起与拆分守卫链同口径）；
- 链式上下文：场景权威布景世界（`location.three_scene_code`）+ 上一镜代码；有世界时按增量形态（禁 startScene），无世界且无上一镜时按「空间序列首镜」自建；
- 模型解析优先级与拆分一致：显式入参 > 故事板 `config_json.selectedScriptSplitLlmModel` > 服务端默认拆分模型；
- 无效输出（空 / audit error）带原因重试（上限 `ShotThreeSceneGenerateConstants.MAX_ATTEMPTS`），达上限抛 `invalid_output`；落库写 `prompt_json.three_scene_code` + `three_scene_code_initial`。

幂等与门控：分镜已有代码返回 `reused=true`（不调 LLM，显式 `force=true` 时跳过短路重新生成，供 3D 预览弹窗「重新生成3D场景」用，覆盖落库并同步刷新 `three_scene_code_initial` 基准）；故事板未开启 3D（全板无代码）返回 `409 three_not_enabled`。前端在补全分镜图前置中逐镜调用（见上节）；防回归测试 `tests/services/test_shot_three_scene_generate.py`、`web/tests/storyboard_three_supplement.test.js`。

Thumbnail status is derived through `getFirstFrameDisplayStatus(scene)`:

- `ready`: existing `scene.firstFrameUrl`;
- `running` / `pending`: current batch item or scene task status is active;
- `failed`: current batch item failed and the scene still has no image;
- `missing`: no image and no active generation.

This selector is shared by timeline thumbnails, grid cards, title counters, and the auto-complete button, so partial/failed batches return the remaining blank scenes to a clickable completion state.

The split-script dialog exposes two choices:

- **Image model**: a `<select>` rendered by `renderImageModelConfig()`, sharing the same `state.selectedImageTaskId` as the right-side "model config" dialog (`data-action="open-model-config"`). Changes are persisted to storyboard `config_json` via `persistUiConfig()` and sent as `task_type` when auto-generating missing first frames, so the user can pre-pick the model that the post-split auto batch will use without leaving the dialog.
- **Sequence mode**: `speed`, `balanced`, or `quality`. The selected value is stored in `state.autoImageSequenceMode`, persisted in storyboard `config_json`, and sent as `sequence_mode` when auto-generating missing first frames.

In community edition, clicking `quality` in the empty-storyboard split dialog shows a blocking alert: "效果模式仅商业版支持，请购买商业版后使用". The selection remains on the previous allowed mode and is not persisted.

When submitting an automatic or manual completion batch, the frontend calls:

```js
api.autoGenerateMissingImages(storyboardId, {
  asset_type: 'first_frame',
  mode: 'auto',
  ratio: state.workflowRatio,
  task_type: state.selectedImageTaskId,
  sequence_mode: state.autoImageSequenceMode,
  existing_policy: 'skip',
});
```

The frontend intentionally does **not** send `limit`. The backend treats an omitted `limit` as "no cap" and plans all missing scenes in one batch (`UNLIMITED_BATCH_LIMIT`); per-tick throughput is still paced by the scheduler, so an uncapped batch does not overload the system. Passing a concrete `limit` (the old behavior `limit: missing.length`) was removed because it interacts badly with `MAX_BATCH_LIMIT=20`: when an episode has ≥ 20 missing scenes, the value gets clamped to 20 and any scene beyond the 20th is permanently marked `limit_reached`/`skipped` with no retry. `missing.length` is also computed from the partially-loaded frontend state, so it could undercount scenes that have not rendered yet. The video batch (`autoGenerateMissingVideos`) follows the same rule.

Submitted or already-running scenes are passed to the existing polling function, so the UI uses the same task-status refresh path as manual generation. `pollImageBatchStatus(batchId, callbacks)` also applies batch item updates directly to `state.autoImageBatch`, writes `result_url` / `asset_id` back to the matching scene, and locally refreshes the title header and affected thumbnails.

### 批次恢复、去重标志位与重置

为避免页面刷新/重复加载时对同一个 storyboard 反复提交自动批量任务，`autoGenerateMissingFirstFrames()` 使用 `sessionStorage` 的 `storyboard_auto_missing_images_{storyboardId}` 保存可恢复批次，而不是旧版布尔标志。值为 JSON：

```json
{
  "version": 2,
  "storyboardId": 16,
  "batchId": 38,
  "targetSceneIds": [544, 545, 546],
  "updatedAt": "2026-07-11T10:00:00.000Z"
}
```

恢复时前端只信任 `batchId`，会重新请求 `GET /api/storyboard/image-batches/{batch_id}/status`：

- if the batch is still `pending/running`, the UI restores `state.autoImageBatch`, locks the button, and continues polling;
- if the batch is terminal, the cache is cleared and remaining blank scenes become manually completable;
- if the cached value is legacy `'1'`, invalid JSON, or belongs to a different storyboard, it is deleted and the current missing-frame check runs normally;
- if a submit receives HTTP `409 active_batch_exists`, the frontend reads `active_batch_id` (or `payload.active_batch_id` if a nested payload is returned), takes over that batch, and polls it instead of creating a duplicate job. The submit function returns a structured result (`{ success: false, code: 'active_batch_exists', taken_over: true, queue_state, queue_ahead }`) instead of `null`, and the callers surface it: the one-click path shows a toast via `autoImageBatchTakenOverMessage` (排队中 / 等待重新登录 / 进行中), the manual batch-selection path reuses the same wording in `generationResultMessage`. An idempotent reuse (`idempotent_reuse=true`) is reported as "已接续当前故事板的分镜图任务进度" rather than "已提交 N 项".

由于该缓存以 `storyboardId` 为 key，而「删除所有分镜后重新拆分」时 `storyboardId` 不变、分镜集合却被重建，因此 `events.js` 在 `generate-from-script-confirm` 成功后、调用 `autoGenerateMissingFirstFrames()` 之前，会先调用 `resetAutoMissingImagesFlag(storyboardId)` 清除缓存并重置内存中的 `autoImageBatch`，保证重新拆分后总能重新触发一次自动生成。

## Auth Boundary

Storyboard-level HTTP routes parse the real user from `Authorization: Bearer <auth_token>` and overwrite any caller-provided `user_id`. The route bodies call the shared command service through `asyncio.to_thread()`, keeping synchronous database and service work off the FastAPI event loop.

The scheduler side no longer trusts the `auth_token` snapshot stored at batch creation: every submit re-resolves the owner's current session through `services/background_session_service.py` (see "批次与用户会话"), waiting instead of failing when the user has no valid session.

## 首帧图 CDN 分发（带宽优化）

宫格拆分生成的首帧单图默认只存本地 `upload/storyboard/first_frame/`，前端访问时由本机静态文件直接回源，业务机承担全部图片带宽。在云端部署（`server.is_local=false`）下可通过七牛云图床分发降低业务机带宽。

### 触发条件

同时满足以下两项才会为新生成的首帧单图建立 CDN 映射：

1. `server.auto_upload_to_cdn = true`（CDN 总开关，`config_prod.yml` / `system_config` 表）
2. `file_storage.qiniu_long_term` 的 `access_key` / `secret_key` / `bucket_name` / `cdn_domain` 配置完整

任一不满足时，不建映射、走本地静态文件，行为与未启用 CDN 完全一致。

### 工作机制

接入点位于宫格拆图 pipeline driver（`task/pipeline_drivers/storyboard_grid_split_driver.py`），每成功创建一张首帧单图资产后调用 `_ensure_asset_media_mapping(...)`：

1. 在 `media_file_mapping` 表建记录：
   - `entity_type = MediaFileEntity.STORYBOARD_SCENE_ASSET`(=6)
   - `source_id = storyboard_scene_asset.id`
   - `local_path = upload/storyboard/first_frame/xxx.png`（相对路径，无前导 `/`）
   - `policy_code = MEDIA_CACHE`，`label = first_frame`
2. 调 `CDNUtil.trigger_cdn_upload(mapping_id, local_path)` **异步**上传到七牛云 `qiniu_long_term` 桶（非阻塞，线程池执行）。
3. 回写 `storyboard_scene_asset.media_mapping_id`（新字段，见迁移 `no_115_20260713_asset_media_mapping_id`）。

之后前端访问 `/upload/storyboard/first_frame/xxx.png` 时，`cdn_redirect_middleware`（`server.py`）按 `local_path_hash` 查到该映射，**302 重定向**到七牛云签名 URL（28 小时有效），浏览器直接从 CDN 拉取，业务机不再承担该图片的下行带宽。

### 关键设计点

- **前端无需改动**：中间件 302 对前端完全透明，`<img src="/upload/...">` 浏览器自动跟随重定向。这与 `video_workflow.html` 用 `/api/proxy-image` 代理是两种不同架构，storyboard 走中间件方案，不需要在前端拼接 CDN 域名。
- **宫格整图不上 CDN**：`upload/storyboard/temp/` 下的宫格整图是中间产物，拆分后用户看不到，保持本地存储。
- **幂等**：按 `local_path_hash` 查已有 active mapping，命中则复用、不重建、不重传。
- **非阻塞**：CDN 建映射 / 上传失败只记 `warning` 日志，绝不影响 asset 创建、选中、batch 回写的主流程。
- **仅增量生效**：本次改动只作用于新生成的首帧图；已生成的历史首帧图未建立 CDN 映射，仍走本地静态文件。

### 相关参考

- `docs/backend/download_queue_decouple.md` —— 视觉/视频任务的标准 CDN 上传链路（`update_with_cdn_sync`）
- `docs/backend/image_url_expiry_refresh.md` —— CDN 签名 URL 过期恢复与降级原则
