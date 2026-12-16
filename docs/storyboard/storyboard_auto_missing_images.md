# Storyboard Auto Missing Images

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约与普通生图；分镜卡 3D 入口和拆分「生成3D空间」开关在能力位关闭时置灰并提示商业版功能，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。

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
> **商业实现细节不在本文**：效果模式首帧的按镜分流策略（带 `three_scene_code` 的镜单镜直出、无 3D 的镜保持宫格拼图）、3D 构图指令与机位截图的注入规则。已迁入企业包文档
> `docs/storyboard/storyboard_three_scene_ops.md` 的「效果模式首帧宫格策略（quality + first_frame）」/「按镜分流（2026-11-03 终稿）」。

`quality` is an enterprise-only sequence mode. The storyboard UI keeps the "效果" option visible in community builds, but clicking it shows "效果模式仅商业版支持，请购买商业版后使用" and does not persist the mode. CLI/HTTP calls are guarded by the shared service as well: community edition requests with `sequence_mode=quality` fail with `enterprise_only` (`403` on HTTP). Enterprise edition keeps the behavior described below.

> **商业实现细节不在本文**：效果模式（`quality`）首帧宫格的幕级推进顺序、场景参考图预检与 202/409 回退链、两层提示词流、宫格拆分与回写细则、生图模型快照透传。已迁入企业包文档
> `docs/storyboard/storyboard_three_scene_ops.md` 的「效果模式首帧宫格策略（quality + first_frame）」/「宫格生成细则（Quality grid details）」。

Inserted scenes that have no parsed group metadata inherit the previous scene's group. If the first scene has no group metadata, it uses a temporary manual group.

## 宫格失败降级单图直出（quality 首帧）

> **商业实现细节不在本文**：效果模式首帧宫格失败后的降级单图直出策略与降级规则（开关、触发条件、单图提交语义、快照兜底与失败收口）。已迁入企业包文档
> `docs/storyboard/storyboard_three_scene_ops.md` 的「宫格失败降级单图直出（quality 首帧）」。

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

> **商业实现细节不在本文**：提交前置阶段的 3D 场景覆盖检测与补建口径（检测门控、补建对象、失败降级）与 3D 机位截图就绪策略。已迁入企业包文档
> `docs/storyboard/storyboard_three_scene_ops.md` 的「提交前置：3D 场景覆盖检测与补建（2026-12-01 优化）」。

### 分镜 3D 场景补建接口（supplement-three-scene）

> **商业实现细节不在本文**：`POST /api/storyboard/scene/{scene_id}/supplement-three-scene` 的商业生成契约、链式上下文与幂等门控语义。已迁入企业包文档
> `docs/storyboard/storyboard_three_scene_ops.md` 的「分镜 3D 场景补建接口（supplement-three-scene）」。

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
